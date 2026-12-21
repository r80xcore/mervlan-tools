"""Bounded Ubuntu checkout discovery. Never return arbitrary directory entries."""
import os
import subprocess
from pathlib import Path
from . import core


def discover(roots, config, profile=None):
    if not isinstance(roots, list) or not 1 <= len(roots) <= 12:
        raise core.Refusal('Choose between one and twelve search folders.')
    rows, warnings, seen = [], [], set()
    for name in roots:
        if (not isinstance(name, str) or not name.startswith('/') or name.startswith('//')
                or len(name) > 1024 or '..' in Path(name).parts or Path(name) == Path('/')
                or not name.isprintable()):
            raise core.Refusal('Use absolute Ubuntu search folders below / without parent traversal.')
        root = Path(name)
        try:
            if root.resolve(strict=True) != root:
                warnings.append(name + ' — use the real directory path')
                continue
            with os.scandir(root) as entries:
                for index, entry in enumerate(entries):
                    if index >= 1024 or len(rows) >= 100:
                        warnings.append(name + ' — scan limit reached')
                        break
                    if entry.name.startswith('.') or not entry.name.isprintable() or not entry.is_dir(follow_symlinks=False):
                        continue
                    path = Path(entry.path)
                    if path in seen or not core.is_repo(path) or not (path / '.git').exists():
                        continue
                    seen.add(path)
                    try:
                        top, _ = core.git(path, 'rev-parse', '--show-toplevel')
                        if Path(top).resolve() != path:
                            continue
                        branch, rc = core.git(path, 'symbolic-ref', '--quiet', '--short', 'HEAD', allowed=(0, 1))
                        head, _ = core.git(path, 'rev-parse', '--verify', 'HEAD')
                        credentials, _ = core.resolve_profile(config, path, profile)
                    except (OSError, ValueError, core.Refusal, subprocess.SubprocessError):
                        warnings.append(str(path) + ' — cannot inspect checkout')
                        continue
                    rows.append(dict(repo=str(path), branch=branch if not rc else '(detached)',
                                     head=head, profile=str(credentials),
                                     local=(path / 'dev-tools/tests/local/run_all.sh').is_file(),
                                     router=(path / 'dev-tools/tests/router/mervlan_selftest.sh').is_file()))
        except (OSError, RuntimeError):
            warnings.append(name + ' — unavailable')
    return dict(rows=sorted(rows, key=lambda row: row['repo'].casefold()), warnings=warnings)
