import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from mervlan_tools import operation_history as log


class History020(unittest.TestCase):
    def test_bad_rows_do_not_hide_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            good=log.begin(root,'Reviewing',{})
            bad=log.begin(root,'Checking',{})
            log.write(root,dict(bad,checkout='broken',run=[]))
            skipped=[]
            self.assertEqual(log.events(root,skipped),[good])
            self.assertEqual(skipped,[bad['file']])
            path=root/'tests-000000000000.json'
            path.write_text(json.dumps(dict(run=path.stem,output='',captures=[],stages=[None])))
            with self.assertRaises(ValueError):
                log.read_run(path)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'),'Qt unavailable')
    def test_paged_history(self):
        from PySide6.QtWidgets import QApplication,QDialog,QWidget,QTreeWidget,QLineEdit,QPushButton
        from PySide6.QtCore import QSettings
        from mervlan_tools import history_gui
        app=QApplication.instance() or QApplication([])
        w=QWidget()
        rows=[dict(started='2026-01-01T10:00:00+00:00',title=f'operation {n}',status='Completed') for n in range(1205)]
        def inspect(d):
            tree=d.findChild(QTreeWidget)
            self.assertEqual(tree.topLevelItemCount(),100)
            buttons={b.text():b for b in d.findChildren(QPushButton)}
            buttons['Next'].click()
            self.assertEqual(tree.topLevelItem(0).text(1),'operation 100')
            d.findChild(QLineEdit).setText('operation 1204')
            self.assertEqual(tree.topLevelItemCount(),1)
            self.assertFalse(buttons['Next'].isEnabled())
        with tempfile.TemporaryDirectory() as tmp,patch.object(log,'events',return_value=rows),patch.object(QDialog,'exec',inspect):
            w.settings=QSettings(tmp+'/client.ini',QSettings.IniFormat)
            history_gui.history(w)
        w.close()
        app.processEvents()
