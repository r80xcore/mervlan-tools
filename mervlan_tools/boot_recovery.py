"""One reviewed node boot failure. Never retire or edit runtime evidence."""
import re

from . import core

FILES = {'functions/mervlan_boot_wrap.sh', 'settings/lib_owner_lock.sh',
         'settings/lib_update_state.sh'}

# The same read-only probe runs before review and under maintenance ownership.
# Require canonical root-owned records, a settled boot and two absent PIDs.
PROBE = r"""
tk_boot_record() (
    [ -f "$1" ] && [ ! -L "$1" ] || exit 1
    set -- $(ls -ldn "$1")
    [ "$1:$2:$3:$4" = '-rw-------:1:0:0' ] && [ "$5" -le 128 ]
)
tk_boot_snapshot() (
    for dir in /tmp /tmp/mervlan_tmp /tmp/mervlan_tmp/locks; do
        [ -d "$dir" ] && [ ! -L "$dir" ] && [ -r "$dir" ] && [ -x "$dir" ] || exit 1
    done
    cd /tmp/mervlan_tmp/locks || exit 1
    for ext in active handoff pid pid.start; do
        tk_boot_record "merv_boot_shield.$ext" || exit 1
    done
    for other in merv_boot_shield.ready merv_boot_shield.transient.lock* merv_boot_shield.*.tmp.*; do
        [ ! -e "$other" ] && [ ! -L "$other" ] || exit 1
    done
    run=$(sed -n 's/^run_id=\(boot-[0-9][0-9]*-[1-9][0-9]*\)$/\1/p' merv_boot_shield.active)
    [ -n "$run" ] && printf 'run_id=%s\n' "$run" | cmp -s - merv_boot_shield.active || exit 1
    printf 'parent_run_id=%s\nhandoff_id=pending\nwatchdog_state=owner-active\n' "$run" |
        cmp -s - merv_boot_shield.handoff || exit 1
    pid=$(cat merv_boot_shield.pid) && start=$(cat merv_boot_shield.pid.start) || exit 1
    for n in "$pid" "$start" "${run##*-}"; do
        case "$n" in ''|0*|*[!0-9]*) exit 1;; esac
    done
    printf '%s\n' "$pid" | cmp -s - merv_boot_shield.pid || exit 1
    printf '%s\n' "$start" | cmp -s - merv_boot_shield.pid.start || exit 1
    [ -r /proc/1/stat ] && [ -r /proc/$$/stat ] || exit 1
    for n in "$pid" "${run##*-}"; do
        [ "$n" -gt 1 ] && [ "$n" -le 4194304 ] && [ ! -e "/proc/$n" ] &&
            ! kill -0 "$n" 2>/dev/null || exit 1
    done
    boot=$(cat /proc/sys/kernel/random/boot_id) && [ -n "$boot" ] || exit 1
    awk -v ticks="$start" 'NR==1 {ok=($1-ticks/100 >= 600)} END {exit !ok}' /proc/uptime || exit 1
    printf '%s %s %s %s\n' "$boot" "$run" "$pid" "$start" | openssl dgst -sha256 | awk '{print $NF}'
)
"""
CHECK = PROBE + r"""
d=/tmp/mervlan_tmp/locks
for f in "$d"/merv_boot_shield.active "$d"/merv_boot_shield.handoff "$d"/merv_boot_shield.pid "$d"/merv_boot_shield.pid.start "$d"/merv_boot_shield.ready; do
    if [ -e "$f" ] || [ -L "$f" ]; then
        tk_boot_snapshot || echo blocked
        exit 0
    fi
done
echo clear
"""


def review(router, keys):
    result = router._request(CHECK, isolated=True).strip()
    if result == b'clear':
        return None
    if not re.fullmatch(rb'[0-9a-f]{64}', result):
        raise core.Refusal('Boot shield active or unverifiable. Recovery needs two absent processes, '
                           'matching failed-boot records and a shield age of at least ten minutes.')
    if not set(keys) <= FILES:
        raise core.Refusal('Failed node boot detected. Select only mervlan_boot_wrap.sh, '
                           'lib_owner_lock.sh or lib_update_state.sh for recovery.')
    return result.decode('ascii')


def guard(token, repair, expected, digest):
    # Reuse the pinned runtime checks verbatim except for the four records
    # proved orphaned above. Preserve every DHCP, transient and owner check.
    if not re.fullmatch('[0-9a-f]{64}', token) or digest(repair) != expected:
        raise core.Refusal('Unverified boot recovery context.')
    source = repair.decode('utf-8')
    start = source.index('admission_runtime_owners() {')
    runtime = source[start:source.index('\n}', start)+2]
    first = runtime.index('  for path in "$runtime/merv_boot_shield.active"')
    last = runtime.index('"$runtime/merv_dhcp_hold.active"', first)
    handoff = runtime.index('  path="$runtime/merv_boot_shield.handoff"')
    return (PROBE + '\ntk_boot_ok() { [ "$(tk_boot_snapshot)" = ' + token + ' ]; }\n'
            + runtime[:first] + '  for path in "$runtime/merv_boot_shield.ready" '
            + runtime[last:handoff] + '  tk_boot_ok\n}\n')


def confirmed(plan, reviewed):
    if isinstance(plan, dict) and 'boot_recovery' in plan:
        if not isinstance(reviewed, str) or reviewed != 'boot-recovery-' + str(plan.get('id')):
            raise core.Refusal('Explicit failed-boot recovery confirmation required. Update both clients.')
        return plan['id']
    return reviewed
