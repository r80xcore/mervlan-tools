"""Review and save MAIN-local MerVLAN settings."""

import json
import re
import tempfile
from pathlib import Path

from . import core, deployment, live_replacement, settings_merge

DESTINATION = deployment.CANONICAL + '/settings/settings.json'
OPTIONS = {
    'EXPERIMENTAL': ('0', '1'),
    'HTML_CLIENT_REFRESH_MINUTES': ('0', '5', '10', '15', '30', '60'),
    'NODE_PARALLELISM': ('1', '2', '3', '4', '5'),
}
SYNC_KEY = 'AUTO_SYNC_SETTINGS'
TRUE = ('1', 'true', 'yes')
FALSE = ('0', 'false', 'no')
MAX_BYTES = 256 * 1024


def parse(data):
    def unique_pairs(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError('Duplicate JSON object key.')
        return result

    def invalid_constant(value):
        raise ValueError('Non-JSON constant.')

    try:
        if len(data) > MAX_BYTES:
            raise ValueError('Settings size limit.')
        document = json.loads(data.decode('utf-8'), object_pairs_hook=unique_pairs,
                              parse_constant=invalid_constant)
        if not isinstance(document, dict):
            raise ValueError('Settings root is not an object.')
        return document
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise core.Refusal('Settings require a bounded UTF-8 JSON object with unique keys.') from exc


def replacement(data, document, changes):
    """Keep the original presentation and all bytes outside the edited values."""
    for key, value in changes.items():
        pattern = rb'(?m)^([ \t]*"' + key.encode('ascii') + rb'"[ \t]*:[ \t]*)"[a-z0-9]+"(?=[ \t]*,?[ \t]*\r?$)'
        data, matches = re.subn(pattern, lambda match: match[1] + b'"' + value.encode('ascii') + b'"', data)
        if matches != 1:
            raise core.Refusal('Settings layout does not match the supported MerVLAN format.')
    expected = {**document, 'General': {**document['General'], **changes}}
    if parse(data) != expected:
        raise core.Refusal('Settings candidate changes values outside the reviewed General fields.')
    return data


def new_paths(live, checkout, prefix=()):
    for key, value in checkout.items():
        if key.startswith('_') or (not prefix and key == 'Hardware'):
            continue
        path = (*prefix, key)
        if key not in live:
            yield '.'.join(path)
        elif isinstance(value, dict) and isinstance(live[key], dict):
            yield from new_paths(live[key], value, path)


def snapshot(operation, migrate=False):
    if type(migrate) is not bool:
        raise core.Refusal('Invalid checkout preview selection.')
    if operation.router.target.get('role') != 'MAIN' or not operation.router.target.get('fingerprint'):
        raise core.Refusal('Use a pinned MAIN to review live settings.')
    original = operation.router.inspect([DESTINATION])[DESTINATION]
    if (original['state'] != 'file' or original.get('size', MAX_BYTES + 1) > MAX_BYTES
            or not {'uid', 'gid', 'mode'} <= original.keys()):
        raise core.Refusal('Live MAIN settings could not be verified.')
    try:
        data = operation.router.read(DESTINATION, original)
    except OSError as exc:
        raise core.Refusal('Live MAIN settings changed or could not be read.') from exc
    if not deployment.matches(data, original):
        raise core.Refusal('Live MAIN settings changed during review.')
    document = parse(data)
    general = document.get('General')
    if not isinstance(general, dict) or general.get('IS_NODE') != '0':
        raise core.Refusal('Live settings do not identify a supported MAIN.')
    nodes = document.get('Nodes')
    configured = isinstance(nodes, dict) and any(
        isinstance(value, str) and value.strip().lower() not in ('', 'none')
        for key, value in nodes.items() if re.fullmatch(r'NODE(?:[1-9]|10)', key))
    fields = {key: value for key, value in general.items() if key in OPTIONS and value in OPTIONS[key]}
    sync = general.get(SYNC_KEY)
    can_toggle = configured and sync in TRUE + FALSE
    reviewed = {'target': operation.router.target, 'original': original, 'nodes_configured': configured,
                'values': fields, 'editable': list(fields), 'can_toggle': can_toggle,
                'disable_auto_sync': sync in FALSE, 'migration': None}
    if not migrate:
        reviewed['fields'] = dict(settings_merge.fields(document))
    if migrate:
        try:
            meta, checkout_data = deployment.regular(operation.root, 'settings/settings.json')
            checkout = parse(checkout_data)
            _, summary = settings_merge.merge(data, checkout_data)
            migration = summary['added']
        except (OSError, RecursionError) as exc:
            raise core.Refusal('Checkout settings could not be inspected.') from exc
        reviewed['migration'] = {'sha256': meta['sha256'], 'new_paths': migration, **summary}
    return {**reviewed, 'id': deployment.digest(deployment.encode(reviewed))}, document, data


def review(operation, migrate=False):
    return snapshot(operation, migrate)[0]


def save(operation, reviewed, changes, disable_auto_sync):
    if (not isinstance(reviewed, dict) or not re.fullmatch(r'[0-9a-f]{64}', str(reviewed.get('id', '')))
            or not isinstance(changes, dict) or type(disable_auto_sync) is not bool):
        raise core.Refusal('An exact settings review and explicit toggle value are required.')
    live_replacement.require_bootstrap(operation)
    current, document, data = snapshot(operation)
    if reviewed['id'] != current['id']:
        raise core.Refusal('MAIN settings changed since review. Open the latest settings before saving.')
    if not all(isinstance(key, str) for key in changes):
        raise core.Refusal('Invalid settings field name.')
    if any('.' in key for key in changes):
        expanded = {('General.' + k if k in OPTIONS else k):v for k,v in changes.items()}
        if len(expanded) != len(changes):
            raise core.Refusal('Duplicate setting edit.')
        if disable_auto_sync != current['disable_auto_sync']:
            if not current['can_toggle']:
                raise core.Refusal('Auto sync unavailable.')
            expanded['General.'+SYNC_KEY] = '0' if disable_auto_sync else '1'
        candidate = settings_merge.edit(document, expanded)
        return publish(operation, current, data, candidate, expanded)
    if any(key not in current['values'] or value not in OPTIONS[key] for key, value in changes.items()):
        raise core.Refusal('Only existing MAIN-local General fields with supported values may be edited.')
    changes = {key: value for key, value in changes.items() if value != current['values'][key]}
    if disable_auto_sync != current['disable_auto_sync']:
        if not current['can_toggle']:
            raise core.Refusal('The saved auto-sync toggle is unavailable for this configuration.')
        changes[SYNC_KEY] = '0' if disable_auto_sync else '1'
    if not changes:
        return {'status': 'unchanged'}
    candidate = replacement(data, document, changes)
    return publish(operation, current, data, candidate, changes)


def publish(operation, current, data, candidate, changes):
    original = current['original']
    candidate_meta = deployment.describe(candidate, original['mode'], original['uid'], original['gid'])
    folder = deployment.storage(operation.config, operation.root, create=True)
    backup = Path(tempfile.mkdtemp(prefix='backup-', dir=folder))
    deployment.write_new(backup / 'original-settings.json', data)
    deployment.write_new(backup / 'candidate-settings.json', candidate)
    for filename, meta in (('original-settings.json', original), ('candidate-settings.json', candidate_meta)):
        if not deployment.matches(deployment.regular(backup, filename)[1], meta):
            raise core.Refusal('The private settings backup could not be verified.')
    deployment.write_new(backup / 'intent.json', deployment.encode(
        {'target': current['target'], 'review_id': current['id'],
         'original': original, 'candidate': candidate_meta, 'fields': sorted(changes)}))
    row = {'key': deployment.SETTINGS, 'source': deployment.SETTINGS, 'destination': DESTINATION,
           'remote': original, 'local': candidate_meta}
    operation_root = operation.root
    checkout = core.repo_info(operation_root) if (operation_root / '.git').exists() else {
        'repo': str(operation_root), 'branch':'', 'head':'', 'dirty':False}
    plan = dict(checkout=checkout, target=current['target'], rows=[row], mode='settings')
    plan['id'] = deployment.digest(deployment.encode(plan))
    for name, payload, expected in [('original-0', data, original), ('candidate-0', candidate, candidate_meta)]:
        deployment.Deployment._capture(backup, name, payload, expected)
    deployment.write_new(backup/'receipt.json', deployment.encode(dict(
        id=backup.name, plan_id=plan['id'], plan=plan, status='verified')))
    return live_replacement.transfer_and_publish(operation, backup.name, current['id'],
        [({'source': 'settings/settings.json', 'destination': DESTINATION}, original, candidate_meta, candidate)])
