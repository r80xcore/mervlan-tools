#!/usr/bin/env python3
"""Isolated, synthetic Git repositories. No device or live secret access."""
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import stat
import tarfile
import unittest
from unittest.mock import patch
import zipfile

HERE = Path(__file__).absolute().parents[1]
spec = importlib.util.spec_from_file_location('audit_zip', HERE / 'audit_zip.py')
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)
POLICY = HERE / 'light.gitignore'


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='audit-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'project with spaces'
        self.root.mkdir()
        self.git('init', '-q', '--template=')
        for path in audit.REQUIRED:
            self.put(path, ('source ' + path).encode())
        self.put('AGENTS.md', b'audit instructions')
        self.put('dev-tools/tests/local/new_s12_p1_test.py', b'new test')
        self.put('dev-tools/experiments/rc2-i1-s12-p1/REPORT.md', b'report')
        self.put('dev-tools/experiments/rc2-i1-s12-p1/final-source.sha256', b'manifest')
        self.put('dev-tools/evidence/README.md', b'evidence policy')
        self.output = Path(self.temp.name) / 'archive.zip'

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), *args])

    def put(self, path, data=b'x'):
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def build(self, **kwargs):
        return audit.build(self.root, self.output, policy_path=POLICY, **kwargs)

    def contents(self):
        with zipfile.ZipFile(self.output) as z:
            prefix = self.root.name + '/'
            self.assertEqual(len(z.namelist()), len(set(z.namelist())))
            self.assertTrue(all(p.startswith(prefix) for p in z.namelist()))
            result = {p[len(prefix):]: z.read(p) for p in z.namelist()}
        manifest = json.loads(result.pop(audit.MANIFEST))
        self.assertEqual(set(result), set(manifest['files']))
        for path, data in result.items():
            audit.safe_name(path)
            self.assertEqual(data, (self.root / path).read_bytes())
            self.assertEqual(hashlib.sha256(data).hexdigest(), manifest['files'][path]['sha256'])
        return result

    def assert_clean(self):
        self.assertFalse(list(self.output.parent.glob('.mervlan-audit-*.zip')))

    def test_exact_inventory_bytes_and_determinism(self):
        special = 'dev-tools/tests/local/fixtures/new/Unicode å\tline\nname.py'
        self.put(special, bytes(range(256)))
        self.put('dev-tools/tests/local/fixtures/new/fixture.txt', b'fixture')
        self.git('add', 'install.sh')
        self.put('.gitignore', b'AGENTS.md\nfunctions/new.sh\ndev-tools/experiments/\n')
        self.put('functions/new.sh', b'approved ignored source')
        self.put('functions/nested/new.sh', b'nested production source')
        excluded = ['_frozen_sources/old/functions/old.sh', 'dev-tools/evidence/new/raw.py',
                    'dev-tools/experiments/new/evidence/test.py',
                    'dev-tools/experiments/new/raw-s14/helper.py',
                    'dev-tools/experiments/new/raw/helper.py',
                    'tools/collection_agent/evidence/session.py',
                    'tools/old.zip', 'tools/__pycache__/cache.py',
                    'dev-tools/mervlan_ssh_credentials.md',
                    'dev-tools/docs/credentials.md', 'settings/private.key',
                    'tools/secret.json', 'tools/.env', 'tools/config.local.py',
                    '.codex-attachments/private.md']
        for path in excluded:
            self.put(path, b'synthetic excluded content')
        self.put(audit.PROFILE, b'main=192.0.2.1; key=/outside/key')
        self.git('add', '-f', 'settings/private.key', '_frozen_sources/old/functions/old.sh')
        summary = self.build()
        result = self.contents()
        expected = set(audit.REQUIRED) | {special, '.gitignore', 'AGENTS.md', audit.PROFILE,
            'functions/new.sh', 'functions/nested/new.sh', 'dev-tools/tests/local/fixtures/new/fixture.txt',
            'dev-tools/tests/local/new_s12_p1_test.py',
            'dev-tools/experiments/rc2-i1-s12-p1/REPORT.md',
            'dev-tools/experiments/rc2-i1-s12-p1/final-source.sha256',
            'dev-tools/evidence/README.md'}
        self.assertEqual(set(result), expected)
        self.assertEqual(summary['files'], len(expected))
        first = self.output.read_bytes()
        self.build()
        self.assertEqual(first, self.output.read_bytes())
        self.assert_clean()

    def test_excluded_links_never_open_or_read_target(self):
        # The target is intentionally nonexistent; reading/following it is forbidden.
        links = ['dev-tools/evidence/s14/link.sh', 'dev-tools/experiments/new/raw-s14/link.py',
                 'dev-tools/experiments/new/evidence/loop', '_frozen_sources/loop',
                 '.codex-attachments/dangling']
        for path in links:
            p = self.root / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.symlink_to('/outside-root-do-not-follow')
        loop = self.root / 'dev-tools/evidence/s14/loop'
        loop.symlink_to('.')
        real_scandir = os.scandir
        # Inspect only descriptor identity; forbid reading any source link target.
        readlink = os.readlink
        def guarded(fd):
            actual = readlink(f'/proc/self/fd/{fd}')
            self.assertNotIn('/evidence/s14', actual)
            self.assertNotIn('/raw-s14', actual)
            self.assertNotIn('/_frozen_sources', actual)
            return real_scandir(fd)
        with patch.object(audit.os, 'scandir', side_effect=guarded), \
             patch.object(audit.os, 'readlink', side_effect=AssertionError('link target read')):
            self.build()
        self.assertNotIn('dev-tools/evidence/s14/link.sh', self.contents())

    def test_selected_links_fail_preserving_output(self):
        for target in ('/external-target', 'missing', '.', 'link.sh'):
            with self.subTest(target=target):
                p = self.root / 'functions/link.sh'
                p.symlink_to(target)
                self.output.write_bytes(b'previous')
                try:
                    with self.assertRaisesRegex(audit.AuditError, 'Selected symlink'):
                        self.build()
                    self.assertEqual(self.output.read_bytes(), b'previous')
                    self.assert_clean()
                finally:
                    p.unlink()

    def test_required_directory_link_rejected(self):
        shutil.rmtree(self.root / 'templates')
        (self.root / 'templates').symlink_to('/external-directory')
        with self.assertRaisesRegex(audit.AuditError, 'directory missing or symlinked'):
            self.build()

    def test_fifo_rejected_without_opening(self):
        os.mkfifo(self.root / 'functions/fifo.sh')
        with self.assertRaisesRegex(audit.AuditError, 'non-regular'):
            self.build()
        self.assert_clean()

    def test_deleted_or_changed_source_preserves_output(self):
        original = audit.inventory
        for action in ('delete', 'change', 'symlink'):
            with self.subTest(action=action):
                p = self.put('functions/new.sh', b'before')
                self.output.write_bytes(b'previous')
                def inventory(*args):
                    result = original(*args)
                    if action == 'delete':
                        p.unlink()
                    elif action == 'change':
                        p.write_bytes(b'changed')
                    else:
                        p.unlink()
                        p.symlink_to('/external-target')
                    return result
                with patch.object(audit, 'inventory', side_effect=inventory):
                    with self.assertRaises((audit.AuditError, OSError)):
                        self.build()
                self.assertEqual(self.output.read_bytes(), b'previous')
                self.assert_clean()
                if p.is_symlink():
                    p.unlink()

    def test_parent_replaced_by_symlink_cannot_escape(self):
        self.put('dev-tools/tests/local/fixtures/new/helper.py')
        original = audit.open_source
        @contextlib.contextmanager
        def changed(root_fd, path):
            if path == 'dev-tools/tests/local/fixtures/new/helper.py':
                shutil.rmtree(self.root / 'dev-tools/tests/local/fixtures/new')
                (self.root / 'dev-tools/tests/local/fixtures/new').symlink_to('/external-target')
            with original(root_fd, path) as fd:
                yield fd
        with patch.object(audit, 'open_source', side_effect=changed):
            with self.assertRaises(OSError):
                self.build()
        self.assert_clean()

    def test_mid_read_change_and_publication_failure(self):
        original = audit.file_digest
        changed = False
        def digest(stream):
            nonlocal changed
            result = original(stream)
            if not changed and os.readlink(f'/proc/self/fd/{stream.fileno()}') == str(self.root / 'AGENTS.md'):
                changed = True
                self.put('AGENTS.md', b'changed while open')
            return result
        self.output.write_bytes(b'previous')
        with patch.object(audit, 'file_digest', side_effect=digest):
            with self.assertRaisesRegex(audit.AuditError, 'changed during reading'):
                self.build()
        self.assertEqual(self.output.read_bytes(), b'previous')
        with patch.object(audit.os, 'replace', side_effect=OSError('synthetic failure')):
            with self.assertRaises(OSError):
                self.build()
        self.assertEqual(self.output.read_bytes(), b'previous')
        self.assert_clean()

    def test_output_excluded_no_force_and_output_links(self):
        self.output = self.root / 'tools/custom output.zip'
        self.output.parent.mkdir()
        self.build()
        self.assertNotIn('tools/custom output.zip', self.contents())
        before = self.output.read_bytes()
        with self.assertRaisesRegex(audit.AuditError, 'not replaceable'):
            self.build(force=False)
        self.assertEqual(self.output.read_bytes(), before)
        self.output.unlink()
        self.output.symlink_to('/external-output')
        with self.assertRaisesRegex(audit.AuditError, 'not replaceable'):
            self.build()
        self.assert_clean()

    def test_policy_negation_and_mandatory_safety(self):
        policy = Path(self.temp.name) / 'policy'
        policy.write_bytes(POLICY.read_bytes() + b'\n!/tools/extra.txt\n!/tools/private.key\n')
        self.put('tools/extra.txt', b'negated admission')
        self.put('tools/private.key', b'synthetic sensitive')
        audit.build(self.root, self.output, policy_path=policy)
        result = self.contents()
        self.assertIn('tools/extra.txt', result)
        self.assertNotIn('tools/private.key', result)

    def test_missing_policy_git_required_file_and_bad_names(self):
        with self.assertRaises(FileNotFoundError):
            audit.build(self.root, self.output, policy_path=self.root / 'absent-policy')
        (self.root / 'install.sh').unlink()
        with self.assertRaisesRegex(audit.AuditError, 'Required source omitted'):
            self.build()
        shutil.rmtree(self.root / '.git')
        with self.assertRaisesRegex(audit.AuditError, 'Git inventory unavailable'):
            self.build()
        for path in ('../escape', '/absolute', 'a/../b', 'a\\b', 'a\0b', 'a\udcff.py'):
            with self.subTest(path=path), self.assertRaises(audit.AuditError):
                audit.safe_name(path)

    def test_unknown_production_type_and_reserved_manifest_fail(self):
        path = self.put('functions/new-source.lua')
        with self.assertRaisesRegex(audit.AuditError, 'Unapproved production path'):
            self.build()
        path.unlink()
        self.put(audit.MANIFEST)
        with self.assertRaisesRegex(audit.AuditError, 'Reserved audit manifest'):
            self.build()

    def test_output_parent_creation_and_symlink_rejection(self):
        self.output = Path(self.temp.name) / 'new directory/nested/archive.zip'
        self.build()
        self.contents()
        external = Path(self.temp.name) / 'outside'
        external.mkdir()
        (self.root / 'output-link').symlink_to(external, target_is_directory=True)
        with self.assertRaises(OSError):
            audit.build(self.root, 'output-link/a.zip', policy_path=POLICY)
        self.assertFalse((external / 'a.zip').exists())

    def test_independent_verifier_detects_extra_duplicate_and_escape(self):
        import warnings
        def verify():
            return subprocess.run(['python3', '-B', str(HERE / 'verify_light.py'),
                                   '--root', str(self.root), str(self.output)],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.build()
        self.assertEqual(verify().returncode, 0)
        for member in ('install.sh', '../../escape', 'unexpected.py'):
            self.build()
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', UserWarning)
                with zipfile.ZipFile(self.output, 'a') as z:
                    z.writestr(self.root.name + '/' + member, b'corrupt extra')
            result = verify()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'Independent inventory mismatch', result.stderr)

    def test_independent_verifier_catches_omitted_present_rc2_source(self):
        path = 'dev-tools/tests/local/update_probe_s12_p1_test.py'
        self.put(path)
        helpers = Path(self.temp.name) / 'verify-helpers'
        helpers.mkdir()
        for name in ('audit_zip.py', 'verify_light.py'):
            (helpers / name).write_bytes((HERE / name).read_bytes())
        policy = helpers / 'light.gitignore'
        policy.write_bytes(POLICY.read_bytes() + ('\n/' + path + '\n').encode())
        audit.build(self.root, self.output, policy_path=policy)
        result = subprocess.run(['python3', '-B', str(helpers / 'verify_light.py'),
                                 '--root', str(self.root), str(self.output)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'Present RC2 source omitted by policy', result.stderr)

    def test_generated_runs_are_pruned_in_light(self):
        path = 'dev-tools/experiments/rc2-i1-s14/r1/qualification-completion/runs/regressions/s7/ash-child-helper-symlink/safety/update-1/bootstrap/pin.sh'
        link = self.root / path
        link.parent.mkdir(parents=True)
        link.symlink_to('/outside-do-not-follow')
        self.put('dev-tools/experiments/rc2-i1-s14/REPORT.md', b'report')
        real_scandir = os.scandir
        def guarded(fd):
            self.assertNotIn('/runs', os.readlink(f'/proc/self/fd/{fd}'))
            return real_scandir(fd)
        with patch.object(audit.os, 'scandir', side_effect=guarded):
            self.build()
        self.assertNotIn(path, self.contents())
        result = subprocess.run(['python3', '-B', str(HERE / 'verify_light.py'),
                                 '--root', str(self.root), str(self.output)], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_qc_case_trees_and_future_source_clones_are_pruned(self):
        base = 'dev-tools/experiments/rc2-i1-p1/independent-qc-20261104/'
        outputs = ['focused-matrix-cases', 'provider-edge-cases',
                   'provider-edge-cases-rerun2', 'future-output/source',
                   'future-regression/safety']
        for output in outputs:
            path = base + output + '/ash-application-062/source/functions/hw_probe.sh'
            link = self.root / path
            link.parent.mkdir(parents=True)
            link.symlink_to('/outside-do-not-follow')
            self.put(base + output + '/fixture.json', b'generated')
        runtime = self.root / (base + 'regression-s7/ash-child-helper-symlink/safety/update-1/bootstrap/pin.sh')
        runtime.parent.mkdir(parents=True)
        runtime.symlink_to('/outside-bootstrap')
        # An alias replacing the cloned source directory must also be excluded.
        alias = self.root / (base + 'future-alias/source')
        alias.parent.mkdir(parents=True)
        alias.symlink_to('/outside-directory')
        retained = [base + 'QC_REPORT.md', base + 'source.sha256']
        for path in (base + 'provider_edge_matrix.py', base + 'source-audit.json'):
            self.put(path, b'Full diagnostic experiment material')
        for path in retained:
            self.put(path, b'authored harness/report')
        real_scandir = os.scandir
        def guarded(fd):
            actual = os.readlink(f'/proc/self/fd/{fd}')
            self.assertNotIn('/focused-matrix-cases', actual)
            self.assertNotIn('/provider-edge-cases', actual)
            self.assertNotIn('/future-output/source', actual)
            self.assertNotIn('/future-regression/safety', actual)
            return real_scandir(fd)
        with patch.object(audit.os, 'scandir', side_effect=guarded):
            self.build()
        contents = self.contents()
        self.assertTrue(all(p in contents for p in retained))
        self.assertNotIn(base + 'provider_edge_matrix.py', contents)
        self.assertNotIn(base + 'source-audit.json', contents)
        self.assertFalse(any(p.startswith(base + output + '/') for p in contents for output in outputs))
        result = subprocess.run(['python3', '-B', str(HERE / 'verify_light.py'),
                                 '--root', str(self.root), str(self.output)], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        # Generated output stays available in Full; the broken link is stored as metadata.
        audit.build(self.root, self.output, mode='full')
        with zipfile.ZipFile(self.output) as archive:
            path = self.root.name + '/' + base + outputs[0] + '/ash-application-062/source/functions/hw_probe.sh'
            self.assertEqual(archive.read(path), b'/outside-do-not-follow')
            self.assertTrue(stat.S_ISLNK(archive.getinfo(path).external_attr >> 16))

    def test_light_positive_experiment_selection_and_bounded_walk(self):
        base = 'dev-tools/experiments/new/'
        included = [base + 'REPORT.md', base + 'r1/QC_HANDOFF.md',
                    base + 'r1/review/VALIDATION.md', base + 'r1/review/source-identities.json',
                    base + 'r1/final-source.sha256', base + 'trust-generation.sha256']
        excluded = [base + 'preservation-before.json', base + 'r1/initial-inventory.json',
                    base + 'r1/review/git-before.json', base + 'artifact.sha256',
                    base + 'r1/review/artifact.sha256', base + 'runner.py',
                    base + 'r1/compiled-helper.sh', base + 'r1/review/results.json']
        for path in included:
            self.put(path, b'report or source identity')
        for path in excluded:
            self.put(path, b'generated inventory or experimental harness' * 1024)
        # No known output names or marker files: depth must prune arbitrary cases.
        for index in range(50):
            path = base + f'r1/unexpected-output/case-{index:03d}/helper.sh'
            p = self.root / path
            p.parent.mkdir(parents=True)
            p.symlink_to('/outside-do-not-follow')
            self.put(base + f'r1/unexpected-output/case-{index:03d}/inventory.json', b'generated')
        real_scandir = os.scandir
        real_open = audit.open_source
        def guarded(fd):
            actual = os.readlink(f'/proc/self/fd/{fd}')
            if actual.startswith(str(self.root) + '/'):
                self.assertNotIn('/case-', actual)
            return real_scandir(fd)
        @contextlib.contextmanager
        def checked_open(root_fd, path):
            self.assertNotIn(path, excluded)
            with real_open(root_fd, path) as fd:
                yield fd
        with patch.object(audit.os, 'scandir', side_effect=guarded), \
             patch.object(audit, 'open_source', side_effect=checked_open):
            result = self.build()
        contents = self.contents()
        self.assertTrue(all(p in contents for p in included))
        self.assertTrue(all(p not in contents for p in excluded))
        self.assertFalse(any('/case-' in p for p in contents))
        self.assertLess(result['files'], 30)
        check = subprocess.run(['python3', '-B', str(HERE / 'verify_light.py'),
                                '--root', str(self.root), str(self.output)], capture_output=True)
        self.assertEqual(check.returncode, 0, check.stderr)
        audit.build(self.root, self.output, mode='full')
        with zipfile.ZipFile(self.output) as archive:
            names = set(archive.namelist())
            self.assertTrue(all(self.root.name + '/' + p in names for p in excluded))

    def test_full_inventory_links_and_profile(self):
        included = ['dev-tools/experiments/new/runs/result.json',
                    'dev-tools/evidence/session/result.log', 'unknown/input.dat', audit.PROFILE]
        excluded = ['.codex-attachments/file.md', 'backups/old.sh', '.cache/data',
                    'old.tar.gz', 'old.zip', 'settings/private.key', 'other_credentials.md']
        for path in included + excluded:
            self.put(path, b'synthetic')
        links = {'unknown/relative': 'input.dat', 'unknown/dangling': 'missing',
                 'unknown/loop': '.', 'unknown/external': '/outside-do-not-follow'}
        for path, target in links.items():
            (self.root / path).symlink_to(target)
        result = audit.build(self.root, self.output, mode='full')
        self.assertEqual(result['symlinks'], 4)
        with zipfile.ZipFile(self.output) as archive:
            prefix = self.root.name + '/'
            names = set(archive.namelist())
            self.assertTrue(all(prefix + p in names for p in included))
            self.assertTrue(all(prefix + p not in names for p in excluded))
            self.assertFalse(any('/.git/' in p for p in names))
            for path, target in links.items():
                self.assertEqual(archive.read(prefix + path), os.fsencode(target))
                self.assertTrue(stat.S_ISLNK(archive.getinfo(prefix + path).external_attr >> 16))
            manifest = json.loads(archive.read(prefix + audit.MANIFEST))
            self.assertEqual(manifest['mode'], 'full')
            self.assertEqual(set(manifest['files']), {n[len(prefix):].rstrip('/') for n in names} - {audit.MANIFEST})

    def test_backup_roundtrip_everything_and_no_overwrite(self):
        for path in [audit.PROFILE, '.codex-attachments/file', 'backups/old.zip',
                     'private.key', 'ignored.dat', audit.MANIFEST]:
            self.put(path, b'synthetic-private-test-only')
        self.put('.gitignore', b'ignored.dat\n')
        self.put('executable.sh', b'#!/bin/sh\n').chmod(0o751)
        self.put('private.key', b'synthetic-key').chmod(0o600)
        (self.root / 'empty').mkdir(mode=0o750)
        links = {'relative': 'executable.sh', 'dangling': 'missing', 'loop': '.',
                 'external': '/outside-do-not-follow'}
        for path, target in links.items():
            (self.root / path).symlink_to(target)
        output = self.root / 'nested/backup.tar.gz'
        result = audit.build(self.root, output, mode='backup')
        self.assertEqual(result['symlinks'], 4)
        with tarfile.open(output, 'r:gz') as archive:
            names = archive.getnames()
            prefix = self.root.name + '/'
            self.assertIn(prefix + '.git/config', names)
            self.assertNotIn(prefix + 'nested/backup.tar.gz', names)
            self.assertFalse(any(Path(n).name.startswith('.mervlan-audit-') and n.endswith('.tar.gz') for n in names))
            restored = Path(self.temp.name) / 'restore'
            # Extract only our synthetic fixture; check symlinks as metadata below.
            archive.extractall(restored, members=[m for m in archive.getmembers() if not m.issym()], filter='fully_trusted')
            for path, target in links.items():
                self.assertTrue(archive.getmember(prefix + path).issym())
                self.assertEqual(archive.getmember(prefix + path).linkname, target)
        restored = restored / self.root.name
        for path in [audit.PROFILE, '.codex-attachments/file', 'backups/old.zip', 'private.key', 'ignored.dat', audit.MANIFEST]:
            self.assertEqual((restored / path).read_bytes(), (self.root / path).read_bytes())
        self.assertEqual(stat.S_IMODE((restored / 'executable.sh').stat().st_mode), 0o751)
        self.assertEqual(stat.S_IMODE((restored / 'private.key').stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((restored / 'empty').stat().st_mode), 0o750)
        before = output.read_bytes()
        with self.assertRaisesRegex(audit.AuditError, 'not replaceable'):
            audit.build(self.root, output, mode='backup', force=True)
        self.assertEqual(output.read_bytes(), before)
        self.assertFalse(list(output.parent.glob('.mervlan-audit-*')))

    def test_new_modes_failures_preserve_output_and_never_follow_links(self):
        for mode in ('full', 'backup'):
            with self.subTest(mode=mode):
                output = Path(self.temp.name) / ('failure.zip' if mode == 'full' else 'failure.tar.gz')
                os.mkfifo(self.root / 'functions/fifo.sh')
                with self.assertRaisesRegex(audit.AuditError, 'non-regular'):
                    audit.build(self.root, output, mode=mode)
                (self.root / 'functions/fifo.sh').unlink()
                self.assertFalse(output.exists())
                with patch.object(audit.os, 'link', side_effect=OSError('publication failure')):
                    with self.assertRaises(OSError):
                        audit.build(self.root, output, mode=mode, force=False)
                self.assertFalse(output.exists())
                self.assertFalse(list(output.parent.glob('.mervlan-audit-*')))
                output.symlink_to('/outside-output')
                with self.assertRaisesRegex(audit.AuditError, 'not replaceable'):
                    audit.build(self.root, output, mode=mode)
                output.unlink()

    def test_new_modes_detect_changes_before_publication(self):
        original = audit.file_digest
        for mode in ('full', 'backup'):
            with self.subTest(mode=mode):
                changed = False
                def digest(stream):
                    nonlocal changed
                    result = original(stream)
                    if not changed:
                        changed = True
                        self.put('README.md', b'new concurrent source')
                    return result
                output = Path(self.temp.name) / ('change.zip' if mode == 'full' else 'change.tar.gz')
                with patch.object(audit, 'file_digest', side_effect=digest):
                    with self.assertRaisesRegex(audit.AuditError, 'inventory changed'):
                        audit.build(self.root, output, mode=mode)
                self.assertFalse(output.exists())
                (self.root / 'README.md').unlink()
                self.assertFalse(list(output.parent.glob('.mervlan-audit-*')))

    def test_all_modes_detect_bad_payload_before_publication(self):
        original = audit.file_digest
        for mode in ('light', 'full', 'backup'):
            with self.subTest(mode=mode):
                changed = False
                def digest(stream):
                    nonlocal changed
                    result = original(stream)
                    if not changed:
                        changed = True
                        result['sha256'] = '0' * 64
                    return result
                output = Path(self.temp.name) / ('bad.tar.gz' if mode == 'backup' else 'bad.zip')
                with patch.object(audit, 'file_digest', side_effect=digest):
                    with self.assertRaisesRegex(audit.AuditError, 'byte verification failed'):
                        audit.build(self.root, output, mode=mode)
                self.assertFalse(output.exists())
                self.assertFalse(list(output.parent.glob('.mervlan-audit-*')))

    def test_copied_cli_and_menu(self):
        # Copy only known source helpers; never sweep local collection evidence/config.
        self.put('tools/tools.sh', (HERE.parent / 'legacy' / 'tools.sh').read_bytes())
        for name in ('audit_zip.py', 'compress-for-audit.sh', 'light.gitignore', 'verify_light.py'):
            self.put('tools/compress_for_audit/' + name, (HERE / name).read_bytes())
        launcher = self.root / 'tools/tools.sh'
        def run(*args, input=None):
            return subprocess.run(['sh', str(launcher), *args], input=input,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(run('--help').returncode, 0)
        for args in (('nonsense',), ('compress', '--wat'), ('compress', '--root'),
                     ('compress', '--output', 'bad.txt')):
            self.assertNotEqual(run(*args).returncode, 0)
        self.assertEqual(run('compress', '--light', '--output', str(self.output)).returncode, 0)
        self.assertEqual(run(input=b'2\n\nq\n').returncode, 0)
        self.assertTrue((self.root / 'mervlan-audit.zip').is_file())
        full = run('compress', '--full')
        self.assertEqual(full.returncode, 0, full.stderr)
        self.assertTrue((self.root / 'mervlan-audit-full.zip').is_file())
        self.assertNotEqual(run('compress', '--light', '--full').returncode, 0)
        self.assertNotEqual(run('backup', '--output', 'wrong.zip').returncode, 0)
        backup = run('backup')
        self.assertEqual(backup.returncode, 0, backup.stderr)
        metadata = json.loads(backup.stdout)
        self.assertEqual(Path(metadata['archive']).parent, self.root.parent)
        self.assertEqual(metadata['mode'], 'backup')
        self.assertTrue(Path(metadata['archive']).is_file())
        self.assertNotEqual(run('backup', '--output', metadata['archive']).returncode, 0)
        menu = run(input=b'3\n\n4\n\nq\n')
        self.assertEqual(menu.returncode, 0, menu.stderr)
        self.assertEqual(menu.stdout.count(b'Archive operation exited with rc=0'), 2)
        # Collection agent still dispatches to Bash and receives arguments unchanged.
        self.put('tools/collection_agent/reboot_qualification.sh', b'#!/bin/bash\nprintf "collection:%s" "$1"\n')
        self.assertEqual(run('collection-agent', 'argument with spaces').stdout,
                         b'collection:argument with spaces')
        (self.root / 'tools/compress_for_audit/light.gitignore').unlink()
        missing = run('compress')
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn(b'Light audit failed', missing.stderr)
        shutil.copyfile(POLICY, self.root / 'tools/compress_for_audit/light.gitignore')
        shutil.rmtree(self.root / '.git')
        missing = run('compress')
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn(b'Git inventory unavailable', missing.stderr)


if __name__ == '__main__':
    unittest.main(verbosity=2)
