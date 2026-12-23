"""Reviewed single-device replacement using pinned MerVLAN Repair admission."""

import re
import shlex
import tempfile
from pathlib import Path
from uuid import uuid4

from . import boot_recovery, core, deployment as dep
from .deployment_transport import INSPECT, PUBLIC, PUBLIC_PHYSICAL, SCRATCH_GUARD, valid_run

REPAIR = '/jffs/addons/mervlan/functions/update_mervlan_repair.sh'
JSON_LIB = '/jffs/addons/mervlan/settings/lib_json.sh'
# Exact v0.53.30 MAIN bootstrap and definitions inspected against the retained
# guarded R3 runner. General Update, Repair and recovery are separate actions.
REPAIR_SHA = '9e8ae42d680162101cd58ad7578f695d34c5f7cab41a74eee3769f62aa099288'  # pragma: allowlist secret
DEFINITIONS_SHA = '9f1f6db5e624bd9430150641f2098946f28bdd83c75d6ea8b0b4d66dcfc9c002'  # pragma: allowlist secret
JSON_SHA = 'c780ee7d999a62dac7f072e21a77650ba279b69cdd3d22b1a4599612e9508ec5'  # pragma: allowlist secret
EXCLUDED = frozenset(('install.sh', 'uninstall.sh', 'functions/update_mervlan_repair.sh',
                      'functions/mervlan_recover.sh', 'settings/lib_json.sh',
                      'settings/lib_maintenance_recovery.sh',
                      'settings/lib_action_lock.sh'))
# Existing members of the v0.53.30 Sync Nodes projection. Stateful settings
# and dependencies of the live guard remain outside the generic file path.
NODE_FILES = frozenset("""
settings/lib_owner_lock.sh settings/var_settings.sh settings/log_settings.sh settings/lib_identity.sh
settings/lib_debug.sh settings/lib_ssh.sh settings/lib_ssh_trust.sh settings/lib_ssid_filter.sh
settings/lib_stp.sh settings/lib_mervqt.sh settings/lib_node_jobs.sh settings/lib_action_ack.sh
settings/lib_radio.sh settings/lib_update_state.sh settings/lib_node_reconcile.sh
settings/lib_settings_reconcile.sh settings/lib_progress.sh settings/lib_action_progress.sh
settings/mac_shield_snapshot.sh settings/lib_br0_guard.sh functions/mervlan_boot.sh
functions/mervlan_boot_wrap.sh functions/mervlan_manager.sh functions/mervlan_node_runner.sh
functions/post_apply_worker.sh functions/collect_local_clients.sh functions/hw_probe.sh
functions/mervlan_trunk.sh functions/mervlan_wan.sh functions/mac_refresh.sh
functions/ssh_hostkey_probe.sh functions/settings_reconcile.sh templates/mervlan_templates.sh
""".split()) | {dep.SELFTEST}
MAX_BYTES = dep.MAX_BYTES
REFUSALS = {
    'boot-state': 'Failed-boot evidence or node identity changed. Compare again.',
    'resources': 'Router memory or free space failed the Repair preflight.',
    'transaction': 'An update or recovery transaction is unresolved or unverifiable.',
    'bootstrap': 'The router could not verify the maintenance bootstrap or its execution prerequisites.',
    'admission': 'The router is busy or its maintenance, transaction or runtime guards could not be verified.',
    'prepare': 'A staged candidate, original file, destination, ownership or shell syntax changed or failed validation.',
    'final-check': 'The router failed the final maintenance or file identity check before any replacement.',
}


def require_bootstrap(operation):
    target = operation.router.target
    if not target.get('fingerprint'):
        raise core.Refusal('Choose an independently pinned router.')
    if target['role'] == 'MAIN':
        required = {REPAIR: REPAIR_SHA, JSON_LIB: JSON_SHA}
    else:
        if not re.fullmatch(r'NODE(?:10|[1-9])', target['role']):
            raise core.Refusal('Unknown router role.')
        required = {JSON_LIB: JSON_SHA}
        node_repair(operation)
    live = operation.router.inspect(list(required))
    for path, digest in required.items():
        if live[path].get('sha256') != digest:
            raise core.Refusal(f'Installed maintenance dependency has no qualified identity: {path}.')


