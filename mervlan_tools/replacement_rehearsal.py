"""Checked-file replacement with isolated MAIN and NODE fixtures."""

from pathlib import Path
import re
import subprocess
import tempfile

from . import core, deployment as dep
from .deployment_fixture import FixtureRouter

# Runtime subset supported by the toolkit mapping and present in the
# pre_v0.53.30-main normal Sync manifest. Settings JSON is projected by Sync.
NODE_FILES = frozenset("""
settings/var_settings.sh settings/log_settings.sh settings/lib_json.sh
settings/lib_identity.sh settings/lib_owner_lock.sh settings/lib_ssh_trust.sh
settings/lib_action_lock.sh settings/lib_debug.sh settings/lib_ssh.sh
settings/lib_ssid_filter.sh settings/lib_stp.sh settings/lib_mervqt.sh
settings/lib_node_jobs.sh settings/lib_action_ack.sh settings/lib_radio.sh
settings/lib_update_state.sh settings/lib_maintenance_recovery.sh
settings/lib_node_reconcile.sh settings/lib_settings_reconcile.sh
settings/lib_progress.sh settings/lib_action_progress.sh
settings/mac_shield_snapshot.sh settings/lib_br0_guard.sh
functions/mervlan_boot.sh functions/mervlan_boot_wrap.sh
functions/mervlan_manager.sh functions/mervlan_node_runner.sh
functions/post_apply_worker.sh functions/collect_local_clients.sh
functions/heal_event.sh functions/service-event-handler.sh functions/hw_probe.sh
functions/mervlan_trunk.sh functions/mervlan_wan.sh functions/mac_refresh.sh
functions/ssh_hostkey_probe.sh functions/settings_reconcile.sh
templates/mervlan_templates.sh EMERG/mervlan_full_cleanup.sh
""".split())


def local_only(config, root, protected=()):
    class CheckoutOnly:
        target = {'role': 'MAIN', 'fingerprint': None}

        @staticmethod
        def inspect(destinations, include_versions=False):
            return {path: {'state': 'absent'} for path in destinations}

    result = dep.Deployment(config, root, CheckoutOnly(), protected).compare(
        [*dep.MODES, dep.PREVIEW], include_versions=True)
    result['rows'] = [row for row in result['rows'] if row['local']['state'] == 'file']
    for row in result['rows']:
        row['remote'] = {'state': 'unknown'}
        row['status'] = 'checkout-only'
    return result


def review(config, root, keys, roles, protected=(), *, restore_originals=False):
    if (not isinstance(keys, list) or not 1 <= len(keys) <= dep.MAX_FILES
            or any(not isinstance(key, str) for key in keys)
            or len(set(keys)) != len(keys)):
        raise core.Refusal(f'Select 1–{dep.MAX_FILES} distinct mapped files for the rehearsal.')
    if (not isinstance(roles, list) or not roles or roles[0] != 'MAIN'
            or any(not isinstance(role, str) or not re.fullmatch(r'NODE(?:[1-9]|10)', role)
                   for role in roles[1:]) or len(set(roles)) != len(roles)):
        raise core.Refusal('Rehearsal scope must begin with MAIN and list distinct configured node roles.')
    snapshot = local_only(config, root, protected)
    inventory = {row['key']: row for row in snapshot['rows']}
    checkout = snapshot['checkout']
    rows = []
    for key in keys:
        row = inventory.get(key)
        if not row or row['local']['state'] != 'file':
            raise core.Refusal('Each checked file must be a tracked, readable mapped checkout file.')
        rows.append({field: row[field] for field in ('key', 'source', 'destination', 'local', 'mode')})
    if sum(row['local']['size'] for row in rows) > dep.MAX_BYTES:
        raise core.Refusal('Selected files exceed the rehearsal size limit.')
    selection = {'checkout': checkout, 'files': rows, 'roles': roles,
                 'main_only_files': [row['key'] for row in rows if row['key'] not in NODE_FILES],
                 'restore_originals': restore_originals, 'status': 'fixture-review'}
    return {**selection, 'id': dep.digest(dep.encode(selection))}


