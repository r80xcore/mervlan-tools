"""Regression tests for Block 2 medium/portability/edge-case audit fixes."""
import io
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from mervlan_tools import cli, diagnostics, remote_client as rc, windows_startup as ws

try:
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QApplication, QMessageBox, QVBoxLayout, QWidget
    HAS_QT = True
except Exception:
    HAS_QT = False

ROOT = Path(__file__).resolve().parents[1]


class Block2NonGuiTests(unittest.TestCase):
    def test_ensure_runtime_passes_root_to_runtime_info(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(rc, 'runtime_preference', return_value=root / 'r') as pref:
                with mock.patch.object(rc, 'runtime_info', return_value={'version': 'OpenSSH_for_Windows_10.4p1'}) as info:
                    ok = ws.ensure_runtime(lambda *a: False, lambda *a: None, root=root)
        self.assertTrue(ok)
        pref.assert_called_once_with(root)
        info.assert_called_once_with(root=root)

    def test_remote_shutdown_handles_windows_cleanup_errors(self):
        backend = rc.RemoteBackend.__new__(rc.RemoteBackend)
        backend._stop = mock.Mock()
        backend._threads = []
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.terminate.side_effect = PermissionError('exiting')
        proc.wait.side_effect = [subprocess.TimeoutExpired('ssh', 2), subprocess.TimeoutExpired('ssh', 2)]
        proc.kill.side_effect = PermissionError('denied')
        proc.stdin = mock.Mock()
        proc.stdout = mock.Mock()
        proc.stderr = mock.Mock()
        proc.stdin.close.side_effect = OSError('closed')
        backend.proc = proc
        tmp = mock.Mock()
        tmp.cleanup.side_effect = PermissionError('file in use')
        backend._tmp = tmp

        backend._shutdown()
        self.assertIsNone(backend.proc)
        self.assertIsNone(backend._tmp)

    def test_diagnostics_collector_handles_value_error_and_kills_pg_unconditionally(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with mock.patch('os.killpg') as killpg:
                # Print >4096 bytes without a newline so _collector hits ValueError.
                code = diagnostics._collector(
                    ['python3', '-c', 'import sys; sys.stdout.write("x" * 5000); sys.stdout.flush()'],
                    folder, None, time.monotonic() + 5, str(folder),
                )
            self.assertEqual(code, 1)
            self.assertTrue((folder / 'collector.log').is_file())
            self.assertIn('Unexpected collector progress output.', (folder / 'collector.log').read_text())
            killpg.assert_called_once()

    def test_interactive_menu_handles_eof_cleanly(self):
        with mock.patch('sys.stdin.isatty', return_value=True):
            with mock.patch('builtins.input', side_effect=EOFError):
                with mock.patch('sys.stdout', io.StringIO()):
                    self.assertEqual(cli.interactive(), 0)

    def test_launch_gui_combines_repo_and_local_in_either_order(self):
        for args in (['--repo', '/tmp/some repo', '--local', '--help'],
                     ['--local', '--repo', '/tmp/some repo', '--help'],
                     ['--repo=/tmp/some repo', '--profile=/tmp/p.md', '--local', '--help']):
            proc = subprocess.run(['sh', str(ROOT / 'launch-gui.sh'), *args],
                                  capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, msg=f'args={args} stderr={proc.stderr}')
            self.assertIn('--local', proc.stdout)


@unittest.skipUnless(HAS_QT, 'PySide6 not installed')
class Block2GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_workspace_controller_does_not_shadow_qobject_and_prompts_unsaved_on_local_and_disconnect(self):
        from mervlan_tools.workspace_gui import WorkspaceController
        self.assertFalse(issubclass(WorkspaceController, QObject))

        ctrl = WorkspaceController(self.app, local_allowed=True)
        active = mock.Mock()
        active.remote = True
        active.worker = None
        active.router_actions_page.action = None
        active._closing_remote = False
        active.config = {'repo': '/a'}
        active.draft_settings.return_value = {'repo': '/b'}
        ctrl.active = active

        with mock.patch('mervlan_tools.workspace_gui.QMessageBox.question', return_value=QMessageBox.StandardButton.No) as ask:
            self.assertFalse(ctrl.open_local())
            self.assertFalse(ctrl.disconnect())
        self.assertEqual(ask.call_count, 2)
        ctrl.launcher.close()

    def test_router_actions_load_disabled_when_unsupported_and_clears_stale_prompt_and_respects_switch(self):
        from mervlan_tools.router_actions_gui import RouterActionsPage
        win = QWidget()
        win.remote = True
        win.backend = mock.Mock()
        win.backend.supports.side_effect = lambda op: op in ('router.action', 'router.settings-review', 'router.logs', 'router.targets')
        win.worker = None
        win._closing_remote = False
        win._switch_pending = False
        win.footer = mock.Mock()
        win.load_router_targets = lambda: None

        page = RouterActionsPage(win, QVBoxLayout(win))
        page.update_state()
        self.assertEqual(page.action_status.text(), 'Load devices to select a pinned MAIN.')
        page.set_targets({'MAIN': {'role': 'MAIN', 'host': '10.0.0.1', 'port': 22, 'fingerprint': 'SHA256:abc'}})
        self.assertEqual(page.action_status.text(), '')
        self.assertTrue(page.load.isEnabled())

        # Simulate remote disconnect: router.targets no longer supported.
        win.backend.supports.side_effect = lambda op: False
        page.update_state()
        self.assertFalse(page.load.isEnabled())

        # tick() must not start work while _switch_pending is True.
        win._switch_pending = True
        page.follow.setChecked(True)
        with mock.patch.object(page, 'refresh_log') as refresh:
            page.tick()
            refresh.assert_not_called()

        page.timer.stop()
        win.close()

    def test_window_does_not_shadow_qwidget_actions(self):
        from mervlan_tools.gui import Window
        self.assertTrue(callable(Window.actions))


if __name__ == '__main__':
    unittest.main()
