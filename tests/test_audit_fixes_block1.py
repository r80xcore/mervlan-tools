"""Regression tests for Block 1 high/critical audit fixes."""
import io
import json
import unittest
from unittest import mock

from mervlan_tools import cli, live_replacement, parity_check, remote_client as rc, remote_session
from mervlan_tools.remote_gui_adapter import RemoteGuiBackend

try:
    from PySide6.QtWidgets import QApplication, QMessageBox, QVBoxLayout, QWidget
    HAS_QT = True
except Exception:
    HAS_QT = False


class Block1ProtocolAndCliTests(unittest.TestCase):
    def test_docs_preview_in_client_ops_and_parity_check(self):
        self.assertIn('docs.preview', rc.CLIENT_OPS)
        hello_ops = ['config.get', 'workspace.get', 'archive.list', 'archive.verify-light',
                     'docs.preview', 'router.identity-guide']
        backend = rc.RemoteBackend.__new__(rc.RemoteBackend)
        backend.profile = {'allow_archive_create': False}
        caps = backend._validate_hello({'protocol': 1, 'sequential': True, 'version': '0.013',
                                        'operations': hello_ops, 'archive_create': False,
                                        'router_operations': False,
                                        'max_request_bytes': rc.MAX_REQUEST,
                                        'max_response_bytes': rc.MAX_RESPONSE})
        self.assertIn('docs.preview', caps['operations'])

        # Verify parity_check accepts docs.preview in read-only capabilities.
        cfg = {'repo': '/r'}
        ws = {'context': {'repo_status': 'ready'}}
        inv = {'entries': [{'path': '/a.zip', 'deletable': False}], 'warnings': [], 'locations': []}
        local = mock.Mock()
        local.load_config.return_value = cfg
        local.configuration_paths.return_value = {'config_path': '/c', 'default_data': '/d'}
        local.workspace.return_value = ws
        local.list_audits.return_value = inv

        class FakeRemote:
            def __init__(self, profile):
                self.capabilities = {'protocol': 1, 'version': '0.013', 'router_operations': False,
                                     'archive_create': False, 'operations': hello_ops}
                self.state = 'connected'
            def __enter__(self): return self
            def __exit__(self, *a): self.state = 'disconnected'
            def load_config(self): return {'configuration': cfg, 'config_path': '/c', 'default_data': '/d'}
            def workspace(self): return ws
            def list_audits(self): return inv

        report = parity_check.compare(local, FakeRemote, {'host': '127.0.0.1'})
        self.assertEqual(report['checks']['read_only_capabilities'], 'PASS')
        self.assertEqual(report['status'], 'PASS')

    def test_candidate_list_returns_dict_and_adapter_unwraps(self):
        backend = mock.Mock()
        backend.list_checkout_candidates.return_value = ['www/index.html', 'bin/apply.sh']
        session = remote_session.Session(backend, {}, io.BytesIO(), io.BytesIO(), allow_live_replacement=True)
        result = session.live_deployment('deployment.candidate-list', {})
        self.assertEqual(result, {'files': ['www/index.html', 'bin/apply.sh']})

        fake_session = mock.Mock()
        fake_session.state = 'connected'
        fake_session.profile = {'name': 'x', 'user': 'u', 'host': '127.0.0.1', 'port': 22}
        fake_session.capabilities = {'operations': ['deployment.candidate-list']}
        fake_session._request.return_value = result
        adapter = RemoteGuiBackend(fake_session, {}, None)
        self.assertEqual(adapter.list_checkout_candidates({}), ['www/index.html', 'bin/apply.sh'])

        fake_session._request.return_value = {'files': [123]}
        with self.assertRaises(cli.core.Refusal):
            adapter.list_checkout_candidates({})

    def test_remote_create_repo_flag_does_not_collide_with_global_repo(self):
        captured = {}
        def fake_execute(args, emit):
            captured['remote_repo'] = args.remote_repo
            captured['repo'] = args.repo
            return 0

        with mock.patch('mervlan_tools.remote_cli.execute', side_effect=fake_execute):
            code = cli.main(['remote', 'create', 'loopback', '--mode', 'light',
                             '--repo', '/srv/repo', '--head', 'abc123', '--ack-review'])
        self.assertEqual(code, 0)
        self.assertEqual(captured['remote_repo'], '/srv/repo')
        self.assertIsNone(captured['repo'])

        # Global --repo before `remote` must still be refused.
        stderr = io.StringIO()
        with mock.patch('sys.stderr', stderr):
            code = cli.main(['--repo', '/override', 'remote', 'create', 'loopback', '--mode', 'light',
                             '--repo', '/srv/repo', '--head', 'abc123', '--ack-review'])
        self.assertEqual(code, 3)

    def test_remote_deployment_does_not_register_apply_or_restore(self):
        parser = cli.parser()
        for sub in ('apply', 'restore'):
            with self.assertRaises(SystemExit) as ctx:
                with mock.patch('sys.stderr', io.StringIO()):
                    parser.parse_args(['remote', 'deployment', sub, 'loopback'])
            self.assertEqual(ctx.exception.code, 2)
        # Native apply and restore remain available.
        parsed_apply = parser.parse_args(['deployment', 'apply', '--plan', 'p.json', '--reviewed', 'abc'])
        self.assertEqual(parsed_apply.deployment_action, 'apply')
        parsed_restore = parser.parse_args(['deployment', 'restore', '--backup', 'b1'])
        self.assertEqual(parsed_restore.deployment_action, 'restore')

    def test_live_replacement_guard_sets_tk_owned_after_lock_and_cleans_tk_run(self):
        guard = live_replacement.GUARD
        acquire_pos = guard.index('acquire_with_wait >&2')
        owned_pos = guard.index('tk_owned=1')
        self.assertGreater(owned_pos, acquire_pos)
        self.assertIn('if scratch_owned "$tk_run"; then', guard)
        self.assertIn('rmdir "$tk_run"', guard)


