"""Qt-free SSH client for trusted Ubuntu development hosts (Ubuntu/Windows).

No SSH shell API. One fixed protocol entry point, one outstanding request.
Client connection identities and trust are independent of router credentials.
"""
import base64
import hashlib
import ipaddress
import json
import os
import posixpath
import queue
import re
from . import app_log
import shlex
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

from . import core
from .remote_session import (PROTOCOL, MAX_REQUEST, MAX_RESPONSE, READ_OPERATIONS,
                             unique_object, invalid_constant, ProtocolError, CONFIG_WRITE_OPERATIONS, MUTATIONS,
                             DEPLOYMENT_READ, DEPLOYMENT_WRITE, ARTIFACT_READ, LIVE_OPERATIONS, ROUTER_READ, ROUTER_WRITE,
                             ROUTER_BACKUP_READ, ROUTER_BACKUP_WRITE,
                             DIAGNOSTIC_OPERATIONS, ONBOARDING_OPERATIONS)


class ClientError(Exception):
    pass


class OutcomeUnknown(ClientError):
    pass


class RemoteError(ClientError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


HOST_TYPES = {'ssh-ed25519': 'ssh-ed25519', 'ssh-rsa': 'rsa-sha2-512,rsa-sha2-256',
              **{f'ecdsa-sha2-nistp{n}': f'ecdsa-sha2-nistp{n}' for n in (256, 384, 521)}}
USER_TYPES = set(HOST_TYPES) | {'sk-ssh-ed25519@openssh.com', 'sk-ecdsa-sha2-nistp256@openssh.com'}
PROFILE_FIELDS = {'name', 'host', 'port', 'user', 'key_path', 'tools_path', 'connect_timeout',
                  'request_timeout', 'allow_archive_create', 'pin'}
CLIENT_OPS = set(READ_OPERATIONS) | {'logging.read','logging.set','router.restart-group', 'tests.restart', 'tests.list', 'tests.run', 'tests.suite', 'workspace.discover', 'archive.create', 'router.identity-guide', 'router.collect', 'docs.preview'} | set(
    CONFIG_WRITE_OPERATIONS + DIAGNOSTIC_OPERATIONS + ONBOARDING_OPERATIONS
    + DEPLOYMENT_READ + DEPLOYMENT_WRITE + ARTIFACT_READ + LIVE_OPERATIONS
    + ROUTER_READ + ROUTER_WRITE + ROUTER_BACKUP_READ + ROUTER_BACKUP_WRITE)


def refuse(message):
    raise core.Refusal(message)


def clean_text(value, label, limit=4096):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
        refuse('Invalid ' + label + '.')
    return value


def profile_name(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', value):
        refuse('Connection name: use 1–64 letters, digits, underscores or hyphens.')
    # Case-insensitive on both client platforms; no Windows reserved filenames.
    value = value.lower()
    if value in {'con', 'prn', 'aux', 'nul'} or re.fullmatch(r'(?:com|lpt)[1-9]', value):
        refuse('Reserved connection name.')
    return value


def host_name(value):
    value = clean_text(value, 'host', 253)
    if '%' in value: refuse('Scoped IPv6 addresses are not supported in this checkpoint.')
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        pass
    if not all(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label)
               for label in value.rstrip('.').split('.')) or value.endswith('..'):
        refuse('Use a valid hostname, IPv4 or IPv6 address (no URI or SSH options).')
    return value.lower()


def local_path(value):
    value = clean_text(value, 'client-local path')
    p = Path(value).expanduser().absolute()
    # OpenSSH expands tokens/environment in some paths. Refuse ambiguous paths.
    if any(c in str(p) for c in ('%', '$', '"')) or (os.name != 'nt' and '\\' in str(p)):
        refuse('SSH paths containing %, $, double quotes, or literal POSIX backslashes are not supported.')
    return p


def key_record(kind, encoded, allowed):
    if not isinstance(kind, str) or kind not in allowed or not isinstance(encoded, str) or len(encoded) > 16000:
        refuse('Unsupported OpenSSH public key type or size.')
    try:
        raw = base64.b64decode(encoded + '=' * (-len(encoded) % 4), validate=True)
        n = int.from_bytes(raw[:4], 'big')
        if len(raw) <= 4+n or raw[4:4+n] != kind.encode('ascii'):
            raise ValueError('Key type mismatch')
    except (ValueError, UnicodeError) as exc:
        raise core.Refusal('Invalid OpenSSH public key encoding.') from exc
    canonical = base64.b64encode(raw).decode('ascii')
    fingerprint = 'SHA256:' + base64.b64encode(hashlib.sha256(raw).digest()).decode('ascii').rstrip('=')
    return {'type': kind, 'key': canonical, 'fingerprint': fingerprint}


def validate_pin(pin):
    if pin is None: return None
    if not isinstance(pin, dict) or set(pin) != {'type', 'key', 'fingerprint'}:
        refuse('Invalid saved host identity.')
    actual = key_record(pin['type'], pin['key'], HOST_TYPES)
    if actual != pin: refuse('Saved host fingerprint does not match its public key.')
    return actual


def validate_profile(p):
    if not isinstance(p, dict) or set(p) - {'allow_config_write', 'allow_router_collect', 'allow_deployment_write', 'allow_artifact_download', 'allow_live_replacement', 'allow_router_actions', 'allow_router_backups', 'allow_tests', 'allow_test_restarts', 'allow_device_restarts'} != PROFILE_FIELDS:
        refuse('Invalid connection profile fields.')
    result = dict(p)
    for option in ('allow_config_write', 'allow_router_collect', 'allow_deployment_write', 'allow_artifact_download', 'allow_live_replacement', 'allow_router_actions', 'allow_router_backups', 'allow_tests', 'allow_test_restarts', 'allow_device_restarts'):
        if type(result.get(option, False)) is not bool:
            refuse('Invalid connection permission setting: ' + option)
        if not result.get(option):
            result.pop(option, None)
    result['name'] = profile_name(p['name'])
    result['host'] = host_name(p['host'])
    if not isinstance(p['user'], str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]{0,63}', p['user']):
        refuse('Invalid Ubuntu SSH account name.')
    for key, lo, hi in [('port', 1, 65535), ('connect_timeout', 1, 120), ('request_timeout', 1, 86400)]:
        if type(p[key]) is not int or not lo <= p[key] <= hi:
            refuse('Invalid ' + key + '.')
    if type(p['allow_archive_create']) is not bool: refuse('Invalid archive creation setting.')
    result['key_path'] = str(local_path(p['key_path']))
    remote = clean_text(p['tools_path'], 'Ubuntu toolkit path')
    if not remote.startswith('/') or remote.startswith('//'):
        refuse('Enter an absolute Ubuntu toolkit directory, not a Windows or relative path.')
    result['tools_path'] = posixpath.normpath(remote)
    result['pin'] = validate_pin(p['pin'])
    return result


def client_root():
    if os.name == 'nt':
        base = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData/Local')
    else:
        base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return local_path(str(base / 'mervlan-tools' / 'client'))


def private_directory(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or path.is_symlink(): refuse('Choose a real private directory.')
    if os.name != 'nt' and (st.st_uid != os.getuid() or st.st_mode & 0o077):
        refuse(f'Client directory must be owned by you and mode 0700: {path}')
    # Windows inherits the ACL of the selected per-user directory. Native ACL
    # qualification is deferred; do not claim POSIX chmod establishes an ACL.
    return path


def private_file(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or path.is_symlink(): refuse('Expected a regular client file.')
    if os.name != 'nt' and (st.st_uid != os.getuid() or st.st_mode & 0o077):
        refuse(f'Client file must be owned by you and mode 0600: {path}')
    return path


class ConnectionStore:
    """One validated JSON file per client-local connection; atomic replacement."""
    def __init__(self, root=None):
        self.root = private_directory(local_path(str(root)) if root is not None else client_root())

    def filename(self, name):
        return self.root / (profile_name(name) + '.json')

    def load(self, name):
        p = self.filename(name)
        if not os.path.lexists(p): refuse('Connection does not exist: ' + profile_name(name))
        with private_file(p).open('rb') as f: raw = f.read(65537)
        if len(raw) > 65536: refuse('Connection profile is too large.')
        try: data = json.loads(raw, object_pairs_hook=unique_object, parse_constant=invalid_constant)
        except (ValueError, UnicodeError, ProtocolError, RecursionError) as exc:
            raise core.Refusal('Invalid connection JSON.') from exc
        if not isinstance(data, dict) or set(data) != {'schema', 'profile'} or type(data['schema']) is not int or data['schema'] != 1:
            refuse('Unsupported client profile schema.')
        profile = validate_profile(data['profile'])
        if profile['name'] != profile_name(name): refuse('Profile name does not match its filename.')
        return profile

    def list(self):
        return [self.load(p.stem) for p in sorted(self.root.glob('*.json'))]

    def _write(self, p, expected=None):
        p = validate_profile(p); target = self.filename(p['name'])
        if expected is not None:
            if self.load(p['name']) != expected: refuse('Connection changed; review again.')
        elif os.path.lexists(target): refuse('Connection already exists; edit explicitly.')
        fd, tmp = tempfile.mkstemp(prefix='.profile-', dir=self.root)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump({'schema': 1, 'profile': p}, f, ensure_ascii=True, indent=2)
                f.write('\n'); f.flush(); os.fsync(f.fileno())
            if expected is None:
                os.link(tmp, target)  # refuse an unexpected existing name
            else:
                if self.load(p['name']) != expected: refuse('Connection changed; review again.')
                os.replace(tmp, target)
        finally:
            if os.path.lexists(tmp): os.unlink(tmp)
        return p

    def save(self, profile, edit=False):
        p = validate_profile(profile)
        if p['pin'] is not None: refuse('Enroll host identities separately.')
        if not edit: return self._write(p)
        old = self.load(p['name'])
        if old['pin'] is not None and (old['host'], old['port']) != (p['host'], p['port']):
            refuse('Endpoint changed: explicitly clear the old trust or create a new connection.')
        p['pin'] = old['pin']
        return self._write(p, old)

    def remove(self, name, expected):
        """Remove only the reviewed client profile, never a key or host entry."""
        if self.load(name) != expected: refuse('Connection changed; review again.')
        self.filename(name).unlink()

    def enroll(self, name, verified_fingerprint):
        old = self.load(name)
        if old['pin'] is not None: refuse('Host already pinned; changed keys are never replaced automatically.')
        if not isinstance(verified_fingerprint, str) or not re.fullmatch(r'SHA256:[A-Za-z0-9+/]{43}', verified_fingerprint):
            refuse('Enter the independently verified SHA256 host fingerprint.')
        candidates = scan_host(old)
        matches = [p for p in candidates if p['fingerprint'] == verified_fingerprint]
        if len(matches) != 1: refuse('Verified fingerprint not offered by this endpoint; trust unchanged.')
        return self._write({**old, 'pin': matches[0]}, old)

    def clear_trust(self, name, expected_fingerprint):
        old = self.load(name)
        if old['pin'] is None or old['pin']['fingerprint'] != expected_fingerprint:
            refuse('Current pinned fingerprint does not match; trust unchanged.')
        return self._write({**old, 'pin': None}, old)


# Runtime preference is client-local, not part of a server profile. It does not
# affect Ubuntu's operational-host SSH tools or modify Windows PATH.
RUNTIME_TOOLS = ('ssh', 'ssh-keyscan', 'ssh-keygen')


def runtime_directory(directory):
    path = local_path(str(directory)).resolve(strict=True)
    if not path.is_dir(): refuse('Choose the trusted OpenSSH directory.')
    for name in RUNTIME_TOOLS:
        candidate = path / (name + '.exe')
        if not candidate.is_file() or candidate.is_symlink():
            refuse('Incomplete OpenSSH runtime; missing regular file: ' + str(candidate))
    return path


def runtime_preference(root=None):
    root = client_root() if root is None else Path(root)
    pref = root / 'openssh-runtime.txt'
    if not os.path.lexists(pref): return None
    with private_file(pref).open('rb') as f: raw = f.read(16385)
    if len(raw) > 16384: refuse('OpenSSH runtime preference is too large.')
    return runtime_directory(raw.decode('utf-8').strip())


def set_runtime(directory, root=None):
    root = private_directory(client_root() if root is None else Path(root))
    pref = root / 'openssh-runtime.txt'
    if directory is None:
        if os.path.lexists(pref): private_file(pref).unlink()
        return None
    path = runtime_directory(directory)
    if os.path.lexists(pref): private_file(pref)
    fd, tmp = tempfile.mkstemp(prefix='.runtime-', dir=root)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(str(path) + '\n'); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, pref)
    finally:
        if os.path.lexists(tmp): os.unlink(tmp)
    return path


def tool(name, root=None):
    if name not in RUNTIME_TOOLS: refuse('Unsupported OpenSSH utility.')
    if os.name == 'nt':
        # Never silently fall back from an explicitly selected, incomplete suite.
        selected = runtime_preference(root)
        if selected is not None: return str(selected / (name + '.exe'))
        root = os.environ.get('SystemRoot')
        if root:
            for system_dir in ('System32', 'Sysnative'):
                candidate = Path(root) / system_dir / 'OpenSSH'
                if all((candidate / (n + '.exe')).is_file() for n in RUNTIME_TOOLS):
                    return str(candidate / (name + '.exe'))
        refuse('No complete Windows OpenSSH Client found. Choose a trusted portable runtime in the connection editor or enable Windows OpenSSH Client.')
    result = shutil.which(name)
    if not result: refuse('OpenSSH ' + name + ' is not installed or on PATH.')
    return result


def safe_diagnostics(value):
    if isinstance(value, bytes): value = value.decode('utf-8', 'replace')
    return ''.join(c if c in '\n\t' or 32 <= ord(c) < 127 else '?' for c in value)[-3000:].strip()


def runtime_info(root=None):
    paths = {name: (tool(name) if root is None else tool(name, root=root)) for name in RUNTIME_TOOLS}
    result = subprocess.run([paths['ssh'], '-V'], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=10, **ssh_process_options())
    version = safe_diagnostics(result.stderr or result.stdout)
    if result.returncode: refuse('OpenSSH version check failed: ' + version)
    return {'version': version, 'paths': paths}


def ssh_process_options():
    # Keep console programs invisible in the graphical Windows client.
    return {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}


def scan_host(profile):
    p = validate_profile(profile)
    # Candidate discovery only: ssh-keyscan by itself does not authenticate a host.
    scanner = tool('ssh-keyscan')
    proc = subprocess.run([scanner, '-T', str(p['connect_timeout']), '-p', str(p['port']),
                           '-t', 'ed25519,ecdsa,rsa', p['host']], stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=p['connect_timeout']+5, **ssh_process_options())
    if len(proc.stdout) > 65536: refuse('Host key response exceeds limit.')
    pins = {}
    for line in proc.stdout.decode('ascii', errors='strict').splitlines():
        if not line or line.startswith('#'): continue
        parts = line.split()
        if len(parts) != 3: refuse('Unexpected ssh-keyscan output.')
        pin = key_record(parts[1], parts[2], HOST_TYPES)
        pins[pin['fingerprint']] = pin
    if not pins:
        diagnostic = safe_diagnostics(proc.stderr)
        message = f'No supported host key received from {p["host"]}:{p["port"]}.\n{scanner} (exit {proc.returncode})'
        if diagnostic: message += '\n' + diagnostic
        if 'unsupported KEX method' in diagnostic:
            message += '\nKnown Windows ssh-keyscan compatibility issue: choose a newer trusted portable OpenSSH runtime. Do not change server security or skip host verification.'
        else: message += '\nCheck the saved address, port and SSH service.'
        refuse(message)
    return list(pins.values())


def suggested_key(name):
    return managed_client_key(name)


def public_identity(destination):
    target = local_path(destination)
    public = target.with_name(target.name + '.pub')
    if not public.is_file() or public.is_symlink(): refuse('Corresponding regular .pub file not found.')
    with public.open('rb') as f: raw = f.read(16385)
    if len(raw) > 16384: refuse('Public key file too large.')
    text = raw.decode('utf-8').strip()
    if '\n' in text or '\r' in text: refuse('Expected exactly one public key.')
    parts = text.split(None, 2)
    if len(parts) < 2: refuse('Invalid public key.')
    pin = key_record(parts[0], parts[1], USER_TYPES)
    # Ignore comments from imported files. Enrollment is a single data-only key.
    key = pin['type'] + ' ' + pin['key']
    return {'public_path': str(public), 'public_key': key, 'fingerprint': pin['fingerprint'],
            'correspondence_verified': False}


def create_identity(destination, acknowledged=False):
    if not acknowledged: refuse('Explicit approval required for a new unencrypted client key.')
    target = local_path(destination)
    if target.name.endswith('.pub'): refuse('Choose the private key name, without .pub.')
    if target.parent == managed_client_directory():
        private_directory(client_root())
    private_directory(target.parent)
    public = target.with_name(target.name + '.pub')
    if os.path.lexists(target) or os.path.lexists(public): refuse('Key pair already exists; neither was overwritten.')
    # Same exclusive publication pattern as the existing Ubuntu router key utility.
    with tempfile.TemporaryDirectory(prefix='.mervlan-client-key-', dir=target.parent) as tmp:
        staged = Path(tmp) / 'identity'
        proc = subprocess.run([tool('ssh-keygen'), '-q', '-t', 'ed25519', '-N', '', '-C', 'MerVLAN host client', '-f', str(staged)],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=30, **ssh_process_options())
        if proc.returncode: refuse('Client ssh-keygen failed; no key published.')
        staged_pub = staged.with_suffix('.pub')
        if os.name != 'nt': staged.chmod(0o600); staged_pub.chmod(0o644)
        expected = public_identity(str(staged))
        derived = subprocess.run([tool('ssh-keygen'), '-y', '-P', '', '-f', str(staged)],
                                 stdin=subprocess.DEVNULL, capture_output=True, timeout=30, **ssh_process_options())
        fields = derived.stdout.decode('ascii').split()
        if derived.returncode or len(fields) < 2 or ' '.join(fields[:2]) != expected['public_key']:
            refuse('Generated key pair correspondence check failed; no key published.')
        os.link(staged, target)
        try: os.link(staged_pub, public)
        except BaseException:
            if target.exists() and os.path.samefile(target, staged): target.unlink()
            raise
    return {'key_path': str(target), **public_identity(str(target)), 'correspondence_verified': True,
            'status': 'client identity created; not enrolled'}


def enrollment_command(destination):
    public = public_identity(destination)
    quoted = shlex.quote(public['public_key'])
    # Run manually as the intended Ubuntu login user; no sudo or sshd changes.
    # The key is public, canonical base64, and never interpreted as shell syntax.
    command = ('( umask 077; set -e; test ! -L "$HOME/.ssh"; mkdir -p "$HOME/.ssh"; '
               'chmod 700 "$HOME/.ssh"; test ! -L "$HOME/.ssh/authorized_keys"; '
               'touch "$HOME/.ssh/authorized_keys"; chmod 600 "$HOME/.ssh/authorized_keys"; '
               'key=' + quoted + '; '
               'if ! grep -Fxq -- "$key" "$HOME/.ssh/authorized_keys"; then '
               'printf "\\n%s\\n" "$key" >> "$HOME/.ssh/authorized_keys"; fi )')
    return {**public, 'command': command, 'instruction': 'Review and paste on your Ubuntu host as the configured SSH user, not root. Verify host identity separately.'}


def inspect_client_identity(destination):
    target = private_file(local_path(destination))
    expected = public_identity(str(target))
    result = subprocess.run([tool('ssh-keygen'), '-y', '-P', '', '-f', str(target)],
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=15,
                            **ssh_process_options())
    parts = result.stdout.decode('ascii').split()
    if result.returncode or ' '.join(parts[:2]) != expected['public_key']:
        refuse('Client public key does not match the private identity, or correspondence could not be verified.')
    return {**expected, 'key_path': str(target), 'correspondence_verified': True}


def managed_client_directory():
    return client_root() / 'identities'


def managed_client_key(name):
    return str(managed_client_directory() / ('mervlan-host-' + profile_name(name)))


def _client_retirement_inputs(store):
    def referenced(target):
        return any(Path(profile['key_path']).resolve() == target for profile in store.list())

    return managed_client_directory(), re.compile(r'mervlan-host-[a-z0-9][a-z0-9_-]{0,63}'), inspect_client_identity, referenced


def review_client_retirement(key, store=None):
    from .identity_retirement import review
    folder, pattern, reader, referenced = _client_retirement_inputs(store if store is not None else ConnectionStore())
    return review(folder, local_path(key), pattern, reader, referenced)


def retire_client_identity(reviewed, store=None):
    from .identity_retirement import retire
    folder, pattern, reader, referenced = _client_retirement_inputs(store if store is not None else ConnectionStore())
    return retire(folder, reviewed, pattern, reader, referenced, private_directory)


def revocation_command(destination):
    public = inspect_client_identity(destination)
    return {**public, 'command': "python3 - " + shlex.quote(public['public_key'])
            + " <<'MERVLAN_AUTHORIZED_KEY_REMOVAL'\n" + REVOCATION_SCRIPT + "MERVLAN_AUTHORIZED_KEY_REMOVAL",
            'instruction': 'Use a trusted Ubuntu console as the intended login user. Verify alternate access first.'}


REVOCATION_SCRIPT = r"""from pathlib import Path
import os, stat, sys, tempfile
folder = Path.home() / '.ssh'
path = folder / 'authorized_keys'
directory = folder.lstat()
if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.getuid() or directory.st_mode & 0o022:
    sys.exit('Refusing an unsafe .ssh directory.')
fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
with os.fdopen(fd, 'rb') as stream:
    before = os.fstat(stream.fileno())
    if not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or before.st_mode & 0o022 or before.st_nlink != 1:
        sys.exit('Refusing an unsafe authorized_keys file.')
    original = stream.read(1024 * 1024 + 1)
if len(original) > 1024 * 1024:
    sys.exit('authorized_keys exceeds the review limit.')
lines = original.splitlines(keepends=True)
matched = [i for i, line in enumerate(lines) if line.rstrip(b'\r\n') == sys.argv[1].encode('ascii')]
if len(matched) != 1:
    sys.exit('Expected one exact enrollment line. Review any options or comments manually.')
del lines[matched[0]]
if not any(line.strip() and not line.lstrip().startswith(b'#') for line in lines):
    sys.exit('Refusing to remove the last authorization line.')
with open('/dev/tty', 'w') as message:
    message.write('Keep this console open. Type REMOVE after verifying alternate access: ')
with open('/dev/tty', 'r') as terminal:
    if terminal.readline().strip() != 'REMOVE':
        sys.exit('Cancelled.')
def write_temp(prefix, data):
    fd, filename = tempfile.mkstemp(prefix=prefix, dir=folder)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return filename
def identity(info):
    return info.st_dev, info.st_ino, info.st_ctime_ns
backup = write_temp('authorized_keys.backup-', original)
candidate = write_temp('.authorized_keys-', b''.join(lines))
try:
    if identity(path.lstat()) != identity(before):
        sys.exit('authorized_keys changed after review. Backup preserved.')
    os.replace(candidate, path)
finally:
    if os.path.lexists(candidate):
        os.unlink(candidate)
print('Exact enrollment line removed. Previous file backed up to', backup)
"""


def ssh_argv(profile, known_hosts):
    p = validate_profile(profile)
    if p['pin'] is None: refuse('Enroll a verified host fingerprint before connecting.')
    private_file(Path(p['key_path']))
    known = local_path(str(known_hosts)).as_posix()
    # -o values are parsed as OpenSSH config syntax, unlike the -i argv item.
    options = ['BatchMode=yes', 'IdentitiesOnly=yes', 'StrictHostKeyChecking=yes',
               'PasswordAuthentication=no', 'KbdInteractiveAuthentication=no', 'PreferredAuthentications=publickey',
               'NumberOfPasswordPrompts=0', 'ForwardAgent=no', 'ForwardX11=no', 'ClearAllForwardings=yes',
               'PermitLocalCommand=no', 'ControlMaster=no', 'UpdateHostKeys=no', 'VerifyHostKeyDNS=no',
               'CheckHostIP=no', 'GlobalKnownHostsFile=none', 'HostKeyAlias=mervlan-pinned-host',
               'UserKnownHostsFile="' + known + '"', 'HostKeyAlgorithms=' + HOST_TYPES[p['pin']['type']],
               'ConnectTimeout=' + str(p['connect_timeout']), 'ServerAliveInterval=15', 'ServerAliveCountMax=3']
    argv = [tool('ssh'), '-F', 'none', '-T', '-p', str(p['port']), '-l', p['user'], '-i', p['key_path']]
    for option in options: argv += ['-o', option]
    command = 'exec /bin/sh ' + shlex.quote(posixpath.join(p['tools_path'], 'tools.sh')) + ' remote-session'
    if p['allow_archive_create']: command += ' --allow-archive-create'
    if p.get('allow_config_write'): command += ' --allow-config-write'
    if p.get('allow_router_collect'): command += ' --allow-router-collect'
    if p.get('allow_live_replacement'): command += ' --allow-live-replacement'
    if p.get('allow_router_actions'): command += ' --allow-router-actions'
    if p.get('allow_device_restarts'): command += ' --allow-device-restarts'
    if p.get('allow_test_restarts'): command += ' --allow-test-restarts'
    if p.get('allow_tests'): command += ' --allow-tests'
    if p.get('allow_router_backups'): command += ' --allow-router-backups'
    if p.get('allow_deployment_write'): command += ' --allow-deployment-write'
    if p.get('allow_artifact_download'): command += ' --allow-artifact-download'
    return argv + [p['host'], command]


class RemoteBackend:
    """One reusable sequential SSH session; no replay, bounded I/O, no Qt.

    Call blocking methods from a worker, not a GUI event loop. Local and remote
    adapter signatures intentionally differ where the remote capability is narrower.
    """
    def __init__(self, profile, root=None):
        self.profile = validate_profile(profile)
        self.root = root
        self.proc = None
        self._tmp = None
        self._stop = threading.Event()
        self._frames = queue.Queue(maxsize=4)
        self._stderr = deque(maxlen=8)
        self._stderr_lock = threading.Lock()
        self._lock = threading.Lock()
        self._threads = []
        self._id = 0
        self.log_context = {}
        self.capabilities = None
        self.state = 'disconnected'

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, kind, value, traceback):
        if kind is None:
            self.close()
        else:
            try: self.close()
            except Exception: pass  # preserve the original operation error

    def _enqueue(self, value):
        while not self._stop.is_set():
            try: self._frames.put(value, timeout=0.1); return
            except queue.Full: pass

    def _read(self):
        try:
            while not self._stop.is_set():
                line = self.proc.stdout.readline(MAX_RESPONSE + 1)
                if not line: break
                if len(line) > MAX_RESPONSE or not line.endswith(b'\n'):
                    self._enqueue(ClientError('Oversized or incomplete server response.')); return
                self._enqueue(line)
            self._enqueue(ClientError('SSH session ended before a terminal result.'))
        except (OSError, ValueError) as exc:
            self._enqueue(ClientError('SSH read failed: ' + str(exc)))

    def _drain(self):
        try:
            while not self._stop.is_set():
                chunk = self.proc.stderr.read1(4096)
                if not chunk: return
                with self._stderr_lock: self._stderr.append(chunk)
        except (OSError, ValueError): pass

    def diagnostics(self):
        with self._stderr_lock: text = b''.join(self._stderr).decode('utf-8', 'replace')
        return ''.join(c if c in '\n\t' or 32 <= ord(c) < 127 else '?' for c in text)[-4096:]

    def _thread(self, target):
        t = threading.Thread(target=target, daemon=True); self._threads.append(t); t.start(); return t

    def connect(self):
        if self.state != 'disconnected' or self._id: refuse('Create a fresh session to connect again.')
        if self.profile['pin'] is None: refuse('Host identity has not been enrolled.')
        self.state = 'connecting'
        try:
            root = private_directory(local_path(str(self.root)) if self.root is not None else client_root())
            self._tmp = tempfile.TemporaryDirectory(prefix='.ssh-session-', dir=root)
            known = Path(self._tmp.name) / 'known_hosts'
            pin = self.profile['pin']
            known.write_text('mervlan-pinned-host ' + pin['type'] + ' ' + pin['key'] + '\n', encoding='ascii')
            if os.name != 'nt': known.chmod(0o600)
            self.proc = subprocess.Popen(ssh_argv(self.profile, known), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, shell=False, **ssh_process_options())
            self._thread(self._read); self._thread(self._drain)
            hello = self._request('hello', {'protocol': PROTOCOL}, timeout=self.profile['connect_timeout']+10)
            self.capabilities = self._validate_hello(hello)
            self.state = 'connected'
            return self.capabilities
        except BaseException as exc:
            if not self._id or self.state=='connecting':
                app_log.emit(1,'ssh.failed',**self.log_context,operation='hello',exc=exc,severity='error')
            self._abort(); raise

    def _validate_hello(self, h):
        if (type(h.get('protocol')) is not int or h['protocol'] != PROTOCOL or h.get('sequential') is not True
                or h.get('router_operations') is not False or type(h.get('archive_create')) is not bool
                or type(h.get('max_request_bytes')) is not int or h['max_request_bytes'] != MAX_REQUEST
                or type(h.get('max_response_bytes')) is not int or h['max_response_bytes'] != MAX_RESPONSE
                or not isinstance(h.get('version'), str) or not isinstance(h.get('operations'), list)
                or any(not isinstance(op, str) for op in h['operations'])):
            raise ClientError('Incompatible server protocol/capability response.')
        ops = set(h['operations'])
        if not set(READ_OPERATIONS) <= ops or ('archive.create' in ops) != h['archive_create']:
            raise ClientError('Inconsistent server capabilities.')
        if 'logging.set' in ops and not self.profile.get('allow_config_write'):
            raise ClientError('Unexpected host logging write permission.')
        if h['archive_create'] and not self.profile['allow_archive_create']:
            raise ClientError('Unexpected write capability in read-only session.')
        if ops.intersection(('tests.run','tests.suite')) and ('tests.list' not in ops or not self.profile.get('allow_tests')):
            raise ClientError('Unexpected test execution capability.')
        if 'router.restart-group' in ops and not self.profile.get('allow_device_restarts'):
            raise ClientError('Unexpected device restart permission.')
        if 'tests.restart' in ops and (not self.profile.get('allow_test_restarts')
                or not {'router.collect','tests.run'} <= ops):
            raise ClientError('Unexpected restart permission.')
        if 'workspace.discover' in ops and 'config.save' not in ops:
            raise ClientError('Workspace discovery requires host configuration permission.')
        offered = ops.intersection(CONFIG_WRITE_OPERATIONS)
        if offered and (offered != set(CONFIG_WRITE_OPERATIONS) or not self.profile.get('allow_config_write')):
            raise ClientError('Unexpected or inconsistent configuration write capabilities.')
        if (ops.intersection(ONBOARDING_OPERATIONS) and not self.profile.get('allow_config_write')
                or 'router.collect' in ops and not self.profile.get('allow_router_collect')):
            raise ClientError('Unexpected router onboarding or evidence write capability.')
        if ((ops.intersection(DEPLOYMENT_WRITE) and not self.profile.get('allow_deployment_write'))
                or (ops.intersection(ARTIFACT_READ) and not self.profile.get('allow_artifact_download'))):
            raise ClientError('Unexpected deployment write or private download capability.')
        if ((ops.intersection(LIVE_OPERATIONS) and not self.profile.get('allow_live_replacement'))
                or (ops.intersection(ROUTER_WRITE) and not self.profile.get('allow_router_actions'))
                or (ops.intersection(ROUTER_BACKUP_WRITE) and not self.profile.get('allow_router_backups'))):
            raise ClientError('Unexpected live replacement, router actions, or router backup capability.')
        return {**h, 'operations': sorted(ops & CLIENT_OPS)}

    def _abort(self):
        self.state = 'failed'
        self._shutdown()

    def _shutdown(self):
        self._stop.set()
        p = self.proc
        if p is not None:
            if p.poll() is None:
                try: p.terminate()
                except (ProcessLookupError, PermissionError, OSError): pass
                try: p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    try: p.kill()
                    except (ProcessLookupError, PermissionError, OSError): pass
                    try: p.wait(timeout=2)
                    except subprocess.TimeoutExpired: pass
            # Process exit should unblock I/O; no GUI-thread wait for unbounded reads.
            for t in self._threads: t.join(timeout=0.3)
            if not any(t.is_alive() for t in self._threads):
                for stream in (p.stdin, p.stdout, p.stderr):
                    if stream is not None:
                        try: stream.close()
                        except OSError: pass
            self.proc = None
        if self._tmp is not None:
            tmp, self._tmp = self._tmp, None
            try: tmp.cleanup()
            except OSError: pass

    def _request(self, op, params, progress=None, timeout=None):
        if not self._lock.acquire(blocking=False): refuse('Another remote operation is active.')
        sent = False
        started = time.monotonic()
        context = dict(self.log_context, request=self._id+1,
                       operation=op if op in CLIENT_OPS or op in ('hello','session.close') else 'unknown')
        app_log.emit(3,'ssh.request',**context)
        try:
            if self.proc is None or self.state not in ('connected', 'connecting'):
                refuse('No connected SSH session.')
            deadline = time.monotonic() + (self.profile['request_timeout'] if timeout is None else timeout)
            self._id += 1
            raw = (json.dumps({'id': self._id, 'op': op, 'params': params}, ensure_ascii=True,
                              allow_nan=False, separators=(',', ':')) + '\n').encode('ascii')
            if len(raw) > MAX_REQUEST or self._id > 2**31-1: refuse('Request exceeds protocol bounds.')
            done = queue.Queue(maxsize=1)
            def write():
                try: self.proc.stdin.write(raw); self.proc.stdin.flush(); done.put(None)
                except (OSError, ValueError, AttributeError) as exc: done.put(exc)
            sent = True  # even a partial write might have reached the server
            writer = self._thread(write)
            try: result = done.get(timeout=max(0, deadline-time.monotonic()))
            except queue.Empty: raise ClientError('Timed out sending remote request.')
            if result is not None: raise ClientError('SSH request write failed.')
            writer.join(timeout=0.1)
            if not writer.is_alive(): self._threads.remove(writer)
            while True:
                if time.monotonic() >= deadline: raise ClientError('Remote response deadline exceeded.')
                try: frame = self._frames.get(timeout=max(0, deadline-time.monotonic()))
                except queue.Empty: raise ClientError('Timed out waiting for remote response.')
                if isinstance(frame, Exception): raise frame
                try:
                    obj = json.loads(frame.decode('utf-8'), object_pairs_hook=unique_object, parse_constant=invalid_constant)
                except (UnicodeError, ValueError, RecursionError, ProtocolError) as exc:
                    raise ClientError('Invalid server JSON frame.') from exc
                if not isinstance(obj, dict) or type(obj.get('id')) is not int or obj['id'] != self._id:
                    raise ClientError('Server response does not match the outstanding request.')
                kind = obj.get('type')
                if kind == 'progress' and set(obj) == {'id','type','message'} and isinstance(obj['message'], str):
                    if progress: progress(obj['message'])
                    continue
                if kind == 'result' and set(obj) == {'id','type','result'} and isinstance(obj['result'], dict):
                    if op=='hello':
                        sid=obj['result'].get('log_session')
                        if isinstance(sid,str) and re.fullmatch('[a-f0-9]{16}',sid):
                            self.log_context={'session':sid}
                            context.update(self.log_context)
                    app_log.emit(2,'ssh.complete',**context,duration_ms=int((time.monotonic()-started)*1000))
                    return obj['result']
                if kind == 'error' and set(obj) == {'id','type','code','message'} and all(isinstance(obj[k], str) for k in ('code','message')):
                    if obj['code'] == 'outcome_unknown': raise OutcomeUnknown(obj['message'])
                    if obj['code'] in ('refused','failed','incompatible','protocol_error'):
                        raise RemoteError(obj['code'], obj['message'])
                raise ClientError('Unexpected server response envelope.')
        except RemoteError as exc:
            app_log.emit(1,'ssh.failed',**context,exc=exc,duration_ms=int((time.monotonic()-started)*1000),
                         severity='warning' if exc.code=='refused' else 'error')
            if exc.code in ('incompatible', 'protocol_error'): self._abort()
            if op in MUTATIONS and exc.code != 'refused':
                self._abort()
                raise OutcomeUnknown('Operation outcome uncertain; reconnect and inspect the server settings or inventory before retrying.') from exc
            raise
        except BaseException as exc:
            app_log.emit(1,'ssh.failed',**context,exc=exc,severity='error',duration_ms=int((time.monotonic()-started)*1000))
            if sent:
                self._abort()
                if op in MUTATIONS and not isinstance(exc, OutcomeUnknown):
                    raise OutcomeUnknown('Operation lost its terminal result; reconnect and inspect the server settings or inventory before retrying.') from exc
            raise
        finally:
            self._lock.release()

    @property
    def busy(self):
        return self._lock.locked()

    def _operation(self, op, params=None, progress=None):
        if self.state != 'connected' or self.capabilities is None or op not in self.capabilities['operations']:
            refuse('Operation unavailable in this session.')
        return self._request(op, params or {}, progress)

    def checkouts(self, roots):
        return self._operation('workspace.discover', {'roots': roots})

    def load_config(self): return self._operation('config.get')
    def workspace(self): return self._operation('workspace.get')
    def list_audits(self): return self._operation('archive.list')
    def router_identity_guide(self): return self._operation('router.identity-guide')
    def save_config(self, configuration):
        return self._operation('config.save', {'configuration': configuration, 'acknowledged': True})
    def list_router_identities(self): return self._operation('router.identity-list')
    def create_router_identity(self):
        return self._operation('router.identity-create', {'acknowledged': True})
    def review_router_retirement(self, key):
        return self._operation('router.retire-review', {'key': key})
    def retire_router_identity(self, review):
        return self._operation('router.retire', {'review': review, 'acknowledged': True})
    def router_targets(self): return self._operation('router.targets')
    def discover_router(self, role): return self._operation('router.discover', {'role': role})
    def probe_router(self, role): return self._operation('router.probe', {'role': role})
    def pin_router(self, role, endpoint, fingerprint):
        return self._operation('router.pin', {'role': role, 'endpoint': endpoint,
                                             'fingerprint': fingerprint, 'acknowledged': True})
    def import_router_pin(self, role, endpoint, fingerprint):
        return self._operation('router.pin-known-host', {'role': role, 'endpoint': endpoint,
                                                        'fingerprint': fingerprint, 'acknowledged': True})
    def list_evidence(self): return self._operation('evidence.list')
    def collect_router(self, roles, mode, name, acknowledged, progress=None):
        return self._operation('router.collect', {'roles': roles, 'mode': mode, 'name': name,
                                                  'acknowledged': acknowledged}, progress)
    def private_profile_location(self): return self._operation('profile.location')
    def inspect_private_profile(self): return self._operation('profile.inspect')
    def create_private_profile(self, destination):
        return self._operation('profile.create', {'destination': destination, 'acknowledged': True})
    def edit_private_profile(self, destination, changes, sha256, identity):
        return self._operation('profile.edit', {'destination': destination, 'changes': changes,
                                                'sha256': sha256, 'identity': identity, 'acknowledged': True})
    def verify_light(self, path, identity, privacy, progress=None):
        return self._operation('archive.verify-light', {'path': path, 'identity': identity, 'privacy': privacy}, progress)

    def create_audit(self, mode, privacy, repo, head, acknowledged=False, progress=None):
        if mode not in ('light', 'full') or privacy not in ('private','shareable') or acknowledged is not True:
            refuse('Explicitly review a Light/Full audit and its privacy policy first.')
        return self._operation('archive.create', {'mode': mode, 'privacy': privacy, 'repo': repo,
                               'head': head, 'acknowledged': True}, progress)

    def close(self):
        # Caller must wait for any active operation before requesting normal close.
        if self.state == 'connected':
            if self._lock.locked(): refuse('Wait for the active operation before closing.')
            try:
                result = self._request('session.close', {}, timeout=5)
                if result != {'closed': True}: raise ClientError('Server did not confirm close.')
                if self.proc.wait(timeout=5) != 0: raise ClientError('SSH session ended with nonzero status.')
                self.state = 'disconnected'
            except Exception:
                self._abort(); raise
            finally: self._shutdown()
        else: self._shutdown()