def node_repair(operation):
    try:
        meta, data = dep.regular(operation.root, REPAIR.removeprefix(dep.CANONICAL + '/'))
    except (OSError, core.Refusal) as exc:
        raise core.Refusal('NODE replacement requires the qualified Repair source in the checkout.') from exc
    if meta['sha256'] != REPAIR_SHA:
        raise core.Refusal('NODE replacement requires the exact qualified Repair checkout identity.')
    return data


def verify_rows(rows, *, role='MAIN'):
    if not 1 <= len(rows) <= dep.MAX_FILES:
        raise core.Refusal('Choose a bounded selection of mapped files.')
    for row in rows:
        key = row['key']
        source, dest = dep.live_mapping(key)
        remote = row['remote']
        if key in EXCLUDED:
            raise core.Refusal(f'Protected maintenance file. Use the MerVLAN Update workflow for {key}.')
        if role != 'MAIN' and key not in NODE_FILES and not (row.get('create') and dep.extension(key)):
            raise core.Refusal(f'Direct node replacement is unavailable for {key}.')
        if (row['source'], row['destination']) != (source, dest):
            raise core.Refusal(f'The reviewed deployment path does not match the mapping for {key}.')
        if remote['state'] == 'absent' and row.get('create') and key not in (dep.SETTINGS, dep.PREVIEW):
            continue
        if remote['state'] == 'absent':
            raise core.Refusal(f'No installed original to back up on {role} for {key}.')
        if remote['state'] != 'file':
            raise core.Refusal(f"Cannot verify the original on {role} for {key} ({remote['state']}).")
        if not {'uid', 'gid', 'mode'} <= remote.keys():
            raise core.Refusal(f'Cannot verify ownership or permissions on {role} for {key}.')
        if key == dep.PREVIEW and remote.get('physical_path') not in (PUBLIC, PUBLIC_PHYSICAL):
            raise core.Refusal('The served index path has no verified physical destination.')
    if len({r['destination'] for r in rows}) != len(rows):
        raise core.Refusal('Choose distinct live destinations.')


def restore_review(operation, backup_id, keys=None):
    require_bootstrap(operation)
    verified = dep.review_originals(operation.config, operation.root, backup_id)
    if verified['target'] != operation.router.target:
        raise core.Refusal('Backup device differs from the selected pinned router.')
    folder = dep.storage(operation.config, operation.root)
    plan = dep.receipt(folder, backup_id)['plan']
    verify_rows(plan['rows'], role=operation.router.target['role'])
    by_key = {row['key']: (index, row) for index, row in enumerate(plan['rows'])}
    if keys is None:
        keys = list(by_key)
    if (not isinstance(keys, list) or not keys or any(not isinstance(key, str) or key not in by_key for key in keys)
            or len(keys) != len(set(keys))):
        raise core.Refusal('Choose exact distinct paths from the verified backup.')
    selected = [by_key[key] for key in keys]
    current = operation.router.inspect([row['destination'] for _, row in selected])
    ready, unchanged, conflicts = [], [], []
    for index, row in selected:
        original = row['remote']
        if original['state'] == 'absent':
            continue  # Restoring originals never deletes newly created files.
        candidate = {**original, 'size': row['local']['size'], 'sha256': row['local']['sha256']}
        actual = current[row['destination']]
        if actual == original:
            unchanged.append(row['key'])
        elif actual == candidate:
            ready.append({**row, 'index': index, 'current': actual})
        else:
            conflicts.append(row['key'])
    review = {'backup_id': backup_id, 'plan_id': plan['id'], 'target': verified['target'], 'rows': ready,
              'created': [row['key'] for _,row in selected if row.get('create')],
              'keys': keys, 'already_original': unchanged, 'conflicts': conflicts}
    if ready and not conflicts and verified['target']['role'].startswith('NODE'):
        token = boot_recovery.review(operation.router, [row['key'] for row in ready])
        if token:
            review['boot_recovery'] = token
    return {**review, 'id': dep.digest(dep.encode(review))}


