"""Local-only router identity and optional read-only protocol contract."""
import io
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mervlan_tools import core, router_identity as ri
from mervlan_tools.backend import LocalBackend
from mervlan_tools.remote_session import Session, READ_OPERATIONS
from mervlan_tools.remote_client import RemoteBackend
from mervlan_tools.remote_gui_adapter import RemoteGuiBackend
from test_remote_client import encoded
from test_remote_gui_adapter import fixture_session


@unittest.skipUnless(os.name == 'posix', 'Linux operational host fixtures')
class IdentityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.key = self.root/'router identity'
        self.key.write_text('PRIVATE-FIXTURE'); self.key.chmod(0o600)
        self.pub = self.key.with_name(self.key.name+'.pub')
        self.line = 'ssh-ed25519 '+encoded()
        self.pub.write_text(self.line+' ignored comment $(nope)\n'); self.pub.chmod(0o644)

    def derived(self, line=None, rc=0):
        return subprocess.CompletedProcess([], rc, ((line or self.line)+'\n').encode(), b'PRIVATE-DIAGNOSTIC')

    def test_verified_public_only_and_manual_guidance(self):
        with patch.object(ri.shutil,'which',return_value='/usr/bin/ssh-keygen'), patch.object(ri.subprocess,'run',return_value=self.derived()) as run:
            r=ri.inspect(str(self.key))
        self.assertEqual(r['public_key'],self.line)
        self.assertTrue(r['correspondence_verified']); self.assertFalse(r['router_contact'])
        self.assertIn('SHA256:',r['fingerprint']); self.assertIn('Authorized Keys',r['enrollment']); self.assertIn('Remove only',r['removal'])
        self.assertNotIn('PRIVATE',json.dumps(r)); self.assertNotIn('$(nope)',json.dumps(r))
        self.assertEqual(run.call_args.args[0],['/usr/bin/ssh-keygen','-y','-P','','-f',str(self.key)])
        self.assertEqual(self.key.read_text(),'PRIVATE-FIXTURE')

    def test_mismatch_refused(self):
        with patch.object(ri.shutil,'which',return_value='/usr/bin/ssh-keygen'), patch.object(ri.subprocess,'run',return_value=self.derived('ssh-ed25519 '+encoded(marker=b'y'))):
            with self.assertRaisesRegex(core.Refusal,'does not match'): ri.inspect(str(self.key))

    def test_encrypted_or_missing_tool_is_unverified(self):
        with patch.object(ri.shutil,'which',return_value=None):
            self.assertFalse(ri.inspect(str(self.key))['correspondence_verified'])
        with patch.object(ri.shutil,'which',return_value='/usr/bin/ssh-keygen'), patch.object(ri.subprocess,'run',return_value=self.derived(rc=1)):
            self.assertFalse(ri.inspect(str(self.key))['correspondence_verified'])

    def test_missing_public_file_is_derived_without_writing(self):
        self.pub.unlink()
        with patch.object(ri.shutil,'which',return_value='/usr/bin/ssh-keygen'), patch.object(ri.subprocess,'run',return_value=self.derived()):
            r=ri.inspect(str(self.key))
        self.assertTrue(r['correspondence_verified']); self.assertFalse(r['public_file_present'])
        self.assertEqual(r['public_key'],self.line); self.assertFalse(self.pub.exists())
        with patch.object(ri.shutil,'which',return_value=None):
            with self.assertRaises(core.Refusal):ri.inspect(str(self.key))

    def test_refuse_symlink_malformed_writable_and_special_public(self):
        self.pub.unlink(); self.pub.symlink_to(self.key)
        with self.assertRaises(OSError): ri.inspect(str(self.key))
        self.pub.unlink(); self.pub.write_text('not a key')
        with self.assertRaises(core.Refusal): ri.inspect(str(self.key))
        self.pub.write_text(self.line); self.pub.chmod(0o666)
        with self.assertRaises(core.Refusal): ri.inspect(str(self.key))
        self.pub.unlink(); os.mkfifo(self.pub)
        with self.assertRaises(core.Refusal): ri.inspect(str(self.key))

    def test_configured_identity_and_local_explicit_identity(self):
        with patch.object(core,'context',return_value={'key_path':str(self.key),'devices':['MAIN']}), patch.object(ri.shutil,'which',return_value=None):
            self.assertEqual(LocalBackend().router_identity_guide({})['devices'],['MAIN'])
            self.assertEqual(LocalBackend().router_identity_guide({},str(self.key))['key_path'],str(self.key))
        with patch.object(core,'context',return_value={}):
            with self.assertRaises(core.Refusal): ri.configured({})

    def test_real_session_resolves_configured_public_only(self):
        from test_remote_session import RemoteSessionTests, HELLO, request
        fixture=RemoteSessionTests('test_handshake_and_local_parity')
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        public=fixture.key.with_name(fixture.key.name+'.pub')
        public.write_text(self.line+' comment\n'); public.chmod(0o644)
        before=core.config_path().read_bytes()
        original=fixture.key.read_bytes()
        with patch.object(ri.shutil,'which',return_value=None):
            code, replies=fixture.run_session(HELLO,request(2,ri.OPERATION),request(3,'session.close'))
        self.assertEqual(code,0)
        data=replies[1]['result']
        self.assertEqual(data['public_key'],self.line)
        self.assertEqual(data['key_path'],str(fixture.key))
        self.assertEqual(data['devices'],['MAIN'])
        self.assertNotIn('PRIVATE-FIXTURE-CONTENTS',json.dumps(replies))
        self.assertEqual(core.config_path().read_bytes(),before)
        self.assertEqual(fixture.key.read_bytes(),original)

    @unittest.skipUnless(shutil.which('ssh-keygen'),'real OpenSSH utility unavailable')
    def test_native_generated_pair(self):
        target=self.root/'new-identity'; core.generate_key(str(target),True)
        r=ri.inspect(str(target)); self.assertTrue(r['correspondence_verified'])
        self.assertEqual(target.stat().st_mode & 0o777,0o600)
        with self.assertRaises(core.Refusal): core.generate_key(str(target),True)


