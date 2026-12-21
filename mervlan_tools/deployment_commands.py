"""Shared native and companion non-interactive deployment commands."""
import json
from pathlib import Path

from . import core


def register(parser, remote=False):
    group = parser.add_parser('deployment', help='Compare mapped files, review plans, back up and stage')
    actions = group.add_subparsers(dest='deployment_action', required=True)
    for name in ('compare', 'diff', 'plan', 'backup', 'stage', 'list'):
        action = actions.add_parser(name)
        if remote:
            action.add_argument('name', help='Saved Ubuntu connection')
        if name in ('compare', 'diff', 'plan', 'backup', 'stage'):
            action.add_argument('--role', required=True)
        if name == 'diff':
            action.add_argument('key')
        if name == 'plan':
            action.add_argument('--mode', choices=('preview', 'selected', 'full'), required=True)
            action.add_argument('keys', nargs='*')
        if name in ('backup', 'stage'):
            action.add_argument('--plan', required=True, help='Local JSON file emitted by deployment plan')
            action.add_argument('--reviewed', required=True, help='Exact reviewed SHA-256 plan ID')
        if name == 'stage':
            action.add_argument('--backup', required=True, help='Exact verified backup receipt ID')
    if not remote:
        apply = actions.add_parser('apply')
        apply.add_argument('--plan', help='Exact reviewed MAIN deployment plan JSON')
        apply.add_argument('--reviewed', help='Approve the exact plan digest for live replacement')
        restore = actions.add_parser('restore')
        restore.add_argument('--backup', help='Exact verified original-file backup ID')
        restore.add_argument('--file', action='append', dest='restore_keys', help='Exact backup file key; repeat to select multiple')
        restore.add_argument('--reviewed', help='Approve the exact live restore review. Omit for read-only review.')
        originals = actions.add_parser('originals', help='Verify exact original-file copies in a private backup')
        originals.add_argument('backup_id')
        rehearsal = actions.add_parser('rehearse', help='Review or replace checked files in disposable fixtures only')
        rehearsal.add_argument('keys', nargs='+', help='Exact mapped file keys including public/index.html')
        rehearsal.add_argument('--include-nodes', action='store_true', help='Include all configured node roles')
        rehearsal.add_argument('--restore-originals', action='store_true', help='Also rehearse restoring verified originals')
        rehearsal.add_argument('--reviewed', help='Exact rehearsal ID. Omit for read-only review.')


def execute(args, backend, config, emit):
    action = args.deployment_action
    if action == 'apply':
        if not getattr(args, 'plan', None) or not args.reviewed:
            raise core.Refusal('Native MAIN replacement requires --plan and the exact --reviewed ID.')
        result = backend.replace_live_files(config, read_plan(args.plan), args.reviewed)
        emit(result)
        return live_exit(result)
    if action == 'restore':
        if not getattr(args, 'backup', None):
            raise core.Refusal('Native MAIN restore requires a verified --backup ID.')
        result = (backend.restore_live_files(config, args.backup, args.reviewed, args.restore_keys) if args.reviewed
                  else backend.review_live_restore(config, args.backup, args.restore_keys))
        emit(result)
        return live_exit(result) if args.reviewed else 0
    if action == 'originals':
        emit(backend.review_deployment_originals(config, args.backup_id))
        return 0
    if action == 'rehearse':
        if args.reviewed:
            result = backend.rehearse_replacement(config, args.keys, args.include_nodes,
                                                   args.reviewed, lambda message: None,
                                                   restore_originals=args.restore_originals)
        else:
            result = backend.review_replacement(config, args.keys, args.include_nodes,
                                                restore_originals=args.restore_originals)
        emit(result)
        return 4 if result['status'].endswith('unknown') else 3 if result['status'] == 'fixture-restore-refused' else 0
    if action == 'list':
        result = backend.list_deployment_operations(config)
    elif action == 'compare':
        result = backend.compare_deployment(config, args.role)
    elif action == 'diff':
        result = backend.diff_deployment(config, args.role, args.key)
    elif action == 'plan':
        result = backend.plan_deployment(config, args.role, args.mode, args.keys)
    else:
        plan = read_plan(args.plan)
        if action == 'backup':
            result = backend.backup_deployment(config, args.role, plan, args.reviewed)
        else:
            result = backend.stage_deployment(config, args.role, plan, args.reviewed, args.backup)
    emit(result)
    if action == 'stage' and result['status'] != 'staged':
        return 4 if result['status'] == 'unknown' else 1
    return 0


def read_plan(filename):
    with Path(filename).open('rb') as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise core.Refusal('Reviewed plan exceeds the CLI size limit.')
    return json.loads(raw)


def live_exit(result):
    return {'verified': 0, 'outcome-unknown': 4, 'refused': 3}.get(result['status'], 1)
