import importlib.util
import unittest
from unittest.mock import Mock


@unittest.skipUnless(importlib.util.find_spec('PySide6'),'Qt required')
class Logs018(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QApplication,QWidget,QVBoxLayout
        from mervlan_tools.router_actions_gui import RouterActionsPage
        self.app = QApplication.instance() or QApplication([])
        self.w = w = QWidget()
        w.worker=None
        w._closing_remote=w.remote=False
        w.footer=w.start=w.load_router_targets=Mock()
        w.backend=Mock()
        self.page = page = RouterActionsPage(w,QVBoxLayout(w))
        page.timer.stop()
        self.logs = QWidget()
        page.build_logs(QVBoxLayout(self.logs))
        page.set_targets({role:dict(role=role,host=role,port=22,fingerprint='abc') for role in ('MAIN','NODE1')})
        self.addCleanup(self.logs.close)
        self.addCleanup(w.close)

    def test_log_filters_pause_switch_and_clear(self):
        p = self.page
        v = p.viewer
        p.log_received(dict(status='ok',text='OK\nWARN link\nERROR DHCP'))
        v.level.setCurrentIndex(1)
        self.assertEqual(p.log_text.toPlainText(),'WARN link\nERROR DHCP')
        v.query.setText('dhcp')
        self.assertEqual(p.log_text.toPlainText(),'ERROR DHCP')
        v.pause.setChecked(True)
        p.log_received(dict(status='ok',text='ERROR DHCP2'))
        self.assertEqual(p.log_text.toPlainText(),'ERROR DHCP')
        p.device.setCurrentIndex(1)
        p.log_received(dict(status='ok',text='ERROR DHCP3'))
        self.assertEqual(v.tabs.count(),2)
        v.tabs.setCurrentIndex(0)
        self.assertEqual(p.log_text.toPlainText(),'ERROR DHCP')
        v.close(0)
        self.assertEqual(p.log_text.toPlainText(),'ERROR DHCP3')
        p.set_targets({})
        self.assertEqual(v.tabs.count(),0)
        self.assertFalse(p.log_text.toPlainText())

    def test_off_page_poll(self):
        p = self.page
        p.on_status=Mock()
        p.action_started(dict(status='submitted',action='sync',token='fixture'))
        self.assertFalse(p.log_text.isVisible())
        self.w.start.reset_mock()
        p.tick()
        self.w.start.assert_called_once()
        p.action_checked(dict(status='complete',action='sync',token='fixture'))
        self.assertIn('complete',p.on_status.call_args.args[0])
