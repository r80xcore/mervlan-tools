"""One reviewed interruption on one pinned endpoint. Only probes are retried."""
import re
import time

from . import core
from .deployment import digest, regular
from .router_actions import SAFE_READ, _pinned

GUARD = 'dev-tools/safety/mervlan_live_test_guard.sh'
HEALTH = SAFE_READ + r'''
base=/jffs/addons/mervlan
guard=$base/dev-tools/safety/mervlan_live_test_guard.sh
tmp=/tmp/mervlan_tmp
safe_file "$guard" && safe_chain "$tmp/locks" || exit 1
hash=$(sha256sum "$guard") || exit 1
[ "${hash%% *}" = "@GUARD@" ] || exit 1
health() {
    for lock in "$tmp"/locks/*.lock "$tmp"/locks/observation/request.lock \
        "$tmp"/locks/dhcp_hold/recovery.pending "$tmp"/locks/merv_dhcp_hold.active \
        /jffs/addons/mervlan_state/ssh_trust/state.lock; do
        [ ! -e "$lock" ] && [ ! -L "$lock" ] || return 1
    done
    audit=$(
        MERV_BASE=$base
        . "$base/settings/var_settings.sh" &&
        . "$base/settings/log_settings.sh" &&
        . "$base/settings/lib_mervqt.sh" &&
        merv_dhcp_hold_status
    ) || return 1
    echo "$audit" | grep -qx 'desired=clear' || return 1
    echo "$audit" | grep -qx 'pending_recovery=no' || return 1
    echo "$audit" | grep -Eq '^(failsafe |owner |handoff )' && return 1
    boot=$(cat /proc/sys/kernel/random/boot_id) || return 1
    [ -d /sys/class/net/br0/brif ] || return 1
    links=$(for link in /sys/class/net/*/brif/*; do
        if [ -e "$link" ]; then echo "$link"; fi
    done)
    [ -n "$links" ] || return 1
    layout=$(printf '%s\n' "$links" | sha256sum) || return 1
    layout=${layout%% *}
}
health || exit 1
state=$(sh "$guard" status) || exit 1
'''
IDLE = r'''
echo "$state" | grep -qx 'armed=no' || exit 1
echo "$state" | grep -qx 'recovery_pending=no' || exit 1
'''
REPORT = 'printf "READY %s %s\\n" "$boot" "$layout"\n'
ARM = r'''
[ "$boot" = "@BOOT@" ] && [ "$layout" = "@LAYOUT@" ] || exit 1
mkdir "$tmp/tools-restart.lock" || exit 1
trap 'rmdir "$tmp/tools-restart.lock" 2>/dev/null' EXIT
state=$(sh "$guard" status) || exit 1
echo "$state" | grep -qx 'armed=no' || exit 1
armed=$(sh "$guard" arm 600) || exit 1
deadline=$(printf '%s\n' "$armed" | sed -n 's/^armed=yes deadline_epoch=\([0-9]*\) mode=fail-closed$/\1/p')
[ -n "$deadline" ] || exit 1
'''
OWNED = r'''
echo "$state" | grep -qx 'armed=yes' || exit 1
echo "$state" | grep -qx 'mode=fail-closed' || exit 1
echo "$state" | grep -qx 'deadline_epoch=@DEADLINE@' || exit 1
remaining=$(echo "$state" | sed -n 's/^remaining_seconds=\([0-9]*\)$/\1/p')
[ "$remaining" -gt 30 ] || exit 1
'''
DISARM = r'''
[ "$boot" = "@BOOT@" ] && [ "$layout" = "@LAYOUT@" ] || exit 1
sh "$guard" disarm || exit 1
'''


def probe(router, script):
    reply = router._request(script + REPORT, seconds=15, isolated=True)
    match = re.fullmatch(rb'READY ([0-9a-f-]{36}) ([0-9a-f]{64})\n', reply)
    if not match:
        raise OSError('Incomplete health report.')
    return tuple(value.decode() for value in match.groups())


