"""D fixture qualification. No network, actual user config or production checkout."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from compress_for_audit import audit_zip
from mervlan_tools import VERSION, core
from mervlan_tools.backend import LocalBackend
from mervlan_tools.remote_session import MAX_REQUEST, Session


def request(ident, op, **params):
    return {'id': ident, 'op': op, 'params': params}


def frames(*requests):
    return b''.join(json.dumps(r).encode() + b'\n' for r in requests)


HELLO = request(1, 'hello', protocol=1)


class RemoteSessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / 'source with spaces'
        self.root.mkdir()
        for name in audit_zip.REQUIRED:
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('fixture ' + name)
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        subprocess.run(['git', '-C', str(self.root), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(self.root), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'fixture'], check=True)
        env = patch.dict(os.environ, {'MERVLAN_TOOLS_CONFIG': str(self.base/'config'/'config.json'),
                                      'XDG_DATA_HOME': str(self.base/'data'),
                                      'MERVLAN_TOOLS_PYTHON': sys.executable})
        env.start(); self.addCleanup(env.stop)
        for name in ('MERVLAN_PROJECT_ROOT', 'MERVLAN_SSH_PROFILE', 'DISPLAY', 'WAYLAND_DISPLAY'):
            os.environ.pop(name, None)
        self.key = self.base/'identity'
        self.key.write_text('PRIVATE-FIXTURE-CONTENTS'); self.key.chmod(0o600)
        self.profile = self.root/core.PROFILE_REL
        self.profile.parent.mkdir(parents=True, exist_ok=True)
        self.profile.write_text('SSH_USER=fixture\nSSH_PORT=2222\nSSH_KEY_PATH='+str(self.key)+'\nMAIN_ROUTER_HOST=192.0.2.1\n')
        self.config = core.save_config({**core.DEFAULTS, 'repo': str(self.root)})
        self.backend = LocalBackend()
        self.head = core.repo_info(self.root)['head']

    def run_session(self, *requests, raw=None, allow=False, backend=None, sink=None):
        dest = sink or io.BytesIO()
        code = Session(backend or self.backend, io.BytesIO(frames(*requests) if raw is None else raw), dest, allow).run()
        data = [json.loads(line) for line in dest.getvalue().splitlines()]
        return code, data

    def create_req(self, ident=2, **overrides):
        return request(ident, 'archive.create', **{**dict(mode='light', privacy='shareable', acknowledged=True,
                        repo=str(self.root), head=self.head), **overrides})

    def test_handshake_and_local_parity(self):
        before = core.config_path().read_bytes()
        code, result = self.run_session(HELLO, request(2,'workspace.get'), request(3,'config.get'), request(4,'archive.list'), request(5,'session.close'))
        self.assertEqual(code,0)
        self.assertEqual(result[0]['result']['version'], VERSION)
        self.assertFalse(result[0]['result']['archive_create'])
        self.assertEqual(result[1]['result'], self.backend.workspace(self.config))
        self.assertEqual(result[2]['result']['configuration'], self.config)
        self.assertEqual(result[3]['result']['entries'], [])
        self.assertEqual(result[-1]['result'], {'closed':True})
        self.assertEqual(core.config_path().read_bytes(), before)
        self.assertNotIn('PRIVATE-FIXTURE-CONTENTS', json.dumps(result))

    def test_handshake_refuses_before_operation(self):
        for msg in (request(1,'hello',protocol=2), request(1,'hello',protocol=True), request(1,'workspace.get')):
            with self.subTest(msg=msg):
                code, result = self.run_session(msg)
                self.assertEqual(code,3); self.assertEqual(result[0]['code'],'incompatible')

    def test_malformed_bounded_and_duplicate_frames(self):
        for raw in (b'{"id":1,"id":1,"op":"hello","params":{"protocol":1}}\n', b'\xff\n',
                    b'{}\n', b' '*(MAX_REQUEST+1)+b'\n', b'{"id":1',
                    b'{"id":true,"op":"hello","params":{"protocol":1}}\n',
                    b'{"id":1,"op":"hello","params":{"protocol":NaN}}\n'):
            with self.subTest(raw=raw[:64]):
                code, result = self.run_session(raw=raw)
                self.assertEqual(code,3); self.assertEqual(result[0]['code'],'protocol_error')

    def test_repeated_id_terminates_without_dispatch(self):
        code, result = self.run_session(HELLO, request(1,'archive.list'))
        self.assertEqual(code,3); self.assertEqual(result[-1]['code'],'protocol_error')

    def test_no_arbitrary_dispatch_or_client_config(self):
        code, result = self.run_session(HELLO, self.create_req(), request(3,'archive.delete'), request(4,'key.generate'),
            request(5,'config.save'), request(6,'shell.exec',command='anything'), request(7,'workspace.get',config={'repo':'/'}),
            request(8,'archive.list',extra_directory='/'), request(9,'workspace.get'))
        self.assertEqual(code,0)
        self.assertTrue(all(r['code']=='refused' for r in result[1:-1])); self.assertEqual(result[-1]['type'],'result')
        self.assertFalse((core.default_data()/'archives').exists())

    def test_create_requires_opt_in_ack_and_reviewed_repo(self):
        code, result = self.run_session(HELLO, self.create_req(2,acknowledged=1), self.create_req(3,head='0'*40),
                self.create_req(4,mode='backup'), self.create_req(5,output='/tmp/other.zip'), self.create_req(6,force=True), allow=True)
        self.assertEqual(code,0)
        self.assertTrue(result[0]['result']['archive_create'])
        self.assertTrue(all(r['code']=='refused' for r in result[1:]))
        self.assertFalse((core.default_data()/'archives').exists())

    def test_create_and_verify_reuse_existing_engines(self):
        code, messages = self.run_session(HELLO, self.create_req(), request(3,'archive.list'), allow=True)
        self.assertEqual(code,0)
        progress = [r for r in messages if r['type']=='progress']
        self.assertTrue(any('Inventory' in r['message'] for r in progress))
        self.assertTrue(any('Rechecking' in r['message'] for r in progress))
        result = next(r['result'] for r in messages if r['id']==2 and r['type']=='result')
        self.assertEqual(result['completeness'],'PASS')
        row = messages[-1]['result']['entries'][0]
        self.assertEqual(row['path'],result['archive']); self.assertFalse(row['deletable'])
        code, messages = self.run_session(HELLO, request(2,'archive.verify-light',path=row['path'],identity=row['identity'],privacy='shareable'))
        self.assertEqual(code,0); self.assertEqual(messages[-1]['type'],'result')
        self.assertEqual(messages[-1]['result'],self.backend.verify_light(self.config,row['path'],'shareable'))
        code, messages = self.run_session(HELLO, request(2,'archive.verify-light',path=str(self.key),identity=row['identity'],privacy='shareable'),
            request(3,'archive.verify-light',path=row['path'],identity='0'*64,privacy='shareable'),
            request(4,'archive.verify-light',path=row['path'],identity=row['identity'],privacy='private'))
        self.assertEqual(code,0); self.assertTrue(all(r['code']=='refused' for r in messages[1:]))

    def test_full_private_archive(self):
        code, messages = self.run_session(HELLO, self.create_req(mode='full',privacy='private'), request(3,'archive.list'), allow=True)
        self.assertEqual(code,0)
        result=next(r['result'] for r in messages if r['id']==2 and r['type']=='result')
        self.assertEqual(result['completeness'],'PASS')
        self.assertEqual(result['privacy'],'private')
        self.assertEqual(messages[-1]['result']['entries'][0]['mode'],'full')

    def test_disconnect_after_publication_leaves_unknown_result(self):
        class Disconnect(io.BytesIO):
            def write(self, data):
                if b'"id":2,"type":"result"' in data:
                    raise BrokenPipeError()
                return super().write(data)
        code, messages=self.run_session(HELLO,self.create_req(),allow=True,sink=Disconnect())
        self.assertEqual(code,1)
        self.assertFalse(any(r['id']==2 and r['type']=='result' for r in messages))
        rows=self.backend.list_audits(self.config)['entries']
        self.assertEqual(len(rows),1)
        self.assertEqual(self.backend.verify_light(self.config,rows[0]['path'],'shareable')['privacy'],'shareable')

    def test_canonical_output_never_overwritten(self):
        self.config=core.save_config({**self.config,'archive_location':'repository'})
        out=self.root/core.REPO_ARCHIVES['light']; out.write_bytes(b'old')
        code, result=self.run_session(HELLO,self.create_req(),allow=True)
        self.assertEqual(code,0); self.assertEqual(result[-1]['code'],'refused'); self.assertEqual(out.read_bytes(),b'old')

    def test_configuration_change_refuses(self):
        with patch.object(self.backend,'load_config',side_effect=[self.config,{**self.config,'repo':'/other'}]):
            code, result=self.run_session(HELLO,request(2,'workspace.get'))
        self.assertEqual(code,0); self.assertEqual(result[-1]['code'],'refused')

    def test_disconnect_during_progress_stops_archive_before_publication(self):
        class Disconnect(io.BytesIO):
            def write(self, data):
                if b'Inventory:' in data:
                    raise BrokenPipeError()
                return super().write(data)
        dest=Disconnect()
        code, _=self.run_session(HELLO,self.create_req(),allow=True,sink=dest)
        self.assertEqual(code,1)
        folder=core.default_data()/'archives'
        self.assertTrue(folder.is_dir()); self.assertEqual(list(folder.iterdir()),[])

    def test_subprocess_headless_protocol_stdout_only(self):
        process = subprocess.run(['sh',str(core.TOOLS/'tools.sh'),'remote-session'], input=frames(HELLO,request(2,'workspace.get'),request(3,'session.close')),
            cwd=self.base, capture_output=True, timeout=30)
        self.assertEqual(process.returncode,0,process.stderr)
        messages=[json.loads(line) for line in process.stdout.splitlines()]
        self.assertEqual(len(messages),3)
        self.assertEqual(messages[1]['result']['context']['repo'],str(self.root))


if __name__ == '__main__':
    unittest.main()
