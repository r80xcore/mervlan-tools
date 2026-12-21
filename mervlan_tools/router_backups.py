"""MAIN router backup listing, pull, push, and reviewed local deletion.

Operates strictly on MerVLAN backup archives inside /jffs/addons/mervlan_backups
on a pinned MAIN router and private mode-0700 host storage under
<private_data>/router-backups/. Helper scripts (recover.sh, recovery_state.sh,
update_state.sh) and repair artifacts are ignored.
"""
import hashlib
import os
from pathlib import Path
import re
import shlex
import stat
from uuid import uuid4

from . import core, deployment
from .deployment_transport import HEX, METADATA, RouterFiles

ROUTER_PARENT = '/jffs/addons'
ROUTER_DIR = '/jffs/addons/mervlan_backups'
MAX_BACKUP_BYTES = 16 * 1024 * 1024
MAX_META_BYTES = 4096
JFFS_RESERVE_KB = 5120
MAX_ENTRIES = 128

# Exact filename allowlist matching mb_is_archive_id in MerVLAN's mervlan_backup.sh.
AUTO_RE = re.compile(r'^mervlan\.backup\.([A-Za-z0-9_-]+)\.tar\.gz$')
MANUAL_RE = re.compile(
    r'^mervlan\.manual\.backup\.([0-9]{8}-[0-9]{6})\.([A-Za-z0-9][A-Za-z0-9_-]{0,23})\.tar\.gz$'
)
MD5_RE = re.compile(r'^[0-9a-fA-F]{32}$')
TS_RE = re.compile(r'^[0-9]{8}-[0-9]{6}$')

PARENT_CHECK = r'''
safe_chain() {
    for d in /jffs /jffs/addons; do
        [ ! -L "$d" ] && [ -d "$d" ] && [ -r "$d" ] && [ -x "$d" ] || return 1
    done
}
'''

LIST_SCRIPT = METADATA + PARENT_CHECK + f'''
set -u
safe_chain || {{ echo 'protected parent'; exit 0; }}
root={shlex.quote(ROUTER_DIR)}
if [ -L "$root" ]; then echo 'protected linked-dir'; exit 0; fi
if [ ! -e "$root" ]; then echo 'absent'; exit 0; fi
if [ ! -d "$root" ] || [ ! -r "$root" ] || [ ! -x "$root" ]; then echo 'protected unreadable-dir'; exit 0; fi
echo 'present'
count=0
for p in "$root"/mervlan.backup.*.tar.gz "$root"/mervlan.manual.backup.*.tar.gz; do
    [ -e "$p" ] || [ -L "$p" ] || continue
    [ ! -L "$p" ] && [ -f "$p" ] && [ -r "$p" ] || continue
    m=$(path_metadata "$p") || continue
    set -- $m
    [ "$#" -eq 5 ] && [ "$5" = 1 ] || continue
    size=$1
    name=${{p##*/}}
    meta_present=0
    meta_size=0
    mp="${{p}}.meta"
    if [ ! -L "$mp" ] && [ -f "$mp" ] && [ -r "$mp" ]; then
        mm=$(path_metadata "$mp") || mm=''
        set -- $mm
        if [ "$#" -eq 5 ] && [ "$5" = 1 ]; then
            meta_present=1
            meta_size=$1
        fi
    fi
    printf 'entry %s %s %s %s\\n' "$name" "$size" "$meta_present" "$meta_size"
    count=$((count + 1))
    [ "$count" -lt {MAX_ENTRIES} ] || break
done
'''