def matching_call(function, *values):
    return shlex.join([function, *(str(value) for value in values)])


def transaction_script(run, files, node_id=None, recovery=None, repair_data=None):
    if not valid_run(run):
        raise core.Refusal('Invalid private staging identifier.')
    lines = []
    for i, (row, current, expected, _) in enumerate(files):
        if current.get('state') == 'absent':
            if not row.get('create') or row['key'] in (dep.SETTINGS, dep.PREVIEW):
                raise core.Refusal('Creation was not reviewed.')
            current = dict(size='absent', sha256='-', mode=row['mode'], uid=0, gid=0)
        physical = current.get('physical_path', '-')
        args = (i, row['destination'], physical, current['size'], current['sha256'],
                format(current['mode'], 'o'), current['uid'], current['gid'],
                expected['size'], expected['sha256'], 'shell' if row['source'].endswith('.sh') else 'data')
        lines.append(args)
    prechecks = ''.join(matching_call('tk_prepare', *args) + ' || exit 1\n' for args in lines)
    publishes = ''.join(matching_call('tk_publish', *args) + ' || exit 1\n' for args in lines)
    readback = ''.join(matching_call('tk_match', dest, physical, size, digest, mode, uid, gid)
                       + ' || exit 1\n'
                       for _, dest, physical, _, _, mode, uid, gid, size, digest, _ in lines)
    settings_checks = settings_validation(files, node_id)
    if node_id is not None and not re.fullmatch(r'(?:10|[1-9])', node_id):
        raise core.Refusal('Invalid expected node identity.')
    # SCRATCH_GUARD enters and validates the private root before the transaction.
    run = './' + run.rsplit('/', 1)[1]
    repair = REPAIR if node_id is None else f'{run}/{dep.MAX_FILES}'
    initial = f'tk_run={run}\ntk_repair={repair}\ntk_json={JSON_LIB}\ntk_node={node_id or ""}\n'
    guard = GUARD
    if recovery:
        if not node_id or not files or any(row['source'] not in boot_recovery.FILES for row, *_ in files):
            raise core.Refusal('Invalid node boot recovery selection.')
        extra = boot_recovery.guard(recovery, repair_data, REPAIR_SHA, dep.digest)
        guard = guard.replace('tk_phase=admission', extra + '''
tk_phase=boot-state
tk_boot_ok && tk_role_ok || exit 1
tk_phase=admission''')
    return (SCRATCH_GUARD + INSPECT + initial + guard + 'tk_phase=prepare\n' + prechecks + settings_checks
            + '\n' + PUBLISH + publishes + 'sync && tk_idle || exit 1\n'
            + readback + ('tk_settings_alias || exit 1\n' if settings_checks else '') + 'tk_complete=1\n')


def settings_validation(files, node_id):
    settings = '/jffs/addons/mervlan/settings/settings.json'
    if not any(row['destination'] == settings for row, _, _, _ in files):
        return ''
    if node_id is not None or len(files) != 1:
        raise core.Refusal('Settings require a separate MAIN-only transaction.')
    return r'''
tk_settings_alias() {
    local tk_web
    tk_web=$(readlink -f /www/user/mervlan 2>/dev/null) || return 1
    case "$tk_web" in /www/user/mervlan|/tmp/var/wwwext/mervlan) ;; *) return 1 ;; esac
    safe_chain "$tk_web/settings" && [ -L "$tk_web/settings/settings.json" ] &&
        [ "$(readlink -f "$tk_web/settings/settings.json")" = /jffs/addons/mervlan/settings/settings.json ]
}
tk_settings_alias && (
    [ "$(tk_hash "$tk_json")" = '@JSON@' ] && . "$tk_json" &&
        json_validate_file "$tk_run/0"
) || exit 1
'''.replace('@JSON@', JSON_SHA)


