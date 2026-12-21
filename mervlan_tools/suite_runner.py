"""Reviewed run_all.sh options shared by the desktop and Ubuntu host."""
import json
from .suite_progress import Tracker
import os
import signal
import subprocess
import tempfile
import time

from . import core
from .deployment import digest

GROUPS = 'CORE SETTINGS HARDWARE VLAN MAC_SHIELD OBSERVATION BOOT HEAL SSH NODES INSTALL UPDATE REPAIR RECOVERY WEBUI'.split()
RUNNER = 'dev-tools/tests/local/run_all.sh'
TIMEOUT = 7200


def arguments(options, groups_allowed=GROUPS):
    if not isinstance(options, dict) or set(options) != {'workers','groups','mode','plain','nolog'}:
        raise core.Refusal('Invalid suite settings.')
    jobs, groups, mode = options['workers'], options['groups'], options['mode']
    if (type(jobs) is not int or not 1 <= jobs <= 20 or mode not in ('all','rerun','metadata')
            or type(options['plain']) is not bool or type(options['nolog']) is not bool
            or not isinstance(groups, list) or len(groups) > len(groups_allowed)
            or any(g not in groups_allowed for g in groups) or len(set(groups)) != len(groups)
            or (mode != 'all' and groups)):
        raise core.Refusal('Use 1–20 workers and supported test groups.')
    if mode == 'metadata':
        return ['--check-metadata']
    args = ['--rerun'] if mode == 'rerun' else []
    args.append(f'--q={jobs}')
    for group in groups:
        args.extend(['--group', group])
    return args + ['--'+flag for flag in ('plain','nolog') if options[flag]]


def run(backend, config, review, acknowledged, progress):
    from .focused_tests import catalog, LIMIT
    import fcntl
    if acknowledged is not True or not isinstance(review, dict) or set(review) != {'repo','head','suite','options'}:
        raise core.Refusal('Review and confirm the test suite.')
    root = core.resolve_repo(config, backend.repo)
    current = catalog(root)
    args = arguments(review['options'],current.get('groups',GROUPS))
    if (review['repo'] != str(root) or current['checkout']['head'] != review['head']
            or not current['suite'] or review['suite'] != current['suite']):
        raise core.Refusal('Checkout, runner or tests changed. Discover tests again.')
    data = core.path(config['data']) if config['data'] else core.default_data()
    folder = data / 'test-runs' / digest(os.fsencode(root))
    if (folder.resolve() != folder or folder.is_relative_to(core.TOOLS) or folder.is_relative_to(root)
            or any((p/'.git').is_file() or (p/'.git/HEAD').is_file() for p in (folder,*folder.parents))):
        raise core.Refusal('Choose private test storage outside source directories.')
    for directory in (data, folder.parent, folder):
        core.private_dir(directory)
    with open(folder/'suite.lock','a') as lock, tempfile.TemporaryFile() as output:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise core.Refusal('A suite is already running for this checkout.')
        log = folder/'latest.log'
        if log.is_symlink() or (log.exists() and (not log.is_file() or log.stat().st_nlink != 1)):
            raise core.Refusal('Invalid suite log.')
        if '--rerun' in args and not log.exists():
            raise core.Refusal('First run a suite with logging enabled for this checkout.')
        from .artifact_transfer import signature
        from .suite_logs import preserve
        prior = signature(log.lstat()) if log.exists() else None
        env = {k:v for k,v in os.environ.items() if not k.startswith(('GIT_', 'SSH_', 'MERVLAN_'))}
        env['MERVLAN_TEST_LOG'] = str(log)
        command = ['sh', RUNNER, *args]
        opts = review['options']
        total = sum(r['kind']=='Ubuntu' for r in current['rows']) if opts['mode']=='all' and not opts['groups'] else 0
        tracker = Tracker(total,opts['workers'])
        started = time.monotonic()
        child = subprocess.Popen(command, cwd=root, stdin=subprocess.DEVNULL, env=env,
                                 stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            while child.poll() is None:
                elapsed = time.monotonic()-started
                if elapsed >= TIMEOUT:
                    break
                if progress:
                    progress('suite:'+json.dumps(tracker.read(output.fileno(),elapsed)))
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
            code = child.returncode
        finally:
            if child.poll() is None:
                try:
                    # Give run_queue.py time to terminate its separate worker groups.
                    os.killpg(child.pid, signal.SIGTERM)
                    child.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()
        size = os.fstat(output.fileno()).st_size
        text = os.pread(output.fileno(), LIMIT, max(0,size-LIMIT)).decode('utf8','replace')
        if size > LIMIT:
            text = '[Last 256 KiB]\n' + text
        status = 'Timed out' if code is None else 'Passed' if code == 0 else 'Failed'
        if not code and '--rerun' in args and 'nothing to rerun.' in text:
            status = 'Skipped'
        retained = {}
        if not opts['nolog']:
            try:
                retained['logs'] = preserve(folder,output,log,prior)
            except (OSError,core.Refusal) as exc:
                retained['log_error'] = str(exc)
                text += '\nFull suite log retention failed: '+str(exc)
        return dict(status=status, code=code, **retained, metrics=tracker.read(output.fileno(),time.monotonic()-started,True), output=' '.join(command)+'\n'+text)
