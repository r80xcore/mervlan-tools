import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch, Mock

from mervlan_tools import (core, deployment as dep, live_replacement as live,
                           settings_merge as merge, router_settings as settings, deploy_run)
from mervlan_tools.deployment_fixture import FixtureRouter


class Router(FixtureRouter):
    def path(self, destination):
        if destination in (settings.DESTINATION, dep.CANONICAL+'/functions/new.sh'):
            return self.root / destination.lstrip('/')
        return super().path(destination)


class Settings027(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)/'checkout'
        (root/'settings').mkdir(parents=True)
        (root/'functions').mkdir()
        self.router = Router()
        self.addCleanup(self.router.close)
        self.old = dict(General=dict(IS_NODE='0',NODE_ID='none',BACKUP_1=['saved'],OLD='remove'),
                        WiFi=dict(Pool=dict(SSID='private')),Hardware=dict(Model='real', RADIOS=['wl0','wl1'],ETH_PORTS=['eth0']))
        self.template = dict(General=dict(IS_NODE='0',NODE_ID='none',BACKUP_1=['none'],NEW='default'),
                             WiFi=dict(Pool=dict(SSID='none')),Hardware=dict(Model='none',RADIOS=[]))
        self.source = root/dep.SETTINGS
        self.source.write_bytes(merge.render(self.template))
        self.target = self.router.path(settings.DESTINATION)
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(merge.render(self.old))
        for args in (['init','-q'], ['add','.'], ['-c','user.name=Test','-c','user.email=test@example.invalid',
                                               'commit','-qm','Initial']):
            subprocess.run(['git','-C',root,*args],check=True)
        self.op = dep.Deployment({'data':str(Path(tmp.name)/'private')},root,self.router)
        self.op.live = True
        (root/'functions/new.sh').touch()

    def test_batch_and_restore(self):
        plan = self.op.plan('selected',[dep.SETTINGS,'functions/new.sh'])
        self.assertNotIn(b'private"',dep.encode(plan))
        summary = plan['rows'][0]['migration']
        self.assertEqual(summary['added'], ['General.NEW'])
        self.assertEqual(summary['removed'], ['General.OLD'])
        calls = []
        def publish(op, backup, reviewed, files, *args):
            self.assertEqual(len(files), 1)
            row, expected, _, payload = files[0]
            calls.append(row['key'])
            self.router._replace(row['destination'],expected,payload,row['mode'])
            return dict(id='test', backup_id=backup, status='verified',paths=[row['key']],verified=[row['key']])
        with patch.object(live,'require_bootstrap'), patch.object(live,'transfer_and_publish',side_effect=publish):
            result = live.apply(self.op, plan, plan['id'])
            self.assertEqual(calls, ['functions/new.sh',dep.SETTINGS])
            merged = settings.parse(self.target.read_bytes())
            self.assertEqual(merged['General']['NEW'], 'default')
            for key in ('Hardware','WiFi'):
                self.assertEqual(merged[key],self.old[key])
            self.assertEqual(merged['General']['BACKUP_1'],['saved'])
            review = live.restore_review(self.op,result['backup_id'])
            self.assertEqual(review['created'],['functions/new.sh'])
            live.restore(self.op,result['backup_id'],review['id'])
            self.assertEqual(settings.parse(self.target.read_bytes()),self.old)
            self.assertEqual(self.router.path(dep.CANONICAL+'/functions/new.sh').read_bytes(),b'')

    def test_changed_template_node_and_type_conflict(self):
        plan = self.op.plan('selected',[dep.SETTINGS])
        self.source.write_bytes(self.source.read_bytes()+b'\n')
        with self.assertRaises(core.Refusal):
            self.op.revalidate(plan,plan['id'])
        self.template['WiFi']['Pool']['SSID'] = []
        self.source.write_bytes(merge.render(self.template))
        with self.assertRaisesRegex(core.Refusal,'Incompatible'):
            self.op.plan('selected',[dep.SETTINGS])
        self.router.target['role']='NODE1'
        with self.assertRaises(core.Refusal):
            self.op.plan('selected',[dep.SETTINGS])

    def test_edit_nested_and_restore_review(self):
        review = settings.review(self.op)
        with patch.object(live,'require_bootstrap'), patch.object(live,'transfer_and_publish') as publish:
            with self.assertRaises(core.Refusal):
                settings.save(self.op,review,{'General.IS_NODE':'1'},False)
            settings.save(self.op,review,{'WiFi.Pool.SSID':'office','General.BACKUP_1':['new']},False)
            _,backup,_,files = publish.call_args.args
            self.target.write_bytes(files[0][3])
            self.assertEqual(settings.parse(self.target.read_bytes())['WiFi']['Pool']['SSID'],'office')
            self.assertEqual(live.restore_review(self.op,backup)['keys'],[dep.SETTINGS])

    def test_settings_only_dispatch(self):
        backend=Mock()
        backend.run_router_action.return_value={'token':'test'}
        backend.read_router_action.return_value=dict(action='sync-settings',token='test',status='complete')
        deploy_run.sync_nodes(backend,{},self.router.target,Mock(),{},Mock(),'sync-settings')
        backend.run_router_action.assert_called_once_with({},'sync-settings',self.router.target,True)

    def test_companion_batch_and_editor(self):
        import io
        from test_remote_session import frames, HELLO, request
        from mervlan_tools.backend import LocalBackend
        from mervlan_tools.remote_session import Session
        backend = LocalBackend(str(self.op.root))
        backend.load_config = lambda: self.op.config
        def call(req):
            sink = io.BytesIO()
            with patch.object(backend,'_deployment',return_value=self.op):
                session = Session(backend, io.BytesIO(frames(HELLO,req)), sink,
                                  allow_live_replacement=True, allow_router_actions=True)
                self.assertEqual(session.run(),0)
            response = json.loads(sink.getvalue().splitlines()[1])
            self.assertIn('result',response)
            return response['result']
        with patch.object(live,'require_bootstrap'), patch.object(live,'transfer_and_publish',
                return_value=dict(id='fixture',status='verified',paths=[],verified=[])) as pub:
            plan = call(request(2,'deployment.live-review',role='MAIN',alternate=None,
                                keys=[dep.SETTINGS,'functions/new.sh']))
            result = call(request(2,'deployment.live-apply',role='MAIN',plan=plan,reviewed=plan['id']))
            self.assertEqual(result['settings_status'],'verified')
            self.assertEqual(pub.call_count,2)
            review = call(request(2,'router.settings-review',migrate=False))
            self.assertIn('WiFi.Pool.SSID',review['fields'])
            call(request(2,'router.settings-save',review={'id':review['id']},
                         changes={'WiFi.Pool.SSID':'office'},disable_auto_sync=False))
            self.assertEqual(pub.call_count,3)

    def test_sync_after_verified_batch_only(self):
        plan = self.op.plan('selected',[dep.SETTINGS,'functions/new.sh'])
        api=Mock()
        api.router_targets.return_value={'targets':[self.router.target]}
        api.compare_deployment.return_value=plan
        opts=dict(tests=[],nodes={},capture=False,settings_sync=True)
        for status in ('refused','verified'):
            api.replace_live_files.return_value=dict(status=status,settings_status=status,runtime_status='verified')
            with patch.object(deploy_run,'sync_nodes') as sync:
                result,_ = deploy_run.run(api,{},plan,None,opts,Mock())
                if status=='verified':
                    self.assertEqual(sync.call_args.args[-1],'sync-settings')
                    self.assertEqual(result['status'],'Passed')
                else:
                    sync.assert_not_called()
                    self.assertEqual(result['status'],'Incomplete')

    def test_create_refuses_concurrent_file_and_alternate(self):
        plan = self.op.plan('selected',['functions/new.sh'])
        for role in ('MAIN','NODE1'):
            live.verify_rows(plan['rows'],role=role)
        self.op.alternate = dict(kind='checkout',value='other.sh',data=b'exit 0')
        with self.assertRaises(core.Refusal):
            self.op.plan('selected',['functions/new.sh'])
        self.op.alternate = None
        added = self.router.path(dep.CANONICAL+'/functions/new.sh')
        added.parent.mkdir(exist_ok=True)
        added.write_bytes(b'other writer')
        with self.assertRaises(core.Refusal):
            self.op.revalidate(plan,plan['id'])
        self.assertEqual(added.read_bytes(),b'other writer')

    def test_editor_table(self):
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            self.skipTest('Optional GUI unavailable')
        import os
        os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
        from mervlan_tools.router_settings_gui import RouterSettingsDialog
        app=QApplication.instance() or QApplication([])
        dialog=RouterSettingsDialog(None,settings.review(self.op),True)
        dialog.search.setText('wifi')
        for i in range(dialog.table.rowCount()):
            if dialog.table.item(i,0).text()=='WiFi.Pool.SSID':
                self.assertFalse(dialog.table.isRowHidden(i))
                dialog.table.item(i,1).setText('lab')
        self.assertTrue(dialog.save_button.isEnabled())
        self.assertEqual(dialog.changes(),{'WiFi.Pool.SSID':'lab'})
        dialog.close()
        app.processEvents()
