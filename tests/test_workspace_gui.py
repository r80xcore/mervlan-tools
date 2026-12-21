"""Native Qt lifecycle regression checks; fixtures never contact a host."""
import importlib.util
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


@unittest.skipUnless(importlib.util.find_spec('PySide6'),'optional PySide6 unavailable')
class WorkspaceGuiTests(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
        from PySide6.QtWidgets import QApplication
        self.app=QApplication.instance() or QApplication([])
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        env=patch.dict(os.environ,{'MERVLAN_TOOLS_CONFIG':str(self.root/'private'/'config.json'),
                                  'XDG_CONFIG_HOME':str(self.root/'config'),
                                  'LOCALAPPDATA':str(self.root/'client-appdata'),
                                  'XDG_DATA_HOME':str(self.root/'data')})
        env.start(); self.addCleanup(env.stop)

    def wait(self,condition):
        end=time.monotonic()+10
        while time.monotonic()<end:
            self.app.processEvents()
            if condition(): return
            time.sleep(.01)
        self.fail('Qt lifecycle did not reach expected state')

    def idle(self,controller):
        return not controller.transitioning and controller.active is not None and controller.active.worker is None

    def adapter(self):
        from mervlan_tools.remote_gui_adapter import RemoteGuiBackend
        from test_remote_gui_adapter import fixture_session
        session,settings,workspace,_=fixture_session()
        return RemoteGuiBackend(session,settings,workspace)

    def test_worker_accepts_real_dialog(self):
        from PySide6.QtWidgets import QDialog
        from mervlan_tools.connection_gui import ConnectionDialog
        from mervlan_tools.remote_client import ConnectionStore
        store=ConnectionStore(self.root/'profiles')
        dialog=ConnectionDialog(store=store); adapter=self.adapter(); accepted=[]
        dialog.accepted.connect(lambda:accepted.append(True)); dialog.show()
        try:
            dialog.run_worker('Fixture connecting',lambda:adapter,dialog.connected)
            self.wait(lambda:dialog.worker is None)
            self.assertEqual(accepted,[True])
            self.assertEqual(dialog.result(),QDialog.DialogCode.Accepted)
            self.assertIs(dialog.connected_backend,adapter)
            self.assertFalse(dialog.isVisible())
        finally:
            if dialog.worker: dialog.worker.wait(); self.app.processEvents()
            adapter.close(); dialog.deleteLater(); self.app.processEvents()

    def test_dialog_reject_and_window_close(self):
        from PySide6.QtWidgets import QDialog
        from mervlan_tools.connection_gui import ConnectionDialog
        from mervlan_tools.remote_client import ConnectionStore
        for close in (False,True):
            with self.subTest(close=close):
                dialog=ConnectionDialog(store=ConnectionStore(self.root/'profiles'))
                rejected=[]; dialog.rejected.connect(lambda:rejected.append(True)); dialog.show()
                if close: dialog.close()
                else: dialog.reject()
                self.app.processEvents()
                self.assertEqual(rejected,[True]); self.assertEqual(dialog.result(),QDialog.DialogCode.Rejected)
                self.assertFalse(dialog.isVisible()); dialog.deleteLater()

    def controller(self,local_allowed=True):
        from mervlan_tools.workspace_gui import WorkspaceController
        c=WorkspaceController(Mock(),local_allowed=local_allowed)
        c.start(); self.app.processEvents()
        self.addCleanup(self.cleanup_controller,c)
        return c

    def cleanup_controller(self,c):
        self.wait(lambda:not c.transitioning)
        if c.active is not None:
            self.wait(lambda:c.active.worker is None)
            c.active.close(); self.wait(lambda:c.active is None)
        c.launcher.close(); self.app.processEvents()

    def connect_fixture(self,c,adapter):
        from PySide6.QtWidgets import QDialog
        with patch('mervlan_tools.workspace_gui.SavedWorkspaceDialog') as constructor:
            dialog=constructor.return_value; dialog.exec.return_value=QDialog.DialogCode.Accepted
            dialog.connected_backend=adapter
            self.assertTrue(c.open_remote())
        self.wait(lambda:self.idle(c))
        self.assertTrue(c.active.remote); self.assertIs(c.active.backend,adapter)
        self.assertFalse(c.launcher.isVisible())

    def test_switch_local_remote_local_disconnect_and_reconnect(self):
        c=self.controller(); self.assertTrue(c.launcher.isVisible()); self.assertIsNone(c.active)
        self.assertTrue(c.open_local()); self.wait(lambda:self.idle(c)); self.assertFalse(c.active.remote)
        self.assertFalse(c.launcher.isVisible()); a=self.adapter(); self.connect_fixture(c,a)
        self.assertTrue(c.active.local_btn.isEnabled()); self.assertTrue(c.open_local())
        self.wait(lambda:self.idle(c)); self.assertFalse(c.active.remote); self.assertTrue(a.closed); a.session.close.assert_called_once_with()
        b=self.adapter(); self.connect_fixture(c,b)
        replacement=self.adapter(); self.connect_fixture(c,replacement)
        self.assertTrue(b.closed); b.session.close.assert_called_once_with()
        self.assertTrue(c.disconnect()); self.wait(lambda:c.active is None and not c.transitioning)
        self.assertTrue(replacement.closed); replacement.session.close.assert_called_once_with(); self.assertTrue(c.launcher.isVisible()); c.app.quit.assert_not_called()
        d=self.adapter(); self.connect_fixture(c,d)
        c.active.close(); self.wait(lambda:c.active is None and not c.transitioning)
        self.assertTrue(d.closed); d.session.close.assert_called_once_with(); c.app.quit.assert_called_once_with()

    def test_busy_and_cancelled_connection_preserve_workspace(self):
        from PySide6.QtWidgets import QDialog,QMessageBox
        c=self.controller(); c.open_local(); self.wait(lambda:self.idle(c)); w=c.active
        with patch('mervlan_tools.workspace_gui.SavedWorkspaceDialog') as constructor:
            w.worker=Mock()
            try:
                w.update_action_state(); self.assertFalse(w.remote_btn.isEnabled())
                self.assertFalse(c.open_remote()); constructor.assert_not_called()
            finally: w.worker=None; w.update_action_state()
            constructor.return_value.exec.return_value=QDialog.DialogCode.Rejected
            self.assertFalse(c.open_remote()); self.assertIs(c.active,w); self.assertTrue(w.isVisible())
            constructor.return_value.exec.side_effect=RuntimeError('fixture connection failed')
            with patch.object(QMessageBox,'critical') as error:
                self.assertFalse(c.open_remote()); error.assert_called_once()
            self.assertIs(c.active,w); self.assertTrue(w.isVisible()); self.assertFalse(c.transitioning)
            w.fields['repo'].setText('/unsaved/fixture')
            with patch.object(QMessageBox,'question',return_value=QMessageBox.StandardButton.No):
                self.assertFalse(c.open_remote())
            self.assertEqual(w.fields['repo'].text(),'/unsaved/fixture'); self.assertIs(c.active,w)

    def test_remote_only_mode_has_no_local_workspace(self):
        c=self.controller(local_allowed=False)
        self.assertFalse(c.launcher.local_btn.isEnabled()); self.assertFalse(c.open_local()); self.assertIsNone(c.active)
        a=self.adapter(); self.connect_fixture(c,a)
        self.assertFalse(hasattr(c.active,'local_btn')); self.assertFalse(c.open_local())
        self.assertTrue(c.disconnect()); self.wait(lambda:c.active is None and not c.transitioning)
        self.assertTrue(c.launcher.isVisible()); self.assertTrue(a.closed)

    def saved_profiles(self):
        from mervlan_tools import remote_client as rc
        from test_remote_gui_adapter import fixture_session
        from test_remote_client import pin
        store=rc.ConnectionStore(self.root/'profiles')
        # Two distinct saved profiles, one ready and one awaiting trust.
        base={**fixture_session()[0].profile,'pin':None,'key_path':str(self.root/'identity')}
        p=store.save(base)
        with patch.object(rc,'scan_host',return_value=[pin()]):
            p=store.enroll(p['name'],pin()['fingerprint'])
        other=store.save({**base,'name':'second','host':'second.example.test'})
        return store,p,other

    def test_saved_workspace_one_click_connect(self):
        from PySide6.QtWidgets import QDialog
        from mervlan_tools.connection_gui import SavedWorkspaceDialog
        from mervlan_tools.remote_gui_adapter import RemoteGuiBackend
        store,p,other=self.saved_profiles(); dialog=SavedWorkspaceDialog(store=store)
        adapter=self.adapter(); dialog.show()
        try:
            self.assertEqual(set(dialog.rows),{p['name'],other['name']})
            self.assertTrue(dialog.rows[p['name']][2].isEnabled())
            self.assertFalse(dialog.rows[other['name']][2].isEnabled())
            with patch.object(RemoteGuiBackend,'connect',return_value=adapter) as connect:
                dialog.rows[p['name']][2].click()
                self.assertFalse(dialog.new_btn.isEnabled())
                self.wait(lambda:dialog.worker is None)
                connect.assert_called_once_with(p,root=store.root)
            self.assertEqual(dialog.result(),QDialog.DialogCode.Accepted)
            self.assertIs(dialog.connected_backend,adapter)
            self.assertFalse(dialog.isVisible())
        finally:
            if dialog.worker:dialog.worker.wait(); self.app.processEvents()
            adapter.close(); dialog.deleteLater(); self.app.processEvents()

    def test_saved_workspace_failure_and_stale_review(self):
        from PySide6.QtWidgets import QDialog
        from mervlan_tools.connection_gui import SavedWorkspaceDialog
        from mervlan_tools.remote_gui_adapter import RemoteGuiBackend
        store,p,other=self.saved_profiles(); dialog=SavedWorkspaceDialog(store=store); dialog.show()
        try:
            with patch.object(RemoteGuiBackend,'connect',side_effect=RuntimeError('fixture failure')) as connect:
                dialog.rows[p['name']][2].click(); self.wait(lambda:dialog.worker is None)
                self.assertIn('fixture failure',dialog.status.text())
                self.assertTrue(dialog.isVisible()); self.assertIsNone(dialog.connected_backend)
                self.assertTrue(dialog.rows[p['name']][2].isEnabled())
                store.save({**p,'pin':None,'request_timeout':301},edit=True)
                dialog.rows[p['name']][2].click()
                self.assertIn('changed',dialog.status.text()); connect.assert_called_once()
                dialog.refresh_btn.click(); self.assertEqual(dialog.rows[p['name']][0]['request_timeout'],301)
            dialog.reject(); self.assertEqual(dialog.result(),QDialog.DialogCode.Rejected)
        finally:
            if dialog.worker:dialog.worker.wait(); self.app.processEvents()
            dialog.close(); dialog.deleteLater(); self.app.processEvents()

    def test_saved_workspace_edit_and_add_are_separate(self):
        from PySide6.QtWidgets import QDialog
        from mervlan_tools.connection_gui import SavedWorkspaceDialog,ConnectionDialog
        store,p,other=self.saved_profiles(); dialog=SavedWorkspaceDialog(store=store); dialog.show()
        selected=[]
        def edit(editor):
            selected.append(editor.fields['name'].text())
            if editor.reviewed is None:
                editor.fields['name'].setText('third')
                for name in ('host','user','tools_path'):editor.fields[name].setText(p[name])
                editor.key.setText(p['key_path']); editor.save()
            return QDialog.DialogCode.Rejected
        try:
            with patch.object(ConnectionDialog,'exec',edit):
                dialog.rows[other['name']][1].click()
                dialog.new_btn.click()
            self.assertEqual(selected,[other['name'],''])
            self.assertEqual(set(dialog.rows),{p['name'],other['name'],'third'})
            self.assertFalse(dialog.rows['third'][2].isEnabled()); self.assertIsNone(dialog.connected_backend)
        finally:dialog.close(); dialog.deleteLater(); self.app.processEvents()

    def test_explicit_reconnect_uses_saved_profile_without_replay(self):
        from mervlan_tools.remote_gui_adapter import RemoteGuiBackend
        store,profile,_=self.saved_profiles()
        controller=self.controller(False)
        old=self.adapter()
        old.profile=profile.copy()
        self.connect_fixture(controller,old)
        self.assertFalse(controller.reconnect())
        old.session.state='disconnected'
        controller.active.update_action_state()
        replacement=self.adapter()
        replacement.profile=profile.copy()
        with patch('mervlan_tools.connection_gui.rc.ConnectionStore',return_value=store), patch.object(
                RemoteGuiBackend,'connect',return_value=replacement) as connect:
            self.assertTrue(controller.reconnect())
            self.wait(lambda:self.idle(controller))
            connect.assert_called_once_with(profile,root=store.root)
        self.assertTrue(old.closed)
        self.assertIs(controller.active.backend,replacement)
        self.assertFalse(controller.active.reconnect_btn.isVisible())
        replacement.session._request.assert_not_called()

    def test_reconnect_cancel_preserves_lost_session(self):
        from PySide6.QtWidgets import QDialog
        controller=self.controller()
        old=self.adapter()
        self.connect_fixture(controller,old)
        old.session.state='disconnected'
        with patch('mervlan_tools.workspace_gui.SavedWorkspaceDialog') as constructor:
            dialog=constructor.return_value
            dialog.exec.return_value=QDialog.DialogCode.Rejected
            self.assertFalse(controller.reconnect())
            dialog.connect_profile.assert_called_once_with(old.profile)
        self.assertIs(controller.active.backend,old)
        self.assertFalse(old.closed)

    def test_pending_action_blocks_switches_until_connection_lost(self):
        controller=self.controller()
        adapter=self.adapter()
        self.connect_fixture(controller,adapter)
        page=controller.active.router_actions_page
        page.timer.stop()
        page.action={'token':'fixture','action':'sync'}
        self.assertFalse(controller.idle())
        self.assertFalse(controller.open_local())
        self.assertFalse(controller.disconnect())
        adapter.session.state='disconnected'
        self.assertTrue(controller.idle())
        page.action=None