REFUSAL_REASONS = {
    'parent': 'Router /jffs/addons directory is absent, inaccessible, or a symlink.',
    'linked-dir': '/jffs/addons/mervlan_backups is a symlink and cannot be used.',
    'unreadable-dir': '/jffs/addons/mervlan_backups is not an accessible directory.',
    'absent-dir': '/jffs/addons/mervlan_backups does not exist on MAIN.',
    'absent': 'Selected backup was not found on MAIN.',
    'unsafe-file': 'Selected backup file is a symlink, hard-linked, or not a readable regular file.',
    'unsafe-meta': 'Selected backup .meta file is a symlink, hard-linked, or not a readable regular file.',
    'size-limit': 'Selected backup exceeds the bounded transfer size limit.',
    'meta-size-limit': 'Selected backup .meta file exceeds its size limit.',
    'hash-failed': 'MAIN could not compute the backup SHA-256 digest.',
    'exists': 'A backup with this filename already exists on MAIN; overwrite is disabled.',
    'mkdir': 'Could not create /jffs/addons/mervlan_backups on MAIN.',
    'chmod': 'Could not set mode 0700 on /jffs/addons/mervlan_backups.',
    'space-check': 'Could not verify available JFFS space on MAIN.',
    'no-space': 'Insufficient free JFFS space on MAIN (5 MiB reserve required).',
    'stage-mismatch': 'Staged backup on MAIN did not match verified size, mode, or SHA-256.',
    'publish-failed': 'Could not publish staged backup files into /jffs/addons/mervlan_backups.',
    'verify-failed': 'Published backup failed readback verification on MAIN.',
}


def _format_timestamp(raw):
    if TS_RE.fullmatch(raw):
        return f'{raw[0:4]}-{raw[4:6]}-{raw[6:8]} {raw[9:11]}:{raw[11:13]}:{raw[13:15]}'
    return 'unknown'


def validate_backup_name(name):
    """Validate an exact MerVLAN backup filename and return (kind, timestamp, tag)."""
    if (not isinstance(name, str) or not name or len(name) > 128
            or '/' in name or '\\' in name or '..' in name):
        raise core.Refusal('Choose a valid MerVLAN backup filename.')
    manual = MANUAL_RE.fullmatch(name)
    if manual:
        return 'manual', _format_timestamp(manual.group(1)), manual.group(2)
    auto = AUTO_RE.fullmatch(name)
    if auto:
        tail = auto.group(1)
        ts = _format_timestamp(tail[:15]) if len(tail) >= 15 else 'unknown'
        return 'automatic', ts, ''
    raise core.Refusal('Choose a valid MerVLAN backup filename.')


def parse_meta(data, expected_archive):
    """Parse and validate a MerVLAN .tar.gz.meta file."""
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_META_BYTES:
        raise core.Refusal('Backup .meta file exceeds its size limit.')
    try:
        text = bytes(data).decode('utf-8')
    except UnicodeError as exc:
        raise core.Refusal('Backup .meta file is not valid UTF-8.') from exc
    values = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        key, sep, value = line.partition('=')
        if not sep:
            raise core.Refusal('Malformed line in backup .meta file.')
        values[key.strip()] = value.strip()
    if (values.get('format') != '1' or values.get('archive') != expected_archive
            or values.get('algorithm') != 'md5'):
        raise core.Refusal('Backup .meta file does not match the expected MerVLAN format or archive name.')
    checksum = values.get('checksum', '')
    if not MD5_RE.fullmatch(checksum):
        raise core.Refusal('Backup .meta file has an invalid MD5 checksum.')
    created = values.get('created', 'unknown')
    if len(created) > 64 or any(ord(c) < 32 or ord(c) == 127 for c in created):
        created = 'unknown'
    return {
        'format': '1',
        'archive': expected_archive,
        'algorithm': 'md5',
        'checksum': checksum.lower(),
        'created': created or 'unknown',
    }


def verify_meta(archive_bytes, meta_bytes, name):
    """Verify .meta format and confirm its MD5 matches the archive bytes."""
    meta = parse_meta(meta_bytes, name)
    actual_md5 = hashlib.md5(archive_bytes).hexdigest()
    if actual_md5 != meta['checksum']:
        raise core.Refusal('Backup archive MD5 does not match its .meta checksum.')
    return meta


def file_identity(dir_stat, file_stat):
    token = (f'{dir_stat.st_dev}:{dir_stat.st_ino}:{file_stat.st_dev}:{file_stat.st_ino}:'
             f'{file_stat.st_size}:{file_stat.st_mtime_ns}:{file_stat.st_ctime_ns}')
    return hashlib.sha256(token.encode('ascii')).hexdigest()


