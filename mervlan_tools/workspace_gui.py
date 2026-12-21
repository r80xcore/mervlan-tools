"""Own one visible workspace, its SSH session, and the startup chooser.

The controller changes presentation/lifecycle only. No operational dispatch or
filesystem access belongs here. A remote session is acquired before replacing
an idle workspace; a failed/cancelled connection never replaces it.
"""
from . import app_log
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QWidget, QVBoxLayout, QDialog, QMessageBox
from . import VERSION
from .gui import Window, button, label, card
from .connection_gui import SavedWorkspaceDialog
from .desktop import RemoteDesktop


class StartupWindow(QWidget):
    exit_requested=Signal()

    def __init__(self, open_local, open_remote, local_allowed):
        super().__init__()
        self.setWindowTitle('MerVLAN Tools — Choose development host')
        self.resize(460, 335); self.setMinimumSize(420, 300)
        layout=QVBoxLayout(self); layout.setContentsMargins(22,20,22,20); layout.setSpacing(12)
        brand=label('MerVLAN','brand'); brand.setAlignment(Qt.AlignmentFlag.AlignCenter); layout.addWidget(brand)
        version=label('DEVELOPMENT TOOLS  /  '+VERSION,'sub'); version.setAlignment(Qt.AlignmentFlag.AlignCenter); layout.addWidget(version)
        layout.addSpacing(8)
        c=card(layout,'Choose development host','Open a host, then choose a MerVLAN checkout on the dashboard.')
        self.local_btn=button('Use this Ubuntu computer',open_local,True); c.addWidget(self.local_btn)
        self.local_btn.setEnabled(local_allowed)
        if not local_allowed: self.local_btn.setToolTip('Local operations require Ubuntu/Linux.')
        self.remote_btn=button('Choose SSH connection…',open_remote); c.addWidget(self.remote_btn)
        from . import support_gui
        c.addWidget(button('Logging and support…',lambda:support_gui.show()))
        layout.addStretch(); layout.addWidget(label('Opening a host does not contact routers.','sub'))

    def closeEvent(self,event):
        event.accept(); self.exit_requested.emit()