# The R3 runner sourced exactly the trusted Repair declarations before the
# dispatch trap. Reuse that ownership and admission rather than a toolkit lock.
GUARD = r'''
tk_owned=0
tk_started=0
tk_complete=0
tk_dirs=
tk_phase=bootstrap
tk_hash() {
    tk_digest=$(openssl dgst -sha256 <"$1") || return 1
    printf '%s\n' "${tk_digest##* }"
}
tk_exit() {
    trap - 0
    trap '' HUP INT TERM
    tk_released=1
    if [ "$tk_owned" = 1 ]; then release >&2 || tk_released=0; fi
    for tk_dir in $tk_dirs; do
        scratch_owned "$tk_dir" || continue
        rm -f "$tk_dir/file" && rmdir "$tk_dir" || :
    done
    if scratch_owned "$tk_run"; then
        rm -f "$tk_run"/admission "$tk_run"/[0-9]* && rmdir "$tk_run" || :
    fi
    if [ "$tk_complete" = 1 ] && [ "$tk_released" = 1 ]; then
        printf 'complete\n'
    elif [ "$tk_started" = 0 ] && [ "$tk_released" = 1 ]; then
        printf 'refused %s\n' "$tk_phase"
    else
        printf 'incomplete\n'
    fi
    exit 0
}
trap tk_exit 0
trap 'exit 1' HUP INT TERM
[ "$uid" = 0 ] && scratch_owned "$tk_run" || exit 1
set -- $(inspect "$tk_repair")
[ "${1:-}" = file ] && [ "${3:-}" = @REPAIR@ ] || exit 1
set -- $(inspect "$tk_json")
[ "${1:-}" = file ] && [ "${3:-}" = @JSON@ ] || exit 1
(set -C; umask 077; sed '/^trap cleanup 0$/,$d' "$tk_repair" > "$tk_run/admission") || exit 1
[ "$(tk_hash "$tk_run/admission")" = @DEFINITIONS@ ] &&
    /bin/sh -n "$tk_run/admission" && busybox sh -n "$tk_run/admission" || exit 1
. "$tk_run/admission"
test_roots_valid && [ "$MERV_BASE" = /jffs/addons/mervlan ] || exit 1
tk_role_ok() (
    tk_settings="$MERV_BASE/settings/settings.json"
    safe_chain "${tk_settings%/*}" && regular "$tk_settings" &&
        [ "$(tk_hash "$tk_json")" = @JSON@ ] || exit 1
    . "$tk_json" && json_validate_file "$tk_settings" || exit 1
    if grep -q '"General"[[:space:]]*:' "$tk_settings"; then
        tk_role=$(json_get_section_value General IS_NODE "$tk_settings") || exit 1
        [ -z "$tk_node" ] || tk_id=$(json_get_section_value General NODE_ID "$tk_settings") || exit 1
    else
        tk_role=$(json_get_flag IS_NODE '' "$tk_settings") || exit 1
        [ -z "$tk_node" ] || tk_id=$(json_get_flag NODE_ID '' "$tk_settings") || exit 1
    fi
    if [ -z "$tk_node" ]; then
        [ "$tk_role" = 0 ]
    else
        [ "$tk_role" = 1 ] || exit 1
        [ "$tk_id" = "$tk_node" ] || exit 1
        for tk_swap in "${MERV_BASE%/*}"/mervlan_backups/.mervlan.new.* \
            "${MERV_BASE%/*}"/mervlan_backups/.mervlan.old.*; do
            standalone_state_absent "$tk_swap" || exit 1
        done
    fi
)
tk_idle() {
    local blocker= tk_lock tk_handoff tk_prior
    owner_ok && sequential_state_clear && prior_transactions_clear &&
        admission_runtime_owners && [ -z "$blocker" ] || return 1
    for tk_lock in "$MERV_REPAIR_LEGACY_LOCK_ROOT/client_collect.lock" \
        "$MERV_REPAIR_LEGACY_LOCK_ROOT/execute_nodes.lock" "$MERV_REPAIR_LEGACY_LOCK_ROOT/sync_nodes.lock" \
        "$MERV_REPAIR_LEGACY_LOCK_ROOT/observation/request.lock" \
        "${MERV_BASE%/*}/mervlan_state/ssh_trust/state.lock"; do
        standalone_state_absent "$tk_lock" && standalone_state_absent "$tk_lock.mutation" || return 1
    done
    for tk_handoff in "$MERV_REPAIR_LEGACY_LOCK_ROOT/dhcp_hold/handoffs/"* \
        "$MERV_REPAIR_LEGACY_LOCK_ROOT/dhcp_hold/handoffs/".[!.]* \
        "$MERV_REPAIR_LEGACY_LOCK_ROOT/dhcp_hold/handoffs/"..?*; do
        exists "$tk_handoff" || continue
        [ -d "$tk_handoff" ] && [ ! -L "$tk_handoff" ] &&
            regular "$tk_handoff/ready" && regular "$tk_handoff/handoff_state" &&
            [ "$(cat "$tk_handoff/ready")" = 1 ] &&
            [ "$(cat "$tk_handoff/handoff_state")" = completed ] || return 1
    done
    for tk_prior in "${MERV_BASE%/*}"/mervlan-r3b-r4-backup.* \
        "${MERV_BASE%/*}"/mervlan-r3b-final-t2-backup.* \
        "${MERV_BASE%/*}"/mervlan-r3c-backup.*; do
        exists "$tk_prior" || continue
        scratch_owned "$tk_prior" && regular "$tk_prior/deployment.state" || return 1
        case "$(cat "$tk_prior/deployment.state")" in
            committed|rolled-back) ;;
            *) return 1 ;;
        esac
    done
    scan_processes >&2 && owner_ok && tk_role_ok
}
tk_match() {
    local tk_logical=$1 tk_physical=$2 tk_size=$3 tk_sha=$4 tk_mode=$5 tk_uid=$6 tk_gid=$7
    if [ "$tk_size" = absent ]; then
        [ "$(inspect "$tk_logical")" = absent ]
        return $?
    fi
    set -- $(inspect "$tk_logical")
    [ "$#" -ge 7 ] && [ "$1 $2 $3" = "file $tk_size $tk_sha" ] &&
        [ "${4#0} $5 $6 $7 ${8:--}" = "$tk_mode $tk_uid $tk_gid 1 $tk_physical" ]
}
tk_prepare() {
    local tk_i=$1 tk_logical=$2 tk_physical=$3 tk_dest tk_dir
    shift 3
    tk_dest=$tk_physical
    [ "$tk_dest" != - ] || tk_dest=$tk_logical
    tk_match "$tk_logical" "$tk_physical" "$1" "$2" "$3" "$4" "$5" || return 1
    tk_match "$tk_run/$tk_i" - "$6" "$7" 600 "$uid" "$(awk '$1 == "Gid:" {print $5}' /proc/self/status)" ||
        return 1
    tk_dir=${tk_dest%/*}/.mervlan-tools-${tk_run##*/}-$tk_i
    (umask 077; mkdir "$tk_dir") && scratch_owned "$tk_dir" || return 1
    tk_dirs="$tk_dirs $tk_dir"
    if [ "$1" = absent ]; then
        (umask 077; set -C; : > "$tk_dir/file") &&
            chmod "$3" "$tk_dir/file" || return 1
    else
        cp -p "$tk_dest" "$tk_dir/file" || return 1
    fi
    cat "$tk_run/$tk_i" > "$tk_dir/file" &&
        tk_match "$tk_dir/file" - "$6" "$7" "$3" "$4" "$5" || return 1
    [ "$8" != shell ] || { /bin/sh -n "$tk_dir/file" && busybox sh -n "$tk_dir/file"; }
}
tk_boot_ok() { return 0; }
tk_phase=resources
preflight 'Checking replacement resources' >&2 || exit 1
tk_phase=transaction
sequential_state_clear || exit 1
tk_phase=admission
acquire_with_wait >&2 || exit 1
tk_owned=1
tk_idle || exit 1
'''.replace('@REPAIR@', REPAIR_SHA).replace('@DEFINITIONS@', DEFINITIONS_SHA).replace('@JSON@', JSON_SHA)

