"""D: a bounded, sequential stdio session for an authenticated host account.

No SSH client, listener, arbitrary dispatch, remote path browser or router I/O.
Only named operations below are exposed. The existing backend remains the engine.
"""
import base64
import contextlib
import json
import re
import sys
import secrets
import time
from . import app_log

from . import VERSION, core
from .backend import LocalBackend
from .router_identity import OPERATION as ROUTER_IDENTITY_GUIDE

PROTOCOL = 1
MAX_REQUEST = 64 * 1024  # includes newline
MAX_RESPONSE = 8 * 1024 * 1024
READ_OPERATIONS = ('config.get', 'workspace.get', 'archive.list', 'archive.verify-light')
CONFIG_WRITE_OPERATIONS = ('config.save', 'router.identity-create', 'router.identity-list')
DIAGNOSTIC_OPERATIONS = ('router.targets', 'router.discover', 'router.probe', 'evidence.list')
ONBOARDING_OPERATIONS = ('router.pin', 'router.pin-known-host', 'profile.location', 'profile.create', 'profile.inspect', 'profile.edit',
                         'router.retire-review', 'router.retire')
DEPLOYMENT_READ = ('deployment.compare', 'deployment.diff', 'deployment.plan', 'deployment.list')
DEPLOYMENT_WRITE = ('deployment.backup', 'deployment.stage')
ROUTER_READ = ('router.logs', 'router.action-status')
ROUTER_BACKUP_READ = ('router.backups-local', 'router.backups-remote')
LIVE_OPERATIONS = ('deployment.live-review', 'deployment.live-apply', 'deployment.restore-review',
                   'deployment.restore', 'deployment.candidate-list', 'deployment.candidate-chunk')
ROUTER_WRITE = ('router.action', 'router.settings-review', 'router.settings-save')
ROUTER_BACKUP_WRITE = ('router.backup-pull', 'router.backup-push', 'router.backup-delete')
ARTIFACT_READ = ('workspace.inspect', 'artifact.review', 'artifact.chunk')
MUTATIONS = frozenset(('logging.set', 'archive.create', 'config.save', 'router.identity-create', 'router.collect',
                       'router.pin', 'router.pin-known-host', 'profile.create', 'profile.edit', 'router.retire', *DEPLOYMENT_WRITE,
                       'deployment.live-apply', 'deployment.restore', 'router.action', 'router.settings-save',
                       'router.restart-group', 'tests.restart', 'tests.suite', 'tests.run', *ROUTER_BACKUP_WRITE))


class ProtocolError(Exception):
    pass


class PeerGone(Exception):
    pass


def unique_object(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ProtocolError('Duplicate JSON member.')
        out[key] = value
    return out


def invalid_constant(value):
    raise ProtocolError('Non-finite JSON number.')


def read_request(stream):
    raw = stream.readline(MAX_REQUEST + 1)
    if not raw:
        return None
    if len(raw) > MAX_REQUEST or not raw.endswith(b'\n'):
        raise ProtocolError('Oversized or incomplete request frame.')
    try:
        obj = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object,
                         parse_constant=invalid_constant)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ProtocolError('Invalid UTF-8 JSON frame.') from exc
    if not isinstance(obj, dict) or set(obj) != {'id', 'op', 'params'}:
        raise ProtocolError('Expected exactly id, op, params.')
    if type(obj['id']) is not int or not 1 <= obj['id'] <= 2**31 - 1:
        raise ProtocolError('Request id must be a positive bounded integer.')
    if not isinstance(obj['op'], str) or not re.fullmatch(r'[a-z][a-z0-9.-]{0,63}', obj['op']):
        raise ProtocolError('Invalid operation name.')
    if not isinstance(obj['params'], dict):
        raise ProtocolError('Params must be an object.')
    return obj


def exact(params, keys):
    if set(params) != set(keys):
        raise core.Refusal('Unexpected or missing operation parameters.')


