"""Local disposable audit inventory and deletion fixtures."""
import os
import tempfile
import unittest
import zipfile
import subprocess
import json
from pathlib import Path
from unittest.mock import patch
from mervlan_tools import core
from mervlan_tools.backend import LocalBackend
from compress_for_audit.audit_zip import REQUIRED, MANIFEST

class LibraryTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.base=Path(temp.name); self.root=self.base/'repo'; self.root.mkdir()
        for name in REQUIRED:
            p=self.root/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_text(name)
        subprocess.run(['git','init','-q',str(self.root)],check=True)
        subprocess.run(['git','-C',str(self.root),'add','.'],check=True)
        subprocess.run(['git','-C',str(self.root),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture'],check=True)
        env=patch.dict(os.environ, {'MERVLAN_TOOLS_CONFIG':str(self.base/'config'/'config.json'),'XDG_DATA_HOME':str(self.base/'data')}); env.start(); self.addCleanup(env.stop)
        for name in ('MERVLAN_PROJECT_ROOT','MERVLAN_SSH_PROFILE'):os.environ.pop(name,None)
        self.private=core.default_data()/'archives'; self.private.mkdir(parents=True)
        self.custom=self.base/'custom folder'; self.custom.mkdir()
        self.browse=self.base/'other folder'; self.browse.mkdir()
        self.config={**core.DEFAULTS,'repo':str(self.root),'archive_dir':str(self.custom),'archive_location':'custom'}
        self.backend=LocalBackend()

    def fixture_zip(self,p,mode='light',privacy='private'):
        m={'format':1 if mode=='light' else 2,'mode':mode,'files':{n:{} for n in REQUIRED}}
        if privacy is not None:m['privacy']=privacy
        with zipfile.ZipFile(p,'w') as z:
            for n in REQUIRED:z.writestr('repo/'+n,n)
            z.writestr('repo/'+MANIFEST,json.dumps(m))
        return p

    def inventory(self,extra=None):
        return self.backend.list_audits(self.config,str(extra) if extra else None)

    def test_discovery_all_locations_and_custom_names(self):
        a=self.fixture_zip(self.private/'old timestamp.zip',privacy=None)
        b=self.fixture_zip(self.custom/'custom arbitrary name.zip','full','shareable')
        c=self.fixture_zip(self.root/'mervlan-audit.zip')
        d=self.fixture_zip(self.browse/'other.zip')
        self.fixture_zip(self.root/'unrelated-source.zip')
        (self.private/'backup.tar.gz').write_text('never list backups')
        (self.private/'random.zip').write_text('not a zip')
        (self.private/'link.zip').symlink_to(a)
        with zipfile.ZipFile(self.private/'unrelated.zip','w') as z:z.writestr('file.txt','unrelated')
        result=self.inventory(self.browse); rows={r['path']:r for r in result['entries']}
        self.assertEqual(set(rows),{str(a),str(b),str(c),str(d)})
        self.assertEqual(rows[str(a)]['privacy'],'unknown'); self.assertEqual(rows[str(b)]['mode'],'full')
        self.assertEqual(rows[str(b)]['privacy'],'shareable'); self.assertFalse(rows[str(d)]['deletable'])
        self.assertTrue(all(rows[str(p)]['deletable'] for p in (a,b,c)))
        self.assertEqual(result['bytes'],sum(p.stat().st_size for p in (a,b,c,d)))
        self.assertTrue(result['warnings'])

    def test_selected_delete_requires_confirmation_and_preserves_others(self):
        a=self.fixture_zip(self.private/'a.zip'); b=self.fixture_zip(self.custom/'b.zip'); c=self.fixture_zip(self.private/'c.zip')
        selected=[r for r in self.inventory()['entries'] if r['path'] in (str(a),str(b))]
        with self.assertRaises(core.Refusal): self.backend.delete_audits(self.config,selected)
        self.assertTrue(a.exists() and b.exists() and c.exists())
        result=self.backend.delete_audits(self.config,selected,True)
        self.assertEqual(result['status'],'PASS'); self.assertEqual(set(result['deleted']),{str(a),str(b)})
        self.assertFalse(a.exists() or b.exists()); self.assertTrue(c.exists())
        self.assertEqual([r['path'] for r in self.inventory()['entries']],[str(c)])

    def test_stale_selection_refuses_entire_batch(self):
        a=self.fixture_zip(self.private/'a.zip'); b=self.fixture_zip(self.private/'b.zip')
        rows=self.inventory()['entries']; b.unlink(); self.fixture_zip(b,'full')
        with self.assertRaises(core.Refusal):self.backend.delete_audits(self.config,rows,True)
        self.assertTrue(a.exists() and b.exists())
        rows=self.inventory()['entries']; b.write_bytes(b'changed to invalid ZIP')
        with self.assertRaises(core.Refusal):self.backend.delete_audits(self.config,rows,True)
        self.assertTrue(a.exists() and b.exists())

    def test_symlink_hardlink_and_browse_only_refused(self):
        a=self.fixture_zip(self.private/'a.zip'); row=self.inventory()['entries'][0]
        a.unlink(); outside=self.fixture_zip(self.browse/'outside.zip'); a.symlink_to(outside)
        with self.assertRaises(core.Refusal):self.backend.delete_audits(self.config,[row],True)
        self.assertTrue(outside.exists()); a.unlink(); os.link(outside,a)
        rows={r['path']:r for r in self.inventory(self.browse)['entries']}
        for p in (a,outside):
            self.assertFalse(rows[str(p)]['deletable'])
            with self.assertRaises(core.Refusal):self.backend.delete_audits(self.config,[rows[str(p)]],True)
        self.assertTrue(a.exists() and outside.exists())

    def test_tracked_repository_archive_and_protected_identity(self):
        a=self.fixture_zip(self.root/'mervlan-audit.zip'); subprocess.run(['git','-C',str(self.root),'add',a.name],check=True)
        b=self.fixture_zip(self.custom/'identity.zip'); c={**self.config,'key':str(b)}
        rows={r['path']:r for r in self.backend.list_audits(c)['entries']}
        self.assertFalse(rows[str(a)]['deletable']); self.assertFalse(rows[str(b)]['deletable'])
        for row in rows.values():
            with self.assertRaises(core.Refusal):self.backend.delete_audits(c,[row],True)
        self.assertTrue(a.exists() and b.exists())

    def test_real_writer_and_cli_list_delete(self):
        target=str(self.custom/'actual audit.zip')
        r=self.backend.archive(self.config,'light',target,True,False,'shareable'); self.assertEqual(r['completeness'],'PASS')
        core.save_config(self.config)
        def cli(*args):return subprocess.run(['sh',str(core.TOOLS/'tools.sh'),*args],capture_output=True,text=True)
        result=cli('archive','list'); self.assertEqual(result.returncode,0,result.stderr)
        row=json.loads(result.stdout)['entries'][0]; self.assertEqual(row['path'],target); self.assertEqual(row['privacy'],'shareable')
        self.assertEqual(self.backend.verify_light(self.config,target,'shareable')['completeness'],'PASS')
        args=('archive','delete','--select',target,row['identity']); self.assertEqual(cli(*args).returncode,3); self.assertTrue(Path(target).exists())
        result=cli(*args,'--confirm-delete'); self.assertEqual(result.returncode,0,result.stderr); self.assertEqual(json.loads(result.stdout)['deleted'],[target]); self.assertFalse(Path(target).exists())

    def test_partial_failure_reports_remaining(self):
        paths=[self.fixture_zip(self.private/f'{n}.zip') for n in range(3)]
        rows=sorted(self.inventory()['entries'],key=lambda r:r['name']); original=os.unlink
        def fail_second(name,*args,**kwargs):
            if name=='1.zip': raise PermissionError('fixture unlink failure')
            return original(name,*args,**kwargs)
        with patch('mervlan_tools.audit_library.os.unlink',side_effect=fail_second):r=self.backend.delete_audits(self.config,rows,True)
        self.assertEqual(r['status'],'PARTIAL'); self.assertEqual(r['deleted'],[str(paths[0])]); self.assertEqual(r['not_attempted'],[str(paths[2])]); self.assertTrue(paths[1].exists() and paths[2].exists())
