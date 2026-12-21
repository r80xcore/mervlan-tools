"""Fixed MerVLAN action dispatch and bounded source-log reads via pinned SSH."""
import json
import re
import shlex
from uuid import uuid4

from . import core
from .deployment_transport import METADATA, RouterFiles

ACTIONS = {
    'apply': ('Apply', 'apply_vlanmgr', False),
    'apply-with-nodes': ('Apply + Nodes', 'executenodes_vlanmgr', True),
    'apply-nodes': ('Nodes only', 'executenodesonly_vlanmgr', True),
    'sync': ('Sync Nodes', 'sync_vlanmgr', True),
    'sync-settings': ('Sync settings only', 'syncsettings_vlanmgr', True),
    'rebuild-mac': ('Rebuild MAC Shield', 'macrefresh_vlanmgr', False),
}
COMMON_LOGS = {'manager': 'vlan_manager.log', 'boot': 'boot_wrap.log'}
WORKER_LOGS = {'worker-cli': 'cli.log', 'worker-vlan': 'vlan.log', 'worker-stdout': 'stdout.log'}
ROOT = '/tmp/mervlan_tmp'
LOG_LIMIT = 64 * 1024
NODE = re.compile(r'NODE(10|[1-9])')
TOKEN = re.compile(r'tools-[a-f0-9]{32}')

SAFE_READ = METADATA + r'''
safe_chain() {
    d=$1
    while [ -n "$d" ]; do
        [ ! -L "$d" ] && [ -d "$d" ] && [ -x "$d" ] || return 1
        d=${d%/*}
    done
}
safe_file() {
    safe_chain "${1%/*}" &&
        [ ! -L "$1" ] && [ -f "$1" ] && [ -r "$1" ] || return 1
    metadata=$(path_metadata "$1") || return 1
    set -- $metadata
    [ "$#" -eq 5 ] && [ "$5" = 1 ]
}
read_tail() {
    safe_chain "${1%/*}" || { echo unavailable; return; }
    if [ ! -e "$1" ] && [ ! -L "$1" ]; then echo missing; return; fi
    safe_file "$1" || { echo unavailable; return; }
    size=$(wc -c < "$1") || { echo unavailable; return; }
    if [ "$size" -gt 65536 ]; then echo truncated; else echo ok; fi
    tail -c 65536 "$1"
}
'''

NODE_APPLY = r'''
runs=/tmp/mervlan_tmp/results/node_runs
safe_chain "$runs" || { echo unavailable; exit; }
entries=$( (ls -1a "$runs" && echo @complete) | head -n 132 )
best=0
chosen=''
ended=''
while IFS= read -r entry; do
    case "$entry" in
      .|..) continue ;;
      @complete) ended=yes; break ;;
      ''|*[!0-9-]*|*-*-*) continue ;;
    esac
    case "$entry" in [0-9]*-[0-9]*) ;; *) continue ;; esac
    [ "${#entry}" -le 40 ] || continue
    record="$runs/$entry/node_$slot.status"
    safe_file "$record" || continue
    [ "$(wc -c < "$record")" -le 4096 ] || continue
    rank=$(head -c 4096 "$record" | awk -F= -v run="$entry" -v slot="$slot" '
      NF != 2 || seen[$1]++ {bad=1}
      {v[$1]=$2}
      END {
        if (bad || v["format_version"]!="1" || v["run_id"]!=run || v["node_id"]!=slot) exit 1
        s=v["started_epoch"]; e=v["completed_epoch"]; x=v["exit_code"]; t=v["state"]
        if (s!~/^[0-9]+$/ || e!~/^[0-9]+$/ || length(s)>12 || length(e)>12 || s+0<1) exit 1
        if (t=="started" && e=="0" && x=="" && v["pid"]~/^[0-9]+$/ && v["proc_start_time"]~/^[0-9]+$/)
          printf "%.0f", s+0
        else if (e+0>=s+0 && (t=="complete" && x=="0" || t=="failed" && x~/^[0-9]+$/ && length(x)<=3 && x+0>0 && x+0<=255))
          printf "%.0f", e+0
      }') || continue
    [ -n "$rank" ] || continue
    if [ "$rank" -gt "$best" ]; then best=$rank; chosen=$entry
    elif [ "$rank" -eq "$best" ]; then chosen=''; fi
done <<EOF
$entries
EOF
[ "$ended" = yes ] || { echo unavailable; exit; }
[ -n "$chosen" ] || { echo missing; exit; }
read_tail "$runs/$chosen/vlan.log"
'''


def _pinned(settings, role):
    router = RouterFiles(settings, role)
    if not router.target['fingerprint']:
        raise core.Refusal('Verify the selected router host key in Diagnostics first.')
    return router


