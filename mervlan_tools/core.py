"""Shared, local-only operations. No router transport in v0.002."""
import importlib.util
import hashlib
import shutil
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from uuid import uuid4

from . import VERSION

TOOLS = Path(__file__).resolve().parents[1]
PROFILE_REL = Path('dev-tools/mervlan_ssh_credentials.md')
FIELDS = {'SSH_USER', 'SSH_PORT', 'SSH_KEY_PATH', 'MAIN_ROUTER_HOST'} | {f'NODE{i}_HOST' for i in range(1, 11)}
DEFAULTS = {'repo': '', 'profile_source': 'auto', 'profile': '', 'key': '', 'data': '', 'archive_dir': '', 'archive_location': 'private'}
PRIVATE_WARNING = ('Private archive: may contain connection metadata, unpublished source or sensitive evidence. '
                   'Complete backup includes all folder contents, including keys if present. Review before sharing.')

class Refusal(Exception):
    pass


def path(value, base=None):
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
        raise Refusal('Expected a nonempty path without control characters.')
    value = value.replace('${HOME}', str(Path.home())).replace('$HOME', str(Path.home()))
    p = Path(value).expanduser()
    return (p if p.is_absolute() else (base or Path.cwd()) / p).resolve()


def config_path():
    root = os.environ.get('XDG_CONFIG_HOME') or str(Path.home() / '.config')
    return Path(os.path.abspath(os.path.expanduser(os.environ.get('MERVLAN_TOOLS_CONFIG') or str(Path(root) / 'mervlan-tools/config.json'))))


def managed_router_keys():
    return config_path().parent / "router-identities"


def default_data():
    return path(str(Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'mervlan-tools'))


def private_dir(p):
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    s = p.stat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
        raise Refusal(f'Private directory must be owned by you and mode 0700: {p}')
    return p


def validate_settings(values):
    if not isinstance(values, dict) or set(values) - set(DEFAULTS):
        raise Refusal('Unknown configuration keys or invalid configuration object.')
    c = {**DEFAULTS, **values}
    if any(not isinstance(v, str) for v in c.values()):
        raise Refusal('Configuration values must be strings.')
    if c['profile_source'] not in ('auto', 'repository', 'custom'):
        raise Refusal('Profile source must be auto, repository or custom.')
    if c['archive_location'] not in ('private','custom','repository'):
        raise Refusal('Archive location must be private, custom or repository.')
    if c['archive_location'] == 'custom' and not c['archive_dir']:
        raise Refusal('Custom archive location requires a directory.')
    for key in ('repo', 'profile', 'key', 'data', 'archive_dir'):
        if c[key]:
            c[key] = str(path(c[key]))
    if c['profile_source'] == 'custom' and not c['profile']:
        raise Refusal('Custom profile source requires a file path.')
    return c


def load_config():
    p = config_path()
    try:
        s = p.lstat()
    except FileNotFoundError:
        return DEFAULTS.copy()
    if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
        raise Refusal(f'Configuration must be a private regular file (0600): {p}')
    try:
        return validate_settings(json.loads(p.read_text(encoding='utf-8')))
    except (ValueError, OSError) as exc:
        raise Refusal(f'Cannot read configuration: {exc}') from exc


def legacy_config_backup(p):
    return p.with_name(p.name+'.v0.001.bak')


def preserve_legacy_config(p):
    # First v0.002 save can add keys unknown to v0.001. Keep exact old bytes.
    if not p.exists(): return
    raw=p.read_bytes()
    try: old=json.loads(raw)
    except (ValueError,UnicodeError): return
    if not isinstance(old,dict) or set(old)!={'repo','profile_source','profile','key','data'}: return
    backup=legacy_config_backup(p)
    if os.path.lexists(backup):
        st=backup.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077:
            raise Refusal('Existing v0.001 configuration backup is not private; not replaced.')
        return
    fd,tmp=tempfile.mkstemp(prefix='.legacy-config-',dir=p.parent)
    try:
        with os.fdopen(fd,'wb') as f: f.write(raw); f.flush(); os.fsync(f.fileno())
        try: os.link(tmp,backup)
        except FileExistsError: raise Refusal('Legacy backup appeared during upgrade; retry after checking it.')
    finally: os.unlink(tmp)


