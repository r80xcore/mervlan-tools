"""Reviewed, bounded companion artifact snapshots and client publication."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import tarfile
import tempfile

from . import core

LIMIT = 64 * 1024 * 1024
CHUNK = 512 * 1024
MAX_MEMBERS = 512


def signature(status):
    return (status.st_dev, status.st_ino, status.st_mode, status.st_uid, status.st_nlink,
            status.st_size, status.st_ctime_ns, status.st_mtime_ns)


def open_regular(folder, name, private=False):
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=folder)
    stream = os.fdopen(fd, 'rb')
    s = os.fstat(fd)
    if (not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_uid != os.getuid()
            or (private and s.st_mode & 0o077) or s.st_size > LIMIT):
        stream.close()
        raise core.Refusal('Artifact member is unsafe or exceeds the transfer limit.')
    return stream, s


def pack(root, output, exact=None):
    budget = LIMIT - 10240
    members = 0
    seen = set()

    def walk(folder, prefix='', depth=0):
        nonlocal budget, members
        if depth > 4:
            raise core.Refusal('Artifact exceeds the directory depth limit.')
        with os.scandir(folder) as entries:
            for entry in entries:
                name = entry.name
                if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', name):
                    raise core.Refusal('Invalid artifact member.')
                if exact is not None and (depth or name not in exact):
                    raise core.Refusal('Unexpected backup artifact member.')
                members += 1
                budget -= 1024
                if members > MAX_MEMBERS or budget < 0:
                    raise core.Refusal('Artifact exceeds the transfer limit.')
                if entry.is_dir(follow_symlinks=False):
                    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
                    try:
                        s = os.fstat(fd)
                        if s.st_uid != os.getuid() or s.st_mode & 0o022:
                            raise core.Refusal('Unsafe artifact subdirectory.')
                        walk(fd, prefix + name + '/', depth + 1)
                    finally:
                        os.close(fd)
                else:
                    stream, s = open_regular(folder, name)
                    with stream:
                        if s.st_mode & 0o022:
                            raise core.Refusal('Unsafe writable artifact member.')
                        budget -= s.st_size
                        if budget < 0:
                            raise core.Refusal('Artifact exceeds the transfer byte limit.')
                        item = tarfile.TarInfo(prefix + name)
                        item.size, item.mode = s.st_size, 0o600
                        if exact is not None and exact[name] is not None:
                            data = stream.read(exact[name]['size'] + 1)
                            expected = exact[name]
                            if (s.st_size != expected['size'] or len(data) != expected['size']
                                    or hashlib.sha256(data).hexdigest() != expected['sha256']):
                                raise core.Refusal('Backup artifact digest mismatch.')
                            archive.addfile(item, io.BytesIO(data))
                        else:
                            archive.addfile(item, stream)
                        seen.add(name)
                        if signature(s) != signature(os.fstat(stream.fileno())):
                            raise core.Refusal('Artifact member changed during review.')
    with tarfile.open(fileobj=output, mode='w', format=tarfile.USTAR_FORMAT) as archive:
        walk(root)
        if exact is not None and seen != set(exact):
            raise core.Refusal('Backup artifact is incomplete.')


def snapshot(backend, config, kind, selection, identity):
    from . import audit_library, deployment, diagnostics

    artifact = tempfile.TemporaryFile()
    try:
        if kind == 'suite':
            from .suite_logs import copy_part
            name = copy_part(config,selection,identity,artifact)
        elif kind == 'audit':
            rows = backend.list_audits(config)['entries']
            row = next((r for r in rows if r['path'] == selection and r['identity'] == identity
                        and r['deletable']), None)
            if row is None:
                raise core.Refusal('Review an eligible exact audit inventory identity.')
            folder = os.open(row['directory'], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                stream, original = open_regular(folder, row['name'])
                with stream:
                    parent = os.fstat(folder)
                    if identity != audit_library.identity(parent, original):
                        raise core.Refusal('Audit identity changed.')
                    while block := stream.read(CHUNK):
                        artifact.write(block)
                        if artifact.tell() > LIMIT:
                            raise core.Refusal('Audit exceeds the transfer byte limit.')
                    if signature(original) != signature(os.fstat(stream.fileno())):
                        raise core.Refusal('Audit changed while preparing the transfer.')
            finally:
                os.close(folder)
            name = row['name']
        elif kind in ('evidence', 'backup') and identity == '':
            repo = backend._diagnostic_repo(config)
            exact = None
            if kind == 'evidence' and diagnostics.RUN.fullmatch(selection):
                source = diagnostics.evidence_directory(config, repo) / selection

            elif kind == 'backup' and deployment.RECEIPT.fullmatch(selection) and selection.startswith('backup-'):
                repo = core.resolve_repo(config, backend.repo)
                source = deployment.storage(config, repo) / selection
                record = deployment.receipt(source.parent, selection)
                if record.get('status') != 'verified':
                    raise core.Refusal('Select a verified deployment backup.')
                plan = record.get('plan')
                if (not isinstance(plan, dict) or not isinstance(plan.get('rows'), list)
                        or not 1 <= len(plan['rows']) <= deployment.MAX_FILES
                        or plan.get('id') != record.get('plan_id')
                        or plan.get('id') != deployment.digest(deployment.encode({k: v for k, v in plan.items() if k != 'id'}))):
                    raise core.Refusal('Invalid verified backup plan.')
                exact = {'receipt.json': None, 'intent.json': None}
                for index, row in enumerate(plan['rows']):
                    exact[f'candidate-{index}'] = row['local']
                    if row['remote']['state'] == 'file':
                        exact[f'original-{index}'] = row['remote']
                for entry in exact.values():
                    if entry is not None and (type(entry.get('size')) is not int
                                               or not 0 <= entry['size'] <= deployment.FILE_LIMIT):
                        raise core.Refusal('Invalid backup member size.')
            else:
                raise core.Refusal('Choose an exact evidence or backup inventory ID.')
            deployment.private(source)
            folder = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                if kind == 'evidence':
                    manifest, props = open_regular(folder, 'summary.json', private=True)
                    with manifest:
                        if props.st_size > 65536 or not isinstance(json.load(manifest), dict):
                            raise core.Refusal('Evidence capture is missing its terminal summary.')
                pack(folder, artifact, exact)
            finally:
                os.close(folder)
            name = selection + '.tar'
        else:
            raise core.Refusal('Invalid artifact category.')
        size = artifact.tell()
        if size > LIMIT:
            raise core.Refusal('Artifact exceeds the transfer byte limit.')
        artifact.seek(0)
        sha = hashlib.sha256()
        while block := artifact.read(CHUNK):
            sha.update(block)
        artifact.seek(0)
        return artifact, {'size': size, 'sha256': sha.hexdigest(), 'name': name}
    except (OSError, ValueError, tarfile.TarError) as exc:
        artifact.close()
        raise core.Refusal('Selected artifact is unsafe, changed, or unreadable.') from exc
    except BaseException:
        artifact.close()
        raise


def download(review, destination, get_chunk):
    """Stream reviewed bytes into a client-local private file and publish once."""
    size, expected = review.get('size'), review.get('sha256')
    if (type(size) is not int or not 0 <= size <= LIMIT or not isinstance(expected, str)
            or not re.fullmatch(r'[0-9a-f]{64}', expected)):
        raise core.Refusal('Invalid artifact review.')
    target = Path(destination).absolute()
    if os.path.lexists(target):
        raise core.Refusal('The download destination already exists.')
    fd, name = tempfile.mkstemp(prefix='.mervlan-download-', dir=target.parent)
    sha = hashlib.sha256()
    try:
        with os.fdopen(fd, 'wb') as stream:
            for offset in range(0, size, CHUNK):
                frame = get_chunk(offset)
                if frame.get('offset') != offset or not isinstance(frame.get('data'), str):
                    raise core.Refusal('Unexpected artifact response.')
                block = base64.b64decode(frame['data'], validate=True)
                if len(block) != min(CHUNK, size - offset):
                    raise core.Refusal('Artifact stream size did not match the review.')
                sha.update(block)
                stream.write(block)
            stream.flush()
            os.fsync(stream.fileno())
        if sha.hexdigest() != expected:
            raise core.Refusal('Artifact digest did not match the review.')
        if os.name == 'nt':
            os.rename(name, target)  # Windows rename refuses existing files
        else:
            os.link(name, target)  # Atomic no-overwrite publication within one filesystem
        return {'path': str(target), 'size': size, 'sha256': expected}
    finally:
        if os.path.exists(name):
            os.unlink(name)
