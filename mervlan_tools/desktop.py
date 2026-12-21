"""Local desktop services, separate from operational execution.

The shared window consumes this adapter for file selection, folder opening and
client-local preferences. Future remote browsing must provide its own adapter;
never pass server paths into native Windows file dialogs.
"""
import os
import shutil
from PySide6.QtCore import QSettings, QUrl, QProcess
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog

from . import core


def windows_app_id():
    """Keep the Windows taskbar from grouping the source launcher with Python."""
    import ctypes
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            ctypes.c_wchar_p('MerVLAN.Tools.Desktop'))
    except (AttributeError, OSError):
        pass


def application_icon():
    import sys
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QStyle
    suffix = 'ico' if sys.platform == 'win32' else 'png'
    path = core.TOOLS / 'mervlan_tools' / 'assets' / f'service-link.{suffix}'
    icon = QIcon(str(path))
    if icon.isNull():
        return QApplication.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
    return icon


class PatchExport:
    def save_log(self, parent, filename, text):
        from PySide6.QtWidgets import QMessageBox
        path = QFileDialog.getSaveFileName(parent, 'Save private log excerpt', filename, 'Logs (*.log)')[0]
        if path:
            try:
                with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
                               'w', encoding='utf-8', newline='') as stream:
                    stream.write(text)
            except OSError as exc:
                QMessageBox.warning(parent, 'Log not saved', str(exc))

    def save_patch(self, parent, text):
        from PySide6.QtWidgets import QMessageBox
        path = QFileDialog.getSaveFileName(parent, 'Save documentation patch', 'mervlan-docs.patch', 'Patch (*.patch)')[0]
        if path:
            try:
                with open(path, 'x', encoding='utf-8', newline='') as stream:
                    stream.write(text)
            except OSError as exc:
                QMessageBox.warning(parent, 'Patch not saved', str(exc))


class LocalDesktop(PatchExport):
    def preferences(self):
        return QSettings(str(core.config_path().with_name('window.ini')), QSettings.Format.IniFormat)

    def save_preferences(self, settings, geometry, last_directory):
        core.private_dir(core.config_path().parent)
        settings.setValue('geometry', geometry)
        settings.setValue('lastArchiveDirectory', last_directory)
        settings.sync()

    def choose_directory(self, parent, title, start):
        return QFileDialog.getExistingDirectory(parent, title, start)

    def choose_file(self, parent, title, start, file_filter=''):
        return QFileDialog.getOpenFileName(parent, title, start, file_filter)[0]

    def choose_candidate_file(self, parent):
        return self.choose_file(parent, 'Select different file', '')

    def choose_save_file(self, parent, title, start, file_filter):
        return QFileDialog.getSaveFileName(parent, title, start, file_filter)[0]

    def open_folder(self, parent, directory):
        # XFCE's MIME association can incorrectly route directory URLs to an
        # archive manager. Prefer its installed file manager explicitly.
        if not os.path.isdir(directory):
            return False
        desktop = (os.environ.get('XDG_CURRENT_DESKTOP', '') + ':' + os.environ.get('DESKTOP_SESSION', '')).lower()
        thunar = shutil.which('thunar')
        if thunar and ('xfce' in desktop or 'xubuntu' in desktop or not desktop.strip(':')):
            started, _ = QProcess.startDetached(thunar, [directory])
            return started
        return QDesktopServices.openUrl(QUrl.fromLocalFile(directory.rstrip('/') + '/'))

    def open_archive(self, parent, filename):
        return QDesktopServices.openUrl(QUrl.fromLocalFile(filename))


class RemoteDesktop(PatchExport):
    """Client-local window preferences; never open a server path on the client."""
    def __init__(self, profile_name):
        from .remote_client import client_root, private_directory, profile_name as validated_name
        self.root = private_directory(client_root())
        self.name = validated_name(profile_name)

    def preferences(self):
        return QSettings(str(self.root / ('window-'+self.name+'.ini')), QSettings.Format.IniFormat)

    def save_preferences(self, settings, geometry, last_directory):
        settings.setValue('geometry', geometry)
        settings.sync()

    def choose_directory(self, *args): return ''
    def choose_file(self, *args): return ''
    def choose_candidate_file(self, parent):
        return QFileDialog.getOpenFileName(parent, 'Select different file on this computer', '')[0]

    def choose_download_file(self, parent, suggested):
        return QFileDialog.getSaveFileName(parent, 'Save reviewed private artifact', suggested)[0]

    def choose_save_file(self, *args): return ''
    def open_folder(self, *args): return False
    def open_archive(self, *args): return False
