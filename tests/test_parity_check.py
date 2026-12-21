"""C qualification: same-host parity and real local-pipe server fixtures."""
import copy
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from compress_for_audit import audit_zip
from mervlan_tools import core, parity_check as pc, remote_client as rc
from mervlan_tools.backend import LocalBackend
from mervlan_tools.remote_gui_adapter import RemoteGuiBackend
from test_remote_gui_adapter import fixture_session


class ParityTests(unittest.TestCase):
    def fixture(self):
        session, settings, workspace, row = fixture_session()
        session.capabilities.update(protocol=1, router_operations=False, archive_create=False)
        session.profile['host'] = '127.0.0.1'
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(side_effect=lambda *a: setattr(session, 'state', 'disconnected'))
        backend = Mock()
        backend.load_config.return_value = settings['configuration']
        backend.configuration_paths.return_value = {k: settings[k] for k in ('config_path', 'default_data')}
        backend.workspace.return_value = copy.deepcopy(workspace)
        backend.list_audits.return_value = copy.deepcopy(session.list_audits.return_value)
        session.list_audits.return_value['entries'][0].update(deletable=False, reason='Remote deletion is disabled.')
        session.workspace.return_value['context']['environment']['python'] = 'different interpreter'
        return backend, session, Mock(return_value=session)

    def test_equivalent_views_and_read_only_session(self):
        local, session, factory = self.fixture()
        report = pc.compare(local, factory, {**session.profile, 'allow_archive_create': True})
        self.assertEqual(report['status'], 'PASS')
        self.assertFalse(factory.call_args.args[0]['allow_archive_create'])
        self.assertEqual(report['remote_audits'], 1)
        session.create_audit.assert_not_called(); session.verify_light.assert_not_called()
        self.assertNotIn('/server/', str(report))

    def test_differences_and_drift_not_pass(self):
        local, session, factory = self.fixture()
        session.list_audits.return_value['entries'][0]['identity'] = 'c'*64
        report = pc.compare(local, factory, session.profile)
        self.assertEqual(report['checks']['inventory'], 'FAIL')
        local, session, factory = self.fixture()
        changed = copy.deepcopy(local.workspace.return_value)
        changed['context']['head'] = 'c'*40
        local.workspace.side_effect = [local.workspace.return_value, changed]
        report = pc.compare(local, factory, session.profile)
        self.assertEqual(report['status'], 'UNSTABLE')
        self.assertEqual(report['checks']['workspace'], 'UNSTABLE')

    def test_restrictions_and_warnings(self):
        local, session, factory = self.fixture()
        with self.assertRaises(core.Refusal):
            pc.compare(local, factory, {**session.profile, 'host': '192.0.2.1'})
        factory.assert_not_called(); local.load_config.assert_not_called()
        session.list_audits.return_value['entries'][0]['deletable'] = True
        session.list_audits.return_value['warnings'] = ['fixture warning']
        report = pc.compare(local, factory, session.profile)
        self.assertEqual(report['checks']['remote_deletion_disabled'], 'FAIL')
        self.assertEqual(report['checks']['no_inventory_warnings'], 'FAIL')

    @unittest.skipIf(os.name == 'nt', 'Ubuntu operational fixture')
    def test_real_pipe_bidirectional_archive_parity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); repo = root/'source with spaces'; repo.mkdir()
            for name in audit_zip.REQUIRED:
                path = repo/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text('fixture '+name)
            subprocess.run(['git','init','-q',str(repo)],check=True)
            subprocess.run(['git','-C',str(repo),'add','.'],check=True)
            subprocess.run(['git','-C',str(repo),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture'],check=True)
            key = root/'identity'; key.write_text('PRIVATE-FIXTURE'); key.chmod(0o600)
            profile = repo/core.PROFILE_REL; profile.parent.mkdir(exist_ok=True)
            profile.write_text('SSH_USER=fixture\nSSH_PORT=2222\nSSH_KEY_PATH='+str(key)+'\nMAIN_ROUTER_HOST=192.0.2.1\n')
            p = {**fixture_session(True)[0].profile, 'host':'127.0.0.1','request_timeout':30}
            env = {'MERVLAN_TOOLS_CONFIG':str(root/'config'/'config.json'),'XDG_DATA_HOME':str(root/'data')}
            def argv(profile, known):
                return [sys.executable,'-m','mervlan_tools','remote-session'] + (['--allow-archive-create'] if profile['allow_archive_create'] else [])
            with patch.dict(os.environ,env), patch.object(rc,'ssh_argv',side_effect=argv):
                for name in ('MERVLAN_PROJECT_ROOT','MERVLAN_SSH_PROFILE'):
                    os.environ.pop(name,None)
                config = core.save_config({**core.DEFAULTS,'repo':str(repo)})
                original = core.config_path().read_bytes(); local = LocalBackend()
                context = local.workspace(config)['context']
                native = local.archive(config,'light',local.archive_preview(config,'light','private')['destination'],True,False,'private')
                adapter = RemoteGuiBackend.connect(p,root=root/'client')
                try:
                    rows = adapter.list_audits({})['entries']; row = next(r for r in rows if r['path']==native['archive'])
                    self.assertEqual(adapter.verify_light({},row['path'],'private'),local.verify_light(config,row['path'],'private'))
                    for mode, privacy in [('light','shareable'),('full','private')]:
                        progress=[]; result=adapter.create_reviewed(mode,privacy,context['repo'],context['head'],progress.append)
                        self.assertTrue(progress); self.assertEqual(result['completeness'],'PASS')
                        with zipfile.ZipFile(result['archive']) as z:
                            names={n.removeprefix(repo.name+'/') for n in z.namelist()}
                            self.assertEqual(core.PROFILE_REL.as_posix() in names,privacy=='private')
                        row=next(r for r in adapter.list_audits({})['entries'] if r['path']==result['archive'])
                        self.assertFalse(row['deletable'])
                        if mode=='light':
                            self.assertEqual(adapter.verify_light({},row['path'],privacy),local.verify_light(config,row['path'],privacy))
                finally: adapter.close()
                report=pc.compare(local,lambda prof:rc.RemoteBackend(prof,root=root/'client'),p)
                self.assertEqual(report['status'],'PASS',report)
                self.assertEqual(report['remote_audits'],3)
                self.assertEqual(core.config_path().read_bytes(),original)
                self.assertEqual(key.read_text(),'PRIVATE-FIXTURE')
