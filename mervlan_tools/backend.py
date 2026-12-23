"""Local operational adapter for the desktop, independent of Qt.

Paths crossing this boundary are strings belonging to the operational host.
This is an in-process interface, not a network protocol or permission boundary.
The CLI continues to call the same core; no remote transport is enabled.
"""
import os
import stat
from pathlib import Path

from . import core


class LocalBackend:
    """Preserve v0.002 semantics; bind invocation overrides once per window."""

    def __init__(self, repo=None, profile=None):
        self.repo = repo
        self.profile = profile

    def load_config(self):
        return core.load_config()

    def save_config(self, config):
        return core.save_config(config)

    def configuration_paths(self):
        return {'config_path': str(core.config_path()), 'default_data': str(core.default_data())}

    def inspect_workspace(self, config):
        from .workspace_inspection import inspect
        return inspect(*self._replacement_context(config))

    def test_catalog(self, config):
        from .focused_tests import catalog
        return catalog(core.resolve_repo(config, self.repo))

    def restart_group(self, config, plan, acknowledged, progress=None):
        from .restart_phase import run_group
        return run_group(self, config, plan, acknowledged, progress)

    def restart_test(self, config, review, acknowledged, progress=None):
        from .restart_phase import execute
        return execute(self, config, review, acknowledged, progress)

    def run_suite(self, config, review, acknowledged, progress=None):
        from .suite_runner import run
        return run(self, config, review, acknowledged, progress)

    def run_test(self, config, review, acknowledged):
        from .focused_tests import run
        return run(self, config, review, acknowledged)

    def read_evidence(self, config, selection):
        from .evidence_view import read_capture
        return read_capture(self, config, selection)

    def checkouts(self, config, roots):
        from .checkout_catalog import discover
        if self.repo or os.environ.get('MERVLAN_PROJECT_ROOT'):
            raise core.Refusal('Remove the repository launch override to switch checkouts.')
        return discover(roots, config, self.profile)

    def workspace(self, config):
        context = core.context(config, self.repo, self.profile, include_hosts=True)
        location = config['archive_location']
        if location == 'repository':
            destination = context.get('repo', 'Select a repository first') + ' (original ZIP filenames)'
        elif location == 'custom':
            destination = config['archive_dir']
        else:
            destination = str(Path(context['data_path']) / 'archives')
        from .checkout_compatibility import snapshot
        # Presentation hints are separate from the existing diagnostic JSON.
        return {
            'context': context,
            'compatibility': snapshot(self,config) if context.get('repo_status')=='ready' else None,
            'profile_available': bool(context.get('profile_path') and Path(context['profile_path']).is_file()),
            'repo_override': bool(self.repo or os.environ.get('MERVLAN_PROJECT_ROOT')),
            'overrides_active': bool(self.repo or self.profile or os.environ.get('MERVLAN_PROJECT_ROOT') or os.environ.get('MERVLAN_SSH_PROFILE')),
            'archive_destination': destination,
        }

    def profile_view(self, config):
        return core.profile_view(config, self.repo, self.profile)

    def edit_profile(self, config, changes, expected_sha256):
        return core.edit_profile(config, changes, expected_sha256, self.repo, self.profile)

    def template_locations(self, repo):
        suggested = core.config_path().parent / 'mervlan_ssh_credentials.md'
        alternative = Path(repo) / core.PROFILE_REL if repo and (Path(repo) / 'dev-tools').is_dir() else Path.home() / suggested.name
        return {'suggested': str(suggested), 'alternative': str(alternative)}

    def create_profile_template(self, destination=None):
        return core.create_profile_template(destination)

    def browse_start(self, current=''):
        return current or str(Path.home())

    def key_creation_start(self):
        home = Path.home()
        return str((home / '.ssh' if (home / '.ssh').is_dir() else home) / 'mervlan_ed25519')

    def generate_key(self, destination, acknowledged=False):
        return core.generate_key(destination, acknowledged)

    def public_key(self, key):
        return core.public_key(key)

    def router_identity_guide(self, config, key=None):
        from . import router_identity
        return router_identity.inspect(key) if key else router_identity.configured(config, self.repo, self.profile)

    def create_router_identity(self, config):
        from . import router_identity
        return router_identity.create_managed(config)

    def list_router_identities(self):
        from . import router_identity
        return router_identity.list_managed()

    def review_router_retirement(self, config, key):
        from .router_identity import review_retirement
        return review_retirement(config, key, self.repo, self.profile)

    def retire_router_identity(self, config, review):
        from .router_identity import retire_managed
        return retire_managed(config, review, self.repo, self.profile)

    def save_remote_config(self, config):
        # Paths are Ubuntu paths, not client paths. No arbitrary file writes:
        # only the standard config file can be replaced.
        if not isinstance(config, dict) or set(config) != set(core.DEFAULTS):
            raise core.Refusal('Expected all supported configuration fields.')
        for key, value in config.items():
            if not isinstance(value, str) or len(value) > 4096 or any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value):
                raise core.Refusal('Invalid configuration field: ' + key)
            if key in ('repo', 'profile', 'key', 'data', 'archive_dir') and value and (not value.startswith('/') or value.startswith('//')):
                raise core.Refusal('Enter an absolute Ubuntu path for ' + key + '.')
        validated = core.validate_settings(config)
        if validated['key'] and validated['key'] != self.load_config()['key']:
            from . import router_identity
            # Validate selection on the host without transmitting private bytes.
            try:
                router_identity.inspect(validated['key'])
            except (OSError, ValueError) as exc:
                raise core.Refusal('Selected Ubuntu identity could not be inspected: ' + str(exc)) from exc
        return self.save_config(validated)

    def _router_settings(self, config):
        from .router_transport import effective
        return effective(config, self.repo, self.profile)

    def router_targets(self, config):
        from . import router_transport as transport
        settings = self._router_settings(config)
        targets = [transport.endpoint(settings, role) for role in settings['hosts']]
        rows = []
        for target in targets:
            saved = transport.read_pin(target)
            trusted = [] if saved else transport.known_hosts_pins(target)
            rows.append({**target, 'fingerprint': (saved or {}).get('fingerprint'),
                         'known_hosts': [pin['fingerprint'] for pin in trusted]})
        return {'targets': rows}

    def discover_router(self, config, role):
        from .router_transport import discover
        return discover(self._router_settings(config), role)

    def read_router_log(self, config, role, log):
        from .router_actions import read_log
        return read_log(self._router_settings(config), role, log)

    def run_router_action(self, config, action, target, acknowledged):
        from .router_actions import run_action
        return run_action(self._router_settings(config), action, target, acknowledged)

    def read_router_action(self, config, action, token):
        from .router_actions import read_action
        return read_action(self._router_settings(config), action, token)

    def pin_router(self, config, role, endpoint, fingerprint):
        from .router_transport import enroll
        return enroll(self._router_settings(config), role, endpoint, fingerprint)

    def import_router_pin(self, config, role, endpoint, fingerprint):
        from .router_transport import enroll
        return enroll(self._router_settings(config), role, endpoint, fingerprint, existing_only=True)

    def probe_router(self, config, role):
        from .router_transport import probe
        return probe(self._router_settings(config), role)

    def _diagnostic_repo(self, config):
        if self.repo or config['repo'] or os.environ.get('MERVLAN_PROJECT_ROOT') or core.discover_repo():
            return core.resolve_repo(config, self.repo)
        return None

    def collect_router(self, config, roles, mode, name, acknowledged, progress=None):
        from .diagnostics import collect
        return collect(config, self._router_settings(config), roles, mode, name,
                       acknowledged, self._diagnostic_repo(config), progress)

    def reboot_plan(self, case):
        from .diagnostics import reboot_plan
        return reboot_plan(case)

    def list_evidence(self, config):
        from .diagnostics import inventory
        return inventory(config, self._diagnostic_repo(config))

    def list_local_router_backups(self, config):
        from .router_backups import list_local
        return list_local(config, self._diagnostic_repo(config))

    def list_remote_router_backups(self, config):
        from .router_backups import list_remote
        return list_remote(self._router_settings(config))

    def pull_router_backup(self, config, name):
        from .router_backups import pull_backup
        return pull_backup(config, self._router_settings(config), name, self._diagnostic_repo(config))

    def push_router_backup(self, config, name, acknowledged):
        from .router_backups import push_backup
        return push_backup(config, self._router_settings(config), name, acknowledged, self._diagnostic_repo(config))

    def delete_local_router_backup(self, config, name, expected_identity, acknowledged):
        from .router_backups import delete_local
        return delete_local(config, name, expected_identity, acknowledged, self._diagnostic_repo(config))

    def _private_profile(self, config, reviewed=None, active=True):
        target = core.config_path().parent / 'mervlan_ssh_credentials.md'
        if active:
            path, _ = core.resolve_profile(config, self._diagnostic_repo(config), self.profile)
            if path != target or (reviewed is not None and reviewed != str(target)):
                raise core.Refusal('Remote profile editing requires the effective toolkit-private profile.')
        if target.parent.is_symlink() or target.resolve() != target:
            raise core.Refusal('Toolkit-private profile cannot use symlink paths.')
        root = self._diagnostic_repo(config)
        if root and target.is_relative_to(root):
            raise core.Refusal('Toolkit-private profile must be outside the checkout.')
        return target

    def private_profile_location(self, config):
        return {'path': str(self._private_profile(config, active=False))}

    def create_private_profile(self, config, destination):
        target = self._private_profile(config, active=False)
        if str(target) != destination:
            raise core.Refusal('Review the exact toolkit-private profile destination.')
        return core.create_profile_template()

    def inspect_private_profile(self, config):
        target = self._private_profile(config)
        s = target.lstat()
        if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_uid != os.getuid() or s.st_mode & 0o077:
            raise core.Refusal('Remote profile review requires a private owned regular file.')
        view = core.profile_view(config, self.repo, str(target))
        identity = core.profile_identity(s)
        if core.profile_identity(target.lstat()) != identity:
            raise core.Refusal('Profile identity changed during review.')
        return {**view, 'identity': identity}

    def edit_private_profile(self, config, destination, changes, sha256, identity):
        target = self._private_profile(config, destination)
        self.inspect_private_profile(config)
        return core.edit_profile(config, changes, sha256, self.repo, str(target), identity)

    def archive_preview(self, config, mode, privacy, last_directory=''):
        root = core.resolve_repo(config, self.repo)
        suggested = core.archive_output(config, root, mode)
        exclusions = core.audit_exclusions(config, root, self.profile, privacy) if mode != 'backup' else ()
        start = (Path(last_directory) / suggested.name if last_directory and Path(last_directory).is_dir()
                 else suggested if suggested.parent.exists() else Path.home() / suggested.name)
        return {'source': str(root), 'destination': str(suggested), 'save_as_start': str(start),
                'exclusions': list(exclusions),
                'warning': core.PRIVATE_WARNING if privacy == 'private' else core.REVIEW_WARNING}

    def archive_exists(self, filename):
        # This is the existing UI preflight, not the writer's overwrite guard.
        return Path(filename).exists()

    def archive(self, config, mode, output, acknowledged=False, force=False, privacy='private', progress=None):
        return core.archive(config, mode, self.repo, output, acknowledged, force, self.profile, privacy, progress)

    def verify_light(self, config, filename, privacy='private'):
        return core.verify_light(config, filename, self.repo, self.profile, privacy)

    def archive_parent(self, filename):
        return str(Path(filename).parent)

    def verification_start(self, filename=None):
        return self.archive_parent(filename) if filename else str(Path.home())

    def list_audits(self, config, extra_directory=None):
        from .audit_library import list_audits
        return list_audits(config, self.repo, self.profile, extra_directory)

    def delete_audits(self, config, selections, acknowledged=False):
        from .audit_library import delete_audits
        return delete_audits(config, selections, acknowledged, self.repo, self.profile)

    def preview_docs(self, config, branch):
        from .release_docs import prepare
        review, _ = prepare(core.resolve_repo(config, self.repo), branch)
        return review

    def apply_docs_fixture(self, config, branch, reviewed):
        from .release_docs import apply_fixture
        return apply_fixture(config, core.resolve_repo(config, self.repo), branch, reviewed)

    def _replacement_context(self, config):
        root = core.resolve_repo(config, self.repo)
        profiles, keys = core.known_private_paths(config, root, self.profile)
        protected = {p.resolve() for p in profiles | keys | {k.with_name(k.name + '.pub') for k in keys}}
        return root, protected

    def replacement_inventory(self, config):
        from .replacement_rehearsal import local_only
        root, protected = self._replacement_context(config)
        return local_only(config, root, protected)

    def _replacement_roles(self, config, include_nodes):
        if not include_nodes:
            return ['MAIN']
        settings = self._router_settings(config)
        return ['MAIN', *(role for role in settings['hosts'] if role != 'MAIN')]

    def review_replacement(self, config, keys, include_nodes, *, restore_originals=False):
        from .replacement_rehearsal import review
        root, protected = self._replacement_context(config)
        return review(config, root, keys, self._replacement_roles(config, include_nodes), protected,
                      restore_originals=restore_originals)

    def rehearse_replacement(self, config, keys, include_nodes, reviewed, progress, *, restore_originals=False):
        from .replacement_rehearsal import run
        root, protected = self._replacement_context(config)
        return run(config, root, keys, self._replacement_roles(config, include_nodes), reviewed, protected,
                   progress, restore_originals=restore_originals)

    def _deployment(self, config, role):
        from .deployment import Deployment
        from .deployment_transport import RouterFiles
        root, protected = self._replacement_context(config)
        return Deployment(config, root, RouterFiles(self._router_settings(config), role), protected)

    def compare_deployment(self, config, role):
        return self._live_operation(config, role).compare(include_versions=True)

    def review_router_settings(self, config, migrate=False):
        from .router_settings import review
        return review(self._deployment(config, 'MAIN'), migrate)

    def save_router_settings(self, config, review, changes, disable_auto_sync):
        from .router_settings import save
        return save(self._deployment(config, 'MAIN'), review, changes, disable_auto_sync)

    def diff_deployment(self, config, role, key):
        from . import deployment
        if key == deployment.SETTINGS:
            import json
            row = self._live_operation(config, role).compare([key])['rows'][0]
            return {'diff': '--- MAIN settings\n+++ Merged settings\n' +
                    json.dumps(row['migration'], indent=2), 'truncated': False}
        return self._deployment(config, role).diff(key)

    def plan_deployment(self, config, role, mode, keys):
        return self._deployment(config, role).plan(mode, keys)

    def backup_deployment(self, config, role, plan, reviewed):
        return self._deployment(config, role).backup(plan, reviewed)

    def stage_deployment(self, config, role, plan, reviewed, backup):
        return self._deployment(config, role).stage(plan, reviewed, backup)

    def list_deployment_operations(self, config):
        from .deployment import list_operations
        return list_operations(config, core.resolve_repo(config, self.repo))

    def review_deployment_originals(self, config, backup_id):
        from .deployment import review_originals
        return review_originals(config, core.resolve_repo(config, self.repo), backup_id)

    def list_checkout_candidates(self, config):
        from .deployment import MODES, Deployment
        root, protected = self._replacement_context(config)
        files, _ = core.git(root, 'ls-files', '-z', '--', *MODES)
        tracked = set(files.split('\0'))
        operation = Deployment(config, root, None, protected)
        return [key for key in sorted(MODES)
                if operation._local(key, tracked)['state'] == 'file']

    def _live_operation(self, config, role, alternate=None):
        from . import deployment
        operation = self._deployment(config, role)
        operation.live = True
        if alternate is not None:
            if not isinstance(alternate, dict):
                raise core.Refusal('Invalid alternate file.')
            kind = alternate.get('kind')
            value = alternate.get('value')
            if kind == 'checkout' and isinstance(value, str) and value in self.list_checkout_candidates(config):
                data = deployment.regular(operation.root, value)[1]
            elif kind == 'local':
                data = deployment.read_chosen_candidate(value)
                kind, value = 'provided', deployment.digest(data)
            elif kind == 'provided' and isinstance(alternate.get('data'), bytes):
                data = alternate['data']
                if deployment.digest(data) != value:
                    raise core.Refusal('Alternate file identity changed.')
            else:
                raise core.Refusal('Choose a bounded checkout or client file.')
            deployment.inspect_candidate_bytes(data)
            operation.alternate = {'kind': kind, 'value': value, 'data': data}
        return operation

    def review_live_replacement(self, config, keys, *, role='MAIN', alternate=None):
        from . import deployment, live_replacement
        operation = self._live_operation(config, role, alternate)
        live_replacement.require_bootstrap(operation)
        mode = 'preview' if keys == [deployment.PREVIEW] else 'selected'
        plan = operation.plan(mode, keys)
        live_replacement.verify_rows(plan['rows'], role=role)
        return plan

    def replace_live_files(self, config, plan, reviewed, *, role='MAIN', alternate=None):
        from .live_replacement import apply
        return apply(self._live_operation(config, role, alternate), plan, reviewed)

    def review_live_restore(self, config, backup_id, keys=None, *, role='MAIN'):
        from .live_replacement import restore_review
        return restore_review(self._live_operation(config, role), backup_id, keys)

    def restore_live_files(self, config, backup_id, reviewed, keys=None, *, role='MAIN'):
        from .live_replacement import restore
        return restore(self._live_operation(config, role), backup_id, reviewed, keys)
