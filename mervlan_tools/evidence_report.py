"""Offline inspection of captured bytes. Findings are observations, not live verdicts."""
from datetime import datetime, timezone
import hashlib
import json
import re
from collections import Counter

LEVELS = ('Critical', 'Error', 'Warning', 'Unknown', 'Information')
ROLE = re.compile(r'MAIN|NODE(?:[1-9]|10)')
LOG = re.compile(r'\b(panic|fatal|out of memory|segmentation fault|failed|failure|error|timeout|timed out|warning|warn)\b', re.I)
BENIGN = re.compile(r'\b(?:no (?:errors?|failures?)|(?:errors?|failures?|failed)[:= ]+0\b|0 (?:errors?|failures?)|error handling|timeout=\d+)', re.I)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


LOG_TIMESTAMP = re.compile(
    r'^\s*\[?(?:(?:\d{4}[-/]\d\d[-/]\d\d[T ]|[A-Z][a-z]{2}\s+\d{1,2}\s+)?'
    r'\d\d:\d\d:\d\d(?:[.,]\d+)?(?:Z|[+-]\d\d:?\d\d)?\]?|\d+\.\d+\])\s+'
)


def finding_key(issue):
    """Match repeated log messages across times, retaining device IDs and VLANs."""
    evidence = issue['evidence']
    if issue['title'].startswith('Log signal'):
        evidence = LOG_TIMESTAMP.sub('',evidence)
    return issue['title'],issue['source'],evidence


def capture_info(files,role,report):
    version = report['facts'].get('MerVLAN version',['Version unavailable'])[0]
    epoch = json.loads(files['summary.json']).get('captured_at')
    if type(epoch) is int and 0 < epoch <= 253402300799:
        return dict(version=version,epoch=epoch)
    # Older captures record local wall time without a timezone.
    try:
        local = json.loads(files[role+'/manifest.json'])['timestamp_local']
        stamp = datetime.strptime(local,'%Y-%m-%d_%H%M%S').strftime('%Y-%m-%d %H:%M')
        return dict(version=version,local=stamp)
    except (ValueError,TypeError,KeyError):
        return dict(version=version)


def describe(info):
    date = info.get('local','')
    date = date+' host time' if date else 'Capture date unavailable'
    if info.get('epoch'):
        when = datetime.fromtimestamp(info['epoch'],timezone.utc)
        days = (datetime.now(timezone.utc)-when).days
        date = when.strftime('%Y-%m-%d %H:%M UTC')
        if days>=0:
            date += f' · {days}d old' if days else ' · under 1d old'
    return info.get('version','Version unavailable')+' · '+date


def analyse(files):
    summary = json.loads(files['summary.json'])
    devices = {d['role']:d for d in summary.get('devices',[]) if ROLE.fullmatch(d.get('role',''))}
    for path in files:
        role = path.split('/')[0]
        if ROLE.fullmatch(role):
            devices.setdefault(role, {'role':role})
    return {role:inspect(role,row,files,precise_logs='captured_at' in summary)
            for role,row in devices.items()}