def execute(backend, config, review, acknowledged, progress=None, *, ready=None):
    if (acknowledged is not True or not isinstance(review, dict)
            or set(review) not in ({'repo','head','guard','target','action'}, {'repo','head','guard','target','action','seconds','early'})
            or review['action'] not in ('wireless','reboot') or not isinstance(review['target'], dict)):
        raise core.Refusal('Confirm a single reviewed restart.')
    maximum = 900 if review['action']=='reboot' else 420
    seconds,early = review.get('seconds',maximum),review.get('early',True)
    if type(seconds) is not int or not 30<=seconds<=maximum or type(early) is not bool:
        raise core.Refusal('Invalid recovery settings.')
    root = core.resolve_repo(config, backend.repo)
    try:
        _, data = regular(root, GUARD)
    except OSError as exc:
        raise core.Refusal('The reviewed live test guard is unavailable.') from exc
    if (str(root) != review['repo'] or core.repo_info(root)['head'] != review['head']
            or digest(data) != review['guard']):
        raise core.Refusal('Checkout or guard changed. Review the tests again.')
    target = review['target']
    router = _pinned(backend._router_settings(config), target.get('role'))
    if target != {k:router.target[k] for k in ('role','host','port','fingerprint')}:
        raise core.Refusal('Pinned target changed.')
    check = HEALTH.replace('@GUARD@', digest(data))
    try:
        boot, layout = probe(router, check + IDLE)
    except OSError as exc:
        raise core.Refusal('Preflight failed. Check management access, build/guard match, locks, DHCP Hold and recovery state.') from exc
    if ready:
        ready()
    action = review['action']
    reboot = action == 'reboot'
    required = 'reboot' if reboot else 'service'
    dispatch = check + IDLE + f'command -v {required} >/dev/null || exit 1\n'
    dispatch += ARM.replace('@BOOT@', boot).replace('@LAYOUT@', layout)
    dispatch += ('sync && reboot\n' if reboot else
                 'service restart_wireless && printf "ACCEPTED %s\\n" "$deadline"\n')
    warning = ('Do not repeat the action. Inspect connectivity, logs and live guard status. '
               'A guard still armed may perform recovery at its 600 second deadline.')
    def unknown(reason):
        return dict(status='Unknown', code=None, output=reason+' '+warning)
    try:
        response = router._request(dispatch, seconds=45, isolated=True)
    except OSError:
        # A reboot can interrupt its own SSH command. Only a new boot ID proves it.
        if not reboot:
            return unknown('Wireless dispatch was not confirmed.')
    if reboot:
        recovery = check + IDLE
    else:
        accepted = re.search(rb'ACCEPTED ([0-9]{1,12})\n\Z', response)
        if not accepted:
            return unknown('No wireless completion marker.')
        recovery = check + OWNED.replace('@DEADLINE@', accepted[1].decode())
    started = time.monotonic()
    stable = 0
    recovered_boot = None
    while time.monotonic()-started < seconds:
        if progress:
            progress(f'{action} · checking pinned SSH, boot ID, bridge membership and DHCP Hold · {int(time.monotonic()-started)}s')
        time.sleep(min(10,max(0,seconds-(time.monotonic()-started))))
        try:
            now, current = probe(router, recovery)
        except OSError:
            stable = 0
            continue
        if not reboot and now != boot:
            return unknown('Unexpected reboot during wireless restart.')
        if reboot and now == boot:
            if time.monotonic()-started > 180:
                return unknown('Boot ID has not changed.')
            continue
        if recovered_boot is not None and now != recovered_boot:
            return unknown('Boot ID changed again during recovery.')
        recovered_boot = now
        stable = stable+1 if current == layout else 0
        if progress:
            progress(f'Pinned SSH restored · stable checks {stable}/3')
        if stable >= 3 and (early or time.monotonic()-started >= seconds):
            if not reboot:
                try:
                    out = router._request(recovery + DISARM.replace('@BOOT@',boot).replace('@LAYOUT@',layout),
                                          seconds=20, isolated=True)
                except OSError:
                    return unknown('Guard disarm failed.')
                if b'armed=no' not in out.splitlines():
                    return unknown('Guard disarm was not confirmed.')
            return dict(status='Passed', code=0, output=(
                ('New boot ID verified.' if reboot else 'Wireless service command completed. Guard disarmed.')
                + ' Three stable checks of SSH, bridge membership and DHCP Hold. Verify client connectivity separately.'))
    return unknown('Recovery checks timed out.')


def run_group(backend, config, plan, acknowledged, progress=None):
    """Fan out only on the operational host. Keep one serial companion request."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, BrokenBarrierError, Event, Lock
    fields = {'repo','head','guard','action','targets','mode','delay','seconds','early'}
    if acknowledged is not True or not isinstance(plan,dict) or set(plan)!=fields:
        raise core.Refusal('Confirm a reviewed device plan.')
    targets, mode, delay = plan['targets'], plan['mode'], plan['delay']
    if (not isinstance(targets,list) or not 1<=len(targets)<=11 or mode not in ('simultaneous','sequential','staggered')
            or type(delay) is not int or not 1<=delay<=120):
        raise core.Refusal('Invalid device list or timing.')
    roles = set()
    hosts = set()
    configured = {r['role']:r for r in backend.router_targets(config)['targets']}
    for target in targets:
        if not isinstance(target,dict) or not isinstance(target.get('role'),str):
            raise core.Refusal('Invalid device selection.')
        role = target['role']
        row = configured.get(role)
        if (not row or not row.get('fingerprint') or target!={k:row[k] for k in ('role','host','port','fingerprint')}
                or role in roles or row['host'] in hosts):
            raise core.Refusal('Missing, duplicate or changed device. Reload devices.')
        roles.add(role)
        hosts.add(row['host'])
    lock = Lock()
    stop = Event()
    barrier = Barrier(len(targets)) if mode=='simultaneous' else None
    started = time.monotonic()

    def one(index,target):
        role = target['role']
        def tell(text):
            if progress:
                with lock:
                    progress(f"{role} · {int(time.monotonic()-started)}s · {text}")
        def ready():
            tell('Preflight passed')
            if barrier:
                barrier.wait(timeout=60)
            if stop.is_set() and not barrier:
                raise core.Refusal('Earlier device failed. Dispatch skipped.')
            tell('Dispatching '+plan['action'])
        if mode=='staggered':
            stop.wait(index*delay)
        if stop.is_set() and not barrier:
            tell('Skipped')
            return {'status':'Skipped','output':'Stopped after an earlier failure.'}
        review = {k:plan[k] for k in ('repo','head','guard','action','seconds','early')}
        try:
            tell('Checking pinned device')
            result = execute(backend,config,dict(review,target=target),True,tell,ready=ready)
        except (BrokenBarrierError,core.Refusal) as exc:
            result = dict(status='Refused',output=str(exc) or 'Group preflight did not pass.')
        except Exception as exc:
            result = dict(status='Unknown',output=str(exc))
        if result['status']!='Passed':
            stop.set()
            if barrier:
                barrier.abort()
        tell(result['status'])
        return result

    with ThreadPoolExecutor(max_workers=1 if mode=='sequential' else len(targets)) as pool:
        jobs = {t['role']:pool.submit(one,i,t) for i,t in enumerate(targets)}
        results = {role:job.result() for role,job in jobs.items()}
    return dict(results=results,status='Passed' if all(r['status']=='Passed' for r in results.values()) else 'Incomplete')
