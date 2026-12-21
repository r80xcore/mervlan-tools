import json, os, subprocess, sys, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch
from mervlan_tools import VERSION, core
from compress_for_audit import audit_zip

class ToolsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name); self.root=self.base/'repo with spaces'; self.root.mkdir()
        for p in audit_zip.REQUIRED:
            f=self.root/p; f.parent.mkdir(parents=True,exist_ok=True); f.write_text('fixture '+p)
        subprocess.run(['git','init','-q',str(self.root)],check=True)
        subprocess.run(['git','-C',str(self.root),'add','.'],check=True)
        subprocess.run(['git','-C',str(self.root),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture'],check=True)
        self.config=self.base/'private'/'config.json'
        self.env=patch.dict(os.environ,{'MERVLAN_TOOLS_CONFIG':str(self.config),'XDG_DATA_HOME':str(self.base/'data')},clear=False); self.env.start(); self.addCleanup(self.env.stop)
        for k in ('MERVLAN_PROJECT_ROOT','MERVLAN_SSH_PROFILE'): os.environ.pop(k,None)
        self.c={**core.DEFAULTS,'repo':str(self.root)}
        self.key=self.base/'custom key'; self.key.touch(mode=0o600)
        self.prof=self.root/core.PROFILE_REL; self.prof.parent.mkdir(parents=True,exist_ok=True)
    def profile(self,extra='',key=None):
        self.prof.write_text(f'SSH_USER=fixture\nSSH_PORT=2222\nMAIN_ROUTER_HOST=192.0.2.1\nSSH_KEY_PATH={key or self.key}\nNODE1_HOST=none\n'+extra)
    def cli(self,*args):
        return subprocess.run(['sh',str(core.TOOLS/'tools.sh'),*args],cwd=self.base,text=True,capture_output=True,env=os.environ.copy())
    def test_config_private_roundtrip(self):
        self.assertEqual(core.load_config(),core.DEFAULTS); core.save_config(self.c)
        self.assertEqual(core.load_config(),self.c); self.assertEqual(self.config.stat().st_mode&0o777,0o600)
        self.assertEqual(self.config.parent.stat().st_mode&0o777,0o700)
    def test_template_and_no_overwrite(self):
        r=core.create_profile_template(); p=Path(r['profile_path']); self.assertEqual(p.stat().st_mode&0o777,0o600)
        self.assertIn('SSH_PORT=\n',p.read_text()); before=p.read_bytes()
        with self.assertRaises(core.Refusal): core.create_profile_template()
        self.assertEqual(p.read_bytes(),before)
    def test_config_symlink_refused(self):
        self.config.parent.mkdir(mode=0o700); target=self.base/'target.json'; target.write_text('{}'); target.chmod(0o600); self.config.symlink_to(target)
        with self.assertRaises(core.Refusal): core.load_config()
        with self.assertRaises(core.Refusal): core.save_config(self.c)
        self.assertEqual(target.read_text(),'{}')
    def test_bad_config(self):
        with self.assertRaises(core.Refusal): core.save_config({'repo':123})
        with self.assertRaises(core.Refusal): core.save_config({'profile_source':'custom'})
    def test_auto_repo_and_override(self):
        with patch.object(core,'TOOLS',self.root/'dev-tools'/'tools'):
            self.assertEqual(core.resolve_repo(core.DEFAULTS),self.root)
        with self.assertRaises(core.Refusal): core.resolve_repo(self.c,str(self.base/'missing'))
    def test_repo_status_dirty_and_worktree(self):
        self.assertFalse(core.repo_info(self.root)['dirty']); (self.root/'untracked').touch()
        self.assertTrue(core.repo_info(self.root)['dirty'])
        wt=self.base/'worktree'; subprocess.run(['git','-C',str(self.root),'worktree','add','--detach',str(wt)],check=True,capture_output=True)
        self.assertEqual(core.repo_info(wt)['branch'],'(detached HEAD)')
    def test_profile_precedence_and_no_fallback(self):
        local=self.config.parent/'mervlan_ssh_credentials.md'; local.parent.mkdir(mode=0o700); local.write_text('fixture')
        self.assertEqual(core.resolve_profile(self.c,self.root),(local,'local fallback'))
        self.profile(); self.assertEqual(core.resolve_profile(self.c,self.root),(self.prof,'repository'))
        self.prof.write_text('invalid'); r=core.context(self.c); self.assertEqual(r['profile_status'],'unconfigured'); self.assertEqual(r['profile_path'],str(self.prof))
        r=core.context(self.c,profile=str(self.base/'not-found')); self.assertEqual(r['profile_source'],'override'); self.assertIn('missing',r['profile_error'])
    def test_profile_no_node_and_override(self):
        self.profile(); r=core.read_profile(self.prof); self.assertEqual(r['devices'],['MAIN'])
        self.assertEqual(r['key_path'],str(self.key)); self.assertEqual(r['port'],2222)
        self.profile('NODE2_HOST=example.invalid\n'); self.assertEqual(core.read_profile(self.prof)['devices'],['MAIN','NODE2'])
    def test_profile_invalid_values(self):
        for extra in ('SSH_PORT=0\n','NODE1_HOST=192.0.2.1\n','NODE2_HOST=-bad\n','SSH_USER=$(touch /tmp/not-executed)\n'):
            self.profile(extra)
            with self.assertRaises(core.Refusal): core.read_profile(self.prof)
    def test_key_relative_and_permissions(self):
        self.profile(key='../../custom key'); self.assertEqual(core.read_profile(self.prof)['key_path'],str(self.key))
        self.key.chmod(0o644)
        with self.assertRaises(core.Refusal): core.read_profile(self.prof)
    def test_noninteractive_cli_and_no_qt(self):
        core.save_config(self.c); p=self.cli('status'); self.assertEqual(p.returncode,0,p.stderr); self.assertEqual(json.loads(p.stdout)['repo'],str(self.root))
        self.assertEqual(self.cli('config','validate').returncode,3); self.assertEqual(self.cli('collection-agent').returncode,3)
        self.assertEqual(self.cli('archive','light').returncode,3)
        self.assertEqual(self.cli('--version').stdout.strip(),VERSION)
    def test_archive_modes_and_verification(self):
        self.profile(); core.save_config(self.c)
        for mode in ('light','full','backup'):
            p=self.cli('archive',mode,'--ack-private'); self.assertEqual(p.returncode,0,p.stderr)
            r=json.loads(p.stdout); f=Path(r['archive']); self.assertTrue(f.is_file()); self.assertEqual(f.stat().st_mode&0o077,0)
            if mode=='light': self.assertEqual(self.cli('archive','verify-light',str(f)).returncode,0)
    def test_refuse_internal_output_and_key(self):
        with self.assertRaises(core.Refusal): core.archive(self.c,'backup',output=str(self.root/'x.tar.gz'),acknowledged=True)
        key=self.root/'custom-key'; key.touch(mode=0o600); self.profile(key=key)
        with self.assertRaises(core.Refusal): core.archive(self.c,'light',acknowledged=True)
    def test_no_overwrite(self):
        out=self.base/'existing.zip'; out.write_bytes(b'old')
        with self.assertRaises(audit_zip.AuditError): core.archive(self.c,'light',output=str(out),acknowledged=True)
        self.assertEqual(out.read_bytes(),b'old')
    def test_output_symlink_refused(self):
        out=self.base/'alias.zip'; target=self.base/'target.zip'; target.write_bytes(b'old'); out.symlink_to(target)
        with self.assertRaises(audit_zip.AuditError): core.archive(self.c,'light',output=str(out),acknowledged=True,force=True)
        self.assertEqual(target.read_bytes(),b'old')
if __name__=='__main__': unittest.main()