def storage(config, repo=None, create=False):
    """Return the private mode-0700 host directory for pulled MAIN router backups."""
    data = core.path(config['data']) if config['data'] else core.default_data()
    folder = data / 'router-backups'
    for source in (repo, core.TOOLS):
        if source is not None and (folder.is_relative_to(source) or folder.resolve().is_relative_to(source)):
            raise core.Refusal('Router backup storage must be outside the source checkout and toolkit.')
    if data.is_symlink() or folder.is_symlink():
        raise core.Refusal('Router backup storage cannot use symlink directories.')
    if create:
        if any((parent / '.git').is_file() or (parent / '.git' / 'HEAD').exists()
               for parent in (folder, *folder.parents)):
            raise core.Refusal('Router backup storage cannot be written inside a Git worktree.')
        core.private_dir(data)
        core.private_dir(folder)
    if folder.exists():
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise core.Refusal('Router backup storage must be an owned mode-0700 directory.')
    return folder


def _read_dir_file(dir_fd, name, limit):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    with os.fdopen(fd, 'rb') as stream:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                or before.st_uid != os.getuid() or before.st_size > limit):
            raise core.Refusal('Local router backup file is unsafe or exceeds its size limit.')
        data = stream.read(limit + 1)
        after = os.fstat(fd)
        if (len(data) != before.st_size or before.st_mtime_ns != after.st_mtime_ns
                or before.st_ctime_ns != after.st_ctime_ns):
            raise core.Refusal('Local router backup file changed while reading.')
    return before, data


def list_local(config, repo=None):
    """List locally pulled MAIN router backups stored on the Ubuntu host."""
    folder = storage(config, repo, create=False)
    if not folder.exists():
        return {'directory': str(folder), 'entries': []}
    entries = []
    dir_fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        dir_stat = os.fstat(dir_fd)
        if not stat.S_ISDIR(dir_stat.st_mode) or dir_stat.st_uid != os.getuid() or stat.S_IMODE(dir_stat.st_mode) != 0o700:
            raise core.Refusal('Router backup storage must be an owned mode-0700 directory.')
        names = sorted(os.listdir(dir_fd), reverse=True)
        for name in names:
            try:
                kind, timestamp, tag = validate_backup_name(name)
            except core.Refusal:
                continue
            try:
                st, data = _read_dir_file(dir_fd, name, MAX_BACKUP_BYTES)
            except (OSError, core.Refusal):
                continue
            sha256 = deployment.digest(data)
            md5 = hashlib.md5(data).hexdigest()
            meta_present = False
            meta_valid = None
            created = 'unknown'
            meta_name = name + '.meta'
            try:
                _, meta_bytes = _read_dir_file(dir_fd, meta_name, MAX_META_BYTES)
                meta_present = True
                try:
                    meta = verify_meta(data, meta_bytes, name)
                    meta_valid = True
                    created = meta['created']
                except core.Refusal:
                    meta_valid = False
            except FileNotFoundError:
                pass
            except (OSError, core.Refusal):
                meta_present = True
                meta_valid = False
            entries.append({
                'name': name,
                'kind': kind,
                'timestamp': timestamp,
                'tag': tag,
                'size': len(data),
                'sha256': sha256,
                'md5': md5,
                'identity': file_identity(dir_stat, st),
                'meta_present': meta_present,
                'meta_valid': meta_valid,
                'created': created,
            })
            if len(entries) >= MAX_ENTRIES:
                break
    finally:
        os.close(dir_fd)
    return {'directory': str(folder), 'entries': entries}


def _pinned_main(settings):
    router = RouterFiles(settings, 'MAIN')
    if not router.target['fingerprint']:
        raise core.Refusal('Verify the MAIN router host key in Diagnostics first.')
    return router


def _refuse_reason(reason, detail=''):
    message = REFUSAL_REASONS.get(reason, 'MAIN backup operation refused.')
    if reason == 'no-space' and detail:
        message = f'{message} Available: {detail} KiB.'
    raise core.Refusal(message)


