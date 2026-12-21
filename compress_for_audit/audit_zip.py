#!/usr/bin/env python3
"""Linux audit ZIPs and complete tar.gz backups. Symlink targets are never opened."""
import argparse
import contextlib
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import tarfile
from datetime import datetime, timezone
import uuid
import zipfile

# Generated experiment output, not authored harnesses/reports. Keep in sync
# with the final experiment exclusions in light.gitignore.
EXPERIMENT_GENERATED = ('runs', 'source', 'safety', 'focused-matrix-cases', 'provider-edge-cases*')
PROFILE = 'dev-tools/mervlan_ssh_credentials.md'
MANIFEST = '.mervlan-audit-manifest.json'
REQUIRED = ('install.sh', 'uninstall.sh', 'mervlan.asp', 'functions/update_mervlan.sh',
            'functions/mervlan_manager.sh', 'settings/var_settings.sh',
            'settings/settings.json', 'templates/mervlan_templates.sh', 'www/index.html')
# Independent final guard; these exclusions cannot be undone by policy negation.
PRIVATE = ('*credential*', '*.pem', '*.key', '*.p12', '*.pfx', 'id_rsa*',
           'id_ed25519*', '.env', '.env.*', 'token', 'tokens', 'token.*',
           'tokens.*', 'secret', 'secrets', 'secret.*', 'secrets.*',
           '*.local', '*.local.*', '*.private', '*.private.*', '.netrc', '.npmrc',
           '.pypirc', 'auth.json', 'auth.*.json', '*password*', '*passwd*',
           '*_token', '*_token.*', '*-token.*', '*_secret*', '*.ppk', '*.kdbx',
           'id_dsa*', 'id_ecdsa*')
GENERATED = ('_frozen_sources', '.codex-attachments', '.codex-remote-attachments',
             '.git', '.ssh', '.aws', '.gnupg', '__pycache__', 'node_modules', '.pytest_cache',
             '.cache', '.tmp', 'tmp', 'backup', 'backups', 'raw', 'raw-*')


class AuditError(Exception):
    pass


def git(directory, *args, input=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null',
               GIT_OPTIONAL_LOCKS='0', LC_ALL='C')
    p = subprocess.run(['git', '-C', os.fspath(directory), *args], input=input,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if p.returncode not in (0, 1) or (p.returncode == 1 and args[0] != 'check-ignore'):
        raise AuditError('Git inventory unavailable (metadata, capability, or command failure)')
    return p.stdout


def safe_name(path):
    if (not path or path.startswith('/') or '\\' in path or
            any(p in ('', '.', '..') for p in path.split('/')) or '\0' in path):
        raise AuditError('Unsafe archive path: ' + ascii(path))
    try:
        path.encode('utf-8', 'strict')
    except UnicodeError:
        raise AuditError('Filename is not valid Unicode: ' + ascii(path)) from None


def blocked(path):
    if path == PROFILE:
        return False
    if path.startswith('dev-tools/experiments/') and any(
            fnmatch.fnmatchcase(part, pattern)
            for part in path.split('/')[2:] for pattern in EXPERIMENT_GENERATED):
        return True
    parts = path.lower().split('/')
    if any(fnmatch.fnmatchcase(p, pat) for p in parts for pat in PRIVATE + GENERATED):
        return True
    if 'evidence' in parts and path not in ('dev-tools/evidence', 'dev-tools/evidence/README.md'):
        return True
    return any(parts[-1].endswith(ext) for ext in ('.zip', '.log', '.pyc', '.bak', '.tmp'))


def full_blocked(path):
    if path == PROFILE:
        return False
    parts = path.lower().split('/')
    excluded = ('.git', '.codex-attachments', '.codex-remote-attachments',
                'backup', 'backups', '__pycache__', 'node_modules',
                '.pytest_cache', '.cache', '.tmp', 'tmp', '.ssh', '.aws', '.gnupg')
    return (any(fnmatch.fnmatchcase(p, pat) for p in parts for pat in PRIVATE + excluded)
            or parts[-1].endswith(('.zip', '.tar', '.tar.gz', '.tgz', '.tar.bz2',
                                   '.tar.xz', '.7z', '.rar', '.pyc')))


def open_directory(path, create=False):
    """Open an absolute directory without following any path component."""
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in Path(os.path.abspath(path)).parts[1:]:
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def identity(s):
    return (s.st_dev, s.st_ino, s.st_mode, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


@contextlib.contextmanager
def open_source(root_fd, path):
    """All lookups anchored to root, including every intermediate directory."""
    safe_name(path)
    fd = os.dup(root_fd)
    try:
        parts = path.split('/')
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                            dir_fd=fd)
            os.close(fd)
            fd = child
        child = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                        dir_fd=fd)
        os.close(fd)
        fd = child
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise AuditError('Selected non-regular file: ' + ascii(path))
        yield fd
    finally:
        os.close(fd)


