"""Focused tests for new local-only behavior; no device connections."""
import hashlib,json,os,subprocess,tarfile,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from mervlan_tools import core,environment
from compress_for_audit import audit_zip

class LocalFixture(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup); self.base=Path(temp.name)
        self.root=self.base/'MerVLAN worktree'; self.root.mkdir()
        for name in audit_zip.REQUIRED:
            p=self.root/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_text('fixture '+name)
        subprocess.run(['git','init','-q',str(self.root)],check=True)
        subprocess.run(['git','-C',str(self.root),'add','.'],check=True)
        subprocess.run(['git','-C',str(self.root),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture'],check=True)
        self.conf=self.base/'config'/'config.json'
        env=patch.dict(os.environ,{'MERVLAN_TOOLS_CONFIG':str(self.conf),'XDG_DATA_HOME':str(self.base/'data')}); env.start(); self.addCleanup(env.stop)
        for name in ('MERVLAN_PROJECT_ROOT','MERVLAN_SSH_PROFILE'): os.environ.pop(name,None)
        self.c={**core.DEFAULTS,'repo':str(self.root)}
        self.key=self.base/'existing identity'; self.key.touch(mode=0o600)
        self.prof=self.root/core.PROFILE_REL; self.prof.parent.mkdir(parents=True,exist_ok=True)
        self.prof.write_text('# retained heading\nSSH_USER=fixture\nSSH_PORT=2222\nMAIN_ROUTER_HOST=192.0.2.1\nSSH_KEY_PATH='+str(self.key)+'\nNODE1_HOST=none\n# retained trailing comment\nCUSTOM_NOTE=keep\n')
    def cli(self,*args):
        return subprocess.run(['sh',str(core.TOOLS/'tools.sh'),*args],cwd=self.base,text=True,capture_output=True,env=os.environ.copy())
    def names(self,p):
        with zipfile.ZipFile(p) as f:return {n.removeprefix(self.root.name+'/') for n in f.namelist()}
    def test_v001_configuration_compatible_and_not_rewritten_on_load(self):
        self.conf.parent.mkdir(mode=0o700)
        old={k:self.c[k] for k in ('repo','profile_source','profile','key','data')}
        self.conf.write_text(json.dumps(old)); self.conf.chmod(0o600)
        before=self.conf.read_bytes(); c=core.load_config()
        self.assertEqual(c['archive_location'],'private'); self.assertEqual(c['repo'],str(self.root)); self.assertEqual(before,self.conf.read_bytes())
        c.update(archive_location='custom',archive_dir=str(self.base/'archive output')); core.save_config(c)
        self.assertEqual(core.load_config()['archive_dir'],str(self.base/'archive output'))
        backup=core.legacy_config_backup(self.conf); self.assertEqual(backup.read_bytes(),before); self.assertEqual(backup.stat().st_mode&0o777,0o600)
        core.save_config({**c,'archive_location':'repository'}); self.assertEqual(backup.read_bytes(),before)
    def test_profile_explicit_view_and_edit_preserves_unrelated_lines(self):
        v=core.profile_view(self.c); self.assertEqual(v['effective']['hosts'],{'MAIN':'192.0.2.1'})
        self.assertNotIn('hosts',core.context(self.c)); self.assertEqual(core.context(self.c,include_hosts=True)['hosts'],{'MAIN':'192.0.2.1'})
        r=core.edit_profile(self.c,{'SSH_PORT':'2223','NODE2_HOST':'node.example.invalid'},v['sha256'])
        text=self.prof.read_text(); self.assertIn('# retained heading\n',text); self.assertIn('CUSTOM_NOTE=keep\n',text); self.assertIn('# retained trailing comment\n',text)
        self.assertEqual(self.prof.stat().st_mode&0o777,0o600); self.assertEqual(core.read_profile(self.prof)['port'],2223); self.assertEqual(core.read_profile(self.prof)['devices'],['MAIN','NODE2'])
        self.assertEqual(r['sha256'],hashlib.sha256(self.prof.read_bytes()).hexdigest())
    def test_profile_refusals_do_not_change_bytes(self):
        v=core.profile_view(self.c); before=self.prof.read_bytes()
        for changes,sha in [({'SSH_PORT':'0'},v['sha256']),({'NODE1_HOST':'192.0.2.1'},v['sha256']),({'SSH_USER':'a\nb'},v['sha256']),({'UNKNOWN':'x'},v['sha256']),({'SSH_PORT':'22'},'0'*64)]:
            with self.assertRaises(core.Refusal): core.edit_profile(self.c,changes,sha)
            self.assertEqual(self.prof.read_bytes(),before)
        other=self.base/'alias'; os.link(self.prof,other)
        with self.assertRaises(core.Refusal): core.edit_profile(self.c,{'SSH_PORT':'22'},v['sha256'])
        self.assertEqual(other.read_bytes(),before)
    def test_profile_cli_and_explicit_target(self):
        core.save_config(self.c); v=json.loads(self.cli('profile','show').stdout)
        r=self.cli('profile','edit','--expect-sha256',v['sha256'],'--field','SSH_PORT=2200'); self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(core.read_profile(self.prof)['port'],2200)
        self.assertEqual(self.cli('profile','edit','--expect-sha256',v['sha256'],'--field','SSH_PORT=22').returncode,3)
    def test_private_and_shareable_light_and_independent_policy(self):
        private=self.base/'private.zip'; share=self.base/'share.zip'
        core.archive(self.c,'light',output=str(private),acknowledged=True)
        core.archive(self.c,'light',output=str(share),acknowledged=True,privacy='shareable')
        self.assertIn(core.PROFILE_REL.as_posix(),self.names(private)); self.assertNotIn(core.PROFILE_REL.as_posix(),self.names(share))
        self.assertEqual(core.verify_light(self.c,str(private))['completeness'],'PASS')
        self.assertEqual(core.verify_light(self.c,str(share),privacy='shareable')['completeness'],'PASS')
        with self.assertRaises(Exception):core.verify_light(self.c,str(share),privacy='private')
        with self.assertRaises(Exception):core.verify_light(self.c,str(private),privacy='shareable')
        forged=self.base/'forged.zip'; prefix=self.root.name+'/'
        with zipfile.ZipFile(share) as src,zipfile.ZipFile(forged,'w') as dst:
            for info in src.infolist():
                raw=src.read(info)
                if info.filename==prefix+audit_zip.MANIFEST:
                    obj=json.loads(raw); obj['exclusion_sha256']='0'*64; raw=json.dumps(obj).encode()
                dst.writestr(info,raw)
        with self.assertRaises(Exception):core.verify_light(self.c,str(forged),privacy='shareable')
    def test_shareable_full_excludes_custom_profile_and_private_data(self):
        custom=self.root/'docs'/'HELP.md'; custom.parent.mkdir(exist_ok=True); custom.write_bytes(self.prof.read_bytes())
        data=self.root/'local-data'; data.mkdir(); (data/'arbitrary.dat').write_text('private fixture')
        c={**self.c,'profile_source':'custom','profile':str(custom),'data':str(data)}
        output=self.base/'full.zip'
        core.archive(c,'full',output=str(output),acknowledged=True,privacy='shareable')
        names=self.names(output)
        self.assertNotIn('docs/HELP.md',names); self.assertNotIn(core.PROFILE_REL.as_posix(),names); self.assertFalse(any(n.startswith('local-data/') for n in names))
        self.assertIn('functions/update_mervlan.sh',names)
        backup=self.base/'full.tar.gz'; core.archive(c,'backup',output=str(backup),acknowledged=True)
        with tarfile.open(backup) as f:self.assertIn(self.root.name+'/local-data/arbitrary.dat',f.getnames())
    def test_repo_default_and_custom_destination(self):
        c={**self.c,'archive_location':'repository'}
        output=core.archive_output(c,self.root,'light'); self.assertEqual(output,self.root/'mervlan-audit.zip')
        r=core.archive(c,'light',acknowledged=True,privacy='shareable'); self.assertEqual(Path(r['archive']),output)
        self.assertEqual(core.verify_light(c,str(output),privacy='shareable')['completeness'],'PASS')
        with self.assertRaises(audit_zip.AuditError):core.archive(c,'light',acknowledged=True)
        self.assertEqual(core.archive_output(c,self.root,'backup').parent,self.root.parent)
        c.update(archive_location='custom',archive_dir=str(self.base/'custom output'))
        self.assertEqual(core.archive_output(c,self.root,'light').parent,self.base/'custom output')
    def test_all_modes_protect_declared_identity_and_backup_scope(self):
        target=self.base/'identity.tar.gz'; target.write_text('synthetic identity'); target.chmod(0o600)
        self.prof.write_text(self.prof.read_text().replace(str(self.key),str(target)))
        with self.assertRaises(audit_zip.AuditError):core.archive(self.c,'backup',output=str(target),acknowledged=True,force=True)
        self.assertEqual(target.read_text(),'synthetic identity')
        with self.assertRaises(core.Refusal):core.archive(self.c,'backup',output=str(self.base/'b.tar.gz'),acknowledged=True,privacy='shareable')
    def test_backup_copies_invalid_profile_without_parsing(self):
        raw=b'not valid UTF-8: \xff\xfe'; self.prof.write_bytes(raw)
        output=self.base/'backup.tar.gz'; core.archive(self.c,'backup',output=str(output),acknowledged=True)
        with tarfile.open(output) as f:self.assertEqual(f.extractfile(self.root.name+'/'+core.PROFILE_REL.as_posix()).read(),raw)
    def test_archive_review_cli_and_legacy_private_ack(self):
        core.save_config(self.c)
        shared=self.cli('archive','light','--ack-review'); self.assertEqual(shared.returncode,0,shared.stderr); r=json.loads(shared.stdout); self.assertEqual(r['privacy'],'shareable')
        self.assertEqual(self.cli('archive','verify-light',r['archive'],'--privacy','shareable').returncode,0)
        self.assertEqual(self.cli('archive','light','--privacy','private','--ack-review').returncode,3)
        private=self.cli('archive','light','--ack-private'); self.assertEqual(private.returncode,0,private.stderr); self.assertEqual(json.loads(private.stdout)['privacy'],'private')
    def test_progress_phase_callbacks(self):
        phases=[]; core.archive(self.c,'light',output=str(self.base/'p.zip'),acknowledged=True,progress=phases.append)
        self.assertIn('Inventory: light',phases); self.assertIn('Verifying archive payloads',phases); self.assertEqual(phases[-1],'Rechecking source inventory')

class KeyAndEnvironment(unittest.TestCase):
    def test_local_key_no_overwrite_and_public_only_mock(self):
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'chosen key'
            def fake_keygen(argv,**kwargs):
                self.assertEqual(argv[1:5],['-q','-t','ed25519','-N']); self.assertEqual(argv[5],'')
                p=Path(argv[-1]); p.write_text('synthetic dummy key; not a private key'); p.with_suffix('.pub').write_text('ssh-ed25519 AAAA fixture\n')
                return subprocess.CompletedProcess(argv,0,b'',b'')
            with patch.object(core.shutil,'which',return_value='/mock/ssh-keygen'),patch.object(core.subprocess,'run',side_effect=fake_keygen) as run:
                with self.assertRaises(core.Refusal):core.generate_key(str(target))
                result=core.generate_key(str(target),True); self.assertEqual(run.call_count,1)
                self.assertEqual(result['key_path'],str(target)); self.assertEqual(target.stat().st_mode&0o777,0o600)
                self.assertEqual(core.public_key(str(target))['public_key'],'ssh-ed25519 AAAA fixture')
                with self.assertRaises(core.Refusal):core.generate_key(str(target),True)
                self.assertEqual(run.call_count,1)
    def test_keygen_failure_no_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'identity'
            with patch.object(core.shutil,'which',return_value='/mock/ssh-keygen'),patch.object(core.subprocess,'run',return_value=subprocess.CompletedProcess([],1,b'',b'')):
                with self.assertRaises(core.Refusal):core.generate_key(str(target),True)
            self.assertEqual(list(Path(tmp).iterdir()),[])
    def test_missing_qt_libraries_and_package_mapping(self):
        text='\tlibxkbcommon-x11.so.0 => not found\n libxcb-cursor.so.0 => not found\n libother.so => not found\n libX11.so.6 => /usr/lib/foo (0x123)\n'
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp); plugin=base/'Qt/plugins/platforms/libqxcb.so'; plugin.parent.mkdir(parents=True); plugin.touch()
            class Spec: submodule_search_locations=[str(base)]
            with patch.dict(os.environ,{'QT_QPA_PLATFORM':'xcb','DISPLAY':':1'}),patch.object(environment.importlib.util,'find_spec',return_value=Spec()),patch.object(environment.shutil,'which',return_value='/usr/bin/ldd'),patch.object(environment.subprocess,'run',return_value=subprocess.CompletedProcess([],0,text,'')):
                result=environment.gui_environment(); self.assertFalse(result['ready']); self.assertEqual(result['suggested_packages'],['libxcb-cursor0','libxkbcommon-x11-0']); self.assertEqual(result['unmapped_libraries'],['libother.so']); self.assertIn('sudo apt install',environment.advice(result))
    def test_no_display_refusal_without_qt_initialization(self):
        class Spec: submodule_search_locations=['/fake']
        with patch.dict(os.environ,{'QT_QPA_PLATFORM':'xcb','DISPLAY':''}),patch.object(environment.importlib.util,'find_spec',return_value=Spec()),patch.object(environment.subprocess,'run') as run:
            result=environment.gui_environment(); self.assertFalse(result['ready']); self.assertIn('DISPLAY',result['error']); run.assert_not_called()

if __name__=='__main__':unittest.main()