class WorkspaceController:
    def __init__(self, app, repo=None, profile=None, *, local_allowed=True):
        self.app=app; self.repo=repo; self.profile=profile; self.local_allowed=local_allowed
        self.active=None; self.pending=None; self.connecting=False; self.transitioning=False
        self.launcher=StartupWindow(self.open_local,self.open_remote,local_allowed)
        self.launcher.exit_requested.connect(self.exit_launcher)

    def start(self, mode='launcher'):
        if mode=='local' and self.local_allowed:
            QTimer.singleShot(0,self.open_local)
        elif mode=='remote':
            QTimer.singleShot(0,self.start_remote)
        else:
            self.launcher.show()

    def start_remote(self):
        if not self.open_remote(): self.launcher.show()

    def idle(self):
        window = self.active
        if self.connecting or self.transitioning:
            return False
        if window is None:
            return True
        if window.worker is not None or window._closing_remote:
            return False
        # A submitted action still owns the workspace between status polls.
        # A dead SSH session cannot poll and must be replaceable.
        return not window.router_actions_page.action or (window.remote and not window.backend.connected())

    def parent_window(self):
        return self.active if self.active is not None else self.launcher

    def _confirm_discard_draft(self, title, message):
        if self.active is None or self.active.draft_settings() == self.active.config:
            return True
        return QMessageBox.question(
            self.parent_window(), title, message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def open_local(self):
        if not self.local_allowed or not self.idle(): return False
        if self.active is not None and not self.active.remote: return True
        if not self._confirm_discard_draft('Switch workspace?',
            'Unsaved configuration changes will be discarded when switching to the local workspace. Continue?'):
            return False
        return self.replace('local')

    def reconnect(self):
        window = self.active
        if (not self.idle() or window is None or not window.remote
                or window._closing_remote or window.backend.connected()):
            return False
        # The chooser checks the entire saved profile, including its host pin,
        # before creating a fresh session. Never carry an operation across.
        return self.open_remote(reconnect_profile=window.backend.profile.copy())

    def open_remote(self, *, reconnect_profile=None):
        if not self.idle(): return False
        parent=self.parent_window()
        if not self._confirm_discard_draft('Switch workspace?',
            'Unsaved configuration changes will be discarded if the connection succeeds. Continue?'):
            return False
        adapter=None; self.connecting=True
        if self.active is not None: self.active._switch_pending=True
        try:
            dialog=SavedWorkspaceDialog(parent)
            if reconnect_profile is not None:
                dialog.setWindowTitle('Reconnect · Previous operations will not be repeated')
                dialog.connect_profile(reconnect_profile)
            if dialog.exec()!=QDialog.DialogCode.Accepted: return False
            adapter=dialog.connected_backend
            if adapter is None: raise RuntimeError('No connected remote session.')
        except Exception as exc:
            if adapter is not None: self.dispose_adapter(adapter)
            QMessageBox.critical(parent,'Remote workspace',str(exc)); return False
        finally:
            self.connecting=False
            if self.active is not None: self.active._switch_pending=False
            if 'dialog' in locals(): dialog.deleteLater()
        if not self.replace('remote',adapter):
            self.dispose_adapter(adapter); return False
        return True

    def disconnect(self):
        if not self.idle() or self.active is None or not self.active.remote: return False
        if not self._confirm_discard_draft('Disconnect workspace?',
            'Unsaved configuration changes will be discarded when disconnecting. Continue?'):
            return False
        return self.replace('launcher')

    def replace(self, mode, adapter=None):
        if not self.idle(): return False
        if self.active is None:
            self.show_workspace(mode,adapter); return True
        self.pending=(mode,adapter); self.transitioning=True
        # Window.closeEvent waits for the SSH worker before signalling closure.
        # Its existing worker guard disables operations during SSH shutdown.
        self.active.close()
        return True

    def show_workspace(self, mode, adapter=None):
        if mode=='launcher':
            self.launcher.show(); return
        try:
            if mode=='local':
                window=Window(self.repo,self.profile,open_remote=self.open_remote)
            else:
                window=Window(backend=adapter,desktop=RemoteDesktop(adapter.profile['name']),
                              open_remote=self.open_remote,
                              open_local=self.open_local if self.local_allowed else None,
                              disconnect=self.disconnect)
                window.reconnect_btn=button('Reconnect',self.reconnect,True)
                window.reconnect_btn.setToolTip('Open a fresh session using this saved connection. Check interrupted operations before retrying.')
                sidebar=window.disconnect_btn.parentWidget().layout()
                sidebar.insertWidget(sidebar.indexOf(window.disconnect_btn),window.reconnect_btn)
                window.workspace_buttons.append(window.reconnect_btn)
                window.reconnect_btn.setVisible(not adapter.connected())
                window.reconnect_btn.setEnabled(window.worker is None)
        except Exception as exc:
            if adapter is not None: self.dispose_adapter(adapter)
            self.launcher.show(); QMessageBox.critical(self.launcher,'MerVLAN Tools',str(exc)); return
        self.active=window
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose,True)
        window.workspace_closed.connect(self.workspace_closed)
        self.launcher.hide(); window.show()

    def workspace_closed(self):
        # Let the accepted close event finish before opening another top-level view.
        self.transitioning=True; QTimer.singleShot(0,self.finish_close)

    def finish_close(self):
        self.active=None; target=self.pending; self.pending=None; self.transitioning=False
        if target is None: self.app.quit()
        else: self.show_workspace(*target)

    def exit_launcher(self):
        if self.active is None and not self.connecting and not self.transitioning: self.app.quit()

    @staticmethod
    def dispose_adapter(adapter):
        # Only used on initialization failure, before the workspace owns a worker.
        try: adapter.close()
        except Exception: pass
