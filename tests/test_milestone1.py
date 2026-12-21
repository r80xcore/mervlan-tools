"""Non-network milestone fixtures with real Ubuntu shell, local keys and stdio."""
import importlib.util
import io
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import time
import unittest
import zipfile
from unittest.mock import Mock, patch

from mervlan_tools import core, diagnostics, remote_client as rc, router_identity, router_transport as transport
from mervlan_tools.remote_gui_adapter import RemoteGuiBackend
from mervlan_tools.remote_session import Session, DIAGNOSTIC_OPERATIONS
from test_remote_gui_adapter import fixture_session
from test_remote_session import HELLO, frames, request
import test_remote_session

SSH = r'''#!/bin/sh
set -eu
text=$(cat)
printf 'SSH %s\n' "$*" >>"$M1_WIRE"
for option in StrictHostKeyChecking=yes IdentityAgent=none IdentitiesOnly=yes BatchMode=yes HostKeyAlias=mervlan-router; do
    case " $* " in *" $option "*) ;; *) exit 61;; esac
done
case "$text" in
    *reboot*|*"nvram set"*|*"iptables -A"*) exit 62;;
    *mervlan-router-probe-v1*)
        case "${M1_PROBE:-success}" in
            mismatch) echo 'REMOTE HOST IDENTIFICATION HAS CHANGED' >&2; exit 255 ;;
            denied) echo 'Permission denied (publickey).' >&2; exit 255 ;;
            offline) echo 'Connection refused' >&2; exit 255 ;;
            late) exit 255 ;;
            legacy) printf 'mervlan-router-probe-v1\nscp\ntar\nfind\n' ;;
            *) printf 'mervlan-router-probe-v1\ntar\nfind\n' ;;
        esac ;;
    *__MERVLAN_COLLECTION_OK__*) printf '__MERVLAN_COLLECTION_OK__\n' ;;
    *'p='*'exec tar'*)
        tar -cf - -C "$M1_FIXTURE" sample ;;
    *'p='*'settings/settings.json'*) exit 0 ;;
    *'p='*'syslog.log-1'*)
        [ "${M1_LOSS:-no}" = no ] || exit 255
        exit 42 ;;
    *'p='*'exit 42'*) exit 42 ;;
    *'exec cat'*) printf 'opaque fixture file\n' ;;
    *) printf 'captured fixture command\n' ;;
esac
'''
SCP = r'''#!/bin/bash
set -eu
[[ $1 == -O && $* == *StrictHostKeyChecking=yes* ]]
printf 'SCP %s\n' "$*" >>"$M1_WIRE"
printf 'opaque legacy fixture file\n' >"${@: -1}"
'''