PUBLISH = r'''
tk_publish() {
    local tk_i=$1 tk_logical=$2 tk_physical=$3 tk_dest tk_dir
    shift 3
    tk_dest=$tk_physical
    [ "$tk_dest" != - ] || tk_dest=$tk_logical
    tk_dir=${tk_dest%/*}/.mervlan-tools-${tk_run##*/}-$tk_i
    owner_ok && { [ -z "$tk_node" ] || tk_role_ok; } && tk_match "$tk_logical" "$tk_physical" "$1" "$2" "$3" "$4" "$5" &&
        tk_match "$tk_dir/file" - "$6" "$7" "$3" "$4" "$5" || return 1
    tk_boot_ok || exit 1
    tk_started=1
    if [ "$1" = absent ]; then
        # Link into the existing parent using the intended basename. No -f,
        # so a concurrent creator always wins. Remove our private link first.
        mv "$tk_dir/file" "$tk_dir/${tk_dest##*/}" || return 1
        ln "$tk_dir/${tk_dest##*/}" "${tk_dest%/*}/" || {
            rm -f "$tk_dir/${tk_dest##*/}"
            return 1
        }
        rm -f "$tk_dir/${tk_dest##*/}" || return 1
    else
        mv -f "$tk_dir/file" "$tk_dest" || return 1
    fi
    tk_match "$tk_logical" "$tk_physical" "$6" "$7" "$3" "$4" "$5" || return 1
    printf 'verified %s\n' "$tk_i"
}
tk_phase=final-check
preflight 'Rechecking replacement resources' >&2 && tk_idle || exit 1
'''


