"""MerVLAN desktop interface. Operations and path selection use adapters."""
from . import app_log
import json
from time import monotonic
from PySide6.QtCore import Qt, QThread, Signal, Slot, QTimer
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QHBoxLayout,QVBoxLayout,
    QFormLayout,QLabel,QPushButton,QFrame,QLineEdit,QComboBox,QMessageBox,
    QPlainTextEdit,QStackedWidget,QListWidget,QListWidgetItem,QProgressBar,QScrollArea,
    QDialog,QDialogButtonBox,QInputDialog,QSizePolicy,QTreeWidget,QTreeWidgetItem,QHeaderView,QGridLayout,QCheckBox,QTabWidget)
from . import VERSION
from .remote_client import OutcomeUnknown

STYLE = '''
QWidget { background:#151b23; color:#e4edf4; font-family:"DejaVu Sans"; font-size:13px; }
QMainWindow { background:#151b23; }
QFrame#sidebar {background:#111820; border-right:1px solid #293847;}
QFrame#card {background:#1b2631; border:1px solid #344556; border-radius:8px;}
QLabel {background:transparent;}
QCheckBox {background:transparent; spacing:6px;}
QCheckBox:disabled {color:#8296a7;}
QCheckBox::indicator {width:13px;height:13px;border:1px solid #89adc5;border-radius:3px;background:#111922;}
QCheckBox::indicator:checked {background:#65cef2;border:2px solid #c7efff;}
QCheckBox::indicator:disabled {border-color:#495a69;}
QLabel#brand {font-size:23px; font-weight:700; color:#65c7e9;}
QLabel#heading {font-size:24px; font-weight:700; color:#f1f5fa;}
QLabel#sub {color:#b4c3d0; font-size:12px;}
QLabel#section {font-size:16px; font-weight:700; color:#8bd5ed;}
QLabel#status {color:#78d6a5; font-weight:600;}
QLabel#warning {color:#e8bc79;}
QLabel#failure {color:#ffacac;}
QListWidget {background:#111820; border:0; outline:0; padding:0;}
QListWidget::item {font-size:12px; padding:9px 9px; margin:2px 0; border-radius:5px; color:#c0cfda;}
QListWidget::item:selected {background:#223b4b; color:#a3e6f8; border-left:3px solid #4bb7d8;}
QListWidget::item:hover:!selected {background:#202a35;}
QPushButton {background:#253645; border:1px solid #3c5264; padding:8px 11px; border-radius:5px; color:#e4edf5; font-weight:600;}
QPushButton:hover {background:#315064; border-color:#64bddb;}
QPushButton#primary {background:#17627d; border:1px solid #4aabc9; color:white;}
QPushButton#primary:hover {background:#237e9b;}
QPushButton:disabled, QPushButton#primary:disabled {background:#202a32; color:#788895; border-color:#2a3843;}
QLineEdit,QComboBox,QPlainTextEdit {background:#111922; border:1px solid #3a4b5c; border-radius:4px; padding:7px; selection-background-color:#327f9b;}
QLineEdit:focus,QComboBox:focus {border:1px solid #59b8d5;}
QLineEdit:disabled,QComboBox:disabled {color:#8495a3; background:#18222c;}
QComboBox QAbstractItemView {background:#1b2631; selection-background-color:#22546a;}
QPlainTextEdit {font-family:monospace; font-size:12px;}
QProgressBar {background:#111922;border:1px solid #344556;border-radius:4px;text-align:center; min-height:10px; max-height:10px;}
QProgressBar::chunk {background:#4bb7d8; border-radius:3px;}
QScrollArea {border:0; background:transparent;}
QScrollBar:vertical {background:#111922; width:10px; margin:0; border-radius:5px;}
QScrollBar:horizontal {background:#111922; height:10px; margin:0; border-radius:5px;}
QScrollBar::handle {background:#405b6e; border-radius:4px; min-height:25px; min-width:25px;}
QScrollBar::handle:hover {background:#5e8ba0;}
QScrollBar::add-line,QScrollBar::sub-line {height:0; width:0; border:0;}
QScrollBar::add-page,QScrollBar::sub-page {background:transparent;}
QTreeWidget {background:#111922; border:1px solid #344556; border-radius:4px; alternate-background-color:#1b2631;}
QHeaderView::section {background:#253645; color:#e4edf4; padding:5px; border:0;}
QTreeWidget#deployment-files::item { min-height:24px; }
QTreeWidget#deployment-files::indicator, QCheckBox#fixture-restore::indicator {
    width:17px; height:17px; border:2px solid #d5efff; border-radius:3px; background:#101923;
}
QTreeWidget#deployment-files::indicator:checked, QCheckBox#fixture-restore::indicator:checked {
    background:#76dbff; border-color:#effaff;
}
QTreeWidget#deployment-files::indicator:hover, QCheckBox#fixture-restore::indicator:hover {
    border-color:#ffffff;
}
QTreeWidget#deployment-files::indicator:disabled, QCheckBox#fixture-restore::indicator:disabled {
    border-color:#8399a8;
}
QLabel#deployment-resize { color:#bcd3e2; background:#273847; border:1px solid #405b6c; border-radius:3px; padding:3px; }
QLabel#deployment-resize:hover, QLabel#deployment-resize:focus { border-color:#76dbff; }
QToolTip {color:#e4edf4; background:#263b4b; border:1px solid #4b8195;}
'''

class Worker(QThread):
    result=Signal(object)
    failed=Signal(str)
    progress=Signal(str)
    def __init__(self,fn,with_progress=False):
        super().__init__(); self.fn=fn; self.with_progress=with_progress
    def run(self):
        start=monotonic()
        context=getattr(self,'log_context',{})
        app_log.emit(2,'worker.start',**context)
        try:
            result=self.fn(self.progress.emit) if self.with_progress else self.fn()
            status=str(result.get('status','')).lower() if isinstance(result,dict) else ''
            failed=status in ('failure','failed','error','unknown','partial','incomplete','refused','stale','unavailable')
            app_log.emit(1 if failed else 2,'worker.failed' if failed else 'worker.complete',
                         **context,duration_ms=int((monotonic()-start)*1000),reason=status)
            self.result.emit(result)
        except Exception as exc:
            app_log.emit(1,'worker.failed',**context,exc=exc,duration_ms=int((monotonic()-start)*1000))
            self.failed.emit(('OUTCOME UNKNOWN — ' if isinstance(exc,OutcomeUnknown) else '') + str(exc))


def label(text,name='',wrap=True):
    w=QLabel(text); w.setObjectName(name); w.setTextFormat(Qt.TextFormat.PlainText)
    w.setWordWrap(wrap); w.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if wrap: w.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
    return w


def button(text,fn,primary=False):
    b=QPushButton(text); b.clicked.connect(fn)
    if primary: b.setObjectName('primary')
    return b


def card(parent,heading,subtitle=''):
    f=QFrame(); f.setObjectName('card'); lay=QVBoxLayout(f)
    lay.setContentsMargins(15,13,15,13); lay.setSpacing(9)
    lay.addWidget(label(heading,'section'))
    if subtitle: lay.addWidget(label(subtitle,'sub'))
    parent.addWidget(f); return lay


def form_layout(parent):
    form=QFormLayout(); form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setHorizontalSpacing(12); form.setVerticalSpacing(9); parent.addLayout(form); return form


def detail_dialog(parent,title,text):
    dialog=QDialog(parent); dialog.setWindowTitle(title); dialog.resize(670,440)
    lay=QVBoxLayout(dialog); box=QPlainTextEdit(); box.setReadOnly(True); box.setPlainText(text); lay.addWidget(box)
    row=QHBoxLayout(); row.addWidget(button('Copy',lambda:QApplication.clipboard().setText(text))); row.addStretch(); row.addWidget(button('Close',dialog.accept)); lay.addLayout(row)
    dialog.exec()


class FileListResizeHandle(QLabel):
    """Resize the table independently inside the scrollable deployment page."""

    def __init__(self, tree):
        super().__init__('Drag to resize file list')
        self.tree = tree
        self.drag_origin = None
        self.setObjectName('deployment-resize')
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip('Drag up or down. With focus, use the Up and Down arrow keys.')

    def resize_list(self, height):
        self.tree.setFixedHeight(max(160, min(1600, height)))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_origin = (event.globalPosition().y(), self.tree.height())
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag_origin is not None:
            start, height = self.drag_origin
            self.resize_list(height + round(event.globalPosition().y() - start))
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_origin = None
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.resize_list(self.tree.height() + (40 if key == Qt.Key.Key_Down else -40))
            event.accept()
        else:
            super().keyPressEvent(event)


class AuditItem(QTreeWidgetItem):
    def __lt__(self, other):
        column=self.treeWidget().sortColumn()
        if column==3:
            left=self.data(0,Qt.ItemDataRole.UserRole); right=other.data(0,Qt.ItemDataRole.UserRole)
            if left and right:return left['bytes'] < right['bytes']
        return self.text(column) < other.text(column)


