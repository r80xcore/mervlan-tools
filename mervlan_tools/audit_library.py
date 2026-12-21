"""Local audit discovery and explicitly reviewed deletion; no archive extraction.

Recognition is metadata, not proof of authenticity or archive verification.
The deletion guard assumes cooperating local users/processes, not an adversary
with write access to the same directory.
"""
import hashlib
import json
import os
from pathlib import Path
import stat
import zipfile
from datetime import datetime, timezone

from . import core
from compress_for_audit.audit_zip import MANIFEST, REQUIRED


def locations(config, repo=None, extra_directory=None):
    root = core.resolve_repo(config, repo)
    core.repo_info(root)
    data = core.path(config['data']) if config['data'] else core.default_data()
    result = {root: 'repository'}
    private = (data / 'archives').resolve()
    if not private.is_relative_to(root):
        result[private] = 'configured'
    if config['archive_dir']:
        custom = core.path(config['archive_dir'])
        if not custom.is_relative_to(root):
            result[custom] = 'configured'
    if extra_directory:
        extra = core.path(extra_directory)
        if not extra.is_relative_to(root):
            result.setdefault(extra, 'browse-only')
    return root, result


def identity(directory_stat, file_stat):
    return hashlib.sha256(json.dumps([
        directory_stat.st_dev, directory_stat.st_ino, file_stat.st_dev,
        file_stat.st_ino, file_stat.st_mode, file_stat.st_uid, file_stat.st_nlink,
        file_stat.st_size, file_stat.st_mtime_ns, file_stat.st_ctime_ns,
    ]).encode()).hexdigest()


def recognize(fd, name):
    """Only inspect bounded manifest metadata and member names, never extract."""
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), 'rb') as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode):
            return None
        with zipfile.ZipFile(stream) as archive:
            entries = archive.namelist()
            manifests = [n for n in entries if n.count('/') == 1 and n.endswith('/' + MANIFEST)]
            if len(manifests) != 1:
                return None
            member = manifests[0]
            info = archive.getinfo(member)
            if info.file_size > 16 * 1024 * 1024:
                return None
            manifest = json.loads(archive.read(info))
            if not isinstance(manifest, dict):
                return None
            mode = manifest.get('mode')
            if (mode, manifest.get('format')) not in (('light', 1), ('full', 2)):
                return None
            files = manifest.get('files')
            prefix = member.rsplit('/', 1)[0] + '/'
            if not isinstance(files, dict) or not set(REQUIRED).issubset(files) or not {prefix + p for p in REQUIRED}.issubset(entries):
                return None
            privacy = manifest.get('privacy')
            return mode, privacy if privacy in ('private', 'shareable') else 'unknown', st


def protected_paths(config, root, profile):
    profiles, keys = core.known_private_paths(config, root, profile)
    return {p.resolve() for p in profiles | keys | {k.with_name(k.name + '.pub') for k in keys}} | {
        core.config_path().resolve(), core.legacy_config_backup(core.config_path()).resolve(),
        core.config_path().with_name('window.ini').resolve(),
    }


def inspect_entry(fd, folder, name, scope, root, protected):
    if not name.lower().endswith('.zip') or name.startswith('.') or (scope == 'repository' and name not in core.REPO_ARCHIVES.values()):
        return None
    if any(ord(c) < 32 for c in name):
        return None
    st = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if not stat.S_ISREG(st.st_mode):
        return None
    meta = recognize(fd, name)
    if not meta:
        return None
    mode, privacy, opened = meta
    parent = os.fstat(fd)
    if identity(parent, st) != identity(parent, opened) or identity(parent, st) != identity(parent, os.stat(name, dir_fd=fd, follow_symlinks=False)):
        raise core.Refusal('Archive changed during inspection.')
    p = folder / name
    reason = ''
    if scope == 'browse-only':
        reason = 'Browse-only directory; configure as an archive destination to delete.'
    elif protected is None or p in protected:
        reason = 'Private configuration protection unavailable or path protected.'
    elif st.st_uid != os.getuid() or st.st_nlink != 1:
        reason = 'Not an owned single-link file.'
    elif scope == 'repository' and core.git(root, 'ls-files', '--', name)[0]:
        reason = 'Git-tracked file; deletion refused.'
    return {'path': str(p), 'name': name, 'directory': str(folder), 'mode': mode,
            'privacy': privacy, 'bytes': st.st_size, 'modified': datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
            'identity': identity(parent, st), 'deletable': not reason, 'reason': reason}


