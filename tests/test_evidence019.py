import importlib.util
import json
import tempfile
import unittest
from unittest.mock import patch

from mervlan_tools import evidence_report as reports
from test_v017 import capture


def fixture(when='12:01:00'):
    files = capture()
    files['summary.json']=json.dumps(dict(json.loads(files['summary.json']),captured_at=1700000000)).encode()
    files['MAIN/MAIN/metadata/mervlan-version.txt']=b'mervlan v0.53.30-main\n'
    files['MAIN/MAIN/logs/vlan_manager.log']=f'[2026-03-15 {when}] ERROR: VLAN 10 failed\n'.encode()
    return files


class Evidence019(unittest.TestCase):
    def test_compare_timestamp_and_vlan(self):
        old = fixture()
        files = fixture('12:04:00')
        files['MAIN/MAIN/logs/vlan_manager.log']+=b'[2026-03-15 12:06:00] ERROR: VLAN 20 failed\n'
        files['MAIN/MAIN/network/bridge-members.txt']=b'  br1/vlan10  \n'
        item = reports.analyse(files)['MAIN']
        delta = reports.compare(reports.analyse(old)['MAIN'],item)
        self.assertEqual(len(delta['new']),1)
        self.assertIn('VLAN 20',delta['new'][0]['evidence'])
        self.assertEqual(delta['no_longer_observed'],[])
        self.assertEqual(delta['changes'],[])
        details=reports.describe(reports.capture_info(files,'MAIN',item))
        self.assertIn('2023-11-14',details)
        self.assertIn('v0.53.30-main',details)

    def test_legacy_date(self):
        files=capture()
        files['MAIN/manifest.json']=b'{"timestamp_local":"2025-11-29_183043"}'
        detail=reports.capture_info(files,'MAIN',reports.analyse(files)['MAIN'])
        self.assertIn('2025-11-29 18:30 host time',reports.describe(detail))

    @unittest.skipUnless(importlib.util.find_spec('PySide6'),'Qt unavailable')
    def test_acknowledgement(self):
        from PySide6.QtWidgets import QApplication,QDialog,QWidget,QPushButton,QTreeWidget
        from PySide6.QtCore import QSettings
        from mervlan_tools import evidence_gui
        app=QApplication.instance() or QApplication([])
        window=QWidget()
        def inspect(dialog):
            table=dialog.findChild(QTreeWidget)
            row=table.topLevelItem(0)
            self.assertEqual(row.text(1),'Repeated')
            table.setCurrentItem(row)
            buttons={b.text():b for b in dialog.findChildren(QPushButton)}
            buttons['Acknowledge selected'].click()
            self.assertIn('noted',table.topLevelItem(0).text(1))
        with tempfile.TemporaryDirectory() as tmp,patch.object(QDialog,'exec',inspect):
            window.settings=QSettings(tmp+'/prefs.ini',QSettings.IniFormat)
            evidence_gui.view(window,'capture-aaaaaaaa',fixture(),('capture-bbbbbbbb',reports.analyse(fixture('11:58:00'))))
        window.close()
        app.processEvents()