def list_remote(settings, router=None):
    """List MerVLAN backup archives in /jffs/addons/mervlan_backups on pinned MAIN."""
    router = router or _pinned_main(settings)
    output = router._request(LIST_SCRIPT, limit=131072, seconds=25, isolated=True).decode('ascii')
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines:
        raise OSError('MAIN returned an empty backup listing.')
    header = lines[0].split()
    if header[0] == 'protected':
        _refuse_reason(header[1] if len(header) > 1 else 'unreadable-dir')
    if header == ['absent']:
        return {'target': router.target, 'directory': ROUTER_DIR, 'directory_exists': False, 'entries': []}
    if header != ['present']:
        raise OSError('Unexpected backup listing response from MAIN.')
    entries = []
    for line in lines[1:]:
        parts = line.split()
        if len(parts) != 5 or parts[0] != 'entry':
            continue
        _, name, size_text, meta_flag, meta_size_text = parts
        try:
            kind, timestamp, tag = validate_backup_name(name)
        except core.Refusal:
            continue
        if not (size_text.isascii() and size_text.isdecimal()
                and meta_flag in ('0', '1')
                and meta_size_text.isascii() and meta_size_text.isdecimal()):
            continue
        size = int(size_text)
        meta_size = int(meta_size_text)
        entries.append({
            'name': name,
            'kind': kind,
            'timestamp': timestamp,
            'tag': tag,
            'size': size,
            'within_limit': size <= MAX_BACKUP_BYTES,
            'meta_present': meta_flag == '1',
            'meta_size': meta_size if meta_flag == '1' else 0,
        })
    entries.sort(key=lambda item: item['name'], reverse=True)
    return {'target': router.target, 'directory': ROUTER_DIR, 'directory_exists': True, 'entries': entries}


def _inspect_pair_script(name):
    q_dir = shlex.quote(ROUTER_DIR)
    q_archive = shlex.quote(f'{ROUTER_DIR}/{name}')
    q_meta = shlex.quote(f'{ROUTER_DIR}/{name}.meta')
    return METADATA + PARENT_CHECK + f'''
set -u
safe_chain || {{ echo 'refused parent'; exit 0; }}
root={q_dir}
if [ -L "$root" ]; then echo 'refused linked-dir'; exit 0; fi
if [ ! -e "$root" ]; then echo 'refused absent-dir'; exit 0; fi
if [ ! -d "$root" ] || [ ! -r "$root" ] || [ ! -x "$root" ]; then echo 'refused unreadable-dir'; exit 0; fi
p={q_archive}
if [ ! -e "$p" ] && [ ! -L "$p" ]; then echo 'refused absent'; exit 0; fi
if [ -L "$p" ] || [ ! -f "$p" ] || [ ! -r "$p" ]; then echo 'refused unsafe-file'; exit 0; fi
m=$(path_metadata "$p") || {{ echo 'refused unsafe-file'; exit 0; }}
set -- $m
if [ "$#" -ne 5 ] || [ "$5" != 1 ]; then echo 'refused unsafe-file'; exit 0; fi
size=$1
if [ "$size" -gt {MAX_BACKUP_BYTES} ]; then echo 'refused size-limit'; exit 0; fi
h=$(openssl dgst -sha256 <"$p") || {{ echo 'refused hash-failed'; exit 0; }}
printf 'archive %s %s\\n' "$size" "${{h##* }}"
mp={q_meta}
if [ ! -e "$mp" ] && [ ! -L "$mp" ]; then
    echo 'meta absent'
    exit 0
fi
if [ -L "$mp" ] || [ ! -f "$mp" ] || [ ! -r "$mp" ]; then echo 'refused unsafe-meta'; exit 0; fi
mm=$(path_metadata "$mp") || {{ echo 'refused unsafe-meta'; exit 0; }}
set -- $mm
if [ "$#" -ne 5 ] || [ "$5" != 1 ]; then echo 'refused unsafe-meta'; exit 0; fi
msize=$1
if [ "$msize" -gt {MAX_META_BYTES} ]; then echo 'refused meta-size-limit'; exit 0; fi
mh=$(openssl dgst -sha256 <"$mp") || {{ echo 'refused hash-failed'; exit 0; }}
printf 'meta file %s %s\\n' "$msize" "${{mh##* }}"
'''


