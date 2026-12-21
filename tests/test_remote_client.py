"""Client tests: no network or user files. Real subprocess protocol pipe fixtures."""
import base64
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from mervlan_tools import core
from mervlan_tools import remote_client as rc


def encoded(kind='ssh-ed25519', marker=b'x'):
    k = kind.encode('ascii')
    return base64.b64encode(len(k).to_bytes(4,'big')+k+(32).to_bytes(4,'big')+marker*32).decode('ascii')


def pin(marker=b'x'):
    return rc.key_record('ssh-ed25519', encoded(marker=marker), rc.HOST_TYPES)


# Server fixtures use actual pipes, not a Popen mock. No network. A noisy stderr
# stream also exercises the concurrent drain and bounded diagnostic buffer.
PEER = r'''
import sys,json,time
scenario=sys.argv[1]
for line in sys.stdin:
    q=json.loads(line); i=q['id']; op=q['op']
    def send(kind, **v):
        print(json.dumps(dict(id=i,type=kind,**v)),flush=True)
    if op=='hello':
        sys.stderr.write('diagnostic\n'*12000);sys.stderr.flush()
        send('result',result=dict(protocol=2 if scenario=='bad-version' else 1,version='0.003-D',operations=['config.get','workspace.get','archive.list','archive.verify-light']+(['archive.create'] if scenario in ('create','lost-create','unknown','refusal') else []),router_operations=False,archive_create=scenario in ('create','lost-create','unknown','refusal'),sequential=True,max_request_bytes=65536,max_response_bytes=8388608))
    elif op=='session.close':
        send('result',result={'closed':True});break
    elif scenario=='wrong-id':
        print(json.dumps(dict(id=i+1,type='result',result={})),flush=True)
    elif scenario=='duplicate':
        print('{"id":%s,"id":%s,"type":"result","result":{}}'%(i,i),flush=True)
    elif scenario=='oversize':
        print('x'*(8388608+1),flush=True)
    elif scenario=='timeout':
        time.sleep(20)
    elif scenario=='flood':
        while True: send('progress',message='still working')
    elif scenario=='lost-create' and op=='archive.create':
        send('progress',message='writing');sys.exit(0)
    elif scenario=='unknown' and op=='archive.create':
        send('error',code='outcome_unknown',message='inspect inventory')
    elif scenario=='refusal' and op=='archive.create':
        send('error',code='refused',message='destination exists')
    elif op=='archive.create':
        send('progress',message='Inventory');send('progress',message='Verification');send('result',result={'path':'/srv/a.zip'})
    elif op=='archive.list': send('result',result={'entries':[]})
    elif op=='config.get': send('result',result={'configuration':{}})
    elif op=='workspace.get': send('result',result={'context':{'repo':'/srv/MerVLAN','head':'abc'}})
    elif op=='archive.verify-light': send('result',result={'status':'PASS'})
'''


class RemoteClientTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.key=self.root/'client key'; self.key.write_text('PRIVATE-FIXTURE'); self.key.chmod(0o600)
        self.key.with_name(self.key.name+'.pub').write_text('ssh-ed25519 '+encoded()+' comment with $(nope)\n')
        self.profile=dict(name='dev',host='ubuntu.example.test',port=2222,user='developer',key_path=str(self.key),
                          tools_path="/srv/tools with spaces/owner's tools",connect_timeout=1,request_timeout=2,
                          allow_archive_create=False,pin=None)
        self.store=rc.ConnectionStore(self.root/'profiles')

    def test_profile_lifecycle_and_separate_storage(self):
        p=self.store.save(self.profile)
        self.assertEqual(self.store.list(),[p]);self.assertEqual(self.store.load('DEV'),p)
        if os.name!='nt': self.assertEqual(stat.S_IMODE(self.store.filename('dev').stat().st_mode),0o600)
        with self.assertRaises(core.Refusal): self.store.save(self.profile)
        self.assertEqual(self.store.save({**self.profile,'user':'other'},True)['user'],'other')
        self.assertNotIn('PRIVATE-FIXTURE',self.store.filename('dev').read_text())
        for name in ('../escape','CON','-bad','x/y'):
            with self.assertRaises(core.Refusal): self.store.save({**self.profile,'name':name})
        with self.assertRaises(core.Refusal): self.store.save({**self.profile,'host':'-oProxyCommand=x'})
        for change in ({'port':True},{'port':0},{'user':'root; hi'},{'tools_path':'relative'},{'key_path':'x\nfoo'}, {'host':'user@host'}):
            with self.assertRaises(core.Refusal): rc.validate_profile({**self.profile,**change})

    def test_trust_enrollment_refuses_unverified_and_change(self):
        self.store.save(self.profile)
        with patch.object(rc,'scan_host',return_value=[pin()]):
            with self.assertRaises(core.Refusal): self.store.enroll('dev',pin(b'y')['fingerprint'])
            self.assertIsNone(self.store.load('dev')['pin'])
            self.assertEqual(self.store.enroll('dev',pin()['fingerprint'])['pin'],pin())
        with patch.object(rc,'scan_host',return_value=[pin(b'y')]):
            with self.assertRaises(core.Refusal): self.store.enroll('dev',pin(b'y')['fingerprint'])
        with self.assertRaises(core.Refusal): self.store.save({**self.profile,'host':'different.test'},True)
        self.assertEqual(self.store.save({**self.profile,'user':'other'},True)['pin'],pin())
        with self.assertRaises(core.Refusal): self.store.clear_trust('dev',pin(b'y')['fingerprint'])
        self.assertIsNone(self.store.clear_trust('dev',pin()['fingerprint'])['pin'])
        self.store.save({**self.profile,'host':'different.test'},True)

    def test_scan_is_candidate_only_and_bad_blobs_refuse(self):
        self.store.save(self.profile)
        output=('ubuntu.example.test ssh-ed25519 '+encoded()+'\n').encode()
        with patch.object(rc,'tool',return_value='ssh-keyscan'), patch.object(rc.subprocess,'run',return_value=subprocess.CompletedProcess([],0,output,b'')) as run:
            self.assertEqual(rc.scan_host(self.profile),[pin()]); self.assertEqual(run.call_args.args[0][-1],self.profile['host'])
        self.assertIsNone(self.store.load('dev')['pin'])
        with self.assertRaises(core.Refusal): rc.key_record('ssh-rsa',encoded(),rc.HOST_TYPES)
        with self.assertRaises(core.Refusal): rc.key_record('ssh-ed25519','!bad',rc.HOST_TYPES)

    def test_enrollment_command_public_only(self):
        result=rc.enrollment_command(str(self.key))
        self.assertIn(encoded(),result['command']);self.assertNotIn('PRIVATE-FIXTURE',str(result));self.assertNotIn('$(nope)',result['command'])
        if os.name!='nt':
            home=self.root/'fixture-home';home.mkdir()
            for _ in range(2): subprocess.run(['/bin/sh','-c',result['command']],env={**os.environ,'HOME':str(home)},check=True)
            authorized=home/'.ssh/authorized_keys'
            self.assertEqual(authorized.read_text().split(),['ssh-ed25519',encoded()]);self.assertEqual(stat.S_IMODE(authorized.stat().st_mode),0o600)

    def test_key_generation_and_correspondence_mock(self):
        target=self.root/'keys'/'new identity'
        def fake_run(argv,**kwargs):
            if '-y' in argv: return subprocess.CompletedProcess(argv,0,('ssh-ed25519 '+encoded()+'\n').encode(),b'')
            staged=Path(argv[argv.index('-f')+1]);staged.write_text('NEW-PRIVATE-FIXTURE');staged.with_suffix('.pub').write_text('ssh-ed25519 '+encoded()+'\n')
            return subprocess.CompletedProcess(argv,0,b'',b'')
        with patch.object(rc,'tool',return_value='ssh-keygen'),patch.object(rc.subprocess,'run',side_effect=fake_run):
            with self.assertRaises(core.Refusal): rc.create_identity(str(target))
            result=rc.create_identity(str(target),True)
            self.assertTrue(result['correspondence_verified']);self.assertNotIn('NEW-PRIVATE-FIXTURE',str(result))
            with self.assertRaises(core.Refusal): rc.create_identity(str(target),True)
            self.assertEqual(target.read_text(),'NEW-PRIVATE-FIXTURE')
            if os.name!='nt': self.assertEqual(stat.S_IMODE(target.stat().st_mode),0o600)

    @unittest.skipUnless(shutil.which('ssh-keygen'), 'Native OpenSSH ssh-keygen unavailable')
    def test_native_client_key_generation(self):
        target=self.root/'native keys'/'test identity'
        result=rc.create_identity(str(target),True)
        fingerprint=subprocess.run([shutil.which('ssh-keygen'),'-lf',str(target)+'.pub'],capture_output=True,text=True,check=True,timeout=10).stdout.split()[1]
        self.assertEqual(result['fingerprint'],fingerprint)
        self.assertTrue(result['correspondence_verified'])
        old=target.read_bytes();public=target.with_name(target.name+'.pub').read_bytes()
        with self.assertRaises(core.Refusal): rc.create_identity(str(target),True)
        self.assertEqual(target.read_bytes(),old);self.assertEqual(target.with_name(target.name+'.pub').read_bytes(),public)
        if os.name!='nt': self.assertEqual(stat.S_IMODE(target.stat().st_mode),0o600)

    @unittest.skipUnless(shutil.which('ssh'), 'Native OpenSSH ssh unavailable')
    def test_native_ssh_option_parser_no_network(self):
        known=self.root/'known hosts';known.write_text('mervlan-pinned-host ssh-ed25519 '+encoded()+'\n')
        args=rc.ssh_argv({**self.profile,'pin':pin()},known);args.insert(1,'-G')
        output=subprocess.run(args,capture_output=True,text=True,timeout=10)
        self.assertEqual(output.returncode,0,output.stderr)
        self.assertIn('hostkeyalias mervlan-pinned-host',output.stdout.lower())
        self.assertIn('batchmode yes',output.stdout.lower())
        self.assertIn('identitiesonly yes',output.stdout.lower())
        self.assertIn(known.as_posix(),output.stdout)

    def test_ssh_arguments_are_pinned_and_fixed(self):
        p={**self.profile,'pin':pin()}; known=self.root/'known hosts'
        with patch.object(rc,'tool',return_value='ssh'):
            args=rc.ssh_argv(p,known)
            for opt in ('StrictHostKeyChecking=yes','BatchMode=yes','IdentitiesOnly=yes','ForwardAgent=no','GlobalKnownHostsFile=none','UpdateHostKeys=no','ClearAllForwardings=yes'):
                self.assertIn(opt,args)
            self.assertIn('none',args);self.assertEqual(args[-2],p['host'])
            self.assertEqual(shlex.split(args[-1]),['exec','/bin/sh',p['tools_path']+'/tools.sh','remote-session'])
            self.assertEqual(shlex.split(rc.ssh_argv({**p,'allow_archive_create':True},known)[-1])[-1],'--allow-archive-create')
            with self.assertRaises(core.Refusal): rc.ssh_argv(self.profile,known)

    def peer(self,scenario='read',allow=False,timeout=2):
        p={**self.profile,'pin':pin(),'allow_archive_create':allow,'request_timeout':timeout}
        replacement=patch.object(rc,'ssh_argv',return_value=[sys.executable,'-u','-c',PEER,scenario]);replacement.start();self.addCleanup(replacement.stop)
        client=rc.RemoteBackend(p,self.store.root);self.addCleanup(client.close)
        return client

    def test_persistent_session_and_readonly_capabilities(self):
        client=self.peer()
        with client:
            self.assertEqual(client.workspace()['context']['repo'],'/srv/MerVLAN')
            self.assertEqual(client.load_config(),{'configuration':{}})
            self.assertEqual(client.list_audits(),{'entries':[]})
            self.assertEqual(client.verify_light('/srv/a.zip','a'*64,'shareable')['status'],'PASS')
            with self.assertRaises(core.Refusal): client.create_audit('light','shareable','/srv/MerVLAN','abc',True)
            self.assertLessEqual(len(client.diagnostics()),4096)
        self.assertEqual(client.state,'disconnected');self.assertIsNone(client.proc)
        self.assertEqual(list(self.store.root.glob('.ssh-session-*')),[])
        with self.assertRaises(core.Refusal): client.connect()

    def test_creation_progress_and_refusal(self):
        client=self.peer('create',True);progress=[]
        with client:
            self.assertTrue(client.capabilities['archive_create'])
            with self.assertRaises(core.Refusal): client.create_audit('light','shareable','/srv/MerVLAN','abc')
            self.assertEqual(client.create_audit('light','shareable','/srv/MerVLAN','abc',True,progress.append),{'path':'/srv/a.zip'})
            self.assertEqual(progress,['Inventory','Verification'])
        other=self.peer('refusal',True)
        with other:
            with self.assertRaises(rc.RemoteError): other.create_audit('light','shareable','/srv/MerVLAN','abc',True)
            self.assertEqual(other.list_audits(),{'entries':[]})

    def test_unknown_create_never_replayed(self):
        for scenario in ('lost-create','unknown'):
            with self.subTest(scenario=scenario):
                c=self.peer(scenario,True)
                with c:
                    with self.assertRaises(rc.OutcomeUnknown): c.create_audit('light','shareable','/srv/MerVLAN','abc',True)
                    self.assertEqual(c.state,'failed');self.assertEqual(c._id,2)
                    with self.assertRaises(core.Refusal): c.create_audit('light','shareable','/srv/MerVLAN','abc',True)

    def test_incompatible_and_unexpected_write_refuse(self):
        for scenario in ('bad-version','create'):
            c=self.peer(scenario)
            with self.assertRaises(rc.ClientError): c.connect()
            self.assertEqual(c.state,'failed');self.assertIsNone(c.proc)

    def test_malformed_wrong_id_oversize_and_timeout_abort(self):
        for scenario in ('wrong-id','duplicate','oversize','timeout','flood'):
            with self.subTest(scenario=scenario):
                c=self.peer(scenario,timeout=1)
                with c:
                    start=time.monotonic()
                    with self.assertRaises(rc.ClientError): c.workspace()
                    self.assertLess(time.monotonic()-start,6)
                    self.assertEqual(c.state,'failed');self.assertIsNone(c.proc)

    @unittest.skipIf(os.name=='nt', 'Operational host is Ubuntu, not Windows')
    def test_real_server_over_local_process_pipes(self):
        from compress_for_audit import audit_zip
        repo=self.root/'actual repo';repo.mkdir()
        for name in audit_zip.REQUIRED:
            path=repo/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('fixture '+name)
        subprocess.run(['git','init','-q',str(repo)],check=True)
        subprocess.run(['git','-C',str(repo),'add','.'],check=True)
        subprocess.run(['git','-C',str(repo),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture'],check=True)
        env={'MERVLAN_TOOLS_CONFIG':str(self.root/'server config'/'config.json'), 'XDG_DATA_HOME':str(self.root/'server data')}
        p={**self.profile,'pin':pin(),'allow_archive_create':True,'request_timeout':30}
        with patch.dict(os.environ,env), patch.object(rc,'ssh_argv',return_value=[sys.executable,'-m','mervlan_tools','remote-session','--allow-archive-create']):
            core.save_config({**core.DEFAULTS,'repo':str(repo)})
            config_before=core.config_path().read_bytes()
            with rc.RemoteBackend(p,self.store.root) as client:
                self.assertEqual(client.workspace()['context']['repo'],str(repo))
                self.assertEqual(client.load_config()['configuration']['repo'],str(repo))
                self.assertEqual(client.list_audits()['entries'],[])
                progress=[]
                client.create_audit('light','shareable',str(repo),core.repo_info(repo)['head'],True,progress.append)
                self.assertTrue(progress)
                rows=client.list_audits()['entries'];self.assertEqual(len(rows),1);self.assertFalse(rows[0]['deletable'])
                result=client.verify_light(rows[0]['path'],rows[0]['identity'],'shareable')
                self.assertEqual(result['completeness'],'PASS')
            self.assertEqual(core.config_path().read_bytes(),config_before)

    def test_cli_profiles_without_server_config(self):
        env={**os.environ,'XDG_CONFIG_HOME':str(self.root/'xdg'),'LOCALAPPDATA':str(self.root/'xdg'), 'MERVLAN_TOOLS_CONFIG':str(self.root/'invalid.json')}
        Path(env['MERVLAN_TOOLS_CONFIG']).write_text('not json')
        args=[sys.executable,'-m','mervlan_tools','remote','profile']
        p=subprocess.run(args+['set','dev','--host','localhost','--user','tester','--key',str(self.key),'--tools-path','/srv/tool'],env=env,capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stderr)
        p=subprocess.run(args+['list'],env=env,capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertEqual(json.loads(p.stdout)['profiles'][0]['host'],'localhost')
        p=subprocess.run([sys.executable,'-m','mervlan_tools','--repo','/x','remote','profile','list'],env=env,capture_output=True,text=True)
        self.assertEqual(p.returncode,3,p.stderr)


if __name__=='__main__': unittest.main()
