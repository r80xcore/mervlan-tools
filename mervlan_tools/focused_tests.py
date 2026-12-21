"""One reviewed test per request. No arbitrary commands or caller-provided paths."""
import os
import re
import shutil
import signal
import subprocess
import tempfile
from uuid import uuid4

from . import core
from .deployment import digest, regular

LOCAL = 'dev-tools/tests/local/'
DRIVER = 'dev-tools/tests/router/mervlan_selftest.sh'
CASES = ('shell-syntax', 'action-lifecycle', 'client-refresh-contract', 'logging-polling',
         'mac-shield-lifecycle', 'nonce-uniqueness', 'owner-lock-contract', 'lock-publication',
         'action-parent-ownership', 'update-exclusivity', 'action-lock-failure',
         'dhcp-incomplete-lock', 'router-portability', 'maintenance-lock-interop', 'observation-lock')
LIMIT = 256 * 1024


def catalog(root):
    checkout = core.repo_info(root)
    # MerVLAN deliberately ignores dev-tools in Git.
    paths = [DRIVER]
    folder = root / LOCAL
    if folder.resolve() == folder and folder.is_dir():
        paths.extend(LOCAL + name for name in sorted(os.listdir(folder)))
    try:
        _, runner = regular(root, LOCAL+'run_all.sh')
        runner_id = digest(runner) if b'--queue-shell-case' in runner else ''
    except (OSError, core.Refusal):
        runner_id = ''
    rows = []
    for path in paths:
        if path != DRIVER and not re.fullmatch(LOCAL + r'[A-Za-z0-9][A-Za-z0-9_.-]{0,119}_test\.(sh|mjs)', path):
            continue
        try:
            _, data = regular(root, path, 4*1024*1024)
        except (OSError, core.Refusal):
            continue
        sha = digest(data)
        if path == DRIVER:
            for case in CASES:
                if re.search(rb'(?m)^\s*' + case.encode() + rb'\)\s+test_', data):
                    rows.append(dict(kind='Router', name=case, sha=sha))
        else:
            name = path[len(LOCAL):]
            if name in ('update_r1a_controller_test.sh', 'rc3_manager_publication_barrier_contract_test.sh'):
                continue
            rows.append(dict(kind='Ubuntu', name=name, sha=sha,
                             runner=runner_id if name.endswith('.sh') else ''))
    from .deployment import encode
    # The runner has its own glob discovery. Reject any test outside the reviewed inventory.
    tests = {name[len(LOCAL):] for name in paths if name.startswith(LOCAL)
             and name.endswith(('_test.sh','_test.mjs'))}
    tests -= {'update_r1a_controller_test.sh','rc3_manager_publication_barrier_contract_test.sh'}
    valid = tests == {r['name'] for r in rows if r['kind']=='Ubuntu'}
    extra = {}
    for filename in ('run_queue.py','collisions.conf'):
        try:
            extra[filename] = digest(regular(root, LOCAL+filename)[1])
        except FileNotFoundError:
            pass
        except (OSError, core.Refusal):
            valid = False
    compatible = runner_id and b'--q=' in runner and b'--check-metadata' in runner
    suite = digest(encode([runner_id, extra, rows])) if compatible and valid else None
    try:
        _, guard = regular(root, 'dev-tools/safety/mervlan_live_test_guard.sh')
        guard_id = digest(guard)
    except (OSError, core.Refusal):
        guard_id = None
    from .suite_runner import GROUPS
    groups = GROUPS
    if runner_id:
        declared = re.search(rb'(?ms)^valid_group\(\)\s*\{(.*?)^\}',runner)
        if declared:
            match = re.search(rb'(?m)^\s*([A-Z][A-Z_0-9]*(?:\|[A-Z][A-Z_0-9]*)*)\)\s+return 0\b',declared[1])
            if match:
                names = list(dict.fromkeys(match[1].decode().split('|')))
                if len(names)<=48 and all(len(n)<=32 for n in names):
                    groups=names
    return dict(checkout=checkout, rows=rows, suite=suite, guard=guard_id,groups=groups)


