"""Router identity onboarding on the operational Linux host; no network I/O.

Only public key data is returned. The optional protocol operation resolves its
identity from the server's own configuration, never a caller-provided path.
"""
import os
import shutil
import stat
import subprocess
from . import core

OPERATION = 'router.identity-guide'

ENROLLMENT = (
    'On your own ASUS router, open Administration > System > SSH settings. '
    'Enable SSH for LAN only, if needed. Keep your current authorized keys. '
    'Paste the copied public key as a separate line in Authorized Keys, then Apply. '
    'Use the configured SSH port and account; do not enable WAN SSH. '
    'Exact labels and accepted key types vary by firmware. '
    'For AiMesh, check whether the MAIN settings propagate to each node; '
    'do not assume propagation. For standalone units, enroll separately. '
    'No router connection or authentication has been tested by this tool.'
)
REMOVAL = (
    'On the intended ASUS router, open Administration > System > SSH settings > Authorized Keys. '
    'Remove only the line matching this public key (key type and base64 body), then Apply. '
    'Preserve every other key and ensure another authorized access method remains available. '
    'Check each relevant AiMesh or standalone node separately. '
    'Removing authorization does not delete the private key from Ubuntu.'
)


def _record(text):
    from .remote_client import key_record, HOST_TYPES
    fields = text.strip().split(None, 2)
    if len(fields) < 2 or '\n' in text.strip() or '\r' in text.strip():
        raise core.Refusal('Expected one OpenSSH public key line.')
    return key_record(fields[0], fields[1], HOST_TYPES)


def _read_public(p):
    # Never follow a .pub symlink or read a special file. Limit before parsing.
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        s = os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid():
            raise core.Refusal('Public key must be an owned regular file.')
        if s.st_mode & 0o022:
            import shlex
            raise core.Refusal('Public key must not be group/other writable. On Ubuntu, verify the path and run: chmod go-w -- ' + shlex.quote(str(p)))
        raw = f.read(16385)
    if len(raw) > 16384:
        raise core.Refusal('Public key file too large.')
    try:
        return _record(raw.decode('utf-8'))
    except UnicodeError as exc:
        raise core.Refusal('Invalid public key encoding.') from exc


def inspect(key):
    p = core.path(key)
    s = p.stat()
    if p.name.endswith('.pub') or not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
        raise core.Refusal('Choose an owned private identity with private permissions, not a .pub file.')
    public = p.with_name(p.name + '.pub')
    try:
        record = _read_public(public)
    except FileNotFoundError:
        record = None
    public_file_present = record is not None
    tool = shutil.which('ssh-keygen')
    verified = False
    status = 'Correspondence not verified; ssh-keygen is unavailable.'
    if tool:
        try:
            derived = subprocess.run([tool, '-y', '-P', '', '-f', str(p)], stdin=subprocess.DEVNULL,
                                     capture_output=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            status = 'Correspondence could not be checked locally.'
        else:
            if derived.returncode == 0:
                try:
                    actual = _record(derived.stdout.decode('utf-8'))
                except UnicodeError as exc:
                    raise core.Refusal('Invalid derived public key.') from exc
                if record is not None and actual != record:
                    raise core.Refusal('Public key does not match the selected private identity. Do not enroll it.')
                record = actual
                verified = True
                status = ('Public/private correspondence verified locally.' if public_file_present else
                          'Public key derived locally from the selected identity; no .pub file was written.')
            else:
                status = 'Correspondence not verified (encrypted key or unreadable identity). No passphrase requested.'
    if record is None:
        raise core.Refusal('No public key file and no public key could be derived locally. Check the selected identity.')
    # Drop arbitrary comments. Neither private bytes nor command output/errors are returned.
    return {'key_path': str(p), 'public_path': str(public),
            'public_key': record['type'] + ' ' + record['key'], 'public_file_present': public_file_present,
            'fingerprint': record['fingerprint'], 'correspondence_verified': verified,
            'status': status, 'enrollment': ENROLLMENT, 'removal': REMOVAL,
            'router_contact': False}


def configured(config, repo=None, profile=None):
    context = core.context(config, repo, profile, include_hosts=True)
    if not context.get('key_path') or not context.get('devices'):
        raise core.Refusal('Configure and save a valid router profile and identity on the Ubuntu host first.')
    result = inspect(context['key_path'])
    return {**result, 'devices': context['devices'], 'configured': True}


def create_managed(config):
    """Generate a fresh host-owned pair; never activate or overwrite an identity."""
    from uuid import uuid4
    folder = core.managed_router_keys()
    if folder.is_symlink():
        raise core.Refusal('Managed router key directory must not be a symlink.')
    core.private_dir(folder.parent)
    core.private_dir(folder)
    if folder.is_symlink():
        raise core.Refusal('Managed router key directory must not be a symlink.')
    target = folder / ('mervlan-router-' + uuid4().hex)
    core.generate_key(str(target), True)
    # A failure here can leave a newly published pair; the caller must not replay.
    try:
        return inspect(str(target))
    except Exception as exc:
        raise RuntimeError("New pair may exist at " + str(target) + "; inspect it before generating again.") from exc


def list_managed():
    """Return only generated key paths in the fixed host directory; no file bytes."""
    import re
    folder = core.managed_router_keys()
    try:
        st = folder.lstat()
    except FileNotFoundError:
        return {'keys': []}
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise core.Refusal('Managed router key directory must be owned and private (0700).')
    keys = []
    for p in folder.iterdir():
        if not re.fullmatch(r'mervlan-router-[0-9a-f]{32}', p.name):
            continue
        try:
            s = p.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(s.st_mode) and s.st_uid == os.getuid() and not s.st_mode & 0o077:
            keys.append(str(p))
            if len(keys) > 500:
                raise core.Refusal('Too many managed router keys; select an exact Ubuntu key path instead.')
    return {'keys': sorted(keys)}


def _retirement_inputs(config, repo, profile):
    import re
    root = None
    if repo or config['repo'] or os.environ.get('MERVLAN_PROJECT_ROOT') or core.discover_repo():
        root = core.resolve_repo(config, repo)
    active, _ = core.resolve_profile(config, root, profile)
    profiles = {active, core.config_path().parent / 'mervlan_ssh_credentials.md'}
    if root is not None:
        profiles.add(root / core.PROFILE_REL)
    if config['profile']:
        profiles.add(core.path(config['profile']))

    def referenced(target):
        if core.load_config() != config:
            raise core.Refusal('Saved configuration changed; reload before reviewing retirement.')
        if config['key'] and core.path(config['key']) == target:
            return True
        for path in profiles:
            if not path.exists():
                continue
            # Include references in incomplete profiles and reject conflicts as
            # unsafe instead of trying to decide which duplicate wins.
            values = core.parse_profile(core.profile_bytes(path).decode('utf-8-sig'))
            if values.get('SSH_KEY_PATH') and core.path(values['SSH_KEY_PATH'], path.parent) == target:
                return True
        return False

    return core.managed_router_keys(), re.compile(r'mervlan-router-[0-9a-f]{32}'), inspect, referenced


def review_retirement(config, key, repo=None, profile=None):
    from .identity_retirement import review
    folder, pattern, reader, referenced = _retirement_inputs(config, repo, profile)
    return review(folder, key, pattern, reader, referenced)


def retire_managed(config, review, repo=None, profile=None):
    from .identity_retirement import retire
    folder, pattern, reader, referenced = _retirement_inputs(config, repo, profile)
    return retire(folder, review, pattern, reader, referenced, core.private_dir)
