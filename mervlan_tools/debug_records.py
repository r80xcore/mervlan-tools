"""Client-side private run records and verified evidence bundles."""
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import zipfile

from . import core, evidence_report as reports
from .evidence_view import read_capture, members


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def encode(value):
    return json.dumps(value,ensure_ascii=True,indent=2).encode()


def archive_run(folder, record):
    if not re.fullmatch(r'(tests|actions|deploy)-[0-9a-f]{12}',record['run']):
        raise core.Refusal('Invalid run identifier.')
    folder = Path(folder)
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    if folder.is_symlink() or (os.name!='nt' and (folder.stat().st_mode & 0o077 or folder.stat().st_uid!=os.getuid())):
        raise core.Refusal('Run history requires a private client folder.')
    with os.fdopen(os.open(folder/(record['run']+'.json'),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as out:
        out.write(encode(record))


def history(folder):
    root = Path(folder)
    if not root.is_dir() or root.is_symlink():
        return []
    return sorted((p for p in root.glob('*.json') if not p.is_symlink() and
                   re.fullmatch(r'(tests|actions|deploy)-[0-9a-f]{12}',p.stem)),
                   key=lambda p:p.stat().st_mtime,reverse=True)


def differences(old, new):
    result = {}
    for role, report in new.items():
        if role in old:
            try:
                result[role] = reports.compare(old[role],report)
            except ValueError as exc:
                result[role] = {'unavailable':str(exc)}
    return result


def has_logs(record):
    from .suite_logs import logs
    return any(parts for _,parts in logs(record))


def bundle(backend, config, record, destination, baselines, progress=None):
    target = Path(destination)
    if os.path.lexists(target):
        raise core.Refusal('Choose a new ZIP filename.')
    hashes = {}
    ids = list(dict.fromkeys(record['captures']))
    comparisons = {}
    observed = {}
    first = {}
    previous = {}
    references = set()
    with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as tmp:
        name = tmp.name
    try:
        with zipfile.ZipFile(name,'w',compression=zipfile.ZIP_DEFLATED) as out:
            def add(path, data):
                hashes[path] = hashlib.sha256(data).hexdigest()
                out.writestr(path,data)
            from .suite_logs import include
            include(out,hashes,backend,config,record,progress)
            add('run.json',encode(record))
            add('output.txt',record.get('output','').encode('utf-8','replace'))
            for cid in ids:
                if not re.fullmatch(r'capture-[A-Za-z0-9_-]{8}',cid):
                    raise core.Refusal('Invalid capture identifier.')
                if progress:
                    progress('Verifying private capture '+cid)
                raw = read_capture(backend,config,cid,raw=True)
                files = members(io.BytesIO(raw))
                result = reports.analyse(files)
                observed[cid] = result
                add('evidence/'+cid+'.tar',raw)
                add('analysis/'+cid+'.json',encode(result))
                if cid in references:
                    continue
                comparisons[cid] = dict(previous=differences(previous,result),initial=differences(first,result))
                previous.update(result)
                for role,item in result.items():
                    first.setdefault(role,item)
                    base = baselines.get(item['identity'])
                    if base and base['id'] not in ids:
                        references.add(base['id'])
                        ids.append(base['id'])
            for cid,group in comparisons.items():
                group['known_good'] = {}
                for role,item in observed[cid].items():
                    base = baselines.get(item['identity'])
                    if base:
                        ref = observed[base['id']][role]
                        if reports.fingerprint(ref)!=base['digest']:
                            raise core.Refusal('Baseline report changed. Review it again before export.')
                        group['known_good'][role] = dict(capture=base['id'],comparison=reports.compare(ref,item))
            add('comparisons.json',encode(comparisons))
            add('README.txt',b'PRIVATE. Contains raw device data and logs. Review before sharing. Capture order and test results are in run.json. Missing observations do not prove recovery.\n')
            out.writestr('SHA256SUMS', ''.join(f'{v}  {k}\n' for k,v in hashes.items()))
        with zipfile.ZipFile(name) as check:
            if check.testzip() is not None:
                raise core.Refusal('Debug package verification failed.')
        if os.name=='nt':
            os.rename(name,target)
        else:
            os.link(name,target)
        return {'path':str(target),'captures':len(ids)}
    finally:
        if os.path.exists(name):
            os.unlink(name)


def annotate(backend,config,result,previous,refs):
    """Enrich a private desktop record. Review failure leaves collection status intact."""
    if not result.get('findings') or not result.get('path'):
        return
    try:
        cid = result['path'].rsplit('/',1)[-1]
        current = reports.analyse(backend.read_evidence(config,cid))
        result['previous'] = differences(previous,current)
        previous.update(current)
        for role,item in current.items():
            ref = refs.get(item['identity'])
            if ref:
                old = reports.analyse(backend.read_evidence(config,ref['id']))[role]
                if reports.fingerprint(old)!=ref['digest']:
                    raise ValueError('Known-good report changed. Review it again.')
                result.setdefault('known_good',{})[role] = dict(capture=ref['id'],comparison=reports.compare(old,item))
    except Exception as exc:
        result['comparison_error']=str(exc)