def run(backend, config, review, acknowledged):
    if acknowledged is not True or not isinstance(review, dict) or set(review) != {'repo','head','row','target'}:
        raise core.Refusal('Confirm a reviewed focused test.')
    root = core.resolve_repo(config, backend.repo)
    current = catalog(root)
    row = review['row']
    if (str(root) != review['repo'] or current['checkout']['head'] != review['head']
            or row not in current['rows']):
        raise core.Refusal('Checkout or test changed. Reload tests and review again.')
    if row['kind'] == 'Router':
        return router_test(backend, config, row, review['target'])
    if review['target'] is not None:
        raise core.Refusal('Local tests cannot target a router.')
    program = 'node' if row['name'].endswith('.mjs') else 'sh'
    executable = shutil.which(program)
    if not executable:
        raise core.Refusal('Missing Ubuntu dependency: ' + program)
    with tempfile.TemporaryFile() as output:
        args = [executable, LOCAL + row['name']]
        if row.get('runner'):
            args = [executable, LOCAL+'run_all.sh', '--queue-shell-case', row['name']]
        child = subprocess.Popen(args, cwd=root, stdin=subprocess.DEVNULL,
            stdout=output, stderr=subprocess.STDOUT, start_new_session=True,
            env={k:v for k,v in os.environ.items() if not k.startswith(('GIT_', 'SSH_', 'MERVLAN_'))})
        try:
            code = child.wait(timeout=180)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
            code = None
        size = output.tell()
        output.seek(max(0, size-LIMIT))
        text = ('[Last 256 KiB]\n' if size > LIMIT else '') + output.read(LIMIT).decode('utf8','replace')
    return dict(status='Timed out' if code is None else 'Passed' if code == 0 else
                'Skipped' if code == 77 else 'Failed', code=code, output=text)


def router_test(backend, config, row, target):
    from .router_actions import _pinned, SAFE_READ
    if not isinstance(target, dict) or row['name'] not in CASES:
        raise core.Refusal('Select a pinned device and a focused selftest.')
    router = _pinned(backend._router_settings(config), target.get('role'))
    if target != {k:router.target[k] for k in ('role','host','port','fingerprint')}:
        raise core.Refusal('Router identity changed. Reload devices.')
    root = '/tmp/mervlan_tmp/selftest.tools-' + uuid4().hex
    script = SAFE_READ + f"""
driver=/jffs/addons/mervlan/{DRIVER}
safe_file "$driver" || {{ echo UNAVAILABLE; exit; }}
hash=$(sha256sum "$driver") || {{ echo UNAVAILABLE; exit; }}
[ "${{hash%% *}}" = "{row['sha']}" ] || {{ echo MISMATCH; exit; }}
safe_chain /tmp/mervlan_tmp || {{ echo UNAVAILABLE; exit; }}
umask 077
mkdir {root} || {{ echo UNAVAILABLE; exit; }}
MERV_SELFTEST_ROOT_OVERRIDE={root} /bin/sh "$driver" {row['name']} </dev/null 2>&1
rc=$?
printf '\\nTOOLS_EXIT=%s\\n' "$rc"
"""
    try:
        data = router._request(script, limit=LIMIT, seconds=180, isolated=True).decode('utf8','replace')
    except OSError:
        return dict(status='Unknown', code=None, output='Connection lost or output/time limit reached. Check '+root+' before retrying.')
    if data.strip() in ('MISMATCH','UNAVAILABLE'):
        raise core.Refusal('Installed selftest differs from the checkout or is unavailable. Check Sync Nodes and sha256sum.')
    result = re.search(r'\nTOOLS_EXIT=(\d+)\n\Z', data)
    summary = re.search(r'selftest: passes=(\d+) failures=(\d+) root='+re.escape(root)+r'\n', data)
    code = int(result[1]) if result else None
    status = 'Unknown'
    if code is not None and summary:
        status = 'Failed' if code or int(summary[2]) else 'Passed' if int(summary[1]) else 'Inconclusive'
    return dict(status=status, code=code, output=data+'\nReview retained test state before cleanup: '+root)