class ProtocolGuideTests(unittest.TestCase):
    def test_only_configured_key_no_arbitrary_path_or_remote_write(self):
        backend=Mock(); backend.load_config.return_value={}; backend.router_identity_guide.return_value={'public_key':'fixture public only','router_contact':False}
        requests=[{'id':i,'op':op,'params':params} for i,(op,params) in enumerate([
            ('hello',{'protocol':1}), (ri.OPERATION,{}), (ri.OPERATION,{'key_path':'/other/key'}), ('key.generate',{}), ('key.delete',{}), ('session.close',{})],1)]
        sink=io.BytesIO(); source=io.BytesIO(b''.join(json.dumps(r).encode()+b'\n' for r in requests))
        self.assertEqual(Session(backend,source,sink).run(),0)
        replies=[json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertIn(ri.OPERATION,replies[0]['result']['operations']); self.assertFalse(replies[0]['result']['router_operations'])
        self.assertEqual(replies[1]['result'],backend.router_identity_guide.return_value)
        backend.router_identity_guide.assert_called_once_with({})
        self.assertTrue(all(x['code']=='refused' for x in replies[2:5])); self.assertTrue(replies[5]['result']['closed'])

    def test_old_server_supported_and_remote_paths_never_forwarded(self):
        session,settings,workspace,_=fixture_session()
        adapter=RemoteGuiBackend(session,settings,workspace)
        with self.assertRaises(core.Refusal):adapter.router_identity_guide({})
        session.capabilities['operations'].append(ri.OPERATION)
        adapter=RemoteGuiBackend(session,settings,workspace)
        with self.assertRaises(core.Refusal):adapter.router_identity_guide({},'/client/private')
        adapter.router_identity_guide({})
        session.router_identity_guide.assert_called_once_with()

    def test_optional_capability_compatibility(self):
        client=object.__new__(RemoteBackend); client.profile={'allow_archive_create':False}
        hello=dict(protocol=1,version='fixture',operations=list(READ_OPERATIONS),router_operations=False,archive_create=False,sequential=True,max_request_bytes=65536,max_response_bytes=8388608)
        self.assertNotIn(ri.OPERATION,client._validate_hello(hello)['operations'])
        self.assertIn(ri.OPERATION,client._validate_hello({**hello,'operations':hello['operations']+[ri.OPERATION]})['operations'])


@unittest.skipUnless(importlib.util.find_spec('PySide6'), 'optional PySide6 unavailable')
class RouterGuideGuiTests(unittest.TestCase):
    def test_dialog_copy_buttons_and_unverified_state(self):
        os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
        from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QWidget
        from mervlan_tools.gui import Window
        app=QApplication.instance() or QApplication([])
        parent=QWidget()
        base={'status':'fixture', 'fingerprint':'SHA256:fixture','key_path':'/server/key',
              'public_key':'ssh-ed25519 '+encoded(),'enrollment':ri.ENROLLMENT,'removal':ri.REMOVAL}
        def check_dialog(dialog):
            buttons={b.text():b for b in dialog.findChildren(QPushButton)}
            self.assertEqual(buttons['Copy public key'].isEnabled(), expected)
            if expected:
                buttons['Copy public key'].click()
                self.assertEqual(app.clipboard().text(),base['public_key'])
            buttons['Copy instructions'].click()
            self.assertIn('Authorized Keys',app.clipboard().text())
            return 0
        try:
            for expected in (True,False):
                with patch.object(QDialog,'exec',check_dialog):
                    Window.show_router_guide(parent,{**base,'correspondence_verified':expected})
        finally:parent.close();app.processEvents()
