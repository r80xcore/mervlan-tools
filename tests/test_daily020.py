import importlib.util
import json
import time
import unittest
from types import SimpleNamespace
import test_checkout_picker as fixture


@unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt required')
class DailyTests(unittest.TestCase):
    setUp=fixture.CheckoutTests.setUp

    def test_invalid_preferences_are_isolated(self):
        from PySide6.QtCore import QSettings
        from mervlan_tools import profiles_gui,records_gui,device_gui
        s=QSettings(str(self.base/'prefs.ini'),QSettings.IniFormat)
        w=SimpleNamespace(settings=s)
        valid=dict(automatic=False,repeat=False,capture=True,cases=[],phases=['wireless'])
        s.setValue(profiles_gui.KEY,json.dumps(dict(cases={'ok':valid,'bad':dict(valid,automatic='false')},suite=[])))
        self.assertEqual(profiles_gui.load(s),{'cases':{'ok':valid}})
        for value in ('{','[]','{"bad":null}'):
            s.setValue('knownGoodV1',value)
            self.assertEqual(records_gui.baselines(w),{})
        s.setValue('recovery/wireless','9999')
        s.setValue('recovery/early','invalid')
        self.assertEqual(device_gui.timing(w,'wireless'),dict(seconds=420,early=False))

    def test_pending_action_and_independent_suite_capture(self):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QSignalBlocker
        from mervlan_tools.gui import Window
        app=QApplication.instance() or QApplication([])
        w=Window(repo=str(self.one))
        try:
            deadline=time.monotonic()+10
            while w.worker and time.monotonic()<deadline:
                app.processEvents()
                time.sleep(.01)
            self.assertIsNone(w.worker)
            p=w.tests_panel
            w.router_actions_page.action={'token':'fixture'}
            w.update_action_state()
            self.assertFalse(w.refresh_btn.isEnabled())
            self.assertFalse(p.scan.isEnabled())
            w.router_actions_page.action=None
            w.update_action_state()
            self.assertTrue(w.refresh_btn.isEnabled())
            p.required=True
            p.optional_capture=False
            with QSignalBlocker(p.capture):
                p.capture.setChecked(True)
            self.assertFalse(p.suite_capture())
            p.optional_capture=True
            self.assertTrue(p.suite_capture())
        finally:
            w.router_actions_page.action=None
            w.close()
