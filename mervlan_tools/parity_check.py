"""Maintainer qualification: compare native and SSH views on the same Ubuntu host.

Read-only, explicit saved loopback profile, no router or archive mutations. The
report contains check names/counts rather than private workspace values.
"""
import argparse
import json
import sys

from .remote_session import DEPLOYMENT_READ, DIAGNOSTIC_OPERATIONS, ROUTER_BACKUP_READ, ROUTER_READ
from . import VERSION, core
from .backend import LocalBackend
from .remote_client import ConnectionStore, RemoteBackend


# These fields are implementation/environment details, not workspace state.
CONTEXT_EXCLUSIONS = {'version', 'tools_path', 'environment'}
ROW_EXCLUSIONS = {'deletable', 'reason'}


def workspace_snapshot(workspace):
    return {**workspace, 'context': {k: v for k, v in workspace['context'].items()
                                    if k not in CONTEXT_EXCLUSIONS}}


def inventory_snapshot(inventory):
    return {**inventory, 'locations': sorted(inventory['locations']),
            'warnings': sorted(inventory['warnings']),
            'entries': sorted(({k: v for k, v in row.items() if k not in ROW_EXCLUSIONS}
                               for row in inventory['entries']), key=lambda row: row['path'])}


def local_snapshot(backend):
    config = backend.load_config()
    return {'config': {'configuration': config, **backend.configuration_paths()},
            'workspace': workspace_snapshot(backend.workspace(config)),
            'inventory': inventory_snapshot(backend.list_audits(config))}


def compare(backend, session_factory, profile):
    # The qualifier must not compare two different hosts or enable writes.
    if profile['host'] not in ('127.0.0.1', '::1'):
        raise core.Refusal('Use a saved literal loopback profile (127.0.0.1 or ::1).')
    before = local_snapshot(backend)
    read_only = {**profile, **dict.fromkeys((
        'allow_archive_create', 'allow_config_write', 'allow_router_collect', 'allow_deployment_write',
        'allow_artifact_download', 'allow_live_replacement', 'allow_router_actions', 'allow_router_backups', 'allow_tests', 'allow_test_restarts', 'allow_device_restarts'), False)}
    with session_factory(read_only) as session:
        capabilities = session.capabilities
        remote_config = session.load_config()
        remote_workspace = workspace_snapshot(session.workspace())
        raw_inventory = session.list_audits()
        remote_inventory = inventory_snapshot(raw_inventory)
        remote = {'config': remote_config, 'workspace': remote_workspace,
                  'inventory': remote_inventory}
    # Closing normally is part of the test; any error above is a failed run.
    after = local_snapshot(backend)
    checks = {}
    def check(name, passed):
        checks[name] = 'PASS' if passed else 'FAIL'
    for key in ('config', 'workspace', 'inventory'):
        if before[key] != after[key]:
            checks[key] = 'UNSTABLE'
        else:
            check(key, before[key] == remote[key])
    check('repository_ready', before['workspace']['context'].get('repo_status') == 'ready'
          and remote_workspace['context'].get('repo_status') == 'ready')
    check('read_only_capabilities', capabilities.get('protocol') == 1
          and capabilities.get('router_operations') is False
          and capabilities.get('archive_create') is False
          and set(capabilities.get('operations', [])) - ({'logging.read', 'router.identity-guide', 'docs.preview', 'tests.list'} | set(DIAGNOSTIC_OPERATIONS + DEPLOYMENT_READ + ROUTER_READ + ROUTER_BACKUP_READ)) == {
              'config.get', 'workspace.get', 'archive.list', 'archive.verify-light'})
    check('remote_deletion_disabled', all(row.get('deletable') is False for row in raw_inventory['entries']))
    check('no_inventory_warnings', not before['inventory']['warnings']
          and not remote_inventory['warnings'] and not after['inventory']['warnings'])
    check('graceful_close', session.state == 'disconnected')
    status = ('FAIL' if 'FAIL' in checks.values() else
              'UNSTABLE' if 'UNSTABLE' in checks.values() else 'PASS')
    return {'schema': 1, 'status': status, 'client_version': VERSION,
            'server_version': capabilities.get('version'), 'checks': checks,
            'local_audits': len(before['inventory']['entries']),
            'remote_audits': len(raw_inventory['entries']),
            'scope': 'same-host read-only workspace and audit inventory; no archive creation or verification'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile', help='Existing verified literal loopback connection profile')
    args = parser.parse_args(argv)
    try:
        result = compare(LocalBackend(), RemoteBackend, ConnectionStore().load(args.profile))
    except Exception as exc:
        # Do not print a raw server response, credentials, or paths in the summary.
        print(json.dumps({'schema': 1, 'status': 'ERROR', 'error_type': type(exc).__name__,
                          'instruction': 'Check the saved connection and run remote test for private diagnostics.'}, indent=2))
        return 1
    print(json.dumps(result, indent=2))
    return {'PASS': 0, 'FAIL': 1, 'UNSTABLE': 2}[result['status']]


if __name__ == '__main__':
    sys.exit(main())