def _read_router_file_script(path, expected_size, expected_sha256):
    q_dir = shlex.quote(ROUTER_DIR)
    q_path = shlex.quote(path)
    q_sha = shlex.quote(expected_sha256)
    return METADATA + PARENT_CHECK + f'''
set -eu
safe_chain
root={q_dir}
[ ! -L "$root" ] && [ -d "$root" ] && [ -r "$root" ] && [ -x "$root" ]
p={q_path}
[ ! -L "$p" ] && [ -f "$p" ] && [ -r "$p" ]
m=$(path_metadata "$p")
set -- $m
[ "$#" -eq 5 ] && [ "$1" = {expected_size} ] && [ "$5" = 1 ]
h=$(openssl dgst -sha256 <"$p")
[ "${{h##* }}" = {q_sha} ]
head -c {expected_size + 1} "$p"
'''


def _read_router_file(router, path, expected_size, expected_sha256, *, seconds=60):
    script = _read_router_file_script(path, expected_size, expected_sha256)
    data = router._request(script, limit=expected_size + 2, seconds=seconds, isolated=True)
    if len(data) != expected_size or deployment.digest(data) != expected_sha256:
        raise core.Refusal('Transferred router backup file failed SHA-256 verification.')
    return data


def pull_backup(config, settings, name, repo=None, router=None):
    """Pull one verified MerVLAN backup (and .meta if present) from MAIN to host storage."""
    kind, timestamp, tag = validate_backup_name(name)
    folder = storage(config, repo, create=True)
    archive_dest = folder / name
    meta_dest = folder / (name + '.meta')
    if os.path.lexists(archive_dest) or os.path.lexists(meta_dest):
        raise core.Refusal('Backup already exists locally; delete the local copy first or choose another backup.')
    router = router or _pinned_main(settings)
    raw_info = router._request(_inspect_pair_script(name), limit=4096, seconds=25, isolated=True).decode('ascii')
    lines = [line.strip() for line in raw_info.splitlines() if line.strip()]
    if not lines:
        raise OSError('MAIN returned an empty backup inspection response.')
    for line in lines:
        parts = line.split()
        if parts and parts[0] == 'refused':
            _refuse_reason(parts[1] if len(parts) > 1 else 'unsafe-file')
    if len(lines) != 2:
        raise OSError('Unexpected backup inspection output from MAIN.')
    a_parts = lines[0].split()
    m_parts = lines[1].split()
    if (len(a_parts) != 3 or a_parts[0] != 'archive'
            or not (a_parts[1].isascii() and a_parts[1].isdecimal())
            or not HEX.fullmatch(a_parts[2])):
        raise OSError('Invalid archive metadata from MAIN.')
    archive_size = int(a_parts[1])
    archive_sha = a_parts[2]
    if archive_size > MAX_BACKUP_BYTES:
        _refuse_reason('size-limit')
    meta_expected = None
    if m_parts == ['meta', 'absent']:
        pass
    elif (len(m_parts) == 4 and m_parts[:2] == ['meta', 'file']
          and m_parts[2].isascii() and m_parts[2].isdecimal() and HEX.fullmatch(m_parts[3])):
        meta_size = int(m_parts[2])
        if meta_size > MAX_META_BYTES:
            _refuse_reason('meta-size-limit')
        meta_expected = (meta_size, m_parts[3])
    else:
        raise OSError('Invalid .meta metadata from MAIN.')

    archive_bytes = _read_router_file(router, f'{ROUTER_DIR}/{name}', archive_size, archive_sha, seconds=60)
    if len(archive_bytes) < 2 or archive_bytes[:2] != b'\x1f\x8b':
        raise core.Refusal('Pulled backup is not a valid gzip (.tar.gz) archive.')
    meta_bytes = None
    parsed_meta = None
    if meta_expected is not None:
        meta_bytes = _read_router_file(router, f'{ROUTER_DIR}/{name}.meta',
                                       meta_expected[0], meta_expected[1], seconds=25)
        parsed_meta = verify_meta(archive_bytes, meta_bytes, name)

    written = []
    try:
        if meta_bytes is not None:
            deployment.write_new(meta_dest, meta_bytes)
            written.append(meta_dest)
        deployment.write_new(archive_dest, archive_bytes)
        written.append(archive_dest)
    except FileExistsError as exc:
        for created in written:
            try:
                created.unlink()
            except OSError:
                pass
        raise core.Refusal('Backup already exists locally; overwrite is disabled.') from exc
    except BaseException:
        for created in written:
            try:
                created.unlink()
            except OSError:
                pass
        raise

    dir_stat = folder.lstat()
    file_stat = archive_dest.lstat()
    return {
        'status': 'pulled',
        'target': router.target,
        'name': name,
        'kind': kind,
        'timestamp': timestamp,
        'tag': tag,
        'size': len(archive_bytes),
        'sha256': archive_sha,
        'md5': hashlib.md5(archive_bytes).hexdigest(),
        'meta_present': meta_bytes is not None,
        'created': parsed_meta['created'] if parsed_meta else 'unknown',
        'path': str(archive_dest),
        'identity': file_identity(dir_stat, file_stat),
    }


