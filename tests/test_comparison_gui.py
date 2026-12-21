"""Deployment review checks on an isolated local fixture."""
import importlib.util
import unittest
from unittest.mock import patch
import test_milestone2 as fixture
from mervlan_tools import deployment


@unittest.skipUnless(importlib.util.find_spec('PySide6'),'Qt unavailable')
class ComparisonTests(unittest.TestCase):
    setUp = fixture.MilestoneTwo.setUp

    def test_alignment_and_final_newline(self):
        from mervlan_tools.comparison_gui import aligned
        self.router.path(deployment.PUBLIC).write_bytes(b'old\nother')
        (self.root/'www/index.html').write_bytes(b'new')
        result = self.workflow.diff(deployment.PREVIEW)
        self.assertEqual(list(aligned(result['diff']))[1:],
                         [('-old','+new  ⟨no final newline⟩'),('-other  ⟨no final newline⟩','')])

    def test_filter_selection_and_review(self):
        from PySide6.QtWidgets import QApplication,QDialog,QTabWidget,QWidget,QTreeWidget,QVBoxLayout,QLabel,QLineEdit,QTreeWidgetItem
        from PySide6.QtCore import QSettings,Qt
        from mervlan_tools.gui import FileListResizeHandle
        from mervlan_tools import comparison_gui as compare
        from unittest.mock import Mock
        app = QApplication.instance() or QApplication([])
        w=QWidget()
        w.settings=QSettings(str(self.root/'preferences.ini'),QSettings.IniFormat)
        w.footer=QLabel()
        w.deploy_selection_status=QLabel()
        w.deploy_filter=QLineEdit()
        w.deploy_fixture=False
        tree=w.deploy_tree=QTreeWidget()
        tree.setColumnCount(2)
        w.deploy_resize=FileListResizeHandle(tree)
        layout=QVBoxLayout(w)
        layout.addWidget(tree)
        w.update_action_state=Mock()
        w.deployment_selection_changed=Mock()
        compare.install(w,layout)
        self.router.path(deployment.PUBLIC).write_bytes(b'candidate\n')
        rows=self.workflow.compare([deployment.PREVIEW,'www/index.html','functions/save_settings.sh'])['rows']
        group=QTreeWidgetItem(tree,['Files'])
        items=[]
        for row in rows:
            item=QTreeWidgetItem(group,[row['key']])
            item.setData(0,Qt.UserRole,row)
            item.setCheckState(0,Qt.Unchecked)
            items.append(item)
        w.deployment_rows=lambda:iter(items)
        tree.expandAll()
        compare.filter_rows(w,'')
        self.assertEqual([i.isHidden() for i in items],[True,False,False])
        w.include_modes.setChecked(True)
        self.assertFalse(items[0].isHidden())
        self.assertIn('Expected installation mode 0644',items[0].toolTip(1))
        compare.select_modified(w)
        self.assertEqual([i.checkState(0) for i in items],[Qt.Unchecked,Qt.Checked,Qt.Unchecked])
        compare.filter_rows(w,'settings')
        self.assertIn('1 hidden',compare.summary(w))
        w.clear_checks.click()
        self.assertFalse(any(i.checkState(0)==Qt.Checked for i in items))
        def inspect(dialog):
            self.assertEqual(dialog.findChild(QTabWidget).count(),2)
        with patch.object(QDialog,'exec',inspect):
            compare.show_diff(w,self.workflow.diff('www/index.html'))
        w.close()
        app.processEvents()
