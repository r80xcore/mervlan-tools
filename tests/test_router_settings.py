import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from mervlan_tools import core, deployment, live_replacement, router_settings


ORIGINAL = b'''{
  "General": {
    "IS_NODE": "0",
    "AUTO_SYNC_SETTINGS": "1",
    "EXPERIMENTAL": "0",
    "HTML_CLIENT_REFRESH_MINUTES": "0",
    "NODE_PARALLELISM": "2"
  },
  "Nodes": {
    "NODE1": "192.0.2.1"
  },
  "Other": { "untouched": ["anything", 2, null] }
}
'''


class FixtureRouter:
    target = {'role': 'MAIN', 'fingerprint': 'SHA256:fixture'}
    data = ORIGINAL

    def inspect(self, paths):
        return {path: deployment.describe(self.data, 0o644, 0, 0) for path in paths}

    def read(self, path, expected):
        return self.data


class RouterSettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.operation = SimpleNamespace(root=root / 'checkout', config={'data': str(root / 'private')},
                                         router=FixtureRouter())

    def test_exact_review_publishes_saved_toggle_and_preserves_other_bytes(self):
        reviewed = router_settings.review(self.operation)
        self.assertTrue(reviewed['can_toggle'])
        self.assertFalse(reviewed['disable_auto_sync'])
        with patch.object(live_replacement, 'require_bootstrap'), patch.object(
                live_replacement, 'transfer_and_publish', return_value={'status': 'verified'}) as publish:
            result = router_settings.save(self.operation, {'id': reviewed['id']}, {'NODE_PARALLELISM': '3'}, True)
        self.assertEqual(result['status'], 'verified')
        _, backup_id, review_id, files = publish.call_args.args
        self.assertEqual(review_id, reviewed['id'])
        expected = ORIGINAL.replace(b'"AUTO_SYNC_SETTINGS": "1"', b'"AUTO_SYNC_SETTINGS": "0"').replace(
            b'"NODE_PARALLELISM": "2"', b'"NODE_PARALLELISM": "3"')
        self.assertEqual(files[0][3], expected)
        backup = Path(self.operation.config['data']) / 'deployment-operations' / backup_id
        self.assertEqual((backup / 'original-settings.json').read_bytes(), ORIGINAL)
        self.assertEqual((backup / 'candidate-settings.json').read_bytes(), expected)
        self.assertEqual(os.stat(backup).st_mode & 0o777, 0o700)

    def test_refuses_stale_review_and_topology_changes(self):
        reviewed = router_settings.review(self.operation)
        with patch.object(live_replacement, 'require_bootstrap'), patch.object(
                live_replacement, 'transfer_and_publish') as publish:
            with self.assertRaisesRegex(core.Refusal, 'existing MAIN-local'):
                router_settings.save(self.operation, reviewed, {'NODE1': '192.0.2.2'}, False)
            self.operation.router.data = ORIGINAL.replace(b'192.0.2.1', b'none')
            self.assertFalse(router_settings.review(self.operation)['can_toggle'])
            with self.assertRaisesRegex(core.Refusal, 'changed since review'):
                router_settings.save(self.operation, reviewed, {}, True)
        publish.assert_not_called()

    def test_node_and_duplicate_json_refused(self):
        for data in (ORIGINAL.replace(b'"IS_NODE": "0"', b'"IS_NODE": "1"'),
                     ORIGINAL.replace(b'"IS_NODE": "0"', b'"IS_NODE": "0", "IS_NODE": "1"')):
            self.operation.router.data = data
            with self.assertRaises(core.Refusal):
                router_settings.review(self.operation)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'optional PySide6 unavailable')
    def test_dialog_uses_saved_toggle_and_disables_it_without_nodes(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from mervlan_tools.router_settings_gui import RouterSettingsDialog
        app = QApplication.instance() or QApplication([])
        dialog = RouterSettingsDialog(None, router_settings.review(self.operation), True)
        self.assertEqual(dialog.disable_sync.text(), 'Disable automatic settings sync')
        self.assertTrue(dialog.disable_sync.isEnabled())
        self.assertFalse(dialog.save_button.isEnabled())
        dialog.disable_sync.setChecked(True)
        self.assertTrue(dialog.save_button.isEnabled())
        dialog.close()
        self.operation.router.data = ORIGINAL.replace(b'192.0.2.1', b'none').replace(
            b'"AUTO_SYNC_SETTINGS": "1"', b'"AUTO_SYNC_SETTINGS": "0"')
        dialog = RouterSettingsDialog(None, router_settings.review(self.operation), True)
        self.assertTrue(dialog.disable_sync.isChecked())
        self.assertFalse(dialog.disable_sync.isEnabled())
        dialog.close()
        app.processEvents()

    def test_generated_settings_shell_checks_alias_and_json_before_publish(self):
        metadata = self.operation.router.inspect([router_settings.DESTINATION])[router_settings.DESTINATION]
        script = live_replacement.transaction_script('/tmp/mervlan-tools/stage-' + '0' * 32,
            [({'source': 'settings/settings.json', 'destination': router_settings.DESTINATION},
              metadata, metadata, ORIGINAL)])
        self.assertLess(script.index('json_validate_file "$tk_run/0"'), script.index('tk_publish 0'))
        self.assertGreater(script.rindex('tk_settings_alias || exit 1'), script.index('tk_publish 0'))
        shells = [['/bin/sh']] + ([['busybox', 'sh']] if shutil.which('busybox') else [])
        for shell in shells:
            result = subprocess.run([*shell, '-n'], input=script, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