def _push_preflight_script(name, required_kb):
    q_dir = shlex.quote(ROUTER_DIR)
    q_parent = shlex.quote(ROUTER_PARENT)
    q_target = shlex.quote(f'{ROUTER_DIR}/{name}')
    q_meta = shlex.quote(f'{ROUTER_DIR}/{name}.meta')
    return PARENT_CHECK + f'''
set -u
safe_chain || {{ echo 'refused parent'; exit 0; }}
root={q_dir}
if [ -L "$root" ]; then echo 'refused linked-dir'; exit 0; fi
if [ -e "$root" ]; then
    if [ ! -d "$root" ] || [ ! -w "$root" ] || [ ! -x "$root" ]; then
        echo 'refused unreadable-dir'
        exit 0
    fi
    if [ -e {q_target} ] || [ -L {q_target} ] || [ -e {q_meta} ] || [ -L {q_meta} ]; then
        echo 'refused exists'
        exit 0
    fi
fi
space=$(df -Pk {q_parent} 2>/dev/null) || {{ echo 'refused space-check'; exit 0; }}
avail=$(printf '%s\\n' "$space" | awk 'NR == 2 {{ print $4 }}')
case "$avail" in ''|*[!0-9]*) echo 'refused space-check'; exit 0 ;; esac
if [ "$avail" -lt {required_kb} ]; then
    printf 'refused no-space %s\\n' "$avail"
    exit 0
fi
created=0
if [ ! -e "$root" ]; then
    umask 077
    mkdir "$root" 2>/dev/null || {{ echo 'refused mkdir'; exit 0; }}
    chmod 700 "$root" 2>/dev/null || {{ echo 'refused chmod'; exit 0; }}
    created=1
fi
printf 'ready %s\\n' "$created"
'''


def _push_stage_script(tmp_path):
    q_dir = shlex.quote(ROUTER_DIR)
    q_tmp = shlex.quote(tmp_path)
    return PARENT_CHECK + f'''
set -eu
safe_chain
root={q_dir}
[ ! -L "$root" ] && [ -d "$root" ] && [ -w "$root" ] && [ -x "$root" ]
umask 077
set -C
cat > {q_tmp}
chmod 600 {q_tmp}
'''


