"""Deployment, private download and protocol gates using disposable fixtures."""
import base64
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from mervlan_tools import artifact_transfer as transfer, core, deployment as dep
from mervlan_tools import live_replacement as live
from mervlan_tools.backend import LocalBackend
from mervlan_tools.deployment_fixture import FixtureRouter
from mervlan_tools.deployment_transport import INSPECT, RouterFiles, metadata, scratch_error
from mervlan_tools.remote_session import Session
from test_remote_session import HELLO, frames, request


class MilestoneTwo(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'source'
        self.root.mkdir()
        self.config = {**core.DEFAULTS, 'data': str(Path(temp.name) / 'data')}
        for relative, content in [('www/index.html', 'candidate\n'), ('install.sh', 'installer\n'),
                                  ('functions/save_settings.sh', 'candidate shell\n')]:
            path = self.root / relative
            path.parent.mkdir(exist_ok=True)
            path.write_text(content)
        (self.root / dep.CONTRACT_PATH).write_bytes(dep.CONTRACT_BYTES)
        subprocess.run(['git', 'init', '-q', self.root], check=True)
        subprocess.run(['git', '-C', self.root, 'add', '.'], check=True)
        subprocess.run(['git', '-C', self.root, '-c', 'user.name=Fixture', '-c',
                        'user.email=fixture@example.invalid', 'commit', '-qm', 'fixture'], check=True)
        self.router = FixtureRouter()
        self.addCleanup(self.router.close)
        self.workflow = dep.Deployment(self.config, self.root, self.router)
        for dest, data in [(dep.PUBLIC, b'original\n'), (dep.CANONICAL + '/www/index.html', b'canonical\n')]:
            path = self.router.path(dest)
            path.parent.mkdir(parents=True)
            dep.write_new(path, data)

    def test_unversioned_owner_lock_replacement(self):
        key = 'settings/lib_owner_lock.sh'
        path = self.root / key
        path.parent.mkdir(exist_ok=True)
        path.write_text('#!/bin/sh\nowner() { return 0; }\n')
        subprocess.run(['git', '-C', self.root, 'add', key], check=True)
        target = self.router.path(dep.mapping(key)[1])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('#!/bin/sh\nowner() { return 1; }\n')
        row, = self.workflow.compare([key], include_versions=True)['rows']
        self.assertNotIn('version', row['local'])
        self.assertNotIn('version', row['remote'])
        plan = self.workflow.plan('selected', [key])
        for role in ('MAIN', 'NODE1'):
            live.verify_rows(plan['rows'], role=role)
        with self.assertRaisesRegex(core.Refusal, 'No installed original'):
            live.verify_rows([{**row, 'remote': {'state': 'absent'}}])
        with self.assertRaisesRegex(core.Refusal, 'ownership or permissions'):
            live.verify_rows([{**row, 'remote': {'state': 'file'}}])
        with self.assertRaisesRegex(core.Refusal, 'Protected maintenance'):
            live.verify_rows(self.workflow.compare(['settings/lib_json.sh'])['rows'])

    def add_selftest(self):
        driver = self.root / dep.SELFTEST
        driver.parent.mkdir(parents=True)
        driver.write_text('#!/bin/sh\n# mervlan_selftest.sh || version="0.72.11"\nexit 0\n')
        target = self.router.path(dep.CANONICAL + '/' + dep.SELFTEST)
        target.parent.mkdir(parents=True)
        target.write_text('#!/bin/sh\nexit 1\n')
        target.chmod(0o755)
        return driver, target

    def test_optional_selftest_driver(self):
        from mervlan_tools import focused_tests, replacement_rehearsal as rehearsal
        key = focused_tests.DRIVER
        self.assertNotIn(key, [r['key'] for r in self.workflow.compare()['rows']])
        driver, target = self.add_selftest()
        (self.root / '.gitignore').write_text('dev-tools/\n')
        other = driver.with_name('other.sh')
        other.write_text('exit 0\n')
        with self.assertRaises(core.Refusal):
            dep.mapping('dev-tools/tests/router/other.sh')
        result = self.workflow.compare(include_versions=True)
        row, = [r for r in result['rows'] if r['key'].startswith('dev-tools/')]
        self.assertEqual(row['destination'], dep.CANONICAL + '/' + key)
        self.assertEqual(row['local']['version'], '0.72.11')
        self.assertEqual(row['status'], 'changed')
        self.assertIn('exit 0', self.workflow.diff(key)['diff'])
        for role in ('MAIN', 'NODE1'):
            live.verify_rows([row], role=role)
        plan = self.workflow.plan('selected', [key])
        backup = self.workflow.backup(plan, plan['id'])
        stage = self.workflow.stage(plan, plan['id'], backup['id'])
        self.assertEqual(stage['status'], 'staged')
        self.assertEqual(self.router.path(stage['files'][0]['path']).read_bytes(), driver.read_bytes())
        self.assertEqual(target.read_text(), '#!/bin/sh\nexit 1\n')
        review = rehearsal.review(self.config, self.root, [key], ['MAIN','NODE1'])
        self.assertFalse(review['main_only_files'])
        driver.write_text('exit 2\n')
        with self.assertRaises(core.Refusal):
            self.workflow.revalidate(plan, plan['id'])
        subprocess.run(['git', '-C', self.root, 'add', '-f', key], check=True)
        self.assertIn(key, LocalBackend(str(self.root)).list_checkout_candidates(self.config))
        target.unlink()
        with self.assertRaises(core.Refusal):
            live.verify_rows(self.workflow.compare([key])['rows'])

    def test_unsafe_selftest_hidden_and_refused(self):
        driver, _ = self.add_selftest()
        self.workflow.protected = {driver}
        def refused():
            self.assertNotIn(dep.SELFTEST, [r['key'] for r in self.workflow.compare()['rows']])
            with self.assertRaises(core.Refusal):
                self.workflow.plan('selected', [dep.SELFTEST])
        refused()
        self.workflow.protected = set()
        driver.write_bytes(b'not text\x00')
        refused()
        driver.unlink()
        driver.symlink_to(self.root / 'install.sh')
        refused()

    def test_compare_diff_alias_and_protection(self):
        result = self.workflow.compare([dep.PREVIEW, 'www/index.html', 'functions/save_settings.sh', 'changelog.txt'])
        rows = result['rows']
        self.assertEqual([r['status'] for r in rows], ['changed', 'changed', 'local-only', 'protected'])
        self.assertNotEqual(rows[0]['destination'], rows[1]['destination'])
        self.assertIn('+candidate', self.workflow.diff(dep.PREVIEW)['diff'])
        with self.assertRaises(core.Refusal):
            self.workflow.compare(['settings/settings.json'])
        with self.assertRaises(core.Refusal):
            self.workflow.compare(['../www/index.html'])
        public = self.router.path(dep.PUBLIC)
        public.unlink()
        public.symlink_to(self.router.path(dep.CANONICAL + '/www/index.html'))
        self.assertEqual(self.workflow.compare([dep.PREVIEW])['rows'][0]['status'], 'protected')

    def test_remote_inventory_batch_and_loss_is_unknown(self):
        router = object.__new__(RouterFiles)
        router._request = Mock(return_value=b'absent\nprotected\n')
        rows = router.inspect(['/jffs/addons/mervlan/a', '/www/user/mervlan/index.html'])
        router._request.assert_called_once()
        self.assertEqual([r['state'] for r in rows.values()], ['absent', 'protected'])
        router._request.side_effect = OSError('fixture transport disconnected')
        self.assertEqual(router.inspect(['/x'])['/x']['state'], 'unknown')
        self.assertEqual(metadata('file 1 ' + 'a' * 64 + ' 644 0 0 2'), {'state': 'protected'})

    def test_read_only_probe_in_posix_shells(self):
        file = self.root / 'www/index.html'
        symlink = self.root / 'link'
        symlink.symlink_to(file.parent, target_is_directory=True)
        arguments = f"\ninspect '{file}'\ninspect '{file}.missing'\ninspect '{symlink}/index.html'\n"
        interpreters = [['/bin/sh']]
        if shutil.which('busybox'):
            interpreters.append(['busybox', 'sh'])
        for shell in interpreters:
            with self.subTest(shell=shell):
                result = subprocess.run(shell, input=INSPECT + arguments, text=True, capture_output=True, check=True)
                payload, absent, protected = map(metadata, result.stdout.splitlines())
                self.assertEqual(payload['sha256'], dep.digest(file.read_bytes()))
                self.assertEqual(absent, {'state': 'absent'})
                self.assertEqual(protected, {'state': 'protected'})

    def test_metadata_and_exact_dirty_plan_revalidation(self):
        public = self.router.path(dep.PUBLIC)
        public.write_bytes(b'candidate\n')
        row = self.workflow.compare([dep.PREVIEW])['rows'][0]
        self.assertEqual(row['status'], 'metadata-mismatch')
        plan = self.workflow.plan('preview', [dep.PREVIEW])
        (self.root / 'www/index.html').write_bytes(b'dirty\n')
        with self.assertRaisesRegex(core.Refusal, 'stale'):
            self.workflow.backup(plan, plan['id'])
        self.assertFalse(dep.storage(self.config, self.root).exists())
        with self.assertRaises(core.Refusal):
            self.workflow.plan('full', [])
        with self.assertRaises(core.Refusal):
            self.workflow.plan('selected', [dep.PREVIEW])

    def test_required_backup_corruption_and_private_modes(self):
        plan = self.workflow.plan('preview', [dep.PREVIEW])
        with self.assertRaises(core.Refusal):
            self.workflow.stage(plan, plan['id'], 'other')
        receipt = self.workflow.backup(plan, plan['id'])
        stored = dep.storage(self.config, self.root) / receipt['id']
        self.assertEqual(stat.S_IMODE(stored.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((stored / 'candidate-0').stat().st_mode), 0o600)
        (stored / 'candidate-0').write_bytes(b'corrupt')
        with self.assertRaisesRegex(core.Refusal, 'digest mismatch'):
            self.workflow.stage(plan, plan['id'], receipt['id'])

    def test_partial_stage_unknown_records_intent_without_retry(self):
        keys = ['www/index.html', 'functions/save_settings.sh']
        plan = self.workflow.plan('selected', keys)
        backup = self.workflow.backup(plan, plan['id'])
        first = self.router.stage_file
        def interrupted(run, index, data):
            if index:
                raise OSError('lost')
            return first(run, index, data)

        with patch.object(self.router, 'stage_file', side_effect=interrupted) as upload:
            result = self.workflow.stage(plan, plan['id'], backup['id'])
        self.assertEqual(upload.call_count, 2)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(len(result['files']), 1)
        self.assertEqual(self.router.path(dep.CANONICAL + '/www/index.html').read_bytes(), b'canonical\n')
        self.assertEqual(next(row['status'] for row in dep.list_operations(self.config, self.root)['entries']
                              if row['id'] == result['id']), 'unknown')

    def test_fixture_activation_and_restore_with_fresh_backup(self):
        plan = self.workflow.plan('preview', [dep.PREVIEW])
        backup = self.workflow.backup(plan, plan['id'])
        result = self.workflow.stage(plan, plan['id'], backup['id'])
        self.assertEqual(result['status'], 'staged')
        self.assertEqual(self.router.path(dep.PUBLIC).read_bytes(), b'original\n')
        self.router.admitted = False
        with self.assertRaises(core.Refusal):
            self.router.apply(self.workflow, plan, plan['id'], result['id'])
        self.router.admitted = True
        self.router.apply(self.workflow, plan, plan['id'], result['id'])
        self.assertEqual(self.router.path(dep.PUBLIC).read_bytes(), b'candidate\n')
        review = self.router.restore(self.workflow, plan, backup['id'], None)
        restored = self.router.restore(self.workflow, plan, backup['id'], review)
        fresh = dep.storage(self.config, self.root) / restored['id']
        self.assertEqual((fresh / 'before-restore').read_bytes(), b'candidate\n')
        self.assertEqual(self.router.path(dep.PUBLIC).read_bytes(), b'original\n')
        self.assertEqual(stat.S_IMODE(self.router.path(dep.PUBLIC).stat().st_mode), 0o600)
        self.assertEqual(self.router.path(dep.CANONICAL + '/www/index.html').read_bytes(), b'canonical\n')

    def test_confirmed_absence_never_authorizes_restore_removal(self):
        self.router.path(dep.PUBLIC).unlink()
        plan = self.workflow.plan('preview', [dep.PREVIEW])
        backup = self.workflow.backup(plan, plan['id'])
        stage = self.workflow.stage(plan, plan['id'], backup['id'])
        self.router.apply(self.workflow, plan, plan['id'], stage['id'])
        with self.assertRaisesRegex(core.Refusal, 'removal'):
            self.router.restore(self.workflow, plan, backup['id'], None)
        self.assertTrue(self.router.path(dep.PUBLIC).exists())

    def protocol(self, *requests, **options):
        backend = LocalBackend(str(self.root))
        backend.load_config = lambda: self.config
        with patch.object(backend, '_deployment', return_value=self.workflow):
            sink = io.BytesIO()
            status = Session(backend, io.BytesIO(frames(HELLO, *requests)), sink, **options).run()
        self.assertEqual(status, 0)
        return [json.loads(line) for line in sink.getvalue().splitlines()]

    def test_stdio_parity_and_write_admission(self):
        plan = self.workflow.plan('preview', [dep.PREVIEW])
        result = self.protocol(request(2, 'deployment.compare', role='MAIN'),
                               request(3, 'deployment.backup', role='MAIN', plan=plan, reviewed=plan['id']),
                               request(4, 'deployment.apply', role='MAIN'))
        self.assertEqual(result[1]['result'], self.workflow.compare())
        self.assertEqual([row['code'] for row in result[2:]], ['refused', 'refused'])
        result = self.protocol(request(2, 'deployment.plan', role='MAIN', mode='preview', keys=[dep.PREVIEW]),
                               request(3, 'deployment.backup', role='MAIN', plan=plan, reviewed=plan['id']),
                               allow_deployment_write=True)
        self.assertEqual(result[1]['result'], plan)
        self.assertEqual(result[2]['result']['status'], 'verified')

    def test_companion_alternate_review_and_exact_apply(self):
        data = b'<html>alternate</html>'
        alternate = {'kind': 'provided', 'value': dep.digest(data)}
        params = dict(role='MAIN', keys=['www/index.html'], alternate=alternate)
        chunk = request(2, 'deployment.candidate-chunk', offset=0,
                        data=base64.b64encode(data).decode('ascii'), final=True)
        review = request(3, 'deployment.live-review', **params)
        self.assertEqual(self.protocol(chunk, review)[1]['code'], 'refused')
        with patch.object(live, 'require_bootstrap'), patch.object(
                live, 'transfer_and_publish', return_value={'status': 'verified'}) as publish:
            response = self.protocol(chunk, review, allow_live_replacement=True)
            plan = response[2]['result']
            self.assertEqual(plan['rows'][0]['local']['sha256'], alternate['value'])
            apply = request(4, 'deployment.live-apply', role='MAIN', plan=plan, reviewed=plan['id'])
            self.assertEqual(self.protocol(apply, allow_live_replacement=True)[1]['code'], 'refused')
            self.assertEqual(self.protocol(chunk, review, apply, allow_live_replacement=True)[3]['result'],
                             {'status': 'verified'})
            self.assertEqual(publish.call_args.args[3][0][-1], data)
            self.assertEqual(self.protocol(chunk, request(3, 'deployment.live-review',
                **{**params, 'keys': ['www/index.html', 'functions/save_settings.sh']}),
                allow_live_replacement=True)[2]['code'], 'refused')

    def test_companion_router_writes_require_separate_permission(self):
        items = [request(2, 'router.action', action='apply', target={}, acknowledged=True),
                 request(3, 'router.settings-save', review={}, changes={}, disable_auto_sync=True)]
        response = self.protocol(*items, allow_config_write=True, allow_deployment_write=True)
        self.assertEqual([item['code'] for item in response[1:]], ['refused', 'refused'])
        with (patch.object(LocalBackend, 'run_router_action', side_effect=OSError('lost')),
              patch.object(LocalBackend, 'save_router_settings', return_value={'status': 'verified'})):
            response = self.protocol(*items, allow_router_actions=True)
        self.assertEqual(response[1]['code'], 'outcome_unknown')
        self.assertEqual(response[2]['result']['status'], 'verified')

    def test_scoped_artifact_protocol_and_no_overwrite(self):
        plan = self.workflow.plan('preview', [dep.PREVIEW])
        backup = self.workflow.backup(plan, plan['id'])
        args = {'kind': 'backup', 'selection': backup['id'], 'identity': '', 'acknowledged': True}
        result = self.protocol(request(2, 'artifact.review', **args))
        self.assertEqual(result[1]['code'], 'refused')
        result = self.protocol(request(2, 'artifact.review', **args), allow_artifact_download=True)
        review = result[1]['result']
        result = self.protocol(request(2, 'artifact.review', **args),
                               request(3, 'artifact.chunk', sha256=review['sha256'], offset=1),
                               request(4, 'artifact.chunk', sha256=review['sha256'], offset=0),
                               request(5, 'artifact.review', **{**args, 'selection': '/etc/passwd'}),
                               allow_artifact_download=True)
        self.assertEqual(result[2]['code'], 'refused')
        chunk = result[3]['result']
        self.assertEqual(result[4]['code'], 'refused')
        destination = self.root.parent / 'download.tar'
        transfer.download(review, destination, lambda _: chunk)
        self.assertEqual(dep.digest(destination.read_bytes()), review['sha256'])
        with self.assertRaisesRegex(core.Refusal, 'exists'):
            transfer.download(review, destination, lambda _: chunk)
        destination.unlink()
        chunk['data'] = base64.b64encode(b'a' * review['size']).decode()
        with self.assertRaisesRegex(core.Refusal, 'digest'):
            transfer.download(review, destination, lambda _: chunk)
        self.assertFalse(destination.exists())

    def test_scratch_shell_writes_only_unique_owned_fixture(self):
        base = self.root.parent / 'router-tmp'
        base.mkdir()
        base.chmod(0o777)
        router = object.__new__(RouterFiles)
        shell = ['busybox', 'sh'] if shutil.which('busybox') else ['/bin/sh']

        prefix = 'stat() { return 1; }\n'
        def fixed_shell(script, data=None, limit=65536, refusal_code=None):
            # Redirect the absolute remote paths into a disposable fixture.
            script = prefix + script.replace('/tmp', str(base))
            script = script.replace('[ "$3" = 0 ]', f'[ "$3" = {os.getuid()} ]')
            result = subprocess.run(shell, input=script.encode(), capture_output=True) if data is None else (
                subprocess.run([*shell, '-c', script], input=data, capture_output=True))
            if result.returncode and result.returncode == refusal_code:
                raise core.Refusal(scratch_error(result.stdout))
            if result.returncode:
                raise OSError(result.stderr.decode())
            return result.stdout

        router._request = fixed_shell
        run = '/tmp/mervlan-tools/stage-' + '1' * 32
        scratch = base / 'mervlan-tools'
        first = '/tmp/mervlan-tools/stage-' + '0' * 32
        router.start_stage(first, 10)
        self.assertEqual(stat.S_IMODE(scratch.stat().st_mode), 0o700)
        with self.assertRaisesRegex(core.Refusal, 'unique'):
            router.start_stage(first, 10)
        # On non-sticky tmp, swapping the name after the guard must not
        # redirect a write to an unrelated directory.
        prefix += 'mv_after_guard() { mv "$root" "$root.old"; mkdir "$root"; }\n'
        def raced(script, data=None, **kw):
            return fixed_shell(script.replace('set -C', 'mv_after_guard; set -C'), data, **kw)
        router._request = raced
        router.stage_file(first, 0, b'original')
        self.assertEqual(list(scratch.iterdir()), [])
        self.assertEqual((base / 'mervlan-tools.old' / Path(first).name / '0').read_bytes(), b'original')
        router._request = fixed_shell
        scratch.rmdir()
        unrelated = self.root.parent / 'unrelated'
        unrelated.mkdir()
        scratch.symlink_to(unrelated, target_is_directory=True)
        with self.assertRaises(core.Refusal):
            router.start_stage(run, 10)
        self.assertEqual(list(unrelated.iterdir()), [])
        scratch.unlink()
        scratch.mkdir(mode=0o755)
        with self.assertRaisesRegex(core.Refusal, '0700'):
            router.start_stage(run, 10)
        self.assertEqual(stat.S_IMODE(scratch.stat().st_mode), 0o755)
        scratch.chmod(0o700)
        router.start_stage(run, 10)
        destination = router.stage_file(run, 0, b'data')
        row = router.inspect([destination])[destination]
        self.assertEqual(row['mode'], 0o600)
        self.assertEqual(router.read(destination, row), b'data')
        with self.assertRaises(OSError):
            router.stage_file(run, 0, b'overwrite')
        self.assertEqual(router.read(destination, row), b'data')
        # Test stat and BusyBox df fallback with a wrapped device name.
        prefix = '''df() {
    [ "$1" = -k ] || return 1
    printf '%s\\n' 'Filesystem blocks Used Available Capacity Mounted' 'device' '1000 990 10 99% /tmp'
}
'''
        base.chmod(0o1777)
        with self.assertRaisesRegex(core.Refusal, '10 KiB available, 129 KiB required'):
            router.start_stage(first, 10)
        prefix = 'df() { return 1; }\n'
        with self.assertRaisesRegex(core.Refusal, 'with df'):
            router.start_stage(first, 10)
        prefix = ''
        router.start_stage(first, 10)
        base.chmod(0o755)
        router.start_stage('/tmp/mervlan-tools/stage-' + '2' * 32, 10)
        scratch.rename(base / 'detached')
        with self.assertRaisesRegex(core.Refusal, 'missing'):
            router.stage_file(first, 1, b'not written')
        self.assertFalse(scratch.exists())

    def test_evidence_snapshot_refuses_link_members(self):
        from mervlan_tools import diagnostics
        capture = diagnostics.evidence_directory(self.config, self.root, create=True) / 'capture-abcd1234'
        capture.mkdir(mode=0o700)
        dep.write_new(capture / 'summary.json', b'{"status":"PARTIAL"}')
        dep.write_new(capture / 'fixture.txt', b'fixture')
        backend = LocalBackend(str(self.root))
        stream, review = transfer.snapshot(backend, self.config, 'evidence', capture.name, '')
        with stream:
            self.assertEqual(dep.digest(stream.read()), review['sha256'])
        (capture / 'unexpected-link').symlink_to(self.root / 'www/index.html')
        with self.assertRaises(core.Refusal):
            transfer.snapshot(backend, self.config, 'evidence', capture.name, '')

    def test_audit_snapshot_binds_exact_inventory_identity(self):
        from mervlan_tools import audit_library
        source = self.root.parent / 'fixture.zip'
        dep.write_new(source, b'synthetic inventory fixture')
        identity = audit_library.identity(source.parent.stat(), source.stat())
        backend = Mock()
        backend.list_audits.return_value = {'entries': [{'path': str(source), 'directory': str(source.parent),
                                                          'name': source.name, 'identity': identity,
                                                          'deletable': True}]}
        with self.assertRaises(core.Refusal):
            transfer.snapshot(backend, self.config, 'audit', str(source), 'stale')
        snapshot, review = transfer.snapshot(backend, self.config, 'audit', str(source), identity)
        with snapshot:
            self.assertEqual(dep.digest(snapshot.read()), review['sha256'])
        source.write_bytes(b'changed')
        with self.assertRaises(core.Refusal):
            transfer.snapshot(backend, self.config, 'audit', str(source), identity)

    def test_original_file_review_checks_exact_backup_and_displays_paths(self):
        plan = self.workflow.plan('preview', [dep.PREVIEW])
        backup_id = self.workflow.backup(plan, plan['id'])['id']
        review = dep.review_originals(self.config, self.root, backup_id)
        self.assertFalse(review['live_restore'])
        row = review['originals'][0]
        self.assertEqual(row['destination'], dep.PUBLIC)
        self.assertEqual(Path(row['private_copy']).read_bytes(), b'original\n')
        Path(row['private_copy']).write_bytes(b'tampered')
        with self.assertRaises(core.Refusal):
            dep.review_originals(self.config, self.root, backup_id)

    def test_live_backup_replace_and_restore_through_fixture(self):
        destination = dep.CANONICAL + '/www/index.html'
        original = self.router.path(destination).read_bytes()
        plan = self.workflow.plan('selected', ['www/index.html'])

        def disconnected(*args, **kwargs):
            raise OSError('fixture connection lost')

        def request(_script, **kwargs):
            run, entries = generated.call_args.args
            for i, (row, current, expected, _) in enumerate(entries):
                staged = f'{run}/{i}'
                data = self.router.read(staged, self.router.inspect([staged])[staged])
                self.assertTrue(dep.matches(data, expected))
                self.router._replace(row['destination'], current, data, current['mode'])
            return b'verified 0\ncomplete\n'

        with (patch.object(live, 'require_bootstrap'),
              patch.object(live, 'transaction_script', return_value='fixture') as generated,
              patch.object(self.router, '_request', side_effect=request, create=True)):
            applied = live.apply(self.workflow, plan, plan['id'])
            self.assertEqual(applied['status'], 'verified')
            self.assertEqual(self.router.path(destination).read_bytes(), b'candidate\n')
            with self.assertRaises(core.Refusal):
                live.restore_review(self.workflow, applied['backup_id'], ['unreviewed/file'])
            keys = ['www/index.html']
            review = live.restore_review(self.workflow, applied['backup_id'], keys)
            self.assertEqual(review['keys'], keys)
            with self.assertRaises(core.Refusal):
                live.restore(self.workflow, applied['backup_id'], 'stale')
            self.assertEqual(live.restore(self.workflow, applied['backup_id'], review['id'], keys)['status'], 'verified')
            self.assertEqual(self.router.path(destination).read_bytes(), original)
            with patch.object(self.router, '_request', side_effect=disconnected) as lost:
                lost_receipt = live.apply(self.workflow, plan, plan['id'])
            self.assertEqual(lost_receipt['status'], 'outcome-unknown')
            lost.assert_called_once()
            self.assertIn(lost_receipt['id'], [row['id'] for row in dep.list_operations(self.config, self.root)['entries']])

    def test_live_shell_uses_atomic_sibling_and_refuses_stale_or_unqualified_fixture(self):
        if not shutil.which('busybox'):
            self.skipTest('BusyBox shell required')
        fixture = self.root.parent / 'mock'
        scratch = fixture / 'scratch'
        base = fixture / 'mervlan'
        scratch.mkdir(mode=0o700, parents=True)
        fixture.chmod(0o777)
        (base / 'functions').mkdir(parents=True)
        (base / 'settings').mkdir()
        (base / 'www').mkdir()
        target = base / 'www/index.html'
        target.write_bytes(b'old\n')
        target.chmod(0o640)
        settings = base / 'settings/settings.json'
        settings.write_text('{"General":{"IS_NODE":0}}')
        functions = ('test_roots_valid preflight sequential_state_clear acquire_with_wait owner_ok '
                     'prior_transactions_clear admission_runtime_owners scan_processes release '
                     'safe_chain')
        definitions = '\n'.join(f'{name}() {{ return 0; }}' for name in functions.split()) + (
            '\nregular() { [ -f "$1" ] && [ ! -L "$1" ]; }\n'
            'exists() { [ -e "$1" ] || [ -L "$1" ]; }\n'
            'standalone_state_absent() { ! exists "$1"; }\n'
            f'MERV_BASE={base}\nMERV_REPAIR_LEGACY_LOCK_ROOT={fixture}/locks\n')
        bootstrap = base / 'functions/update_mervlan_repair.sh'
        bootstrap.write_text(definitions + 'trap cleanup 0\nexit 99\n')
        library = base / 'settings/lib_json.sh'
        library.write_text('json_validate_file() { return 0; }\n'
                           'json_get_section_value() { if [ "$2" = NODE_ID ]; then echo 2; '
                           'elif grep -q \'"IS_NODE":1\' "$3"; then echo 1; else echo 0; fi; }\n')
        gid = target.stat().st_gid
        before = dep.describe(b'old\n', 0o640, os.getuid(), gid)
        after = dep.describe(b'new\n', 0o644, os.getuid(), gid)
        row = {'destination': dep.CANONICAL + '/www/index.html', 'source': 'www/index.html'}

        logical = fixture / 'www/user/mervlan'
        physical = fixture / 'tmp/var/wwwext/mervlan'
        logical.parent.mkdir(parents=True)
        physical.mkdir(parents=True)
        logical.symlink_to(physical, target_is_directory=True)
        served = physical / 'index.html'
        served.write_bytes(b'old\n')
        served.chmod(0o640)

        def attempt(sequence, selected=row, original=before, replacement=after, payload=b'new\n',
                    node_id=None, extra=()):
            run = '/tmp/mervlan-tools/stage-' + str(sequence) * 32
            staged = scratch / run.rsplit('/', 1)[1]
            staged.mkdir(mode=0o700)
            dep.write_new(staged / '0', payload)
            for index, (_, _, _, data) in enumerate(extra, 1):
                dep.write_new(staged / str(index), data)
            if node_id:
                dep.write_new(staged / str(dep.MAX_FILES), bootstrap.read_bytes())
            script = live.transaction_script(run, [(selected, original, replacement, payload), *extra], node_id)
            script = script.replace(' 0 0 0 '+dep.digest(b''), f' {os.getuid()} {gid} 0 '+dep.digest(b''))
            script = script.replace(' 755 0 0 || exit 1', f' 755 {os.getuid()} {gid} || exit 1')
            script = ('stat() { return 1; }\n' + script.replace('/tmp/mervlan-tools', str(scratch))
                      .replace('/www/user/mervlan', str(logical))
                      .replace('/tmp/var/wwwext/mervlan', str(physical))
                      .replace('-L /tmp ]', f'-L {fixture} ]').replace('-d /tmp ]', f'-d {fixture} ]')
                      .replace('path_metadata /tmp)', f'path_metadata {fixture})')
                      .replace('[ "$3" = 0 ]', f'[ "$3" = {os.getuid()} ]')
                      .replace(dep.CANONICAL, str(base)).replace(' "$uid" = 0 ', f' "$uid" = {os.getuid()} ')
                      .replace(live.REPAIR_SHA, dep.digest(bootstrap.read_bytes()))
                      .replace(live.DEFINITIONS_SHA, dep.digest(definitions.encode()))
                      .replace(live.JSON_SHA, dep.digest(library.read_bytes())))
            result = subprocess.run(['busybox', 'sh'], input=script, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result

        good = attempt(1)
        self.assertEqual(good.stdout.splitlines(), ['verified 0', 'complete'], good.stderr)
        self.assertEqual((target.read_bytes(), target.stat().st_mode & 0o777), (b'new\n', 0o640))
        refused = attempt(2)
        self.assertEqual(refused.stdout.splitlines(), ['refused prepare'], refused.stderr)
        self.assertEqual(target.read_bytes(), b'new\n')
        public = {**row, 'destination': dep.PUBLIC}
        public_original = {**before, 'physical_path': live.PUBLIC_PHYSICAL}
        self.assertEqual(attempt(3, public, public_original).stdout.splitlines(), ['verified 0', 'complete'])
        self.assertEqual(served.read_bytes(), b'new\n')
        public_current = {**public_original, 'sha256': after['sha256']}
        self.assertEqual(attempt(4, public, public_current, before, b'old\n').stdout.splitlines(),
                         ['verified 0', 'complete'])
        self.assertEqual((served.read_bytes(), served.stat().st_mode & 0o777), (b'old\n', 0o640))

        # Exercise the deeply nested driver with real BusyBox checks on MAIN and NODE.
        driver = base / dep.SELFTEST
        driver.parent.mkdir(parents=True)
        driver.write_bytes(b'#!/bin/sh\nexit 1\n')
        driver.chmod(0o755)
        script = b'#!/bin/sh\nexit 0\n'
        driver_entry = ({'destination': dep.mapping(dep.SELFTEST)[1], 'source': dep.SELFTEST},
                        dep.describe(driver.read_bytes(), 0o755, os.getuid(), gid),
                        dep.describe(script, 0o644, os.getuid(), gid), script)
        self.assertEqual(attempt(8, *driver_entry).stdout.splitlines(), ['verified 0', 'complete'])
        self.assertEqual(driver.read_bytes(), script)
        self.assertEqual(stat.S_IMODE(driver.stat().st_mode), 0o755)
        files = ['functions/hw_probe.sh', 'functions/mervlan_trunk.sh', dep.SELFTEST, 'settings/lib_owner_lock.sh']
        candidate = b'#!/bin/sh\nexit 0\n'
        original = b'#!/bin/sh\nexit 1\n'
        node_rows = []
        for source in files:
            dest = dep.CANONICAL + '/' + source
            remote = base / source
            remote.write_bytes(original)
            remote.chmod(0o640)
            node_rows.append(({'destination': dest, 'source': source},
                              dep.describe(original, 0o640, os.getuid(), gid),
                              dep.describe(candidate, 0o644, os.getuid(), gid), candidate))
        new_key = 'functions/new_blank.sh'
        blank = ({'key':new_key, 'source':new_key, 'destination':dep.CANONICAL+'/'+new_key,
                  'mode':0o755, 'create':True}, {'state':'absent'},
                 dep.describe(b'',0o644,os.getuid(),gid), b'')
        self.assertEqual(attempt(0,*blank).stdout.splitlines(), ['verified 0','complete'])
        self.assertEqual((base/new_key).read_bytes(), b'')
        self.assertEqual((base/new_key).stat().st_mode & 0o777, 0o755)
        (base/new_key).unlink()
        settings.write_text('{"General":{"IS_NODE":1,"NODE_ID":2}}')
        self.assertEqual(attempt(9,*blank,node_id='2').stdout.splitlines(), ['verified 0','complete'])
        self.assertEqual((base/new_key).read_bytes(), b'')
        self.assertEqual(attempt(5, *node_rows[0], node_id='1').stdout.splitlines(), ['refused admission'])
        staged_sync = fixture / 'mervlan_backups/.mervlan.new.fixture'
        staged_sync.mkdir(parents=True)
        self.assertEqual(attempt(6, *node_rows[0], node_id='2').stdout.splitlines(), ['refused admission'])
        staged_sync.rmdir()
        self.assertEqual(attempt(7, *node_rows[0], node_id='2', extra=node_rows[1:]).stdout.splitlines(),
                         ['verified 0', 'verified 1', 'verified 2', 'verified 3', 'complete'])
        self.assertEqual([(base / source).read_bytes() for source in files], [candidate] * len(files))

    def test_contract_mismatch_blocks_new_plans(self):
        (self.root / dep.CONTRACT_PATH).write_bytes(b'format=3\n')
        with self.assertRaisesRegex(core.Refusal, 'manifest'):
            self.workflow.plan('preview', [dep.PREVIEW])
        self.assertEqual(self.workflow.compare([dep.PREVIEW])['rows'][0]['status'], 'changed')

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'optional PySide6 unavailable')
    def test_offscreen_window_uses_backend_and_gates_unreviewed_stage(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from mervlan_tools.desktop import LocalDesktop
        from mervlan_tools.gui import Window

        app = QApplication.instance() or QApplication([])
        settings = self.root.parent / 'settings' / 'config.json'
        with patch.dict(os.environ, {'MERVLAN_TOOLS_CONFIG': str(settings)}):
            backend = LocalBackend(str(self.root))
            with patch.object(backend, '_deployment', return_value=self.workflow) as adapter:
                window = Window(backend=backend, desktop=LocalDesktop())
                try:
                    def wait_worker():
                        deadline = time.monotonic() + 10
                        while window.worker and time.monotonic() < deadline:
                            app.processEvents()
                            time.sleep(.01)
                        self.assertIsNone(window.worker)

                    wait_worker()
                    window.show_router_targets({'targets': [self.router.target]})
                    self.add_selftest()
                    window.compare_deployment()
                    wait_worker()
                    adapter.assert_called_once()
                    self.assertGreater(window.deploy_tree.topLevelItemCount(), 1)
                    self.assertFalse(window.deploy_controls['deployment.plan'].isEnabled())
                    window.check_deployment_differences()
                    self.assertTrue(window.deploy_controls['deployment.plan'].isEnabled())
                    self.assertFalse(window.deploy_controls['deployment.stage'].isEnabled())
                    window.deploy_filter.setText('selftest')
                    visible = [item for item in window.deployment_rows() if not item.isHidden()]
                    self.assertEqual([item.text(0) for item in visible], ['mervlan_selftest.sh'])
                    self.assertIn(dep.SELFTEST, window.checked_deployment_keys())
                    window.deploy_filter.setText('public')
                    visible = [item for item in window.deployment_rows() if not item.isHidden()]
                    self.assertEqual(len(visible), 1)
                finally:
                    if window.worker:
                        window.worker.wait()
                        app.processEvents()
                    window.close()
                    app.processEvents()

    def test_transport_loss_during_stage_readback_is_unknown(self):
        plan = self.workflow.plan('preview', [dep.PREVIEW])
        backup = self.workflow.backup(plan, plan['id'])
        inspect = self.router.inspect

        def lost_on_scratch(paths):
            if paths[0].startswith('/tmp/mervlan-tools/'):
                return {paths[0]: {'state': 'unknown'}}
            return inspect(paths)

        with patch.object(self.router, 'inspect', side_effect=lost_on_scratch):
            staged = self.workflow.stage(plan, plan['id'], backup['id'])
        self.assertEqual(staged['status'], 'unknown')
        self.assertEqual(staged['files'], [])
        self.assertEqual(self.router.path(dep.PUBLIC).read_bytes(), b'original\n')
