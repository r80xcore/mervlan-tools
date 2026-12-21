"""Focused tests for MAIN router backup list, pull, push, deletion, remote protocol, and GUI."""
import gzip
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from mervlan_tools import core, remote_client, router_backups
from mervlan_tools.backend import LocalBackend
from mervlan_tools.remote_session import ROUTER_BACKUP_READ, ROUTER_BACKUP_WRITE, MUTATIONS, Session


def make_gz(payload=b'fixture-mervlan-backup-content'):
    return gzip.compress(payload)


def make_meta(name, archive_bytes, created='2026-12-12 19:25:15'):
    md5 = hashlib.md5(archive_bytes).hexdigest()
    return (
        f'format=1\narchive={name}\nalgorithm=md5\nchecksum={md5}\ncreated={created}\n'
    ).encode('utf-8')


class FakeRouterShell:
    """Runs the real generated POSIX/BusyBox shell scripts against a disposable temp root."""

    def __init__(self, fake_root, shell='/bin/sh', fake_df_kb=None):
        self.fake_root = Path(fake_root)
        self.shell = shell
        self.fake_df_kb = fake_df_kb
        self.target = {'role': 'MAIN', 'host': '192.0.2.10', 'port': 22,
                       'user': 'admin', 'fingerprint': 'SHA256:fixturemain'}

    def _rewrite(self, script):
        # Redirect /jffs once to the disposable temp root so the real shell logic executes locally.
        rewritten = script.replace('/jffs', str(self.fake_root / 'jffs'))
        if self.fake_df_kb is not None:
            stub = (
                f'df() {{ printf "Filesystem 1024-blocks Used Available Capacity Mounted on\\n'
                f'jffs 65536 10000 {self.fake_df_kb} 16%% /jffs\\n"; }}\n'
            )
            rewritten = stub + rewritten
        return rewritten

    def _request(self, script, data=None, limit=65536, refusal_code=None, *, seconds=25, isolated=False):
        rewritten = self._rewrite(script)
        argv = self.shell if isinstance(self.shell, list) else [self.shell]
        if data is None:
            result = subprocess.run([*argv, '-s'], input=rewritten.encode('ascii'),
                                    capture_output=True, timeout=seconds)
        else:
            result = subprocess.run([*argv, '-c', rewritten], input=data,
                                    capture_output=True, timeout=seconds)
        if result.returncode != 0:
            raise OSError(f'Fake router command failed ({result.returncode}): {result.stderr.decode("utf-8", "replace")}')
        if len(result.stdout) >= limit:
            raise core.Refusal('Router response exceeds the probe output limit.')
        return result.stdout


class RouterBackupsUnitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.fake_jffs = self.base / 'router'
        (self.fake_jffs / 'jffs' / 'addons').mkdir(parents=True)
        self.config = {**core.DEFAULTS, 'data': str(self.base / 'private-data')}
        self.router = FakeRouterShell(self.fake_jffs)
        self.settings = {'user': 'admin', 'port': 22, 'hosts': {'MAIN': '192.0.2.10'}}

    def _seed_router_backup(self, name, payload=b'mervlan-backup', with_meta=True, bad_meta=False):
        bdir = self.fake_jffs / 'jffs' / 'addons' / 'mervlan_backups'
        bdir.mkdir(mode=0o700, exist_ok=True)
        gz = make_gz(payload)
        (bdir / name).write_bytes(gz)
        os.chmod(bdir / name, 0o600)
        meta = None
        if with_meta:
            meta = make_meta(name, b'wrong-bytes' if bad_meta else gz)
            (bdir / (name + '.meta')).write_bytes(meta)
            os.chmod(bdir / (name + '.meta'), 0o600)
        return gz, meta

    def test_validate_backup_name_matches_mervlan_contract(self):
        self.assertEqual(
            router_backups.validate_backup_name('mervlan.backup.20261212-233208.tar.gz'),
            ('automatic', '2026-12-12 23:32:08', ''),
        )
        self.assertEqual(
            router_backups.validate_backup_name('mervlan.manual.backup.20261212-192515.R5B-original.tar.gz'),
            ('manual', '2026-12-12 19:25:15', 'R5B-original'),
        )
        for bad in (
            'recover.sh',
            'recovery_state.sh',
            'update_state.sh',
            'mervlan.repair.1797114605.26177.0',
            '../mervlan.backup.20261212-233208.tar.gz',
            'mervlan.backup.20261212-233208.tar.gz.meta',
            'mervlan.manual.backup.20261212-192515.-badtag.tar.gz',
            'mervlan.backup.bad name.tar.gz',
            '',
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(core.Refusal):
                    router_backups.validate_backup_name(bad)

    def test_shell_scripts_pass_sh_and_busybox_syntax(self):
        name = 'mervlan.manual.backup.20261212-192515.R5B-original.tar.gz'
        sha = 'a' * 64
        scripts = [
            router_backups.LIST_SCRIPT,
            router_backups._inspect_pair_script(name),
            router_backups._read_router_file_script(f'{router_backups.ROUTER_DIR}/{name}', 128, sha),
            router_backups._push_preflight_script(name, 5200),
            router_backups._push_stage_script(f'{router_backups.ROUTER_DIR}/.{name}.partial.0123456789abcdef'),
            router_backups._build_publish_script(
                name, 128, sha, f'{router_backups.ROUTER_DIR}/.{name}.partial.0123456789abcdef',
                90, sha, f'{router_backups.ROUTER_DIR}/.{name}.meta.partial.0123456789abcdef',
            ),
            router_backups._build_publish_script(
                name, 128, sha, f'{router_backups.ROUTER_DIR}/.{name}.partial.0123456789abcdef',
            ),
        ]
        shells = [['/bin/sh']] + ([['busybox', 'sh']] if shutil.which('busybox') else [])
        for shell in shells:
            for script in scripts:
                res = subprocess.run([*shell, '-n'], input=script, text=True, capture_output=True)
                self.assertEqual(res.returncode, 0, f'{shell}: {res.stderr}')

    def test_list_remote_absent_and_filtered(self):
        empty = router_backups.list_remote(self.settings, router=self.router)
        self.assertFalse(empty['directory_exists'])
        self.assertEqual(empty['entries'], [])

        auto_name = 'mervlan.backup.20261217-231819.tar.gz'
        manual_name = 'mervlan.manual.backup.20261212-192515.R5B-original.tar.gz'
        self._seed_router_backup(auto_name, b'auto-1', with_meta=True)
        self._seed_router_backup(manual_name, b'manual-1', with_meta=False)
        bdir = self.fake_jffs / 'jffs' / 'addons' / 'mervlan_backups'
        # Helper scripts, repair artifacts, and symlinks must be ignored.
        (bdir / 'recover.sh').write_text('#!/bin/sh\n')
        (bdir / 'recovery_state.sh').write_text('#!/bin/sh\n')
        (bdir / 'update_state.sh').write_text('#!/bin/sh\n')
        (bdir / 'mervlan.repair.1797114605.26177.0').write_text('repair')
        os.symlink(bdir / auto_name, bdir / 'mervlan.backup.20261218-000000.tar.gz')

        listed = router_backups.list_remote(self.settings, router=self.router)
        self.assertTrue(listed['directory_exists'])
        names = [e['name'] for e in listed['entries']]
        self.assertEqual(names, [manual_name, auto_name])
        by_name = {e['name']: e for e in listed['entries']}
        self.assertTrue(by_name[auto_name]['meta_present'])
        self.assertFalse(by_name[manual_name]['meta_present'])
        self.assertEqual(by_name[manual_name]['tag'], 'R5B-original')

    def test_pull_push_creates_missing_dir_and_delete_local(self):
        name = 'mervlan.manual.backup.20261212-192515.R5B-original.tar.gz'
        gz, meta = self._seed_router_backup(name, b'full-mervlan-tree', with_meta=True)

        # Pull from MAIN to host storage
        pulled = router_backups.pull_backup(self.config, self.settings, name, router=self.router)
        self.assertEqual(pulled['status'], 'pulled')
        self.assertTrue(pulled['meta_present'])
        self.assertEqual(pulled['sha256'], hashlib.sha256(gz).hexdigest())

        local_dir = Path(self.config['data']) / 'router-backups'
        self.assertEqual(stat.S_IMODE(local_dir.lstat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((local_dir / name).lstat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((local_dir / (name + '.meta')).lstat().st_mode), 0o600)

        # No-overwrite on re-pull
        with self.assertRaisesRegex(core.Refusal, 'already exists locally'):
            router_backups.pull_backup(self.config, self.settings, name, router=self.router)

        # List local shows verified meta
        local_list = router_backups.list_local(self.config)
        self.assertEqual(len(local_list['entries']), 1)
        entry = local_list['entries'][0]
        self.assertEqual(entry['name'], name)
        self.assertTrue(entry['meta_present'])
        self.assertTrue(entry['meta_valid'])

        # Push refuses without acknowledgement
        with self.assertRaises(core.Refusal):
            router_backups.push_backup(self.config, self.settings, name, acknowledged=False, router=self.router)

        # Push refuses when backup already exists on MAIN
        with self.assertRaisesRegex(core.Refusal, 'already exists on MAIN'):
            router_backups.push_backup(self.config, self.settings, name, acknowledged=True, router=self.router)

        # Simulate MerVLAN full uninstall removing /jffs/addons/mervlan_backups completely!
        bdir = self.fake_jffs / 'jffs' / 'addons' / 'mervlan_backups'
        shutil.rmtree(bdir)
        self.assertFalse(bdir.exists())

        # Push back recreates /jffs/addons/mervlan_backups (0700) and publishes .meta + .tar.gz (0600)
        pushed = router_backups.push_backup(self.config, self.settings, name, acknowledged=True, router=self.router)
        self.assertEqual(pushed['status'], 'pushed')
        self.assertTrue(pushed['directory_created'])
        self.assertTrue(pushed['meta_pushed'])
        self.assertEqual(stat.S_IMODE(bdir.lstat().st_mode), 0o700)
        self.assertEqual((bdir / name).read_bytes(), gz)
        self.assertEqual((bdir / (name + '.meta')).read_bytes(), meta)
        self.assertEqual(stat.S_IMODE((bdir / name).lstat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((bdir / (name + '.meta')).lstat().st_mode), 0o600)

        # Delete local refuses without ack or with wrong identity
        with self.assertRaises(core.Refusal):
            router_backups.delete_local(self.config, name, entry['identity'], acknowledged=False)
        with self.assertRaisesRegex(core.Refusal, 'reviewed identity'):
            router_backups.delete_local(self.config, name, '0' * 64, acknowledged=True)

        # Delete local with matching identity removes both .tar.gz and .meta on host, leaves router intact
        deleted = router_backups.delete_local(self.config, name, entry['identity'], acknowledged=True)
        self.assertEqual(deleted['status'], 'deleted')
        self.assertTrue(deleted['meta_deleted'])
        self.assertFalse((local_dir / name).exists())
        self.assertFalse((local_dir / (name + '.meta')).exists())
        self.assertTrue((bdir / name).exists())

    def test_pull_refuses_corrupted_meta_without_leaving_files(self):
        name = 'mervlan.backup.20261217-231819.tar.gz'
        self._seed_router_backup(name, b'real-data', with_meta=True, bad_meta=True)
        with self.assertRaisesRegex(core.Refusal, 'MD5 does not match'):
            router_backups.pull_backup(self.config, self.settings, name, router=self.router)
        local_dir = Path(self.config['data']) / 'router-backups'
        self.assertFalse((local_dir / name).exists())
        self.assertFalse((local_dir / (name + '.meta')).exists())

    def test_push_refuses_low_jffs_space_and_symlink_dir(self):
        name = 'mervlan.backup.20261217-231819.tar.gz'
        self._seed_router_backup(name, b'space-test', with_meta=False)
        router_backups.pull_backup(self.config, self.settings, name, router=self.router)
        bdir = self.fake_jffs / 'jffs' / 'addons' / 'mervlan_backups'
        shutil.rmtree(bdir)

        low_space_router = FakeRouterShell(self.fake_jffs, fake_df_kb=4096)
        with self.assertRaisesRegex(core.Refusal, 'Insufficient free JFFS space'):
            router_backups.push_backup(self.config, self.settings, name, acknowledged=True, router=low_space_router)
        # Directory should not even have been created when space preflight failed.
        self.assertFalse(bdir.exists())

        # Symlinked /jffs/addons/mervlan_backups is refused
        decoy = self.base / 'decoy'
        decoy.mkdir()
        os.symlink(decoy, bdir)
        with self.assertRaisesRegex(core.Refusal, 'symlink'):
            router_backups.list_remote(self.settings, router=self.router)
        with self.assertRaisesRegex(core.Refusal, 'symlink'):
            router_backups.push_backup(self.config, self.settings, name, acknowledged=True, router=self.router)

    @unittest.skipUnless(shutil.which('busybox'), 'busybox unavailable')
    def test_busybox_ash_end_to_end_pull_and_push(self):
        busybox_router = FakeRouterShell(self.fake_jffs, shell=['busybox', 'sh'])
        name = 'mervlan.backup.20261216-210541.tar.gz'
        gz, meta = self._seed_router_backup(name, b'busybox-ash-test', with_meta=True)
        listed = router_backups.list_remote(self.settings, router=busybox_router)
        self.assertEqual([e['name'] for e in listed['entries']], [name])
        pulled = router_backups.pull_backup(self.config, self.settings, name, router=busybox_router)
        self.assertEqual(pulled['status'], 'pulled')
        bdir = self.fake_jffs / 'jffs' / 'addons' / 'mervlan_backups'
        shutil.rmtree(bdir)
        pushed = router_backups.push_backup(self.config, self.settings, name, acknowledged=True, router=busybox_router)
        self.assertTrue(pushed['directory_created'])
        self.assertEqual((bdir / name).read_bytes(), gz)
        self.assertEqual((bdir / (name + '.meta')).read_bytes(), meta)


class RouterBackupsProtocolAndClientTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        env = patch.dict(os.environ, {
            'MERVLAN_TOOLS_CONFIG': str(self.base / 'config' / 'config.json'),
            'XDG_DATA_HOME': str(self.base / 'data'),
        })
        env.start()
        self.addCleanup(env.stop)
        self.config = core.save_config({**core.DEFAULTS, 'data': str(self.base / 'private-data')})
        self.fake_jffs = self.base / 'router'
        (self.fake_jffs / 'jffs' / 'addons').mkdir(parents=True)
        self.router = FakeRouterShell(self.fake_jffs)
        self.backend = LocalBackend()

    def _run_session(self, requests, *, allow_router_backups=False):
        raw = b''.join(json.dumps(r).encode('ascii') + b'\n' for r in requests)
        sink = io.BytesIO()
        code = Session(self.backend, io.BytesIO(raw), sink,
                       allow_router_backups=allow_router_backups).run()
        return code, [json.loads(line) for line in sink.getvalue().splitlines()]

    def test_mutations_and_profile_flag_compatibility(self):
        for op in ROUTER_BACKUP_WRITE:
            self.assertIn(op, MUTATIONS)
        key_file = self.base / 'id_ed25519'
        key_file.write_text('fixture-key')
        os.chmod(key_file, 0o600)
        pub_b64 = 'AAAAC3NzaC1lZDI1NTE5AAAAIMockKeyBytesForUnitTestOnly000000000000000'
        pin = remote_client.key_record('ssh-ed25519', pub_b64, remote_client.HOST_TYPES)
        base_profile = {
            'name': 'ubuntu-dev', 'host': '192.0.2.5', 'port': 22, 'user': 'dev',
            'key_path': str(key_file), 'tools_path': '/home/dev/tools',
            'connect_timeout': 10, 'request_timeout': 300, 'allow_archive_create': False, 'pin': pin,
        }
        # Existing profile without allow_router_backups remains valid
        validated = remote_client.validate_profile(base_profile)
        self.assertNotIn('allow_router_backups', validated)
        with patch.object(remote_client, 'tool', return_value='/usr/bin/ssh'):
            cmd_without = remote_client.ssh_argv(validated, self.base / 'known')
            self.assertNotIn('--allow-router-backups', cmd_without[-1])
            with_perm = remote_client.validate_profile({**base_profile, 'allow_router_backups': True})
            self.assertTrue(with_perm['allow_router_backups'])
            cmd_with = remote_client.ssh_argv(with_perm, self.base / 'known')
            self.assertIn('--allow-router-backups', cmd_with[-1])

    def test_remote_session_gating_and_roundtrip(self):
        name = 'mervlan.backup.20261217-231819.tar.gz'
        bdir = self.fake_jffs / 'jffs' / 'addons' / 'mervlan_backups'
        bdir.mkdir(mode=0o700)
        gz = make_gz(b'remote-roundtrip')
        (bdir / name).write_bytes(gz)
        (bdir / (name + '.meta')).write_bytes(make_meta(name, gz))
        os.chmod(bdir / name, 0o600)
        os.chmod(bdir / (name + '.meta'), 0o600)

        with patch.object(self.backend, '_router_settings',
                          return_value={'user': 'admin', 'port': 22, 'hosts': {'MAIN': '192.0.2.10'}}), \
             patch.object(router_backups, '_pinned_main', return_value=self.router):
            # Read-only session: list works, mutations refused
            code, res = self._run_session([
                {'id': 1, 'op': 'hello', 'params': {'protocol': 1}},
                {'id': 2, 'op': 'router.backups-remote', 'params': {}},
                {'id': 3, 'op': 'router.backups-local', 'params': {}},
                {'id': 4, 'op': 'router.backup-pull', 'params': {'name': name}},
                {'id': 5, 'op': 'router.backup-push', 'params': {'name': name, 'acknowledged': True}},
                {'id': 6, 'op': 'router.backup-delete', 'params': {'name': name, 'identity': '0' * 64, 'acknowledged': True}},
                {'id': 7, 'op': 'session.close', 'params': {}},
            ], allow_router_backups=False)
            self.assertEqual(code, 0)
            ops = set(res[0]['result']['operations'])
            self.assertTrue(set(ROUTER_BACKUP_READ) <= ops)
            self.assertFalse(set(ROUTER_BACKUP_WRITE) & ops)
            self.assertEqual(res[1]['result']['entries'][0]['name'], name)
            self.assertEqual(res[2]['result']['entries'], [])
            self.assertEqual(res[3]['code'], 'refused')
            self.assertEqual(res[4]['code'], 'refused')
            self.assertEqual(res[5]['code'], 'refused')

            # Enabled session: pull -> remove router dir -> push -> delete
            code, res = self._run_session([
                {'id': 1, 'op': 'hello', 'params': {'protocol': 1}},
                {'id': 2, 'op': 'router.backup-pull', 'params': {'name': name}},
                {'id': 3, 'op': 'router.backups-local', 'params': {}},
                {'id': 4, 'op': 'session.close', 'params': {}},
            ], allow_router_backups=True)
            self.assertEqual(code, 0)
            self.assertEqual(res[1]['result']['status'], 'pulled')
            identity = res[2]['result']['entries'][0]['identity']

            shutil.rmtree(bdir)
            code, res = self._run_session([
                {'id': 1, 'op': 'hello', 'params': {'protocol': 1}},
                {'id': 2, 'op': 'router.backup-push', 'params': {'name': name, 'acknowledged': True}},
                {'id': 3, 'op': 'router.backup-delete', 'params': {'name': name, 'identity': identity, 'acknowledged': True}},
                {'id': 4, 'op': 'router.backups-local', 'params': {}},
                {'id': 5, 'op': 'session.close', 'params': {}},
            ], allow_router_backups=True)
            self.assertEqual(code, 0)
            self.assertTrue(res[1]['result']['directory_created'])
            self.assertEqual(res[2]['result']['status'], 'deleted')
            self.assertEqual(res[3]['result']['entries'], [])
            self.assertTrue((bdir / name).is_file())

    def test_router_cli_subcommands(self):
        from mervlan_tools import cli
        name = 'mervlan.backup.20261217-231819.tar.gz'
        bdir = self.fake_jffs / 'jffs' / 'addons' / 'mervlan_backups'
        bdir.mkdir(mode=0o700)
        gz = make_gz(b'cli-roundtrip')
        (bdir / name).write_bytes(gz)
        (bdir / (name + '.meta')).write_bytes(make_meta(name, gz))
        os.chmod(bdir / name, 0o600)
        os.chmod(bdir / (name + '.meta'), 0o600)

        with patch.object(LocalBackend, '_router_settings',
                          return_value={'user': 'admin', 'port': 22, 'hosts': {'MAIN': '192.0.2.10'}}), \
             patch.object(router_backups, '_pinned_main', return_value=self.router):
            out = io.StringIO()
            with patch('sys.stdout', out):
                self.assertEqual(cli.main(['router', 'backups-remote']), 0)
            self.assertEqual(json.loads(out.getvalue())['entries'][0]['name'], name)

            out = io.StringIO()
            with patch('sys.stdout', out):
                self.assertEqual(cli.main(['router', 'backup-pull', name]), 0)
            identity = json.loads(out.getvalue())['identity']

            shutil.rmtree(bdir)
            # Push refused without --ack-push
            self.assertEqual(cli.main(['router', 'backup-push', name]), 3)
            out = io.StringIO()
            with patch('sys.stdout', out):
                self.assertEqual(cli.main(['router', 'backup-push', name, '--ack-push']), 0)
            self.assertTrue(json.loads(out.getvalue())['directory_created'])

            # Delete refused without --confirm-delete
            self.assertEqual(cli.main(['router', 'backup-delete', name, '--identity', identity]), 3)
            out = io.StringIO()
            with patch('sys.stdout', out):
                self.assertEqual(cli.main(['router', 'backup-delete', name, '--identity', identity, '--confirm-delete']), 0)
            self.assertEqual(json.loads(out.getvalue())['status'], 'deleted')


@unittest.skipUnless(importlib.util.find_spec('PySide6'), 'optional PySide6 unavailable')
class RouterBackupsGuiTests(unittest.TestCase):
    def test_panel_state_in_remote_read_only_and_writable_modes(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
        from mervlan_tools.router_backups_gui import RouterBackupsPanel

        app = QApplication.instance() or QApplication([])

        class DummyBackend:
            def __init__(self, ops):
                self._ops = set(ops)

            def connected(self):
                return True

            def supports(self, op):
                return op in self._ops

        class DummyWindow(QWidget):
            def __init__(self, remote, ops):
                super().__init__()
                self.remote = remote
                self.backend = DummyBackend(ops)
                self.worker = None
                self._closing_remote = False
                self.config = {}
                self.pending_operation = None
                self.footer = type('Footer', (), {'setText': lambda *a: None})()

        # Remote read-only: list enabled, pull/push/delete disabled
        w_ro = DummyWindow(True, ROUTER_BACKUP_READ)
        panel_ro = RouterBackupsPanel(w_ro, QVBoxLayout(w_ro))
        panel_ro.remote_loaded({
            'directory_exists': True,
            'entries': [{
                'name': 'mervlan.backup.20261217-231819.tar.gz', 'kind': 'automatic',
                'timestamp': '2026-12-17 23:18:19', 'tag': '', 'size': 2048,
                'within_limit': True, 'meta_present': True, 'meta_size': 120,
            }],
        })
        panel_ro.local_list_loaded({
            'directory': '/tmp/private/router-backups',
            'entries': [{
                'name': 'mervlan.manual.backup.20261212-192515.R5B-original.tar.gz', 'kind': 'manual',
                'timestamp': '2026-12-12 19:25:15', 'tag': 'R5B-original', 'size': 4096,
                'sha256': 'a' * 64, 'md5': 'b' * 32, 'identity': 'c' * 64,
                'meta_present': True, 'meta_valid': True, 'created': '2026-12-12 19:25:15',
            }],
        })
        panel_ro.remote_list.setCurrentRow(0)
        panel_ro.local_list.setCurrentRow(0)
        self.assertTrue(panel_ro.check_remote_btn.isEnabled())
        self.assertTrue(panel_ro.refresh_local_btn.isEnabled())
        self.assertFalse(panel_ro.pull_btn.isEnabled())
        self.assertFalse(panel_ro.push_btn.isEnabled())
        self.assertFalse(panel_ro.delete_btn.isEnabled())
        w_ro.close()

        # Remote writable: pull/push/delete enabled when items selected
        w_rw = DummyWindow(True, ROUTER_BACKUP_READ + ROUTER_BACKUP_WRITE)
        panel_rw = RouterBackupsPanel(w_rw, QVBoxLayout(w_rw))
        panel_rw.remote_loaded({
            'directory_exists': True,
            'entries': [{
                'name': 'mervlan.backup.20261217-231819.tar.gz', 'kind': 'automatic',
                'timestamp': '2026-12-17 23:18:19', 'tag': '', 'size': 2048,
                'within_limit': True, 'meta_present': True, 'meta_size': 120,
            }],
        })
        panel_rw.local_list_loaded({
            'directory': '/tmp/private/router-backups',
            'entries': [{
                'name': 'mervlan.manual.backup.20261212-192515.R5B-original.tar.gz', 'kind': 'manual',
                'timestamp': '2026-12-12 19:25:15', 'tag': 'R5B-original', 'size': 4096,
                'sha256': 'a' * 64, 'md5': 'b' * 32, 'identity': 'c' * 64,
                'meta_present': True, 'meta_valid': True, 'created': '2026-12-12 19:25:15',
            }],
        })
        panel_rw.remote_list.setCurrentRow(0)
        panel_rw.local_list.setCurrentRow(0)
        self.assertTrue(panel_rw.pull_btn.isEnabled())
        self.assertTrue(panel_rw.push_btn.isEnabled())
        self.assertTrue(panel_rw.delete_btn.isEnabled())
        w_rw.close()
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
