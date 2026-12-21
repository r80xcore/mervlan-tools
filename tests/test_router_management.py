"""A2: host-owned configuration and key creation, no network or user files."""
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from mervlan_tools import core, router_identity as ri
from mervlan_tools import remote_client as rc
from mervlan_tools.remote_session import Session, CONFIG_WRITE_OPERATIONS, READ_OPERATIONS
from mervlan_tools.remote_gui_adapter import RemoteGuiBackend
from test_remote_session import HELLO, request, frames
import test_remote_session as fixture_module
from test_remote_gui_adapter import fixture_session


@unittest.skipUnless(os.name == 'posix', 'Ubuntu operational host fixtures')
class HostManagementTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture_module.RemoteSessionTests('test_handshake_and_local_parity')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.old = core.config_path().read_bytes()
        self.profile = self.fixture.profile.read_bytes()
        self.oldkey = self.fixture.key.read_bytes()
        self.config = self.fixture.config

    def execute(self, *requests, allow=False, sink=None):
        out = sink or io.BytesIO()
        code = Session(self.fixture.backend, io.BytesIO(frames(HELLO,*requests)),out,
                       allow_config_write=allow).run()
        return code, [json.loads(line) for line in out.getvalue().splitlines()]

    def test_default_refusal_and_exact_parameters(self):
        changed = {**self.config,'archive_location':'repository'}
        _, denied=self.execute(request(2,'config.save',configuration=changed,acknowledged=True),request(3,'router.identity-create',acknowledged=True),request(4,'router.identity-list'))
        self.assertTrue(all(r['code']=='refused' for r in denied[1:]))
        for allow in (False,True):
            _, results=self.execute(request(2,'config.save',configuration=changed,acknowledged=1),
                request(3,'router.identity-create',acknowledged=True,path='/tmp/other'),
                request(4,'router.identity-list',directory='/tmp'),request(5,'profile.edit'),
                request(6,'key.delete'),request(7,'shell.exec'),
                request(8,'config.save',configuration={**changed,'unknown':'x'},acknowledged=True),
                request(9,'config.save',configuration={**changed,'repo':'C:\\client'},acknowledged=True),
                request(10,'router.identity-create',acknowledged=False),
                request(11,'config.save',configuration={**changed,'key':str(self.fixture.base/'missing')},acknowledged=True),allow=allow)
            self.assertEqual(set(results[0]['result']['operations']).intersection(CONFIG_WRITE_OPERATIONS),
                             set(CONFIG_WRITE_OPERATIONS) if allow else set())
            self.assertTrue(all(r['code']=='refused' for r in results[1:]))
        self.assertEqual(core.config_path().read_bytes(),self.old)
        self.assertFalse(core.managed_router_keys().exists())

    def test_save_updates_session_snapshot_and_preserves_profile(self):
        changed={**self.config,'archive_location':'repository'}
        code, results=self.execute(request(2,'config.save',configuration=changed,acknowledged=True),
            request(3,'config.get'),request(4,'workspace.get'),allow=True)
        self.assertEqual(code,0)
        self.assertEqual(results[1]['result']['configuration'],changed)
        self.assertEqual(results[2]['result']['configuration'],changed)
        self.assertIn('original ZIP filenames',results[3]['result']['archive_destination'])
        self.assertEqual(core.load_config(),changed)
        self.assertEqual(self.fixture.profile.read_bytes(),self.profile)
        self.assertEqual(self.fixture.key.read_bytes(),self.oldkey)

    @unittest.skipUnless(shutil.which('ssh-keygen'),'real OpenSSH utility unavailable')
    def test_generate_list_select_verify_and_keep_old_identity(self):
        code,replies=self.execute(request(2,'router.identity-list'),request(3,'router.identity-create',acknowledged=True),
            request(4,'router.identity-create',acknowledged=True),request(5,'router.identity-list'),allow=True)
        self.assertEqual(code,0); self.assertEqual(replies[1]['result']['keys'],[])
        first,second=(r['result'] for r in replies[2:4]); key=Path(first['key_path'])
        self.assertTrue(first['correspondence_verified']);self.assertFalse(first['router_contact'])
        self.assertNotEqual(first['key_path'],second['key_path'])
        self.assertEqual(key.parent,core.managed_router_keys())
        self.assertEqual(key.stat().st_mode & 0o777,0o600)
        self.assertEqual(key.parent.stat().st_mode & 0o777,0o700)
        self.assertEqual(set(replies[4]['result']['keys']),{first['key_path'],second['key_path']})
        self.assertNotIn('PRIVATE KEY',json.dumps(replies))
        self.assertEqual(core.config_path().read_bytes(),self.old)
        old=key.read_bytes()
        changed={**self.config,'key':str(key)}
        _,replies=self.execute(request(2,'config.save',configuration=changed,acknowledged=True),
             request(3,ri.OPERATION),request(4,'workspace.get'),allow=True)
        guide=replies[2]['result']
        self.assertEqual(guide['fingerprint'],first['fingerprint'])
        self.assertTrue(guide['correspondence_verified'])
        self.assertEqual(replies[3]['result']['context']['key_path'],str(key))
        self.assertEqual(key.read_bytes(),old);self.assertEqual(self.fixture.key.read_bytes(),self.oldkey)
        self.assertEqual(self.fixture.profile.read_bytes(),self.profile)

    def test_managed_symlink_and_non_private_directory_refused(self):
        folder=core.managed_router_keys()
        target=self.fixture.base/'other';target.mkdir(mode=0o700)
        folder.symlink_to(target,target_is_directory=True)
        with self.assertRaises(core.Refusal):ri.create_managed(self.config)
        with self.assertRaises(core.Refusal):ri.list_managed()
        self.assertEqual(list(target.iterdir()),[])
        folder.unlink();folder.mkdir(mode=0o755)
        with self.assertRaises(core.Refusal):ri.create_managed(self.config)
        with self.assertRaises(core.Refusal):ri.list_managed()

    def test_managed_keys_excluded_even_if_not_active(self):
        # Audits must exclude managed key storage even when the user has not
        # selected a generated key and uses a custom private data directory.
        with patch.object(core,'managed_router_keys',return_value=self.fixture.root/'managed'):
            exclusions=core.audit_exclusions(self.config,self.fixture.root,privacy='shareable')
        self.assertIn('managed',exclusions)

    def test_stale_session_refused_before_mutation(self):
        changed={**self.config,'archive_location':'repository'}
        with patch.object(self.fixture.backend,'load_config',side_effect=[self.config,changed]):
            _,replies=self.execute(request(2,'router.identity-create',acknowledged=True),allow=True)
        self.assertEqual(replies[-1]['code'],'refused')
        self.assertFalse(core.managed_router_keys().exists())

    @unittest.skipUnless(shutil.which('ssh-keygen'),'real OpenSSH utility unavailable')
    def test_lost_generation_result_leaves_recoverable_key_and_no_selection(self):
        class Lost(io.BytesIO):
            def write(self,data):
                if b'"id":2,"type":"result"' in data: raise BrokenPipeError()
                return super().write(data)
        code,replies=self.execute(request(2,'router.identity-create',acknowledged=True),allow=True,sink=Lost())
        self.assertEqual(code,1);self.assertEqual(len(replies),1)
        self.assertEqual(len(ri.list_managed()['keys']),1)
        self.assertEqual(core.config_path().read_bytes(),self.old)

    @unittest.skipUnless(shutil.which('ssh-keygen'),'real OpenSSH utility unavailable')
    def test_real_client_adapter_over_pipes(self):
        p={**fixture_session()[0].profile,'allow_config_write':True,'request_timeout':30}
        argv=[sys.executable,'-m','mervlan_tools','remote-session','--allow-config-write']
        with patch.object(rc,'ssh_argv',return_value=argv):
            adapter=RemoteGuiBackend.connect(p,root=self.fixture.base/'client')
            try:
                self.assertTrue(adapter.supports('config.save'))
                generated=adapter.create_router_identity()
                self.assertIn(generated['key_path'],adapter.list_router_identities()['keys'])
                self.assertEqual(adapter.load_config(),self.config)
                selected=adapter.save_config({**self.config,'key':generated['key_path']})
                self.assertEqual(adapter.load_config(),selected)
                self.assertEqual(adapter.workspace(selected)['context']['key_path'],generated['key_path'])
                self.assertEqual(adapter.router_identity_guide(selected)['fingerprint'],generated['fingerprint'])
            finally:adapter.close()


