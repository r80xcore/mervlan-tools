"""Optional native Qt tests for the remote wizard and shared window."""
import importlib.util
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

@unittest.skipUnless(importlib.util.find_spec('PySide6'),'optional PySide6 unavailable')
class ConnectionGuiTests(unittest.TestCase):
    def app(self):
        os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
        from PySide6.QtWidgets import QApplication
        return QApplication.instance() or QApplication([])

    def wait(self,app,widget):
        end=time.monotonic()+15
        while widget.worker and time.monotonic()<end:
            app.processEvents();time.sleep(.02)
        self.assertIsNone(widget.worker)
        app.processEvents()

    def test_saved_profile_and_one_copy_onboarding(self):
        from mervlan_tools.connection_gui import ConnectionDialog
        from mervlan_tools import remote_client as rc
        from test_remote_client import encoded,pin
        from test_remote_gui_adapter import fixture_session
        app=self.app()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);key=root/'identity';key.write_text('PRIVATE');key.chmod(0o600)
            key.with_suffix('.pub').write_text('ssh-ed25519 '+encoded()+' comment\n')
            store=rc.ConnectionStore(root/'profiles')
            p=store.save({**fixture_session()[0].profile,'pin':None,'key_path':str(key)})
            w=ConnectionDialog(store=store)
            try:
                self.assertEqual(w.fields['host'].text(),p['host']);self.assertFalse(w.connect_btn.isEnabled())
                w.copy_setup();self.assertIn('authorized_keys',app.clipboard().text());self.assertIn('ssh-keygen -lf',app.clipboard().text());self.assertNotIn('PRIVATE',app.clipboard().text())
                with patch.object(rc,'scan_host',return_value=[pin()]):
                    w.scan();self.wait(app,w);self.assertFalse(w.trust_btn.isEnabled());w.fingerprints.setCurrentIndex(1)
                    self.assertTrue(w.trust_btn.isEnabled())
                    from PySide6.QtWidgets import QMessageBox
                    with patch.object(QMessageBox,'question',return_value=QMessageBox.StandardButton.Yes):w.trust();self.wait(app,w)
                self.assertEqual(store.load(p['name'])['pin'],pin());self.assertTrue(w.connect_btn.isEnabled())
                w.fields['host'].setText('another.example.test')
                with self.assertRaises(ValueError):w.saved()
            finally:w.close();app.processEvents()

    def test_shared_remote_window_capability_guards(self):
        from PySide6.QtCore import QSettings,Qt
        from mervlan_tools.gui import Window
        from mervlan_tools.remote_gui_adapter import RemoteGuiBackend
        from test_remote_gui_adapter import fixture_session
        app=self.app()
        with tempfile.TemporaryDirectory() as tmp:
            for allow in (False,True):
                with self.subTest(allow=allow):
                    session,settings,workspace,row=fixture_session(allow);adapter=RemoteGuiBackend(session,settings,workspace)
                    desktop=Mock();desktop.preferences.return_value=QSettings(str(Path(tmp)/'client.ini'),QSettings.Format.IniFormat)
                    with patch('mervlan_tools.backend.LocalBackend',side_effect=AssertionError('unexpected local backend')):
                        w=Window(backend=adapter,desktop=desktop);w.show()
                        try:
                            self.wait(app,w);self.assertIn('ubuntu.example.test',w.windowTitle());self.assertIn('/server/repo',w.repo_status.text())
                            self.assertFalse(w.fields['repo'].isEnabled());self.assertFalse(w.view_btn.isEnabled());self.assertFalse(w.edit_btn.isEnabled())
                            self.assertEqual(w.create_buttons['light'].isEnabled(),allow);self.assertEqual(w.create_buttons['full'].isEnabled(),allow);self.assertFalse(w.create_buttons['backup'].isEnabled())
                            self.assertEqual(w.audit_tree.topLevelItemCount(),1)
                            w.audit_tree.topLevelItem(0).setCheckState(0,Qt.CheckState.Checked)
                            self.assertFalse(w.audit_buttons[0].isEnabled());self.assertFalse(w.audit_buttons[2].isEnabled());self.assertFalse(w.audit_buttons[4].isEnabled());self.assertTrue(w.audit_buttons[3].isEnabled())
                            w.copy_selected_path();self.assertEqual(app.clipboard().text(),row['path']);w.verify_selected();self.wait(app,w)
                            session.verify_light.assert_called_once_with(row['path'],row['identity'],'shareable')
                            desktop.choose_file.assert_not_called();desktop.open_folder.assert_not_called()
                        finally:
                            if w.worker:self.wait(app,w)
                            w.close();self.wait(app,w);app.processEvents()
                            self.assertTrue(adapter.closed);session.close.assert_called_once_with()
