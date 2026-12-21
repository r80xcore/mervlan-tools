"""Read verified, size-limited private capture snapshots without extracting files."""
import base64
import hashlib
import io
import tarfile
from . import core
from .artifact_transfer import CHUNK, LIMIT, snapshot


def read_capture(backend, config, selection, *, raw=False):
    if getattr(backend, 'remote_mode', False):
        review = backend.review_download('evidence', selection, '')
        size = review['size']
        if type(size) is not int or not 0 < size <= LIMIT:
            raise core.Refusal('Invalid evidence size.')
        stream = io.BytesIO()
        for offset in range(0, size, CHUNK):
            frame = backend.evidence_chunk(review, offset)
            block = base64.b64decode(frame['data'], validate=True)
            if frame['offset'] != offset or len(block) != min(CHUNK, size-offset):
                raise core.Refusal('Invalid evidence stream.')
            stream.write(block)
        if hashlib.sha256(stream.getbuffer()).hexdigest() != review['sha256']:
            raise core.Refusal('Evidence transfer failed verification.')
        stream.seek(0)
    else:
        stream, review = snapshot(backend, config, 'evidence', selection, '')
    with stream:
        return stream.read() if raw else members(stream)


def members(stream):
    files = {}
    remaining = LIMIT
    def visit(source, prefix=''):
        nonlocal remaining
        with tarfile.open(fileobj=source, mode='r:') as archive:
            for index, item in enumerate(archive):
                if index >= 4096 or len(files) >= 4096:
                    raise core.Refusal('Evidence contains too many entries.')
                if not item.isfile() or item.sparse is not None:
                    continue
                name = prefix + item.name
                if name in files or not 0 <= item.size <= remaining:
                    raise core.Refusal('Duplicate or oversized evidence member.')
                data = archive.extractfile(item).read(item.size)
                if not prefix and name.endswith('.tar'):
                    try:
                        visit(io.BytesIO(data), name + '/')
                    except tarfile.TarError:
                        files[name] = b'Incomplete or unreadable nested archive.'
                    continue
                remaining -= item.size
                files[name] = data
    visit(stream)
    if 'summary.json' not in files:
        raise core.Refusal('Missing capture summary.')
    return files