@unittest.skipUnless(HAS_QT, 'PySide6 not installed')
class Block1GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _fake_window(self):
        from mervlan_tools.backend import LocalBackend
        win = QWidget()
        win.remote = False
        win.backend = LocalBackend()
        win.worker = None
        win._closing_remote = False
        win.footer = mock.Mock()
        win.load_router_targets = lambda: None
        return win

    def test_local_router_actions_enables_settings_buttons(self):
        from mervlan_tools.router_actions_gui import RouterActionsPage
        win = self._fake_window()
        page = RouterActionsPage(win, QVBoxLayout(win))
        page.set_targets({'MAIN': {'role': 'MAIN', 'host': '10.0.0.1', 'port': 22, 'fingerprint': 'SHA256:abc'}})
        self.assertTrue(page.settings.isEnabled())
        self.assertTrue(page.settings_preview.isEnabled())
        page.timer.stop()
        win.close()

    def test_router_actions_handle_failure_stops_polling_loops(self):
        from mervlan_tools.router_actions_gui import RouterActionsPage
        win = self._fake_window()
        page = RouterActionsPage(win, QVBoxLayout(win))
        page.action_started({'action': 'apply', 'token': 'tok-1', 'status': 'submitted'})
        self.assertIsNotNone(page.action)
        page.handle_failure(page.action_checked, 'SSH failed')
        self.assertIsNone(page.action)
        self.assertIn('Status check failed', page.action_status.text())

        page.follow.setChecked(True)
        page.handle_failure(page.log_received, 'SSH failed')
        self.assertFalse(page.follow.isChecked())
        self.assertEqual(page.log_status.text(), 'Log refresh failed')
        page.timer.stop()
        win.close()

    def test_connection_dialog_defers_worker_finished_during_modal_retirement(self):
        from mervlan_tools.connection_gui import ConnectionDialog
        store = mock.Mock()
        store.list.return_value = []
        dlg = ConnectionDialog(store=store)
        started = []
        fake_worker = mock.Mock()
        dlg.worker = fake_worker

        def fake_question(*args, **kwargs):
            # Simulate queued worker.finished arriving during nested QMessageBox event loop.
            dlg.worker_finished()
            self.assertIs(dlg.worker, fake_worker)
            return QMessageBox.StandardButton.Yes

        def fake_run_worker(msg, fn, cb):
            started.append(msg)

        dlg._callback = dlg.confirm_retirement
        with mock.patch('mervlan_tools.connection_gui.QMessageBox.question', side_effect=fake_question):
            with mock.patch.object(dlg, 'run_worker', side_effect=fake_run_worker):
                dlg.worker_result({'path': '/k', 'public_path': '/k.pub', 'fingerprint': 'SHA256:x'})

        self.assertEqual(started, ['Retiring reviewed client identity'])
        self.assertIsNone(dlg.pending_operation)
        dlg.close()


if __name__ == '__main__':
    unittest.main()
