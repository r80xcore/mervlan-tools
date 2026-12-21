"""Remote-client commands, independent of server configuration and Qt."""
import json
import os
import sys

from . import core
from .remote_client import (ConnectionStore, RemoteBackend, RemoteError, OutcomeUnknown,
                            ClientError, suggested_key, create_identity, public_identity,
                            enrollment_command, scan_host, revocation_command,
                            review_client_retirement, retire_client_identity)


def register(parser):
    p = parser.add_parser('remote', help='Connect to an Ubuntu toolkit host using OpenSSH')
    sub = p.add_subparsers(dest='remote_action', required=True)
    prof = sub.add_parser('profile', help='Client-local connection profiles').add_subparsers(dest='profile_action', required=True)
    prof.add_parser('list')
    prof.add_parser('show').add_argument('name')
    s = prof.add_parser('set', help='Create profile; --edit explicitly changes existing settings')
    s.add_argument('name'); s.add_argument('--host', required=True); s.add_argument('--user', required=True)
    s.add_argument('--port', type=int, default=22); s.add_argument('--key', help='Client-local key path (default: suggested name)')
    s.add_argument('--tools-path', required=True, help='Absolute Ubuntu installation directory')
    s.add_argument('--connect-timeout', type=int, default=10); s.add_argument('--request-timeout', type=int, default=300)
    s.add_argument('--allow-archive-create', action='store_true'); s.add_argument('--edit', action='store_true'); s.add_argument('--allow-config-write', action='store_true')
    s.add_argument('--allow-router-collect', action='store_true')
    s.add_argument('--allow-deployment-write', action='store_true')
    s.add_argument('--allow-live-replacement', action='store_true')
    s.add_argument('--allow-router-actions', action='store_true')
    s.add_argument('--allow-device-restarts', action='store_true')
    s.add_argument('--allow-test-restarts', action='store_true')
    s.add_argument('--allow-tests', action='store_true')
    s.add_argument('--allow-router-backups', action='store_true')
    s.add_argument('--allow-artifact-download', action='store_true')
    from .deployment_commands import register as register_deployment
    register_deployment(sub, remote=True)
    from .release_commands import register as register_release
    register_release(sub, remote=True)
    transfer = sub.add_parser('download', help='Download a reviewed private artifact without overwrite')
    transfer.add_argument('name')
    transfer.add_argument('kind', choices=('audit', 'evidence', 'backup'))
    transfer.add_argument('selection', help='Exact audit inventory path or evidence/backup ID')
    transfer.add_argument('destination', help='Client-local file')
    transfer.add_argument('--identity', default='', help='Exact audit inventory identity')
    transfer.add_argument('--expect-sha256', help='Reviewed artifact SHA-256. Omit to review only.')
    transfer.add_argument('--ack-private', required=True, action='store_true')
    from .router_commands import register_router
    register_router(sub, remote=True)
    k = sub.add_parser('key', help='Client-to-Ubuntu identity only').add_subparsers(dest='key_action', required=True)
    for action in ('suggest', 'create', 'public', 'enroll-command', 'revoke-command', 'retire-review', 'retire'):
        a = k.add_parser(action); a.add_argument('name')
        if action != 'suggest': a.add_argument('--key', help='Override the saved or suggested client key location')
        if action == 'create': a.add_argument('--ack-unencrypted', action='store_true')
        if action in ('enroll-command', 'revoke-command'): a.add_argument('--plain', action='store_true', help='Print only the copyable Ubuntu command')
        if action == 'retire':
            a.add_argument('--review-json', required=True)
            a.add_argument('--confirm-retire', action='store_true')
    sub.add_parser('trust-scan', help='Show UNVERIFIED host-key candidates').add_argument('name')
    a = sub.add_parser('trust', help='Enroll a fingerprint independently verified on the Ubuntu host'); a.add_argument('name'); a.add_argument('--fingerprint', required=True)
    a = sub.add_parser('trust-clear', help='Explicitly forget the exact old pin; does not enroll a replacement'); a.add_argument('name'); a.add_argument('--expect-fingerprint', required=True)
    for action in ('test', 'status', 'config', 'list', 'router-key-guide'):
        sub.add_parser(action).add_argument('name')
    a = sub.add_parser('verify-light'); a.add_argument('name'); a.add_argument('--path', required=True); a.add_argument('--identity', required=True); a.add_argument('--privacy', required=True, choices=('shareable','private'))
    a = sub.add_parser('create'); a.add_argument('name'); a.add_argument('--mode', required=True, choices=('light','full')); a.add_argument('--repo', dest='remote_repo', required=True); a.add_argument('--head', required=True)
    g = a.add_mutually_exclusive_group(required=True); g.add_argument('--ack-review', action='store_true'); g.add_argument('--ack-private', action='store_true')


