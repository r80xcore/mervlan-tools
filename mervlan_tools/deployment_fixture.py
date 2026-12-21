"""Disposable activation and restoration qualification; no live entry point."""
import os
from pathlib import Path
import tempfile

from . import core, deployment


class FixtureRouter:
    def __init__(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='mervlan-fixture-router-')
        self.root = Path(self.temporary.name)
        self.target = {'role': 'MAIN', 'host': 'fixture.invalid', 'port': 22,
                       'user': 'fixture', 'fingerprint': 'SHA256:fixture'}
        self.owner = os.getuid()
        self.admitted = True

    def close(self):
        self.temporary.cleanup()

    def path(self, destination):
        # Only contract paths plus tool-issued scratch identifiers ever map
        # into the private disposable target.
        from .deployment_transport import valid_run
        normalized = Path(destination)
        if str(normalized) != destination or '..' in normalized.parts:
            raise core.Refusal('Invalid fixture target.')
        run, _, index = destination.rpartition('/')
        if not (destination in (deployment.mapping(key)[1] for key in (*deployment.MODES, deployment.PREVIEW))
                or valid_run(destination) or (index.isdecimal() and valid_run(run))):
            raise core.Refusal('Destination is outside the fixture contract.')
        return self.root / destination.lstrip('/')

    def inspect(self, destinations, include_versions=False):
        states = {}
        for destination in destinations:
            path = self.path(destination)
            try:
                states[destination] = deployment.regular(self.root, str(path.relative_to(self.root)))[0]
            except FileNotFoundError:
                states[destination] = {'state': 'absent'}
            except (OSError, core.Refusal):
                states[destination] = {'state': 'protected'}
        return states

    def read(self, destination, expected):
        path = self.path(destination)
        meta, data = deployment.regular(self.root, str(path.relative_to(self.root)))
        if meta != expected:
            raise core.Refusal('Fixture file identity changed.')
        return data

    def start_stage(self, run, size):
        self.path(run).mkdir(mode=0o700, parents=True, exist_ok=False)
        return run

    def stage_file(self, run, index, data):
        path = f'{run}/{index}'
        deployment.write_new(self.path(path), data)
        return path

    def _replace(self, destination, expected, data, mode):
        if self.inspect([destination])[destination] != expected:
            raise core.Refusal('Fixture destination changed before replacement.')
        path = self.path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix='.fixture-activate-', dir=path.parent)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fchmod(stream.fileno(), mode)
                os.fsync(stream.fileno())
            if expected['state'] == 'absent':
                os.link(name, path)
            else:
                os.replace(name, path)
        finally:
            if os.path.exists(name):
                os.unlink(name)
        actual = self.inspect([destination])[destination]
        if (actual.get('mode') != mode or not deployment.matches(self.read(destination, actual),
                                                                 {'size': len(data), 'sha256': deployment.digest(data)})):
            raise core.Refusal('Fixture replacement verification failed.')

    def apply(self, operation, plan, reviewed, stage_id):
        if not self.admitted or operation.router is not self or operation.root.is_relative_to(self.root):
            raise core.Refusal('Fixture maintenance admission unavailable.')
        # Only an isolated one-file preview can exercise this fixture runner.
        # Cohort and full modes require the actual MerVLAN maintenance contract.
        if plan.get('mode') != 'preview':
            raise core.Refusal('Fixture activation only supports the preview contract.')
        operation.revalidate(plan, reviewed)
        folder = deployment.storage(operation.config, operation.root)
        staged = deployment.receipt(folder, stage_id, plan)
        if staged.get('status') != 'staged' or len(staged.get('files', [])) != 1:
            raise core.Refusal('A verified stage receipt is required.')
        operation.verify_backup(plan, staged['backup_id'])
        row = plan['rows'][0]
        dest = row['destination']
        scratch = staged['files'][0]['path']
        data = self.read(scratch, self.inspect([scratch])[scratch])
        if not deployment.matches(data, row['local']):
            raise core.Refusal('Staged fixture file changed.')
        self._replace(dest, row['remote'], data, row['mode'])
        return {'status': 'fixture-applied', 'stage_id': stage_id}

    def restore(self, operation, plan, backup_id, reviewed_restore):
        if not self.admitted or operation.router is not self or plan.get('mode') != 'preview':
            raise core.Refusal('Fixture restoration admission unavailable.')
        row = plan['rows'][0]
        original = row['remote']
        if original['state'] != 'file':
            raise core.Refusal('Confirmed absence requires an independently reviewed removal policy.')
        if plan['target'] != self.target:
            raise core.Refusal('Restore target is different from the backup.')
        path = operation.verify_backup(plan, backup_id)
        checkout = core.repo_info(operation.root)
        if checkout != plan['checkout']:
            raise core.Refusal('Restore checkout identity changed.')
        destination = row['destination']
        current = self.inspect([destination])[destination]
        review = {'target': self.target, 'backup_id': backup_id, 'plan_id': plan['id'],
                  'destination': destination, 'current': current, 'original': original}
        review['id'] = deployment.digest(deployment.encode(review))
        if reviewed_restore is None:
            return review
        if review != reviewed_restore or current['state'] != 'file':
            raise core.Refusal('Exact current restore review is required.')
        fresh = Path(tempfile.mkdtemp(prefix='restore-', dir=path.parent))
        data = deployment.regular(path, 'original-0')[1]
        if not deployment.matches(data, original):
            raise core.Refusal('Original backup changed after verification.')
        operation._capture(fresh, 'before-restore', self.read(destination, current), current)
        operation._capture(fresh, 'restore-candidate', data, original)
        deployment.write_new(fresh / 'intent.json', deployment.encode(review))
        self._replace(destination, current, data, original['mode'])
        result = {'id': fresh.name, 'plan_id': plan['id'], 'review': review, 'status': 'fixture-restored'}
        deployment.write_new(fresh / 'receipt.json', deployment.encode(result))
        return result