def transfer_and_publish(operation, backup_id, identity, files, recovery=None):
    folder = dep.storage(operation.config, operation.root, create=True)
    role = operation.router.target['role']
    repair = None if role == 'MAIN' else node_repair(operation)
    total = sum(len(file[3]) for file in files) + (len(repair) if repair is not None else 0)
    if total > MAX_BYTES:
        raise core.Refusal('Live replacement exceeds the reviewed byte limit.')
    path = Path(tempfile.mkdtemp(prefix='live-', dir=folder))
    run = dep.SCRATCH + '/stage-' + uuid4().hex
    receipt = {'id': path.name, 'plan_id': identity, 'backup_id': backup_id,
               'target': operation.router.target, 'scratch': run,
               'paths': [row['destination'] for row, _, _, _ in files],
               'status': 'incomplete', 'verified': []}
    if recovery:
        receipt['boot_recovery'] = recovery
    dep.write_new(path / 'intent.json', dep.encode(receipt))
    try:
        operation.router.start_stage(run, total)
        if repair is not None:
            operation.router.stage_file(run, dep.MAX_FILES, repair)
        for i, (_, _, expected, data) in enumerate(files):
            if not dep.matches(data, expected):
                raise core.Refusal('Candidate changed since review.')
            destination = operation.router.stage_file(run, i, data)
            checked = operation.router.inspect([destination])[destination]
            if (checked.get('mode') != 0o600 or checked.get('uid') != operation.router.owner
                    or checked.get('sha256') != expected['sha256'] or checked.get('size') != expected['size']):
                raise core.Refusal('Staged bytes or ownership could not be verified.')
    except (OSError, core.Refusal) as exc:
        receipt.update(status='staging-failed', reason=str(exc))
    else:
        try:
            script = (transaction_script(run, files) if repair is None
                      else transaction_script(run, files, node_id=role[4:], recovery=recovery, repair_data=repair))
            raw = operation.router._request(script, seconds=180, isolated=True)
            lines = raw.decode('ascii').splitlines()
            verified = []
            for line in lines[:-1]:
                if not re.fullmatch(r'verified [0-9]{1,2}', line) or int(line.split()[1]) != len(verified):
                    break
                verified.append(receipt['paths'][len(verified)])
            receipt['verified'] = verified
            if len(verified) == len(files) and lines == [f'verified {i}' for i in range(len(files))] + ['complete']:
                receipt['status'] = 'verified'
            elif len(lines) == 1 and lines[0].startswith('refused ') and lines[0][8:] in REFUSALS:
                receipt.update(status='refused', reason=REFUSALS[lines[0][8:]])
            else:
                receipt['status'] = 'outcome-unknown'
        except (OSError, ValueError, IndexError):
            receipt['status'] = 'outcome-unknown'
    dep.write_new(path / 'receipt.json', dep.encode(receipt))
    return receipt