class ManagementClientTests(unittest.TestCase):
    def test_capability_permission_and_old_profile_compatibility(self):
        p=fixture_session()[0].profile
        self.assertNotIn('allow_config_write',rc.validate_profile(p))
        self.assertTrue(rc.validate_profile({**p,'allow_config_write':True})['allow_config_write'])
        with self.assertRaises(core.Refusal):rc.validate_profile({**p,'allow_config_write':'yes'})
        client=object.__new__(rc.RemoteBackend); client.profile=p
        base=dict(protocol=1,version='fixture',operations=list(READ_OPERATIONS),router_operations=False,
                  archive_create=False,sequential=True,max_request_bytes=65536,max_response_bytes=8388608)
        client._validate_hello(base)
        offered={**base,'operations':[*base['operations'],*CONFIG_WRITE_OPERATIONS]}
        with self.assertRaises(rc.ClientError):client._validate_hello(offered)
        client.profile={**p,'allow_config_write':True}
        self.assertIn('config.save',client._validate_hello(offered)['operations'])
        with self.assertRaises(rc.ClientError):client._validate_hello({**base,'operations':[*base['operations'],'config.save']})

    def test_adapter_refusal_and_no_replay(self):
        session,settings,workspace,_=fixture_session()
        adapter=RemoteGuiBackend(session,settings,workspace)
        with self.assertRaises(core.Refusal):adapter.save_config(settings['configuration'])
        with self.assertRaises(core.Refusal):adapter.create_router_identity()
        with self.assertRaises(core.Refusal):adapter.list_router_identities()
        session.capabilities['operations']+=list(CONFIG_WRITE_OPERATIONS)
        adapter=RemoteGuiBackend(session,settings,workspace)
        session.create_router_identity.side_effect=rc.OutcomeUnknown('lost')
        with self.assertRaisesRegex(rc.OutcomeUnknown,'OUTCOME UNKNOWN'):adapter.create_router_identity()
        session.create_router_identity.assert_called_once_with()
        session.save_config.side_effect=rc.OutcomeUnknown('lost')
        with self.assertRaisesRegex(rc.OutcomeUnknown,'OUTCOME UNKNOWN'):adapter.save_config(settings['configuration'])
        session.save_config.assert_called_once_with(settings['configuration'])
        self.assertEqual(adapter.load_config(),settings['configuration'])

    def test_client_mutations_never_retry_on_missing_terminal(self):
        # Actual pipe peer exits immediately after accepting the mutation.
        peer="""import sys,json
for line in sys.stdin:
    r=json.loads(line)
    if r['op']=='hello':
        print(json.dumps({'id':r['id'],'type':'result','result':dict(protocol=1,version='fixture',operations=%r,router_operations=False,archive_create=False,sequential=True,max_request_bytes=65536,max_response_bytes=8388608)}),flush=True)
    else:
        sys.exit(0)
""" % list((*READ_OPERATIONS,*CONFIG_WRITE_OPERATIONS))
        p={**fixture_session()[0].profile,'allow_config_write':True,'request_timeout':3}
        for action in ('save_config','create_router_identity'):
            with self.subTest(action=action),tempfile.TemporaryDirectory() as tmp,patch.object(rc,'ssh_argv',return_value=[sys.executable,'-u','-c',peer]):
                client=rc.RemoteBackend(p,root=Path(tmp)/'client');client.connect()
                try:
                    with self.assertRaises(rc.OutcomeUnknown):
                        getattr(client,action)(core.DEFAULTS) if action=='save_config' else getattr(client,action)()
                    self.assertEqual(client.state,'failed')
                    self.assertEqual(client._id,2)
                finally:client.close()