@unittest.skipUnless(sys.platform.startswith('linux') and shutil.which('ssh-keygen'), 'Ubuntu OpenSSH fixture')
class MilestoneTests(unittest.TestCase):
    def setUp(self):
        fixture = test_remote_session.RemoteSessionTests('test_handshake_and_local_parity')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.base, self.backend = fixture.base, fixture.backend
        self.config = core.save_config({**fixture.config, 'data': str(self.base / 'new-private-data')})
        self.fake_bin = self.base / 'fake-bin'
        self.fake_bin.mkdir()
        self.wire = self.base / 'wire'
        (self.base / 'sample').write_text('Opaque fixture tree data')
        self.key = self.base / 'fixture-host-key'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(self.key)], check=True)
        kind, data, *_ = self.key.with_suffix('.pub').read_text().split()
        self.pin = rc.key_record(kind, data, rc.HOST_TYPES)
        scan = "#!/bin/sh\nprintf '%s\\n' '192.0.2.1 " + kind + " " + data + "'\n"
        for name, script in (('ssh', SSH), ('scp', SCP), ('ssh-keyscan', scan)):
            path = self.fake_bin / name
            path.write_text(script)
            path.chmod(0o700)
        env = patch.dict(os.environ, {'PATH': str(self.fake_bin) + os.pathsep + os.environ['PATH'],
                                      'M1_FIXTURE': str(self.base), 'M1_WIRE': str(self.wire),
                                      'XDG_CONFIG_HOME': str(self.base / 'client-settings')})
        env.start()
        self.addCleanup(env.stop)

    def enroll(self, role='MAIN'):
        settings = self.backend._router_settings(self.config)
        target = transport.endpoint(settings, role)
        return self.backend.pin_router(self.config, role, target, self.pin['fingerprint'])

    def session(self, *requests, config_write=False, allow_collect=False):
        result = io.BytesIO()
        server = Session(self.backend, io.BytesIO(frames(HELLO, *requests)), result,
                         allow_config_write=config_write, allow_router_collect=allow_collect)
        self.assertEqual(server.run(), 0)
        return [json.loads(line) for line in result.getvalue().splitlines()]

    def test_strict_pin_lifecycle_and_negative_probe(self):
        self.assertEqual(self.backend.probe_router(self.config, 'MAIN')['state'], 'untrusted')
        self.assertFalse(self.wire.exists())
        with self.assertRaises(core.Refusal):
            self.backend.probe_router(self.config, '-oProxyCommand=bad')
        discovered = self.backend.discover_router(self.config, 'MAIN')
        self.assertEqual(discovered['state'], 'unverified')
        self.assertFalse(transport.pins_directory().exists())
        with self.assertRaises(core.Refusal):
            self.backend.pin_router(self.config, 'MAIN', {**discovered['endpoint'], 'port': 22}, self.pin['fingerprint'])
        with self.assertRaises(core.Refusal):
            self.backend.pin_router(self.config, 'MAIN', discovered['endpoint'], 'SHA256:different')
        self.enroll()
        with self.assertRaises(core.Refusal):
            self.enroll()
        saved = transport.pin_path(discovered['endpoint'])
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        before = saved.read_bytes()
        for fixture, state in [('mismatch', 'key-mismatch'), ('denied', 'authentication-failed'),
                               ('offline', 'unreachable'), ('late', 'unknown'), ('success', 'authenticated')]:
            with self.subTest(state=state), patch.dict(os.environ, {'M1_PROBE': fixture}):
                self.assertEqual(self.backend.probe_router(self.config, 'MAIN')['state'], state)
        with patch.object(transport, 'bounded', side_effect=subprocess.TimeoutExpired('fixture', 1)):
            self.assertEqual(self.backend.probe_router(self.config, 'MAIN')['state'], 'timeout')
        self.assertEqual(saved.read_bytes(), before)
        trace = self.wire.read_text()
        self.assertIn('HostKeyAlgorithms=ssh-ed25519', trace)
        self.assertIn(' -l fixture 192.0.2.1 sh -s', trace)
        self.assertNotIn('accept-new', trace)
        self.fixture.profile.write_text(self.fixture.profile.read_text().replace('192.0.2.1', '192.0.2.99'))
        self.assertEqual(self.backend.probe_router(self.config, 'MAIN')['state'], 'untrusted')
        self.assertEqual(self.wire.read_text(), trace)

    def test_modern_capture_and_remote_legacy_partial_without_replay(self):
        self.enroll()
        with self.assertRaises(core.Refusal):
            self.backend.collect_router(self.config, ['MAIN'], 'evidence', '../bad', True)
        with self.assertRaises(core.Refusal):
            self.backend.collect_router(self.config, ['NODE1'], 'baseline', '', True)
        with self.assertRaises(core.Refusal):
            self.backend.collect_router(self.config, ['MAIN'], 'baseline', '', False)
        result = self.backend.collect_router(self.config, ['all'], 'baseline', '', True)
        self.assertEqual(result['status'], 'PASS')
        self.assertIn('MAIN', result.get('findings',{}), result.get('analysis_error'))
        folder = Path(result['devices'][0]['path'])
        self.assertTrue((folder / 'MAIN/raw/settings.json').is_file())
        self.assertTrue((folder / 'MAIN/raw/logs.tar').is_file())
        self.assertTrue((folder / 'MAIN/raw/mac_shield.db.missing.txt').is_file())
        self.assertTrue((folder / 'manifest.sha256.txt').is_file())
        verified = subprocess.run(['sha256sum', '-c', 'manifest.sha256.txt'], cwd=folder, capture_output=True)
        self.assertEqual(verified.returncode, 0)
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        profile = {**fixture_session()[0].profile, 'allow_router_collect': True, 'request_timeout': 30}
        argv = [sys.executable, '-m', 'mervlan_tools', 'remote-session', '--allow-router-collect']
        with patch.object(rc, 'ssh_argv', return_value=argv), patch.dict(os.environ, {'M1_PROBE': 'legacy', 'M1_LOSS': 'yes'}):
            adapter = RemoteGuiBackend.connect(profile, self.base / 'companion')
            try:
                self.assertEqual(adapter.probe_router(None, 'MAIN')['state'], 'authenticated')
                self.assertEqual(adapter.router_targets(None), self.backend.router_targets(self.config))
                phases = []
                remote = adapter.collect_router(None, ['MAIN'], 'evidence', 'read-only-example', True, phases.append)
                self.assertEqual(remote['status'], 'PARTIAL')
                self.assertTrue(any('CHECK:/tmp/syslog.log-1' in phase for phase in phases))
                remote_folder = Path(remote['devices'][0]['path'])
                self.assertFalse((remote_folder / 'MAIN/logs/syslog.log-1.missing.txt').exists())
                self.assertEqual(adapter.list_evidence(None), self.backend.list_evidence(self.config))
                self.assertEqual(len(adapter.list_evidence(None)['entries']), 2)
            finally:
                adapter.close()
        self.assertIn('SCP -O', self.wire.read_text())

    def test_archive_writer_and_independent_verifier_exclude_trust_data(self):
        fixture_state = self.fixture.root / 'private-state'
        fixture_state.mkdir(mode=0o700)
        trust = fixture_state / 'router-trust'
        trust.mkdir(mode=0o700)
        (trust / 'test-pin.json').write_text('private endpoint fixture')
        destination = self.base / 'light-fixture.zip'
        with patch.object(core, 'config_path', return_value=fixture_state / 'config.json'):
            core.archive(self.config, 'light', output=str(destination), privacy='shareable', acknowledged=True)
            result = core.verify_light(self.config, str(destination), privacy='shareable')
        with zipfile.ZipFile(destination) as archive:
            self.assertFalse(any('test-pin.json' in entry for entry in archive.namelist()))
        self.assertEqual(result['completeness'], 'PASS')

    def test_remote_lost_collection_result_has_unknown_outcome_without_replay(self):
        tool = self.base / 'lost-server.py'
        trail = self.base / 'requests.log'
        tool.write_text("""
import json, sys
from mervlan_tools.remote_session import READ_OPERATIONS, MAX_RESPONSE, MAX_REQUEST
r=json.loads(input())
print(json.dumps(dict(id=r['id'],type='result',result=dict(
    protocol=1,version='fixture',operations=[*READ_OPERATIONS,'router.collect'],
    archive_create=False,sequential=True,router_operations=False,
    max_response_bytes=MAX_RESPONSE,max_request_bytes=MAX_REQUEST))),flush=True)
r=json.loads(input())
with open(sys.argv[1],'a') as log:
    log.write(r['op']+'\\n')
""")
        profile = {**fixture_session()[0].profile, 'allow_router_collect': True, 'request_timeout': 5}
        # Validate the advertised capability against an old read-only profile.
        client = rc.RemoteBackend({**profile, 'allow_router_collect': False}, self.base / 'denied')
        with self.assertRaises(rc.ClientError):
            client._validate_hello(dict(protocol=1, sequential=True, router_operations=False,
                archive_create=False, version='fixture', operations=[*rc.READ_OPERATIONS,'router.collect'],
                max_request_bytes=rc.MAX_REQUEST, max_response_bytes=rc.MAX_RESPONSE))
        env = {'PYTHONPATH': str(core.TOOLS)}
        with patch.dict(os.environ, env), patch.object(rc, 'ssh_argv', return_value=[sys.executable, str(tool), str(trail)]):
            client = rc.RemoteBackend(profile, self.base / 'lost')
            client.connect()
            try:
                with self.assertRaises(rc.OutcomeUnknown):
                    client.collect_router(['MAIN'], 'baseline', '', True)
                self.assertEqual(client.state, 'failed')
                self.assertEqual(trail.read_text().splitlines(), ['router.collect'])
            finally:
                client.close()

    def test_scope_and_collection_permissions(self):
        replies = self.session(request(2, 'router.targets'), request(3, 'router.collect'),
                               request(4, 'router.pin'), request(5, 'shell.exec'),
                               request(6, 'router.probe', role='MAIN', command='no'))
        self.assertTrue(set(DIAGNOSTIC_OPERATIONS) <= set(replies[0]['result']['operations']))
        self.assertTrue(all(result['code'] == 'refused' for result in replies[2:]))
        self.assertFalse(self.wire.exists())
        self.assertEqual(self.backend.list_evidence(self.config)['entries'], [])
        (self.fixture.root / 'evidence').mkdir()
        with self.assertRaises(core.Refusal):
            diagnostics.evidence_directory({**self.config, 'data': str(self.fixture.root / 'evidence')}, self.fixture.root)

    def test_remote_profile_create_edit_stale_and_production_exclusion(self):
        destination = self.backend.private_profile_location(self.config)['path']
        other = self.base / 'extra.md'
        replies = self.session(request(2, 'profile.create', destination=str(other), acknowledged=True),
                               request(3, 'profile.create', destination=destination, acknowledged=True),
                               request(4, 'profile.inspect'), config_write=True)
        self.assertEqual(replies[1]['code'], 'refused')
        self.assertEqual(replies[2]['result']['profile_path'], destination)
        self.assertEqual(replies[3]['code'], 'refused')  # repository profile stays separate
        self.assertFalse(other.exists())
        original = self.fixture.profile.read_bytes()
        selected = {**self.config, 'profile_source': 'custom', 'profile': destination}
        self.config = core.save_config(selected)
        review = self.backend.inspect_private_profile(self.config)
        fields = {'SSH_USER': 'example', 'SSH_PORT': '2222', 'MAIN_ROUTER_HOST': '192.0.2.2',
                  'NODE3_HOST': '192.0.2.3', 'SSH_KEY_PATH': str(self.fixture.key)}
        edit = dict(destination=destination, changes=fields, sha256=review['sha256'],
                    identity=review['identity'], acknowledged=True)
        replies = self.session(request(2, 'profile.edit', **edit), request(3, 'profile.edit', **edit),
                               request(4, 'router.targets'), config_write=True)
        self.assertEqual(replies[1]['type'], 'result')
        self.assertEqual(replies[2]['code'], 'refused')
        self.assertEqual([row['role'] for row in replies[3]['result']['targets']], ['MAIN', 'NODE3'])
        self.assertEqual(self.fixture.profile.read_bytes(), original)
        self.assertEqual(Path(destination).stat().st_mode & 0o777, 0o600)

    def test_managed_retirement_refuses_references_and_stale_paths(self):
        result = router_identity.create_managed(self.config)
        path = Path(result['key_path'])
        review = self.backend.review_router_retirement(self.config, str(path))
        changed = core.save_config({**self.config, 'key': str(path)})
        with self.assertRaises(core.Refusal):
            self.backend.retire_router_identity(changed, review)
        self.config = core.save_config(self.config)
        with self.assertRaises(core.Refusal):
            self.backend.review_router_retirement(self.config, str(self.key))
        pub = path.with_suffix('.pub')
        pub.chmod(0o600)
        with self.assertRaises(core.Refusal):
            self.backend.retire_router_identity(self.config, review)
        review = self.backend.review_router_retirement(self.config, str(path))
        replies = self.session(request(2, 'router.retire', review=review, acknowledged=True), config_write=True)
        receipt = replies[1]['result']
        self.assertEqual(receipt['fingerprint'], review['fingerprint'])
        self.assertFalse(path.exists())
        self.assertTrue((Path(receipt['retired_path']) / path.name).exists())
        self.assertEqual(router_identity.list_managed()['keys'], [])

    def test_client_retirement_and_manual_revocation_preserve_other_authorizations(self):
        target = rc.managed_client_key('fixture')
        rc.create_identity(target, True)
        store = rc.ConnectionStore()
        p = {**fixture_session()[0].profile, 'name': 'fixture', 'key_path': target, 'pin': None}
        saved = store.save(p)
        with self.assertRaises(core.Refusal):
            rc.review_client_retirement(target, store)
        store.remove('fixture', saved)
        result = rc.revocation_command(target)
        command = result['command']
        self.assertNotIn('PRIVATE KEY', command)
        review = rc.review_client_retirement(target, store)
        receipt = rc.retire_client_identity(review, store)
        self.assertFalse(Path(target).exists())
        self.assertEqual(receipt['fingerprint'], result['fingerprint'])

        # Qualify the exact generated manual command in an isolated fake home
        # and a controlling PTY for its actual consent prompt.
        home = self.base / 'fake-ubuntu'
        folder = home / '.ssh'
        folder.mkdir(parents=True, mode=0o700)
        auth = folder / 'authorized_keys'
        retained = b'# comment\nssh-ed25519 unrelated alternate-key\n'
        original = retained + result['public_key'].encode() + b'\n'
        auth.write_bytes(original)
        auth.chmod(0o600)
        import pty
        pid, terminal = pty.fork()
        if pid == 0:
            os.execve('/bin/sh', ['/bin/sh', '-c', command], {**os.environ, 'HOME': str(home)})
        output = b''
        deadline = time.monotonic() + 8
        try:
            while time.monotonic() < deadline:
                if not select.select([terminal], [], [], max(0, deadline - time.monotonic()))[0]:
                    break
                try:
                    data = os.read(terminal, 4096)
                except OSError:
                    break
                if not data:
                    break
                output += data
                if b'Type REMOVE' in output:
                    os.write(terminal, b'REMOVE\n')
                    output = b''
        finally:
            os.close(terminal)
            _, status = os.waitpid(pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 0, output)
        self.assertEqual(auth.read_bytes(), retained)
        backups = list(folder.glob('authorized_keys.backup-*'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)

    def test_reboot_plan_and_fake_clock_runner(self):
        path = core.TOOLS / 'collection_agent' / 'reboot_qualification.sh'
        self.assertEqual(len(diagnostics.reboot_plan('matrix')['steps']), 11)
        self.assertEqual(diagnostics.reboot_plan('RUN07')['steps'][0]['delay_seconds'], 120)
        refused = subprocess.run(['bash', str(path), '--execute'], cwd=self.base, capture_output=True)
        self.assertEqual(refused.returncode, 3)
        self.assertFalse(self.wire.exists())
        fake = r'''
source "$1"
clock=1000
declare -A fake_dispatch=()
ROUTERS[MAIN]=fixture-main
ROUTERS[NODE1]=fixture-node
log() { :; }
date() {
    case "$1" in
        +%s) printf '%s\n' "$clock";;
        +%s.%N) printf '%s.000000000\n' "$clock";;
        *) printf 'day-%s\n' "$clock";;
    esac
}
sleep() { if [[ $1 == 0.2 ]]; then ((clock+=1)); else ((clock+=$1)); fi; }
probe_host() {
    local sent=${fake_dispatch[$1]:-0}
    ((sent == 0 || clock < sent + 5 || clock >= sent + 15))
}
start_reboot() {
    local role=$1
    LAST_DISPATCH_TOKEN="case-$role"
    fake_dispatch[${ROUTERS[$role]}]=$clock
    DISPATCH_STARTED[$LAST_DISPATCH_TOKEN]=$clock
    DISPATCH_STARTED_FLOAT[$LAST_DISPATCH_TOKEN]=$clock
    printf 'dispatch_%s=%s\n' "$role" "$clock"
}
confirm_reboot() { :; }
baseline() { printf 'BASELINE_AT=%s\n' "$clock"; }
run_sequence 'RUN04|MAIN|NODE1|20' || exit 1
run_sequence 'RUN02|MAIN|NODE1|0' 'RUN11|NODE1||0' || exit 1
'''
        run = subprocess.run(['bash', '-c', fake, 'fixture', str(path)], cwd=self.base,
                             capture_output=True, text=True, timeout=8)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('dispatch_MAIN=1000', run.stdout)
        self.assertIn('dispatch_NODE1=1020', run.stdout)
        self.assertIn('BASELINE_AT=1635', run.stdout)
        self.assertIn('dispatch_MAIN=1635', run.stdout)
        self.assertIn('dispatch_NODE1=1635', run.stdout)
        self.assertEqual(run.stdout.count('BASELINE_AT='), 3)
        self.assertFalse(self.wire.exists())


@unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt unavailable')
class MilestoneQtTests(unittest.TestCase):
    def test_real_worker_capability_busy_cancel_and_probe_result(self):
        from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QMessageBox
        from PySide6.QtCore import QSettings, QTimer
        from mervlan_tools.gui import Window
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        app = QApplication.instance() or QApplication([])
        session, settings, workspace, _ = fixture_session()
        session.capabilities['operations'] += list(DIAGNOSTIC_OPERATIONS)
        session.router_targets.return_value = {'targets': [
            {'role': 'MAIN', 'host': '192.0.2.1', 'port': 22, 'fingerprint': 'SHA256:fixture'}]}
        session.probe_router.return_value = {'endpoint': {'role': 'MAIN'}, 'state': 'timeout', 'capabilities': []}
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            desktop = Mock()
            desktop.preferences.return_value = QSettings(str(Path(tmp)/'client.ini'), QSettings.Format.IniFormat)
            window = Window(backend=RemoteGuiBackend(session, settings, workspace), desktop=desktop)

            def wait():
                limit = time.monotonic() + 5
                while window.worker is not None and time.monotonic() < limit:
                    app.processEvents()
                    time.sleep(.005)
                self.assertIsNone(window.worker)

            try:
                wait()
                self.assertFalse(window.diagnostic_buttons['router.collect'].isEnabled())
                self.assertFalse(window.template_btn.isEnabled())
                window.load_router_targets()
                self.assertFalse(window.diagnostic_buttons['router.probe'].isEnabled())
                wait()
                self.assertTrue(window.diagnostic_buttons['router.probe'].isEnabled())
                with patch('mervlan_tools.gui.detail_dialog') as detail:
                    window.probe_router()
                    wait()
                self.assertIn('timeout', window.router_status.text())
                detail.assert_called_once()
                window.backend.capabilities |= {'router.collect'}
                window.update_action_state()
                self.assertTrue(window.diagnostic_buttons['router.collect'].isEnabled())
                with patch.object(QInputDialog, 'getItem', return_value=('', False)):
                    window.diagnostic_buttons['router.collect'].click()
                session.collect_router.assert_not_called()

                # The actual Qt edit modal must close via QDialog.reject. The
                # worker finishes normally and sends no mutation after cancel.
                session.inspect_private_profile.return_value = {'profile_path': '/fixture/profile.md',
                    'fields': {'SSH_USER': 'example'}, 'sha256': 'hash', 'identity': 'review'}
                def close_modal():
                    dialog = app.activeModalWidget()
                    if isinstance(dialog, QDialog):
                        dialog.reject()
                    else:
                        QTimer.singleShot(5, close_modal)
                QTimer.singleShot(0, close_modal)
                window.edit_profile()
                wait()
                session.edit_private_profile.assert_not_called()
                self.assertIn('cancelled', window.footer.text())

                # A refusal terminates the real worker and restores controls.
                session.probe_router.side_effect = core.Refusal('fixture refusal')
                QTimer.singleShot(0, close_modal)
                window.probe_router()
                wait()
                self.assertIn('refused', window.footer.text())
                self.assertTrue(window.diagnostic_buttons['router.probe'].isEnabled())
            finally:
                window.close()
                wait()