def run(config, root, keys, roles, reviewed, protected=(), progress=lambda message: None,
        *, restore_originals=False):
    current = review(config, root, keys, roles, protected, restore_originals=restore_originals)
    if current['id'] != reviewed:
        raise core.Refusal('The checkout, selected bytes or device scope changed. Review the rehearsal again.')
    rows = current['files']
    fixtures = []
    with tempfile.TemporaryDirectory(prefix='mervlan-rehearsal-') as tmp:
        folder = Path(tmp)
        try:
            for role in roles:
                selected = [row for row in rows if role == 'MAIN' or row['key'] in NODE_FILES]
                router = FixtureRouter()
                fixtures.append((role, selected, router))
                for row in selected:
                    original = router.path(row['destination'])
                    original.parent.mkdir(parents=True, exist_ok=True)
                    dep.write_new(original, b'fixture before-image\n')
                    original.chmod(row['mode'])
            # Back up and verify every before-image and candidate before replacing any fixture file.
            candidates = {}
            originals = {}
            for role, selected, router in fixtures:
                for index, row in enumerate(selected):
                    stem = f'{role}-{index}'
                    destination = row['destination']
                    expected = router.inspect([destination])[destination]
                    original = router.read(destination, expected)
                    source = dep.regular(root, row['source'])[1]
                    dep.Deployment._capture(folder, stem + '-original', original, expected)
                    dep.Deployment._capture(folder, stem + '-candidate', source, row['local'])
                    if row['key'].endswith('.sh'):
                        syntax = subprocess.run(['/bin/sh', '-n', str(folder / (stem + '-candidate'))],
                                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                                timeout=10)
                        if syntax.returncode:
                            raise core.Refusal(f"Shell syntax check failed for {row['key']}.")
                    originals[(role, index)] = expected
                    candidates[(role, index)] = stem + '-candidate'
            if review(config, root, keys, roles, protected, restore_originals=restore_originals)['id'] != reviewed:
                raise core.Refusal('Checkout changed during rehearsal preparation.')
            changes = replace_fixture_rows(
                fixtures, folder,
                lambda role, i, row: (candidates[(role, i)], originals[(role, i)], row['local'], row['mode']),
                progress)
            result = {'status': 'fixture-applied', 'review_id': reviewed, 'roles': roles, 'files': changes,
                      'main_only_files': current['main_only_files']}
            if any(row['status'] != 'verified' for row in changes):
                result['status'] = 'fixture-outcome-unknown'
            elif restore_originals:
                result.update(restore_fixture_rows(fixtures, folder, originals, progress))
            return result
        finally:
            for _, _, fixture in fixtures:
                fixture.close()


def replace_fixture_rows(fixtures, folder, replacement, progress):
    results = []
    stopped = False
    for role, selected, router in fixtures:
        progress(f'{role}: verifying checked fixture replacements')
        for index, row in enumerate(selected):
            destination = row['destination']
            if stopped:
                state = 'not-attempted'
            else:
                try:
                    name, before, expected, mode = replacement(role, index, row)
                    data = dep.regular(folder, name)[1]
                    if not dep.matches(data, expected):
                        raise core.Refusal('Reviewed fixture bytes changed before replacement.')
                    router._replace(destination, before, data, mode)
                    state = 'verified'
                except (OSError, core.Refusal):
                    # An error can occur after replacement but before readback.
                    state = 'unknown'
                    stopped = True
            results.append({'role': role, 'path': destination, 'status': state})
    return results


def restore_fixture_rows(fixtures, folder, originals, progress):
    current = {}
    try:
        # Keep fresh exact before-images of the replacement before restoring anything.
        for role, selected, router in fixtures:
            for index, row in enumerate(selected):
                destination = row['destination']
                live = router.inspect([destination])[destination]
                if (live['state'] != 'file' or live['mode'] != row['mode']
                        or live['sha256'] != row['local']['sha256']):
                    raise core.Refusal('Replacement does not match the reviewed candidate.')
                dep.Deployment._capture(folder, f'{role}-{index}-before-restore',
                                        router.read(destination, live), live)
                dep.Deployment._capture(folder, f'{role}-{index}-restore',
                                        dep.regular(folder, f'{role}-{index}-original')[1],
                                        originals[(role, index)])
                current[(role, index)] = live
    except (OSError, core.Refusal) as exc:
        return {'status': 'fixture-restore-refused', 'restore_reason': str(exc)}

    def restored(role, index, row):
        original = originals[(role, index)]
        return f'{role}-{index}-restore', current[(role, index)], original, original['mode']

    progress('Restoring verified originals in disposable fixtures')
    restored_files = replace_fixture_rows(fixtures, folder, restored, progress)
    status = ('fixture-restored' if all(row['status'] == 'verified' for row in restored_files)
              else 'fixture-restore-outcome-unknown')
    return {'status': status, 'restore_files': restored_files}
