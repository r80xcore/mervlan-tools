"""Private evidence inventory and adapter for the fixed Ubuntu collector."""
import json
import math
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import stat
import subprocess
import tempfile
import time

from . import core, router_transport as transport

COLLECTION_SECONDS = 240
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')
RUN = re.compile(r'capture-[A-Za-z0-9_-]{8}')


def selected(settings, roles):
    if roles == ['all']:
        roles = list(settings['hosts'])
    if (not isinstance(roles, list) or not 1 <= len(roles) <= 11
            or any(not isinstance(role, str) or role not in settings['hosts'] for role in roles)
            or len(set(roles)) != len(roles)):
        raise core.Refusal('Select configured router roles explicitly, or select all.')
    return roles


def evidence_directory(config, repo, create=False):
    data = core.path(config['data']) if config['data'] else core.default_data()
    folder = data / 'router-evidence'
    # Evidence is deliberately separate from both toolkit and production source.
    for source in (repo, core.TOOLS):
        if source is not None and (folder.is_relative_to(source) or folder.resolve().is_relative_to(source)):
            raise core.Refusal('Choose an evidence data directory outside the source checkout and toolkit.')
    if folder.is_symlink():
        raise core.Refusal('Evidence directory must not be a symlink.')
    if create:
        core.private_dir(data)
        core.private_dir(folder)
    return folder


def _private_directory(path):
    s = path.lstat()
    return stat.S_ISDIR(s.st_mode) and s.st_uid == os.getuid() and not s.st_mode & 0o077


def _capture_summary(path, limit=65536):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as stream:
        props = os.fstat(stream.fileno())
        if not stat.S_ISREG(props.st_mode) or props.st_uid != os.getuid() or props.st_mode & 0o077:
            raise ValueError('Unsafe evidence manifest.')
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Evidence manifest too large.')
    result = json.loads(data)
    if not isinstance(result, dict):
        raise ValueError('Invalid evidence manifest.')
    return result


def inventory(config, repo=None):
    folder = evidence_directory(config, repo)
    try:
        if not _private_directory(folder):
            raise core.Refusal('Expected a private evidence directory.')
    except FileNotFoundError:
        return {'entries': []}
    entries = []
    for path in sorted(folder.iterdir(), key=lambda p: p.lstat().st_mtime_ns, reverse=True):
        if not RUN.fullmatch(path.name) or not _private_directory(path):
            continue
        try:
            row = _capture_summary(path / 'summary.json')
            details = {field: row[field] for field in ('status', 'mode', 'name') if isinstance(row.get(field), str)}
        except (OSError, ValueError):
            details = {'status': 'unknown'}
        entries.append({'path': str(path), **details})
        if len(entries) == 200:
            break
    return {'entries': entries}


