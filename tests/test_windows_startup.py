"""Disposable Windows startup fixtures; no network, OS changes or SSH contact."""
import hashlib
import io
import tempfile
import unittest
import zipfile
import sys
import windows_launcher
from pathlib import Path
from unittest.mock import Mock, patch

from mervlan_tools import remote_client as rc, windows_startup as ws


class WindowsStartupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'client'
        self.dest = self.root / 'runtimes' / ws.RUNTIME_NAME
        self.ask = Mock(return_value=True)
        self.notify = Mock()

    def suite(self, path):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.mkdir(mode=0o700, parents=True)
        for name in rc.RUNTIME_TOOLS:
            (path / (name + '.exe')).write_bytes(b'fixture')
        return path

    def run_setup(self, **kwargs):
        return ws.ensure_runtime(self.ask, self.notify, root=self.root, **kwargs)

    def zip_bytes(self, extra=None):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as archive:
            for name in rc.RUNTIME_TOOLS:
                archive.writestr('OpenSSH-Win64/' + name + '.exe', b'fixture')
            archive.writestr('OpenSSH-Win64/LICENSE.txt', b'notice')
            if extra:
                archive.writestr(extra, b'bad')
        return buf.getvalue()

    def test_known_old_system_version(self):
        self.assertTrue(ws.system_version_needs_review('OpenSSH_for_Windows_9.5p2, LibreSSL 3.8.2'))
        self.assertTrue(ws.system_version_needs_review('unknown'))
        self.assertFalse(ws.system_version_needs_review('OpenSSH_for_Windows_10.4p1'))
        self.assertFalse(ws.system_version_needs_review('OpenSSH_for_Windows_9.9p1'))

    def test_existing_explicit_runtime_preserved(self):
        selected = self.suite(self.root / 'old-release-folder')
        rc.set_runtime(selected, self.root)
        with patch.object(rc, 'runtime_info', return_value={'version':'OpenSSH_for_Windows_10.4p1'}), patch.object(ws, 'download_runtime') as dl:
            self.assertTrue(self.run_setup())
        self.ask.assert_not_called(); dl.assert_not_called()
        self.assertEqual(rc.runtime_preference(self.root), selected)

    def test_recent_system_no_setup(self):
        with patch.object(rc, 'runtime_info', return_value={'version':'OpenSSH_for_Windows_10.4p1'}), patch.object(ws, 'download_runtime') as dl:
            self.assertTrue(self.run_setup())
        self.ask.assert_not_called(); dl.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_old_system_decline_no_changes(self):
        self.ask.return_value = False
        with patch.object(rc, 'runtime_info', return_value={'version':'OpenSSH_for_Windows_9.5p2'}), patch.object(ws, 'download_runtime') as dl:
            self.assertFalse(self.run_setup())
        self.assertIn('9.5p2', self.ask.call_args.args[1]); dl.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_missing_runtime_download_selected_and_reused(self):
        with patch.object(rc, 'runtime_info', side_effect=rc.ClientError('missing')), patch.object(ws, 'download_runtime', side_effect=self.suite) as dl:
            self.assertTrue(self.run_setup())
        dl.assert_called_once_with(self.dest)
        self.assertEqual(rc.runtime_preference(self.root), self.dest)
        self.ask.reset_mock()
        with patch.object(rc, 'runtime_info', return_value={'version':'OpenSSH_for_Windows_10.4p1'}), patch.object(ws, 'download_runtime') as dl:
            self.assertTrue(self.run_setup())
        self.ask.assert_not_called(); dl.assert_not_called()

    def test_download_failure_preserves_broken_explicit_preference(self):
        old = self.suite(self.root / 'old')
        rc.set_runtime(old, self.root)
        (old / 'ssh.exe').unlink()
        before = (self.root / 'openssh-runtime.txt').read_bytes()
        with patch.object(ws, 'download_runtime', side_effect=rc.ClientError('download failed')):
            self.assertFalse(self.run_setup())
        self.assertEqual((self.root / 'openssh-runtime.txt').read_bytes(), before)
        self.assertIn('download failed', self.notify.call_args.args[1])

    def test_existing_managed_folder_requires_consent(self):
        self.suite(self.dest)
        self.ask.return_value = False
        with patch.object(ws, 'download_runtime') as dl:
            self.assertFalse(self.run_setup(force=True))
            self.assertIsNone(rc.runtime_preference(self.root))
            self.ask.return_value = True
            self.assertTrue(self.run_setup(force=True))
        self.assertEqual(rc.runtime_preference(self.root), self.dest)
        dl.assert_not_called()

    def test_verified_download_and_no_overwrite(self):
        payload = self.zip_bytes()
        with patch.object(ws, 'RUNTIME_SHA256', hashlib.sha256(payload).hexdigest()), patch.object(ws.urllib.request, 'urlopen', return_value=io.BytesIO(payload)) as fetch:
            self.assertEqual(ws.download_runtime(self.dest), self.dest)
            self.assertEqual((self.dest/'LICENSE.txt').read_bytes(), b'notice')
            with self.assertRaisesRegex(rc.ClientError, 'already exists'):
                ws.download_runtime(self.dest)
        fetch.assert_called_once_with(ws.RUNTIME_URL, timeout=30)
        self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])

    def test_bad_checksum_and_zip_path_refused_without_publication(self):
        payload = self.zip_bytes()
        with patch.object(ws.urllib.request, 'urlopen', return_value=io.BytesIO(payload)):
            with self.assertRaisesRegex(rc.ClientError, 'SHA-256 mismatch'):
                ws.download_runtime(self.dest)
        self.assertFalse(self.dest.exists())
        payload = self.zip_bytes('../unsafe.exe')
        with patch.object(ws, 'RUNTIME_SHA256', hashlib.sha256(payload).hexdigest()), patch.object(ws.urllib.request, 'urlopen', return_value=io.BytesIO(payload)):
            with self.assertRaisesRegex(rc.ClientError, 'Unexpected OpenSSH ZIP member'):
                ws.download_runtime(self.dest)
        self.assertFalse(self.dest.exists())
        self.assertEqual(list(self.dest.parent.iterdir()), [])

    def test_incomplete_cached_runtime_not_replaced(self):
        self.dest.mkdir(mode=0o700, parents=True)
        (self.dest / 'keep.txt').write_bytes(b'keep')
        with patch.object(ws, 'download_runtime') as dl:
            self.assertFalse(self.run_setup(force=True))
        self.assertEqual((self.dest/'keep.txt').read_bytes(), b'keep')
        self.assertIsNone(rc.runtime_preference(self.root))
        dl.assert_not_called(); self.ask.assert_not_called()

    def test_normal_source_or_frozen_launcher_runs_setup_before_gui(self):
        calls = []
        with patch.object(sys, 'platform', 'win32'), patch.object(sys, 'argv', ['launcher']), \
             patch.object(ws, 'windows_prompt', side_effect=lambda: calls.append('setup') or False), \
             patch('mervlan_tools.cli.launch_gui', side_effect=lambda **kw: calls.append(kw) or 0):
            self.assertEqual(windows_launcher.main(), 0)
        self.assertEqual(calls, ['setup', {'remote': True}])

    def test_download_helper_does_not_open_workspace(self):
        with patch.object(sys, 'platform', 'win32'), patch.object(sys, 'argv', ['launcher', '--portable-ssh']), \
             patch.object(ws, 'windows_prompt', return_value=True) as setup, \
             patch('mervlan_tools.cli.launch_gui') as gui:
            self.assertEqual(windows_launcher.main(), 0)
        setup.assert_called_once_with(force=True); gui.assert_not_called()

    def test_check_does_not_run_setup_or_open_workspace(self):
        with patch.object(sys,'platform','win32'), patch.object(sys,'argv',['launcher','--diagnostics']), \
             patch.object(ws,'show_report',return_value=1) as report, patch.object(ws,'windows_prompt') as setup, \
             patch('mervlan_tools.cli.launch_gui') as gui:
            self.assertEqual(windows_launcher.main(),1)
        report.assert_called_once_with()
        setup.assert_not_called()
        gui.assert_not_called()

    def test_offline_diagnostics_uses_sanitized_versions(self):
        with patch.object(rc,'runtime_preference',return_value=None), \
             patch.object(rc,'runtime_info',return_value={'version':'OpenSSH_for_Windows_10.4p1 private-host'}), \
             patch.object(ws,'qt_runtime',return_value='6.9'),patch('struct.calcsize',return_value=8):
            ok,text=ws.startup_report()
        self.assertTrue(ok)
        self.assertIn('10.4p1',text)
        self.assertNotIn('private-host',text)

    def test_offline_diagnostics_handles_broken_installation(self):
        with patch.object(rc,'runtime_preference',side_effect=rc.ClientError('private-path')), \
             patch.object(ws,'qt_runtime',side_effect=ImportError('private-path')), \
             patch.object(ws,'download_runtime') as download:
            ok,text=ws.startup_report()
        self.assertFalse(ok)
        self.assertIn('Prepare-Windows.cmd',text)
        self.assertIn('connection editor',text)
        self.assertNotIn('private-path',text)
        download.assert_not_called()

if __name__ == '__main__':
    unittest.main()
