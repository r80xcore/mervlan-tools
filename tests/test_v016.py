import importlib.util
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch

import test_checkout_picker as fixture
from test_remote_gui_adapter import fixture_session
from mervlan_tools import core, restart_phase as phase, suite_runner
from mervlan_tools.backend import LocalBackend
from mervlan_tools.remote_gui_adapter import RemoteGuiBackend

OPTIONS = dict(workers=5,mode='all',plain=True,nolog=False,groups=['NODES','CORE'])
TARGET = dict(role='MAIN',host='fixture',port=22,fingerprint='abc')
BOOT = 'a'*36
LAYOUT = 'b'*64


class Tests016(unittest.TestCase):
    setUp = fixture.CheckoutTests.setUp

    def test_runner_options(self):
        make = suite_runner.arguments
        self.assertEqual(make(OPTIONS), ['--q=5','--group','NODES','--group','CORE','--plain'])
        self.assertEqual(make(dict(OPTIONS,groups=[],mode='metadata')),['--check-metadata'])
        self.assertEqual(make(dict(OPTIONS,groups=[],mode='rerun',workers=20,nolog=True)),
                         ['--rerun','--q=20','--plain','--nolog'])
        for change in (dict(workers=True),dict(workers=0),dict(workers=21),dict(mode='rerun'),
                       dict(groups=['core']),dict(extra=True),dict(plain=1)):
            with self.assertRaises(core.Refusal):
                make(dict(OPTIONS,**change))

    def test_remote_suite(self):
        folder = self.one/'dev-tools/tests/local'
        runner = folder/'run_all.sh'
        runner.write_text('# --queue-shell-case --q= --check-metadata\nprintf "args=%s\\n" "$*"\n')
        for allowed in (False,True):
            profile = dict(fixture_session()[0].profile,allow_device_restarts=allowed,allow_tests=allowed,allow_test_restarts=allowed,
                           allow_router_collect=allowed)
            argv = [sys.executable,'-m','mervlan_tools','remote-session']
            if allowed:
                argv += ['--allow-device-restarts','--allow-tests','--allow-test-restarts','--allow-router-collect']
            with patch('mervlan_tools.remote_client.ssh_argv',return_value=argv):
                adapter = RemoteGuiBackend.connect(profile,root=self.base/'client')
            try:
                self.assertEqual(adapter.supports('tests.restart'),allowed)
                self.assertEqual(adapter.supports('router.restart-group'),allowed)
                cat = adapter.test_catalog({})
                review = dict(repo=str(self.one),head=cat['checkout']['head'],suite=cat['suite'],options=OPTIONS)
                if allowed:
                    result = adapter.run_suite({},review,True)
                    self.assertIn('args=--q=5 --group NODES --group CORE --plain',result['output'])
                    runner.write_text('exit 0')
                    with self.assertRaises(core.Refusal):
                        LocalBackend().run_suite(self.config,review,True)
                else:
                    with self.assertRaises(core.Refusal):
                        adapter.run_suite({},review,True)
            finally:
                adapter.close()

    def phase_setup(self):
        guard = self.one/phase.GUARD
        guard.parent.mkdir()
        guard.write_text('fixture')
        backend = LocalBackend()
        backend._router_settings = Mock(return_value={})
        cat = backend.test_catalog(self.config)
        return backend,dict(repo=str(self.one),head=cat['checkout']['head'],guard=cat['guard'],
                            target=TARGET,action='wireless')

    def test_confirmed_restart_recovery(self):
        backend,review = self.phase_setup()
        for action in ('wireless','reboot'):
            router = Mock(target=TARGET)
            calls = []
            def fake(script,**kwargs):
                # Parse only. No router commands are ever executed.
                subprocess.run(['sh','-n'],input=script.encode(),check=True)
                calls.append(script)
                if 'arm 600' in script:
                    if action=='reboot':
                        raise OSError('reboot interrupted SSH')
                    return b'ACCEPTED 123456\n'
                if ' disarm' in script:
                    return b'armed=no\n'
                boot = BOOT if action=='wireless' or len(calls)==1 else 'c'*36
                return f'READY {boot} {LAYOUT}\n'.encode()
            router._request.side_effect = fake
            with patch.object(phase,'_pinned',return_value=router), patch.object(phase.time,'sleep'):
                result = backend.restart_test(self.config,dict(review,action=action),True)
            self.assertEqual(result['status'],'Passed')
            self.assertEqual(sum('arm 600' in c for c in calls),1)
            self.assertEqual(sum(' disarm' in c for c in calls),int(action=='wireless'))

    def test_no_replay(self):
        backend,review = self.phase_setup()
        router = Mock(target=TARGET)
        router._request.side_effect = [f'READY {BOOT} {LAYOUT}\n'.encode(),OSError('lost')]
        with patch.object(phase,'_pinned',return_value=router):
            for bad in [dict(review,action='other'),dict(review,target=dict(TARGET,host='stale'))]:
                with self.assertRaises(core.Refusal):
                    backend.restart_test(self.config,bad,True)
            with self.assertRaises(core.Refusal):
                backend.restart_test(self.config,review,False)
            self.assertEqual(backend.restart_test(self.config,review,True)['status'],'Unknown')
            self.assertEqual(router._request.call_count,2)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'),'Qt unavailable')
    def test_desktop_batch(self):
        from PySide6.QtWidgets import QApplication,QMessageBox
        from mervlan_tools.gui import Window
        from mervlan_tools.testing_gui import SuiteDialog
        app = QApplication.instance() or QApplication([])
        for name in ('one','two'):
            (self.one/'dev-tools/tests/local'/(name+'_test.sh')).write_text('exit 0')
        def wait():
            until = time.monotonic()+8
            while w.worker and time.monotonic()<until:
                app.processEvents()
                time.sleep(.01)
            self.assertIsNone(w.worker)
        w = Window(repo=str(self.one))
        try:
            w.show()
            wait()
            w.nav.setCurrentRow(8)
            wait()
            panel = w.tests_panel
            panel.mark(True)
            panel.search.setText('two')
            self.assertEqual(len(panel.checked()),2)
            dlg = SuiteDialog(w)
            dlg.workers.setValue(8)
            self.assertIn('--q=8',dlg.preview.text())
            panel.catalog['guard']='fixture'
            panel.targets({'MAIN':TARGET})
            panel.wireless.setChecked(True)
            panel.reboot.setChecked(True)
            panel.mode.setCurrentIndex(1)
            events = []
            def capture(config,roles,mode,name,ack,progress):
                events.append(name.split('-',2)[2])
                return dict(status='PASS',path='/example/'+name)
            def restart(config,review,ack,progress):
                events.append(review['action'])
                return dict(status='Passed')
            w.backend.router_targets = Mock(return_value={'targets':[TARGET]})
            w.backend.collect_router = capture
            w.backend.restart_test = restart
            with patch.object(QMessageBox,'exec',return_value=QMessageBox.Yes):
                panel.confirm()
                wait()
            self.assertEqual(events,['before','after-tests','wireless','after-wireless','reboot','after-reboot'])
            self.assertIn('4 passed',panel.status.text())
            self.assertEqual(panel.captures.count(),4)
            events.clear()
            panel.mode.setCurrentIndex(0)
            with patch.object(QMessageBox,'exec',return_value=QMessageBox.Yes),patch.object(
                    QMessageBox,'question',return_value=QMessageBox.No):
                panel.confirm()
                wait()
            self.assertEqual(events,['before','after-tests'])
            events.clear()
            w.backend.run_test=Mock(return_value={'status':'Failed'})
            panel.begin(panel.checked(),None,['reboot'],TARGET,True,'failed fixture')
            wait()
            self.assertEqual(events,['before','after-tests'])
            self.assertIn('failed',panel.status.text())
            events.clear()
            panel.repeat.setChecked(True)
            w.backend.run_test=Mock(return_value={'status':'Passed'})
            panel.begin([dict(kind='Router',name='example')],None,['reboot'],TARGET,True,'repeat')
            wait()
            self.assertEqual(w.backend.run_test.call_count,2)
            self.assertEqual(events,['before','after-tests','reboot','after-reboot'])
            self.assertTrue(panel.export.isEnabled())
            page=w.router_actions_page
            page.set_targets({'MAIN':TARGET})
            page.devices.mark(True)
            w.backend.test_catalog=Mock(return_value=panel.catalog)
            w.backend.restart_group=Mock(return_value=dict(status='Passed',results={'MAIN':dict(status='Passed',output='ok')}))
            with patch.object(QMessageBox,'question',return_value=QMessageBox.Yes) as confirm:
                page.devices.confirm('wireless')
                wait()
                confirm.assert_called_once()
            w.backend.restart_group.assert_called_once()
            self.assertEqual(page.devices.record['status'],'Passed')
        finally:
            w.close()
            app.processEvents()
