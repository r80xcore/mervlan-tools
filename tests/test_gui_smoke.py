"""Optional offscreen startup/navigation check; skipped without Qt."""
import importlib.util
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

@unittest.skipUnless(importlib.util.find_spec('PySide6'), 'optional PySide6 unavailable')
class GuiSmoke(unittest.TestCase):
    def test_startup_and_navigation(self):
        os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
        from PySide6.QtWidgets import QApplication
        from mervlan_tools.gui import Window, STYLE
        app=QApplication.instance() or QApplication([])
        app.setStyleSheet(STYLE)
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'MERVLAN_TOOLS_CONFIG': str(Path(temp)/'private'/'config.json')}):
            w=Window(); w.show()
            try:
                end=time.monotonic()+10
                while w.worker and time.monotonic()<end:
                    app.processEvents(); time.sleep(.02)
                self.assertIsNone(w.worker)
                self.assertEqual(w.nav.count(),10)
                self.assertEqual(w.nav.item(4).text(),'Router Actions')
                for i in range(w.nav.count()):
                    w.nav.setCurrentRow(i); app.processEvents(); self.assertEqual(w.stack.currentIndex(),i)
                # Visiting Backups starts an asynchronous host inventory.
                while w.worker and time.monotonic()<end:
                    app.processEvents(); time.sleep(.02)
                self.assertIsNone(w.worker)
                self.assertFalse(w.fields['profile'].isEnabled()); self.assertFalse(w.fields['archive_dir'].isEnabled())
                w.source.setCurrentIndex(w.source.findData('custom')); self.assertTrue(w.fields['profile'].isEnabled())
                w.archive_location.setCurrentIndex(w.archive_location.findData('custom')); self.assertTrue(w.fields['archive_dir'].isEnabled())
                self.assertFalse(w.verify_last_btn.isEnabled())
                w.show_result({'mode':'light','archive':str(Path(temp)/'fixture.zip'),'privacy':'shareable','files':9,'compressed_bytes':1024,'completeness':'PASS'}); w.update_action_state()
                self.assertTrue(w.verify_last_btn.isEnabled()); self.assertEqual(w.last_light,(str(Path(temp)/'fixture.zip'),'shareable'))
                self.assertIn('PASS',w.archive_summary.text())
            finally:
                if w.worker: w.worker.wait(); app.processEvents()
                w.close(); app.processEvents()

    def test_injected_adapters_no_local_defaults(self):
        os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QSettings
        from mervlan_tools.gui import Window
        from mervlan_tools import core
        from unittest.mock import Mock
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'MERVLAN_TOOLS_CONFIG': str(Path(temp)/'private'/'config.json')}):
            backend=Mock()
            backend.load_config.return_value={**core.DEFAULTS,'repo':'/operational-host/source'}
            backend.configuration_paths.return_value={'config_path':'/operational-host/config.json','default_data':'/operational-host/data'}
            backend.workspace.return_value={
                'context': {'repo_status':'ready','repo':'/operational-host/source','branch':'fixture','head':'a'*40,'dirty':False,
                            'profile_status':'local validation passed (not connected)','profile_path':'/operational-host/profile.md',
                            'profile_source':'repository','devices':['MAIN'],'hosts':{'MAIN':'192.0.2.1'},'port':2222,'user':'fixture',
                            'key_path':'/operational-host/identity','data_path':'/operational-host/data','config_path':'/operational-host/config.json',
                            'environment':{'python':'3.14.4','platform':'linux','pyside6_available':False,'commands':{}}},
                'profile_available':True,'overrides_active':False,'archive_destination':'/operational-host/data/archives'}
            backend.list_audits.return_value={'entries':[],'locations':[],'warnings':[],'bytes':0}
            backend.browse_start.return_value='/operational-host/source'
            backend.archive_parent.return_value='/operational-host'
            desktop=Mock()
            desktop.preferences.return_value=QSettings(str(Path(temp)/'client.ini'),QSettings.Format.IniFormat)
            desktop.choose_directory.return_value='/operational-host/selected'
            with patch('mervlan_tools.backend.LocalBackend',side_effect=AssertionError('unexpected local backend')):
                w=Window(backend=backend,desktop=desktop)
                try:
                    end=time.monotonic()+10
                    while w.worker and time.monotonic()<end:
                        app.processEvents(); time.sleep(.02)
                    self.assertIsNone(w.worker)
                    backend.workspace.assert_called_once()
                    self.assertTrue(w.view_btn.isEnabled())
                    self.assertIn('/operational-host/source',w.repo_status.text())
                    w.browse(w.fields['repo'],'dir')
                    self.assertEqual(w.fields['repo'].text(),'/operational-host/selected')
                    desktop.choose_directory.assert_called_once()
                    w.last_file='/operational-host/audit.zip'
                    w.open_folder()
                    desktop.open_folder.assert_called_once_with(w,'/operational-host')
                    w.copy_path()
                    self.assertEqual(app.clipboard().text(),'/operational-host/audit.zip')
                finally:
                    if w.worker: w.worker.wait(); app.processEvents()
                    w.close(); app.processEvents()
                desktop.save_preferences.assert_called_once()

    def test_inventory_selection_and_desktop_delegation(self):
        os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
        from PySide6.QtWidgets import QApplication, QMessageBox
        from PySide6.QtCore import Qt
        from mervlan_tools.gui import Window
        from mervlan_tools import core
        from test_audit_library import LibraryTests
        app=QApplication.instance() or QApplication([])
        # Reuse the isolated library fixture; its config and files are disposable.
        fixture=LibraryTests('test_discovery_all_locations_and_custom_names')
        fixture.setUp()
        try:
            core.save_config(fixture.config)
            a=fixture.fixture_zip(fixture.private/'old-light.zip',privacy='private')
            b=fixture.fixture_zip(fixture.private/'old-full.zip','full','shareable')
            w=Window()
            def wait():
                end=time.monotonic()+10
                while w.worker and time.monotonic()<end:
                    app.processEvents(); time.sleep(.02)
                self.assertIsNone(w.worker)
            try:
                wait(); self.assertEqual(w.audit_tree.topLevelItemCount(),2)
                item=next(w.audit_tree.topLevelItem(i) for i in range(2) if w.audit_tree.topLevelItem(i).text(0)==a.name)
                item.setCheckState(0,Qt.CheckState.Checked); self.assertTrue(w.audit_buttons[4].isEnabled()); self.assertTrue(w.audit_buttons[3].isEnabled())
                w.copy_selected_path(); self.assertEqual(app.clipboard().text(),str(a))
                with patch.object(w.desktop,'open_folder',return_value=True) as opened:
                    w.open_selected_folder(); opened.assert_called_once_with(w,str(a.parent))
                with patch.object(w.desktop,'open_archive',return_value=True) as opened:
                    w.open_selected_archive(); opened.assert_called_once_with(w,str(a))
                with patch.object(QMessageBox,'question',return_value=QMessageBox.StandardButton.No): w.delete_selected()
                self.assertTrue(a.exists())
                with patch.object(QMessageBox,'question',return_value=QMessageBox.StandardButton.Yes): w.delete_selected()
                wait(); self.assertFalse(a.exists()); self.assertTrue(b.exists()); self.assertEqual(w.audit_tree.topLevelItemCount(),1)
            finally:
                if w.worker: w.worker.wait(); app.processEvents()
                w.close(); app.processEvents()
        finally:
            fixture.doCleanups()

    def test_populated_audit_sort_all_columns(self):
        """Exercise native sorting and both comparison paths with three distinct rows."""
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication, QTreeWidget
        from PySide6.QtCore import Qt
        from mervlan_tools.gui import AuditItem
        app = QApplication.instance() or QApplication([])
        tree = QTreeWidget()
        tree.setColumnCount(5)
        rows = [(['z.zip', 'Light', 'unknown', '2.00 MiB', '2026-12-13 12:00:00'], 2 * 1048576),
                (['a.zip', 'Full', 'private', '10.00 MiB', '2026-12-14 12:00:00'], 10 * 1048576),
                (['m.zip', 'Light', 'shareable', '1.00 MiB', '2026-12-12 12:00:00'], 1048576)]
        try:
            tree.setSortingEnabled(False)
            for labels, size in rows:
                item = AuditItem(labels)
                item.setData(0, Qt.ItemDataRole.UserRole, {'bytes': size})
                tree.addTopLevelItem(item)
            # Re-enable sorting on a populated tree, as startup discovery does.
            tree.setSortingEnabled(True)
            for column in range(5):
                for order in (Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder):
                    with self.subTest(column=column, order=order):
                        tree.sortItems(column, order)
                        app.processEvents()
                        actual = [tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)['bytes']
                                  if column == 3 else tree.topLevelItem(i).text(column)
                                  for i in range(len(rows))]
                        expected = sorted([size if column == 3 else labels[column]
                                           for labels, size in rows],
                                          reverse=order == Qt.SortOrder.DescendingOrder)
                        self.assertEqual(actual, expected)
        finally:
            tree.close()
            app.processEvents()

    def test_xfce_directory_launch(self):
        from mervlan_tools.desktop import LocalDesktop
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,{'XDG_CURRENT_DESKTOP':'XFCE'}), patch('mervlan_tools.desktop.shutil.which',return_value='/usr/bin/thunar'), patch('mervlan_tools.desktop.QProcess.startDetached',return_value=(True,123)) as launch:
            self.assertTrue(LocalDesktop().open_folder(None,temp))
            launch.assert_called_once_with('/usr/bin/thunar',[temp])