def _collector(argv, folder, progress, deadline, temporary):
    # Captures have their own process group. On host deadline or a broken
    # progress stream, stop the shell and all of its SSH/SCP children.
    duration = max(1, math.ceil(deadline - time.monotonic()))
    timeout = [transport.executable('timeout'), '--foreground', '-k', '2', str(duration)]
    with tempfile.TemporaryFile() as errors:
        with subprocess.Popen([*timeout, *argv], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=errors, start_new_session=True,
                              env={**os.environ, 'LC_ALL': 'C', 'TMPDIR': temporary}, umask=0o077) as proc:
            try:
                buffer = b''
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout, selectors.EVENT_READ)
                    while selector.get_map():
                        available = deadline - time.monotonic()
                        if available <= 0 or not selector.select(available):
                            raise TimeoutError
                        data = os.read(proc.stdout.fileno(), 4096)
                        if not data:
                            break
                        buffer += data
                        while b'\n' in buffer:
                            line, buffer = buffer.split(b'\n', 1)
                            if progress and line.startswith((b'[MAIN]', b'[NODE', b'[WARN]')):
                                progress(line.decode('utf-8', 'replace')[:512])
                        if len(buffer) > 4096:
                            raise ValueError('Unexpected collector progress output.')
                rc = proc.wait(timeout=max(0.01, deadline - time.monotonic()))
            except (TimeoutError, subprocess.TimeoutExpired):
                rc = 124
            except ValueError as exc:
                errors.write((str(exc) + '\n').encode('utf-8', 'replace'))
                rc = 1
            finally:
                # Always kill the process group in case descendants outlive the leader.
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    pass
        errors.seek(0)
        fd = os.open(folder / 'collector.log', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as log:
            log.write(errors.read(65536))
    return rc


def collect(config, settings, roles, mode, name, acknowledged, repo=None, progress=None):
    if acknowledged is not True:
        raise core.Refusal('Review and acknowledge storage of private router evidence before collecting.')
    if mode == 'baseline' and name == '':
        name = 'baseline'
    elif mode != 'evidence' or not isinstance(name, str) or not NAME.fullmatch(name):
        raise core.Refusal('Choose baseline without a name, or evidence with a safe 1–64 character name.')
    roles = selected(settings, roles)
    targets = [transport.endpoint(settings, role) for role in roles]
    pins = [transport.read_pin(target) for target in targets]
    if any(pin is None for pin in pins):
        raise core.Refusal('Every selected router needs its independently verified host pin before collection.')
    root = evidence_directory(config, repo, create=True)
    capture = Path(tempfile.mkdtemp(prefix='capture-', dir=root))
    collector = core.TOOLS / 'collection_agent' / 'collection_agent.sh'
    rows = []
    deadline = time.monotonic() + COLLECTION_SECONDS
    with tempfile.TemporaryDirectory(prefix='mervlan-router-capture-') as tmp:
        for target, pin in zip(targets, pins):
            role = target['role']
            row = {'role': role, 'state': 'timeout', 'fingerprint': pin['fingerprint']}
            rows.append(row)
            if time.monotonic() >= deadline:
                continue
            if progress:
                progress(f'[{role}] Checking pinned identity and read-only capabilities.')
            check = transport.probe(settings, role, expected_pin=pin)
            row['state'] = check['state']
            if check['state'] != 'authenticated':
                continue
            known = Path(tmp) / role
            transport.write_known(known, pin)
            folder = capture / role
            folder.mkdir(mode=0o700)
            capabilities = set(check['capabilities'])
            scp = (shutil.which('scp') or '') if 'scp' in capabilities else ''
            args = [transport.executable('bash'), str(collector), '--host-adapter', mode, name,
                    str(folder), role, target['host'], settings['user'], str(target['port']),
                    transport.executable('ssh'), scp, 'yes' if scp else 'no',
                    'yes' if 'tar' in capabilities else 'no', *transport.ssh_options(settings, pin, known)]
            code = _collector(args, folder, progress, deadline, tmp)
            row.update(state='complete' if code == 0 else 'partial', exit_code=code,
                       manifest=str(folder / 'manifest.json'), path=str(folder))
            try:
                report = _capture_summary(folder / 'manifest.json')
                row['error_count'] = len(report['collection_errors'])
                hashes = folder / 'manifest.sha256.txt'
                if not hashes.is_file():
                    raise ValueError('Missing capture hash manifest.')
                row['hash_manifest'] = str(hashes)
                if row['error_count'] or report['successful_routers'] != [role]:
                    row['state'] = 'partial'
            except (OSError, ValueError, KeyError, TypeError):
                row.pop('manifest')
                row['state'] = 'partial'
    status = ('PASS' if all(row['state'] == 'complete' for row in rows) else
              'PARTIAL' if any('path' in row for row in rows) else 'FAILED')
    result = {'status': status, 'path': str(capture), 'mode': mode, 'name': name, 'devices': rows,
              'captured_at': int(time.time())}
    fd = os.open(capture / 'summary.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump(result, stream)
    # Raw paths and matching lines stay private. Return only counts to collection clients.
    try:
        from .artifact_transfer import pack
        from .evidence_view import members
        from .evidence_report import analyse
        from .deployment import write_new
        with tempfile.TemporaryFile() as raw:
            folder = os.open(capture, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                pack(folder, raw)
            finally:
                os.close(folder)
            raw.seek(0)
            reports = analyse(members(raw))
        write_new(capture/'findings.json', json.dumps(reports, indent=2).encode())
        result['findings'] = {key:r['counts'] for key,r in reports.items()}
    except Exception as exc:
        result['analysis_error'] = 'Analysis unavailable: ' + type(exc).__name__
    return result


def reboot_plan(case):
    choices = {'matrix', 'both', 'MAIN', 'NODE1', *(f'RUN{i:02}' for i in range(1, 12))}
    if not isinstance(case, str) or case not in choices:
        raise core.Refusal('Choose an explicit qualification case.')
    script = core.TOOLS / 'collection_agent' / 'reboot_qualification.sh'
    result = subprocess.run([transport.executable('bash'), str(script), '--dry-run', case],
                            capture_output=True, text=True, timeout=5, check=True)
    steps = []
    for line in result.stdout.splitlines():
        name, first, second, delay = line.split('|')
        steps.append({'case': name, 'first': first, 'second': second or None, 'delay_seconds': int(delay)})
    return {'dry_run': True, 'live_execution_available': False, 'settlement_seconds': 600, 'steps': steps}
