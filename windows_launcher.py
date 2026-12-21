"""Remote-only GUI entry point for the portable Windows executable.

No local MerVLAN operations, no daemon, no installer. Source and frozen builds
use the same Qt GUI and connection manager as Ubuntu.
"""
import os
import sys


def main():
    if sys.platform != 'win32':
        print('This launcher is for Windows. On Ubuntu, use tools.sh gui.', file=sys.stderr)
        return 3
    # PyInstaller windowed builds have no standard streams. Keep Python/Qt
    # diagnostics from crashing on writes; startup exceptions get a visible dialog.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, 'w', encoding='utf-8')
    if sys.stderr is None:
        sys.stderr = open(os.devnull, 'w', encoding='utf-8')
    try:
        from mervlan_tools import app_log
        app_log.start('desktop')
        from mervlan_tools.windows_startup import windows_prompt
        if sys.argv[1:] == ['--diagnostics']:
            from mervlan_tools.windows_startup import show_report
            return show_report()
        if sys.argv[1:] == ['--portable-ssh']:
            return 0 if windows_prompt(force=True) else 1
        # Setup is local and optional. A failed/declined setup still permits
        # editing a connection or selecting an existing trusted runtime.
        windows_prompt()
        from mervlan_tools.cli import launch_gui
        return launch_gui(remote=True)
    except Exception as exc:
        if 'app_log' in locals():
            app_log.emit(1,'app.startup_failed',exc=exc)
        import ctypes
        hint = ('Run this EXE with --diagnostics.' if getattr(sys,'frozen',False) else
                'Run Check-Windows.cmd for local diagnostics.')
        ctypes.windll.user32.MessageBoxW(None, str(exc)+'\n\n'+hint, 'MerVLAN Tools — startup error', 0x10)
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