def publish_batch(operation, backup_id, reviewed, files, recovery):
    settings = [f for f in files if f[0]['destination'] == dep.CANONICAL + '/' + dep.SETTINGS]
    runtime = [f for f in files if f not in settings]
    if not settings or not runtime:
        return transfer_and_publish(operation, backup_id, reviewed, files, recovery)
    first = transfer_and_publish(operation, backup_id, reviewed, runtime)
    if first['status'] != 'verified':
        return {**first, 'settings_status': 'skipped'}
    second = transfer_and_publish(operation, backup_id, reviewed, settings)
    return {**second, 'runtime_id': first['id'], 'runtime_status': first['status'],
            'settings_status': second['status'], 'paths': first['paths'] + second['paths'],
            'verified': first['verified'] + second['verified']}


def apply(operation, plan, reviewed):
    require_bootstrap(operation)
    reviewed = boot_recovery.confirmed(plan, reviewed)
    plan = operation.revalidate(plan, reviewed)
    verify_rows(plan['rows'], role=operation.router.target['role'])
    backup = operation.backup(plan, reviewed)
    folder = operation.verify_backup(plan, backup['id'])
    files = [(row, row['remote'], row['local'], dep.regular(folder, f'candidate-{i}')[1])
             for i, row in enumerate(plan['rows'])]
    return publish_batch(operation, backup['id'], reviewed, files, plan.get('boot_recovery'))


def restore(operation, backup_id, reviewed, keys=None):
    review = restore_review(operation, backup_id, keys)
    reviewed = boot_recovery.confirmed(review, reviewed)
    if review['id'] != reviewed or not review['rows'] or review['conflicts']:
        raise core.Refusal('Restore needs an exact current review without conflicting router files.')
    storage = dep.storage(operation.config, operation.root, create=True)
    folder = storage / backup_id
    before = Path(tempfile.mkdtemp(prefix='restore-', dir=storage))
    dep.write_new(before / 'intent.json', dep.encode({'backup_id': backup_id, 'review': review}))
    files = []
    for row in review['rows']:
        index = row['index']
        current = operation.router.read(row['destination'], row['current'])
        operation._capture(before, f'before-{index}', current, row['current'])
        original = dep.regular(folder, f'original-{index}')[1]
        files.append((row, row['current'], row['remote'], original))
    result = publish_batch(operation, backup_id, reviewed, files, review.get('boot_recovery'))
    dep.write_new(before / 'receipt.json', dep.encode({**result, 'id': before.name, 'live_id': result['id']}))
    return result