def _build_publish_script(name, archive_size, archive_sha, tmp_archive,
                          meta_size=None, meta_sha=None, tmp_meta=None):
    q_dir = shlex.quote(ROUTER_DIR)
    q_target = shlex.quote(f'{ROUTER_DIR}/{name}')
    q_meta = shlex.quote(f'{ROUTER_DIR}/{name}.meta')
    q_tmp_archive = shlex.quote(tmp_archive)
    cleanup_paths = f'{q_tmp_archive} {shlex.quote(tmp_meta)}' if tmp_meta else q_tmp_archive

    verify_meta_stage = ''
    publish_meta = ''
    verify_meta_final = ''
    if tmp_meta is not None:
        q_tmp_meta = shlex.quote(tmp_meta)
        q_meta_sha = shlex.quote(meta_sha)
        verify_meta_stage = (
            f'verify_file {q_tmp_meta} {meta_size} {q_meta_sha} '
            '|| { cleanup; echo "refused stage-mismatch"; exit 0; }\n'
        )
        publish_meta = (
            f'mv {q_tmp_meta} {q_meta} 2>/dev/null '
            '|| { cleanup; echo "refused publish-failed"; exit 0; }\n'
        )
        verify_meta_final = (
            f'verify_file {q_meta} {meta_size} {q_meta_sha} '
            '|| { echo "refused verify-failed"; exit 0; }\n'
        )

    return METADATA + PARENT_CHECK + f'''
set -u
cleanup() {{
    rm -f {cleanup_paths} 2>/dev/null || :
}}
verify_file() {{
    vf_path=$1
    vf_size=$2
    vf_sha=$3
    [ ! -L "$vf_path" ] && [ -f "$vf_path" ] && [ -r "$vf_path" ] || return 1
    vf_meta=$(path_metadata "$vf_path") || return 1
    set -- $vf_meta
    [ "$#" -eq 5 ] && [ "$1" = "$vf_size" ] && [ "$5" = 1 ] || return 1
    case "$2" in 600|0600) ;; *) return 1 ;; esac
    vf_hash=$(openssl dgst -sha256 <"$vf_path") || return 1
    [ "${{vf_hash##* }}" = "$vf_sha" ]
}}
safe_chain || {{ cleanup; echo 'refused parent'; exit 0; }}
root={q_dir}
if [ -L "$root" ]; then cleanup; echo 'refused linked-dir'; exit 0; fi
if [ ! -d "$root" ] || [ ! -w "$root" ] || [ ! -x "$root" ]; then cleanup; echo 'refused unreadable-dir'; exit 0; fi
verify_file {q_tmp_archive} {archive_size} {shlex.quote(archive_sha)} || {{ cleanup; echo 'refused stage-mismatch'; exit 0; }}
{verify_meta_stage}if [ -e {q_target} ] || [ -L {q_target} ] || [ -e {q_meta} ] || [ -L {q_meta} ]; then
    cleanup
    echo 'refused exists'
    exit 0
fi
{publish_meta}mv {q_tmp_archive} {q_target} 2>/dev/null || {{ cleanup; echo 'refused publish-failed'; exit 0; }}
verify_file {q_target} {archive_size} {shlex.quote(archive_sha)} || {{ echo 'refused verify-failed'; exit 0; }}
{verify_meta_final}echo 'published'
'''


def _cleanup_remote_temps(router, paths):
    quoted = ' '.join(shlex.quote(p) for p in paths if p)
    if not quoted:
        return
    try:
        router._request(f'rm -f {quoted} 2>/dev/null || :\n', limit=4096, seconds=10, isolated=True)
    except OSError:
        pass


