import importlib.util
import time
import unittest
from unittest.mock import Mock,patch

from mervlan_tools import deploy_run as flow
import test_checkout_picker as fixture

MAIN=dict(role='MAIN',host='main.invalid',port=22,fingerprint='abc')
NODE=dict(role='NODE1',host='node.invalid',port=22,fingerprint='xyz')
FILE='functions/mervlan_manager.sh'
TEST=dict(name='shell-syntax',kind='Router',sha='fixture')
CHECKOUT=dict(repo='/fixture',branch='test',head='123456')
ROW=dict(key=FILE,source=FILE,destination='/jffs/addons/mervlan/'+FILE,status='changed',
         local=dict(state='file',sha256='new'),remote=dict(state='file',sha256='old'))
PLAN=dict(target=MAIN,rows=[ROW],checkout=CHECKOUT,id='plan')


class Workflow(unittest.TestCase):
    def setUp(self):
        self.b=b=Mock()
        b.router_targets.return_value={'targets':[MAIN,NODE]}
        b.test_catalog.return_value=dict(checkout=CHECKOUT,rows=[TEST])
        b.collect_router.return_value=dict(status='PASS',path='/example/capture-12345678')
        b.replace_live_files.return_value=dict(status='verified',backup_id='id')
        b.run_router_action.return_value=dict(action='sync',token='token',status='submitted')
        b.read_router_action.return_value=dict(action='sync',token='token',status='complete')
        self.hash='new'
        b.compare_deployment.side_effect=lambda cfg,role: dict(target=NODE if role=='NODE1' else MAIN,
                                                rows=[dict(key=FILE,remote=dict(sha256=self.hash))])
        b.run_test.return_value=dict(status='Passed')
        self.options=dict(tests=[TEST],capture=False,review=False,nodes=dict(NODE1=NODE),payload={FILE:'new'})

    def execute(self):
        result,comparison=flow.run(self.b,{},PLAN,None,self.options,lambda _:None)
        return result

    def test_verified_sequence(self):
        self.assertEqual(self.execute()['status'],'Passed')
        self.assertEqual([m[0] for m in self.b.method_calls],[
            'router_targets','test_catalog','router_targets','collect_router','replace_live_files',
            'router_targets','run_router_action','read_router_action','compare_deployment','run_test',
            'router_targets','collect_router','compare_deployment'])
        self.b.run_router_action.assert_called_once_with({},'sync',MAIN,True)

    def test_partial_baseline(self):
        self.b.collect_router.return_value=dict(status='PARTIAL')
        self.assertEqual(self.execute()['status'],'Incomplete')
        self.b.replace_live_files.assert_not_called()

    def test_lost_reply(self):
        self.b.replace_live_files.side_effect=OSError('lost')
        self.assertEqual(self.execute()['status'],'Incomplete')
        self.b.replace_live_files.assert_called_once()
        self.b.run_router_action.assert_not_called()
        self.assertEqual(self.b.collect_router.call_count,2)

    def test_node_mismatch(self):
        self.hash='old'
        record=self.execute()
        self.assertEqual(record['receipt']['status'],'verified')
        self.assertEqual(record['status'],'Incomplete')
        self.b.run_test.assert_not_called()

    def test_failed_or_wrong_sync_never_replayed(self):
        for state,token in [('failed','token'),('complete','other')]:
            self.b.read_router_action.return_value=dict(status=state,token=token,action='sync')
            self.assertEqual(self.execute()['status'],'Incomplete')
            self.b.run_router_action.assert_called_once()
            self.b.run_router_action.reset_mock()
            self.b.run_test.assert_not_called()

    def test_changed_device(self):
        self.b.router_targets.return_value={'targets':[MAIN,dict(NODE,fingerprint='other')]}
        self.assertEqual(self.execute()['status'],'Incomplete')
        self.b.replace_live_files.assert_not_called()


@unittest.skipUnless(importlib.util.find_spec('PySide6'),'Requires Qt')
class Controls(unittest.TestCase):
    setUp=fixture.CheckoutTests.setUp

    def test_remember_and_disable(self):
        from PySide6.QtWidgets import QApplication
        from mervlan_tools.gui import Window
        app=QApplication.instance() or QApplication([])
        w=Window(repo=str(self.one))
        try:
            end=time.monotonic()+8
            while w.worker and time.monotonic()<end:
                app.processEvents()
                time.sleep(.01)
            self.assertIsNone(w.worker)
            w.nav.setCurrentRow(3)
            w.show_router_targets(dict(targets=[MAIN,NODE]))
            w.show_deployment_comparison(PLAN)
            w.check_deployment_differences()
            panel=w.follow_up
            self.assertTrue(panel.sync.isEnabled())
            panel.sync.click()
            self.assertTrue(panel.sync.isChecked())
            w.clear_checks.click()
            self.assertFalse(panel.sync.isChecked())
            w.check_deployment_differences()
            self.assertTrue(panel.sync.isChecked())
            with patch.object(w,'confirm_operation',return_value=False) as confirm:
                panel.review(PLAN,None)
                self.assertIn('including settings',confirm.call_args.args[1])
                self.assertIsNone(w.pending_operation)
            w.deploy_devices.setCurrentIndex(1)
            self.assertFalse(panel.sync.isEnabled())
            self.assertFalse(panel.sync.isChecked())
            w.deploy_devices.setCurrentIndex(0)
            w.show_deployment_comparison(dict(PLAN,rows=[dict(ROW,key='www/index.html')]))
            w.check_deployment_differences()
            self.assertFalse(panel.sync.isEnabled())
        finally:
            w.close()
            app.processEvents()
