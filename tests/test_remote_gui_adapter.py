"""Remote desktop facade: server paths only; no real network or Qt required."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mervlan_tools import core
from mervlan_tools import remote_client as rc
from mervlan_tools.remote_gui_adapter import RemoteGuiBackend, setup_command, FINGERPRINT_COMMAND
from test_remote_client import encoded, pin


def fixture_session(allow=False):
    session=Mock()
    session.profile=dict(name='dev',host='ubuntu.example.test',port=2222,user='developer',key_path='/client/key',tools_path='/srv/tools',connect_timeout=10,request_timeout=300,allow_archive_create=allow,pin=pin())
    session.state='connected'
    session.capabilities={'version':'0.004-A','operations':list(rc.READ_OPERATIONS)+(['archive.create'] if allow else [])}
    settings={'configuration':{**core.DEFAULTS,'repo':'/server/repo'},'config_path':'/server/config.json','default_data':'/server/data'}
    workspace={'context':{'version':'0.004-A','repo_status':'ready','repo':'/server/repo','branch':'fixture','head':'a'*40,'dirty':False,
        'profile_status':'local validation passed (not connected)','profile_path':'/server/profile.md','profile_source':'repository',
        'devices':['MAIN'],'hosts':{'MAIN':'192.0.2.1'},'port':22,'user':'admin','key_path':'/server/router-key',
        'data_path':'/server/data','config_path':'/server/config.json','environment':{'python':'3.14.4','platform':'linux','pyside6_available':False,'commands':{}}},
        'profile_available':True,'overrides_active':False,'archive_destination':'/server/data/archives'}
    row={'path':'/server/data/archives/light.zip','name':'light.zip','directory':'/server/data/archives','mode':'light','privacy':'shareable','bytes':1234,'modified':'2026-12-14T00:00:00+00:00','identity':'b'*64,'deletable':True,'reason':''}
    session.load_config.return_value=settings
    session.workspace.return_value=workspace
    session.list_audits.return_value={'entries':[row],'locations':[row['directory']],'warnings':[],'bytes':1234}
    session.verify_light.return_value={'archive':row['path'],'mode':'verify-light','completeness':'PASS','privacy':'shareable'}
    session.create_audit.return_value={'archive':row['path'],'mode':'light','completeness':'PASS','privacy':'shareable'}
    session.diagnostics.return_value=''
    return session,settings,workspace,row


class RemoteGuiAdapterTests(unittest.TestCase):
    def test_setup_command_and_profile_removal_are_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); key=root/'client-key'; key.write_text('PRIVATE-FIXTURE'); key.chmod(0o600)
            key.with_suffix('.pub').write_text('ssh-ed25519 '+encoded()+' not-a-command\n')
            command=setup_command(str(key))
            self.assertIn(rc.enrollment_command(str(key))['command'],command)
            self.assertTrue(command.endswith(FINGERPRINT_COMMAND)); self.assertNotIn('PRIVATE-FIXTURE',command)
            if os.name!='nt':
                subprocess.run(['/bin/sh','-n','-c',command],check=True)
            store=rc.ConnectionStore(root/'profiles')
            session,_,_,_=fixture_session(); p=store.save({**session.profile,'pin':None,'key_path':str(key)})
            with self.assertRaises(core.Refusal):store.remove('dev',{**p,'user':'changed'})
            store.remove('dev',p); self.assertEqual(store.list(),[])
            self.assertEqual(key.read_text(),'PRIVATE-FIXTURE'); self.assertTrue(key.with_suffix('.pub').exists())

    def test_readonly_facade_uses_server_values_and_reviewed_identity(self):
        session,settings,workspace,row=fixture_session()
        adapter=RemoteGuiBackend(session,settings,workspace)
        self.assertEqual(adapter.load_config()['repo'],'/server/repo')
        self.assertEqual(adapter.configuration_paths()['default_data'],'/server/data')
        self.assertEqual(adapter.workspace({}),workspace);session.workspace.assert_not_called()
        self.assertEqual(adapter.workspace({}),workspace);session.workspace.assert_called_once_with()
        inventory=adapter.list_audits({});self.assertFalse(inventory['entries'][0]['deletable'])
        self.assertEqual(adapter.archive_parent(row['path']),row['directory'])
        with self.assertRaises(core.Refusal):adapter.list_audits({},'/client/path')
        with self.assertRaises(core.Refusal):adapter.verify_light({},'/client/local.zip','shareable')
        with self.assertRaises(core.Refusal):adapter.verify_light({},row['path'],'private')
        self.assertEqual(adapter.verify_light({},row['path'],'shareable')['completeness'],'PASS')
        session.verify_light.assert_called_once_with(row['path'],row['identity'],'shareable')
        with self.assertRaises(core.Refusal):adapter.create_reviewed('light','shareable','/server/repo','a'*40,None)
        session.create_audit.assert_not_called();adapter.close();self.assertFalse(adapter.connected())
        session.close.assert_called_once_with()

    def test_optional_create_reviewed_and_no_replay(self):
        session,settings,workspace,row=fixture_session(True)
        adapter=RemoteGuiBackend(session,settings,workspace);progress=Mock()
        with self.assertRaises(core.Refusal):adapter.create_reviewed('backup','shareable','/server/repo','a'*40,progress)
        self.assertEqual(adapter.create_reviewed('light','shareable','/server/repo','a'*40,progress)['archive'],row['path'])
        session.create_audit.assert_called_once_with('light','shareable','/server/repo','a'*40,True,progress)
        session.create_audit.side_effect=rc.OutcomeUnknown('lost result')
        with self.assertRaisesRegex(rc.OutcomeUnknown,'OUTCOME UNKNOWN'):adapter.create_reviewed('light','shareable','/server/repo','a'*40,progress)
        self.assertEqual(session.create_audit.call_count,2)

    def test_connect_failure_closes_session_and_preserves_diagnostics(self):
        session,settings,workspace,_=fixture_session()
        with patch('mervlan_tools.remote_gui_adapter.RemoteBackend',return_value=session):
            adapter=RemoteGuiBackend.connect(session.profile);self.assertEqual(adapter.load_config(),settings['configuration']);adapter.close()
            session.close.reset_mock();session.load_config.return_value={'configuration':{}}
            with self.assertRaises(core.Refusal):RemoteGuiBackend.connect(session.profile)
            session.close.assert_called_once_with()
            session.connect.side_effect=rc.ClientError('connection failed');session.diagnostics.return_value='Permission denied (publickey).'
            with self.assertRaisesRegex(rc.ClientError,'Permission denied'):RemoteGuiBackend.connect(session.profile)

    @unittest.skipIf(os.name=='nt','Server fixture is Ubuntu')
    def test_real_protocol_through_gui_adapter(self):
        from compress_for_audit import audit_zip
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);repo=root/'repo';repo.mkdir()
            for name in audit_zip.REQUIRED:
                path=repo/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('fixture '+name)
            subprocess.run(['git','init','-q',str(repo)],check=True)
            subprocess.run(['git','-C',str(repo),'add','.'],check=True)
            subprocess.run(['git','-C',str(repo),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture'],check=True)
            env={'MERVLAN_TOOLS_CONFIG':str(root/'server-config'/'config.json'),'XDG_DATA_HOME':str(root/'server-data')}
            p={**fixture_session(True)[0].profile,'request_timeout':30}
            with patch.dict(os.environ,env),patch.object(rc,'ssh_argv',return_value=[sys.executable,'-m','mervlan_tools','remote-session','--allow-archive-create']):
                core.save_config({**core.DEFAULTS,'repo':str(repo)});original=core.config_path().read_bytes()
                adapter=RemoteGuiBackend.connect(p,root=root/'client')
                try:
                    context=adapter.workspace({})['context'];self.assertEqual(context['repo'],str(repo))
                    self.assertEqual(adapter.list_audits({})['entries'],[])
                    progress=[];result=adapter.create_reviewed('light','shareable',context['repo'],context['head'],progress.append)
                    self.assertTrue(progress);row=adapter.list_audits({})['entries'][0]
                    self.assertEqual(row['path'],result['archive']);self.assertFalse(row['deletable'])
                    self.assertEqual(adapter.verify_light({},row['path'],'shareable')['completeness'],'PASS')
                    self.assertEqual(core.config_path().read_bytes(),original)
                finally:adapter.close()