class Window(QMainWindow):
    workspace_closed=Signal()

    def __init__(self,repo=None,profile=None,*,backend=None,desktop=None,open_remote=None,open_local=None,disconnect=None):
        super().__init__(); self.worker=None
        self._handling_terminal = False
        self._finish_pending = False
        if (backend is None) != (desktop is None):
            raise ValueError('Provide both operational and desktop adapters, or neither.')
        if backend is None:
            from .backend import LocalBackend
            from .desktop import LocalDesktop
            backend,desktop=LocalBackend(repo,profile),LocalDesktop()
        elif repo is not None or profile is not None:
            raise ValueError('Invocation overrides belong to the supplied backend.')
        self.backend=backend; self.desktop=desktop
        self.remote=getattr(backend,"remote_mode",False) is True
        self.open_remote=open_remote; self.remote_blocked=[]; self.create_buttons={}; self._closing_remote=False; self.pending_operation=None
        self._close_notified=False; self.workspace_buttons=[]
        self.setWindowTitle('MerVLAN Tools  |  v'+VERSION+('  |  '+backend.host_label if self.remote else ''));  self.setMinimumSize(720,460)
        screen=self.screen().availableGeometry(); self.resize(min(1120,screen.width()),min(760,screen.height()))
        self.config=self.backend.load_config(); self.configuration_paths=self.backend.configuration_paths(); self.fields={}; self.browse_buttons={}; self._action_buttons=[]
        self.current_context={}; self.profile_available=False; self.last_result=None; self.last_light=None; self.last_file=None; self.result_error=None
        self.settings=self.desktop.preferences()
        self.last_directory=self.settings.value('lastArchiveDirectory','',type=str)
        self.audit_browse_directory='' if self.remote else self.last_directory; self.audit_refresh_pending=False; self.workspace_refresh_pending=False; self.audit_buttons=[]
        geometry=self.settings.value('geometry')
        if geometry is not None: self.restoreGeometry(geometry)
        root=QWidget(); self.setCentralWidget(root); layout=QHBoxLayout(root); layout.setContentsMargins(0,0,0,0); layout.setSpacing(0)
        sidebar=QFrame(); sidebar.setObjectName('sidebar'); sidebar.setFixedWidth(218); sl=QVBoxLayout(sidebar); sl.setContentsMargins(13,20,13,14)
        sl.addWidget(label('MerVLAN','brand')); sl.addWidget(label('DEVELOPMENT TOOLS  /  '+VERSION,'sub')); sl.addSpacing(15)
        from .navigation_gui import Navigation
        self.nav=Navigation()
        sl.addWidget(self.nav,1); self.mode_status=label('●  REMOTE WORKSPACE' if self.remote else '●  LOCAL WORKSPACE','status'); sl.addWidget(self.mode_status)
        if self.remote:
            sl.addWidget(label(backend.host_label,'sub'))
            if open_local:
                self.local_btn=button('Switch to local',open_local); sl.addWidget(self.local_btn); self.workspace_buttons.append(self.local_btn)
            if self.open_remote:
                self.remote_btn=button('Switch server…',self.open_remote); sl.addWidget(self.remote_btn); self.workspace_buttons.append(self.remote_btn)
            self.disconnect_btn=button('Disconnect',disconnect or self.close); sl.addWidget(self.disconnect_btn); self.workspace_buttons.append(self.disconnect_btn)
        elif self.open_remote:
            self.remote_btn=button('Switch to remote…',self.open_remote); sl.addWidget(self.remote_btn); self.workspace_buttons.append(self.remote_btn)
        layout.addWidget(sidebar)
        main=QWidget(); ml=QVBoxLayout(main); ml.setContentsMargins(20,18,20,13); ml.setSpacing(9); layout.addWidget(main,1)
        header=QHBoxLayout(); self.title=label('Dashboard','heading'); header.addWidget(self.title,1); header.addWidget(button('Checkouts',self.show_checkouts)); self.refresh_btn=button('Refresh',self.reload_workspace); header.addWidget(self.refresh_btn); ml.addLayout(header)
        self.context_line=label('Inspecting '+('remote' if self.remote else 'local')+' configuration…','sub'); ml.addWidget(self.context_line)
        self.stack=QStackedWidget(); ml.addWidget(self.stack,1)
        self.progress=QProgressBar(); self.progress.setRange(0,0); self.progress.setTextVisible(False); self.progress.hide(); ml.addWidget(self.progress)
        self.footer=label('Connected to Ubuntu' if self.remote else 'Ready','sub'); ml.addWidget(self.footer)
        self.activity=label('No recent operation','sub')
        self.activity.hide()
        self.activity.setMaximumHeight(42)
        progress_row=QHBoxLayout()
        progress_row.addWidget(self.activity,1)
        self.elapsed=label('', 'sub',False)
        progress_row.addWidget(self.elapsed)
        ml.insertLayout(3,progress_row)
        self.runtime=QTimer(self)
        self.runtime.setInterval(1000)
        self.runtime.timeout.connect(self.update_elapsed)
        self.elapsed.hide()
        self.offline=label('Connection lost. Reconnect and review unfinished operations before retrying.','warning')
        self.offline.hide()
        ml.insertWidget(2,self.offline)
        from .history_gui import Journal
        self.journal=Journal(self)
        ml.insertWidget(2,self.journal.notice)
        self.page('Dashboard',self.overview)
        self.page('Diagnostics',self.diagnostics)
        self.page('Archives',self.archives)
        self.page('Files & Deploy', self.deployment)
        self.page('Router Actions', self.build_router_actions)
        self.page('Backups',self.backups)
        self.page('Release',self.release_preparation)
        self.page('Settings',self.configuration)
        self.page('Tests', self.build_tests)
        self.page('Logs', self.router_actions_page.build_logs)
        from . import history_gui
        self.recent_ops=button('Operation history…',lambda:history_gui.history(self))
        sl.insertWidget(4,self.recent_ops)
        from . import support_gui
        sl.insertWidget(5,button('Logging and support…',lambda:support_gui.show(self)))
        sl.insertWidget(6,button('App diagnostics…',lambda:history_gui.diagnostics(self)))
        self.router_actions_page.on_status = self.action_progress
        self.nav.currentRowChanged.connect(self.navigate); self.nav.setCurrentRow(0); self.refresh()

    def update_elapsed(self):
        seconds=int(monotonic()-self.started_at)
        self.elapsed.setText(f'{seconds//60:02d}:{seconds%60:02d}')

    def action_pending(self):
        return bool(getattr(getattr(self,'router_actions_page',None),'action',None))

    def action_progress(self,text):
        self.activity.setText(text)
        self.activity.setToolTip(text)
        self.activity.setVisible(bool(self.router_actions_page.action))

    def page(self,name,fn):
        self.nav.add(name)
        scroll=QScrollArea(); scroll.setWidgetResizable(True); scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        content=QWidget(); l=QVBoxLayout(content); l.setContentsMargins(0,3,7,3); l.setSpacing(12); fn(l)
        l.addStretch()
        scroll.setWidget(content); self.stack.addWidget(scroll)

    def navigate(self,i):
        app_log.emit(3,'ui.page',page=i)
        if i>=0:
            if i==3:
                self.follow_up.update()
            self.stack.setCurrentIndex(i); self.title.setText(self.nav.item(i).text().replace('&&','&'))
            if self.nav.item(i).text() == 'Tests' and self.tests_panel.scan.isEnabled() and not self.tests_panel.catalog:
                self.tests_panel.discover()
            if self.nav.item(i).text() == 'Backups' and hasattr(self, 'router_backups_panel'):
                self.router_backups_panel.ensure_local_loaded()

    def show_checkouts(self):
        self.nav.setCurrentRow(0)
        self.stack.widget(0).verticalScrollBar().setValue(0)
        self.picker.search.setFocus()
        self.picker.search.selectAll()

    def overview(self,l):
        from .checkout_gui import CheckoutPicker
        self.picker = CheckoutPicker(self, l)
        self.scan_pending = False
        actions = QHBoxLayout()
        for name, index in [('Files & Deploy',3), ('Diagnostics',1), ('Router Actions',4), ('Tests',8)]:
            actions.addWidget(button(name.replace('&','&&'), lambda checked=False, i=index: self.nav.setCurrentRow(i)))
        l.addLayout(actions)
        top=card(l,'Active workspace')
        from . import workspace_inspection_gui,records_gui
        workspace_inspection_gui.build(self,top)
        self.history_button=button('History…',lambda:records_gui.history(self))
        actions.addWidget(self.history_button)
        self.home_devices=label('Load devices to review trust and the most recent comparisons.','sub')
        devices=QHBoxLayout()
        devices.addWidget(self.home_devices,1)
        self.home_load=button('Load devices',self.load_router_targets)
        self.home_compare=button('Compare pinned devices',self.compare_pinned)
        self.home_compare.setToolTip('Read file hashes and metadata from every pinned device. No files are changed.')
        devices.addWidget(self.home_load)
        devices.addWidget(self.home_compare)
        top.addLayout(devices)
        self.home_recent=label('', 'sub')
        top.addWidget(self.home_recent)
        self.observed={}

        self.repo_status=label('Not checked'); top.addWidget(self.repo_status)
        self.profile_status=label('Not checked'); top.addWidget(self.profile_status)
        c=card(l,'Environment details')
        self.details=label('Not checked'); c.addWidget(self.details)
        from .history_gui import diagnostics
        c.addWidget(button('Application diagnostics and report…',lambda:diagnostics(self)))
        c.addWidget(button('Copy diagnostic JSON',lambda:QApplication.clipboard().setText(json.dumps({k:v for k,v in self.current_context.items() if k!='hosts'},indent=2,ensure_ascii=True))))

    def build_tests(self, layout):
        from .testing_gui import TestPanel
        self.tests_panel = TestPanel(self, layout)

    def build_router_actions(self, layout):
        from .router_actions_gui import RouterActionsPage
        self.router_actions_page = RouterActionsPage(self, layout)

    def release_preparation(self, layout):
        panel = card(layout, 'Release documentation',
                     'Current guides keep main unchanged. Preview a new branch for the expandable dev examples in README.md and docs/HELP.md. Older single-branch guides use their original preview rules.')
        form = form_layout(panel)
        self.docs_branch = QLineEdit()
        self.docs_branch.setMaxLength(41)
        self.docs_branch.setPlaceholderText('test/rc3')
        self.docs_branch.textChanged.connect(self.update_action_state)
        form.addRow('Preview branch', self.docs_branch)
        presets = QHBoxLayout()
        panel.addLayout(presets)
        presets.addWidget(button('Use checkout branch', lambda: self.docs_branch.setText(
            self.current_context.get('branch', '') if self.current_context.get('branch') != '(detached HEAD)' else '')))
        presets.addWidget(button('Check dev defaults', lambda: self.docs_branch.setText('dev')))
        self.docs_preview = button('Preview changes…', self.preview_docs, True)
        self.docs_preview.setToolTip('Show the unified documentation diff without writing files.')
        panel.addWidget(self.docs_preview)
        available = not self.remote or self.backend.supports('docs.preview')
        self.docs_status = label(
            'Preview requires a v0.008 or newer Ubuntu session.' if not available else
            'Review a unified diff from the Ubuntu checkout.' if self.remote else
            'Reviewed changes can be saved as a private two-document fixture ZIP.', 'sub')
        panel.addWidget(self.docs_status)
        checklist = card(layout, 'Release review', 'Preview does not write to the checkout or publish to GitHub.')
        checklist.addWidget(label('Review install, tarball, ordinary update, integrated repair, emergency repair and device mapper examples. Verify archive folder names for custom branches.'))
        checklist.addWidget(button('Open focused tests', lambda: self.nav.setCurrentRow(8)))
        checklist.addWidget(label('Before distribution, verify tracked executable modes and the published codeload archive against the intended commit. These checks are manual.', 'sub'))

    def preview_docs(self):
        if self.draft_settings() != self.config:
            QMessageBox.information(self, 'Unsaved settings', 'Save the configuration before previewing documentation.')
            return
        branch = self.docs_branch.text()
        self.start('Reading documentation references', lambda: self.backend.preview_docs(self.config, branch),
                   self.show_docs_preview)

    def show_docs_preview(self, result):
        checkout = result['checkout']
        summary = (f"{checkout['repo']}\n{checkout['branch']} · {checkout['head']}\n"
                   f"{result['source_branch']} → {result['branch']} · review {result['id']}")
        changed = result['status'] == 'preview'
        status = 'Documentation preview ready' if changed else 'Examples already use ' + result['branch']
        self.docs_status.setText(status)
        self.footer.setText(status)
        dialog = QDialog(self)
        dialog.setWindowTitle('Review documentation references')
        dialog.resize(780, 500)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label(summary, 'sub'))
        layout.addWidget(label(f"{result['diff'].count('@@ -')} changed lines · README.md and docs/HELP.md", 'section'))
        diff = QPlainTextEdit()
        diff.setReadOnly(True)
        diff.setPlainText(result['diff'] if changed else 'No changes.')
        tabs = QTabWidget()
        tabs.addTab(diff, 'Full patch')
        for part in result['diff'].split('--- a/')[1:]:
            name = part.splitlines()[0]
            page = QPlainTextEdit()
            page.setReadOnly(True)
            page.setPlainText('--- a/' + part)
            tabs.addTab(page, name)
        layout.addWidget(tabs)
        actions = QHBoxLayout()
        if changed:
            actions.addWidget(button('Copy diff', lambda: QApplication.clipboard().setText(result['diff'])))
            actions.addWidget(button('Save patch…', lambda: self.desktop.save_patch(dialog, result['diff'])))
        actions.addStretch()
        close = button('Close', dialog.reject)
        actions.addWidget(close)
        close.setDefault(True)
        if changed and not self.remote:
            actions.addWidget(button('Create private fixture ZIP', dialog.accept))
        layout.addLayout(actions)
        if dialog.exec() == QDialog.DialogCode.Accepted and changed and not self.remote:
            self.pending_operation = ('Creating private documentation fixture',
                lambda: self.backend.apply_docs_fixture(self.config, result['branch'], result['id']),
                self.show_docs_fixture)

    def show_docs_fixture(self, result):
        status = 'Documentation fixture ready'
        self.footer.setText(status)
        self.docs_status.setText(status + '\n' + result.get('fixture', 'Examples already use the selected branch.'))
        detail_dialog(self, status, json.dumps(result, indent=2))

    def deployment(self, layout):
        panel = card(layout, 'Compare and deploy')
        panel.setSpacing(6)
        panel.setContentsMargins(12,9,12,10)
        self.deploy_info = label(self.deployment_scope_text(), 'sub')
        panel.insertWidget(1,self.deploy_info)
        devices = QHBoxLayout()
        devices.addWidget(label('Device', 'sub', wrap=False))
        self.deploy_devices = QComboBox()
        self.deploy_devices.setPlaceholderText('Load configured devices')
        self.deploy_devices.setToolTip('Choose the exact device for comparison, backup and staging.')
        devices.addWidget(self.deploy_devices, 1)
        self.deploy_load_devices = button('Load devices', self.load_router_targets)
        self.deploy_load_devices.setToolTip('Read the configured device list and Ubuntu trust records without connecting to a router.')
        devices.addWidget(self.deploy_load_devices)
        panel.addLayout(devices)
        self.deploy_filter = QLineEdit()
        self.deploy_filter.setPlaceholderText('Filter files or status')
        panel.addWidget(self.deploy_filter)
        self.deploy_filter.setMinimumWidth(90)
        self.deploy_tree = QTreeWidget()
        self.deploy_tree.setObjectName('deployment-files')
        self.deploy_tree.setHeaderLabels(['File', 'Status', 'Checkout', 'Installed',
                                          'Local B', 'Router B'])
        self.deploy_tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.deploy_tree.setFixedHeight(210)
        header = self.deploy_tree.header()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column, width in enumerate((188, 152, 124, 114, 94, 94)):
            self.deploy_tree.setColumnWidth(column, width)
        panel.addWidget(self.deploy_tree)
        self.deploy_resize = FileListResizeHandle(self.deploy_tree)
        panel.addWidget(self.deploy_resize)
        from . import comparison_gui
        comparison_gui.install(self,panel)
        self.deploy_filter.textChanged.connect(self.filter_deployment)
        self.deploy_selection_status = label('', 'sub')
        panel.addWidget(self.deploy_selection_status)
        for signal in (self.deploy_tree.itemCollapsed,self.deploy_tree.itemExpanded):
            signal.connect(lambda *_: comparison_gui.summary(self))
        buttons = QGridLayout()
        panel.addLayout(buttons)
        advanced = QWidget()
        extra = QGridLayout(advanced)
        extra.setContentsMargins(0,0,0,0)
        self.deploy_controls = {}
        for index, (title, op, callback, tip) in enumerate((
                ('Compare', 'deployment.compare', self.compare_deployment,
                 'Read file hashes, metadata and script versions from the selected router. This makes no changes.'),
                ('Select modified', 'select', self.check_deployment_differences,
                 'Select visible content changes only, or all visible checkout files in rehearsal.'),
                ('Review file diff…', 'deployment.diff', self.diff_deployment,
                 'Show the text differences for the highlighted file. This makes no changes.'),
                ('Review checked files…', 'deployment.plan', self.plan_deployment,
                 'Review exact selected paths, hashes and metadata for backup and staging. This makes no changes.'),
                ('Back up originals…', 'deployment.backup', self.backup_deployment,
                 'Save and verify original and candidate bytes in private data on Ubuntu. Router files stay in place.'),
                ('Stage to router scratch…', 'deployment.stage', self.stage_deployment,
                 'Copy verified candidate files into a unique router scratch directory without activating them.'))):
            control = button(title, callback)
            control.setToolTip(tip)
            self.deploy_controls[op] = control
            if index==0:
                devices.addWidget(control)
            elif index<3:
                buttons.addWidget(control,0,index-1)
            else:
                extra.addWidget(control,(index-3)//2,(index-3)%2)
        self.deploy_replace_live = button('Replace checked files…', self.replace_checked_live)
        self.deploy_restore_live = button('Restore from backup…', self.choose_live_restore)
        self.deploy_alternate = button('Select different file…', self.choose_deployment_alternate)
        from .deploy_run_gui import FollowUp
        self.follow_up = FollowUp(self,panel)
        live = QHBoxLayout()
        panel.addLayout(live)
        self.deploy_replace_live.setObjectName('primary')
        live.addWidget(self.deploy_replace_live,1)
        live.addWidget(self.deploy_restore_live)
        more=button('Advanced…',lambda:advanced.setVisible(not advanced.isVisible()))
        live.addWidget(more)
        extra.addWidget(self.deploy_alternate,1,1)
        panel.addWidget(advanced)
        advanced.hide()
        if not self.remote:
            extra_box=QVBoxLayout()
            extra.addLayout(extra_box,2,0,1,2)
            fixture = card(extra_box, 'Fixture test', 'Try replacement and recovery on disposable local copies.')
            actions = QHBoxLayout()
            fixture.addLayout(actions)
            self.deploy_checkout = button('Load checkout files', self.load_replacement_inventory)
            self.deploy_checkout.setToolTip('List checkout files without contacting any router.')
            actions.addWidget(self.deploy_checkout)
            self.deploy_rehearse = button('Test replacement on local copies…', self.rehearse_deployment)
            self.deploy_rehearse.setToolTip('Test checked MAIN and optional NODE paths using disposable local copies.')
            actions.addWidget(self.deploy_rehearse)
            self.deploy_restore_fixture = QCheckBox('Also test restoring originals')
            self.deploy_restore_fixture.setObjectName('fixture-restore')
            self.deploy_restore_fixture.setToolTip('Back up the replacement again before restoring and verifying fixture originals.')
            fixture.addWidget(self.deploy_restore_fixture)
        self.deploy_fixture = False
        self.deploy_selection = None
        self.deploy_review = None
        self.deploy_receipt = None
        self.deploy_tree.currentItemChanged.connect(self.update_action_state)
        self.deploy_tree.itemChanged.connect(self.deployment_selection_changed)
        self.deploy_devices.currentIndexChanged.connect(self.deployment_device_changed)

    def clear_deployment(self):
        self.deploy_selection = self.deploy_review = self.deploy_receipt = None
        self.deploy_fixture = False
        self.deploy_tree.clear()
        self.deploy_info.setText(self.deployment_scope_text())
        self.file_counts.clear()
        self.file_counts.hide()

    def deployment_scope_text(self):
        if self.remote and not self.backend.supports('deployment.live-review'):
            return 'Enable live file replacement in the saved connection and reconnect to an updated Ubuntu toolkit.'
        return 'Replace or restore reviewed files on one pinned router at a time.'

    def deployment_device_changed(self):
        if self.deploy_selection and self.deploy_devices.currentData() != self.deploy_selection:
            self.clear_deployment()
        self.update_action_state()

    def deployment_selection_changed(self, *_):
        self.deploy_review = self.deploy_receipt = None
        self.update_action_state()

    def filter_deployment(self, text):
        from . import comparison_gui
        comparison_gui.filter_rows(self,text)

    def deployment_rows(self):
        for index in range(self.deploy_tree.topLevelItemCount()):
            group = self.deploy_tree.topLevelItem(index)
            for i in range(group.childCount()):
                yield group.child(i)

    def compare_deployment(self):
        role = self.reviewed_role(self.deploy_devices)
        if role and role != 'all':
            self.deploy_review = self.deploy_receipt = None
            self.start('Comparing mapped files', lambda: self.backend.compare_deployment(self.config, role),
                       self.show_deployment_comparison)

    def load_replacement_inventory(self):
        if self.draft_settings() != self.config:
            QMessageBox.information(self, 'Unsaved settings', 'Save the configuration before loading the checkout.')
            return
        self.start('Loading checkout files for rehearsal',
                   lambda: self.backend.replacement_inventory(self.config),
                   lambda result: self.show_deployment_comparison(result, rehearsal=True))

    @staticmethod
    def deployment_row_note(row):
        if row.get('migration'):
            return 'Merge existing MAIN values into the checkout template. Double-click to review keys.'
        if row.get('create'):
            return 'New checkout file. Creation requires a confirmed missing destination.'
        if row['local'].get('reason'):
            return row['local']['reason']
        if row.get('eligible'):
            return ''
        live = row['remote']
        if live['state'] == 'protected':
            return live.get('reason') or 'The router path could not be inspected as a safe regular file.'
        if live['state'] == 'file' and not {'mode', 'uid', 'gid'} <= live.keys():
            return 'Router permissions and ownership unavailable. File content can still be compared.'
        if live['state'] == 'unknown':
            return 'The router did not return a usable observation for this path.'
        if row['local']['state'] != 'file':
            return 'The checkout does not have a readable, approved candidate.'
        return 'Router backup and staging require an eligible MAIN target.'

    def show_deployment_comparison(self, result, rehearsal=False):
        from . import comparison_gui
        comparison_gui.remember_view(self)
        self.deploy_tree.blockSignals(True)
        self.deploy_tree.clear()
        self.deploy_fixture = rehearsal
        self.deploy_review = self.deploy_receipt = None
        self.deploy_selection = None if rehearsal else result['target']['role']
        groups = {}
        for row in result['rows']:
            directory, _, name = row['key'].rpartition('/')
            name = name or row['key']
            group = groups.get(directory)
            if group is None:
                group = QTreeWidgetItem(self.deploy_tree, [directory or 'Installation root'])
                groups[directory] = group
            def version(state):
                if not row['source'].endswith(('.sh', '.html', '.css')) or state['state'] != 'file':
                    return '—'
                return state.get('version', 'No version found')

            states = {'content-identical': 'Bytes match', 'checkout-only': 'Checkout only', 'unknown': 'Read unavailable'}
            status = states.get(row['status'], row['status'])
            if row['status'] == 'metadata-mismatch':
                status = f"Mode differs ({row['mode']:04o} → {row['remote']['mode']:04o})"
            display_name = 'Served index.html' if row['key'] == 'public/index.html' else name
            item = QTreeWidgetItem(group, [display_name, status, version(row['local']), version(row['remote']),
                                   str(row['local'].get('size', '')), str(row['remote'].get('size', ''))])
            item.setData(0, Qt.ItemDataRole.UserRole, row)
            note = self.deployment_row_note(row)
            if row['status'] == 'metadata-mismatch':
                modes = f"Expected mode {row['mode']:04o}. Router mode {row['remote']['mode']:04o}. File bytes match."
                note = '\n'.join(filter(None, (modes, note)))
            physical = row['remote'].get('physical_path')
            path_info = row['destination'] if not physical or physical == row['destination'] else (
                row['destination'] + '\nResolved router path: ' + physical)
            item.setToolTip(0, path_info + '\n' + note + '\n' +
                            '\n'.join(row[side].get('sha256', row[side]['state']) for side in ('local', 'remote')))
            if note:
                item.setToolTip(1, note)
            if row['local']['state'] == 'file':
                item.setCheckState(0, Qt.CheckState.Unchecked)
        self.deploy_tree.expandAll()
        self.deploy_tree.blockSignals(False)
        self.filter_deployment(self.deploy_filter.text())
        comparison_gui.restore_view(self)
        if not rehearsal:
            self.observed[self.deploy_selection]=self.observation(result)
            self.device_overview()
        checkout = result['checkout']
        scope = 'Checkout only · disposable replacement rehearsal' if rehearsal else self.deploy_selection
        self.deploy_info.setText(f"{scope} · {checkout['branch']} · {checkout['head'][:12]} · Served and installed index files are separate.")
        self.footer.setText('Checkout files ready' if rehearsal else 'Comparison finished')

    def check_deployment_differences(self):
        from . import comparison_gui
        comparison_gui.select_modified(self)

    def diff_deployment(self):
        item = self.deploy_tree.currentItem()
        row = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        if row and self.reviewed_role(self.deploy_devices) == self.deploy_selection:
            self.start('Reading reviewed file diff',
                       lambda: self.backend.diff_deployment(self.config, self.deploy_selection, row['key']),
                       self.show_deployment_diff)

    def show_deployment_diff(self, result):
        from . import comparison_gui
        comparison_gui.show_diff(self,result)

    def checked_deployment_keys(self):
        return [item.data(0, Qt.ItemDataRole.UserRole)['key'] for item in self.deployment_rows()
                if item.checkState(0) == Qt.CheckState.Checked]

    def choose_deployment_alternate(self):
        keys = self.checked_deployment_keys()
        if len(keys) != 1:
            return
        if not self.remote:
            path = self.desktop.choose_candidate_file(self)
            if path:
                self.replace_checked_live(alternate={'kind': 'local', 'value': path})
            return
        self.start('Loading Ubuntu checkout candidates',
                   lambda: self.backend.list_checkout_candidates(self.config), self.pick_deployment_alternate)

    def pick_deployment_alternate(self, files):
        dialog = QDialog(self)
        dialog.setWindowTitle('Select different file')
        dialog.resize(560, 420)
        layout = QVBoxLayout(dialog)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        checkout = QListWidget()
        checkout.addItems(files)
        tabs.addTab(checkout, 'Ubuntu checkout')
        local = QWidget()
        local_layout = QVBoxLayout(local)
        local_layout.addWidget(label('Choose one file from this computer to send for review.'))
        local_layout.addStretch()
        tabs.addTab(local, 'This computer')
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        checkout.setCurrentRow(0)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if tabs.currentIndex() == 0:
            item = checkout.currentItem()
            alternate = {'kind': 'checkout', 'value': item.text()} if item else None
        else:
            path = self.desktop.choose_candidate_file(self)
            alternate = {'kind': 'local', 'value': path} if path else None
        if alternate:
            self.pending_operation = self.live_replacement_review(alternate)

    def live_replacement_review(self, alternate=None):
        keys = self.checked_deployment_keys()
        role = self.reviewed_role(self.deploy_devices)
        if not keys or not role or self.deploy_selection != role:
            return None
        return ('Checking live replacement readiness',
                lambda: self.backend.review_live_replacement(self.config, keys, role=role, alternate=alternate),
                lambda plan: self.confirm_live_replacement(plan, alternate))

    def replace_checked_live(self, checked=False, *, alternate=None):
        operation = self.live_replacement_review(alternate)
        if operation:
            self.start(*operation)

    def confirm_live_replacement(self, plan, alternate=None):
        self.follow_up.review(plan,alternate)

    def choose_live_restore(self):
        role = self.reviewed_role(self.deploy_devices)
        if not role:
            return
        self.start(f'Finding verified backups for {role}',
                   lambda: self.backend.list_deployment_operations(self.config),
                   lambda result: self.select_live_restore(result, role))

    def select_live_restore(self, result, role):
        from . import backup_history_gui
        backup_history_gui.show(self,result,role)

    def select_live_restore_paths(self, review):
        from . import backup_history_gui
        backup_history_gui.select_paths(self,review)

    def confirm_live_restore(self, review):
        role = review['target']['role']
        if review['conflicts'] or not review['rows']:
            self.footer.setText('No live restore ready for this backup')
            detail_dialog(self, f'{role} restore review', json.dumps(review, indent=2))
            return
        paths = '\n'.join(row['current'].get('physical_path', row['destination']) for row in review['rows'])
        prompt = (f"Restore these original files on {role} ({review['target']['host']})?\n\n{paths}\n\n"
                  'The toolkit backs up the current files before restoring the originals.')
        reviewed = review['id']
        if review.get('boot_recovery'):
            if not self.confirm_operation('Recover failed node boot?',
                    f'Restore selected originals on {role} despite the stalled boot handoff? '
                    'Both recorded processes are absent. Protection markers will remain intact.', review):
                return
            reviewed = 'boot-recovery-' + reviewed
        if self.confirm_operation('Restore live files?', prompt, review):
            self.pending_operation = ('Backing up current files and restoring originals',
                lambda: self.backend.restore_live_files(self.config, review['backup_id'], reviewed,
                                                        review['keys'], role=role),
                self.show_live_file_result)
        else:
            self.footer.setText('Live restore canceled')

    def show_live_file_result(self, result):
        self.clear_deployment()
        self.footer.setText('Router file operation · ' + result['status'])
        detail_dialog(self, 'Router file operation', json.dumps(result, indent=2))

    def rehearse_deployment(self):
        keys = self.checked_deployment_keys()
        if not keys or self.draft_settings() != self.config:
            return
        options = QMessageBox.StandardButton
        choice = QMessageBox.question(
            self, 'Include all configured nodes?',
            'Yes includes configured nodes for the files they receive through Sync. '
            'No rehearses MAIN only. The next step lists all affected fixture paths.',
            options.Yes | options.No | options.Cancel, options.No)
        if choice == options.Cancel:
            return
        include_nodes = choice == options.Yes
        restore_originals = self.deploy_restore_fixture.isChecked()
        self.start('Preparing replacement rehearsal',
                   lambda: self.backend.review_replacement(self.config, keys, include_nodes,
                                                           restore_originals=restore_originals),
                   lambda review: self.show_replacement_review(review, keys, include_nodes))

    def show_replacement_review(self, review, keys, include_nodes):
        paths = '\n'.join(row['destination'] for row in review['files'])
        prompt = ('Disposable targets: ' + ', '.join(review['roles']) + '\n\n' + paths)
        if include_nodes and review['main_only_files']:
            prompt += '\n\nMAIN only: ' + ', '.join(review['main_only_files'])
        if review['restore_originals']:
            prompt += '\n\nRestore the verified originals after replacement.'
        if self.confirm_operation('Run reviewed replacement rehearsal?', prompt, review):
            self.pending_operation = ('Rehearsing checked file replacements',
                lambda progress: self.backend.rehearse_replacement(
                    self.config, keys, include_nodes, review['id'], progress,
                    restore_originals=review['restore_originals']),
                self.show_replacement_result, True)
        else:
            self.footer.setText('Replacement rehearsal canceled')

    def show_replacement_result(self, result):
        self.footer.setText('Replacement rehearsal · ' + result['status'])
        detail_dialog(self, 'Replacement rehearsal result', json.dumps(result, indent=2))

    def plan_deployment(self):
        keys = self.checked_deployment_keys()
        if not keys or self.reviewed_role(self.deploy_devices) != self.deploy_selection:
            return
        selected = [item.data(0, Qt.ItemDataRole.UserRole) for item in self.deployment_rows()
                    if item.checkState(0) == Qt.CheckState.Checked]
        blocked = [row for row in selected if not row.get('eligible')]
        if blocked:
            self.footer.setText('Checked files reviewed · backup and staging unavailable')
            detail_dialog(self, 'Why these files cannot be staged',
                          '\n\n'.join(f"{row['destination']}\n{self.deployment_row_note(row)}"
                                       for row in blocked))
            return
        if 'public/index.html' in keys and len(keys) > 1:
            QMessageBox.information(self, 'Choose one deployment scope',
                                    'Review public/index.html on its own or select canonical files.')
            return
        self.deploy_review = self.deploy_receipt = None
        mode = 'preview' if keys == ['public/index.html'] else 'selected'
        self.start('Building reviewed plan', lambda: self.backend.plan_deployment(
            self.config, self.deploy_selection, mode, keys), self.show_deployment_plan)

    def show_deployment_plan(self, plan):
        self.deploy_review = plan
        self.footer.setText('Plan ready for review · ' + plan['id'])
        detail_dialog(self, 'Plan for review', json.dumps(plan, indent=2))

    def confirm_operation(self, title, prompt, review):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(780, 520)
        layout = QVBoxLayout(dialog)
        details = QPlainTextEdit(prompt)
        toggle = QCheckBox('Technical details')
        toggle.toggled.connect(lambda checked:details.setPlainText(prompt+'\n\n'+json.dumps(review,indent=2) if checked else prompt))
        toggle.setChecked('follow_up' not in review)
        layout.addWidget(toggle)
        details.setReadOnly(True)
        layout.addWidget(details)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Yes | QDialogButtonBox.StandardButton.No)
        buttons.button(QDialogButtonBox.StandardButton.No).setDefault(True)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        return dialog.exec() == QDialog.DialogCode.Accepted

    def backup_deployment(self):
        plan = self.deploy_review
        if plan and self.reviewed_role(self.deploy_devices) == self.deploy_selection and self.confirm_operation(
                'Create private deployment backup?', f"Review exact plan {plan['id']}.", plan):
            self.deploy_receipt = None
            self.start('Creating exact private backup', lambda: self.backend.backup_deployment(
                self.config, self.deploy_selection, plan, plan['id']), self.show_deployment_backup)

    def show_deployment_backup(self, result):
        self.deploy_receipt = result['id']
        self.footer.setText('Verified private deployment backup · ' + result['id'])

    def stage_deployment(self):
        plan, receipt = self.deploy_review, self.deploy_receipt
        if plan and receipt and self.reviewed_role(self.deploy_devices) == self.deploy_selection and self.confirm_operation(
                'Stage files in router scratch?', f'Review backup {receipt}. Live files will not be activated.', plan):
            self.deploy_receipt = None
            self.start('Staging candidate in private scratch', lambda: self.backend.stage_deployment(
                self.config, self.deploy_selection, plan, plan['id'], receipt), self.show_deployment_stage)

    def show_deployment_stage(self, result):
        self.footer.setText('Scratch staging · ' + result['status'])
        detail_dialog(self, 'Scratch staging receipt', json.dumps(result, indent=2))

    def deployment_backups(self):
        self.start('Listing deployment operations', lambda: self.backend.list_deployment_operations(self.config),
                   self.show_deployment_backups)

    def show_deployment_backups(self, result):
        from . import backup_history_gui
        backup_history_gui.show(self,result)

    def request_download(self, kind, selection, identity=''):
        self.start('Reviewing private artifact', lambda: self.backend.review_download(kind, selection, identity),
                   self.download_review_ready)

    def download_review_ready(self, review):
        if not self.confirm_operation('Download private artifact?',
                                      f"{review['name']} · {review['size']} bytes\n"
                                      f"SHA-256 {review['sha256']}\nKeep this artifact private.", review):
            return
        destination = self.desktop.choose_download_file(self, review['name'])
        if destination:
            self.pending_operation = ('Downloading verified private artifact',
                lambda: self.backend.download_artifact(review, destination),
                lambda result: self.footer.setText('Downloaded and verified · ' + result['path']))

    def download_selected_audit(self):
        rows = self.audit_rows()
        if len(rows) == 1:
            self.request_download('audit', rows[0]['path'], rows[0]['identity'])

    def archives(self,l):
        c=card(l,'Audit package creation','Choose the policy and destination before creating an archive. All output requires review before sharing.')
        self.privacy=QComboBox(); self.privacy.addItem('Credential-excluding audit (review before sharing)','shareable'); self.privacy.addItem('Private agent audit (original repository profile allowed)','private'); c.addWidget(self.privacy)
        self.archive_destination=label('Output location: not checked','sub'); c.addWidget(self.archive_destination)
        self.change_destination_btn=button('Change default destination',lambda:self.nav.setCurrentRow(7)); c.addWidget(self.change_destination_btn); self.remote_blocked.append(self.change_destination_btn)
        c.addWidget(button('Browse existing audit packages ↓',self.jump_to_audits))
        for mode,title,desc in [('light','Light audit ZIP','Approved source and selected developer material.'),('full','Full diagnostic ZIP','Broader source and evidence; sensitive by design.'),('backup','Complete private folder backup','Entire folder, including private content; separate external output.')]:
            row=QHBoxLayout(); left=QVBoxLayout(); left.addWidget(label(title)); left.addWidget(label(desc,'sub')); row.addLayout(left,1)
            b=button('Create…',lambda checked=False,m=mode:self.make_archive(m),True); row.addWidget(b); self._action_buttons.append(b); self.create_buttons[mode]=b; c.addLayout(row)
        c=card(l,'Independent Light verification','Compare exact ZIP membership and bytes against the current checkout using the selected privacy policy.')
        b=button('Select Light ZIP…',self.verify); c.addWidget(b); self._action_buttons.append(b); self.remote_blocked.append(b)
        self.verify_last_btn=button('Verify last created Light ZIP',self.verify_last); c.addWidget(self.verify_last_btn); self.verify_last_btn.setEnabled(False)
        c=card(l,'Operation result'); self.archive_summary=label('No archive operation yet.','sub'); c.addWidget(self.archive_summary)
        self.result_path=label('','sub'); c.addWidget(self.result_path)
        row=QHBoxLayout(); self.open_folder_btn=button('Open folder',self.open_folder); row.addWidget(self.open_folder_btn); self.copy_path_btn=button('Copy path',self.copy_path); row.addWidget(self.copy_path_btn); c.addLayout(row)
        self.copy_result_btn=button('Copy technical JSON',self.copy_result); c.addWidget(self.copy_result_btn)
        c=card(l,'Existing audit packages','Tick one or more files. Lists recognized audit ZIPs in the repository, private archive folder and configured custom directory. Complete backups are not listed. Unknown privacy requires manual selection.')
        row=QHBoxLayout(); b=button('Refresh list',self.refresh_audits); row.addWidget(b); self._action_buttons.append(b)
        b=button('Browse directory…',self.browse_audits); row.addWidget(b); self._action_buttons.append(b); self.remote_blocked.append(b); c.addLayout(row)
        self.audit_summary=label('Loading audit inventory…','sub'); c.addWidget(self.audit_summary)
        self.audit_tree=QTreeWidget(); self.audit_tree.setColumnCount(5)
        self.audit_tree.setHeaderLabels(['Filename','Type','Privacy','Size','Modified (UTC)'])
        self.audit_tree.setRootIsDecorated(False); self.audit_tree.setAlternatingRowColors(True); self.audit_tree.setMinimumHeight(190)
        self.audit_tree.header().setStretchLastSection(False)
        self.audit_tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column,width in enumerate((270,65,90,90,150)): self.audit_tree.setColumnWidth(column,width)
        self.audit_tree.setSortingEnabled(True); self.audit_tree.sortItems(4,Qt.SortOrder.DescendingOrder)
        self.audit_tree.itemChanged.connect(self.update_audit_actions); c.addWidget(self.audit_tree)
        self.audit_selected=label('No selection','sub'); c.addWidget(self.audit_selected)
        row=QHBoxLayout(); b=button('Select all',lambda:self.set_audit_checks(True)); row.addWidget(b); self._action_buttons.append(b)
        b=button('Clear selection',lambda:self.set_audit_checks(False)); row.addWidget(b); self._action_buttons.append(b); c.addLayout(row)
        for first,second in [(('Open folder',self.open_selected_folder),('Copy path',self.copy_selected_path)),(('Open archive',self.open_selected_archive),('Verify selected Light ZIP',self.verify_selected)),(('Delete selected…',self.delete_selected),('Inventory details',self.audit_details))]:
            row=QHBoxLayout()
            for title,fn in (first,second):
                b=button(title,fn); row.addWidget(b); self.audit_buttons.append(b)
            c.addLayout(row)
        if self.remote:
            self.audit_download_btn = button('Download selected audit…', self.download_selected_audit)
            c.addWidget(self.audit_download_btn)
        self.audit_inventory={}; self.update_action_state()

    def backups(self,l):
        from .router_backups_gui import RouterBackupsPanel
        self.router_backups_panel = RouterBackupsPanel(self, l)
        c=card(l,'Complete folder backup','Original complete archive engine, not a deployment rollback mechanism. External Git worktree metadata is not copied.'); b=button('Create private backup…',lambda:self.make_archive('backup'),True); c.addWidget(b); self._action_buttons.append(b); self.remote_blocked.append(b)
        c = card(l, 'Deployment backups', 'Private exact backup receipts and scratch staging history.')
        self.deploy_list = button('List deployment operations…', self.deployment_backups)
        c.addWidget(self.deploy_list)
        self.backup_load=button('Load devices for restore',self.load_router_targets)
        c.addWidget(self.backup_load)
        if not self.remote:
            originals = button('Review original-file backup…', self.choose_original_file_backup)
            originals.setToolTip('Verify and show the private original copies and exact destinations for one backup. This makes no changes.')
            c.addWidget(originals)
            self._action_buttons.append(originals)

    def choose_original_file_backup(self):
        self.start('Listing verified original-file backups',
                   lambda: self.backend.list_deployment_operations(self.config),
                   self.select_original_file_backup)

    def select_original_file_backup(self, result):
        choices = [item['id'] for item in result['entries']
                   if item['status'] == 'verified' and item['id'].startswith('backup-')]
        if not choices:
            self.footer.setText('No verified original-file backups in this workspace')
            return
        backup, ok = QInputDialog.getItem(self, 'Review original files', 'Verified backup', choices, 0, False)
        if ok:
            self.pending_operation = ('Verifying original-file backup',
                lambda: self.backend.review_deployment_originals(self.config, backup),
                self.show_original_file_backup)
        else:
            self.footer.setText('Original-file review canceled')

    def show_original_file_backup(self, result):
        self.footer.setText('Original files verified')
        detail_dialog(self, 'Verified original files', json.dumps(result, indent=2))

    def diagnostics(self, layout):
        panel = card(layout, 'Router trust and diagnostics', 'Discovery offers candidates. Confirm fingerprints independently before authentication.')
        self.router_choices = QComboBox(); panel.addWidget(self.router_choices)
        self.router_rows = {}
        self.router_choices.currentIndexChanged.connect(self.update_action_state)
        self.diagnostic_buttons = {}
        for title, op, callback in (
                ('Load configured devices', 'router.targets', self.load_router_targets),
                ('Use saved Ubuntu host key…', 'router.pin-known-host', self.import_router_pin),
                ('Discover candidate keys…', 'router.discover', self.scan_router),
                ('Test pinned connection', 'router.probe', self.probe_router),
                ('Collect private evidence…', 'router.collect', self.collect_evidence),
                ('List evidence…', 'evidence.list', self.list_evidence)):
            item = button(title, callback); panel.addWidget(item); self._action_buttons.append(item)
            self.diagnostic_buttons[op] = item
        for operation, explanation in {
            'router.targets': 'Read configured devices and local trust records from Ubuntu.',
            'router.pin-known-host': 'Review and pin an exact host key you already verified and saved on Ubuntu.',
            'router.discover': 'Read unverified candidate host keys and show commands to check their fingerprints.',
            'router.probe': 'Test strict SSH authentication for the selected pinned device.',
            'router.collect': 'Read diagnostics and store a private evidence capture on Ubuntu.',
            'evidence.list': 'List private evidence captures already stored on Ubuntu.',
        }.items():
            self.diagnostic_buttons[operation].setToolTip(explanation)
        self.router_status = label('Load configured devices to get started.', 'sub')
        panel.addWidget(self.router_status)
        if not self.remote:
            dry_run = button('Review reboot dry run…', self.reboot_dry_run)
            panel.addWidget(dry_run); self._action_buttons.append(dry_run)

    def load_router_targets(self):
        if self.draft_settings() != self.config:
            QMessageBox.information(self, 'Unsaved settings', 'Save the configuration before loading router targets.')
            return
        self.start('Loading configured router targets', lambda: self.backend.router_targets(self.config), self.show_router_targets)

    def show_router_targets(self, result):
        selected = self.router_choices.currentData()
        deployment_role = self.deploy_devices.currentData()
        previous = self.router_rows.get(self.deploy_selection)
        self.router_choices.clear()
        self.observed = {r['role']:self.observed[r['role']] for r in result['targets']
                         if r['role'] in self.observed and self.router_rows.get(r['role'])==r}
        self.router_rows = {row['role']: row for row in result['targets']}
        self.deploy_devices.blockSignals(True)
        self.deploy_devices.clear()
        for row in result['targets']:
            trust = 'pinned' if row['fingerprint'] else 'saved Ubuntu key available' if row.get('known_hosts') else 'untrusted'
            title = f"{row['role']} · {row['host']}:{row['port']} · {trust}"
            self.router_choices.addItem(title, row['role'])
            self.deploy_devices.addItem(title, row['role'])
        if result['targets']:
            self.router_choices.addItem('All configured devices', 'all')
        index = self.router_choices.findData(selected)
        if index >= 0:
            self.router_choices.setCurrentIndex(index)
        deployment_index = self.deploy_devices.findData(deployment_role)
        self.deploy_devices.setCurrentIndex(deployment_index if deployment_index >= 0 else
                                            0 if self.deploy_devices.count() else -1)
        self.deploy_devices.blockSignals(False)
        if previous != self.router_rows.get(self.deploy_selection):
            self.clear_deployment()
        self.deployment_device_changed()
        self.tests_panel.targets(self.router_rows)
        self.router_actions_page.set_targets(self.router_rows)
        self.router_status.setText(f"{len(result['targets'])} configured router(s)")
        self.footer.setText('Router targets loaded')
        self.device_overview()

    @staticmethod
    def observation(result):
        from datetime import datetime
        rows = result['rows']
        changes = sum(row['status']=='changed' for row in rows)
        missing = sum(row['status']=='local-only' for row in rows)
        unknown = sum(row['status']=='unknown' for row in rows)
        return f"{changes} modified · {missing} missing · {unknown} unreadable · {datetime.now():%H:%M:%S}"

    def compare_pinned(self):
        if self.draft_settings()!=self.config:
            QMessageBox.information(self,'Unsaved settings','Save or reload Settings first.')
            return
        from .deploy_run import identity
        targets=[identity(r) for r in self.router_rows.values() if r.get('fingerprint')]
        def work(progress):
            observations={}
            for target in targets:
                role=target['role']
                progress('Comparing files on '+role)
                try:
                    result=self.backend.compare_deployment(self.config,role)
                    if identity(result['target'])!=target:
                        raise ValueError('Reload devices')
                    observations[role]=Window.observation(result)
                except Exception as exc:
                    observations[role]='Unavailable · '+str(exc)[:96]
            return observations
        def display(observations):
            self.observed.update(observations)
            self.device_overview()
            self.footer.setText('Reviewed '+str(len(observations))+' pinned device(s) · see Dashboard')
        self.start('Comparing pinned devices',work,display,True)

    def device_overview(self):
        self.home_devices.setText('\n'.join(
            role+'  ·  '+('Pinned' if row.get('fingerprint') else 'Verify in Diagnostics')+
            '  ·  '+self.observed.get(role,'No comparison this session')
            for role,row in self.router_rows.items()) or 'No devices loaded.')

    def reviewed_role(self, choices=None):
        role = (self.router_choices if choices is None else choices).currentData()
        if self.draft_settings() != self.config or not role:
            QMessageBox.information(self, 'Router selection', 'Save changes and load the configured router targets.')
            return None
        return role

    def import_router_pin(self):
        role = self.reviewed_role()
        row = self.router_rows.get(role, {})
        fingerprints = row.get('known_hosts', [])
        if not fingerprints or row.get('fingerprint'):
            return
        target = {key: row[key] for key in ('role', 'host', 'port')}
        fingerprint, ok = QInputDialog.getItem(
            self, 'Use saved Ubuntu host key',
            f"{role} · {target['host']}:{target['port']}\n"
            'Reuse a key you already verified and saved on Ubuntu. Choose its fingerprint to pin it here.',
            fingerprints, 0, False)
        if ok:
            self.start('Pinning saved Ubuntu host key',
                       lambda: self.backend.import_router_pin(self.config, role, target, fingerprint),
                       self.router_pinned)

    def scan_router(self):
        role = self.reviewed_role()
        if role and role != 'all':
            self.start('Discovering unverified router keys', lambda: self.backend.discover_router(self.config, role), self.show_candidates)

    def show_candidates(self, result):
        self.router_status.setText('Discovery · ' + result['state'])
        self.footer.setText('Router key discovery finished')
        target = result['endpoint']
        fingerprints = [pin['fingerprint'] for pin in result['candidates']]
        can_pin = not result['saved'] and (not self.remote or self.backend.supports('router.pin'))
        if fingerprints and can_pin:
            dialog = QDialog(self)
            dialog.setWindowTitle('Match a verified router fingerprint')
            layout = QVBoxLayout(dialog)
            layout.addWidget(label(f"{target['role']} · {target['host']}:{target['port']}"))
            layout.addWidget(label('Compare against a trusted console or an independently verified record.'))
            for title, field in (('Trusted router console', 'console_fingerprint'),
                                 ('Saved key on Ubuntu', 'known_hosts_lookup')):
                if result.get(field):
                    command = result[field]
                    layout.addWidget(label(title))
                    text = QLineEdit(command)
                    text.setReadOnly(True)
                    layout.addWidget(text)
                    layout.addWidget(button('Copy ' + title.lower() + ' command',
                                            lambda _, value=command: QApplication.clipboard().setText(value)))
            selection = QComboBox()
            selection.addItem('Select the independently verified fingerprint', None)
            for fingerprint in fingerprints:
                selection.addItem(fingerprint, fingerprint)
            layout.addWidget(selection)
            actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            approve = actions.button(QDialogButtonBox.StandardButton.Ok)
            approve.setEnabled(False)
            selection.currentIndexChanged.connect(lambda index: approve.setEnabled(index > 0))
            actions.accepted.connect(dialog.accept)
            actions.rejected.connect(dialog.reject)
            layout.addWidget(actions)
            ok = dialog.exec() == QDialog.DialogCode.Accepted
            match = selection.currentData()
            if ok and QMessageBox.question(self, 'Pin this router identity?',
                    f"{target['role']} · {target['host']}:{target['port']}\n{match}\n\nConfirm an independent exact match.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
                self.pending_operation = ('Pinning verified router identity',
                    lambda: self.backend.pin_router(self.config, target['role'], target, match), self.router_pinned)
        else:
            details = [result['state'], *fingerprints,
                       result.get('console_fingerprint', ''), result.get('known_hosts_lookup', '')]
            detail_dialog(self, 'Router candidate keys', '\n\n'.join(filter(None, details)))

    def router_pinned(self, result):
        self.router_status.setText('Router identity pinned. You can now test the connection.')
        self.footer.setText('Router pin saved')
        self.pending_operation = ('Refreshing configured router targets',
                                  lambda: self.backend.router_targets(self.config), self.show_router_targets)

    def probe_router(self):
        role = self.reviewed_role()
        if role and role != 'all':
            self.start('Testing pinned router connection', lambda: self.backend.probe_router(self.config, role), self.show_probe)

    def show_probe(self, result):
        self.router_status.setText(result['endpoint']['role'] + ' · ' + result['state'])
        self.footer.setText('Router probe finished · ' + result['state'])
        detail_dialog(self, 'Pinned router probe', json.dumps(result, indent=2))

    def collect_evidence(self):
        if self.worker or self.remote and not self.backend.supports('router.collect'):
            return
        role = self.reviewed_role()
        if not role:
            return
        mode, ok = QInputDialog.getItem(self, 'Capture mode', 'Mode', ['baseline', 'evidence'], 0, False)
        if not ok:
            return
        name = ''
        if mode == 'evidence':
            name, ok = QInputDialog.getText(self, 'Named evidence', 'Capture name')
            if not ok:
                return
        if QMessageBox.question(self, 'Collect private router evidence?',
                f"Target selection: {self.router_choices.currentText()}\nThe Ubuntu host stores private settings, logs and network evidence for this capture.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.start('Collecting private router evidence',
                   lambda progress: self.backend.collect_router(self.config, [role], mode, name, True, progress),
                   self.show_collection, True)

    def show_collection(self, result):
        self.router_status.setText(f"{result['status']} · {result['path']}")
        self.footer.setText('Collection finished · ' + result['status'])
        self.evidence_options(result['path'], result)

    def list_evidence(self):
        self.start('Listing host evidence', lambda: self.backend.list_evidence(self.config), self.show_evidence)

    def show_evidence(self, result):
        entries = result['entries']
        self.footer.setText(f'{len(entries)} capture(s)')
        if not entries:
            self.router_status.setText('No saved captures.')
            return
        titles = [f"{row.get('status','unknown')} · {row.get('name','capture')} · {row['path']}"
                  for row in entries]
        title, ok = QInputDialog.getItem(self, 'Private evidence inventory', 'Select a capture', titles, 0, False)
        if ok:
            self.evidence_options(entries[titles.index(title)]['path'])

    def evidence_options(self, path, result=None):
        from .evidence_gui import view
        dialog = QDialog(self)
        dialog.setWindowTitle('Private evidence')
        dialog.resize(660, 300)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label(path, 'sub'))
        if result:
            summary = QPlainTextEdit(json.dumps(result, indent=2))
            summary.setReadOnly(True)
            layout.addWidget(summary)
        allowed = not self.remote or self.backend.supports('artifact.review')
        if self.remote:
            layout.addWidget(label('Review transfers a verified private snapshot into memory on this computer.'
                if allowed else 'Enable private artifact downloads in the SSH connection and reconnect to review.'))
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        for code, text in enumerate(('Review capture', 'Download…' if self.remote else 'Open folder', 'Copy path', 'Close'), 1):
            control = button(text, lambda checked=False, n=code: dialog.done(n), code == 1)
            control.setEnabled(allowed or code > 2)
            buttons.addWidget(control)
        choice = dialog.exec()
        dialog.deleteLater()
        selection = path.rsplit('/', 1)[-1]
        if choice == 1 and allowed:
            self.pending_operation = ('Reading private evidence',
                lambda: self.backend.read_evidence(self.config, selection),
                lambda files: view(self, path, files))
        elif choice == 2 and allowed:
            if self.remote:
                self.pending_operation = ('Reviewing private artifact',
                    lambda: self.backend.review_download('evidence', selection, ''), self.download_review_ready)
            elif not self.desktop.open_folder(self, path):
                QMessageBox.warning(self, 'Folder could not be opened', path)
        elif choice == 3:
            QApplication.clipboard().setText(path)

    def reboot_dry_run(self):
        case, ok = QInputDialog.getItem(self, 'Review dry-run case', 'Live execution is unavailable.',
                                      ['matrix', 'both', 'MAIN', 'NODE1', *(f'RUN{i:02}' for i in range(1, 12))], 0, False)
        if ok:
            self.start('Reading dry-run plan', lambda: self.backend.reboot_plan(case),
                       lambda result: detail_dialog(self, 'Reboot qualification dry run', json.dumps(result, indent=2)))

    def configuration(self,l):
        action_start=len(self._action_buttons)
        c=card(l,'Workspace configuration','Paths refer to the connected Ubuntu host, not this computer. Save configuration applies changes on Ubuntu.' if self.remote else 'Saved settings are shared with both CLI interfaces. Automatic values are resolved without modifying the repository.'); form=form_layout(c)
        for k,title,kind in [('repo','Repository / worktree','dir'),('data','Private data directory','dir')]: self.path_field(form,k,title,kind)
        self.source=QComboBox(); self.source.addItem('Automatic (repository first)','auto'); self.source.addItem('Repository credentials','repository'); self.source.addItem('Custom file','custom'); self.source.setCurrentIndex(self.source.findData(self.config['profile_source'])); form.addRow('Profile source',self.source)
        self.path_field(form,'profile','Custom profile file','file'); self.path_field(form,'key','SSH key override','file')
        self.override_notice=label('','sub'); c.addWidget(self.override_notice)
        c=card(l,'Archive destination','Repository option uses the original ZIP names. Complete backups are always stored outside the checkout.'); form=form_layout(c)
        self.archive_location=QComboBox(); self.archive_location.addItem('Private data / archives','private'); self.archive_location.addItem('Original repository ZIP location','repository'); self.archive_location.addItem('Custom external directory','custom'); self.archive_location.setCurrentIndex(self.archive_location.findData(self.config['archive_location'])); form.addRow('Default destination',self.archive_location)
        self.path_field(form,'archive_dir','Custom archive directory','dir')
        c.addWidget(label('Configuration file: '+self.configuration_paths['config_path'],'sub')); self.save_btn=button('Save configuration',self.save,True); c.addWidget(self.save_btn); self._action_buttons.append(self.save_btn)
        c=card(l,'Active credentials profile','Effective settings from the saved configuration, not the example template. No SSH connection is attempted.')
        self.active_profile=label('Not checked'); c.addWidget(self.active_profile)
        self.device_details=label('Use Save configuration to resolve changes.','sub'); c.addWidget(self.device_details)
        row=QHBoxLayout(); self.view_btn=button('View profile',self.view_profile); row.addWidget(self.view_btn); self.edit_btn=button('Edit profile…',self.edit_profile); row.addWidget(self.edit_btn); c.addLayout(row); self._action_buttons += [self.view_btn,self.edit_btn]
        self.template_btn=button('Create blank profile template…',self.template); c.addWidget(self.template_btn); self._action_buttons.append(self.template_btn)
        c=card(l,'ASUS router SSH identity','The router identity stays on Ubuntu. Generate a new key or enter an existing Ubuntu private-key path above. Enrollment is manual; no router contact is performed.')
        row=QHBoxLayout(); self.create_key_btn=button('Generate managed router key…',self.create_key); row.addWidget(self.create_key_btn); self._action_buttons.append(self.create_key_btn)
        if not self.remote:
            b=button('Create key at custom path…',self.create_custom_key); row.addWidget(b); self._action_buttons.append(b)
            b=button('View public key…',self.view_public); row.addWidget(b); self._action_buttons.append(b)
        c.addLayout(row)
        self.choose_key_btn=button('Choose generated host key…',self.choose_host_key); c.addWidget(self.choose_key_btn); self._action_buttons.append(self.choose_key_btn)
        self.retire_key_btn=button('Retire unused managed key…',self.review_retirement); c.addWidget(self.retire_key_btn); self._action_buttons.append(self.retire_key_btn)
        self.remote_blocked.extend(self._action_buttons[action_start:])
        self.router_guide_btn=button('ASUS enrollment / removal guide…',self.router_guide); c.addWidget(self.router_guide_btn); self._action_buttons.append(self.router_guide_btn)
        self.identity_status=label('Identity correspondence and router access have not been tested.','sub'); c.addWidget(self.identity_status)
        if self.remote:
            self.save_identity_btn=button('Save configuration',self.save,True); c.addWidget(self.save_identity_btn); self._action_buttons.append(self.save_identity_btn)
        self.source.currentIndexChanged.connect(self.update_action_state); self.archive_location.currentIndexChanged.connect(self.update_action_state); self.update_action_state()

    def open_router_settings(self):
        self.start('Reading live MAIN settings',
                   lambda: self.backend.review_router_settings(self.config), self.show_router_settings)

    def open_router_settings_preview(self):
        from .router_settings_gui import show_migration_preview
        self.start('Comparing live MAIN settings with checkout defaults',
                   lambda: self.backend.review_router_settings(self.config, True),
                   lambda result: show_migration_preview(self, result))

    def show_router_settings(self, review):
        from .router_settings_gui import RouterSettingsDialog
        writable = not self.remote or self.backend.supports('router.settings-save')
        dialog = RouterSettingsDialog(self, review, writable)
        if self.remote and not (self.backend.supports('router.action') and self.backend.supports('router.action-status')):
            dialog.sync_after.setEnabled(False)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            changes = dialog.changes()
            disable_sync = dialog.disable_sync.isChecked()
            sync = dialog.sync_after.isChecked()
            paths = sorted(changes)
            if disable_sync != review['disable_auto_sync']:
                paths.append('General.AUTO_SYNC_SETTINGS')
            prompt = 'Back up and save MAIN settings?\n\n' + '\n'.join(paths)
            if sync:
                prompt += '\n\nDistribute settings only to configured nodes after verification.'
            if not self.confirm_operation('Save MAIN settings?', prompt, {'target':review['target'], 'fields':paths}):
                return
            def save(progress):
                from .deploy_run import identity, sync_nodes
                result = self.backend.save_router_settings(self.config, {'id': review['id']}, changes, disable_sync)
                if sync and result['status'] == 'verified':
                    try:
                        sync_nodes(self.backend,self.config,identity(review['target']),progress,{},self.journal.checkpoint,'sync-settings')
                        result['settings_sync'] = 'Complete · reported by MAIN'
                    except Exception as exc:
                        result['sync_error'] = str(exc)
                return result
            self.pending_operation = ('Saving reviewed MAIN settings', save, self.show_router_settings_saved, True)

    def show_router_settings_saved(self, result):
        status = result['status']
        if status == 'verified':
            self.footer.setText('MAIN settings saved and verified')
            note = 'Private Ubuntu backup ' + result['backup_id']
            if 'sync_error' in result:
                QMessageBox.warning(self, 'MAIN saved · sync incomplete', note+'\n'+result['sync_error'])
            else:
                QMessageBox.information(self, 'MAIN settings saved', note+'\n'+result.get('settings_sync',''))
        elif status == 'unchanged':
            self.footer.setText('MAIN settings unchanged')
        else:
            reason = result.get('reason') or 'Read live MAIN settings again before attempting another save.'
            self.footer.setText('MAIN settings: ' + status)
            QMessageBox.warning(self, 'MAIN settings save ' + status, reason)

    def path_field(self,form,k,title,kind):
        row=QHBoxLayout(); edit=QLineEdit(self.config[k]); edit.setMinimumWidth(60)
        edit.setPlaceholderText({'repo':'Automatic detection','profile':'Choose only for Custom source','key':'Use SSH_KEY_PATH from profile','data':self.configuration_paths['default_data'],'archive_dir':'Choose external folder'}[k]); self.fields[k]=edit; row.addWidget(edit,1)
        b=button('Browse…',lambda checked=False,e=edit,t=kind:self.browse(e,t)); row.addWidget(b); self.browse_buttons[k]=b; form.addRow(title,row)

    def update_action_state(self,*args):
        busy=self.worker is not None or self.action_pending()
        self.refresh_btn.setEnabled(not busy)
        self.history_button.setEnabled(not busy)
        if hasattr(self,"recent_ops"):
            self.recent_ops.setEnabled(not busy)
        self.home_load.setEnabled(not busy and (not self.remote or self.backend.supports('router.targets')))
        self.home_compare.setEnabled(not busy and any(r.get('fingerprint') for r in getattr(self,'router_rows',{}).values())
                                     and (not self.remote or self.backend.supports('deployment.compare')))
        self.inspect_git.setEnabled(not busy and self.current_context.get('repo_status')=='ready'
                                    and (not self.remote or self.backend.supports('workspace.inspect')))
        if hasattr(self,'source') and hasattr(self,'archive_location'):
            for k,e in self.fields.items():
                allowed=not busy and (k!='profile' or self.source.currentData()=='custom') and (k!='archive_dir' or self.archive_location.currentData()=='custom')
                e.setEnabled(allowed); self.browse_buttons[k].setEnabled(allowed)
            self.source.setEnabled(not busy); self.archive_location.setEnabled(not busy)
        for b in self._action_buttons: b.setEnabled(not busy)
        if hasattr(self,'verify_last_btn'):
            self.verify_last_btn.setEnabled(not busy and self.last_light is not None)
            self.open_folder_btn.setEnabled(not busy and self.last_file is not None)
            self.copy_path_btn.setEnabled(not busy and self.last_file is not None)
            self.copy_result_btn.setEnabled(self.last_result is not None or self.result_error is not None)
        if hasattr(self,'audit_tree'): self.update_audit_actions()
        if hasattr(self,'view_btn'):
            exists=self.profile_available
            self.view_btn.setEnabled(not busy and exists); self.edit_btn.setEnabled(not busy and exists)
        if hasattr(self, 'diagnostic_buttons'):
            role = self.router_choices.currentData()
            for op, control in self.diagnostic_buttons.items():
                target_ok = (op in ('router.targets', 'evidence.list')
                             or role and (role != 'all' or op == 'router.collect'))
                if op == 'router.pin-known-host':
                    target_ok = bool(self.router_rows.get(role, {}).get('known_hosts'))
                control.setEnabled(not busy and bool(target_ok) and (not self.remote or self.backend.supports(op)))
            self.router_choices.setEnabled(not busy)
        if hasattr(self, 'deploy_controls'):
            role = self.deploy_devices.currentData()
            self.deploy_devices.setEnabled(not busy and self.deploy_devices.count() > 0)
            self.deploy_load_devices.setEnabled(not busy and (not self.remote or self.backend.supports('router.targets')))
            selected = bool(role and role == self.deploy_selection)
            current = self.deploy_tree.currentItem()
            row = current.data(0, Qt.ItemDataRole.UserRole) if current else None
            checked = sum(item.checkState(0) == Qt.CheckState.Checked for item in self.deployment_rows())
            for op, control in self.deploy_controls.items():
                ready = selected
                if op == 'deployment.compare':
                    ready = bool(self.router_rows.get(role, {}).get('fingerprint'))
                    control.setToolTip(
                        'Read file hashes, metadata and script versions. This makes no changes.' if ready else
                        'Load devices and choose a pinned router. Verify missing host keys in Diagnostics.')
                if op == 'deployment.diff':
                    ready = ready and bool(row) and not current.isHidden() and all(
                        row[side]['state'] == 'file' for side in ('local', 'remote'))
                if op == 'select':
                    ready = selected or self.deploy_fixture
                if op == 'deployment.plan':
                    ready = ready and bool(checked) and 'settings/settings.json' not in self.checked_deployment_keys()
                    control.setText(f'Review {checked} checked file(s)…' if checked else 'Review checked files…')
                if op == 'deployment.backup':
                    ready = ready and self.deploy_review is not None
                if op == 'deployment.stage':
                    ready = ready and self.deploy_receipt is not None
                available = op == 'select' or not self.remote or self.backend.supports(op)
                if op in ('deployment.backup', 'deployment.stage'):
                    control.setToolTip(
                        'Enable reviewed backups and router scratch staging in the saved connection, then reconnect.'
                        if not available else 'Compare the selected pinned router and review the plan.'
                        if not selected or self.deploy_review is None else 'Back up originals first.'
                        if op == 'deployment.stage' and self.deploy_receipt is None else
                        'Creates /tmp/mervlan-tools privately if missing. Existing folders must belong to the SSH account and have mode 0700.'
                        if op == 'deployment.stage' else 'Verify private copies on Ubuntu.')
                control.setEnabled(not busy and ready and available)
            self.deploy_tree.setEnabled(not busy)
            from . import comparison_gui
            comparison_gui.summary(self)
            self.deploy_replace_live.setText(f'Replace {checked} checked files…' if checked>1 else 'Replace checked file…')
            self.follow_up.update()
            if hasattr(self, 'deploy_checkout'):
                self.deploy_restore_fixture.setEnabled(not busy)
                self.deploy_checkout.setEnabled(not busy and self.current_context.get('repo_status') == 'ready')
                keys = self.checked_deployment_keys()
                self.deploy_rehearse.setEnabled(not busy and (selected or self.deploy_fixture)
                                                and bool(keys))
            pinned = bool(self.router_rows.get(role, {}).get('fingerprint'))
            writable = not self.remote or self.backend.supports('deployment.live-apply')
            for control, ready in ((self.deploy_replace_live, selected and checked > 0),
                                   (self.deploy_restore_live, True),
                                   (self.deploy_alternate, selected and checked == 1 and 'settings/settings.json' not in self.checked_deployment_keys())):
                control.setEnabled(not busy and pinned and writable and ready and not getattr(getattr(self,'router_actions_page',None),'action',None))
                control.setToolTip(
                    'Enable live file replacement in the saved connection and reconnect.' if not writable else
                    'Load and select a pinned router.' if not pinned else
                    'Compare the router and check the required files.' if not ready else '')
        if hasattr(self, 'docs_preview'):
            docs_available = not self.remote or self.backend.supports('docs.preview')
            self.docs_branch.setEnabled(not busy and docs_available)
            self.docs_preview.setEnabled(not busy and docs_available and bool(self.docs_branch.text())
                                         and self.current_context.get('repo_status') == 'ready')
        if hasattr(self, 'deploy_list'):
            self.backup_load.setEnabled(not busy and (not self.remote or self.backend.supports('router.targets')))
            self.deploy_list.setEnabled(not busy and (not self.remote or self.backend.supports('deployment.list')))
        if hasattr(self, 'tests_panel'):
            self.tests_panel.update()
        self.picker.update()
        for b in self.workspace_buttons:b.setEnabled(not busy and not self._closing_remote)
        if self.remote:
            connected=self.backend.connected()
            self.offline.setVisible(not connected and not self._closing_remote)
            if hasattr(self,'reconnect_btn'):
                self.reconnect_btn.setVisible(not connected and not self._closing_remote)
            if not connected and not self.worker:
                for control in self.workspace_buttons:
                    control.setEnabled(not self._closing_remote)
                self.recent_ops.setEnabled(True)
            self.mode_status.setText('●  REMOTE WORKSPACE' if connected else '●  CONNECTION LOST')
            for b in self.remote_blocked:
                b.setEnabled(False); b.setToolTip('Unavailable in remote protocol 1. Use the native Ubuntu application.')
            writable=self.backend.supports('config.save')
            if hasattr(self, 'template_btn'):
                for btn, allowed in (
                    (self.template_btn, self.backend.supports('profile.create')),
                    (self.view_btn, self.profile_available and self.backend.supports('profile.inspect')),
                    (self.edit_btn, self.profile_available and self.backend.supports('profile.edit')),
                    (self.retire_key_btn, self.backend.supports('router.retire')),
                ):
                    btn.setEnabled(not busy and allowed)
                    if allowed:
                        btn.setToolTip('')

            if hasattr(self,'change_destination_btn'):
                self.change_destination_btn.setEnabled(not busy and writable)
                if writable:
                    self.change_destination_btn.setToolTip('')
            for k,e in self.fields.items():
                e.setEnabled(not busy and writable and (k!='profile' or self.source.currentData()=='custom') and (k!='archive_dir' or self.archive_location.currentData()=='custom'))
                self.browse_buttons[k].setEnabled(False)
                self.browse_buttons[k].setToolTip('Enter an absolute Ubuntu path; client file browsing is not used.')
            if hasattr(self,'source'):self.source.setEnabled(not busy and writable)
            if hasattr(self,'archive_location'):self.archive_location.setEnabled(not busy and writable)
            if hasattr(self,'save_identity_btn'):self.save_identity_btn.setEnabled(not busy and writable)
            if hasattr(self,'save_btn'):
                self.save_btn.setEnabled(not busy and writable)
                self.save_btn.setToolTip('Save to Ubuntu.' if writable else 'Enable host configuration permission in connection settings and reconnect.')
            if hasattr(self,'choose_key_btn'):
                can_choose = self.backend.supports('router.identity-list')
                self.choose_key_btn.setEnabled(not busy and can_choose)
                if can_choose:
                    self.choose_key_btn.setToolTip('')
            if hasattr(self,'create_key_btn'):
                self.create_key_btn.setEnabled(not busy and self.backend.supports('router.identity-create'))
                self.create_key_btn.setToolTip('Generate a new key on Ubuntu, not this client.' if writable else 'Enable host configuration permission in connection settings and reconnect.')
            for mode,b in self.create_buttons.items():
                allowed=mode in ('light','full') and self.backend.supports('archive.create')
                b.setEnabled(not busy and allowed)
                b.setToolTip('Uses the configured server destination; never overwrites.' if allowed else 'Not offered by this remote session.')
            if hasattr(self,'open_folder_btn'):self.open_folder_btn.setEnabled(False)
            if hasattr(self,'verify_last_btn'):
                self.verify_last_btn.setEnabled(not busy and connected and self.last_light is not None and self.last_light[0] in self.backend.inventory)
            if hasattr(self,'router_guide_btn'):
                self.router_guide_btn.setEnabled(not busy and self.backend.supports('router.identity-guide'))
                self.router_guide_btn.setToolTip('Public information from the configured Ubuntu identity.' if self.backend.supports('router.identity-guide') else 'Upgrade the Ubuntu host to v0.005-A1 or later.')
            if not connected:
                for b in self._action_buttons:b.setEnabled(False)
                self.refresh_btn.setEnabled(False)
        if hasattr(self, 'router_actions_page'):
            self.router_actions_page.update_state()
        if hasattr(self, 'router_backups_panel'):
            self.router_backups_panel.update_state()

    def template(self):
        if self.remote:
            self.start('Resolving private Ubuntu profile destination',
                       lambda: self.backend.private_profile_location(self.config), self.review_remote_template)
            return
        locations=self.backend.template_locations(self.current_context.get('repo')); suggested=locations['suggested']
        response=QMessageBox.question(self,'Create new profile','Create a blank template in the recommended private configuration directory?\n'+str(suggested)+'\n\nChoose No for a different location. Existing files are never overwritten.',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)
        if response==QMessageBox.StandardButton.Cancel:return
        destination=None
        if response==QMessageBox.StandardButton.No:
            destination=self.desktop.choose_save_file(self,'Choose new profile location',locations['alternative'],'Markdown (*.md);;All files (*)')
            if not destination:return
        try:
            r=self.backend.create_profile_template(destination); self.fields['profile'].setText(r['profile_path']); self.source.setCurrentIndex(self.source.findData('custom'))
            QMessageBox.information(self,'Profile template created','Save configuration to select this file, then use Edit profile to fill in the fields.\n'+r['profile_path'])
        except Exception as exc: QMessageBox.warning(self,'Profile not created',str(exc))

    def browse(self,edit,kind):
        start=self.backend.browse_start(edit.text())
        selected=self.desktop.choose_directory(self,'Choose directory',start) if kind=='dir' else self.desktop.choose_file(self,'Choose file',start)
        if selected: edit.setText(selected)

    def review_remote_template(self, result):
        path = result['path']
        if QMessageBox.question(self, 'Create private Ubuntu profile?',
                path + '\n\nExisting files are preserved.',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.pending_operation = ('Creating private Ubuntu profile',
                    lambda: self.backend.create_private_profile(self.config, path), self.remote_template_created)

    def remote_template_created(self, result):
        self.fields['profile'].setText(result['profile_path'])
        self.source.setCurrentIndex(self.source.findData('custom'))
        self.footer.setText('Template created. Save configuration to select it, then edit its fields.')

    def draft_settings(self):
        return {**self.config,**{k:e.text().strip() for k,e in self.fields.items()},'profile_source':self.source.currentData(),'archive_location':self.archive_location.currentData()}

    def reload_workspace(self):
        if self.worker:return
        if self.draft_settings()!=self.config:
            if QMessageBox.question(self,'Reload saved settings?','Refreshing will discard unsaved configuration fields. Continue?',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        try:
            self.config=self.backend.load_config()
            for k,e in self.fields.items(): e.setText(self.config[k])
            self.source.setCurrentIndex(self.source.findData(self.config['profile_source']))
            self.archive_location.setCurrentIndex(self.archive_location.findData(self.config['archive_location']))
            self.refresh()
        except Exception as exc: QMessageBox.warning(self,'Configuration not reloaded',str(exc))

    def save(self):
        if self.remote:
            if self.worker or not self.backend.supports('config.save'):return
            c=self.draft_settings()
            if c==self.config:return
            if QMessageBox.question(self,'Save Ubuntu configuration?', 'Apply these settings on the connected Ubuntu host? Existing router keys and the credentials profile file are not modified.', QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
            self.start('Saving Ubuntu configuration',lambda:self.backend.save_config(c),self.remote_config_saved)
            return
        try:
            c=self.draft_settings()
            self.config=self.backend.save_config(c)
            for k,e in self.fields.items(): e.setText(self.config[k])
            self.refresh(saved=True)
        except Exception as exc: QMessageBox.warning(self,'Configuration not saved',str(exc))

    def remote_config_saved(self,c):
        self.config=c
        for k,e in self.fields.items():e.setText(c[k])
        self.source.setCurrentIndex(self.source.findData(c['profile_source']))
        self.archive_location.setCurrentIndex(self.archive_location.findData(c['archive_location']))
        self.identity_status.setText('Configuration saved. Inspect the selected identity to verify correspondence.')
        self.footer.setText('Ubuntu configuration saved')
        self.workspace_refresh_pending=True

    def refresh(self,checked=False,saved=False):
        if self.worker:return
        self.start('Inspecting remote workspace' if self.remote else 'Inspecting local workspace',lambda:self.backend.workspace(self.config),lambda r:self.display_context(r,saved))

    def display_context(self,workspace,saved=False):
        r=workspace['context']
        router_fields=('profile_path','hosts','port','user','key_path')
        if any(self.current_context.get(field)!=r.get(field) for field in (*router_fields, 'repo', 'head')):
            self.tests_panel.reset()
            self.router_choices.clear()
            self.deploy_devices.clear()
            self.router_rows.clear()
            self.observed.clear()
            self.home_devices.setText('Load devices to review trust and compare files.')
            self.router_actions_page.set_targets({})
            self.router_status.setText('Load configured devices to review the effective profile.')
            self.clear_deployment()
        if (hasattr(self, 'router_backups_panel')
                and any(self.current_context.get(field) != r.get(field) for field in (*router_fields, 'data_path'))):
            self.router_backups_panel.reset_for_workspace()
        if workspace.get('repo_override'):
            self.picker.available = False
            self.picker.note.setText('Remove the launch repository override to switch checkouts.')
        self.scan_pending = self.picker.available
        self.current_context=r; self.profile_available=workspace['profile_available']
        self.show_compatibility(workspace.get('compatibility'))
        self.context_line.setText((self.backend.host_label+'  •  ' if self.remote else '')+'Branch: '+r.get('branch','—')+('  •  dirty worktree' if r.get('dirty') else '  •  clean' if r.get('repo_status')=='ready' else '')+'\n'+r.get('repo','No repository selected'))
        self.repo_status.setText('Repository: '+r['repo_status']+'\n'+r.get('repo',r.get('repo_error',''))+'\nHEAD: '+r.get('head','—'))
        self.profile_status.setText('Profile: '+r['profile_status']+'\n'+r.get('profile_path','')+('\n'+r['profile_error'] if r.get('profile_error') else '')+'\nDevices: '+(', '.join(r.get('devices',[])) or '—'))
        env=r['environment']; commands=env['commands']
        self.details.setText('Python '+env['python']+'  •  '+env['platform']+'\nQt: '+('available' if env['pyside6_available'] else 'not installed')+'\n'+ '  |  '.join(k+': '+('available' if v else 'missing') for k,v in commands.items())+'\nPrivate data: '+r['data_path']+'\nConfiguration: '+r['config_path'])
        self.active_profile.setText('Source: '+r.get('profile_source','—')+'\n'+r.get('profile_path','No profile selected')+'\n'+r['profile_status']+('\n'+r['profile_error'] if r.get('profile_error') else ''))
        self.device_details.setText('SSH user: '+r.get('user','—')+'  •  Port: '+str(r.get('port','—'))+'\nIdentity: '+r.get('key_path','—')+'\nDevices: '+('\n'+'\n'.join(name+'  ·  '+host for name,host in r['hosts'].items()) if r.get('hosts') else '—')+'\nConnection status: not tested')
        if not self.fields['repo'].text() and r.get('repo'): self.fields['repo'].setPlaceholderText(r['repo'])
        if not self.fields['key'].text(): self.fields['key'].setPlaceholderText(r.get('key_path','Use SSH_KEY_PATH from profile'))
        self.override_notice.setText('Invocation/environment overrides take precedence over saved settings.' if workspace['overrides_active'] else 'Leave SSH key override empty to use the profile identity. Save to apply changes.')
        self.archive_destination.setText('Default output: '+workspace['archive_destination'])
        self.audit_refresh_pending=True
        self.footer.setText(('Configuration saved • ' if saved else '')+(('Ready • Connected to Ubuntu host' if self.remote else 'Ready • Local operations only') if r['repo_status']=='ready' else 'Choose a MerVLAN repository to begin'))
        if self.remote and not self.backend.supports('config.save'):self.override_notice.setText('Host configuration is read-only. Enable host configuration permission in the saved connection and reconnect.')

    def view_profile(self):
        method = self.backend.inspect_private_profile if self.remote else self.backend.profile_view
        self.start('Reading configured profile', lambda: method(self.config), self.profile_view_ready)

    def profile_view_ready(self, view):
        self.footer.setText('Profile loaded · ' + view['status'])
        detail_dialog(self, 'Profile · private connection metadata', json.dumps(view, indent=2))

    def edit_profile(self):
        method = self.backend.inspect_private_profile if self.remote else self.backend.profile_view
        self.start('Reviewing configured profile', lambda: method(self.config), self.edit_reviewed_profile)

    def edit_reviewed_profile(self, view):
        dialog = QDialog(self); dialog.setWindowTitle('Edit selected credentials profile'); dialog.resize(650, 570)
        layout = QVBoxLayout(dialog); layout.addWidget(label('Destination: ' + view['profile_path'], 'warning'))
        form = form_layout(layout); fields = {}
        for field in ('SSH_USER', 'SSH_PORT', 'SSH_KEY_PATH', 'MAIN_ROUTER_HOST', *(f'NODE{i}_HOST' for i in range(1, 11))):
            edit = QLineEdit(view['fields'].get(field, '')); fields[field] = edit; form.addRow(field, edit)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(dialog.accept); box.rejected.connect(dialog.reject); layout.addWidget(box)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self.footer.setText('Profile edit cancelled')
            return
        changes = {field: edit.text().strip() for field, edit in fields.items()
                   if edit.text().strip() != view['fields'].get(field, '')}
        if not changes:
            self.footer.setText('No profile changes')
            return
        if QMessageBox.question(self, 'Confirm profile write', view['profile_path'],
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            self.footer.setText('Profile edit cancelled')
            return
        def write():
            if self.remote:
                return self.backend.edit_private_profile(self.config, view['profile_path'], changes,
                                                         view['sha256'], view['identity'])
            return self.backend.edit_profile(self.config, changes, view['sha256'])
        self.pending_operation = ('Saving reviewed profile', write, self.profile_saved)

    def profile_saved(self, result):
        self.footer.setText(result['status'])
        self.workspace_refresh_pending = True

    def create_key(self):
        if self.worker or self.remote and not self.backend.supports('router.identity-create'):
            return
        if QMessageBox.question(self, 'Generate managed router key?',
                'Create a new ED25519 router identity without a passphrase in the Ubuntu private key directory. Save configuration separately to select the new key.',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        create = self.backend.create_router_identity if self.remote else lambda: self.backend.create_router_identity(self.config)
        self.start('Generating managed router identity', create, self.remote_key_created)

    def create_custom_key(self):
        target=self.desktop.choose_save_file(self,'Choose new private key path (directory must be private)',self.backend.key_creation_start(),'All files (*)')
        if not target:return
        if QMessageBox.question(self,'Create unencrypted local key','Create an ED25519 key pair without a passphrase in the selected private directory? Existing keys are never overwritten.\n\n'+target,QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        self.start('Creating local key',lambda:self.backend.generate_key(target,True),self.key_created)

    def key_created(self,r):
        self.fields['key'].setText(r['key_path']); self.footer.setText('Local key created • Save configuration to select it')
        QMessageBox.information(self,'Local key created','Key pair created locally. Save configuration to use the new key override.\nNo router enrollment performed.')

    def choose_host_key(self):
        self.start('Listing generated Ubuntu router keys',self.backend.list_router_identities,self.show_host_keys)

    def review_retirement(self):
        self.start('Listing managed router identities', self.backend.list_router_identities, self.select_retirement)

    def select_retirement(self, result):
        if not result['keys']:
            self.footer.setText('No managed router identities')
            return
        key, ok = QInputDialog.getItem(self, 'Review unused router key', 'Managed Ubuntu key', result['keys'], 0, False)
        if ok:
            self.pending_operation = ('Reviewing managed identity',
                lambda: self.backend.review_router_retirement(self.config, key), self.confirm_retirement)
        else:
            self.footer.setText('Retirement cancelled')

    def confirm_retirement(self, review):
        message = '\n'.join((review['path'], review['public_path'], review['fingerprint'],
                            'The reviewed pair moves into private retirement storage. ASUS authorization must be removed separately.'))
        if QMessageBox.question(self, 'Retire this exact router identity?', message,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.pending_operation = ('Retiring reviewed identity',
                lambda: self.backend.retire_router_identity(self.config, review),
                lambda result: detail_dialog(self, 'Retired router identity', json.dumps(result, indent=2)))
        else:
            self.footer.setText('Retirement cancelled')

    def show_host_keys(self,r):
        keys=r['keys']; self.progress.hide()
        self.footer.setText(f'{len(keys)} generated Ubuntu router key(s)')
        if not keys:
            QMessageBox.information(self,'No generated keys','Generate a host router key or enter an existing Ubuntu private-key path.'); return
        selected,ok=QInputDialog.getItem(self,'Select generated router key','Ubuntu private-key path:',keys,0,False)
        if ok:
            self.fields['key'].setText(selected)
            self.identity_status.setText('Key selected in draft. Save configuration, then inspect the identity.')
            self.footer.setText('Save configuration to apply the selected Ubuntu key')

    def remote_key_created(self,r):
        self.fields['key'].setText(r['key_path'])
        self.identity_status.setText('New Ubuntu key generated; not yet selected. '+r['status'])
        self.footer.setText('Host router key generated • Save configuration to select it')
        self.progress.hide()
        self.show_router_guide(r)

    def view_public(self):
        key=self.fields['key'].text().strip() or self.current_context.get('key_path')
        if not key: QMessageBox.warning(self,'No key selected','Select or configure an SSH key first.'); return
        try:
            r=self.backend.public_key(key); detail_dialog(self,'Public key (local .pub file only)',r['public_key'])
        except Exception as exc: QMessageBox.warning(self,'Public key unavailable',str(exc))

    def router_guide(self):
        if self.worker:return
        # Remote requests never contain a path; local users may review an unsaved identity.
        if self.remote and self.draft_settings()!=self.config:
            QMessageBox.information(self,'Unsaved settings','Save configuration before inspecting the configured Ubuntu identity.'); return
        key=None if self.remote else (self.fields['key'].text().strip() or None)
        self.identity_status.setText('Inspecting router public identity…')
        self.start('Inspecting router public identity',lambda:self.backend.router_identity_guide(self.config,key),self.router_guide_ready)

    def router_guide_ready(self,r):
        self.identity_status.setText(r['status']+' Router authentication not tested.')
        self.footer.setText('Router public identity verified locally • Router not contacted' if r['correspondence_verified'] else 'Router public identity available • Correspondence unverified')
        self.progress.hide()
        self.show_router_guide(r)

    def show_router_guide(self,r):
        dialog=QDialog(self); dialog.setWindowTitle('ASUS router identity — manual enrollment'); dialog.resize(700,560)
        layout=QVBoxLayout(dialog)
        layout.addWidget(label(r['status'],'sub' if r['correspondence_verified'] else 'warning'))
        layout.addWidget(label(r['fingerprint']+'\n'+r['key_path'],'sub'))
        box=QPlainTextEdit(); box.setReadOnly(True); box.setPlainText(r['public_key']); box.setMaximumHeight(95); layout.addWidget(box)
        guide=QPlainTextEdit(); guide.setReadOnly(True); guide.setPlainText('ENROLLMENT\n'+r['enrollment']+'\n\nREMOVAL\n'+r['removal']); layout.addWidget(guide,1)
        row=QHBoxLayout(); copy=button('Copy public key',lambda:QApplication.clipboard().setText(r['public_key'])); copy.setEnabled(r['correspondence_verified']); row.addWidget(copy)
        row.addWidget(button('Copy instructions',lambda:QApplication.clipboard().setText(r['enrollment']+'\n\n'+r['removal']))); row.addStretch(); row.addWidget(button('Close',dialog.accept)); layout.addLayout(row)
        dialog.exec()

    def make_archive(self,mode):
        if self.worker:return
        if self.remote:self.make_remote_archive(mode); return
        privacy='private' if mode=='backup' else self.privacy.currentData()
        try: preview=self.backend.archive_preview(self.config,mode,privacy,self.last_directory)
        except Exception as exc: QMessageBox.warning(self,'Archive refused',str(exc)); return
        exclusions=preview['exclusions']
        msg=preview['warning']+'\n\nSource: '+preview['source']+'\nMode: '+mode+'\nDestination: '+preview['destination']+('\nAdditional policy exclusions: '+', '.join(exclusions) if exclusions else '')+'\n\nUse this destination? Choose No for Save As.'
        response=QMessageBox.question(self,'Review archive',msg,QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)
        if response==QMessageBox.StandardButton.Cancel:return
        out=preview['destination']
        if response==QMessageBox.StandardButton.No:
            suffix='.tar.gz' if mode=='backup' else '.zip'
            out=self.desktop.choose_save_file(self,'Save archive as',preview['save_as_start'],f'Archive (*{suffix})')
            if not out:return
        force=False
        if self.backend.archive_exists(out):
            if mode=='backup': QMessageBox.warning(self,'Backup exists','Choose a different filename. Backups never overwrite.'); return
            if QMessageBox.question(self,'Replace ZIP?','Explicitly replace this existing ZIP?\n'+out,QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
            force=True
        self.nav.setCurrentRow(2); self.archive_summary.setText('Creating '+mode+' archive…'); self.result_path.setText(out)
        self.last_result=None; self.last_file=None; self.result_error=None
        self.start('Creating archive',lambda progress:self.backend.archive(self.config,mode,out,True,force,privacy,progress),self.show_result,True)

    def make_remote_archive(self,mode):
        if mode not in ('light','full') or not self.backend.supports('archive.create'):return
        r=self.current_context
        if r.get('repo_status')!='ready':return
        privacy=self.privacy.currentData(); repo=r['repo']; head=r['head']
        message=('Private agent audit may include sensitive connection metadata.' if privacy=='private' else 'Credential-excluding audit is not guaranteed free of sensitive data. Review before sharing.')
        message+='\n\nHost: '+self.backend.host_label+'\nSource: '+repo+'\nHEAD: '+head+'\n'+self.archive_destination.text()+'\nMode: '+mode+'\nServer chooses filename. No overwrite. Proceed?'
        if QMessageBox.question(self,'Review remote audit',message,QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        self.nav.setCurrentRow(2); self.archive_summary.setText('Creating remote '+mode+' archive…'); self.result_path.setText('Server-managed destination'); self.last_result=None; self.last_file=None; self.result_error=None
        self.start('Creating remote archive',lambda progress:self.backend.create_reviewed(mode,privacy,repo,head,progress),self.show_result,True)

    def verify(self):
        start=self.backend.verification_start(self.last_file)
        file=self.desktop.choose_file(self,'Select Light archive',start,'ZIP (*.zip)')
        if file:self.begin_verify(file,self.privacy.currentData())

    def verify_last(self):
        if self.last_light:self.begin_verify(*self.last_light)

    def begin_verify(self,file,privacy):
        self.archive_summary.setText('Verifying Light archive ('+privacy+')…'); self.result_path.setText(file)
        self.last_result=None; self.last_file=None; self.result_error=None
        self.start('Verifying Light archive',lambda:self.backend.verify_light(self.config,file,privacy),self.show_result)

    def show_result(self,r):
        self.last_result=r; self.last_file=r.get('archive'); self.result_error=None
        if r.get('mode')=='light':self.last_light=(self.last_file,r.get('privacy','private'))
        if r.get('mode')!='verify-light' and self.last_file:
            self.last_directory=self.backend.archive_parent(self.last_file)
            self.audit_browse_directory='' if self.remote else self.last_directory; self.audit_refresh_pending=True
        lines=['PASS — '+('Independent Light verification' if r.get('mode')=='verify-light' else 'Archive created and checked'), 'Files: '+str(r.get('files','—'))+'  •  Policy: '+r.get('privacy','private')]
        if 'compressed_bytes' in r: lines.append(f"Size: {r['compressed_bytes']/1048576:.2f} MiB  •  Symlinks: {r.get('symlinks',0)}")
        if r.get('additional_exclusions'):lines.append('Additional policy exclusions: '+str(len(r['additional_exclusions'])))
        if 'selected_tracked' in r:lines.append('Tracked: '+str(r['selected_tracked'])+'  •  Untracked: '+str(r['selected_untracked']))
        self.archive_summary.setText('\n'.join(lines)); self.result_path.setText(self.last_file or '')
        self.footer.setText('PASS • '+('Independent verification' if r.get('mode')=='verify-light' else 'Archive completed'))

    def jump_to_audits(self):
        self.stack.widget(2).ensureWidgetVisible(self.audit_tree,0,12)

    def audit_rows(self):
        return [self.audit_tree.topLevelItem(i).data(0,Qt.ItemDataRole.UserRole)
                for i in range(self.audit_tree.topLevelItemCount())
                if self.audit_tree.topLevelItem(i).checkState(0)==Qt.CheckState.Checked]

    def update_audit_actions(self,*args):
        if not hasattr(self,'audit_tree') or len(self.audit_buttons)!=6:return
        rows=self.audit_rows(); idle=self.worker is None; single=idle and len(rows)==1
        self.audit_tree.setEnabled(idle)
        for b in self.audit_buttons[:3]: b.setEnabled(single)
        self.audit_buttons[3].setEnabled(single and rows[0]['mode']=='light')
        self.audit_buttons[4].setEnabled(idle and bool(rows) and all(r['deletable'] for r in rows))
        self.audit_buttons[5].setEnabled(idle and bool(self.audit_inventory))
        if self.remote:
            if hasattr(self, 'audit_download_btn'):
                self.audit_download_btn.setEnabled(single and self.backend.supports('artifact.review'))
            for i in (0,2,4):
                self.audit_buttons[i].setEnabled(False); self.audit_buttons[i].setToolTip('Server-side opening and deletion are unavailable.')
            self.audit_buttons[3].setEnabled(single and self.backend.supports('archive.verify-light') and rows[0]['mode']=='light')
        self.audit_selected.setText(f'{len(rows)} selected • {sum(r["bytes"] for r in rows)/1048576:.2f} MiB'+ ('\n'+rows[0]['path'] if len(rows)==1 else '')+('\n'+ '\n'.join(sorted({r['reason'] for r in rows if r['reason']})) if any(r['reason'] for r in rows) else ''))

    def set_audit_checks(self,checked):
        self.audit_tree.blockSignals(True)
        for i in range(self.audit_tree.topLevelItemCount()):
            self.audit_tree.topLevelItem(i).setCheckState(0,Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self.audit_tree.blockSignals(False); self.update_audit_actions()

    def browse_audits(self):
        if self.worker:return
        directory=self.desktop.choose_directory(self,'Browse audit ZIP directory',self.backend.browse_start(self.audit_browse_directory))
        if directory:self.audit_browse_directory=directory; self.refresh_audits()

    def refresh_audits(self,checked=False):
        if self.worker:return
        previous=self.footer.text()
        def load():
            try:return self.backend.list_audits(self.config,None if self.remote else self.audit_browse_directory or None)
            except Exception as exc:
                if self.remote:raise
                return {'entries':[],'locations':[],'warnings':[str(exc)],'bytes':0}
        self.start('Refreshing audit inventory',load,lambda r:self.display_audits(r,previous))

    def display_audits(self,result,previous):
        # No stale selections survive a changed identity or a changed workspace.
        selected={(r['path'],r['identity']) for r in self.audit_rows()}
        self.audit_inventory=result; tree=self.audit_tree; tree.blockSignals(True); tree.setSortingEnabled(False); tree.clear()
        for r in result['entries']:
            item=AuditItem([r['name'],r['mode'].title(),r['privacy'],f'{r["bytes"]/1048576:.2f} MiB',r['modified'].replace('T',' ')[:19]])
            item.setData(0,Qt.ItemDataRole.UserRole,r); item.setFlags(item.flags()|Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0,Qt.CheckState.Checked if (r['path'],r['identity']) in selected else Qt.CheckState.Unchecked)
            item.setToolTip(0,r['path']+('\n'+r['reason'] if r['reason'] else '')); tree.addTopLevelItem(item)
        tree.setSortingEnabled(True); tree.blockSignals(False)
        self.audit_summary.setText(f'{len(result["entries"])} audit ZIPs • {result["bytes"]/1048576:.2f} MiB'+(' • '+str(len(result['warnings']))+' inventory warnings' if result['warnings'] else '')+'\nLocations: '+(' · '.join(result['locations']) or 'none'))
        self.footer.setText(previous)
        self.update_audit_actions()

    def audit_details(self):
        detail_dialog(self,'Audit inventory — private paths',json.dumps(self.audit_inventory,indent=2,ensure_ascii=True))

    def open_selected_folder(self):
        rows=self.audit_rows()
        if len(rows)==1 and not self.desktop.open_folder(self,rows[0]['directory']): QMessageBox.warning(self,'Folder not opened','Use Copy path to locate the archive.')

    def copy_selected_path(self):
        rows=self.audit_rows()
        if len(rows)==1: QApplication.clipboard().setText(rows[0]['path'])

    def open_selected_archive(self):
        rows=self.audit_rows()
        if len(rows)==1 and not self.desktop.open_archive(self,rows[0]['path']): QMessageBox.warning(self,'Archive not opened','Use Copy path to locate the archive.')

    def verify_selected(self):
        rows=self.audit_rows()
        if len(rows)!=1 or rows[0]['mode']!='light':return
        r=rows[0]; privacy=r['privacy']
        if privacy=='unknown':
            response=QMessageBox.question(self,'Unknown audit privacy','Verify using private agent policy? Choose No for credential-excluding policy.',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)
            if response==QMessageBox.StandardButton.Cancel:return
            privacy='private' if response==QMessageBox.StandardButton.Yes else 'shareable'
        self.begin_verify(r['path'],privacy)

    def delete_selected(self):
        rows=self.audit_rows()
        if not rows or not all(r['deletable'] for r in rows):return
        if QMessageBox.question(self,'Permanently delete selected audits?',f'Delete {len(rows)} reviewed audit ZIP(s)? This cannot be undone.\n\n'+'\n'.join(r['path'] for r in rows),QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        self.start('Deleting selected audits',lambda:self.backend.delete_audits(self.config,rows,True),self.deleted_audits)

    def deleted_audits(self,result):
        deleted=result['deleted']
        if self.last_file in deleted:
            self.last_file=None; self.last_result=None; self.result_path.setText(''); self.archive_summary.setText('Previous archive deleted.')
        if self.last_light and self.last_light[0] in deleted:self.last_light=None
        self.footer.setText(result['status']+' • Deleted '+str(len(deleted))+' audit ZIP(s)')
        if result['status']!='PASS': detail_dialog(self,'Deletion outcome',json.dumps(result,indent=2,ensure_ascii=True))
        self.audit_refresh_pending=True

    def open_folder(self):
        if self.last_file and not self.desktop.open_folder(self,self.backend.archive_parent(self.last_file)): QMessageBox.warning(self,'Folder not opened','Use Copy path to locate the archive.')

    def copy_path(self):
        if self.last_file: QApplication.clipboard().setText(self.last_file)

    def copy_result(self):
        if self.last_result is not None: QApplication.clipboard().setText(json.dumps(self.last_result,indent=2,ensure_ascii=True))
        elif self.result_error: QApplication.clipboard().setText(self.result_error)

    def start(self,message,fn,on_result,with_progress=False):
        if self.worker:return
        if not self.router_actions_page.action:
            self.activity.setText(message+'…')
        if not self.runtime.isActive():
            self.started_at=monotonic()
            self.update_elapsed()
            self.runtime.start()
            self.elapsed.show()
        self.activity.show()
        self.footer.setText(message+'…'); self.progress.show(); self.refresh_btn.setEnabled(False)
        self._on_result=on_result
        self.journal.start(message)
        self.worker=Worker(fn,with_progress)
        self.job_number=getattr(self,'job_number',0)+1
        self.worker.log_context=dict(job=self.job_number,remote=self.remote,
                                     callback=getattr(on_result,'__name__',''))
        queued=Qt.ConnectionType.QueuedConnection
        self.worker.result.connect(self.receive_result,queued); self.worker.failed.connect(self.failure,queued); self.worker.progress.connect(self.receive_progress,queued); self.worker.finished.connect(self.done,queued)
        self.update_action_state(); self.worker.start()

    @Slot(object)
    def receive_result(self,result):
        self._handling_terminal = True
        try:
            self._on_result(result)
            self.journal.finish(result)
        except Exception as exc:
            self.pending_operation=None
            app_log.emit(1,'worker.callback',exc=exc,job=self.job_number)
            self.journal.finish(error=str(exc))
            self.report_failure(str(exc))
        finally:
            self.finish_terminal()

    def finish_terminal(self):
        self._handling_terminal = False
        if self._finish_pending:
            self._finish_pending = False
            self.done()

    @Slot(str)
    def receive_progress(self,message):
        app_log.emit(3,'worker.progress',job=self.job_number,size=len(message))
        if self.router_actions_page.devices.active:
            self.router_actions_page.devices.progress(message)
        if self.tests_panel.plan:
            self.tests_panel.progress(message)
            if message.startswith('suite:'):
                return
        self.footer.setText(message[:180])
        self.activity.setText(message[:88])

    @Slot(str)
    def failure(self,msg):
        self._handling_terminal = True
        try:
            self.pending_operation=None
            self.journal.finish(error=msg)
            self.report_failure(msg)
        finally:
            self.finish_terminal()

    def report_failure(self, msg):
        if self._on_result is getattr(self.picker, 'scan_callback', None):
            self.picker.note.setText(msg)
            self.footer.setText('Checkout scan unavailable')
            return
        if self._on_result == self.tests_panel.finished:
            self.tests_panel.plan = None
            self.tests_panel.status.setText('Run did not return a result')
            self.tests_panel.output.setPlainText(msg)
        if self._on_result==self.show_result:
            self.result_error=msg
            self.archive_summary.setText(('OUTCOME UNKNOWN\n' if 'OUTCOME UNKNOWN' in msg else 'REFUSED / FAILED\n')+msg)
        if self._on_result==self.deleted_audits:self.audit_refresh_pending=True
        if self._on_result in (self.router_guide_ready,self.remote_key_created):self.identity_status.setText('Identity operation failed: '+msg)
        if self._on_result in (self.show_docs_preview, self.show_docs_fixture):
            self.docs_status.setText(msg)
        if hasattr(self, 'router_actions_page'):
            self.router_actions_page.handle_failure(self._on_result, msg)
        if hasattr(self, 'router_backups_panel'):
            self.router_backups_panel.handle_failure(self._on_result, msg)
        if self._on_result==self.router_actions_page.devices.finished:
            self.router_actions_page.devices.active=False
            self.router_actions_page.devices.note.setText('No verified result. Review device status before retrying.')
        self.progress.hide()
        self.footer.setText('OUTCOME UNKNOWN • Reconnect and inspect host settings / inventory' if 'OUTCOME UNKNOWN' in msg else 'Operation failed or was refused'); QMessageBox.warning(self,'Operation failed or refused',msg)

    @Slot()
    def done(self):
        # A modal result dialog runs a nested Qt loop that can deliver finished.
        # Complete the callback first, including any reviewed follow-up action.
        if self._handling_terminal:
            self._finish_pending = True
            return
        self.progress.hide()
        worker,self.worker=self.worker,None
        worker.deleteLater()
        self.update_action_state()
        if self._closing_remote:
            QTimer.singleShot(0,self.close); return
        if self.remote and not self.backend.connected():
            app_log.emit(1,'ssh.lost',severity='warning')
            self.pending_operation=None
            self.workspace_refresh_pending=self.audit_refresh_pending=self.scan_pending=False
            self.router_actions_page.follow.setChecked(False)
            if self.router_actions_page.action:
                self.router_actions_page.action=None
                self.router_actions_page.action_status.setText('Connection lost · check Operation history before retrying.')
                self.journal.refresh()
            if self.tests_panel.plan:
                self.tests_panel.connection_lost()
            self.activity.hide()
            self.elapsed.hide()
            self.runtime.stop()
            self.update_action_state()
            return
        if self.pending_operation:
            action, self.pending_operation = self.pending_operation, None
            self.start(*action)
            return
        if not self.router_actions_page.action:
            self.runtime.stop()
            self.elapsed.hide()
            self.activity.hide()
            self.home_recent.setText('Last activity · '+self.footer.text()[:180])
        if self.action_pending():
            return
        if self.workspace_refresh_pending:
            self.workspace_refresh_pending=False; self.refresh(saved=True); return
        if self.scan_pending:
            self.scan_pending = False
            self.picker.scan()
            if self.worker:
                return
        if self.audit_refresh_pending:
            self.audit_refresh_pending=False
            if not self.remote or self.backend.connected():self.refresh_audits()

    def closeEvent(self,event):
        if self.worker: QMessageBox.information(self,'Operation in progress','Allow the operation to finish before closing.'); event.ignore(); return
        if self.remote and not self.backend.closed:
            event.ignore(); self._closing_remote=True; self.audit_refresh_pending=False
            self.start('Disconnecting SSH session',self.backend.close,lambda _:None); return
        try:
            self.desktop.save_preferences(self.settings,self.saveGeometry(),self.last_directory)
            self.picker.save_preferences()
            from . import comparison_gui
            comparison_gui.save(self)
        except Exception: pass  # cosmetic state must not prevent closing
        event.accept()
        if not self._close_notified:
            self._close_notified=True
            self.workspace_closed.emit()


def launch(repo=None,profile=None,remote=False,local=False):
    import sys
    from .workspace_gui import WorkspaceController
    from .desktop import application_icon, windows_app_id
    if sys.platform == 'win32':
        windows_app_id()
    app=QApplication.instance() or QApplication([]); app.setStyle('Fusion'); app.setStyleSheet(STYLE)
    app.setWindowIcon(application_icon())
    if sys.platform.startswith('linux'):
        app.setDesktopFileName('mervlan-tools-portable')
    # The controller owns exit decisions during window replacement.
    app_log.watch_desktop(app)
    app.setQuitOnLastWindowClosed(False)
    controller=WorkspaceController(app,repo,profile,local_allowed=sys.platform.startswith('linux'))
    controller.start('remote' if remote else 'local' if local else 'launcher')
    return app.exec()