def text_param(params, key, limit=4096):
    value = params[key]
    if (not isinstance(value, str) or not value or len(value) > limit
            or any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
        raise core.Refusal('Invalid ' + key + '.')
    return value


class Session:
    def __init__(self, backend, source, sink, allow_archive_create=False, allow_config_write=False, allow_router_collect=False,
                 allow_deployment_write=False, allow_artifact_download=False,
                 allow_live_replacement=False, allow_router_actions=False, allow_router_backups=False, allow_tests=False, allow_test_restarts=False, allow_device_restarts=False):
        self.backend = backend
        self.source = source
        self.sink = sink
        self.allow_archive_create = allow_archive_create
        self.allow_config_write = allow_config_write
        self.allow_router_collect = allow_router_collect
        self.allow_deployment_write = allow_deployment_write
        self.allow_artifact_download = allow_artifact_download
        self.allow_live_replacement = allow_live_replacement
        self.allow_router_actions = allow_router_actions
        self.allow_router_backups = allow_router_backups
        self.allow_device_restarts = allow_device_restarts
        self.allow_tests = allow_tests
        self.allow_test_restarts = allow_tests and allow_router_collect and allow_test_restarts
        self.candidate_upload = bytearray()
        self.candidate = None
        self.artifact = None
        self.config = None
        self.last_id = 0
        self.log_session = secrets.token_hex(8)
        self.log_context = {'session':self.log_session}
        self.request_started = time.monotonic()

    @property
    def operations(self):
        return (READ_OPERATIONS + ('logging.read',)
                + (('logging.set',) if self.allow_config_write else ()) + (ROUTER_IDENTITY_GUIDE,) + DIAGNOSTIC_OPERATIONS
                + (('router.collect',) if self.allow_router_collect else ())
                + (('archive.create',) if self.allow_archive_create else ())
                + (('router.restart-group',) if self.allow_device_restarts else ())
                + (('tests.restart',) if self.allow_test_restarts else ())
                + (('tests.run', 'tests.suite') if self.allow_tests else ())
                + ('tests.list', 'docs.preview') + DEPLOYMENT_READ + ROUTER_READ + ROUTER_BACKUP_READ
                + (LIVE_OPERATIONS if self.allow_live_replacement else ())
                + (ROUTER_WRITE if self.allow_router_actions else ())
                + (ROUTER_BACKUP_WRITE if self.allow_router_backups else ())
                + (DEPLOYMENT_WRITE if self.allow_deployment_write else ())
                + (ARTIFACT_READ if self.allow_artifact_download else ())
                + (CONFIG_WRITE_OPERATIONS + ONBOARDING_OPERATIONS + ('workspace.discover',) if self.allow_config_write else ()))

    def send(self, message):
        raw = (json.dumps(message, ensure_ascii=True, allow_nan=False, separators=(',', ':')) + '\n').encode('ascii')
        if len(raw) > MAX_RESPONSE:
            raise ProtocolError('Response exceeds protocol limit.')
        try:
            self.sink.write(raw)
            self.sink.flush()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise PeerGone() from exc

    def log_terminal(self, message=None):
        duration = int((time.monotonic()-self.request_started)*1000)
        if message is None:
            app_log.emit(2,'ssh.complete',duration_ms=duration,**self.log_context)
        else:
            app_log.emit(1,'ssh.failed',duration_ms=duration,**self.log_context,
                         severity='warning' if isinstance(message,core.Refusal) else 'error',
                         exc=message if isinstance(message,BaseException) else None)

    def result(self, ident, result):
        self.send({'id': ident, 'type': 'result', 'result': result})
        status=result.get('status') if isinstance(result,dict) else None
        if isinstance(status,str) and status.lower() in ('failed','fail','error','unknown','incomplete','partial','refused','stale','unavailable','missing','truncated'):
            app_log.emit(1,'ssh.failed',**self.log_context,reason=status.lower(),
                         severity='warning' if status.lower() in ('partial','missing','truncated') else 'error',
                         duration_ms=int((time.monotonic()-self.request_started)*1000))
        else:
            self.log_terminal()

    def error(self, ident, code, message):
        self.log_terminal(message)
        self.send({'id': ident, 'type': 'error', 'code': code, 'message': str(message)[:2048]})

    def progress(self, ident, message):
        self.send({'id': ident, 'type': 'progress', 'message': str(message)[:2048]})

    def inventory(self):
        # Do not advertise local deletion eligibility to a remote client.
        result = self.backend.list_audits(self.config)
        return {**result, 'entries': [{**row, 'deletable': False,
                'reason': 'Remote deletion is disabled.'} for row in result['entries']]}

    def reviewed_light(self, params):
        exact(params, ('path', 'identity', 'privacy'))
        filename = text_param(params, 'path')
        identity = text_param(params, 'identity', 64)
        privacy = params['privacy']
        if not re.fullmatch(r'[0-9a-f]{64}', identity) or privacy not in ('private', 'shareable'):
            raise core.Refusal('Invalid reviewed identity or privacy policy.')
        rows = [r for r in self.inventory()['entries'] if r['path'] == filename]
        if (len(rows) != 1 or rows[0]['identity'] != identity or rows[0]['mode'] != 'light'
                or rows[0]['privacy'] not in ('unknown', privacy)):
            raise core.Refusal('Select a current Light audit from the server inventory with the correct policy.')
        return filename, privacy

    def dispatch(self, ident, op, params):
        if op not in self.operations:
            raise core.Refusal('Operation unavailable in this session.')
        if op=='logging.read':
            exact(params, ('hours',))
            hours=params['hours']
            if type(hours) is not int or not 0<=hours<=336:
                raise core.Refusal('Invalid logging interval.')
            rows=app_log.events(hours=hours,limit=1001) if hours else []
            # Fit the newest records into a single bounded response.
            budget=MAX_RESPONSE//2
            selected=[]
            for row in reversed(rows):
                budget-=len(json.dumps(row,ensure_ascii=True))+2
                if budget<0 or len(selected)>=1000:
                    break
                selected.append(row)
            return dict(level=app_log.level(),events=selected[::-1],session=self.log_session,
                        storage_warning=bool(app_log.problem()),
                        limited=len(selected)<len(rows))
        if op=='logging.set':
            exact(params, ('level',))
            value=params['level']
            if type(value) is not int or not 0<=value<=3:
                raise core.Refusal('Invalid logging level.')
            app_log.set_level(value)
            return dict(level=app_log.level())
        # Server-owned snapshot; no caller-supplied config, repo or profile overrides.
        if self.backend.load_config() != self.config:
            raise core.Refusal('Server configuration changed; reconnect before continuing.')
        if op == 'workspace.inspect':
            exact(params, ())
            return self.backend.inspect_workspace(self.config)
        if op == 'tests.list':
            exact(params, ())
            return self.backend.test_catalog(self.config)
        if op == 'router.restart-group':
            exact(params, ('plan', 'acknowledged'))
            return self.backend.restart_group(self.config, params['plan'], params['acknowledged'],
                                              lambda message: self.progress(ident, message))
        if op == 'tests.restart':
            exact(params, ('review', 'acknowledged'))
            return self.backend.restart_test(self.config, params['review'], params['acknowledged'],
                                             lambda message: self.progress(ident, message))
        if op == 'tests.suite':
            exact(params, ('review', 'acknowledged'))
            return self.backend.run_suite(self.config, params['review'], params['acknowledged'],
                                          lambda message: self.progress(ident, message))
        if op == 'tests.run':
            exact(params, ('review', 'acknowledged'))
            return self.backend.run_test(self.config, params['review'], params['acknowledged'])
        if op == 'docs.preview':
            exact(params, ('branch',))
            return self.backend.preview_docs(self.config, text_param(params, 'branch', 40))
        if op == 'router.logs':
            exact(params, ('role', 'log'))
            return self.backend.read_router_log(self.config, text_param(params, 'role', 6),
                                                text_param(params, 'log', 80))
        if op == 'router.action-status':
            exact(params, ('action', 'token'))
            return self.backend.read_router_action(self.config, text_param(params, 'action', 50),
                                                   text_param(params, 'token', 64))
        if op == 'router.action':
            exact(params, ('action', 'target', 'acknowledged'))
            return self.backend.run_router_action(self.config, text_param(params, 'action', 50),
                                                 params['target'], params['acknowledged'])
        if op == 'router.settings-review':
            exact(params, ('migrate',))
            return self.backend.review_router_settings(self.config, params['migrate'])
        if op == 'router.settings-save':
            exact(params, ('review', 'changes', 'disable_auto_sync'))
            return self.backend.save_router_settings(self.config, params['review'], params['changes'],
                                                     params['disable_auto_sync'])
        if op == 'router.backups-local':
            exact(params, ())
            return self.backend.list_local_router_backups(self.config)
        if op == 'router.backups-remote':
            exact(params, ())
            return self.backend.list_remote_router_backups(self.config)
        if op == 'router.backup-pull':
            exact(params, ('name',))
            return self.backend.pull_router_backup(self.config, text_param(params, 'name', 128))
        if op == 'router.backup-push':
            exact(params, ('name', 'acknowledged'))
            return self.backend.push_router_backup(self.config, text_param(params, 'name', 128), params['acknowledged'])
        if op == 'router.backup-delete':
            exact(params, ('name', 'identity', 'acknowledged'))
            return self.backend.delete_local_router_backup(
                self.config, text_param(params, 'name', 128),
                text_param(params, 'identity', 64), params['acknowledged'])
        if op in LIVE_OPERATIONS:
            return self.live_deployment(op, params)
        if op == 'deployment.list':
            exact(params, ())
            return self.backend.list_deployment_operations(self.config)
        if op in DEPLOYMENT_READ + DEPLOYMENT_WRITE:
            fields, method = {
                'deployment.compare': ((), self.backend.compare_deployment),
                'deployment.diff': (('key',), self.backend.diff_deployment),
                'deployment.plan': (('mode', 'keys'), self.backend.plan_deployment),
                'deployment.backup': (('plan', 'reviewed'), self.backend.backup_deployment),
                'deployment.stage': (('plan', 'reviewed', 'backup'), self.backend.stage_deployment),
            }[op]
            exact(params, ('role', *fields))
            return method(self.config, text_param(params, 'role', 6), *(params[k] for k in fields))
        if op in ARTIFACT_READ:
            from .artifact_transfer import CHUNK, snapshot
            if op == 'artifact.review':
                exact(params, ('kind', 'selection', 'identity', 'acknowledged'))
                if params['acknowledged'] is not True:
                    raise core.Refusal('Explicit private download review required.')
                if self.artifact:
                    self.artifact[0].close()
                    self.artifact = None
                source, review = snapshot(self.backend, self.config, text_param(params, 'kind', 8),
                                          text_param(params, 'selection'), params['identity'])
                self.artifact = (source, review)
                return review
            exact(params, ('sha256', 'offset'))
            if not self.artifact:
                raise core.Refusal('Review an artifact in this session first.')
            source, review = self.artifact
            offset = params['offset']
            if (params['sha256'] != review['sha256'] or type(offset) is not int
                    or offset != source.tell() or offset >= review['size']):
                raise core.Refusal('Artifact transfer offset or identity changed.')
            data = source.read(CHUNK)
            if source.tell() == review['size']:
                source.close()
                self.artifact = None
            return {'offset': offset, 'data': base64.b64encode(data).decode('ascii')}
        if op == 'workspace.discover':
            exact(params, ('roots',))
            return self.backend.checkouts(self.config, params['roots'])
        if op == 'config.get':
            exact(params, ())
            return {'configuration': self.config, **self.backend.configuration_paths()}
        if op == 'config.save':
            exact(params, ('configuration', 'acknowledged'))
            if params['acknowledged'] is not True:
                raise core.Refusal('Explicit approval required to save Ubuntu configuration.')
            self.config = self.backend.save_remote_config(params['configuration'])
            return {'configuration': self.config, **self.backend.configuration_paths()}
        if op == 'router.retire-review':
            exact(params, ('key',))
            return self.backend.review_router_retirement(self.config, text_param(params, 'key'))
        if op == 'router.retire':
            exact(params, ('review', 'acknowledged'))
            if params['acknowledged'] is not True:
                raise core.Refusal('Explicit approval is required to retire the reviewed Ubuntu key.')
            return self.backend.retire_router_identity(self.config, params['review'])
        if op == 'router.identity-list':
            exact(params, ())
            return self.backend.list_router_identities()
        if op == 'router.identity-create':
            exact(params, ('acknowledged',))
            if params['acknowledged'] is not True:
                raise core.Refusal('Explicit approval required to generate an unencrypted Ubuntu router key.')
            return self.backend.create_router_identity(self.config)
        if op in ('router.targets', 'evidence.list', 'profile.location', 'profile.inspect'):
            exact(params, ())
            method = {'router.targets': 'router_targets', 'evidence.list': 'list_evidence',
                      'profile.location': 'private_profile_location',
                      'profile.inspect': 'inspect_private_profile'}[op]
            return getattr(self.backend, method)(self.config)
        if op in ('router.discover', 'router.probe'):
            exact(params, ('role',))
            role = text_param(params, 'role', 6)
            method = self.backend.discover_router if op == 'router.discover' else self.backend.probe_router
            return method(self.config, role)
        if op in ('router.pin', 'router.pin-known-host'):
            exact(params, ('role', 'endpoint', 'fingerprint', 'acknowledged'))
            if params['acknowledged'] is not True:
                raise core.Refusal('Explicit independent fingerprint verification is required.')
            method = self.backend.pin_router if op == 'router.pin' else self.backend.import_router_pin
            return method(self.config, text_param(params, 'role', 6), params['endpoint'],
                          text_param(params, 'fingerprint', 80))
        if op == 'router.collect':
            exact(params, ('roles', 'mode', 'name', 'acknowledged'))
            return self.backend.collect_router(self.config, params['roles'], params['mode'], params['name'],
                                               params['acknowledged'], lambda message: self.progress(ident, message))
        if op in ('profile.create', 'profile.edit'):
            required = ('destination', 'acknowledged')
            exact(params, required if op == 'profile.create' else (*required, 'changes', 'sha256', 'identity'))
            if params['acknowledged'] is not True:
                raise core.Refusal('Explicit approval is required for a host profile write.')
            destination = text_param(params, 'destination')
            if op == 'profile.create':
                return self.backend.create_private_profile(self.config, destination)
            changes = params['changes']
            if not isinstance(changes, dict) or not changes or set(changes) - core.FIELDS:
                raise core.Refusal('Expected recognized profile changes.')
            return self.backend.edit_private_profile(self.config, destination, changes,
                                                     text_param(params, 'sha256', 64), text_param(params, 'identity', 64))
        if op == 'workspace.get':
            exact(params, ())
            return self.backend.workspace(self.config)
        if op == ROUTER_IDENTITY_GUIDE:
            exact(params, ())
            return self.backend.router_identity_guide(self.config)
        if op == 'archive.list':
            exact(params, ())
            return self.inventory()
        if op == 'archive.verify-light':
            filename, privacy = self.reviewed_light(params)
            self.progress(ident, 'Verifying selected Light audit against the current checkout.')
            result = self.backend.verify_light(self.config, filename, privacy)
            self.reviewed_light(params)  # cooperative stale-file recheck, not a hostile-writer boundary
            return result
        if op == 'archive.create':
            exact(params, ('mode', 'privacy', 'acknowledged', 'repo', 'head'))
            if params['mode'] not in ('light', 'full') or params['privacy'] not in ('private', 'shareable'):
                raise core.Refusal('Only Light and Full audit ZIPs are supported.')
            if params['acknowledged'] is not True:
                raise core.Refusal('Explicit archive privacy review acknowledgement required.')
            repo, head = text_param(params, 'repo'), text_param(params, 'head', 64)
            snapshot = self.backend.workspace(self.config)['context']
            if snapshot.get('repo_status') != 'ready' or snapshot.get('repo') != repo or snapshot.get('head') != head:
                raise core.Refusal('Reviewed repository or HEAD no longer matches.')
            destination = self.backend.archive_preview(self.config, params['mode'], params['privacy'])['destination']
            if self.backend.archive_exists(destination):
                raise core.Refusal('Configured archive destination exists; overwrite is disabled.')
            self.progress(ident, 'Creating audit (no overwrite): ' + destination)
            return self.backend.archive(self.config, params['mode'], destination, True, False,
                                        params['privacy'], lambda message: self.progress(ident, message))
        raise AssertionError('Unreachable operation.')

    def live_deployment(self, op, params):
        if op == 'deployment.candidate-list':
            exact(params, ())
            return {'files': self.backend.list_checkout_candidates(self.config)}
        if op == 'deployment.candidate-chunk':
            from .deployment import FILE_LIMIT, digest
            exact(params, ('offset', 'data', 'final'))
            offset = params['offset']
            if type(offset) is not int or type(params['final']) is not bool:
                raise core.Refusal('Invalid alternate file transfer.')
            if offset == 0:
                self.candidate_upload.clear()
                self.candidate = None
            if offset != len(self.candidate_upload) or not isinstance(params['data'], str):
                raise core.Refusal('Invalid alternate file transfer offset.')
            try:
                chunk = base64.b64decode(params['data'], validate=True)
            except ValueError as exc:
                raise core.Refusal('Invalid alternate file encoding.') from exc
            if len(chunk) > 32768 or offset + len(chunk) > FILE_LIMIT:
                raise core.Refusal('Alternate file exceeds the transfer limit.')
            self.candidate_upload.extend(chunk)
            if params['final']:
                self.candidate = bytes(self.candidate_upload)
                self.candidate_upload.clear()
                return {'sha256': digest(self.candidate)}
            return {'received': len(self.candidate_upload)}
        if op == 'deployment.live-review':
            exact(params, ('role', 'keys', 'alternate'))
            return self.backend.review_live_replacement(self.config, params['keys'],
                role=text_param(params, 'role', 6),
                alternate=self.deployment_candidate(params['alternate']))
        if op == 'deployment.live-apply':
            exact(params, ('role', 'plan', 'reviewed'))
            if not isinstance(params['plan'], dict):
                raise core.Refusal('Invalid live plan.')
            return self.backend.replace_live_files(self.config, params['plan'], params['reviewed'],
                role=text_param(params, 'role', 6),
                alternate=self.deployment_candidate(params['plan'].get('alternate')))
        if op == 'deployment.restore-review':
            exact(params, ('role', 'backup', 'keys'))
            return self.backend.review_live_restore(self.config, params['backup'], params['keys'],
                                                    role=text_param(params, 'role', 6))
        exact(params, ('role', 'backup', 'reviewed', 'keys'))
        return self.backend.restore_live_files(self.config, params['backup'], params['reviewed'],
                                              params['keys'], role=text_param(params, 'role', 6))

    def deployment_candidate(self, alternate):
        from .deployment import digest
        if alternate is None:
            return None
        if not isinstance(alternate, dict) or set(alternate) != {'kind', 'value'}:
            raise core.Refusal('Invalid alternate file selection.')
        if alternate['kind'] == 'checkout':
            return alternate
        if (alternate['kind'] == 'provided' and self.candidate is not None
                and digest(self.candidate) == alternate['value']):
            return {**alternate, 'data': self.candidate}
        raise core.Refusal('Alternate file is unavailable in this session.')

    def run(self):
        try:
            while True:
                self.log_context={'session':self.log_session}
                req = read_request(self.source)
                if req is None:
                    if self.config is not None:
                        app_log.emit(1,'ssh.failed',session=self.log_session,operation='session.close',severity='warning')
                    return 0
                ident, op, params = req['id'], req['op'], req['params']
                if ident <= self.last_id:
                    raise ProtocolError('Request IDs must strictly increase within a session.')
                self.last_id = ident
                self.request_started=time.monotonic()
                self.log_context=dict(session=self.log_session,request=ident,
                                      operation=op if op in (*self.operations,'hello','session.close') else 'unknown')
                app_log.emit(3,'ssh.request',**self.log_context)
                if self.config is None:
                    if op != 'hello' or set(params) != {'protocol'} or type(params['protocol']) is not int or params['protocol'] != PROTOCOL:
                        self.error(ident, 'incompatible', 'First request must negotiate protocol 1 with hello.')
                        return 3
                    try:
                        self.config = self.backend.load_config()
                    except (core.Refusal, OSError, ValueError) as exc:
                        self.error(ident, 'refused', exc)
                        return 3
                    self.result(ident, {'protocol': PROTOCOL, 'version': VERSION, 'log_session':self.log_session,
                                        'operations': list(self.operations), 'router_operations': False,
                                        'archive_create': self.allow_archive_create, 'sequential': True,
                                        'max_request_bytes': MAX_REQUEST, 'max_response_bytes': MAX_RESPONSE})
                    continue
                if op == 'session.close' and not params:
                    self.result(ident, {'closed': True})
                    return 0
                try:
                    # Even accidental print() in an operation cannot corrupt the wire stream.
                    with contextlib.redirect_stdout(sys.stderr):
                        result = self.dispatch(ident, op, params)
                    self.result(ident, result)
                except core.Refusal as exc:
                    self.error(ident, 'refused', exc)
                except ProtocolError as exc:
                    # Oversized result after an operation is not proof of failure/rollback.
                    self.error(ident, 'outcome_unknown', exc)
                    return 1
                except PeerGone:
                    raise
                except Exception as exc:
                    self.error(ident, 'outcome_unknown' if op in MUTATIONS else 'failed', exc)
        except ProtocolError as exc:
            try:
                self.error(None, 'protocol_error', exc)
            except PeerGone:
                return 1
            return 3
        except PeerGone as exc:
            self.log_terminal(exc)
            return 1
        finally:
            if self.artifact:
                self.artifact[0].close()


def serve(repo=None, profile=None, allow_archive_create=False, allow_config_write=False, allow_router_collect=False,
                 allow_deployment_write=False, allow_artifact_download=False,
                 allow_live_replacement=False, allow_router_actions=False, allow_router_backups=False, allow_tests=False, allow_test_restarts=False, allow_device_restarts=False):
    if sys.stdin.isatty():
        print('remote-session requires redirected stdin or SSH without a TTY.', file=sys.stderr)
        return 3
    app_log.start("host")
    return Session(LocalBackend(repo, profile), sys.stdin.buffer, sys.stdout.buffer,
                   allow_archive_create, allow_config_write, allow_router_collect,
                   allow_deployment_write, allow_artifact_download, allow_live_replacement,
                   allow_router_actions, allow_router_backups, allow_tests, allow_test_restarts, allow_device_restarts).run()
