"""Local Qt diagnostics; no Qt import or display initialization required."""
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess

# Ubuntu/Debian package names for common missing SONAMEs. Unknown libraries
# are reported as such, never silently treated as satisfied.
PACKAGES = {
    'libxcb-cursor.so.0':'libxcb-cursor0', 'libxkbcommon-x11.so.0':'libxkbcommon-x11-0',
    'libxcb-xinerama.so.0':'libxcb-xinerama0', 'libxcb-icccm.so.4':'libxcb-icccm4',
    'libxcb-image.so.0':'libxcb-image0', 'libxcb-keysyms.so.1':'libxcb-keysyms1',
    'libxcb-render-util.so.0':'libxcb-render-util0', 'libxcb-xkb.so.1':'libxcb-xkb1',
    'libxcb-randr.so.0':'libxcb-randr0', 'libxcb-shape.so.0':'libxcb-shape0',
    'libxcb-xfixes.so.0':'libxcb-xfixes0', 'libxcb-sync.so.1':'libxcb-sync1',
    'libxcb-util.so.1':'libxcb-util1', 'libxcb.so.1':'libxcb1',
    'libEGL.so.1':'libegl1', 'libGL.so.1':'libgl1', 'libxkbcommon.so.0':'libxkbcommon0',
    'libX11-xcb.so.1':'libx11-xcb1', 'libX11.so.6':'libx11-6',
    'libfontconfig.so.1':'libfontconfig1', 'libdbus-1.so.3':'libdbus-1-3',
    'libwayland-client.so.0':'libwayland-client0', 'libwayland-cursor.so.0':'libwayland-cursor0',
    'libwayland-egl.so.1':'libwayland-egl1', 'libGLX.so.0':'libglx0',
}


def missing_from_ldd(text):
    return sorted(set(re.findall(r'^\s*(\S+)\s+=>\s+not found\s*$',text,re.M)))


def platform_choice():
    explicit = os.environ.get('QT_QPA_PLATFORM','')
    if explicit: return explicit.split(';')[0].split(':')[0]
    if os.name == 'nt': return 'windows'
    if os.environ.get('WAYLAND_DISPLAY') and (os.environ.get('XDG_SESSION_TYPE')=='wayland' or not os.environ.get('DISPLAY')): return 'wayland'
    return 'xcb'


def gui_environment(libraries_only=False):
    spec=importlib.util.find_spec('PySide6')
    selected=platform_choice()
    r={'platform':selected,'display':bool(os.environ.get('DISPLAY')), 'wayland_display':bool(os.environ.get('WAYLAND_DISPLAY')), 'ready':False,'missing_libraries':[],'suggested_packages':[]}
    if not spec or not spec.submodule_search_locations:
        r['error']=('Optional PySide6 is not installed. Run Prepare-Windows.cmd.' if os.name=='nt' else 'Optional PySide6 is not installed. Run sh setup-ubuntu.sh --gui.'); return r
    if os.name == 'nt' and selected=='windows':
        # Windows has no X11, Wayland or ldd. Qt performs native DLL/plugin
        # loading at startup; a successful preflight is not a rendering test.
        r.update(ready=True, note='Windows Qt available; native platform loading is confirmed only at launch.')
        return r
    if not libraries_only and selected=='xcb' and not r['display']:
        r['error']='No X11 DISPLAY. Launch from a desktop session, or use the CLI.'; return r
    if not libraries_only and selected.startswith('wayland') and not r['wayland_display']:
        r['error']='No Wayland display. Launch from a desktop session, or use the CLI.'; return r
    if selected in ('offscreen','minimal') and not libraries_only:
        r.update(ready=True, note='Explicit test platform; no visible desktop window expected.'); return r
    plugin = 'libqxcb.so' if selected=='xcb' else 'libqwayland.so' if selected.startswith('wayland') else None
    if not plugin:
        r['error']='Selected Qt platform is not covered by the desktop preflight.'; return r
    path=Path(next(iter(spec.submodule_search_locations)))/'Qt/plugins/platforms'/plugin
    r['plugin']=str(path)
    if not path.is_file(): r['error']='Qt platform plugin not found.'; return r
    if not shutil.which('ldd'): r['error']='ldd is required for local GUI dependency diagnosis.'; return r
    try: check=subprocess.run(['ldd',str(path)],text=True,capture_output=True,timeout=20)
    except (OSError,subprocess.SubprocessError) as exc: r['error']=str(exc); return r
    missing=missing_from_ldd(check.stdout+'\n'+check.stderr)
    r.update(missing_libraries=missing, suggested_packages=sorted({PACKAGES[x] for x in missing if x in PACKAGES}), unmapped_libraries=[x for x in missing if x not in PACKAGES])
    if missing: r['error']='Qt platform libraries missing: '+', '.join(missing)
    elif check.returncode: r['error']='ldd could not verify the platform plugin.'
    else: r.update(ready=True,note='Library preflight passed; desktop access is confirmed only by launching Qt.')
    return r


def advice(result):
    text=result.get('error','GUI dependency preflight passed.')
    if result.get('suggested_packages'): text+='\nUbuntu/Debian: sudo apt install '+' '.join(result['suggested_packages'])
    if result.get('unmapped_libraries'): text+='\nAdditional unmapped libraries require manual diagnosis.'
    return text
