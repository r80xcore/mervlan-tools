"""One reviewed, sequential deployment on the existing local or SSH adapter."""
from time import monotonic, sleep
from uuid import uuid4

from . import debug_records as records

IDENTITY = ('role','host','port','fingerprint')


def identity(row):
    return {key:row[key] for key in IDENTITY}


def sync_nodes(backend, config, target, progress, record, checkpoint, action='sync'):
    pending = backend.run_router_action(config,action,target,True)
    record['sync'] = pending
    token = pending['token']
    checkpoint(action=action,token=token)
    start = monotonic()
    while monotonic()-start < 300:
        progress(f"Sync Nodes · waiting for MAIN · {int(monotonic()-start)}s")
        state = backend.read_router_action(config,action,token)
        if state.get('token')!=token or state.get('action')!=action:
            break
        record['sync'] = state
        if state['status']=='complete':
            return
        if state['status']=='failed':
            raise ValueError('Sync Nodes failed. Review the node logs.')
        if state['status']=='stale':
            break
        sleep(3)
    raise ValueError('Sync outcome unknown. Inspect MAIN and node logs before retrying.')


def run(backend,config,plan,alternate,options,progress,checkpoint=lambda **kwargs:None):
    target = identity(plan['target'])
    role = target['role']
    checkout = plan['checkout']
    tests = options['tests']
    nodes = options['nodes']
    capture = options['capture'] or any(row['kind']=='Router' for row in tests)
    run_id = 'deploy-'+uuid4().hex[:12]
    record = dict(run=run_id,started=records.stamp(),target=target,checkout=checkout,
                  stages=[],captures=[],status='Incomplete',title='Deploy to '+role)
    checkpoint(run=run_id,target=target,device=role,plan_id=plan['id'])
    previous = {}
    comparison = None

    def stage(name):
        checkpoint(stage=name,captures=list(record['captures']))
        progress(name)
        record['stages'].append(dict(name=name,status='In progress'))
        return record['stages'][-1]

    def validate():
        current = {row['role']:identity(row) for row in backend.router_targets(config)['targets']}
        if current.get(role)!=target or (nodes and nodes!={k:v for k,v in current.items() if k.startswith('NODE')}):
            raise ValueError('Device selection changed. Reload devices and review again.')

    def collect(name):
        entry = stage('Evidence · '+name)
        validate()
        result = backend.collect_router(config,[role],'evidence',run_id+'-'+name,True,progress)
        entry.update(status=result['status'],result=result)
        if result.get('path'):
            record['captures'].append(result['path'].rsplit('/',1)[-1])
        if options['review']:
            records.annotate(backend,config,result,previous,options['refs'])
        if result['status']!='PASS':
            raise ValueError('Evidence collection incomplete.')

    attempted = False
    try:
        settings_sync = options.get('settings_sync', False)
        if settings_sync and (nodes or role != 'MAIN' or not any(r.get('migration') for r in plan['rows'])):
            raise ValueError('Settings-only sync requires a MAIN migration without full sync.')
        if nodes and role!='MAIN':
            raise ValueError('Only MAIN can synchronize nodes.')
        validate()
        if tests:
            catalog = backend.test_catalog(config)
            if (any(catalog['checkout'][k]!=checkout[k] for k in ('repo','head'))
                    or any(row not in catalog['rows'] for row in tests)):
                raise ValueError('Selected tests changed. Discover and review again.')
        if capture:
            collect('before')
        entry = stage('Back up, replace and verify · '+role)
        attempted = True
        reviewed = plan['id']
        if plan.get('boot_recovery'):
            if not options.get('boot_recovery') or tests or nodes or alternate:
                raise ValueError('Confirm a standalone failed-boot recovery.')
            reviewed = 'boot-recovery-' + reviewed
        receipt = backend.replace_live_files(config,plan,reviewed,role=role,alternate=alternate)
        record['receipt'] = receipt
        checkpoint(backup_id=receipt.get('backup_id'),replacement=receipt['status'])
        entry.update(status=receipt['status'])
        if receipt.get('settings_status'):
            entry.update(name='Runtime files · MAIN', status=receipt.get('runtime_status',receipt['status']))
            stage('Settings migration · MAIN').update(status=receipt['settings_status'])
        if receipt['status']!='verified':
            raise ValueError(receipt.get('reason') or 'Replacement unverified. Inspect the router before retrying.')
        if settings_sync:
            entry = stage('Sync settings only')
            validate()
            sync_nodes(backend,config,target,progress,record,checkpoint,'sync-settings')
            entry.update(status='Complete · reported by MAIN')
        if nodes:
            entry = stage('Sync Nodes')
            validate()
            sync_nodes(backend,config,target,progress,record,checkpoint)
            entry.update(status='Complete')
            # Observe the actual selected payload on each pinned node. MAIN's
            # completion token alone does not establish a per-node result.
            failed = False
            for name,node in nodes.items():
                entry = stage('Check selected runtime files · '+name)
                if not node['fingerprint']:
                    entry.update(status='Not verified · unpinned')
                    failed = True
                    continue
                try:
                    result = backend.compare_deployment(config,name)
                    if identity(result['target'])!=node:
                        raise ValueError('Device identity changed')
                    hashes = {r['key']:r['remote'].get('sha256') for r in result['rows']}
                    mismatches = [k for k,v in options['payload'].items() if hashes.get(k)!=v]
                    entry.update(status='Mismatch or missing' if mismatches else 'Verified',mismatches=mismatches)
                    failed |= bool(mismatches)
                except Exception as exc:
                    entry.update(status='Unverified',error=str(exc))
                    failed = True
            if failed:
                raise ValueError('Node verification incomplete. Inspect the node results before testing.')
        for row in tests:
            entry = stage('Test · '+row['name'])
            review = dict(repo=checkout['repo'],head=checkout['head'],row=row,
                          target=target if row['kind']=='Router' else None)
            result = backend.run_test(config,review,True)
            entry.update(status=result['status'],result=result)
            if result['status']!='Passed':
                raise ValueError('Stopped at '+row['name'])
        record['status']='Passed'
    except Exception as exc:
        record['error']=str(exc)
        if record['stages'] and record['stages'][-1]['status']=='In progress':
            record['stages'][-1]['status']='Stopped / unverified'
    if attempted:
        if capture:
            try:
                collect('after')
            except Exception as exc:
                record['status']='Incomplete'
                record['stages'][-1].update(status='Incomplete',error=str(exc))
        try:
            progress('Refreshing comparison · '+role)
            refreshed = backend.compare_deployment(config,role)
            if identity(refreshed['target'])!=target:
                raise ValueError('Router identity changed.')
            comparison = refreshed
        except Exception as exc:
            record['refresh_error']=str(exc)
    record['output']=records.encode(record).decode()
    return record,comparison
