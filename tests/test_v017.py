import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

from mervlan_tools import core, debug_records as records, evidence_report as report, restart_phase as phase
from mervlan_tools.suite_progress import Tracker


def capture(bridge='br1',state='complete',pin='abc'):
    row = dict(role='MAIN',state=state,fingerprint=pin)
    return {'summary.json':json.dumps(dict(devices=[row])).encode(),
            'MAIN/MAIN/connection.txt':b'host=router\nssh_port=22\n',
            'MAIN/MAIN/network/bridge-members.txt':(bridge+'/vlan10').encode(),
            'MAIN/MAIN/logs/vlan_manager.log':b'0 failures\nERROR: failed to load VLAN\n',
            'MAIN/MAIN/metadata/boot-id.txt':b'UNAVAILABLE'}


def archive(files):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream,mode='w') as tar:
        for name,data in files.items():
            item=tarfile.TarInfo(name)
            item.size=len(data)
            tar.addfile(item,io.BytesIO(data))
    return stream.getvalue()


class Tests017(unittest.TestCase):
    def test_device_identity_and_missing_data(self):
        old = report.analyse(capture())['MAIN']
        self.assertTrue(old['identity'])
        self.assertEqual(old['counts']['Error'],1)
        self.assertNotIn('Boot ID',old['facts'])
        delta = report.compare(old, report.analyse(capture('br0','partial'))['MAIN'])
        self.assertEqual(delta['changes'][0]['level'],'Critical')
        self.assertTrue(delta['incomplete'])
        with self.assertRaises(ValueError):
            report.compare(old,report.analyse(capture(pin='changed'))['MAIN'])

    def test_private_export_and_history(self):
        first,second,base = ['capture-'+c*8 for c in 'abc']
        samples = {first:capture(),second:capture('br0'),base:capture('br2')}
        item = report.analyse(samples[base])['MAIN']
        refs = {item['identity']:dict(id=base,digest=report.fingerprint(item))}
        record = dict(run='tests-000000000001',captures=[first,second],output='test results')
        def read(backend,config,cid,raw):
            self.assertTrue(raw)
            return archive(samples[cid])
        with tempfile.TemporaryDirectory() as tmp, patch.object(records,'read_capture',read):
            folder=Path(tmp)/'history'
            records.archive_run(folder,record)
            self.assertEqual(json.loads(records.history(folder)[0].read_bytes()),record)
            dest = Path(tmp)/'debug.zip'
            records.bundle(None,None,record,dest,refs)
            with zipfile.ZipFile(dest) as z:
                self.assertEqual(z.read('output.txt'),b'test results')
                self.assertIn('evidence/'+base+'.tar',z.namelist())
                delta=json.loads(z.read('comparisons.json'))[second]
                self.assertEqual(delta['known_good']['MAIN']['capture'],base)
                self.assertEqual(delta['previous']['MAIN']['changes'][0]['level'],'Critical')
                for line in z.read('SHA256SUMS').decode().splitlines():
                    digest,name=line.split('  ')
                    self.assertEqual(hashlib.sha256(z.read(name)).hexdigest(),digest)
            with self.assertRaises(core.Refusal):
                records.bundle(None,None,record,dest,refs)
            samples[base]=capture('br3')
            with self.assertRaises(core.Refusal):
                records.bundle(None,None,record,dest.with_suffix('.new'),refs)
            self.assertFalse(dest.with_suffix('.new').exists())

    def test_group_barrier(self):
        backend=Mock()
        targets=[dict(role=r,host=r,port=22,fingerprint='abc') for r in ('MAIN','NODE1')]
        backend.router_targets.return_value={'targets':targets}
        plan=dict(targets=targets,mode='simultaneous',delay=2,seconds=120,early=True,
                  repo='repo',head='head',action='wireless',guard='fixture')
        checked,dispatched=[],[]
        def execute(b,c,review,ack,tell,ready):
            role=review['target']['role']
            checked.append(role)
            if role=='NODE1' and refuse:
                raise core.Refusal('not ready')
            ready()
            dispatched.append(len(checked))
            return dict(status='Passed')
        with patch.object(phase,'execute',execute):
            for refuse in (True,False):
                checked.clear()
                result=phase.run_group(backend,{},plan,True)
                self.assertEqual(dispatched,[] if refuse else [2,2])
                self.assertEqual(result['status'],'Incomplete' if refuse else 'Passed')
            with self.assertRaises(core.Refusal):
                phase.run_group(backend,{},dict(plan,targets=targets*2),True)
            with self.assertRaises(core.Refusal):
                phase.run_group(backend,{},plan,False)

    def test_progress(self):
        with tempfile.TemporaryFile() as f:
            tracker=Tracker(0,5)
            f.write(b'SELECTED_GROUPS=CORE tests=2\n[date] START a_test.sh\nDON')
            f.flush()
            self.assertEqual(tracker.read(f.fileno(),2)['active'],'a_test.sh')
            f.write(b'E a_test.sh exit=1 elapsed=4\nFAIL: /a_test.sh (exit 1)\n== /b_test.mjs ==\n'
                    b'LOCAL_TEST_GROUP_SUMMARY groups="CORE" shell=1 node=1 failures=1 skips=0')
            f.flush()
            result=tracker.read(f.fileno(),3,True)
            self.assertEqual(result['failures'],['a_test.sh'])
            self.assertEqual(result['completed'],2)
            self.assertEqual(result['active'],'')

    def test_baseline_controls(self):
        try:
            from PySide6.QtWidgets import QApplication,QDialog,QWidget,QMessageBox,QPushButton,QTabWidget
            from PySide6.QtCore import QSettings
        except ImportError:
            self.skipTest('Qt unavailable')
        from mervlan_tools import evidence_gui,records_gui
        app = QApplication.instance() or QApplication([])
        window=QWidget()
        def inspect(dialog):
            tabs = dialog.findChild(QTabWidget)
            self.assertIn('br0 exposure',tabs.currentWidget().toPlainText())
            buttons = {b.text():b for b in dialog.findChildren(QPushButton)}
            self.assertFalse(buttons['Compare baseline'].isEnabled())
            buttons['Mark known good'].click()
            self.assertTrue(buttons['Compare baseline'].isEnabled())
            self.assertEqual(len(records_gui.baselines(window)),1)
            buttons['Clear baseline'].click()
            self.assertFalse(records_gui.baselines(window))
        with tempfile.TemporaryDirectory() as tmp, patch.object(QDialog,'exec',inspect), patch.object(
                QMessageBox,'question',return_value=QMessageBox.Yes):
            window.settings=QSettings(tmp+'/window.ini',QSettings.IniFormat)
            evidence_gui.view(window,'capture-aaaaaaaa',capture('br0'),('capture-bbbbbbbb',report.analyse(capture())))
        window.close()
        app.processEvents()