@unittest.skipUnless(importlib.util.find_spec('PySide6'),'optional PySide6 unavailable')
class ManagementGuiTests(unittest.TestCase):
    def test_remote_generation_save_and_guide_terminal_state(self):
        os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
        from PySide6.QtWidgets import QApplication,QMessageBox
        from PySide6.QtCore import QSettings
        from mervlan_tools.gui import Window
        app=QApplication.instance() or QApplication([])
        session,settings,workspace,_=fixture_session()
        session.capabilities['operations'] += [ri.OPERATION,*CONFIG_WRITE_OPERATIONS]
        adapter=RemoteGuiBackend(session,settings,workspace)
        generated={'key_path':'/server/config/router-identities/mervlan-router-'+'a'*32,
                   'status':'Public/private correspondence verified locally.',
                   'correspondence_verified':True}
        session.create_router_identity.return_value=generated
        session.router_identity_guide.return_value=generated
        desktop=Mock()
        with tempfile.TemporaryDirectory() as tmp:
            desktop.preferences.return_value=QSettings(str(Path(tmp)/'client.ini'),QSettings.Format.IniFormat)
            w=Window(backend=adapter,desktop=desktop);w.show()
            def wait():
                deadline=time.monotonic()+10
                while w.worker and time.monotonic()<deadline:
                    app.processEvents();time.sleep(.01)
                self.assertIsNone(w.worker)
            try:
                wait();self.assertTrue(w.fields['repo'].isEnabled());self.assertFalse(w.browse_buttons['repo'].isEnabled())
                self.assertTrue(w.save_btn.isEnabled());self.assertTrue(w.create_key_btn.isEnabled())
                with patch.object(QMessageBox,'question',return_value=QMessageBox.StandardButton.Yes),patch.object(w,'show_router_guide') as shown:
                    w.create_key();wait()
                    shown.assert_called_once_with(generated)
                    self.assertEqual(w.fields['key'].text(),generated['key_path'])
                    self.assertEqual(w.config['key'],'')
                    self.assertIn('Save configuration',w.footer.text())
                    changed={**w.config,'key':generated['key_path']}
                    session.save_config.return_value={**settings,'configuration':changed}
                    w.save();wait();self.assertEqual(w.config,changed)
                    self.assertEqual(adapter.load_config(),changed)
                    session.save_config.assert_called_once_with(changed)
                    w.router_guide();wait()
                    self.assertIn('verified locally',w.footer.text())
                    self.assertIn('Router authentication not tested',w.identity_status.text())
                    self.assertTrue(w.progress.isHidden())
                    self.assertEqual(shown.call_count,2)
                desktop.choose_save_file.assert_not_called()
            finally:
                if w.worker:wait()
                w.close();wait();app.processEvents()
