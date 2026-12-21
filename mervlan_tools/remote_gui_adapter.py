"""Translate the narrow remote protocol to the shared desktop's supported actions.

No local repository discovery, filesystem browsing, or router key operations.
The session is opened by a worker before constructing the window.
"""
import base64
import posixpath
from . import core,app_log
import re
from .remote_client import RemoteBackend, ClientError, OutcomeUnknown, enrollment_command

# Run only by the maintainer on a separately trusted Ubuntu console. The scan
# performed on the client is deliberately NOT a source of trusted fingerprints.
FINGERPRINT_COMMAND = ('for f in /etc/ssh/ssh_host_*_key.pub; do '
                       '[ -r "$f" ] && ssh-keygen -lf "$f"; done')


def setup_command(key):
    return enrollment_command(key)['command'] + ' && ' + FINGERPRINT_COMMAND


class RemoteGuiBackend:
    remote_mode = True

    def __init__(self, session, settings, workspace):
        self.session = session
        self.profile = session.profile.copy()
        self.settings = settings
        self.initial_workspace = workspace
        self.inventory = {}
        self.closed = False
        self.capabilities = frozenset(session.capabilities['operations'])
        self.host_label = (f"{self.profile['name']} — {self.profile['user']}@"
                           f"{self.profile['host']}:{self.profile['port']}")

    @classmethod
    def connect(cls, profile, root=None):
        session = RemoteBackend(profile, root=root)
        try:
            session.connect()
            settings = session.load_config()
            workspace = session.workspace()
            # Fail before handing the session to Qt if the response is incomplete.
            if set(settings['configuration']) != set(core.DEFAULTS):
                raise core.Refusal('Unsupported server configuration schema.')
            if not all(isinstance(v, str) for v in settings['configuration'].values()):
                raise core.Refusal('Invalid server configuration values.')
            if not all(isinstance(settings[k], str) for k in ('config_path','default_data')):
                raise core.Refusal('Invalid server configuration paths.')
            if not isinstance(workspace['context'], dict):
                raise core.Refusal('Invalid server workspace.')
            return cls(session, settings, workspace)
        except BaseException as exc:
            diagnostics = session.diagnostics()
            try: session.close()
            except Exception: pass
            if diagnostics and isinstance(exc, Exception):
                raise ClientError(str(exc) + '\n\nSSH diagnostics:\n' + diagnostics) from exc
            raise

    def connected(self):
        return not self.closed and self.session.state == 'connected'

    def supports(self, operation):
        return self.connected() and operation in self.capabilities

    def log_info(self,hours):
        result=self.session._operation('logging.read',{'hours':hours})
        rows=result.get('events')
        level=result.get('level')
        sid=result.get('session')
        if (type(level) is not int or not 0<=level<=3 or not isinstance(rows,list)
                or len(rows)>1000 or type(result.get('limited')) is not bool
                or not isinstance(sid,str) or not re.fullmatch('[a-f0-9]{16}',sid)):
            raise ClientError('Invalid Ubuntu logging response.')
        clean=[app_log.sanitize(row) for row in rows if isinstance(row,dict)]
        events=[row for row in clean if row]
        return dict(level=level,session=sid,events=events,storage_warning=result.get('storage_warning') is True,limited=result['limited'] or len(events)!=len(rows))

    def set_log_level(self,n):
        result=self.session._operation('logging.set',{'level':n})
        if type(result.get('level')) is not int or result['level']!=n:
            raise ClientError('Host did not confirm logging preference.')
        return dict(level=n)

    def load_config(self):
        return self.settings['configuration'].copy()

    def configuration_paths(self):
        return {k:self.settings[k] for k in ('config_path','default_data')}

    def inspect_workspace(self, config):
        return self._scoped_request('workspace.inspect')

    def test_catalog(self, config):
        return self._scoped_request('tests.list')

    def restart_group(self, config, plan, acknowledged, progress=None):
        if not self.supports('router.restart-group'):
            raise core.Refusal('Enable device restarts on a v0.021 host.')
        return self.session._request('router.restart-group', dict(plan=plan, acknowledged=acknowledged),
                                     progress=progress, timeout=1200*len(plan['targets']))

    def restart_test(self, config, review, acknowledged, progress=None):
        if not self.supports('tests.restart'):
            raise core.Refusal('Enable test restarts and evidence collection on a v0.021 host.')
        return self.session._request('tests.restart', dict(review=review, acknowledged=acknowledged),
                                     progress=progress, timeout=1100)

    def run_suite(self, config, review, acknowledged, progress=None):
        from .suite_runner import TIMEOUT
        if not self.supports('tests.suite'):
            raise core.Refusal('Enable tests on a v0.021 host.')
        return self.session._request('tests.suite', dict(review=review, acknowledged=acknowledged),
                                     progress=progress, timeout=TIMEOUT+90)

    def run_test(self, config, review, acknowledged):
        return self._scoped_request('tests.run', review=review, acknowledged=acknowledged)

    def read_evidence(self, config, selection):
        from .evidence_view import read_capture
        return read_capture(self, config, selection)

    def checkouts(self, config, roots):
        return self.session.checkouts(roots)

    def workspace(self, config):
        # The GUI never supplies a repository override to the server.
        if self.initial_workspace is not None:
            result = self.initial_workspace
            self.initial_workspace = None
            return result
        return self.session.workspace()

    def list_audits(self, config, extra_directory=None):
        if extra_directory:
            raise core.Refusal('Remote browsing outside server inventory is unavailable.')
        result = self.session.list_audits()
        self.inventory = {row['path']: dict(row) for row in result['entries']}
        # The client must not enable deletion even on a malformed future response.
        return {**result, 'entries': [{**r,'deletable':False,
                                      'reason':'Remote deletion is disabled.'}
                                     for r in result['entries']]}

    def verify_light(self, config, filename, privacy):
        row = self.inventory.get(filename)
        if not row or row['mode'] != 'light' or row['privacy'] not in ('unknown',privacy):
            raise core.Refusal('Select a reviewed Light audit from the server inventory.')
        return self.session.verify_light(filename,row['identity'],privacy)

    def create_reviewed(self, mode, privacy, repo, head, progress):
        if not self.supports('archive.create') or mode not in ('light','full'):
            raise core.Refusal('Archive creation is disabled for this session.')
        try:
            return self.session.create_audit(mode,privacy,repo,head,True,progress)
        except OutcomeUnknown as exc:
            raise OutcomeUnknown('OUTCOME UNKNOWN — Do not retry automatically. '
                                 'Reconnect and inspect the server inventory. '+str(exc)) from exc

    def router_identity_guide(self, config, key=None):
        if key or not self.supports('router.identity-guide'):
            raise core.Refusal('Only the configured Ubuntu router identity is available; upgrade the host if needed.')
        return self.session.router_identity_guide()

    def save_config(self, config):
        if not self.supports('config.save'):
            raise core.Refusal('Host configuration writes are disabled.')
        try:
            settings = self.session.save_config(config)
            if (not isinstance(settings.get('configuration'),dict) or set(settings['configuration']) != set(core.DEFAULTS)
                    or not all(isinstance(v,str) for v in settings['configuration'].values())
                    or not all(isinstance(settings.get(k),str) for k in ('config_path','default_data'))):
                try: self.close()
                except Exception: pass
                raise OutcomeUnknown('Invalid saved configuration response.')
            self.settings = settings
            self.initial_workspace = None
            self.inventory = {}
            return self.load_config()
        except OutcomeUnknown as exc:
            raise OutcomeUnknown('OUTCOME UNKNOWN — Do not retry automatically. Reconnect and inspect host settings. '+str(exc)) from exc

    def list_router_identities(self):
        if not self.supports('router.identity-list'):
            raise core.Refusal('Host router key selection is disabled.')
        return self.session.list_router_identities()

    def create_router_identity(self):
        if not self.supports('router.identity-create'):
            raise core.Refusal('Host router key generation is disabled.')
        try:
            return self.session.create_router_identity()
        except OutcomeUnknown as exc:
            raise OutcomeUnknown('OUTCOME UNKNOWN — Do not retry automatically. Reconnect and inspect host router-identities. '+str(exc)) from exc

    def review_router_retirement(self, config, key): return self.session.review_router_retirement(key)
    def retire_router_identity(self, config, review): return self.session.retire_router_identity(review)
    def router_targets(self, config): return self.session.router_targets()
    def discover_router(self, config, role): return self.session.discover_router(role)
    def probe_router(self, config, role): return self.session.probe_router(role)
    def pin_router(self, config, role, endpoint, fingerprint):
        return self.session.pin_router(role, endpoint, fingerprint)
    def import_router_pin(self, config, role, endpoint, fingerprint):
        return self.session.import_router_pin(role, endpoint, fingerprint)
    def collect_router(self, config, roles, mode, name, acknowledged, progress=None):
        return self.session.collect_router(roles, mode, name, acknowledged, progress)
    def list_evidence(self, config): return self.session.list_evidence()
    def private_profile_location(self, config): return self.session.private_profile_location()
    def inspect_private_profile(self, config): return self.session.inspect_private_profile()
    def create_private_profile(self, config, destination): return self.session.create_private_profile(destination)
    def edit_private_profile(self, config, destination, changes, sha256, identity):
        return self.session.edit_private_profile(destination, changes, sha256, identity)
    def archive_parent(self, filename):
        return posixpath.dirname(filename)

    def close(self):
        try: self.session.close()
        finally: self.closed = True

    def _scoped_request(self, op, **params):
        if not self.supports(op):
            raise core.Refusal('Operation unavailable in this Ubuntu session.')
        return self.session._request(op, params)

    def preview_docs(self, config, branch):
        return self._scoped_request('docs.preview', branch=branch)

    def read_router_log(self, config, role, log):
        return self._scoped_request('router.logs', role=role, log=log)

    def read_router_action(self, config, action, token):
        return self._scoped_request('router.action-status', action=action, token=token)

    def run_router_action(self, config, action, target, acknowledged):
        return self._scoped_request('router.action', action=action, target=target, acknowledged=acknowledged)

    def review_router_settings(self, config, migrate=False):
        return self._scoped_request('router.settings-review', migrate=migrate)

    def save_router_settings(self, config, review, changes, disable_auto_sync):
        return self._scoped_request('router.settings-save', review=review, changes=changes,
                                    disable_auto_sync=disable_auto_sync)

    def list_local_router_backups(self, config):
        return self._scoped_request('router.backups-local')

    def list_remote_router_backups(self, config):
        return self._scoped_request('router.backups-remote')

    def pull_router_backup(self, config, name):
        return self._scoped_request('router.backup-pull', name=name)

    def push_router_backup(self, config, name, acknowledged):
        return self._scoped_request('router.backup-push', name=name, acknowledged=acknowledged)

    def delete_local_router_backup(self, config, name, expected_identity, acknowledged):
        return self._scoped_request('router.backup-delete', name=name,
                                    identity=expected_identity, acknowledged=acknowledged)

    def list_checkout_candidates(self, config):
        result = self._scoped_request('deployment.candidate-list')
        files = result.get('files') if isinstance(result, dict) else None
        if not isinstance(files, list) or not all(isinstance(item, str) for item in files):
            raise core.Refusal('Invalid candidate file list from Ubuntu session.')
        return files

    def review_live_replacement(self, config, keys, *, role='MAIN', alternate=None):
        if alternate and alternate['kind'] == 'local':
            from .deployment import digest, read_chosen_candidate
            data = read_chosen_candidate(alternate['value'])
            sha256 = digest(data)
            chunk_size = 32768
            for offset in range(0, max(1, len(data)), chunk_size):
                chunk = data[offset:offset + chunk_size]
                final = offset + len(chunk) == len(data)
                result = self._scoped_request('deployment.candidate-chunk', offset=offset,
                    data=base64.b64encode(chunk).decode('ascii'), final=final)
                expected = {'sha256': sha256} if final else {'received': offset + len(chunk)}
                if result != expected:
                    raise core.Refusal('Alternate file transfer did not verify.')
            alternate = {'kind': 'provided', 'value': sha256}
        return self._scoped_request('deployment.live-review', role=role, keys=keys, alternate=alternate)

    def replace_live_files(self, config, plan, reviewed, *, role='MAIN', alternate=None):
        return self._scoped_request('deployment.live-apply', role=role, plan=plan, reviewed=reviewed)

    def review_live_restore(self, config, backup_id, keys=None, *, role='MAIN'):
        return self._scoped_request('deployment.restore-review', role=role, backup=backup_id, keys=keys)

    def restore_live_files(self, config, backup_id, reviewed, keys=None, *, role='MAIN'):
        return self._scoped_request('deployment.restore', role=role, backup=backup_id, keys=keys, reviewed=reviewed)

    def compare_deployment(self, config, role):
        return self._scoped_request('deployment.compare', role=role)

    def diff_deployment(self, config, role, key):
        return self._scoped_request('deployment.diff', role=role, key=key)

    def plan_deployment(self, config, role, mode, keys):
        return self._scoped_request('deployment.plan', role=role, mode=mode, keys=keys)

    def backup_deployment(self, config, role, plan, reviewed):
        return self._scoped_request('deployment.backup', role=role, plan=plan, reviewed=reviewed)

    def stage_deployment(self, config, role, plan, reviewed, backup):
        return self._scoped_request('deployment.stage', role=role, plan=plan, reviewed=reviewed, backup=backup)

    def list_deployment_operations(self, config):
        return self._scoped_request('deployment.list')

    def review_download(self, kind, selection, identity):
        return self._scoped_request('artifact.review', kind=kind, selection=selection,
                                     identity=identity, acknowledged=True)

    def evidence_chunk(self, review, offset):
        return self._scoped_request('artifact.chunk', sha256=review['sha256'], offset=offset)

    def download_artifact(self, review, destination):
        from .artifact_transfer import download
        return download(review, destination, lambda offset: self._scoped_request(
            'artifact.chunk', sha256=review['sha256'], offset=offset))