def inspect(role, row, files, *, precise_logs=False):
    paths = {}
    for name in sorted(files):
        if name.startswith(role+'/'):
            paths[name[len(role)+1:].removeprefix(role+'/')] = name
    def read(key):
        return files.get(paths.get(key), b'')[:4*1024*1024].decode('utf8','replace')
    conn = dict(re.findall(r'^(host|ssh_port)=(.+)$',read('connection.txt'), re.M))
    endpoint = [role,conn.get('host'),conn.get('ssh_port')]
    issues, facts = [], {}
    def add(level, title, source, evidence, suggestion, line=1):
        issues.append(dict(level=level,title=title,source=paths.get(source,'summary.json'),line=line,
                           evidence=str(evidence)[:450],suggestion=suggestion))
    if row.get('state') != 'complete':
        add('Unknown','Incomplete collection','manifest.json',row.get('state','No terminal state'),
            'Review connection and transfer errors before relying on missing files.')
    for key in ('network/bridges.txt','network/proc-vlan.txt','metadata/mervlan-version.txt','logs/vlan_manager.log'):
        value = read(key).strip()
        if not value or value.startswith(('MISSING ','ABSENT ','UNAVAILABLE')) or 'command not found' in value:
            add('Unknown','Missing observation · '+key,key,value or 'No data','Check firmware support and the capture manifest.')
    for key, fact in [('network/bridge-members.txt','Bridge members'),('network/proc-vlan.txt','VLAN interfaces'),
                      ('metadata/mervlan-version.txt','MerVLAN version'),('metadata/boot-id.txt','Boot ID'),
                      ('network/bridge-vlans.txt','Bridge VLANs'),('settings/hashes.txt','Settings digests')]:
        value = read(key).strip()
        if not value or value.startswith(('MISSING','ABSENT')) or 'unavailable' in value.lower():
            continue
        if key.endswith('hashes.txt'):
            values = sorted(re.findall(r'\b[0-9a-f]{32}(?:[0-9a-f]{32})?\b',value))
        elif key.endswith('proc-vlan.txt'):
            values = sorted(' '.join(s.split()) for s in value.splitlines() if re.search(r'\|\s*\d+\s*\|',s))
        else:
            values = [value.splitlines()[0][:180]] if key.startswith('metadata') else sorted(value.splitlines()[:512])
        if values or key.endswith('proc-vlan.txt'):
            facts[fact] = values
    if 'Bridge members' not in facts:
        bridge = None
        members = []
        for line in read('network/bridges.txt').splitlines():
            cols = line.split()
            if len(cols)>=3 and cols[2] in ('yes','no'):
                bridge = cols[0]
                cols = cols[3:]
            if bridge and len(cols)==1:
                members.append(bridge+'/'+cols[0])
        if members:
            facts['Bridge members'] = sorted(members)
    for key,pattern,title in (
        ('mac-shield/dhcp-hold-state.txt',r'/recovery\.pending\b','DHCP recovery pending'),
        ('mac-shield/dhcp-hold-state.txt',r'/merv_dhcp_hold\.active\b','DHCP Hold marker present'),
        ('lifecycle/recovery-markers.txt',r'/(?:node_reconcile\.pending|update\.quiesce|update\.journal)$','Pending maintenance marker'),
        ('hooks/live-test-guard.txt',r'/live_test_guard/armed$','Live test guard armed'),
        ('lifecycle/locks-tree.txt',r'/(?:mervlan_action|mervlan_manager|mervlan_maintenance)\.lock$','Operation lock present')):
        for number,line in enumerate(read(key).splitlines(),1):
            if re.search(pattern,line):
                add('Information' if 'lock' in title else 'Warning',title,key,line,
                    'Check the owning action and timestamps. Transient state can be expected during an operation.',number)
                break
    for chain in ('MERV_MAC','MERV_QT','MERV_DHCP_HOLD'):
        key = 'l2/'+chain+'.txt'
        rc = re.search(r'^rc=(\d+)$',read(key),re.M)
        if rc:
            facts[chain+' query'] = ['available' if rc[1]=='0' else 'absent or unsupported']
            if rc[1]!='0' and chain!='MERV_DHCP_HOLD':
                add('Unknown',chain+' query unavailable',key,rc[0],'Verify feature settings and firmware support before diagnosing missing rules.')
    for key in ('logs/vlan_manager.log','logs/cli_output.log','logs/boot_wrap.log','logs/syslog-mervlan-filter.txt','logs/dmesg.txt'):
        seen = set()
        lines = read(key).splitlines()
        for i in range(len(lines)-1,max(-1,len(lines)-5001),-1):
            line = lines[i][:2048]
            m = LOG.search(BENIGN.sub('',line))
            if not m:
                continue
            # Retain the original report format and digest for legacy baselines.
            signature = LOG_TIMESTAMP.sub('',line[:450]) if precise_logs else re.sub(r'\b\d+\b','#',line[-160:])
            if signature in seen:
                continue
            seen.add(signature)
            severity = ('Critical' if m[1].lower() in ('panic','fatal','out of memory','segmentation fault')
                        else 'Warning' if m[1].lower().startswith(('warn','time')) else 'Error')
            add(severity,'Log signal · '+m[1].lower(),key,line,
                'Check timestamp and surrounding lines. This may predate the current run.',i+1)
            if len(seen)>=30:
                break
    for key in sorted(paths):
        if key=='workers/job-metadata.txt' or (key.startswith('workers/') and key.endswith('.status')):
            match = re.search(r'^(?:state|status)=(?:failed|error)$',read(key),re.M|re.I)
            if match:
                add('Error','Failed worker result',key,match[0],'Match the run ID and inspect the worker log.',read(key)[:match.start()].count('\n')+1)
    issues.sort(key=lambda i:LEVELS.index(i['level']))
    return dict(role=role,endpoint=endpoint,pin=row.get('fingerprint'),complete=row.get('state')=='complete',
                facts=facts,findings=issues,counts=dict(Counter(i['level'] for i in issues)),
                identity=fingerprint([endpoint,row.get('fingerprint')]) if all(endpoint) else None)


def compare(old, new):
    if (not all(old['endpoint']) or not all(new['endpoint']) or old['role']!=new['role'] or old['endpoint']!=new['endpoint'] or
            (old['pin'] and new['pin'] and old['pin']!=new['pin'])):
        raise ValueError('These captures belong to different devices or endpoint identities.')
    def index(report):
        return {finding_key(i):i for i in reversed(report['findings'])}
    a,b = index(old),index(new)
    changes = []
    for key in sorted(old['facts'].keys() | new['facts'].keys()):
        before,after = old['facts'].get(key),new['facts'].get(key)
        if key in ('Bridge members','Bridge VLANs','VLAN interfaces') and before and after:
            before,after = (sorted(' '.join(v.split()) for v in group if v.strip()) for group in (before,after))
        if before==after:
            continue
        change = dict(check=key,before=before,after=after,level='Information')
        if before is None or after is None:
            change['level']='Unknown'
        elif key=='Bridge members':
            moved = [v for v in set(after)-set(before) if v.startswith('br0/') and
                     any(x.endswith('/'+v[4:]) and not x.startswith('br0/') for x in before)]
            change['level']='Critical' if moved else 'Warning'
            if moved:
                change['review']='Potential br0 exposure. Verify intended placement of '+', '.join(moved)
        elif key=='VLAN interfaces' and set(before)-set(after):
            change['level']='Warning'
        changes.append(change)
    changes.sort(key=lambda c: LEVELS.index(c['level']))
    return dict(changes=changes,new=[b[k] for k in sorted(b.keys()-a.keys())],
                existing=[b[k] for k in sorted(a.keys()&b.keys())],
                no_longer_observed=[a[k] for k in sorted(a.keys()-b.keys())],
                incomplete=not (old['complete'] and new['complete']))
