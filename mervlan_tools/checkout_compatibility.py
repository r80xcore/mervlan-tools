"""Static checkout diagnostics. No scripts run and no deployment rules change."""
import os
import re
import subprocess

from . import core, deployment as dep, focused_tests as tests, live_replacement as live
from .workspace_inspection import git

# Known intentional differences between full node synchronization and direct writes.
SYNC_ONLY = {'settings/settings.json', 'settings/lib_json.sh', 'settings/lib_owner_lock.sh',
             'settings/lib_action_lock.sh', 'settings/lib_maintenance_recovery.sh',
             'functions/heal_event.sh', 'functions/service-event-handler.sh',
             'EMERG/mervlan_full_cleanup.sh'}
RUNTIME = re.compile(r'(?:(?:functions|settings|templates|EMERG|www)/(?:[A-Za-z0-9_-]+/)*)?'
                     r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,100}\.(?:sh|asp|html|js|css|mjs)$')


def snapshot(backend, config):
    try:
        return check(*backend._replacement_context(config))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, core.Refusal):
        return {'issues':['Compatibility unavailable. Verify checkout, Git metadata and profile paths.'],'checks':[]}


def check(root, protected):
    issues, checks = [], []
    def note(message, paths):
        if paths:
            sample = sorted(paths)[:30]
            suffix = ' …' if len(paths)>len(sample) else ''
            issues.append(message+' · '+', '.join(sample)+suffix)

    def safe(path):
        return (root/path).resolve() not in protected

    def read(path):
        if safe(path):
            try:
                return dep.regular(root,path)[1]
            except (OSError,core.Refusal):
                pass
        return b''

    tracked = {os.fsdecode(n) for n in git(root,'ls-files','-z','--cached').split(b'\0') if n}
    # The optional selftest is checked separately from the static manifests.
    mapped = set(dep.MODES) - {dep.SELFTEST}
    extra = {p for p in tracked-mapped if len(p)<220 and RUNTIME.fullmatch(p)
             and not re.search('credential|secret|private|password',p,re.I) and safe(p)}
    note('New tracked runtime candidates outside the deployment map', extra)
    note('No longer tracked',mapped-tracked)
    missing = {p for p in mapped & tracked if not safe(p) or (root/p).resolve()!=root/p or not (root/p).is_file()}
    note('Missing, protected or linked mapped paths',missing)
    checks.append(f'{len(mapped & tracked)-len(missing)} of {len(mapped)} mapped paths present and tracked')

    manifest = read(dep.CONTRACT_PATH)
    if manifest == dep.CONTRACT_BYTES:
        checks.append('Public index preview manifest matches')
    else:
        issues.append('Public index preview unavailable. Repair manifest missing or changed.')
        modes = {os.fsdecode(path):int(mode,8) for mode,path in
                 re.findall(rb'(?m)^([0-7]{4}) ([a-zA-Z0-9_./-]+)$',manifest)}
        if modes:
            note('Removed from Repair manifest',dep.LEGACY_MODES.keys()-modes.keys())
            for path in sorted(modes.keys() & mapped):
                if modes[path]!=dep.MODES[path]:
                    issues.append(f'Repair mode · {path} · expected {dep.MODES[path]:04o}, found {modes[path]:04o}')
            additions = modes.keys()-dep.LEGACY_MODES.keys()
            if additions:
                issues.append(f'{len(additions)} new Repair entries require review.')

    sync = read('functions/sync_nodes.sh')
    def paths(key):
        block = re.search(rb'(?m)^'+key+rb'="\s*\n([^"]+)"',sync)
        if block and all(re.fullmatch(rb'[A-Za-z0-9_./-]+',v) for v in block[1].split()):
            return {os.fsdecode(v) for v in block[1].split()}
        return set()
    files = paths(b'FILES_TO_COPY')
    executable = paths(b'FILES_TO_COPY_CHMOD')
    data = paths(b'FILES_TO_COPY_CHMOD_644')
    if not files:
        issues.append('Cannot identify the static Sync Nodes file list.')
    else:
        expected = (live.NODE_FILES - {dep.SELFTEST}) | SYNC_ONLY
        checks.append(f'Sync Nodes · {len(files)} static entries, {len(files & SYNC_ONLY)} expected sync-only paths')
        note('Missing from Sync Nodes',expected-files)
        added = files-expected
        note('New Sync Nodes entries',(added & (mapped | extra)))
        if added-(mapped | extra):
            issues.append(f'{len(added-(mapped | extra))} other new Sync Nodes entries require review.')
        if executable | data != files or executable & data:
            issues.append('Node permission lists are inconsistent or unavailable.')
        note('Node modes differ from deployment map',
             {p for p in mapped & (executable | data) if dep.MODES[p]!=(0o755 if p in executable else 0o644)})

    for path, digest in [(live.REPAIR,live.REPAIR_SHA),(live.JSON_LIB,live.JSON_SHA)]:
        path = path.removeprefix(dep.CANONICAL+'/')
        if dep.digest(read(path))!=digest:
            issues.append('Checkout bootstrap identity missing or unqualified · '+path)
        else:
            checks.append('Qualified checkout bootstrap · '+path)

    runner = read(tests.LOCAL+'run_all.sh')
    if all(flag in runner for flag in (b'--queue-shell-case',b'--q=',b'--check-metadata')):
        checks.append('Run All options detected')
    else:
        issues.append('Run All missing or incompatible options')
    for name in ('run_queue.py','collisions.conf'):
        if not read(tests.LOCAL+name):
            issues.append('Queue dependency unavailable · '+name)
    driver = read(tests.DRIVER)
    available = {name for name in tests.CASES if re.search(rb'(?m)^\s*'+name.encode()+rb'\)\s+test_',driver)}
    checks.append(f'Router selftest · {len(available)} of {len(tests.CASES)} known cases recognized')
    available_extra = {name.decode() for name in re.findall(
        rb'(?m)^\s*([a-z][a-z0-9-]{0,60})\)\s+test_[a-z0-9_]+\s*;;',driver)}-set(tests.CASES)
    if available_extra:
        checks.append('Other driver cases · inspection only · '+', '.join(sorted(available_extra)[:50]))
    if not driver:
        issues.append('Router selftest driver unavailable')
    else:
        note('Router cases unavailable',set(tests.CASES)-available)
    if read('dev-tools/safety/mervlan_live_test_guard.sh'):
        checks.append('Live test guard present in checkout')
    else:
        issues.append('Live test guard unavailable')
    return {'issues':issues,'checks':checks}
