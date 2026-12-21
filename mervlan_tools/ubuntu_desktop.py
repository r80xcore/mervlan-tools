"""Opt-in user desktop entries for the extracted Ubuntu toolkit."""

import os
from pathlib import Path
import tempfile

from . import core

ENTRY_NAME = 'mervlan-tools-portable.desktop'


def register(parser):
    entry = parser.add_parser('desktop-entry', help='Create an optional user desktop launcher on Ubuntu')
    entry.add_argument('kind', choices=('shortcut', 'autostart'))
    entry.add_argument('--ack-desktop', action='store_true', help='Explicitly create this user desktop entry')


def field(value):
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise core.Refusal('Desktop entry paths must have no control characters.')
    return value.replace('\\', '\\\\')


def exec_path(path):
    # Exec has its own quoting rules after the desktop string is unescaped.
    value = str(path).replace('%', '%%')
    for char in '\\"$`':
        value = value.replace(char, '\\' + char)
    return '"' + field(value) + '"'


def create_entry(kind, acknowledged):
    if not acknowledged:
        raise core.Refusal('Explicit approval is required to create a desktop entry.')
    if kind == 'shortcut':
        folder = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'applications'
    elif kind == 'autostart':
        folder = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'autostart'
    else:
        raise core.Refusal('Choose shortcut or autostart.')
    if not folder.is_absolute():
        raise core.Refusal('The XDG desktop directory must be absolute.')
    launcher = core.TOOLS / 'launch-gui.sh'
    if not os.access(launcher, os.X_OK):
        raise core.Refusal('The extracted launcher must be executable.')
    icon = core.TOOLS / 'mervlan_tools/assets/service-link.png'
    icon_name = field(str(icon)) if icon.is_file() else 'applications-development'
    content = ('[Desktop Entry]\nType=Application\nName=MerVLAN Tools\n'
               f'Exec={exec_path(launcher)}\nIcon={icon_name}\n'
               'Terminal=false\nCategories=Utility;\n')
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = folder / ENTRY_NAME
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=folder, prefix='.mervlan-') as staged:
        staged.write(content)
        staged.flush()
        os.fsync(staged.fileno())
        try:
            os.link(staged.name, target)
        except FileExistsError as exc:
            raise core.Refusal(f'Desktop entry already exists and was preserved: {target}') from exc
    return {'status': 'created', 'kind': kind, 'path': str(target)}