def list_audits(config, repo=None, profile=None, extra_directory=None):
    root, folders = locations(config, repo, extra_directory)
    rows, warnings = [], []
    try:
        protected = protected_paths(config, root, profile)
    except (OSError, ValueError, core.Refusal) as exc:
        protected = None
        warnings.append('Deletion disabled: ' + str(exc))
    for folder, scope in folders.items():
        try:
            fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            continue
        except OSError as exc:
            warnings.append(f'{folder}: {exc}')
            continue
        try:
            for name in sorted(os.listdir(fd)):
                try:
                    row = inspect_entry(fd, folder, name, scope, root, protected)
                    if row:
                        rows.append(row)
                except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, core.Refusal) as exc:
                    warnings.append(f'{folder / name}: {exc}')
        finally:
            os.close(fd)
    return {'entries': sorted(rows, key=lambda x: (x['modified'], x['path']), reverse=True),
            'locations': [str(p) for p in folders], 'warnings': warnings,
            'bytes': sum(r['bytes'] for r in rows)}


def delete_audits(config, selections, acknowledged=False, repo=None, profile=None):
    if not acknowledged or not selections:
        raise core.Refusal('Explicit deletion confirmation and selected audit identities required.')
    root, folders = locations(config, repo)
    protected = protected_paths(config, root, profile)
    opened, prepared, seen = {}, [], set()
    try:
        # Preflight the entire selection before any deletion. Recheck each item
        # again immediately before unlink; report partial failure if necessary.
        for entry in selections:
            raw, expected = entry['path'], entry['identity']
            p = Path(raw)
            if not p.is_absolute() or str(p) != raw or p in seen or p.parent not in folders:
                raise core.Refusal('Invalid, duplicate or unconfigured audit path: ' + raw)
            seen.add(p)
            if p.parent not in opened:
                opened[p.parent] = os.open(p.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            fd = opened[p.parent]
            try:
                row = inspect_entry(fd, p.parent, p.name, folders[p.parent], root, protected)
            except (ValueError, RuntimeError, zipfile.BadZipFile) as exc:
                raise core.Refusal('Audit metadata changed or is unreadable: ' + raw) from exc
            if not row or not row['deletable'] or row['identity'] != expected:
                raise core.Refusal('Audit no longer matches reviewed selection or is protected: ' + raw)
            prepared.append((fd, p, expected))
        deleted, failures = [], []
        for fd, p, expected in prepared:
            try:
                if identity(os.fstat(fd), os.stat(p.name, dir_fd=fd, follow_symlinks=False)) != expected:
                    raise core.Refusal('Archive changed after review.')
                current_dir = os.stat(p.parent, follow_symlinks=False)
                original_dir = os.fstat(fd)
                if (current_dir.st_dev, current_dir.st_ino) != (original_dir.st_dev, original_dir.st_ino):
                    raise core.Refusal('Archive directory changed after review.')
                os.unlink(p.name, dir_fd=fd)
                deleted.append(str(p))
            except (OSError, core.Refusal) as exc:
                failures.append({'path': str(p), 'error': str(exc)})
                break
        attempted = len(deleted) + len(failures)
        return {'deleted': deleted, 'failures': failures, 'not_attempted': [str(p) for _, p, _ in prepared[attempted:]],
                'status': 'PASS' if not failures else 'PARTIAL' if deleted else 'FAILED'}
    except OSError as exc:
        raise core.Refusal('Audit deletion preflight failed: ' + str(exc)) from exc
    finally:
        for fd in opened.values():
            os.close(fd)
