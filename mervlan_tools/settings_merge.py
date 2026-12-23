"""MAIN schema migration and typed edits. Never return values in deployment receipts."""
import json
import re

from . import core, deployment as dep

KEY = 'settings/settings.json'
IDENTITY = {'General.IS_NODE', 'General.NODE_ID'}


def fields(document, prefix=''):
    for name, value in document.items():
        if not re.fullmatch(r'[A-Za-z0-9_-]+', name):
            raise core.Refusal('Unsupported settings key layout.')
        if name.startswith('_'):
            continue
        path = prefix + name
        if isinstance(value, dict):
            yield from fields(value, path + '.')
        else:
            yield path, value


def render(doc):
    # The firmware's line-oriented readers require one field per line,
    # including backup slots and hardware arrays.
    def emit(value, depth=0):
        if not isinstance(value, dict):
            return json.dumps(value, ensure_ascii=False, allow_nan=False)
        indent = '  ' * depth
        body = [indent + '  ' + json.dumps(k) + ': ' + emit(v, depth+1) for k,v in value.items()]
        return '{\n' + ',\n'.join(body) + '\n' + indent + '}'
    from .router_settings import parse
    result = (emit(doc) + '\n').encode()
    if parse(result) != doc:
        raise core.Refusal('Invalid settings conversion.')
    return result


def update(doc, values):
    for path, value in values.items():
        parts = path.split('.')
        target = doc
        for part in parts[:-1]:
            target = target[part]
        target[parts[-1]] = value


def edit(doc, changes):
    old = dict(fields(doc))
    if not isinstance(changes, dict) or not changes:
        raise core.Refusal('Select settings to edit.')
    for path, value in changes.items():
        if (path in IDENTITY or path not in old or type(value) is not type(old[path])
                or isinstance(value, list) and (len(value) != len(old[path]) or
                    any(type(a) is not type(b) or isinstance(a,(list,dict)) for a,b in zip(value,old[path])))):
            raise core.Refusal('Keep the MAIN identity, existing keys and setting types.')
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, str) and re.search(r'[\x00-\x1f"\\]', item):
                raise core.Refusal('Use plain single-line setting values without quotes or backslashes.')
    from .router_settings import OPTIONS
    for key, choices in OPTIONS.items():
        if 'General.'+key in changes and changes['General.'+key] not in choices:
            raise core.Refusal('Unsupported value for ' + key)
    update(doc, changes)
    return render(doc)


def merge(original, template):
    from .router_settings import parse
    live, new = parse(original), parse(template)
    old, defaults = dict(fields(live)), dict(fields(new))
    if old.get('General.IS_NODE') != '0' or defaults.get('General.IS_NODE') != '0':
        raise core.Refusal('Migration requires MAIN settings and a MAIN template.')
    if any(k in old and k not in defaults for k in IDENTITY):
        raise core.Refusal('The template is missing MAIN identity fields.')
    # Update merges compatible values by section/subsection/key. Standalone
    # uploads do not run hardware discovery or recreate backup slots.
    if any(section in live and not isinstance(new.get(section), dict)
           for section in ('Hardware', 'SSH', 'Nodes', 'VLAN', 'WiFi')):
        raise core.Refusal('Template would remove a live device or network section.')
    shared = old.keys() & defaults.keys()
    incompatible = sorted(k for k in shared if type(old[k]) is not type(defaults[k])
                          or isinstance(old[k], list) and defaults[k] and
                          list(map(type, old[k])) != list(map(type, defaults[k])))
    kept = {k:old[k] for k in shared if k not in incompatible}
    for path in old.keys()-defaults.keys():
        if path.startswith('Hardware.') or re.fullmatch(r'General[.]BACKUP_[123]', path):
            kept[path] = old[path]
    update(new, kept)
    summary = dict(added=sorted(defaults.keys()-old.keys()), removed=sorted(old.keys()-defaults.keys()-kept.keys()),
                   incompatible=incompatible, preserved=sorted(kept), template=dep.digest(template))
    if incompatible:
        return None, summary
    return (original if new == live else render(new)), summary


def candidate(operation, original):
    if (operation.router.target['role'] != 'MAIN' or operation.alternate or
            operation.root / KEY in operation.protected or original['state'] != 'file'):
        raise core.Refusal('Migrate an existing MAIN settings file using the checkout template only.')
    data = operation.router.read(dep.CANONICAL+'/'+KEY, original)
    if not dep.matches(data, original):
        raise core.Refusal('MAIN settings changed during review.')
    template = dep.regular(operation.root, KEY)[1]
    dep.inspect_candidate_bytes(template)
    merged, summary = merge(data, template)
    if merged is None:
        raise core.Refusal('Incompatible settings types. Resolve before migration. ' + ', '.join(summary['incompatible']))
    return merged, summary