def push_backup(config, settings, name, acknowledged=False, repo=None, router=None):
    """Push a locally pulled backup back to /jffs/addons/mervlan_backups on MAIN.

    Creates /jffs/addons/mervlan_backups (0700) if missing, never overwrites
    existing backups on MAIN, publishes .meta before .tar.gz, and verifies
    size, mode 0600, and SHA-256 on readback.
    """
    if acknowledged is not True:
        raise core.Refusal('Confirm pushing this backup to MAIN.')
    validate_backup_name(name)
    folder = storage(config, repo, create=False)
    if not folder.exists():
        raise core.Refusal('No local router backup storage exists yet.')
    dir_fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        dir_stat = os.fstat(dir_fd)
        if not stat.S_ISDIR(dir_stat.st_mode) or dir_stat.st_uid != os.getuid() or stat.S_IMODE(dir_stat.st_mode) != 0o700:
            raise core.Refusal('Router backup storage must be an owned mode-0700 directory.')
        try:
            _, archive_bytes = _read_dir_file(dir_fd, name, MAX_BACKUP_BYTES)
        except FileNotFoundError as exc:
            raise core.Refusal('Selected backup was not found in local storage.') from exc
        meta_bytes = None
        try:
            _, meta_bytes = _read_dir_file(dir_fd, name + '.meta', MAX_META_BYTES)
        except FileNotFoundError:
            pass
    finally:
        os.close(dir_fd)

    if len(archive_bytes) < 2 or archive_bytes[:2] != b'\x1f\x8b':
        raise core.Refusal('Local backup is not a valid gzip (.tar.gz) archive.')
    if meta_bytes is not None:
        verify_meta(archive_bytes, meta_bytes, name)

    archive_sha = deployment.digest(archive_bytes)
    archive_md5 = hashlib.md5(archive_bytes).hexdigest()
    meta_sha = deployment.digest(meta_bytes) if meta_bytes is not None else None
    total_bytes = len(archive_bytes) + (len(meta_bytes) if meta_bytes is not None else 0)
    required_kb = (total_bytes + 1023) // 1024 + JFFS_RESERVE_KB

    router = router or _pinned_main(settings)
    preflight_raw = router._request(
        _push_preflight_script(name, required_kb), limit=4096, seconds=25, isolated=True
    ).decode('ascii').strip()
    pre_parts = preflight_raw.split()
    if not pre_parts:
        raise OSError('MAIN returned an empty preflight response.')
    if pre_parts[0] == 'refused':
        _refuse_reason(pre_parts[1] if len(pre_parts) > 1 else 'parent',
                       pre_parts[2] if len(pre_parts) > 2 else '')
    if len(pre_parts) != 2 or pre_parts[0] != 'ready' or pre_parts[1] not in ('0', '1'):
        raise OSError('Unexpected preflight response from MAIN.')
    created_dir = pre_parts[1] == '1'

    token = uuid4().hex[:16]
    tmp_archive = f'{ROUTER_DIR}/.{name}.partial.{token}'
    tmp_meta = f'{ROUTER_DIR}/.{name}.meta.partial.{token}' if meta_bytes is not None else None

    try:
        if meta_bytes is not None:
            router._request(_push_stage_script(tmp_meta), data=meta_bytes, limit=4096, seconds=25)
        router._request(_push_stage_script(tmp_archive), data=archive_bytes, limit=4096, seconds=60)
    except Exception:
        _cleanup_remote_temps(router, (tmp_archive, tmp_meta))
        raise

    publish_script = _build_publish_script(
        name, len(archive_bytes), archive_sha, tmp_archive,
        len(meta_bytes) if meta_bytes is not None else None, meta_sha, tmp_meta,
    )
    publish_raw = router._request(publish_script, limit=4096, seconds=30, isolated=True).decode('ascii').strip()
    pub_parts = publish_raw.split()
    if pub_parts and pub_parts[0] == 'refused':
        _refuse_reason(pub_parts[1] if len(pub_parts) > 1 else 'publish-failed')
    if pub_parts != ['published']:
        raise OSError('Unexpected publish response from MAIN.')

    return {
        'status': 'pushed',
        'target': router.target,
        'name': name,
        'destination': f'{ROUTER_DIR}/{name}',
        'size': len(archive_bytes),
        'sha256': archive_sha,
        'md5': archive_md5,
        'meta_pushed': meta_bytes is not None,
        'directory_created': created_dir,
    }


def delete_local(config, name, expected_identity, acknowledged=False, repo=None):
    """Delete one reviewed locally pulled backup (and its .meta pair if present)."""
    if acknowledged is not True:
        raise core.Refusal('Explicit confirmation is required to delete a local router backup.')
    validate_backup_name(name)
    if not isinstance(expected_identity, str) or not HEX.fullmatch(expected_identity):
        raise core.Refusal('Expected an exact reviewed local backup identity.')
    folder = storage(config, repo, create=False)
    if not folder.exists():
        raise core.Refusal('Local router backup storage does not exist.')
    dir_fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        dir_stat = os.fstat(dir_fd)
        if not stat.S_ISDIR(dir_stat.st_mode) or dir_stat.st_uid != os.getuid() or stat.S_IMODE(dir_stat.st_mode) != 0o700:
            raise core.Refusal('Router backup storage must be an owned mode-0700 directory.')
        try:
            st = os.lstat(name, dir_fd=dir_fd)
        except FileNotFoundError as exc:
            raise core.Refusal('Selected local backup no longer exists.') from exc
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid()
                or file_identity(dir_stat, st) != expected_identity):
            raise core.Refusal('Local backup changed or no longer matches the reviewed identity.')
        os.unlink(name, dir_fd=dir_fd)
        meta_deleted = False
        meta_name = name + '.meta'
        try:
            mst = os.lstat(meta_name, dir_fd=dir_fd)
            if stat.S_ISREG(mst.st_mode) and mst.st_nlink == 1 and mst.st_uid == os.getuid():
                os.unlink(meta_name, dir_fd=dir_fd)
                meta_deleted = True
        except FileNotFoundError:
            pass
    finally:
        os.close(dir_fd)
    return {
        'status': 'deleted',
        'name': name,
        'identity': expected_identity,
        'meta_deleted': meta_deleted,
    }
