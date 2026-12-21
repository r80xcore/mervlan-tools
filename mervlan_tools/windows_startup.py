"""Consent-based Windows client startup; no server or SSH trust changes.

The pinned runtime is the D2 development preview, not a production dependency.
This module is shared by source launch, the frozen EXE and the download helper.
"""
import hashlib
import os
import re
import shutil
import stat
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from . import app_log, remote_client as rc

RUNTIME_NAME = 'portable-openssh-10.4'
RUNTIME_URL = ('https://github.com/PowerShell/Win32-OpenSSH/releases/download/'
               '10.4.0.0p1-Preview/OpenSSH-Win64.zip')
RUNTIME_SHA256 = 'b67ff8becd203502190ec42ac7787c24c2cd3325ed7700485fe7a1c83d2a7957'  # pragma: allowlist secret
MAX_DOWNLOAD = 32 * 1024 * 1024
MAX_EXPANDED = 128 * 1024 * 1024


def system_version_needs_review(version):
    """Conservative cutoff for the known Windows ssh-keyscan defect.

    Do not infer the version of an explicitly selected suite from a system binary.
    Unknown system versions are not certified compatible by this check.
    """
    match = re.search(r'OpenSSH_for_Windows_(\d+)\.(\d+)', version)
    return match is None or tuple(map(int, match.groups())) < (9, 9)


def download_runtime(destination):
    """Download the exact reviewed asset, verify before extraction, never replace."""
    destination = Path(destination)
    rc.private_directory(destination.parent)
    if os.path.lexists(destination):
        raise rc.ClientError('Portable runtime already exists; choose it explicitly or move it first.')
    with tempfile.TemporaryDirectory(prefix='.openssh-', dir=destination.parent) as tmp:
        staging = Path(tmp)
        archive = staging / 'OpenSSH-Win64.zip'
        digest = hashlib.sha256()
        size = 0
        with urllib.request.urlopen(RUNTIME_URL, timeout=30) as response, archive.open('xb') as output:
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_DOWNLOAD:
                    raise rc.ClientError('OpenSSH download exceeds size limit.')
                digest.update(chunk)
                output.write(chunk)
        if digest.hexdigest() != RUNTIME_SHA256:
            raise rc.ClientError('OpenSSH ZIP SHA-256 mismatch; nothing selected.')
        expanded = staging / 'expanded'
        with zipfile.ZipFile(archive) as source:
            members = source.infolist()
            if sum(member.file_size for member in members) > MAX_EXPANDED:
                raise rc.ClientError('OpenSSH ZIP exceeds expanded size limit.')
            for member in members:
                name = member.filename
                parts = PurePosixPath(name).parts
                if (not parts or name.startswith('/') or '\\' in name or ':' in name
                        or '..' in parts or stat.S_ISLNK(member.external_attr >> 16)):
                    raise rc.ClientError('Unexpected OpenSSH ZIP member.')
            source.extractall(expanded)
        found = list(expanded.rglob('ssh.exe'))
        if len(found) != 1:
            raise rc.ClientError('Unexpected OpenSSH ZIP layout.')
        suite = rc.runtime_directory(found[0].parent)
        if os.path.lexists(destination):
            raise rc.ClientError('Runtime destination appeared; refusing replacement.')
        # Same-volume directory rename, non-replacing on Windows.
        suite.rename(destination)
    return rc.runtime_directory(destination)


