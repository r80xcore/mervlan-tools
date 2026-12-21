"""Checked replacements and trust reuse run with disposable data only."""
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from mervlan_tools import core, deployment, replacement_rehearsal as rehearsal, router_transport as trust
from mervlan_tools.backend import LocalBackend
from mervlan_tools.deployment_fixture import FixtureRouter
from mervlan_tools.deployment_transport import INSPECT, metadata
from mervlan_tools.remote_client import HOST_TYPES, key_record
from mervlan_tools.remote_session import Session
from test_milestone3 import wait_for_worker
from test_remote_client import encoded
from test_remote_session import HELLO, frames, request


class TrustReuseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        mock_home = patch.object(Path, 'home', return_value=home)
        mock_home.start()
        self.addCleanup(mock_home.stop)
        self.file = home / '.ssh' / 'known_hosts'
        self.file.parent.mkdir(mode=0o700)
        self.file.touch(mode=0o600)
        self.config = home / 'settings/config.json'
        env = patch.dict(os.environ, {'MERVLAN_TOOLS_CONFIG': str(self.config)})
        env.start()
        self.addCleanup(env.stop)
        self.settings = {'hosts': {'MAIN': 'fixture.invalid'}, 'port': 2222}
        self.target = trust.endpoint(self.settings, 'MAIN')
        self.public = 'ssh-ed25519 ' + encoded()
        self.pin = key_record('ssh-ed25519', encoded(), HOST_TYPES)

    def test_exact_saved_key_and_stale_refusal_without_discovery(self):
        self.file.write_text('fixture.invalid ' + self.public + '\n')
        self.assertEqual(trust.known_hosts_pins(self.target), [])
        self.file.write_text('[fixture.invalid]:2222 ' + self.public + '\n')
        with patch.object(trust, 'discover', side_effect=AssertionError('unexpected network discovery')):
            self.assertEqual(trust.known_hosts_pins(self.target), [self.pin])
            with self.assertRaises(core.Refusal):
                trust.enroll(self.settings, 'MAIN', self.target, 'SHA256:different', existing_only=True)
            result = trust.enroll(self.settings, 'MAIN', self.target, self.pin['fingerprint'], existing_only=True)
            self.assertEqual(result['saved'], self.pin)
            self.assertEqual(trust.read_pin(self.target), self.pin)
            with self.assertRaises(core.Refusal):
                trust.enroll(self.settings, 'MAIN', self.target, self.pin['fingerprint'], existing_only=True)

    def test_protocol_import_is_gated_and_requires_exact_acknowledgement(self):
        self.file.write_text('[fixture.invalid]:2222 ' + self.public + '\n')
        message = request(2, 'router.pin-known-host', role='MAIN', endpoint=self.target,
                          fingerprint=self.pin['fingerprint'], acknowledged=True)
        for allowed, expected in ((False, 'error'), (True, 'result')):
            with self.subTest(allowed=allowed):
                sink = io.BytesIO()
                backend = LocalBackend()
                with patch.object(backend, '_router_settings', return_value=self.settings):
                    session = Session(backend, io.BytesIO(frames(HELLO, message)), sink, allow_config_write=allowed)
                    self.assertEqual(session.run(), 0)
                replies = [json.loads(line) for line in sink.getvalue().splitlines()]
                self.assertEqual(replies[-1]['type'], expected)
                self.assertEqual(trust.read_pin(self.target), self.pin if allowed else None)

    def test_hash_revocation_wildcards_and_unsafe_file(self):
        token = '[fixture.invalid]:2222'
        record = f'{token} {self.public}\n'
        self.file.write_text(f'* {self.public}\n')
        self.assertEqual(trust.known_hosts_pins(self.target), [])
        self.file.write_text(record + '@revoked ' + record)
        self.assertEqual(trust.known_hosts_pins(self.target), [])
        self.file.write_text(record)
        subprocess.run(['ssh-keygen', '-H', '-f', self.file], check=True, capture_output=True)
        self.assertEqual(trust.known_hosts_pins(self.target), [self.pin])
        self.file.chmod(0o666)
        self.assertEqual(trust.known_hosts_pins(self.target), [])


