"""Local adapter parity and boundary tests. No router or network access."""
import ast
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from compress_for_audit import audit_zip
from mervlan_tools import core
from mervlan_tools.backend import LocalBackend


class BackendTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / 'source worktree'
        self.root.mkdir()
        for name in audit_zip.REQUIRED:
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('fixture ' + name)
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        subprocess.run(['git', '-C', str(self.root), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(self.root), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'fixture'], check=True)
        self.config_path = self.base / 'private' / 'config.json'
        env = patch.dict(os.environ, {'MERVLAN_TOOLS_CONFIG': str(self.config_path), 'XDG_DATA_HOME': str(self.base / 'data')})
        env.start()
        self.addCleanup(env.stop)
        for name in ('MERVLAN_PROJECT_ROOT', 'MERVLAN_SSH_PROFILE'):
            os.environ.pop(name, None)
        self.key = self.base / 'fixture identity'
        self.key.touch(mode=0o600)
        self.profile = self.root / core.PROFILE_REL
        self.profile.parent.mkdir(parents=True, exist_ok=True)
        self.profile.write_text('SSH_USER=fixture\nSSH_PORT=2222\nMAIN_ROUTER_HOST=192.0.2.1\nSSH_KEY_PATH='+str(self.key)+'\nNODE1_HOST=none\n')
        self.config = {**core.DEFAULTS, 'repo': str(self.root)}
        self.backend = LocalBackend()

    def test_workspace_config_and_overrides(self):
        self.assertEqual(self.backend.save_config(self.config), self.config)
        before = self.config_path.read_bytes()
        self.assertEqual(self.backend.load_config(), self.config)
        self.assertEqual(self.config_path.read_bytes(), before)
        ctx = self.backend.workspace(self.config)
        self.assertEqual(ctx['context'], core.context(self.config, include_hosts=True))
        self.assertTrue(ctx['profile_available'])
        self.assertFalse(ctx['overrides_active'])
        self.assertEqual(ctx['archive_destination'], str(core.default_data() / 'archives'))
        self.assertEqual(self.backend.configuration_paths()['config_path'], str(self.config_path))
        missing = str(self.base/'missing.md')
        explicit = LocalBackend(str(self.root), missing).workspace({**self.config, 'repo': '/not-selected'})
        self.assertEqual(explicit['context']['repo'], str(self.root))
        self.assertEqual(explicit['context']['profile_path'], missing)
        self.assertTrue(explicit['overrides_active'])
        self.assertFalse(explicit['profile_available'])
        self.assertEqual(explicit['context']['profile_status'], 'unconfigured')
        with patch.dict(os.environ, {'MERVLAN_PROJECT_ROOT': str(self.root)}):
            self.assertTrue(self.backend.workspace(self.config)['overrides_active'])
        self.assertEqual(self.backend.workspace({**self.config,'archive_location':'repository'})['archive_destination'], str(self.root)+' (original ZIP filenames)')

    def test_profile_and_template(self):
        view = self.backend.profile_view(self.config)
        self.assertEqual(view, core.profile_view(self.config))
        before = self.profile.read_bytes()
        with self.assertRaises(core.Refusal):
            self.backend.edit_profile(self.config, {'SSH_PORT':'2223'}, '0'*64)
        self.assertEqual(self.profile.read_bytes(), before)
        result = self.backend.edit_profile(self.config, {'SSH_PORT':'2223'}, view['sha256'])
        self.assertEqual(result['sha256'], hashlib.sha256(self.profile.read_bytes()).hexdigest())
        self.assertEqual(self.backend.workspace(self.config)['context']['port'], 2223)
        locations = self.backend.template_locations(str(self.root))
        self.assertEqual(locations['alternative'], str(self.profile))
        created = self.backend.create_profile_template()
        self.assertEqual(created['profile_path'], locations['suggested'])
        with self.assertRaises(core.Refusal):
            self.backend.create_profile_template()

    def test_archive_policies_progress_and_no_overwrite(self):
        for policy in ('private','shareable'):
            preview = self.backend.archive_preview(self.config,'light',policy)
            self.assertEqual(preview['source'], str(self.root))
            self.assertEqual(preview['exclusions'], list(core.audit_exclusions(self.config,self.root,privacy=policy)))
            path = str(self.base/(policy+' audit.zip'))
            messages = []
            self.assertFalse(self.backend.archive_exists(path))
            with self.assertRaises(core.Refusal):
                self.backend.archive(self.config,'light',path,privacy=policy)
            result = self.backend.archive(self.config,'light',path,True,False,policy,messages.append)
            self.assertEqual(result['completeness'],'PASS')
            self.assertTrue(messages)
            self.assertTrue(self.backend.archive_exists(path))
            self.assertEqual(self.backend.archive_parent(path),str(self.base))
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(any(n.endswith('/'+str(core.PROFILE_REL)) for n in archive.namelist()),policy=='private')
            verified = self.backend.verify_light(self.config,path,policy)
            self.assertEqual(verified,core.verify_light(self.config,path,privacy=policy))
            digest = hashlib.sha256(Path(path).read_bytes()).digest()
            with self.assertRaises(audit_zip.AuditError):
                self.backend.archive(self.config,'light',path,True,False,policy)
            self.assertEqual(hashlib.sha256(Path(path).read_bytes()).digest(),digest)
        self.assertEqual(self.backend.verification_start(path),str(self.base))
        # Preview never creates the destination; remembered folder is a hint only.
        p = self.backend.archive_preview({**self.config,'archive_location':'repository'},'light','private',str(self.base))
        self.assertEqual(p['destination'],str(self.root/'mervlan-audit.zip'))
        self.assertEqual(p['save_as_start'],str(self.base/'mervlan-audit.zip'))
        self.assertFalse(Path(p['destination']).exists())

    def test_full_and_backup_adapter(self):
        for mode, suffix, policy in [('full','.zip','shareable'),('backup','.tar.gz','private')]:
            dest = str(self.base/(mode+suffix))
            r = self.backend.archive(self.config,mode,dest,True,False,policy)
            self.assertEqual(r['completeness'],'PASS')
            self.assertTrue(Path(dest).is_file())
        with self.assertRaises(audit_zip.AuditError):
            self.backend.archive(self.config,'backup',dest,True,True,'private')

    def test_key_delegation_and_host_paths(self):
        with patch.object(core,'generate_key',return_value={'key_path':'fixture'}) as create, patch.object(core,'public_key',return_value={'public_key':'fixture public'}) as public:
            self.assertEqual(self.backend.generate_key(str(self.key),True),{'key_path':'fixture'})
            create.assert_called_once_with(str(self.key),True)
            self.assertEqual(self.backend.public_key(str(self.key)),{'public_key':'fixture public'})
            public.assert_called_once_with(str(self.key))
        self.assertEqual(self.backend.browse_start(''),str(Path.home()))
        self.assertEqual(self.backend.browse_start(str(self.root)),str(self.root))
        self.assertTrue(self.backend.key_creation_start().endswith('/mervlan_ed25519'))

    def test_gui_has_no_direct_core_or_host_path_access(self):
        gui = core.TOOLS/'mervlan_tools'/'gui.py'
        tree = ast.parse(gui.read_text())
        for node in ast.walk(tree):
            if isinstance(node,ast.Import):
                self.assertFalse({a.name.split('.')[0] for a in node.names} & {'os','pathlib','subprocess','shutil'})
            if isinstance(node,ast.ImportFrom):
                self.assertFalse({a.name for a in node.names} & {'core','Path','QFileDialog','QDesktopServices','QSettings','QUrl'})
            if isinstance(node,ast.Call) and isinstance(node.func,ast.Name):
                self.assertNotEqual(node.func.id,'open')
        # Adapter import and workspace are also exercised without Qt installed.
        self.assertIsInstance(json.dumps(self.backend.workspace(self.config)),str)