def ensure_runtime(ask, notify, *, force=False, root=None):
    """Choose an existing working suite or offer a verified portable download.

    ask(title, text) -> bool, notify(title, text) -> None. No prompting at import.
    A declined or failed repair leaves the prior selection untouched. The GUI
    may still open so the user can choose a trusted folder manually.
    """
    root = rc.client_root() if root is None else Path(root)
    reason = 'A portable OpenSSH runtime was requested.'
    if not force:
        try:
            selected = rc.runtime_preference(root)
            info = rc.runtime_info(root=root)
            if selected is not None or not system_version_needs_review(info['version']):
                return True
            reason = ('The Windows system OpenSSH version is older than our conservative '
                      'compatibility cutoff or could not be identified: ' + info['version'] +
                      '\nOlder Windows ssh-keyscan builds can fail during host discovery.')
        except Exception as exc:
            app_log.emit(1,'ssh.setup',exc=exc,severity='warning')
            reason = 'OpenSSH is missing, incomplete or unavailable: ' + str(exc)
    destination = root / 'runtimes' / RUNTIME_NAME
    if os.path.lexists(destination):
        # Never silently select a pre-existing, unverified folder or replace it.
        try:
            runtime = rc.runtime_directory(destination)
        except Exception as exc:
            app_log.emit(1,'ssh.setup',exc=exc,severity='warning')
            notify('OpenSSH setup', 'An existing runtime is incomplete. Move it or choose another trusted folder in the connection editor.\n' + str(exc))
            return False
        if not ask('Use existing portable OpenSSH?', reason + '\n\nUse this existing trusted directory?\n' + str(runtime)):
            return False
    else:
        if not ask('Set up portable OpenSSH?', reason + '\n\nDownload the D2-qualified Microsoft Win64 OpenSSH 10.4 Preview ZIP, verify its SHA-256 and select it automatically?\n\nLocation: ' + str(destination) + '\n\nNo service, PATH or system OpenSSH changes. The preview is for development testing.'):
            return False
        try:
            rc.private_directory(root)
            runtime = download_runtime(destination)
        except Exception as exc:
            app_log.emit(1,'ssh.setup',exc=exc,severity='warning')
            notify('OpenSSH setup failed', str(exc) + '\n\nYou can retry or choose a trusted runtime in the connection editor.')
            return False
    try:
        rc.set_runtime(runtime, root)
    except Exception as exc:
        app_log.emit(1,'ssh.setup',exc=exc,severity='warning')
        notify('OpenSSH selection failed', str(exc))
        return False
    notify('OpenSSH ready', 'Portable OpenSSH is selected for all saved workspaces.\n' + str(runtime))
    return True


def windows_prompt(force=False):
    """Use native message boxes before Qt starts, also in a windowed frozen EXE."""
    import ctypes
    box = ctypes.windll.user32.MessageBoxW
    def ask(title, message):
        # MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2; default is No.
        return box(None, message, title, 0x04 | 0x20 | 0x100) == 6
    def notify(title, message):
        box(None, message, title, 0x40)
    return ensure_runtime(ask, notify, force=force)


def qt_runtime():
    """Import the same widgets as the desktop without opening a GUI."""
    from PySide6 import QtCore, QtWidgets
    plugin = Path(QtCore.QLibraryInfo.path(QtCore.QLibraryInfo.LibraryPath.PluginsPath))
    if not (plugin/'platforms'/'qwindows.dll').is_file():
        raise RuntimeError('Missing Windows platform plugin.')
    return QtCore.qVersion()


def startup_report():
    """Local component checks, excluding profile paths and exception payloads."""
    import struct
    import sys
    from . import VERSION
    frozen = bool(getattr(sys,'frozen',False))
    bits = struct.calcsize('P') * 8
    lines = [f'MerVLAN Tools {VERSION} · '+('Portable EXE' if frozen else 'Source'),
             f'Python {sys.version.split()[0]} · {bits}-bit']
    repair = ('Rebuild or replace the portable executable.' if frozen else
              'Run Prepare-Windows.cmd. For a broken environment, move .build-venv aside first.')
    issues = []
    if sys.version_info < (3,10) or bits!=64:
        issues.append('Use 64-bit Python 3.10 or later. '+repair)
    try:
        lines.append('Qt '+qt_runtime()+' · Windows plugin found')
    except Exception as exc:
        app_log.emit(1,'ssh.setup',exc=exc,severity='warning')
        issues.append('Qt unavailable ('+type(exc).__name__+'). '+repair)
    try:
        selected = rc.runtime_preference()
        version = rc.runtime_info()['version']
        name = re.search(r'OpenSSH(?:_for_Windows)?_[0-9.]+(?:p[0-9]+)?',version)
        lines.append(('Selected' if selected else 'System')+' OpenSSH · '+
                     (name[0] if name else 'unrecognized version'))
        if selected is None and system_version_needs_review(version):
            issues.append('Review system OpenSSH compatibility before host discovery.')
    except Exception as exc:
        app_log.emit(1,'ssh.setup',exc=exc,severity='warning')
        issues.append('OpenSSH unavailable ('+type(exc).__name__+
                      '). Select a trusted runtime in the connection editor.')
    lines.extend(['','Local checks only. No host connections or setup changes.'])
    lines.extend(issues or ['Local components found.'])
    return not issues,'\n'.join(lines)


def show_report():
    import ctypes
    ok,text = startup_report()
    ctypes.windll.user32.MessageBoxW(None,text,'MerVLAN Tools — local diagnostics',0x40 if ok else 0x30)
    return 0 if ok else 1