def _worker_path(router, slot, log):
    index = f'{ROOT}/logs/node_workers/index.json'
    result = router._request(SAFE_READ + f'\nsafe_file {index} && head -c 32769 {index}\n',
                             limit=32770, seconds=6, isolated=True)
    if len(result) > 32768:
        raise ValueError('Worker index is too large.')
    value = json.loads(result)
    if value.get('format_version') != 1 or not isinstance(value.get('jobs'), list):
        raise ValueError('Unexpected worker index.')
    for job in value['jobs']:
        if not isinstance(job, dict) or job.get('phase') != 'sync' or job.get('node_id') != slot:
            continue
        name = job.get('job')
        if isinstance(name, str) and re.fullmatch(r'sync\.[0-9]{1,14}-[0-9]{1,14}', name):
            return f'{ROOT}/node_jobs/{name}/node_{slot}/{WORKER_LOGS[log]}'
    return None


def read_log(settings, role, log):
    if not isinstance(role, str) or not isinstance(log, str) or role not in settings['hosts']:
        raise core.Refusal('Choose an explicitly configured router and log.')
    node = NODE.fullmatch(role)
    common = COMMON_LOGS.get(log)
    if common:
        path = f'{ROOT}/logs/{common}'
    elif role == 'MAIN' and log == 'cli':
        path = f'{ROOT}/logs/cli_output.log'
    elif node and (log == 'apply' or log in WORKER_LOGS):
        path = None
    else:
        raise core.Refusal('Choose a supported log for the selected router.')
    router = _pinned(settings, 'MAIN' if log in WORKER_LOGS else role)
    try:
        if log in WORKER_LOGS:
            path = _worker_path(router, node[1], log)
            if path is None:
                return {'status': 'missing', 'text': ''}
        script = f'read_tail {shlex.quote(path)}\n' if path else f'slot={node[1]}\n' + NODE_APPLY
        output = router._request(SAFE_READ + script, limit=LOG_LIMIT + 32, seconds=6, isolated=True)
        status, _, text = output.partition(b'\n')
        if status in {b'ok', b'truncated', b'missing', b'unavailable'} and len(text) <= LOG_LIMIT:
            return {'status': status.decode('ascii'), 'text': text.decode('utf-8', 'replace').replace('\0', '\ufffd')}
    except (OSError, ValueError, AttributeError, RecursionError):
        pass
    return {'status': 'unavailable', 'text': ''}


def _action(action):
    if not isinstance(action, str) or action not in ACTIONS:
        raise core.Refusal('Choose a supported MAIN router action.')
    return ACTIONS[action]


def run_action(settings, action, target, acknowledged):
    _, event, nodes = _action(action)
    if acknowledged is not True:
        raise core.Refusal('Confirm the exact MAIN action.')
    if nodes and not any(NODE.fullmatch(role) for role in settings['hosts']):
        raise core.Refusal('Configure node devices first.')
    router = _pinned(settings, 'MAIN')
    expected = {key: router.target[key] for key in ('role', 'host', 'port', 'fingerprint')}
    if target != expected or type(target.get('port')) is not int:
        raise core.Refusal('The reviewed MAIN router identity changed. Reload devices.')
    token = 'tools-' + uuid4().hex
    dispatch = event + '_pgt_' + token.encode('ascii').hex()
    handler = '/jffs/addons/mervlan/functions/service-event-handler.sh'
    # The installed dispatch path owns MAIN role, mutual exclusion and action
    # completion. Redirect all three descriptors before returning to SSH.
    cmd = f'''
handler={handler}
config=/jffs/addons/mervlan/settings/settings.json
marker=/jffs/addons/mervlan/.is_node
safe_file "$handler" && [ -x "$handler" ] && safe_file "$config" &&
    [ ! -e "$marker" ] && [ ! -L "$marker" ] &&
    [ "$(wc -c < "$config")" -le 262144 ] &&
    [ "$(sed -n 's/^[[:space:]]*"IS_NODE"[[:space:]]*:[[:space:]]*"\\([01]\\)"[[:space:]]*,\\{{0,1\\}}[[:space:]]*$/\\1/p' "$config")" = 0 ] ||
    {{ echo refused; exit; }}
/bin/sh "$handler" {dispatch} </dev/null >/dev/null 2>&1 &
echo submitted
'''
    try:
        reply = router._request(SAFE_READ + cmd, limit=128, seconds=8, isolated=True)
    except OSError:
        reply = b''
    if reply == b'refused\n':
        raise core.Refusal('The installed event handler or live MAIN role could not be verified.')
    return {'status': 'submitted' if reply == b'submitted\n' else 'unknown', 'action': action, 'token': token}


def read_action(settings, action, token):
    _, event, _ = _action(action)
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise core.Refusal('Invalid action token.')
    router = _pinned(settings, 'MAIN')
    path = f'{ROOT}/progress/{token}.json'
    try:
        output = router._request(SAFE_READ + f'\nsafe_file {path} && head -c 16385 {path}\n',
                                 limit=16386, seconds=6, isolated=True)
        if len(output) <= 16384:
            value = json.loads(output)
            state = value.get('state')
            if (value.get('format_version') == 2 and value.get('token') == token
                    and value.get('action') == event
                    and state in ('starting', 'running', 'complete', 'failed', 'stale')):
                return {'status': state, 'token': token, 'action': action}
    except (OSError, ValueError, AttributeError, RecursionError):
        pass
    return {'status': 'unverified', 'token': token, 'action': action}
