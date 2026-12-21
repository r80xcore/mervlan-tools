"""Operational-host router trust and fixed read-only capability probe."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import shlex
import stat
import subprocess
import tempfile

from . import core
from .remote_client import HOST_TYPES, host_name, key_record, local_path, validate_pin

PROBE = """printf 'mervlan-router-probe-v1\n'
for tool in scp find tar md5sum openssl ip bridge; do
    if type "$tool" >/dev/null 2>&1; then printf '%s\n' "$tool"; fi
done
"""
PROBE_TOOLS = frozenset(('scp', 'find', 'tar', 'md5sum', 'openssl', 'ip', 'bridge'))


def effective(config, repo=None, profile=None):
    if repo or config['repo'] or os.environ.get('MERVLAN_PROJECT_ROOT') or core.discover_repo():
        repo = core.resolve_repo(config, repo)
    path, _ = core.resolve_profile(config, repo, profile)
    return core.read_profile(path, config['key'])


def endpoint(settings, role):
    if not isinstance(role, str) or role not in settings['hosts']:
        raise core.Refusal('Choose an explicitly configured router role.')
    return {'role': role, 'host': host_name(settings['hosts'][role]), 'port': settings['port']}


def executable(name):
    result = shutil.which(name)
    if not result:
        raise core.Refusal('Required Ubuntu host tool is unavailable: ' + name)
    return result


def pins_directory():
    return core.config_path().parent / 'router-trust'


def pin_path(target):
    identifier = hashlib.sha256(json.dumps(target, sort_keys=True).encode('ascii')).hexdigest()
    return pins_directory() / (identifier + '.json')


def read_pin(target):
    path = pin_path(target)
    try:
        if path.parent.is_symlink():
            raise core.Refusal('Router trust directory must be a real private directory.')
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, 'rb') as stream:
        s = os.fstat(stream.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
            raise core.Refusal('Unsafe router trust record.')
        raw = stream.read(32769)
    if len(raw) > 32768:
        raise core.Refusal('Router trust record exceeds size limit.')
    try:
        record = json.loads(raw)
        if set(record) != {'endpoint', 'pin'} or record['endpoint'] != target or record['pin'] is None:
            raise ValueError('invalid endpoint/pin')
        return validate_pin(record['pin'])
    except (TypeError, ValueError, UnicodeError) as exc:
        raise core.Refusal('Invalid router trust record.') from exc


def bounded(argv, input_data=b'', seconds=20, output_limit=65536):
    # Limit writes in the child, including diagnostics, without reading an
    # attacker-controlled stream into an unbounded Python buffer.
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        result = subprocess.run([executable('prlimit'), f'--fsize={output_limit}:{output_limit}', '--', *argv],
                                input=input_data, stdout=output, stderr=errors,
                                timeout=seconds, env={**os.environ, 'LC_ALL': 'C'})
        output.seek(0)
        errors.seek(0)
        data, diagnostic = output.read(), errors.read()
    if len(data) >= output_limit or len(diagnostic) >= output_limit:
        raise core.Refusal('Router response exceeds the probe output limit.')
    return result.returncode, data, diagnostic


DROPBEAR_FINGERPRINT_COMMAND = (
    "for key in /etc/dropbear/dropbear_*_host_key /jffs/.ssh/dropbear_*_host_key; do "
    '[ -f "$key" ] && dropbearkey -y -f "$key" | grep "^Fingerprint:"; done'
)


def known_hosts_pins(target):
    host = target['host']
    if target['port'] != 22:
        host = f"[{host}]:{target['port']}"
    try:
        # A local user-maintained trust file is optional. Refuse sources another
        # account can alter and give ssh-keygen a bounded private snapshot.
        folder = Path.home() / '.ssh'
        parent = folder.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o022:
            return []
        filename = folder / 'known_hosts'
        fd = os.open(filename, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o022 or info.st_size > 1024 * 1024):
                return []
            contents = stream.read(1024 * 1024 + 1)
        if len(contents) > 1024 * 1024:
            return []
        with tempfile.TemporaryDirectory(prefix='mervlan-known-hosts-') as tmp:
            snapshot = Path(tmp) / 'known_hosts'
            snapshot.write_bytes(contents)
            code, data, _ = bounded([executable('ssh-keygen'), '-F', host, '-f', str(snapshot)])
        if code != 0:
            return []
        pins, revoked = {}, set()
        for line in data.decode('ascii').splitlines():
            if line.startswith('#'):
                continue
            fields = line.split()
            marker = fields.pop(0) if fields and fields[0].startswith('@') else ''
            if len(fields) < 3 or fields[1] not in HOST_TYPES:
                continue
            pin = key_record(fields[1], fields[2], HOST_TYPES)
            fingerprint = pin['fingerprint']
            if marker == '@revoked':
                revoked.add(fingerprint)
            elif not marker and (host.lower() in fields[0].lower().split(',') or fields[0].startswith('|1|')):
                pins[fingerprint] = pin
        return [pin for fingerprint, pin in pins.items() if fingerprint not in revoked]
    except (OSError, UnicodeError, subprocess.TimeoutExpired, core.Refusal):
        return []


def endpoint_lookup_command(target):
    token = target['host'] if target['port'] == 22 else f"[{target['host']}]:{target['port']}"
    return ('ssh-keygen -F ' + shlex.quote(token)
            + ' -f "$HOME/.ssh/known_hosts" | ssh-keygen -lf -')

def discover(settings, role):
    target = endpoint(settings, role)
    saved = read_pin(target)
    try:
        _, output, _ = bounded([executable('ssh-keyscan'), '-T', '5', '-p', str(target['port']),
                                '-t', 'ed25519,ecdsa,rsa', target['host']], seconds=12)
    except subprocess.TimeoutExpired:
        output = b''
    candidates = {}
    for line in output.decode('ascii').splitlines():
        if line.startswith('#'):
            continue
        parts = line.split()
        if len(parts) != 3:
            raise core.Refusal('Unexpected router candidate response.')
        pin = key_record(parts[1], parts[2], HOST_TYPES)
        candidates[pin['fingerprint']] = pin
    if not candidates:
        state = 'no-response'
    elif saved is None:
        state = 'unverified'
    elif saved['fingerprint'] in candidates:
        state = 'candidate-matches-pin'
    else:
        state = 'pin-not-observed'
    return {'endpoint': target, 'state': state, 'saved': saved, 'candidates': list(candidates.values()),
            'known_hosts_lookup': endpoint_lookup_command(target),
            'console_fingerprint': DROPBEAR_FINGERPRINT_COMMAND}


def enroll(settings, role, reviewed_endpoint, fingerprint, *, existing_only=False):
    target = endpoint(settings, role)
    if (not isinstance(reviewed_endpoint, dict) or type(reviewed_endpoint.get('port')) is not int
            or target != reviewed_endpoint):
        raise core.Refusal('Router endpoint changed since review.')
    if read_pin(target) is not None:
        raise core.Refusal('An existing router pin cannot be replaced by enrollment.')
    pins = [pin for pin in known_hosts_pins(target) if pin['fingerprint'] == fingerprint] if existing_only else []
    if not pins and not existing_only:
        result = discover(settings, role)
        pins = [pin for pin in result['candidates'] if pin['fingerprint'] == fingerprint]
    if len(pins) != 1 and existing_only:
        raise core.Refusal('The reviewed Ubuntu known_hosts entry changed or is unavailable.')
    if len(pins) != 1:
        raise core.Refusal('Independently verified fingerprint was not observed on the reviewed endpoint.')
    path = pin_path(target)
    core.private_dir(path.parent.parent)
    if path.parent.is_symlink():
        raise core.Refusal('Router trust directory must be a real private directory.')
    core.private_dir(path.parent)
    fd, name = tempfile.mkstemp(prefix='.new-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='ascii') as stream:
            json.dump({'endpoint': target, 'pin': pins[0]}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(name, path)
        except FileExistsError as exc:
            raise core.Refusal('A router pin already exists; no replacement was made.') from exc
    finally:
        os.unlink(name)
    return {'endpoint': target, 'saved': pins[0]}


def ssh_options(settings, pin, known):
    key = str(local_path(settings['key_path']))
    public_type = HOST_TYPES[pin['type']]
    return ['-F', 'none', '-i', key,
            '-o', 'IdentitiesOnly=yes', '-o', 'IdentityAgent=none', '-o', 'CertificateFile=none',
            '-o', 'CanonicalizeHostname=no', '-o', 'BatchMode=yes',
            '-o', 'PasswordAuthentication=no', '-o', 'KbdInteractiveAuthentication=no',
            '-o', 'PreferredAuthentications=publickey', '-o', 'ForwardAgent=no',
            '-o', 'ForwardX11=no', '-o', 'ClearAllForwardings=yes', '-o', 'ProxyCommand=none',
            '-o', 'ControlMaster=no', '-o', 'UpdateHostKeys=no', '-o', 'VerifyHostKeyDNS=no',
            '-o', 'GlobalKnownHostsFile=none', '-o', 'HostKeyAlias=mervlan-router',
            '-o', 'UserKnownHostsFile="' + str(local_path(str(known))) + '"',
            '-o', 'StrictHostKeyChecking=yes', '-o', 'HostKeyAlgorithms=' + public_type,
            '-o', 'ConnectTimeout=6', '-o', 'ConnectionAttempts=1',
            '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2']


def write_known(path, pin):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w', encoding='ascii') as stream:
        stream.write('mervlan-router ' + pin['type'] + ' ' + pin['key'] + '\n')


def probe(settings, role, expected_pin=None):
    target = endpoint(settings, role)
    pin = read_pin(target)
    if expected_pin is not None and pin != expected_pin:
        return {"endpoint": target, "state": "trust-changed", "capabilities": []}
    if pin is None:
        return {'endpoint': target, 'state': 'untrusted', 'capabilities': []}
    with tempfile.TemporaryDirectory(prefix='mervlan-router-trust-') as tmp:
        known = Path(tmp) / 'known_hosts'
        write_known(known, pin)
        argv = [executable('ssh'), *ssh_options(settings, pin, known),
                '-T', '-p', str(target['port']), '-l', settings['user'], target['host'], 'sh', '-s']
        try:
            rc, output, error = bounded(argv, PROBE.encode('ascii'))
        except subprocess.TimeoutExpired:
            return {'endpoint': target, 'state': 'timeout', 'capabilities': [], 'fingerprint': pin['fingerprint']}
    lines = output.decode('ascii', errors='replace').splitlines()
    capabilities = []
    if rc == 0 and lines and lines[0] == 'mervlan-router-probe-v1' and set(lines[1:]) <= PROBE_TOOLS:
        state = 'authenticated'
        capabilities = sorted(set(lines[1:]))
    elif b'REMOTE HOST IDENTIFICATION HAS CHANGED' in error:
        state = 'key-mismatch'
    elif b'Permission denied (publickey' in error:
        state = 'authentication-failed'
    elif any(reason in error for reason in (b'Connection refused', b'Connection timed out', b'No route to host')):
        state = 'unreachable'
    elif b'no matching' in error:
        state = 'algorithm-unavailable'
    else:
        state = 'unknown'
    return {'endpoint': target, 'state': state, 'capabilities': capabilities, 'fingerprint': pin['fingerprint']}
