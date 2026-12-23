"""Exact MerVLAN comparison, reviewed backups and scratch staging."""
import difflib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
from uuid import uuid4

from . import core
from .deployment_transport import FILE_LIMIT, SCRATCH, VERSION_TOKEN

CANONICAL = '/jffs/addons/mervlan'
PUBLIC = '/www/user/mervlan/index.html'
PREVIEW = 'public/index.html'
MAX_FILES = 12
MAX_BYTES = 4 * 1024 * 1024
RECEIPT = re.compile(r'(backup|stage|restore|live)-[a-z0-9_]{8}')

# MerVLAN control-plane file list (GPLv3), adapted for this toolkit's
# Python allowlist in v0.021 (2026-12-21). See the upstream repair script
# https://github.com/r80xcore/mervlan/blob/main/functions/update_mervlan_repair.sh
# A dirty checkout can supply candidate bytes but cannot expand this mapping.
CONTRACT = """
0644 changelog.txt
0644 mervlan.asp
0644 www/index.html
0755 functions/collect_clients.sh
0755 functions/collect_local_clients.sh
0755 functions/device_support_mapper.sh
0755 functions/dropbear_sshkey_gen.sh
0755 functions/execute_nodes.sh
0755 functions/heal_event.sh
0755 functions/hw_probe.sh
0755 functions/mac_client_meta.sh
0755 functions/mac_refresh.sh
0755 functions/mervlan_backup.sh
0755 functions/mervlan_boot.sh
0755 functions/mervlan_boot_wrap.sh
0755 functions/mervlan_manager.sh
0755 functions/mervlan_node_runner.sh
0755 functions/mervlan_recover.sh
0755 functions/mervlan_trunk.sh
0755 functions/mervlan_wan.sh
0755 functions/post_apply_worker.sh
0755 functions/save_settings.sh
0755 functions/settings_reconcile.sh
0755 functions/service-event-handler.sh
0755 functions/ssh_hostkey_probe.sh
0755 functions/ssh_trust_action.sh
0755 functions/sync_nodes.sh
0755 functions/update_mervlan.sh
0644 functions/update_mervlan_repair.manifest
0755 functions/update_mervlan_repair.sh
0755 install.sh
0644 settings/lib_action_ack.sh
0644 settings/lib_action_lock.sh
0644 settings/lib_action_progress.sh
0644 settings/lib_action_runtime.sh
0644 settings/lib_br0_guard.sh
0644 settings/lib_debug.sh
0644 settings/lib_identity.sh
0644 settings/lib_json.sh
0644 settings/lib_maintenance_recovery.sh
0644 settings/lib_backup_state.sh
0644 settings/lib_mervqt.sh
0644 settings/lib_node_jobs.sh
0644 settings/lib_node_reconcile.sh
0644 settings/lib_settings_reconcile.sh
0644 settings/lib_owner_lock.sh
0644 settings/lib_progress.sh
0644 settings/lib_radio.sh
0644 settings/lib_ssh.sh
0644 settings/lib_ssh_trust.sh
0644 settings/lib_ssid_filter.sh
0644 settings/lib_stp.sh
0644 settings/lib_update_state.sh
0644 settings/log_settings.sh
0644 settings/mac_shield_snapshot.sh
0644 settings/var_settings.sh
0644 templates/mervlan_templates.sh
0755 uninstall.sh
"""
CONTRACT_PATH = 'functions/update_mervlan_repair.manifest'
CONTRACT_BYTES = ('format=2\ncohort=control-plane\n' + CONTRACT.lstrip()).encode('ascii')
LEGACY_MODES = {line[5:]: int(line[:4], 8) for line in CONTRACT.splitlines() if line}
# Additional tracked runtime paths verified in the v0.53.30 main checkout.
# Live settings and private state require their own workflows.
SELFTEST = 'dev-tools/tests/router/mervlan_selftest.sh'
MODES = {**LEGACY_MODES,
         SELFTEST: 0o755,
         'EMERG/mervlan_full_cleanup.sh': 0o755,
         'functions/pull_node_logs.sh': 0o755,
         'functions/update_mervlan_manager.sh': 0o755,
         'www/help.html': 0o644,
         'www/settings/loading_actions.json': 0o644,
         'www/vendor/THIRD_PARTY_LICENSES.md': 0o644,
         'www/vendor/github-markdown-dark.css': 0o644,
         'www/vendor/marked.umd.js': 0o644,
         'www/view_logs.html': 0o644,
         'www/vlan_form_style.css': 0o644,
         'www/vlan_index_style.css': 0o644}
