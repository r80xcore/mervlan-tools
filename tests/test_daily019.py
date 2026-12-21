import importlib.util
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from mervlan_tools import operation_history as log,focused_tests,suite_runner,core
import test_checkout_picker as fixture


class HistoryTests(unittest.TestCase):
    def test_interrupted_and_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'events'
            job=log.begin(root,'Deploying to secret',dict(repo='/secret',branch='secret'))
            self.assertTrue(log.unresolved(log.events(root)[0]))
            log.finish(root,job,dict(status='verified',output='secret log',backup_id='id'))
            saved=log.events(root)[0]
            self.assertFalse(log.unresolved(saved))
            self.assertEqual(saved['backup_id'],'id')
            self.assertNotIn('secret log',str(saved))
            self.assertNotIn('secret',json.dumps(log.diagnostic_summary([saved])))
            log.finish(root,job,None,error='Outcome unknown')
            self.assertTrue(log.unresolved(log.events(root)[0]))

    def test_unknown_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'events'
            job=log.begin(root,'Deploying',{})
            log.finish(root,job,dict(status='Incomplete',sync=dict(token='fixture',status='running')))
            self.assertTrue(log.unresolved(log.events(root)[0]))


class ProfilesTests(unittest.TestCase):
    setUp=fixture.CheckoutTests.setUp

    def test_discovered_groups(self):
        path=self.one/suite_runner.RUNNER
        path.write_text('# --queue-shell-case --q= --check-metadata\nvalid_group() {\n CORE|NEW_GROUP) return 0 ;;\n}\n')
        groups=focused_tests.catalog(self.one)['groups']
        self.assertEqual(groups,['CORE','NEW_GROUP'])
        opts=dict(mode='all',workers=4,nolog=False,groups=['NEW_GROUP'],plain=True)
        self.assertIn('NEW_GROUP',suite_runner.arguments(opts,groups))
        with self.assertRaises(core.Refusal):
            suite_runner.arguments(dict(opts,groups=['OTHER']),groups)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'),'Requires Qt')
    def test_views_and_reusable_cases(self):
        from PySide6.QtWidgets import QApplication,QDialog,QMessageBox,QInputDialog,QTreeWidget,QPlainTextEdit
        from mervlan_tools.gui import Window
        from mervlan_tools.testing_gui import SuiteDialog
        from mervlan_tools import history_gui
        app=QApplication.instance() or QApplication([])
        (self.one/'dev-tools/tests/local/demo_test.sh').write_text('exit 0')
        w=Window(repo=str(self.one))
        try:
            def wait():
                deadline=time.monotonic()+10
                while w.worker and time.monotonic()<deadline:
                    app.processEvents()
                    time.sleep(.01)
                self.assertIsNone(w.worker)
            wait()
            w.nav.setCurrentRow(8)
            wait()
            p=w.tests_panel
            p.mark(True)
            p.wireless.setChecked(True)
            with patch.object(QInputDialog,'getText',return_value=('Quick',True)):
                p.profiles.prompt()
            p.mark(False)
            p.wireless.setChecked(False)
            p.profiles.restore()
            self.assertEqual(p.checked()[0]['name'],'demo_test.sh')
            self.assertEqual(p.phases(),['wireless'])
            self.assertIsNone(w.worker)
            p.cases.clear()
            with patch.object(QMessageBox,'warning') as warn:
                p.profiles.restore()
                warn.assert_called_once()
            dialog=SuiteDialog(w)
            dialog.workers.setValue(6)
            dialog.groups[0].setChecked(True)
            dialog.presets.store('Local',dialog.options())
            other=SuiteDialog(w)
            other.presets.restore()
            self.assertEqual(other.options(),dialog.options())
            def inspect(d):
                tree=d.findChild(QTreeWidget)
                self.assertGreater(tree.topLevelItemCount(),0)
                self.assertIn('started',d.findChild(QPlainTextEdit).toPlainText())
            with patch.object(QDialog,'exec',inspect):
                history_gui.history(w)
            def diagnostics(d):
                data=json.loads(d.findChild(QPlainTextEdit).toPlainText())
                self.assertNotIn(str(self.one),str(data))
            with patch.object(QDialog,'exec',diagnostics):
                history_gui.diagnostics(w)
        finally:
            w.close()
            app.processEvents()
