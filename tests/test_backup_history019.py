import importlib.util
import unittest
from unittest.mock import patch
import test_milestone2 as fixture
from mervlan_tools import deployment as dep


class Receipts019(unittest.TestCase):
    setUp = fixture.MilestoneTwo.setUp

    def test_details(self):
        plan=self.workflow.plan('preview',[dep.PREVIEW])
        backup=self.workflow.backup(plan,plan['id'])
        stage=self.workflow.stage(plan,plan['id'],backup['id'])
        result=dep.list_operations(self.config,self.root)
        items={r['id']:r for r in result['entries']}
        self.assertEqual(items[stage['id']]['backup_id'],backup['id'])
        entry=items[backup['id']]
        self.assertEqual(entry['checkout'],plan['checkout'])
        self.assertEqual(entry['paths'],[dep.PREVIEW])
        self.assertEqual(entry['payload_bytes'],len(b'candidate\noriginal\n'))
        self.assertNotIn('plan',entry)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'),'Qt unavailable')
    def test_picker(self):
        from PySide6.QtWidgets import QApplication,QWidget,QDialog,QTreeWidget,QPushButton,QLineEdit
        from PySide6.QtCore import QSettings
        from mervlan_tools import backup_history_gui as ui
        app=QApplication.instance() or QApplication([])
        plan=self.workflow.plan('preview',[dep.PREVIEW])
        backup=self.workflow.backup(plan,plan['id'])
        result=dep.list_operations(self.config,self.root)
        w=QWidget()
        w.settings=QSettings(str(self.root/'client.ini'),QSettings.IniFormat)
        w.remote=False
        w.current_context=plan['checkout']
        w.router_rows={'MAIN':plan['target']}
        self.assertFalse(ui.compatible(result['entries'][0],dict(plan['target'],fingerprint='changed'),str(self.root)))
        def inspect(dialog):
            buttons={b.text():b for b in dialog.findChildren(QPushButton)}
            tree=dialog.findChild(QTreeWidget)
            self.assertTrue(buttons['Review restore…'].isEnabled())
            buttons['Star'].click()
            self.assertIn('★',tree.topLevelItem(0).text(0))
            search=dialog.findChildren(QLineEdit)[0]
            search.setText('unlikelymatch')
            self.assertEqual(tree.topLevelItemCount(),0)
            search.setText(backup['id'])
            self.assertEqual(tree.topLevelItemCount(),1)
        with patch.object(QDialog,'exec',inspect):
            ui.show(w,result,'MAIN')
        app.processEvents()
        self.assertFalse(w.findChildren(QDialog))
        w.close()
        del w
        from PySide6.QtCore import QCoreApplication,QEvent
        QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
