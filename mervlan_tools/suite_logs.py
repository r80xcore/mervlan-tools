"""Private per-run log parts, independent of the mutable rerun log."""
import base64
import hashlib
import os
import re
import stat
from uuid import uuid4

from . import core
from .artifact_transfer import CHUNK, LIMIT, open_regular, signature, snapshot


def retain(folder, source):
    """Split at the artifact limit so transfers retain their existing bounds."""
    source.seek(0)
    remaining = os.fstat(source.fileno()).st_size
    parts = []
    while remaining:
        size = min(remaining,LIMIT)
        name = 'suite-'+uuid4().hex+'.log'
        digest = hashlib.sha256()
        with os.fdopen(os.open(folder/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as out:
            while out.tell()<size:
                block = source.read(min(CHUNK,size-out.tell()))
                if not block:
                    raise core.Refusal('Suite log shortened during retention.')
                digest.update(block)
                out.write(block)
        parts.append(dict(id=folder.name+'/'+name,size=size,sha256=digest.hexdigest()))
        remaining -= size
    return parts


def preserve(folder,output,latest,prior):
    logs = {'console':retain(folder,output)}
    if latest.exists() and signature(latest.lstat())!=prior:
        fd = os.open(latest,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
        with os.fdopen(fd,'rb') as source:
            props = os.fstat(fd)
            if not stat.S_ISREG(props.st_mode) or props.st_uid!=os.getuid() or props.st_nlink!=1:
                raise core.Refusal('Unsafe rerun log.')
            logs['runner'] = retain(folder,source)
            if signature(props)!=signature(os.fstat(fd)):
                raise core.Refusal('Runner log changed during retention.')
    return logs


def copy_part(config,selection,identity,artifact):
    from .deployment import private
    if (not re.fullmatch(r'[a-f0-9]{64}/suite-[a-f0-9]{32}\.log',selection)
            or not isinstance(identity,str) or not re.fullmatch('[a-f0-9]{64}',identity)):
        raise core.Refusal('Invalid suite log identity.')
    key,name = selection.split('/')
    data = core.path(config['data']) if config['data'] else core.default_data()
    folder = data/'test-runs'/key
    if folder.resolve()!=folder:
        raise core.Refusal('Invalid suite storage.')
    for directory in (data,folder.parent,folder):
        private(directory)
    fd = os.open(folder,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        stream,props = open_regular(fd,name,private=True)
        with stream:
            digest = hashlib.sha256()
            while artifact.tell()<props.st_size:
                block = stream.read(min(CHUNK,props.st_size-artifact.tell()))
                if not block:
                    raise core.Refusal('Incomplete suite log.')
                digest.update(block)
                artifact.write(block)
            if digest.hexdigest()!=identity or signature(props)!=signature(os.fstat(stream.fileno())):
                raise core.Refusal('Suite log changed since execution.')
    finally:
        os.close(fd)
    return name


def logs(record):
    for index,step in enumerate(record.get('stages',[]),1):
        if step.get('kind')=='suite':
            result = step['result']
            if 'log_error' in result:
                yield f'logs/{index}-unavailable.txt',None
            for key,parts in result.get('logs',{}).items():
                if key not in ('console','runner'):
                    raise core.Refusal('Unknown suite log type.')
                yield f'logs/{index}-{key}.log',parts


def blocks(backend,config,part):
    selection,identity,size = part['id'],part['sha256'],part['size']
    if type(size) is not int or not 0<size<=LIMIT:
        raise core.Refusal('Invalid retained log size.')
    stream = None
    if getattr(backend,'remote_mode',False):
        review = backend.review_download('suite',selection,identity)
    else:
        stream,review = snapshot(backend,config,'suite',selection,identity)
    try:
        if review['size']!=size or review['sha256']!=identity:
            raise core.Refusal('Suite log review mismatch.')
        digest = hashlib.sha256()
        for offset in range(0,size,CHUNK):
            if stream is None:
                frame = backend.evidence_chunk(review,offset)
                if frame['offset']!=offset:
                    raise core.Refusal('Unexpected suite log offset.')
                block = base64.b64decode(frame['data'],validate=True)
            else:
                block = stream.read(CHUNK)
            if len(block)!=min(CHUNK,size-offset):
                raise core.Refusal('Incomplete suite log transfer.')
            digest.update(block)
            yield block
        if digest.hexdigest()!=identity:
            raise core.Refusal('Private suite log verification failed.')
    finally:
        if stream is not None:
            stream.close()


def include(out,hashes,backend,config,record,progress):
    for path,parts in logs(record):
        if progress:
            progress('Verifying '+path)
        digest = hashlib.sha256()
        with out.open(path,'w',force_zip64=True) as target:
            if parts is None:
                message = b'Full log retention failed. See run.json and bounded output.txt.\n'
                target.write(message)
                digest.update(message)
            else:
                for part in parts:
                    for block in blocks(backend,config,part):
                        target.write(block)
                        digest.update(block)
        hashes[path] = digest.hexdigest()
