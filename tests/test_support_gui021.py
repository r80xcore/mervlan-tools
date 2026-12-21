import importlib.util
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt unavailable')
class SupportTests(unittest.TestCase):
    def test_logging_preview_and_levels(self):
        from PySide6.QtWidgets import QApplication, QWidget
        from mervlan_tools import support_gui as ui
        app = QApplication.instance() or QApplication([])
        w = QWidget()
        w.remote = True
        w.worker = None
        w.action_pending = lambda: False
        w.start = lambda title, fn, callback: callback(fn())
        w.backend = Mock()
        w.backend.connected.return_value = True
        w.backend.supports.return_value = True
        w.backend.log_info.return_value = dict(level=1,events=[dict(time='3',process='host')])
        w.backend.set_log_level.return_value = dict(level=3)
        rows = [dict(time='1', process='first'),dict(time='2',process='previous'),dict(time='3',process='now')]
        with patch.object(ui,'app_log') as log:
            log.CAPS=(2000,8000,16000)
            log.capacity.return_value=16000
            log.level.return_value = 1
            log.events.return_value = rows
            log.PROCESS = 'now'
            log.problem.return_value = ''
            local = ui.Support(None)
            self.assertEqual(local.local.currentIndex(),1)
            local.local.setCurrentIndex(0)
            local.apply_local()
            log.set_level.assert_called_once_with(0)
            local.close()
            d = ui.Support(w)
            d.read_level()
            self.assertEqual(d.host.currentIndex(),1)
            d.host.setCurrentIndex(3)
            d.apply_host()
            w.backend.set_log_level.assert_called_once_with(3)
            d.include.setChecked(True)
            self.assertFalse(d.save.isEnabled())
            d.preview()
            w.backend.log_info.assert_called_with(24)
            self.assertIn('Ubuntu host',d.view.toPlainText())
            with patch.object(ui.QFileDialog,'getSaveFileName',return_value=('support.zip','')):
                d.export()
                log.export.assert_called_once_with('support.zip', rows, w.backend.log_info.return_value['events'])
            for index, name in [(2,'now'),(3,'previous')]:
                d.scope.setCurrentIndex(index)
                d.preview()
                self.assertEqual([r['process'] for r in d.rows],[name])
                self.assertFalse(d.host_rows)
            d.close()
            w.close()