GATES = {
    'preview': 'Public HTML replacement requires verified web path layout.',
    'selected': 'Live replacement needs a qualified maintenance workflow.',
    'full': 'A full update requires a validated installation package and maintenance handoff.',
    'restore': 'Live restoration requires a qualified recovery workflow.',
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def describe(data, mode, uid, gid):
    return {'state': 'file', 'sha256': digest(data), 'size': len(data),
            'mode': mode, 'uid': uid, 'gid': gid}


def regular(root, relative, limit=FILE_LIMIT):
    """Bounded descriptor-relative read with no symlink or hardlink traversal."""
    parts = PurePosixPath(relative).parts
    if not parts or PurePosixPath(relative).is_absolute() or '..' in parts:
        raise core.Refusal('Invalid mapped file.')
    folder = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
            os.close(folder)
            folder = child
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        with os.fdopen(fd, 'rb') as stream:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > limit:
                raise core.Refusal('File is unsafe or exceeds its size limit.')
            data = stream.read(limit + 1)
            after = os.fstat(fd)
            if (len(data) != before.st_size or before.st_mtime_ns != after.st_mtime_ns
                    or before.st_ctime_ns != after.st_ctime_ns):
                raise core.Refusal('File changed while reading.')
        return describe(data, stat.S_IMODE(before.st_mode), before.st_uid, before.st_gid), data
    finally:
        os.close(folder)


def read_chosen_candidate(path):
    if not isinstance(path, str) or not path or not Path(path).is_absolute():
        raise core.Refusal('Choose a file on this computer.')
    try:
        selected = Path(path)
        # Windows does not provide the descriptor-relative POSIX helper.
        before = selected.lstat()
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > FILE_LIMIT
                or getattr(before, 'st_file_attributes', 0) & 0x400):
            raise core.Refusal('Choose a regular file within the size limit.')
        if os.name != 'nt':
            return inspect_candidate_bytes(regular(selected.parent.resolve(strict=True), selected.name)[1])
        with selected.open('rb') as stream:
            opened = os.fstat(stream.fileno())
            if opened != before:
                raise core.Refusal('Selected file identity changed.')
            data = stream.read(FILE_LIMIT + 1)
            after = os.fstat(stream.fileno())
        if (len(data) != before.st_size or after.st_mtime_ns != before.st_mtime_ns
                or after.st_ctime_ns != before.st_ctime_ns or after.st_size != before.st_size):
            raise core.Refusal('Selected file changed while reading.')
        return inspect_candidate_bytes(data)
    except OSError as exc:
        raise core.Refusal('Could not read the selected file.') from exc


def inspect_candidate_bytes(data):
    if (len(data) > FILE_LIMIT or b'\0' in data
            or re.search(rb'-----BEGIN [^\r\n]*PRIVATE KEY-----|^PuTTY-User-Key-File-', data, re.MULTILINE)):
        raise core.Refusal('Choose a bounded text candidate without private key material.')
    return data


def matches(data, expected):
    return len(data) == expected['size'] and digest(data) == expected['sha256']