def inventory(root_fd, policy, scratch, mode='light', excluded=()):
    """Mirror directory *names* only, so Git can match directory-only patterns.

    No source or link target is copied to this isolated policy repository.
    It has no nested .gitignore files, real index, global rules, or attributes.
    Excluded directories are never opened or recursively enumerated.
    """
    matcher = Path(scratch) / 'matcher'
    if mode == 'light':
        matcher.mkdir(parents=True)
        git(matcher, 'init', '-q', '--template=')
        (matcher / '.gitignore').write_bytes(policy)
    selected = {}

    def walk(fd, prefix):
        with os.scandir(fd) as scan:
            entries = sorted(scan, key=lambda e: os.fsencode(e.name))
        candidates = []
        for entry in entries:
            path = prefix + entry.name
            if any(path == item or path.startswith(item + '/') for item in excluded) or (mode == 'light' and blocked(path)) or (mode == 'full' and full_blocked(path)):
                continue
            safe_name(path)
            s = entry.stat(follow_symlinks=False)
            is_dir = stat.S_ISDIR(s.st_mode)
            if is_dir and mode == 'light':
                (matcher / path).mkdir()
            candidates.append((path, entry.name, s, is_dir))
        if not candidates:
            return
        data = b''.join(os.fsencode(p) + b'\0' for p, _, _, _ in candidates)
        ignored = (set(git(matcher, 'check-ignore', '--no-index', '-z', '--stdin',
                           input=data).split(b'\0')) if mode == 'light' else set())
        for path, name, s, is_dir in candidates:
            if os.fsencode(path) in ignored:
                if (path.split('/')[0] in ('functions', 'settings', 'templates', 'www')
                        and path not in ('functions/wireless_backhaul.sh',
                                         'www/settings/hardware_profiles.json')):
                    raise AuditError('Unapproved production path; review Light policy: ' + ascii(path))
                continue
            if is_dir:
                if mode != 'light':
                    # Output creation changes parent timestamps; membership is rechecked.
                    selected[path] = identity(s)[:3]
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                try:
                    if identity(os.fstat(child)) != identity(s):
                        raise AuditError('Directory changed during inventory: ' + ascii(path))
                    walk(child, path + '/')
                finally:
                    os.close(child)
            elif stat.S_ISLNK(s.st_mode):
                if mode == 'light':
                    raise AuditError('Selected symlink rejected (target not read): ' + ascii(path))
                selected[path] = identity(s)
            elif not stat.S_ISREG(s.st_mode):
                raise AuditError('Selected non-regular file: ' + ascii(path))
            else:
                selected[path] = identity(s)
    walk(root_fd, '')
    return selected


def zip_info(name, mode=0o644):
    info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | mode) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