class ReplacementTests(unittest.TestCase):
    keys = ['functions/mac_refresh.sh', 'functions/save_settings.sh']

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'functions').mkdir()
        for key in self.keys:
            (self.root / key).write_text('#!/bin/sh\n# File: example.sh || version="0.72.4"\n')
        self.git('init', '-q')
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=f@example.invalid', 'commit', '-qm', 'fixture')
        self.config = core.DEFAULTS.copy()

    def git(self, *args):
        return subprocess.run(['git', '-C', self.root, *args], check=True, capture_output=True).stdout

    def test_exact_replacements_on_main_and_node_subset(self):
        roles = ['MAIN', 'NODE1', 'NODE2']
        review = rehearsal.review(self.config, self.root, self.keys, roles)
        self.assertEqual(review['main_only_files'], [self.keys[1]])
        self.assertEqual(review['files'][0]['local']['version'], '0.72.4')
        result = rehearsal.run(self.config, self.root, self.keys, roles, review['id'])
        expected = [('MAIN', key) for key in self.keys] + [(role, self.keys[0]) for role in roles[1:]]
        self.assertEqual([(row['role'], row['path'].removeprefix(deployment.CANONICAL + '/'))
                          for row in result['files']], expected)
        self.assertTrue(all(row['status'] == 'verified' for row in result['files']))
        self.assertEqual(self.git('status', '--porcelain'), b'')
        review = rehearsal.review(self.config, self.root, self.keys, ['MAIN'])
        result = rehearsal.run(self.config, self.root, self.keys, ['MAIN'], review['id'])
        self.assertEqual({row['role'] for row in result['files']}, {'MAIN'})

    def test_stale_review_and_failure_stop_propagation(self):
        roles = ['MAIN', 'NODE1']
        review = rehearsal.review(self.config, self.root, self.keys, roles)
        (self.root / self.keys[0]).write_text('changed')
        with self.assertRaises(core.Refusal):
            rehearsal.run(self.config, self.root, self.keys, roles, review['id'])
        review = rehearsal.review(self.config, self.root, self.keys, roles)
        with patch.object(FixtureRouter, '_replace', side_effect=OSError('lost readback')) as replace:
            result = rehearsal.run(self.config, self.root, self.keys, roles, review['id'])
        self.assertEqual(result['status'], 'fixture-outcome-unknown')
        self.assertEqual([row['status'] for row in result['files']], ['unknown', 'not-attempted', 'not-attempted'])
        replace.assert_called_once()

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'optional PySide6 unavailable')
    def test_gui_checkout_rehearsal_uses_node_choice_and_exact_review(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QMessageBox
        from mervlan_tools.desktop import LocalDesktop
        from mervlan_tools.gui import Window

        app = QApplication.instance() or QApplication([])
        (self.root / 'install.sh').touch()
        (self.root / 'www').mkdir()
        (self.root / 'www/index.html').touch()
        self.git('add', '.')
        backend = LocalBackend(str(self.root))
        settings = self.root / 'fixture-config/config.json'
        with patch.dict(os.environ, {'MERVLAN_TOOLS_CONFIG': str(settings),
                                     'MERVLAN_PROJECT_ROOT': '', 'MERVLAN_SSH_PROFILE': ''}):
            window = Window(backend=backend, desktop=LocalDesktop())
            try:
                wait_for_worker(self, app, window)
                candidate = {'state': 'file', 'size': 25, 'version': '0.53.30-dev', 'sha256': 'x'}
                observation = {'state': 'file', 'size': 24, 'version': '0.53.29-dev', 'sha256': 'y'}
                row = {'key': 'www/index.html', 'source': 'www/index.html', 'destination': '/fixture/index.html',
                       'status': 'changed', 'eligible': False, 'local': candidate, 'remote': observation}
                window.show_router_targets({'targets': [
                    {'role': 'MAIN', 'host': 'fixture.invalid', 'port': 22, 'fingerprint': 'fixture'}]})
                window.show_deployment_comparison({'rows': [row], 'target': {'role': 'MAIN'},
                                                  'checkout': {'branch': 'fixture', 'head': 'fixture'}})
                item = next(window.deployment_rows())
                self.assertEqual(item.text(2), '0.53.30-dev')
                self.assertEqual(item.text(3), '0.53.29-dev')
                window.check_deployment_differences()
                self.assertEqual(window.checked_deployment_keys(), ['www/index.html'])
                self.assertFalse(window.deploy_controls['deployment.backup'].isEnabled())
                with patch('mervlan_tools.gui.detail_dialog') as blocked:
                    window.plan_deployment()
                    self.assertIn('permissions and ownership unavailable', blocked.call_args.args[2])
                window.deploy_checkout.click()
                wait_for_worker(self, app, window)
                for item in window.deployment_rows():
                    row = item.data(0, Qt.ItemDataRole.UserRole)
                    if row['key'] in self.keys:
                        item.setCheckState(0, Qt.CheckState.Checked)
                self.assertTrue(window.deploy_rehearse.isEnabled())
                with (patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes),
                      patch.object(backend, '_replacement_roles', return_value=['MAIN', 'NODE1']) as roles,
                      patch.object(window, 'confirm_operation', return_value=True) as confirm,
                      patch('mervlan_tools.gui.detail_dialog') as result):
                    window.deploy_rehearse.click()
                    wait_for_worker(self, app, window)
                    self.assertEqual(roles.call_count, 2)
                    self.assertTrue(all(call.args[1] for call in roles.call_args_list))
                    self.assertIn('MAIN, NODE1', confirm.call_args.args[1])
                    outcome = json.loads(result.call_args.args[2])
                    self.assertEqual(outcome['status'], 'fixture-applied')
                    self.assertEqual([row['role'] for row in outcome['files']], ['MAIN', 'MAIN', 'NODE1'])
            finally:
                if window.worker:
                    window.worker.wait()
                    app.processEvents()
                window.close()
                app.processEvents()

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'optional PySide6 unavailable')
    def test_deployment_device_switch_clears_review_and_resizes_table_both_ways(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from mervlan_tools.desktop import LocalDesktop
        from mervlan_tools.gui import STYLE, Window

        app = QApplication.instance() or QApplication([])
        (self.root / 'install.sh').touch()
        (self.root / 'www').mkdir()
        (self.root / 'www/index.html').touch()
        backend = LocalBackend(str(self.root))
        settings = self.root / 'fixture-config/config.json'
        targets = [{'role': role, 'host': role.lower() + '.invalid', 'port': 22, 'fingerprint': role}
                   for role in ('MAIN', 'NODE1')]
        with patch.dict(os.environ, {'MERVLAN_TOOLS_CONFIG': str(settings),
                                     'MERVLAN_PROJECT_ROOT': '', 'MERVLAN_SSH_PROFILE': ''}):
            window = Window(backend=backend, desktop=LocalDesktop())
            window.setStyleSheet(STYLE)
            window.show()
            try:
                wait_for_worker(self, app, window)
                window.nav.setCurrentRow(3)
                with patch.object(backend, 'router_targets', return_value={'targets': targets}) as load:
                    window.deploy_load_devices.click()
                    wait_for_worker(self, app, window)
                load.assert_called_once()
                self.assertEqual(window.deploy_devices.currentData(), 'MAIN')
                self.assertEqual(window.deploy_devices.count(), 2)
                self.assertEqual(window.router_choices.count(), 3)
                window.deploy_selection = 'MAIN'
                window.deploy_review = {'main': 'reviewed'}
                window.deploy_receipt = 'main-backup'
                window.deploy_devices.setCurrentIndex(window.deploy_devices.findData('NODE1'))
                self.assertIsNone(window.deploy_review)
                self.assertIsNone(window.deploy_receipt)
                self.assertEqual(window.router_choices.currentData(), 'MAIN')
                self.assertFalse(window.deploy_controls['deployment.stage'].isEnabled())
                node = {'rows': [], 'target': {'role': 'NODE1'}, 'checkout': {'branch': 'fixture', 'head': 'fixture'}}
                with patch.object(backend, 'compare_deployment', return_value=node) as compare:
                    window.deploy_controls['deployment.compare'].click()
                    wait_for_worker(self, app, window)
                compare.assert_called_once_with(window.config, 'NODE1')
                with patch.object(backend, 'router_targets', return_value={'targets': targets}):
                    window.deploy_load_devices.click()
                    wait_for_worker(self, app, window)
                self.assertEqual(window.deploy_devices.currentData(), 'NODE1')
                original = window.deploy_tree.height()
                handle = window.deploy_resize
                center = handle.rect().center()
                QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=center)
                QTest.mouseMove(handle, center + QPoint(0, 100))
                QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=center)
                self.assertGreater(window.deploy_tree.height(), original)
                QTest.keyClick(handle, Qt.Key.Key_Up)
                self.assertEqual(window.deploy_tree.height(), original + 60)
                QTest.keyClick(handle, Qt.Key.Key_Down)
                self.assertEqual(window.deploy_tree.height(), original + 100)
            finally:
                if window.worker:
                    window.worker.wait()
                    app.processEvents()
                window.close()
                app.processEvents()

    def test_public_html_rehearses_replacement_and_original_readback(self):
        (self.root / 'www').mkdir()
        (self.root / 'www/index.html').write_text('<!-- index.html version="0.53.30-dev" -->\n')
        self.git('add', '.')
        keys = [deployment.PREVIEW, 'www/index.html']
        roles = ['MAIN', 'NODE1']
        review = rehearsal.review(self.config, self.root, keys, roles, restore_originals=True)
        self.assertEqual([row['destination'] for row in review['files']],
                         [deployment.PUBLIC, deployment.CANONICAL + '/www/index.html'])
        self.assertTrue(all(row['local']['version'] == '0.53.30-dev' for row in review['files']))
        with self.assertRaises(core.Refusal):
            rehearsal.run(self.config, self.root, keys, roles, review['id'])
        restored = rehearsal.run(self.config, self.root, keys, roles, review['id'], restore_originals=True)
        self.assertEqual(restored['status'], 'fixture-restored')
        self.assertEqual(restored['restore_files'], restored['files'])
        self.assertEqual([row['role'] for row in restored['restore_files']], ['MAIN', 'MAIN'])

    def test_html_version_and_protected_reason_with_no_router_stat(self):
        (self.root / 'www').mkdir()
        path = self.root / 'www/index.html'
        path.write_text('   <!-- index.html version="0.53.30-dev" -->\n')
        path.chmod(0o640)
        link = self.root / 'served'
        link.symlink_to(path.parent, target_is_directory=True)
        script = ("stat() { return 1; }\n" + INSPECT + f"\ninspect '{path}' version\n"
                  f"inspect '{link / 'index.html'}' version\n")
        for command in [['/bin/sh']] + ([['busybox', 'sh']] if shutil.which('busybox') else []):
            result = subprocess.run(command, input=script, text=True, capture_output=True, check=True)
            actual, protected = map(metadata, result.stdout.splitlines())
            self.assertEqual(actual['version'], '0.53.30-dev')
            self.assertEqual(actual['mode'], 0o640)
            self.assertEqual((actual['uid'], actual['gid']), (path.stat().st_uid, path.stat().st_gid))
            self.assertEqual(deployment.comparison_status(actual, actual, 0o644), 'metadata-mismatch')
            self.assertEqual(protected['reason'], 'A parent directory is a symbolic link.')

    def test_fixed_public_path_is_the_only_alias_exception(self):
        logical = self.root / 'www/user/mervlan'
        physical = self.root / 'tmp/var/wwwext/mervlan'
        logical.parent.mkdir(parents=True)
        physical.mkdir(parents=True)
        logical.symlink_to(physical, target_is_directory=True)
        served = physical / 'index.html'
        served.write_text('<!-- index.html version="0.53.30-dev" -->\n')
        script = INSPECT.replace('/www/user/mervlan', str(logical)).replace(
            '/tmp/var/wwwext/mervlan', str(physical))

        def inspect():
            result = subprocess.run(['/bin/sh'], input=script + f"\ninspect '{logical}/index.html' version\n",
                                    text=True, capture_output=True, check=True)
            return metadata(result.stdout.strip().replace(str(physical), '/tmp/var/wwwext/mervlan'))

        actual = inspect()
        self.assertEqual(actual['version'], '0.53.30-dev')
        self.assertEqual(actual['physical_path'], '/tmp/var/wwwext/mervlan/index.html')
        hardcopy = physical / 'another.html'
        hardcopy.hardlink_to(served)
        self.assertEqual(inspect()['state'], 'protected')
        logical.unlink()
        logical.symlink_to(self.root, target_is_directory=True)
        self.assertEqual(inspect()['reason'], 'The served WebUI does not resolve to an approved MerVLAN location.')

    def test_script_versions_in_dash_and_busybox(self):
        path = self.root / self.keys[0]
        shells = [['/bin/sh']] + ([['busybox', 'sh']] if shutil.which('busybox') else [])
        for command in shells:
            for header, version in (('# File: example.sh || version="0.63"', '0.63'),
                                    ('# File: example.sh || version: 0.53   #', '0.53'),
                                    ('# MerVLAN Update manager, version 0.6.', '0.6'),
                                    ('VERSION_NOT_A_HEADER=0.4', None)):
                with self.subTest(command=command, header=header):
                    path.write_text('#!/bin/sh\n' + header + '\n')
                    output = subprocess.run(command, input=INSPECT + f"\ninspect '{path}' version\n",
                                            text=True, capture_output=True, check=True).stdout.strip()
                    self.assertEqual(metadata(output).get('version'), version)
                    row = rehearsal.local_only(self.config, self.root)['rows']
                    actual = next(item['local'] for item in row if item['key'] == self.keys[0])
                    self.assertEqual(actual.get('version'), version)

    def test_static_asset_versions_match_checkout_and_router(self):
        inspector = deployment.Deployment(self.config, self.root, None)
        paths = {
            'www/help.html': '  <!-- help.html version="0.52" -->\r\n',
            'www/view_logs.html': '<!-- view_logs.html version="0.52" -->\n',
            'www/vlan_form_style.css': '/* vlan_form_style.css version="0.52" */\n',
        }
        shells = [['/bin/sh']] + ([['busybox', 'sh']] if shutil.which('busybox') else [])
        for command in shells:
            for source, header in paths.items():
                with self.subTest(command=command, source=source):
                    path = self.root / source
                    path.parent.mkdir(exist_ok=True)
                    for data, version in ((header, '0.52'),
                                          (header.replace(path.name, 'other.file'), None),
                                          (header + header.replace('0.52', '0.53'), None)):
                        path.write_bytes(data.encode('ascii'))
                        output = subprocess.run(command, input=INSPECT + f"\ninspect '{path}' version\n",
                                                text=True, capture_output=True, check=True).stdout.strip()
                        self.assertEqual(metadata(output).get('version'), version)
                        actual = inspector._local(source, paths, include_versions=True)
                        self.assertEqual(actual.get('version'), version)