def write_new(path, data):
    with os.fdopen(
            os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def storage(config, repo, create=False):
    data = core.path(config['data']) if config['data'] else core.default_data()
    folder = data / 'deployment-operations'
    if any(folder.is_relative_to(root) or folder.resolve().is_relative_to(root)
           for root in (repo, core.TOOLS)) or folder.resolve() != folder:
        raise core.Refusal('Deployment records require a private, symlink-free directory outside source.')
    if create:
        if any((parent / '.git').is_file() or (parent / '.git' / 'HEAD').exists()
               for parent in (folder, *folder.parents)):
            raise core.Refusal('Deployment records cannot be written inside a Git worktree.')
        core.private_dir(data)
        core.private_dir(folder)
    if folder.exists():
        private(folder)
    return folder


def private(path):
    s = path.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or stat.S_IMODE(s.st_mode) != 0o700:
        raise core.Refusal('Operation storage must be an owned mode-0700 directory.')


def receipt(folder, name, plan=None):
    if not isinstance(name, str) or not RECEIPT.fullmatch(name):
        raise core.Refusal('Choose an exact operation receipt.')
    path = folder / name
    private(path)
    _, data = regular(path, 'receipt.json', 65536)
    try:
        stored = json.loads(data)
    except ValueError as exc:
        raise core.Refusal('Malformed operation receipt.') from exc
    if (not isinstance(stored, dict) or stored.get('id') != name
            or (plan is not None and stored.get('plan') != plan)):
        raise core.Refusal('Receipt does not match the reviewed operation.')
    return stored


def list_operations(config, repo):
    """Bounded receipt summaries. Only the restore review verifies the live files."""
    folder = storage(config, repo)
    rows = []
    dated = []
    if folder.exists():
        for path in folder.iterdir():
            if RECEIPT.fullmatch(path.name):
                try:
                    dated.append((path.lstat().st_mtime_ns,path))
                except OSError:
                    continue
    for _,path in sorted(dated,reverse=True)[:200]:
        try:
            recorded = receipt(folder,path.name)
            item = {k:recorded[k] for k in ('id','status','plan_id')}
            plan = recorded.get('plan',{})
            target = recorded.get('target') or plan.get('target')
            if target:
                item['target'] = target
            item['timestamp'] = int((path/'receipt.json').lstat().st_mtime)
            for key in ('backup_id','live_id'):
                if key in recorded:
                    item[key] = recorded[key]
            if plan:
                checkout = plan['checkout']
                item['checkout'] = {k:checkout[k] for k in ('repo','branch','head','dirty')}
                item['paths'] = [row['key'] for row in plan['rows']]
                if path.name.startswith('backup-'):
                    item['payload_bytes'] = sum(row[side].get('size',0)
                        for row in plan['rows'] for side in ('remote','local'))
            else:
                item['paths'] = recorded.get('paths',[])
                item['verified_paths'] = recorded.get('verified',[])
            if len(encode(item)) > 24000:
                raise ValueError('Receipt metadata too large.')
            rows.append(item)
        except (OSError,core.Refusal,KeyError,TypeError,ValueError,AttributeError):
            rows.append({'id':path.name,'status':'incomplete-or-unreadable'})
    return {'entries':rows,'total':len(dated)}


def review_originals(config, repo, backup_id):
    folder = storage(config, repo)
    try:
        record = receipt(folder, backup_id)
        plan = record['plan']
        if (plan['checkout']['repo'] != str(repo) or record['plan_id'] != plan['id']
                or digest(encode({k: v for k, v in plan.items() if k != 'id'})) != plan['id']
                or not 1 <= len(plan['rows']) <= MAX_FILES):
            raise core.Refusal('Backup does not match the selected checkout or reviewed plan.')
        path = Deployment(config, repo, None).verify_backup(plan, backup_id)
        originals = []
        for index, row in enumerate(plan['rows']):
            source, destination = live_mapping(row['key'])
            if (source, destination) != (row['source'], row['destination']):
                raise core.Refusal('Backup contains a path outside the reviewed mapping.')
            meta = row['remote']
            originals.append({'destination': destination, 'original': meta,
                              'private_copy': str(path / f'original-{index}') if meta['state'] == 'file' else None})
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise core.Refusal('Verified original-file backup is unavailable.') from exc
    return {'id': backup_id, 'plan_id': plan['id'], 'target': plan['target'], 'originals': originals,
            'status': 'verified-originals', 'live_restore': False}


SETTINGS = 'settings/settings.json'


def extension(key):
    return key not in MODES and bool(re.fullmatch(
        r'(?:(?:functions|settings|templates)/[A-Za-z0-9_-]+[.]sh|www/[A-Za-z0-9_-]+[.](?:js|css|html))', key))


def live_mapping(key):
    if key == SETTINGS or extension(key):
        return key, CANONICAL + '/' + key
    return mapping(key)


def mapping(key):
    source = 'www/index.html' if key == PREVIEW else key
    if source not in MODES:
        raise core.Refusal('Select a file from the exact MerVLAN deployment mapping.')
    return source, PUBLIC if key == PREVIEW else CANONICAL + '/' + source


def comparison_status(local, remote, mode):
    if 'protected' in (local['state'], remote['state']):
        return 'protected'
    if 'unknown' in (local['state'], remote['state']):
        return 'unknown'
    if local['state'] != remote['state']:
        return 'local-only' if local['state'] == 'file' else 'remote-only'
    if local['state'] == 'absent':
        return 'absent'
    if local['sha256'] != remote['sha256']:
        return 'changed'
    if 'mode' not in remote:
        return 'content-identical'
    return 'identical' if mode == remote['mode'] else 'metadata-mismatch'


class Deployment:
    def __init__(self, config, root, router, protected=()):
        self.config = config
        self.root = root
        self.router = router
        self.protected = protected
        self.alternate = None
        self.live = False

    def _local(self, source, tracked, include_versions=False):
        # Like Tests, allow this one optional driver in ignored dev-tools trees.
        if (source != SELFTEST and source not in tracked) or self.root / source in self.protected:
            return {'state': 'protected'}
        try:
            metadata, data = regular(self.root, source)
            if source == SELFTEST or extension(source):
                inspect_candidate_bytes(data)
            if include_versions:
                head = data[:8192].decode('ascii', errors='replace')
                if source.endswith('.sh'):
                    matches = re.findall(
                        r'^#[^\r\n]*?(?:\|\|[ \t]*version[ \t]*(?:="([0-9]+(?:\.[0-9]+)+)"'
                        r'|:[ \t]*([0-9]+(?:\.[0-9]+)+)(?=[ \t\r]|$))'
                        r'|, version ([0-9]+(?:\.[0-9]+)+)\.)',
                        head, flags=re.MULTILINE)
                    versions = {quoted or colon or sentence for quoted, colon, sentence in matches}
                elif source.endswith(('.html', '.css')):
                    opening, closing = ('<!--', '-->') if source.endswith('.html') else ('/*', '*/')
                    name = re.escape(PurePosixPath(source).name)
                    versions = set(re.findall(
                        rf'^[ \t]*{re.escape(opening)} {name} version="({VERSION_TOKEN})" '
                        rf'{re.escape(closing)}[ \t\r]*$',
                        head, flags=re.MULTILINE))
                else:
                    versions = set()
                if len(versions) == 1 and len(value := versions.pop()) <= 32:
                    metadata['version'] = value
            return metadata
        except FileNotFoundError:
            return {'state': 'absent'}
        except core.Refusal:
            return {'state': 'protected'}
        except OSError:
            return {'state': 'protected'}

    def compare(self, keys=None, *, include_versions=False):
        optional = {}
        inventory = keys is None
        extra = set()
        discovered = set()
        if self.live:
            names, _ = core.git(self.root, 'ls-files', '-z', '--cached', '--others', '--exclude-standard',
                                '--', 'functions', 'settings', 'templates', 'www')
            discovered = set(names.split('\0'))
            extra = {name for name in discovered if extension(name) or name == SETTINGS}
            if self.router.target['role'] != 'MAIN':
                extra.discard(SETTINGS)
        if keys is None:
            keys = [*MODES, PREVIEW, *sorted(extra)]
            optional[SELFTEST] = self._local(SELFTEST, set(), include_versions)
            if optional[SELFTEST]['state'] != 'file':
                keys.remove(SELFTEST)
        if (not isinstance(keys, list) or not keys or len(keys) > len(MODES) + 1 + len(extra)
                or any(not isinstance(key, str) for key in keys) or len(set(keys)) != len(keys)):
            raise core.Refusal('Choose distinct mapped files.')
        mapped = [live_mapping(key) if key in extra else mapping(key) for key in keys]
        checkout = core.repo_info(self.root)
        tracked, _ = core.git(self.root, 'ls-files', '-z', '--', *MODES)
        tracked = set(tracked.split('\0')) | extra
        destinations = [destination for _, destination in mapped]
        remote = (self.router.inspect(destinations, include_versions=True) if include_versions
                  else self.router.inspect(destinations))
        rows = []
        for key, (source, destination) in zip(keys, mapped):
            live = remote[destination]
            allowed = tracked
            if self.live and live['state'] == 'absent' and source in discovered:
                allowed = tracked | {source}
            local = optional.get(source) or self._local(source, allowed, include_versions)
            if self.alternate and local['state'] == 'file':
                local = {**local, 'size': len(self.alternate['data']), 'sha256': digest(self.alternate['data'])}
            migration = None
            if extension(key) and live['state'] != 'absent':
                if inventory:
                    continue
                raise core.Refusal('Additional checkout files can only create missing destinations.')
            if key == SETTINGS:
                from . import settings_merge
                try:
                    candidate, migration = settings_merge.candidate(self, live)
                    local = describe(candidate, live['mode'], live['uid'], live['gid'])
                except (OSError, KeyError, core.Refusal) as exc:
                    if not inventory:
                        raise core.Refusal(str(exc)) from exc
                    local = {'state': 'protected', 'reason': str(exc)}
            mode = MODES.get(source, 0o755 if source.startswith('functions/') else 0o644)
            if key == SETTINGS:
                mode = live.get('mode', 0o644)
            eligible = ((self.live or self.router.target['role'] == 'MAIN') and local['state'] == 'file'
                        and (live['state'] == 'absent' or live['state'] == 'file'
                             and {'uid', 'gid', 'mode'} <= live.keys()))
            rows.append({'key': key, 'source': source, 'destination': destination,
                         'local': local, 'remote': live, 'mode': mode, 'eligible': eligible,
                         'status': comparison_status(local, live, mode)})
            if migration:
                rows[-1]['migration'] = migration
            if self.live and live['state'] == 'absent' and key not in (PREVIEW, SETTINGS):
                rows[-1]['create'] = True
        if checkout != core.repo_info(self.root):
            raise core.Refusal('Checkout identity changed during comparison.')
        return {'checkout': checkout, 'target': self.router.target, 'rows': rows, 'activation_gates': GATES}

    def diff(self, key):
        row = self.compare([key])['rows'][0]
        sides = row['remote'], row['local']
        if any(s['state'] != 'file' or s['size'] > 1024 * 1024 for s in sides):
            raise core.Refusal('A text diff requires two present files within the diff size limit.')
        original = self.router.read(row['destination'], sides[0])
        candidate = regular(self.root, row['source'])[1]
        if not matches(original, sides[0]) or not matches(candidate, sides[1]):
            raise core.Refusal('Files changed during diff.')
        try:
            before, after = [data.decode('utf-8').splitlines(keepends=True) for data in (original, candidate)]
        except UnicodeError as exc:
            raise core.Refusal('Text diff requires UTF-8 files.') from exc
        if b'\0' in original or b'\0' in candidate or max(len(before), len(after)) > 30000:
            raise core.Refusal('Binary or oversized text diff.')
        diff = difflib.unified_diff(before, after, row['destination'], row['source'])
        output = ''
        for line in diff:
            if not line.endswith('\n'):
                line += '\n\\ No newline at end of file\n'
            if len(output) + len(line) > 65536:
                return {'diff': output, 'truncated': True}
            output += line
        return {'diff': output, 'truncated': False}

    def plan(self, mode, keys):
        if self.alternate and (not self.live or not isinstance(keys, list) or len(keys) != 1):
            raise core.Refusal('Choose one reviewed destination for an alternate file.')
        if (mode not in ('preview', 'selected') or not isinstance(keys, list)
                or not 1 <= len(keys) <= MAX_FILES or (mode == 'preview') != (keys == [PREVIEW])
                or (mode == 'selected' and PREVIEW in keys and not self.live)):
            raise core.Refusal('Choose the exact public preview or bounded canonical selection. ' + GATES['full'])
        contract = CONTRACT_BYTES
        if PREVIEW in keys:
            try:
                manifest = regular(self.root, CONTRACT_PATH)[1]
            except (OSError, core.Refusal) as exc:
                raise core.Refusal('Public preview planning requires the qualified maintenance manifest.') from exc
            if manifest != contract:
                raise core.Refusal('Public preview planning requires the qualified maintenance manifest.')
        plan = self.compare(keys)
        rows = plan['rows']
        if self.alternate and any(row.get('create') for row in rows):
            raise core.Refusal('New files must come directly from the checkout.')
        if not all(row['eligible'] for row in rows) or not plan['target']['fingerprint']:
            raise core.Refusal('A plan requires a pinned eligible router and exact original metadata or confirmed absence.')
        if sum(row[side].get('size', 0) for row in rows for side in ('local', 'remote')) > MAX_BYTES:
            raise core.Refusal('Selected files exceed the operation byte budget.')
        if any(row['source'] not in LEGACY_MODES for row in rows):
            contract = encode(MODES)
        plan.update(mode=mode, schema=1, contract_sha256=digest(contract))
        if self.alternate:
            plan['alternate'] = {key: self.alternate[key] for key in ('kind', 'value')}
        if self.live and plan['target']['role'].startswith('NODE'):
            from . import boot_recovery
            token = boot_recovery.review(self.router, keys)
            if token:
                if self.alternate or any(r.get('create') for r in rows):
                    raise core.Refusal('Failed-boot recovery requires the selected checkout files.')
                plan['boot_recovery'] = token
        plan['id'] = digest(encode(plan))
        return plan

    def revalidate(self, plan, reviewed):
        if not isinstance(plan, dict) or plan.get('id') != reviewed or not isinstance(reviewed, str):
            raise core.Refusal('Exact reviewed plan ID required.')
        try:
            keys = [row['key'] for row in plan['rows']]
            current = self.plan(plan['mode'], keys)
        except (KeyError, TypeError) as exc:
            raise core.Refusal('Invalid reviewed deployment plan.') from exc
        if encode(current) != encode(plan):
            raise core.Refusal('Plan is stale: source bytes, checkout, target or original files changed.')
        return current

    def backup(self, plan, reviewed):
        plan = self.revalidate(plan, reviewed)
        folder = storage(self.config, self.root, create=True)
        path = Path(tempfile.mkdtemp(prefix='backup-', dir=folder))
        write_new(path / 'intent.json', encode({'id': path.name, 'plan_id': reviewed, 'plan': plan}))
        for index, row in enumerate(plan['rows']):
            if row['key'] == SETTINGS:
                from .settings_merge import candidate as merge_settings
                candidate, summary = merge_settings(self, row['remote'])
                if summary != row['migration']:
                    raise core.Refusal('Settings template changed since review.')
            else:
                candidate = self.alternate['data'] if self.alternate else regular(self.root, row['source'])[1]
            self._capture(path, f'candidate-{index}', candidate, row['local'])
            if row['remote']['state'] == 'file':
                original = self.router.read(row['destination'], row['remote'])
                self._capture(path, f'original-{index}', original, row['remote'])
        self.revalidate(plan, reviewed)
        record = {'id': path.name, 'plan_id': reviewed, 'plan': plan, 'status': 'verified'}
        write_new(path / 'receipt.json', encode(record))
        return record

    @staticmethod
    def _capture(path, name, data, expected):
        if not matches(data, expected):
            raise core.Refusal('Backup input no longer matches the reviewed digest.')
        write_new(path / name, data)
        if not matches(regular(path, name)[1], expected):
            raise core.Refusal('Independent backup readback failed.')

    def verify_backup(self, plan, backup_id):
        folder = storage(self.config, self.root)
        record = receipt(folder, backup_id, plan)
        if not backup_id.startswith('backup-') or record.get('status') != 'verified':
            raise core.Refusal('A verified original and candidate backup is required.')
        path = folder / backup_id
        for index, row in enumerate(plan['rows']):
            for prefix, side in (('candidate', 'local'), ('original', 'remote')):
                expected = row[side]
                name = f'{prefix}-{index}'
                if expected['state'] == 'absent':
                    if os.path.lexists(path / name):
                        raise core.Refusal('Backup contradicts confirmed absence.')
                elif not matches(regular(path, name)[1], expected):
                    raise core.Refusal('Backup payload digest mismatch.')
        return path

    def stage(self, plan, reviewed, backup_id):
        plan = self.revalidate(plan, reviewed)
        source = self.verify_backup(plan, backup_id)
        files = [regular(source, f'candidate-{i}')[1] for i in range(len(plan['rows']))]
        if any(not matches(data, row['local']) for data, row in zip(files, plan['rows'])):
            raise core.Refusal('Candidate backup changed after verification.')
        path = Path(tempfile.mkdtemp(prefix='stage-', dir=source.parent))
        run = SCRATCH + '/stage-' + uuid4().hex
        record = {'id': path.name, 'plan_id': reviewed, 'plan': plan, 'backup_id': backup_id,
                  'files': [], 'status': 'unknown', 'scratch': run}
        write_new(path / 'intent.json', encode(record))
        try:
            self.router.start_stage(run, sum(map(len, files)))
        except core.Refusal as exc:
            record.update(status='refused', reason=str(exc))
            write_new(path / 'receipt.json', encode(record))
            return record
        except (OSError, ValueError):
            write_new(path / 'receipt.json', encode(record))
            return record
        try:
            for index, data in enumerate(files):
                destination = self.router.stage_file(record['scratch'], index, data)
                actual = self.router.inspect([destination])[destination]
                expected = plan['rows'][index]['local']
                if actual['state'] == 'unknown':
                    break
                if (any(actual.get(k) != expected[k] for k in ('sha256', 'size'))
                        or actual.get('mode') != 0o600 or actual.get('uid') != self.router.owner
                        or not matches(self.router.read(destination, actual), expected)):
                    record['status'] = 'verification-failed'
                    break
                record['files'].append({'path': destination, 'sha256': actual['sha256'], 'status': 'verified'})
                write_new(path / f'file-{index}.json', encode(record['files'][-1]))
            else:
                record['status'] = 'staged'
        except core.Refusal as exc:
            record.update(status='refused', reason=str(exc))
        except (OSError, ValueError):
            record['status'] = 'unknown'
        write_new(path / 'receipt.json', encode(record))
        return record