@contextlib.contextmanager
def source_parent(root_fd, path):
    safe_name(path)
    fd = os.dup(root_fd)
    try:
        for part in path.split('/')[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd, path.split('/')[-1]
    finally:
        os.close(fd)


def read_link(root_fd, path, expected):
    with source_parent(root_fd, path) as (fd, name):
        if identity(os.stat(name, dir_fd=fd, follow_symlinks=False)) != expected:
            raise AuditError('Link changed before reading: ' + ascii(path))
        target = os.readlink(name, dir_fd=fd)
        if identity(os.stat(name, dir_fd=fd, follow_symlinks=False)) != expected:
            raise AuditError('Link changed during reading: ' + ascii(path))
        return target


def file_digest(stream):
    digest = hashlib.sha256()
    size = 0
    while True:
        chunk = stream.read(1024 * 1024)
        if not chunk:
            break
        digest.update(chunk)
        size += len(chunk)
    return {'bytes': size, 'sha256': digest.hexdigest()}


def exclusion_digest(excluded):
    return hashlib.sha256(json.dumps(sorted(set(excluded)),ensure_ascii=True,separators=(',',':')).encode()).hexdigest()


def build(root, output=None, force=True, policy_path=None, mode='light', *, extra_exclusions=(), privacy='private', progress=None):
    if privacy not in ('private','shareable') or (mode=='backup' and (extra_exclusions or privacy!='private')):
        raise AuditError('Invalid privacy policy for mode')
    extra_exclusions = tuple(sorted(set(extra_exclusions)))
    for item in extra_exclusions: safe_name(item)
    if privacy=='shareable' and PROFILE not in extra_exclusions:
        raise AuditError('Shareable policy must exclude the designated repository profile')
    def report(message):
        print(message, file=sys.stderr, flush=True)
        if progress: progress(message.removeprefix('[INFO] '))
    if mode not in ('light', 'full', 'backup'):
        raise AuditError('Unknown archive mode')
    root = Path(os.path.abspath(root))
    if output is None:
        if mode == 'backup':
            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
            output = root.parent / (root.name + '-backup-' + stamp + '-' + uuid.uuid4().hex[:8] + '.tar.gz')
        else:
            output = 'mervlan-audit.zip' if mode == 'light' else 'mervlan-audit-full.zip'
    output = Path(os.path.abspath(output if os.path.isabs(output) else root / output))
    suffix = '.tar.gz' if mode == 'backup' else '.zip'
    if not output.name.endswith(suffix):
        raise AuditError('Output must end in ' + suffix)
    # Backups never replace existing output, even when --force is supplied.
    force = force and mode != 'backup'
    root_fd = open_directory(root)
    temporary = None
    try:
        policy = b''
        if mode == 'light':
            top = git(root, 'rev-parse', '--show-toplevel').rstrip(b'\n')
            if os.path.realpath(os.fsdecode(top)) != os.fspath(root):
                raise AuditError('Audit root must be the Git worktree root')
            for dirname in ('functions', 'settings', 'templates', 'www'):
                st = os.stat(dirname, dir_fd=root_fd, follow_symlinks=False)
                if not stat.S_ISDIR(st.st_mode):
                    raise AuditError('Required source directory missing or symlinked: ' + dirname)
            policy_path = policy_path or Path(__file__).with_name('light.gitignore')
            policy_dir = open_directory(Path(policy_path).parent)
            try:
                with open_source(policy_dir, Path(policy_path).name) as fd:
                    with os.fdopen(os.dup(fd), 'rb') as f:
                        policy = f.read()
            finally:
                os.close(policy_dir)
            if not policy.strip():
                raise AuditError('Light policy is empty')
        if mode != 'backup':
            try:
                os.stat(MANIFEST, dir_fd=root_fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise AuditError('Reserved audit manifest conflicts with source')
        out_fd = open_directory(output.parent, create=True)
        try:
            try:
                st = os.stat(output.name, dir_fd=out_fd, follow_symlinks=False)
            except FileNotFoundError:
                st = None
            if st and (not stat.S_ISREG(st.st_mode) or not force):
                raise AuditError('Output exists and is not replaceable (or --no-force)')
            with tempfile.TemporaryDirectory(prefix='mervlan-archive-') as scratch:
                fd, temp_path = tempfile.mkstemp(prefix='.mervlan-audit-', suffix=suffix,
                                                dir=f'/proc/self/fd/{out_fd}')
                temporary = Path(temp_path).name
                excluded = set(extra_exclusions)
                for path in (output, output.parent / temporary):
                    try:
                        excluded.add(path.relative_to(root).as_posix())
                    except ValueError:
                        pass
                # Keep the original three-argument Light inventory API for existing callers.
                def scan(location):
                    if mode == 'light' and not extra_exclusions:
                        return inventory(root_fd, policy, location)
                    return inventory(root_fd, policy, location, mode, excluded)
                with os.fdopen(fd, 'w+b') as stream:
                    report('[INFO] Inventory: ' + mode)
                    selected = scan(scratch)
                    report(f'[INFO] Writing {len(selected)} entries ({mode})')
                    if mode != 'backup':
                        for required in REQUIRED:
                            if required not in selected:
                                raise AuditError('Required source omitted: ' + required)
                    safe_name(root.name)
                    prefix = root.name + '/'
                    records = {}
                    counts = {'files': 0, 'symlinks': 0, 'directories': 0}
                    archive_context = (tarfile.open(fileobj=stream, mode='w:gz',
                                                   format=tarfile.PAX_FORMAT)
                                       if mode == 'backup' else zipfile.ZipFile(
                                           stream, 'w', compression=zipfile.ZIP_DEFLATED,
                                           compresslevel=9))
                    with archive_context as archive:
                        if mode == 'backup':
                            root_stat = os.fstat(root_fd)
                            info = tarfile.TarInfo(root.name)
                            info.type = tarfile.DIRTYPE
                            info.mode = stat.S_IMODE(root_stat.st_mode)
                            info.uid, info.gid, info.mtime = root_stat.st_uid, root_stat.st_gid, root_stat.st_mtime
                            archive.addfile(info)
                        for index, (path, expected) in enumerate(sorted(selected.items()), 1):
                            if index % 5000 == 0:
                                report(f'[INFO] Written {index}/{len(selected)} entries')
                            kind = stat.S_IFMT(expected[2])
                            name = prefix + path
                            mode_bits = stat.S_IMODE(expected[2])
                            record = {'type': 'directory' if kind == stat.S_IFDIR else
                                      'symlink' if kind == stat.S_IFLNK else 'file'}
                            info = tarfile.TarInfo(name) if mode == 'backup' else zip_info(name, mode_bits)
                            if mode == 'backup':
                                with source_parent(root_fd, path) as (parent_fd, base):
                                    st = os.stat(base, dir_fd=parent_fd, follow_symlinks=False)
                                current = identity(st)[:3] if kind == stat.S_IFDIR else identity(st)
                                if current != expected:
                                    raise AuditError('Source changed before reading: ' + ascii(path))
                                info.mode, info.uid, info.gid, info.mtime = mode_bits, st.st_uid, st.st_gid, st.st_mtime
                            if kind == stat.S_IFDIR:
                                counts['directories'] += 1
                                if mode == 'backup':
                                    info.type = tarfile.DIRTYPE
                                    archive.addfile(info)
                                else:
                                    info.filename += '/'
                                    info.external_attr = (stat.S_IFDIR | mode_bits) << 16 | 0x10
                                    archive.writestr(info, b'')
                            elif kind == stat.S_IFLNK:
                                counts['symlinks'] += 1
                                target = read_link(root_fd, path, expected)
                                record['target'] = target
                                if mode == 'backup':
                                    info.type, info.linkname = tarfile.SYMTYPE, target
                                    archive.addfile(info)
                                else:
                                    info.external_attr = (stat.S_IFLNK | mode_bits) << 16
                                    archive.writestr(info, os.fsencode(target))
                            else:
                                counts['files'] += 1
                                with open_source(root_fd, path) as src:
                                    if identity(os.fstat(src)) != expected:
                                        raise AuditError('Source changed before reading: ' + ascii(path))
                                    if mode != 'backup':
                                        info.file_size = expected[3]
                                    with os.fdopen(os.dup(src), 'rb') as source:
                                        record.update(file_digest(source))
                                        source.seek(0)
                                        if mode == 'backup':
                                            info.size = expected[3]
                                            archive.addfile(info, source)
                                        else:
                                            with archive.open(info, 'w') as dest:
                                                while True:
                                                    chunk = source.read(1024 * 1024)
                                                    if not chunk:
                                                        break
                                                    dest.write(chunk)
                                    if identity(os.fstat(src)) != expected:
                                        raise AuditError('Source changed during reading: ' + ascii(path))
                            records[path] = record
                        if mode != 'backup':
                            # Preserve the format-1 Light manifest contract.
                            manifest_records = ({p: {k: v for k, v in r.items() if k != 'type'}
                                                 for p, r in records.items()} if mode == 'light' else records)
                            manifest = {'format': 1 if mode == 'light' else 2, 'mode': mode,
                                        'files': manifest_records,
                                        'policy_sha256': hashlib.sha256(policy).hexdigest()}
                            if extra_exclusions or privacy != 'private':
                                manifest.update(privacy=privacy, exclusion_sha256=exclusion_digest(extra_exclusions))
                            archive.writestr(zip_info(prefix + MANIFEST),
                                             json.dumps(manifest, sort_keys=True, indent=2) + '\n')
                    stream.flush()
                    os.fsync(stream.fileno())
                    size = os.fstat(stream.fileno()).st_size
                    stream.seek(0)
                    report('[INFO] Verifying archive payloads')
                    # Read back every payload, checking exact membership and bytes.
                    reader = (tarfile.open(fileobj=stream, mode='r:gz') if mode == 'backup'
                              else zipfile.ZipFile(stream))
                    with reader as archive:
                        members = archive.getmembers() if mode == 'backup' else archive.infolist()
                        names = [m.name if mode == 'backup' else m.filename for m in members]
                        expected_names = {prefix + p + ('/' if r['type'] == 'directory' and mode != 'backup' else '')
                                          for p, r in records.items()}
                        if mode != 'backup':
                            expected_names.add(prefix + MANIFEST)
                        else:
                            expected_names.add(root.name)
                        if len(names) != len(set(names)) or set(names) != expected_names:
                            raise AuditError('Archive completeness mismatch')
                        by_name = {m.name if mode == 'backup' else m.filename: m for m in members}
                        for path, record in records.items():
                            name = prefix + path
                            member = by_name[name + ('/' if record['type'] == 'directory' and mode != 'backup' else '')]
                            expected_mode = stat.S_IMODE(selected[path][2])
                            if mode == 'backup':
                                if (member.mode != expected_mode or
                                        member.isdir() != (record['type'] == 'directory') or
                                        member.issym() != (record['type'] == 'symlink')):
                                    raise AuditError('Archive metadata verification failed: ' + ascii(path))
                            elif stat.S_IMODE(member.external_attr >> 16) != expected_mode:
                                raise AuditError('Archive mode verification failed: ' + ascii(path))
                            if record['type'] == 'file':
                                with (archive.extractfile(member) if mode == 'backup' else archive.open(name)) as payload:
                                    actual = file_digest(payload)
                                if any(actual[k] != record[k] for k in actual):
                                    raise AuditError('Archive byte verification failed: ' + ascii(path))
                            elif record['type'] == 'symlink':
                                target = (member.linkname if mode == 'backup'
                                          else os.fsdecode(archive.read(name)))
                                if target != record['target']:
                                    raise AuditError('Archive link verification failed: ' + ascii(path))
                report('[INFO] Rechecking source inventory')
                if scan(scratch + '/recheck') != selected:
                    raise AuditError('Source inventory changed while archiving')
                os.fsync(out_fd)
                if force:
                    os.replace(temporary, output.name, src_dir_fd=out_fd, dst_dir_fd=out_fd)
                else:
                    os.link(temporary, output.name, src_dir_fd=out_fd, dst_dir_fd=out_fd,
                            follow_symlinks=False)
                    os.unlink(temporary, dir_fd=out_fd)
                temporary = None
                return {'mode': mode, 'archive': str(output), 'privacy': privacy, **counts,
                        'compressed_bytes': size, 'completeness': 'PASS',
                        'selected_symlinks': 'rejected' if mode == 'light' else 'preserved; never followed'}
        finally:
            if temporary:
                os.unlink(temporary, dir_fd=out_fd)
            os.close(out_fd)
    finally:
        os.close(root_fd)


def main():
    parser = argparse.ArgumentParser(description='MerVLAN archives (Linux, Python 3; Light also requires Git)')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--light', dest='mode', action='store_const', const='light', help='Light audit (default)')
    modes.add_argument('--full', dest='mode', action='store_const', const='full', help='Full diagnostic ZIP')
    modes.add_argument('--backup', dest='mode', action='store_const', const='backup', help='Complete private tar.gz backup')
    parser.set_defaults(mode='light')
    parser.add_argument('--root', '-r', default=os.environ.get('MERVLAN_PROJECT_ROOT', str(Path(__file__).absolute().parents[2])))
    parser.add_argument('--output', '-o', '-OutputPath', default=None)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--force', '-Force', dest='force', action='store_true', default=True)
    group.add_argument('--no-force', dest='force', action='store_false')
    args = parser.parse_args()
    try:
        print(json.dumps(build(args.root, args.output, args.force, mode=args.mode), sort_keys=True))
    except (AuditError, OSError, ValueError, zipfile.BadZipFile, tarfile.TarError) as exc:
        # ascii() escapes control characters; never print file contents or link targets.
        label = 'Light audit' if args.mode == 'light' else 'Full diagnostic' if args.mode == 'full' else 'Complete backup'
        parser.exit(1, '[ERROR] ' + label + ' failed: ' + ascii(str(exc)) + '\n')


if __name__ == '__main__':
    main()