def execute(args, emit):
    store = ConnectionStore()
    action = args.remote_action
    if action == 'profile':
        if args.profile_action == 'list': emit({'profiles':store.list()})
        elif args.profile_action == 'show': emit({'profile':store.load(args.name)})
        else:
            profile = {'name':args.name, 'host':args.host, 'port':args.port, 'user':args.user,
                       'key_path':args.key or suggested_key(args.name), 'tools_path':args.tools_path,
                       'connect_timeout':args.connect_timeout, 'request_timeout':args.request_timeout,
                       'allow_archive_create':args.allow_archive_create, 'allow_config_write':args.allow_config_write, 'allow_router_collect':args.allow_router_collect, 'allow_deployment_write':args.allow_deployment_write,
                       'allow_artifact_download':args.allow_artifact_download,
                       'allow_live_replacement': args.allow_live_replacement,
                       'allow_router_actions': args.allow_router_actions,
                       'allow_router_backups': args.allow_router_backups, 'allow_tests': args.allow_tests, 'allow_test_restarts': args.allow_test_restarts, 'allow_device_restarts': args.allow_device_restarts, 'pin':None}
            emit({'profile':store.save(profile, args.edit), 'client_config_path':str(store.filename(args.name))})
        return 0
    if action == 'key':
        if args.key_action == 'suggest': emit({'key_path':suggested_key(args.name)}); return 0
        key = args.key or (store.load(args.name)['key_path'] if os.path.lexists(store.filename(args.name)) else suggested_key(args.name))
        if args.key_action == 'create': emit(create_identity(key,args.ack_unencrypted))
        elif args.key_action == 'public': emit(public_identity(key))
        elif args.key_action == 'retire-review':
            emit({'review': review_client_retirement(key, store)})
        elif args.key_action == 'retire':
            if not args.confirm_retire:
                raise core.Refusal('Explicitly approve the reviewed client key retirement.')
            emit(retire_client_identity(json.loads(args.review_json), store))
        else:
            result = (enrollment_command if args.key_action == 'enroll-command' else revocation_command)(key)
            if args.plain: print(result['command'])
            else: emit(result)
        return 0
    if action == 'trust-scan':
        p = store.load(args.name)
        candidates = scan_host(p)
        emit({'verified':False, 'host':p['host'], 'port':p['port'],
              'candidates':[{k:v for k,v in c.items() if k != 'key'} for c in candidates],
              'instruction':'Compare against fingerprints from a trusted Ubuntu console (ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub for ED25519). Do not trust scan output alone.'})
        return 0
    if action == 'trust': emit({'profile':store.enroll(args.name,args.fingerprint)}); return 0
    if action == 'trust-clear': emit({'profile':store.clear_trust(args.name,args.expect_fingerprint)}); return 0
    if action == 'create':
        print(core.PRIVATE_WARNING if args.ack_private else core.REVIEW_WARNING, file=sys.stderr)
    session = RemoteBackend(store.load(args.name))
    def progress(msg): print('[REMOTE] '+''.join(c if c.isprintable() else ' ' for c in msg), file=sys.stderr, flush=True)
    try:
        with session:
            if action == 'docs':
                from .release_commands import execute as execute_release
                from .remote_gui_adapter import RemoteGuiBackend
                return execute_release(args, RemoteGuiBackend(session, {}, None), None, emit)
            if action in ('deployment', 'download'):
                from .remote_gui_adapter import RemoteGuiBackend
                adapter = RemoteGuiBackend(session, {}, None)
                if action == 'deployment':
                    from .deployment_commands import execute as execute_deployment
                    return execute_deployment(args, adapter, None, emit)
                review = adapter.review_download(args.kind, args.selection, args.identity)
                if args.expect_sha256 is not None:
                    if args.expect_sha256 != review['sha256']:
                        raise core.Refusal('Reviewed artifact digest changed.')
                    review = adapter.download_artifact(review, args.destination)
                emit(review)
                return 0
            if action == 'router':
                from .router_commands import execute_router
                from .remote_gui_adapter import RemoteGuiBackend
                adapter = RemoteGuiBackend(session, {}, None)
                return execute_router(args, adapter, None, emit)
            if action == 'test': result = {'capabilities':session.capabilities, 'workspace':session.workspace(), 'inventory':session.list_audits()}
            elif action == 'status': result = session.workspace()
            elif action == 'config': result = session.load_config()
            elif action == 'list': result = session.list_audits()
            elif action == 'router-key-guide': result = session.router_identity_guide()
            elif action == 'verify-light': result = session.verify_light(args.path,args.identity,args.privacy,progress)
            elif action == 'create': result = session.create_audit(args.mode, 'private' if args.ack_private else 'shareable',args.remote_repo,args.head,True,progress)
            else: raise AssertionError('Unknown client action.')
            # Report a received terminal result even if the subsequent graceful close fails.
            emit(result)
    except OutcomeUnknown as exc:
        print('[OUTCOME UNKNOWN] '+str(exc), file=sys.stderr); return 4
    except RemoteError as exc:
        print('[REMOTE '+exc.code.upper()+'] '+str(exc), file=sys.stderr); return 3 if exc.code in ('refused','incompatible') else 1
    except (ClientError,OSError) as exc:
        print('[SSH CLIENT ERROR] '+str(exc),file=sys.stderr)
        if session.diagnostics(): print(session.diagnostics(),file=sys.stderr)
        return 1
    return 0
