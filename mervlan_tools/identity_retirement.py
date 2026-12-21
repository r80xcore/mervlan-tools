"""Reviewed retirement of an unused, toolkit-managed identity pair.

Retirement moves the pair to private storage. Access revocation is separate.
"""
import os
from pathlib import Path
import stat
import tempfile

from . import core


def _properties(path, private):
    s = path.lstat()
    unsafe_mode = s.st_mode & (0o077 if private else 0o022)
    if (not stat.S_ISREG(s.st_mode) or s.st_nlink != 1
            or os.name != 'nt' and (s.st_uid != os.getuid() or unsafe_mode)
            or getattr(s, 'st_file_attributes', 0) & 0x400):
        raise core.Refusal('Retirement requires an owned regular key pair without links or unsafe permissions.')
    return [s.st_dev, s.st_ino, s.st_mode, s.st_size, s.st_mtime_ns, s.st_ctime_ns]


def review(folder, target, pattern, inspect, referenced):
    target = Path(target)
    if (target.parent != folder or not pattern.fullmatch(target.name)
            or folder.resolve() != folder or target.is_symlink()):
        raise core.Refusal('Select a toolkit-managed key in its original private directory.')
    directory = folder.lstat()
    if (not stat.S_ISDIR(directory.st_mode)
            or os.name != 'nt' and (directory.st_uid != os.getuid() or directory.st_mode & 0o077)
            or getattr(directory, 'st_file_attributes', 0) & 0x400):
        raise core.Refusal('Retirement requires a private managed key directory.')
    if referenced(target):
        raise core.Refusal('The identity is active or referenced by a configured profile.')
    sidecar = target.with_name(target.name + '.pub')
    ids = [_properties(target, True), _properties(sidecar, False)]
    result = inspect(str(target))
    if not result['correspondence_verified']:
        raise core.Refusal('The selected public key must match the private identity before retirement.')
    if ids != [_properties(target, True), _properties(sidecar, False)]:
        raise core.Refusal('The managed key pair changed during inspection.')
    return {'path': str(target), 'public_path': str(sidecar), 'fingerprint': result['fingerprint'],
            'identities': ids, 'public_key': result['public_key']}


def retire(folder, reviewed, pattern, inspect, referenced, private_directory):
    if not isinstance(reviewed, dict) or not isinstance(reviewed.get('path'), str):
        raise core.Refusal('Review an exact managed key pair before retirement.')
    current = review(folder, reviewed['path'], pattern, inspect, referenced)
    if current != reviewed:
        raise core.Refusal('Managed key identity changed since review; no retirement was performed.')
    target, public = Path(current['path']), Path(current['public_path'])
    retired = private_directory(folder / 'retired')
    if retired.resolve() != retired:
        raise core.Refusal('Retirement directory cannot use symlink paths.')
    receipt = Path(tempfile.mkdtemp(prefix=target.name + '-', dir=retired))
    moved = []
    try:
        # Keep recovery copies before unlinking the managed names. Hard links
        # deliberately alter ctime and link counts, so verify inode identity.
        for source in (target, public):
            os.link(source, receipt / source.name, follow_symlinks=False)
        if referenced(target):
            raise core.Refusal('The managed identity is now referenced.')
        for source, identity in zip((target, public), current['identities']):
            props = source.lstat()
            if [props.st_dev, props.st_ino, props.st_mode, props.st_size, props.st_mtime_ns] != identity[:-1]:
                raise RuntimeError('Managed identity changed during retirement; inspect its recovery directory.')
        for source in (target, public):
            source.unlink()
            moved.append(source)
        if referenced(target):
            raise core.Refusal('A new reference appeared during retirement; the key pair was restored.')
    except BaseException:
        for source in moved:
            if not os.path.lexists(source):
                os.link(receipt / source.name, source, follow_symlinks=False)
        # Keep the private recovery directory if any managed name was removed,
        # so a partial filesystem or restoration failure is inspectable.
        if not moved:
            for source in receipt.iterdir():
                source.unlink()
            receipt.rmdir()
        raise
    return {'status': 'retired', 'fingerprint': current['fingerprint'], 'retired_path': str(receipt)}
