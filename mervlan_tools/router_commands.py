"""Noninteractive native and companion router command surface."""
import json
import sys

from . import core


def register_router(sub, remote=False):
    parser = sub.add_parser('router', help='Host-side router trust and read-only diagnostics')
    if remote:
        parser.add_argument('name', help='Saved Ubuntu connection name')
    actions = parser.add_subparsers(dest='router_action', required=True)
    actions.add_parser('targets')
    for operation in ('discover', 'probe'):
        actions.add_parser(operation).add_argument('role')
    pin = actions.add_parser('pin')
    existing = actions.add_parser('pin-known-host', help='Reuse an exact reviewed Ubuntu known_hosts key')
    existing.add_argument('role')
    existing.add_argument('--host', required=True)
    existing.add_argument('--port', required=True, type=int)
    existing.add_argument('--reviewed-fingerprint', required=True)
    pin.add_argument('role')
    pin.add_argument('--host', required=True)
    pin.add_argument('--port', required=True, type=int)
    pin.add_argument('--verified-fingerprint', required=True)
    collect = actions.add_parser('collect')
    collect.add_argument('--target', required=True, action='append', dest='targets', help='Configured router role or all')
    collect.add_argument('--mode', choices=('baseline', 'evidence'), default='baseline')
    collect.add_argument('--name', default='', dest='capture_name')
    collect.add_argument('--ack-private', action='store_true')
    actions.add_parser('evidence')
    actions.add_parser('backups-local', help='List pulled MAIN router backups stored on the Ubuntu host')
    actions.add_parser('backups-remote', help='List MerVLAN backups in /jffs/addons/mervlan_backups on MAIN')
    pull = actions.add_parser('backup-pull', help='Pull one MerVLAN backup from MAIN to host storage')
    pull.add_argument('backup_name')
    push = actions.add_parser('backup-push', help='Push a locally pulled backup back to /jffs/addons/mervlan_backups on MAIN')
    push.add_argument('backup_name')
    push.add_argument('--ack-push', action='store_true')
    delete = actions.add_parser('backup-delete', help='Delete a reviewed locally pulled backup from host storage')
    delete.add_argument('backup_name')
    delete.add_argument('--identity', required=True)
    delete.add_argument('--confirm-delete', action='store_true')
    actions.add_parser('retire-review').add_argument('key_path')
    retire = actions.add_parser('retire')
    retire.add_argument('--review-json', required=True)
    retire.add_argument('--confirm-retire', action='store_true')
    if not remote:
        plan = actions.add_parser('reboot-plan')
        plan.add_argument('case', help='matrix, both, MAIN, NODE1, or RUN01–RUN11')
    else:
        actions.add_parser('identity-list')
        actions.add_parser('identity-create').add_argument('--ack-unencrypted', action='store_true')
        configure = actions.add_parser('host-config-save')
        configure.add_argument('--configuration-json', required=True)
        configure.add_argument('--ack-write', action='store_true')
        actions.add_parser('profile-location')
        actions.add_parser('profile-inspect')
        for action in ('profile-create', 'profile-edit'):
            edit = actions.add_parser(action)
            edit.add_argument('--destination', required=True)
            edit.add_argument('--ack-write', action='store_true')
            if action == 'profile-edit':
                edit.add_argument('--expect-sha256', required=True)
                edit.add_argument('--expect-identity', required=True)
                edit.add_argument('--field', action='append', required=True)


def execute_router(args, backend, config, emit):
    action = args.router_action
    if action == 'targets':
        result = backend.router_targets(config)
    elif action == 'discover':
        result = backend.discover_router(config, args.role)
    elif action == 'probe':
        result = backend.probe_router(config, args.role)
    elif action == 'pin':
        endpoint = {'role': args.role, 'host': args.host, 'port': args.port}
        result = backend.pin_router(config, args.role, endpoint, args.verified_fingerprint)
    elif action == 'pin-known-host':
        endpoint = {'role': args.role, 'host': args.host, 'port': args.port}
        result = backend.import_router_pin(config, args.role, endpoint, args.reviewed_fingerprint)
    elif action == 'collect':
        result = backend.collect_router(config, args.targets, args.mode, args.capture_name,
                                        args.ack_private, lambda line: print(line, file=sys.stderr, flush=True))
    elif action == 'evidence':
        result = backend.list_evidence(config)
    elif action == 'backups-local':
        result = backend.list_local_router_backups(config)
    elif action == 'backups-remote':
        result = backend.list_remote_router_backups(config)
    elif action == 'backup-pull':
        result = backend.pull_router_backup(config, args.backup_name)
    elif action == 'backup-push':
        if not args.ack_push:
            raise core.Refusal('Confirm pushing this backup to MAIN with --ack-push.')
        result = backend.push_router_backup(config, args.backup_name, True)
    elif action == 'backup-delete':
        if not args.confirm_delete:
            raise core.Refusal('Confirm deleting this exact local backup with --confirm-delete.')
        result = backend.delete_local_router_backup(config, args.backup_name, args.identity, True)
    elif action == 'retire-review':
        result = {'review': backend.review_router_retirement(config, args.key_path)}
    elif action == 'retire':
        if not args.confirm_retire:
            raise core.Refusal('Explicitly approve retirement of this exact managed key pair.')
        result = backend.retire_router_identity(config, json.loads(args.review_json))
    elif action == 'reboot-plan':
        from .diagnostics import reboot_plan
        result = reboot_plan(args.case)
    elif action == 'identity-list':
        result = backend.list_router_identities()
    elif action == 'identity-create':
        if not args.ack_unencrypted:
            raise core.Refusal('Explicit approval is required for a new unencrypted host identity.')
        result = backend.create_router_identity()
    elif action == 'host-config-save':
        if not args.ack_write:
            raise core.Refusal('Review and acknowledge the host configuration write.')
        result = {'configuration': backend.save_config(json.loads(args.configuration_json))}
    elif action == 'profile-location':
        result = backend.private_profile_location(config)
    elif action == 'profile-inspect':
        result = backend.inspect_private_profile(config)
    elif action in ('profile-create', 'profile-edit'):
        if not args.ack_write:
            raise core.Refusal('Review the exact destination and acknowledge the profile write.')
        if action == 'profile-create':
            result = backend.create_private_profile(config, args.destination)
        else:
            fields = {}
            for entry in args.field:
                field, sep, value = entry.partition('=')
                if not sep or field in fields:
                    raise core.Refusal('Use each field once in NAME=VALUE form.')
                fields[field] = value
            result = backend.edit_private_profile(config, args.destination, fields,
                                                  args.expect_sha256, args.expect_identity)
    else:
        raise AssertionError('Unknown router command.')
    emit(result)
    if action == 'probe' and result['state'] != 'authenticated':
        return 2
    return {'PARTIAL': 2, 'FAILED': 1}.get(result.get('status'), 0) if action == 'collect' else 0
