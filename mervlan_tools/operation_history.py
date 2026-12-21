"""Private per-client operation journal. No command bodies, raw results or credentials."""
import json
import os
from pathlib import Path
import re
import tempfile
import stat
from datetime import datetime
from uuid import uuid4

from .debug_records import stamp

EVENT = re.compile(r'op-[0-9a-f]{16}\.json')
PENDING = {'Running','Pending','Unknown','Unknown / refused','outcome-unknown','unknown','unverified'}
SKIP = ('Reading router source log','Inspecting local workspace','Inspecting remote workspace',
        'Disconnecting SSH session','Scanning checkout','Refreshing audit inventory','Checking MerVLAN action status')


def private(root):
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if root.is_symlink() or (os.name!='nt' and (root.stat().st_mode & 0o077 or root.stat().st_uid!=os.getuid())):
        raise ValueError('History requires a private client directory.')


def write(root,event):
    private(root)
    if not EVENT.fullmatch(event['file']):
        raise ValueError('Invalid event ID.')
    with tempfile.NamedTemporaryFile(dir=root,delete=False) as tmp:
        name=tmp.name
        tmp.write(json.dumps(event).encode())
    try:
        os.replace(name,root/event['file'])
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _read(path,limit):
    props=path.lstat()
    if not stat.S_ISREG(props.st_mode) or props.st_nlink!=1 or props.st_size>limit:
        raise ValueError('Unsafe or oversized record.')
    try:
        with path.open('rb') as stream:
            data=stream.read(limit+1)
        if len(data)>limit:
            raise ValueError('History record too large.')
        row=json.loads(data)
    except RecursionError as exc:
        raise ValueError('History record is nested too deeply.') from exc
    if not isinstance(row,dict):
        raise ValueError('Expected a history object.')
    return row


def read_run(path):
    row=_read(path,128*1024*1024)
    if (row.get('run')!=path.stem or not isinstance(row.get('output'),str)
            or not isinstance(row.get('captures'),list)
            or not all(isinstance(c,str) and re.fullmatch(r'capture-[a-zA-Z0-9_-]{8}',c)
                       for c in row['captures'])
            or not isinstance(row.get('stages',[]),list)):
        raise ValueError('Invalid run ID, output or capture list.')
    for stage in row.get('stages',[]):
        if not isinstance(stage,dict):
            raise ValueError('Invalid run stage.')
        if stage.get('kind')=='suite':
            result=stage.get('result')
            if not isinstance(result,dict) or not isinstance(result.get('logs',{}),dict):
                raise ValueError('Missing suite result.')
            for key,parts in result.get('logs',{}).items():
                if key not in ('console','runner') or not isinstance(parts,list):
                    raise ValueError('Invalid suite log entry.')
    return row


def events(root,skipped=None):
    if not root.exists():
        return []
    private(root)
    rows=[]
    for path in root.glob('op-*.json'):
        if not EVENT.fullmatch(path.name):
            continue
        try:
            row=_read(path,65536)
            if (row.get('file')!=path.name or
                    not all(isinstance(row.get(k),str) for k in ('started','status','title')) or
                    not all(isinstance(row.get(k), (str,type(None))) for k in
                            ('device','run','capture','action','token','reviewed')) or
                    not isinstance(row.get('checkout',{}),dict) or
                    (row.get('target') is not None and not isinstance(row['target'],dict)) or
                    (row.get('capture') and not re.fullmatch(r'capture-[a-zA-Z0-9_-]{8}',row['capture']))):
                raise ValueError('Invalid operation metadata.')
            datetime.fromisoformat(row['started'])
            rows.append(row)
        except (ValueError,OSError):
            if skipped is not None:
                skipped.append(path.name)
    return sorted(rows,key=lambda r:r['started'],reverse=True)


def unresolved(event):
    return not event.get('reviewed') and (event['status'] in PENDING or 'unknown' in event['status'].lower())


def begin(root,title,context):
    if title.startswith(SKIP) or title=='Refreshing action log':
        return None
    row=dict(file='op-'+uuid4().hex[:16]+'.json',started=stamp(),title=title[:250],
             status='Running',checkout={k:context.get(k) for k in ('repo','branch','head')})
    write(root,row)
    return row


def finish(root,row,result,error=None):
    if not row:
        return
    if isinstance(result,tuple) and result:
        result=result[0]
    value=result if isinstance(result,dict) else {}
    state=str(value.get('status') or value.get('state') or 'Completed')
    if error:
        state='Unknown' if 'unknown' in error.lower() or 'lost' in error.lower() else 'Failed'
        row['error']=error[:1200]
    if state=='submitted':
        state='Pending'
    if isinstance(value.get('sync'),dict) and value['sync'].get('status') not in ('complete','failed'):
        state='Unknown'
        row.update(target=value.get('target'),token=value['sync'].get('token'),action='sync')
    if isinstance(value.get('receipt'),dict) and value['receipt'].get('status')=='outcome-unknown':
        state='Unknown'
    if any(signal in str(value.get('error','')).lower() for signal in ('unknown','lost','disconnected')):
        state='Unknown'
    row.update(status=state,finished=stamp())
    for key in ('id','backup_id','run','action','token'):
        if isinstance(value.get(key),str):
            row[key]=value[key][:160]
    target=value.get('target')
    if isinstance(target,dict):
        row['device']=target.get('role')
    if isinstance(value.get('path'),str) and re.fullmatch('capture-[A-Za-z0-9_-]{8}',value['path'].split('/')[-1]):
        row['capture']=value['path'].split('/')[-1]
    if isinstance(value.get('receipt'),dict) and value['receipt'].get('backup_id'):
        row['backup_id']=value['receipt']['backup_id']
    write(root,row)


def diagnostic_summary(rows):
    # No free-form fields, paths, output, endpoint names or user-supplied test names.
    categories=('Reading','Reviewing','Comparing','Loading','Running','Deploying','Creating',
                'Collecting','Saving','Checking','Listing','Restoring','Downloading','Verifying')
    return [dict(time=r['started'],category=next((k for k in categories if r['title'].startswith(k)),'Other'),
                 result='Needs review' if unresolved(r) else 'Failed' if r['status'].lower() in
                 ('failed','error','incomplete','refused','partial') else 'Recorded') for r in rows[:50]]