def save_config(values):
    c = validate_settings(values)
    p = config_path()
    private_dir(p.parent)
    if p.is_symlink(): raise Refusal('Configuration symlink refused.')
    if p.exists() and (not p.is_file() or p.stat().st_uid != os.getuid() or p.stat().st_mode & 0o077):
        raise Refusal('Existing configuration is not a private regular file.')
    preserve_legacy_config(p)
    fd, tmp = tempfile.mkstemp(prefix='.config-', dir=p.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(c, f, indent=2, sort_keys=True)
            f.write('\n'); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
    return c


def is_repo(p):
    return (p / 'install.sh').is_file() and (p / 'www/index.html').is_file() and (p / 'functions').is_dir()


def discover_repo():
    # Deliberately use installation ancestors, never arbitrary working directory.
    for p in (TOOLS, *TOOLS.parents):
        if is_repo(p): return p
    return None


def resolve_repo(c, override=None):
    selected = override or os.environ.get('MERVLAN_PROJECT_ROOT') or c['repo']
    p = path(selected) if selected else discover_repo()
    if p is None: raise Refusal('No MerVLAN checkout detected. Select a checkout on the dashboard or configure a repository path.')
    if not is_repo(p): raise Refusal(f'Not a recognized MerVLAN source folder: {p}')
    return p


def git(root, *args, allowed=(0,)):
    env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_OPTIONAL_LOCKS='0', GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null', LC_ALL='C')
    p = subprocess.run(['git', '-c', 'core.fsmonitor=false', '-c', 'core.untrackedCache=false', '-C', str(root), *args], env=env, text=True, capture_output=True, timeout=30)
    if p.returncode not in allowed: raise Refusal(f'Git {args[0]} failed: {p.stderr.strip()}')
    return p.stdout.rstrip('\n'), p.returncode


def repo_info(root):
    top, _ = git(root, 'rev-parse', '--show-toplevel')
    if Path(top).resolve() != root: raise Refusal('Select the MerVLAN Git worktree root, not a nested folder.')
    head, _ = git(root, 'rev-parse', 'HEAD')
    branch, rc = git(root, 'symbolic-ref', '--quiet', '--short', 'HEAD', allowed=(0,1))
    status, _ = git(root, 'status', '--porcelain=v1', '--untracked-files=normal')
    return {'repo': str(root), 'branch': branch if rc == 0 else '(detached HEAD)', 'head': head, 'dirty': bool(status)}


def resolve_profile(c, root=None, override=None):
    explicit = override or os.environ.get('MERVLAN_SSH_PROFILE')
    if explicit: p, source = path(explicit), 'override'
    elif c['profile_source'] == 'custom': p, source = path(c['profile']), 'custom'
    elif c['profile_source'] == 'repository':
        if root is None: raise Refusal('Repository profile requires a selected repository.')
        p, source = root / PROFILE_REL, 'repository'
    else:
        candidate = root / PROFILE_REL if root else None
        if candidate is not None:
            try: candidate.lstat()
            except FileNotFoundError: pass
            else: return candidate, 'repository'
        p, source = config_path().parent / 'mervlan_ssh_credentials.md', 'local fallback'
    return p, source


def valid_host(host):
    try: ipaddress.ip_address(host); return True
    except ValueError: pass
    return len(host) <= 253 and all(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', x) for x in host.rstrip('.').split('.'))


def parse_profile(text):
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line: continue
        k,v = (x.strip() for x in line.split('=',1))
        if k not in FIELDS: continue
        if k in values and values[k] != v: raise Refusal(f'Conflicting duplicate profile field: {k}')
        values[k] = v
    return values


def profile_bytes(p):
    if not p.is_file(): raise Refusal(f'Profile missing or not a regular file: {p}')
    with p.open('rb') as f:
        data = f.read(256*1024+1)
    if len(data) > 256*1024: raise Refusal('Profile is unexpectedly large.')
    return data


def read_profile(p, key_override=''):
    return validate_profile_values(parse_profile(profile_bytes(p).decode('utf-8-sig')), p, key_override)


def validate_profile_values(values, p, key_override=''):
    for k in ('SSH_USER','SSH_PORT','MAIN_ROUTER_HOST'):
        if not values.get(k): raise Refusal(f'Missing profile field: {k}')
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', values['SSH_USER']): raise Refusal('Invalid SSH_USER.')
    port = values['SSH_PORT']
    if not re.fullmatch(r'[0-9]{1,5}', port) or not 1 <= int(port) <= 65535: raise Refusal('Invalid SSH_PORT.')
    hosts = {}
    for device, field in [('MAIN','MAIN_ROUTER_HOST')] + [(f'NODE{i}', f'NODE{i}_HOST') for i in range(1,11)]:
        h = values.get(field,'')
        if device != 'MAIN' and h.lower() in ('','none'): continue
        if not valid_host(h) or h.lower() == 'none': raise Refusal(f'Invalid host in {field}.')
        try: normalized = str(ipaddress.ip_address(h))
        except ValueError: normalized = h.lower().rstrip('.')
        if normalized in hosts.values(): raise Refusal('Duplicate device endpoint.')
        hosts[device] = normalized
    key_raw = key_override or values.get('SSH_KEY_PATH','')
    if not key_raw: raise Refusal('Missing SSH_KEY_PATH. Choose an existing key in Configuration.')
    key = path(key_raw, p.parent)
    if not key.is_file(): raise Refusal(f'Configured key file not found: {key}')
    # Never open, read or print private key contents.
    if key.name.endswith('.pub'): raise Refusal('Choose the private-key path, not its .pub file.')
    if key.stat().st_uid != os.getuid() or key.stat().st_mode & 0o077: raise Refusal('SSH key must be owned by you and not accessible to group/others.')
    return {'devices': list(hosts), 'key_path': str(key), 'port': int(port), 'user': values['SSH_USER'], 'hosts': hosts}


def create_profile_template(destination=None):
    if destination:
        target = Path(os.path.abspath(os.path.expanduser(destination)))
        if not target.parent.is_dir(): raise Refusal('Choose an existing destination directory.')
    else:
        target = private_dir(config_path().parent) / 'mervlan_ssh_credentials.md'
    data = ('# MerVLAN Tools local connection profile — edit before validation.\n'
            '# Use your actual values; no default username, port, address or key.\n'
            'SSH_USER=\nSSH_PORT=\nMAIN_ROUTER_HOST=\nSSH_KEY_PATH=\n'
            'NODE1_HOST=none\n')
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError as exc:
        raise Refusal('Profile already exists; it was not overwritten.') from exc
    with os.fdopen(fd, 'w', encoding='utf-8') as f: f.write(data)
    return {'profile_path': str(target), 'status': 'template created; edit required'}


def doctor(check_gui=True):
    from .environment import gui_environment
    result = {'version': VERSION, 'python': sys.version.split()[0], 'python_executable': sys.executable,
            'platform': sys.platform, 'pyside6_available': importlib.util.find_spec('PySide6') is not None,
            'commands': {cmd: shutil.which(cmd) for cmd in ('git','bash','ssh','scp','ssh-keygen','ldd')},
            'router_operations': 'disabled'}
    if check_gui: result['gui'] = gui_environment()
    return result


def context(c, repo=None, profile=None, include_hosts=False):
    result = {'version': VERSION, 'config_path': str(config_path()), 'tools_path': str(TOOLS),
              'data_path': str(path(c['data']) if c['data'] else default_data()), 'environment': doctor(check_gui=False), 'repo_status': 'unconfigured', 'profile_status': 'unconfigured'}
    root = None
    try:
        root = resolve_repo(c, repo)
        result.update(repo_info(root)); result['repo_status'] = 'ready'
    except (Refusal, OSError, subprocess.SubprocessError) as exc:
        result['repo_error'] = str(exc)
    try:
        p, source = resolve_profile(c, root, profile)
        result.update(profile_path=str(p), profile_source=source)
        validated = read_profile(p, c['key'])
        # Ordinary status preserves the v0.001 privacy contract. Explicit profile view includes hosts.
        result.update({k:v for k,v in validated.items() if include_hosts or k != 'hosts'}); result['profile_status'] = 'local validation passed (not connected)'
    except (Refusal, OSError, ValueError) as exc: result['profile_error'] = str(exc)
    return result


def profile_view(c, repo=None, profile=None):
    # Explicit profile view only; no private key contents are read.
    root = resolve_repo(c, repo) if (repo or c['repo'] or os.environ.get('MERVLAN_PROJECT_ROOT') or discover_repo()) else None
    p, source = resolve_profile(c, root, profile)
    raw = profile_bytes(p)
    values = parse_profile(raw.decode('utf-8-sig'))
    result = {'profile_path': str(p), 'profile_source': source, 'fields': values,
              'sha256': hashlib.sha256(raw).hexdigest()}
    try: result.update(effective=validate_profile_values(values, p, c['key']), status='local validation passed (not connected)')
    except (Refusal,OSError,ValueError) as exc: result.update(status='invalid', error=str(exc))
    return result


def profile_identity(st):
    return hashlib.sha256(f'{st.st_dev}:{st.st_ino}:{st.st_ctime_ns}'.encode('ascii')).hexdigest()


def edit_profile(c, updates, expected_sha256, repo=None, profile=None, expected_identity=None):
    # Existing regular owned file only. Preserve comments and unrelated lines.
    view = profile_view(c, repo, profile)
    p = Path(view['profile_path'])
    st = p.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
        raise Refusal('Profile editing requires an owned regular file, not a symlink or hard link.')
    if expected_identity is not None and profile_identity(st) != expected_identity:
        raise Refusal('Profile identity changed since review; reload before editing.')
    if view['sha256'] != expected_sha256: raise Refusal('Profile changed since review; reload before editing.')
    if not updates or set(updates) - FIELDS: raise Refusal('No recognized profile changes selected.')
    if any(not isinstance(v,str) or any(ord(ch)<32 for ch in v) for v in updates.values()):
        raise Refusal('Profile fields must be single-line strings.')
    raw = profile_bytes(p)
    if hashlib.sha256(raw).hexdigest() != expected_sha256: raise Refusal('Profile changed since review.')
    text = raw.decode('utf-8-sig')
    newline = '\r\n' if '\r\n' in text else '\n'
    values = parse_profile(text); values.update(updates)
    # Validate the stored identity rather than masking an invalid edit with an override.
    validate_profile_values(values, p)
    seen = set(); lines = []
    for line in text.splitlines():
        field = line.split('=',1)[0].strip() if '=' in line else ''
        if field in updates:
            if field not in seen: lines.append(field+'='+updates[field]); seen.add(field)
        else: lines.append(line)
    lines.extend(k+'='+v for k,v in updates.items() if k not in seen)
    data = (newline.join(lines)+newline).encode('utf-8')
    if raw.startswith(b'\xef\xbb\xbf'): data = b'\xef\xbb\xbf'+data
    fd,tmp = tempfile.mkstemp(prefix='.profile-',dir=p.parent)
    try:
        with os.fdopen(fd,'wb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
        current = p.lstat()
        if (st.st_dev,st.st_ino,st.st_ctime_ns) != (current.st_dev,current.st_ino,current.st_ctime_ns) or hashlib.sha256(profile_bytes(p)).hexdigest()!=expected_sha256:
            raise Refusal('Profile changed since review; not saved.')
        os.replace(tmp,p)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
    return {'profile_path':str(p),'status':'profile saved; local validation only','sha256':hashlib.sha256(data).hexdigest()}


def generate_key(destination, acknowledged=False):
    if not acknowledged: raise Refusal('Explicit approval is required for a new unencrypted local ED25519 key.')
    if not destination or not destination.strip() or any(ord(ch)<32 for ch in destination): raise Refusal('Choose a nonempty local key filename.')
    target = Path(os.path.abspath(os.path.expanduser(destination)))
    if target.name.endswith('.pub'): raise Refusal('Choose the new private key filename, without .pub.')
    public = target.with_name(target.name+'.pub')
    if not target.parent.is_dir(): raise Refusal('Choose an existing private directory for the key pair.')
    private_dir(target.parent)
    if os.path.lexists(target) or os.path.lexists(public): raise Refusal('Key or public key already exists; neither was overwritten.')
    tool = shutil.which('ssh-keygen')
    if not tool: raise Refusal('OpenSSH ssh-keygen is not installed.')
    with tempfile.TemporaryDirectory(prefix='.mervlan-key-',dir=target.parent) as tmp:
        staged = Path(tmp)/'identity'
        proc = subprocess.run([tool,'-q','-t','ed25519','-N','','-C','MerVLAN Tools','-f',str(staged)], stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        if proc.returncode: raise Refusal('Local ssh-keygen failed; no key published.')
        staged.chmod(0o600); staged_pub=staged.with_suffix('.pub'); staged_pub.chmod(0o644)
        os.link(staged,target)
        try: os.link(staged_pub,public)
        except BaseException:
            if target.exists() and os.path.samefile(target,staged): target.unlink()
            raise
    return {'key_path':str(target),'public_path':str(public),'status':'local key pair created; not enrolled'}


def public_key(key):
    p=path(key); public=p.with_name(p.name+'.pub')
    if not public.is_file(): raise Refusal('Corresponding .pub file not found. No private key was opened.')
    with public.open('rb') as f: raw=f.read(16385)
    if len(raw)>16384: raise Refusal('Public key file too large.')
    text=raw.decode('utf-8').strip()
    if not re.fullmatch(r'(?:ssh-(?:ed25519|rsa|dss)|ecdsa-sha2-nistp(?:256|384|521)|sk-ssh-ed25519@openssh.com|sk-ecdsa-sha2-nistp256@openssh.com) [A-Za-z0-9+/]+={0,2}(?: [^\r\n]*)?',text):
        raise Refusal('File does not look like a supported OpenSSH public key.')
    return {'public_path':str(public),'public_key':text,'status':'public file only; correspondence not verified'}


REPO_ARCHIVES = {'light':'mervlan-audit.zip','full':'mervlan-audit-full.zip'}
REVIEW_WARNING = ('Credential-excluding audit: known profiles and toolkit-private paths are excluded. '
                  'Not a sanitized public export; source and diagnostic evidence may still be sensitive. Review before sharing.')


def archive_output(c, root, mode):
    if mode not in ('light','full','backup'): raise Refusal('Unknown archive mode.')
    location=c['archive_location']
    if location=='repository' and mode!='backup': return root/REPO_ARCHIVES[mode]
    if location=='repository': folder=root.parent
    elif location=='custom': folder=path(c['archive_dir'])
    else: folder=(path(c['data']) if c['data'] else default_data())/'archives'
    suffix='.tar.gz' if mode=='backup' else '.zip'
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    return folder/f'{root.name}-{mode}-{stamp}-{uuid4().hex[:8]}{suffix}'


def known_private_paths(c,root,profile=None):
    active,_=resolve_profile(c,root,profile)
    profiles={active,root/PROFILE_REL,config_path().parent/'mervlan_ssh_credentials.md'}
    keys=set()
    if c['key']: keys.add(path(c['key']))
    # Protect declared identities even if other fields in the profile are invalid.
    for p in profiles:
        if not p.is_file(): continue
        for line in profile_bytes(p).decode('utf-8-sig').splitlines():
            if re.match(r'^\s*SSH_KEY_PATH\s*=',line):
                value=line.split('=',1)[1].strip()
                if value: keys.add(path(value,p.parent))
    return profiles,keys


def audit_exclusions(c,root,profile=None,privacy='private'):
    if privacy not in ('private','shareable'): raise Refusal('Unknown archive privacy policy.')
    profiles,keys=known_private_paths(c,root,profile)
    if any(k.is_relative_to(root) for k in keys):
        raise Refusal('A configured SSH key is inside checkout; move it outside before audit ZIP creation.')
    candidates={TOOLS,config_path().parent/"router-trust",managed_router_keys(),config_path(),legacy_config_backup(config_path()),config_path().with_name('window.ini'), path(c['data']) if c['data'] else default_data()}
    # Do not include an active custom profile in either audit policy. The original
    # private policy admits only the designated repository profile.
    candidates.update(p for p in profiles if privacy=='shareable' or p != root/PROFILE_REL)
    if (root/PROFILE_REL).resolve() != root/PROFILE_REL:
        candidates.add((root/PROFILE_REL).resolve())
    if c['archive_location']=='custom' and c['archive_dir']: candidates.add(path(c['archive_dir']))
    excluded=set()
    for p in candidates:
        # Both lexical and resolved paths: exclude aliases and actual target.
        for candidate in (p,p.resolve()):
            if candidate==root or root.is_relative_to(candidate):
                # External ancestor is not a subtree to exclude; exact checkout as data is refused.
                if candidate==root: raise Refusal('Toolkit private data/output directory must not be the checkout itself.')
                continue
            if candidate.is_relative_to(root): excluded.add(candidate.relative_to(root).as_posix())
    return tuple(sorted(excluded))


def archive(c, mode, repo=None, output=None, acknowledged=False, force=False, profile=None, privacy='private', progress=None):
    if mode not in ('light','full','backup'): raise Refusal('Unknown archive mode.')
    if privacy not in ('private','shareable') or (mode=='backup' and privacy!='private'): raise Refusal('Complete backup is private only.')
    if not acknowledged: raise Refusal('Archive requires explicit review acknowledgement (--ack-private or --ack-review).')
    root=resolve_repo(c,repo); repo_info(root)
    out=Path(os.path.abspath(os.path.expanduser(output))) if output else archive_output(c,root,mode)
    if out.resolve().is_relative_to(root) and (mode=='backup' or out!=root/REPO_ARCHIVES[mode] or out.is_symlink()):
        raise Refusal('Use external output or the designated repository-root ZIP filename; backups must be external.')
    if mode=='backup':
        # Complete backup never overwrites anything, and does not require a
        # parseable SSH profile. Existing private content is copied as-is.
        active,_=resolve_profile(c,root,profile)
        profiles={active,root/PROFILE_REL,config_path().parent/'mervlan_ssh_credentials.md'}
        keys={path(c['key'])} if c['key'] else set()
    else: profiles,keys=known_private_paths(c,root,profile)
    protected={config_path().resolve(),legacy_config_backup(config_path()).resolve(),config_path().with_name('window.ini').resolve()}|{p.resolve() for p in profiles}|keys|{k.with_name(k.name+'.pub') for k in keys}
    if out.resolve() in protected: raise Refusal('Archive output must not overwrite configuration, profiles or keys.')
    data=path(c['data']) if c['data'] else default_data()
    if out.parent.resolve()==(data/'archives').resolve():
        if data.is_relative_to(root): raise Refusal('Default private archive data directory must be outside the checkout.')
        private_dir(data); private_dir(data/'archives')
    from compress_for_audit import audit_zip
    extra=() if mode=='backup' else audit_exclusions(c,root,profile,privacy)
    result=audit_zip.build(root,out,force=force,mode=mode,extra_exclusions=extra,privacy=privacy,progress=progress)
    if mode!='backup': result['additional_exclusions']=list(extra)
    return result


def verify_light(c, filename, repo=None, profile=None, privacy='private'):
    root=resolve_repo(c,repo); repo_info(root)
    import importlib
    sys.path.insert(0,str(TOOLS/'compress_for_audit'))
    try:
        result=importlib.import_module('verify_light').verify(root,path(filename),extra_exclusions=audit_exclusions(c,root,profile,privacy),privacy=privacy)
        return {'mode':'verify-light','archive':str(path(filename)),'privacy':privacy,**result}
    finally: sys.path.pop(0)
