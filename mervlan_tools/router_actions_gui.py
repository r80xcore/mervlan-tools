"""Router actions page, using the workspace's worker and operational adapter."""
from . import app_log
from time import monotonic

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QMessageBox, QPlainTextEdit

from .gui import button, card, label


class RouterActionsPage:
    def __init__(self, window, layout):
        self.window = window
        self.targets = {}
        self.current_log = None
        self.action = None
        self.deadline = 0
        self.confirming = False
        self.last_action_check = 0

        actions = card(layout, 'MAIN router actions')
        grid = QGridLayout()
        actions.addLayout(grid)
        self.controls = {}
        for index, (action, text, nodes) in enumerate((
                ('apply', 'Apply', False), ('apply-with-nodes', 'Apply + Nodes', True),
                ('apply-nodes', 'Nodes only', True), ('sync', 'Sync Nodes', True),
                ('sync-settings', 'Sync settings only', True), ('rebuild-mac', 'Rebuild MAC Shield', False))):
            control = button(text + '…', lambda checked=False, key=action: self.confirm_action(key))
            grid.addWidget(control, index // 3, index % 3)
            self.controls[action] = control, text, nodes
        self.settings = button('Edit MAIN settings…', lambda: self.window.open_router_settings())
        grid.addWidget(self.settings, 2, 0)
        self.settings_preview = button('Preview settings migration…', lambda: self.window.open_router_settings_preview())
        grid.addWidget(self.settings_preview, 2, 1)
        self.action_status = label('', 'sub')
        actions.addWidget(self.action_status)

        from .device_gui import DevicePanel
        self.devices = DevicePanel(self,layout)
        self.on_status = lambda text: None
        grid.addWidget(button('Open logs', self.open_logs),2,2)
        logs = card(layout, 'Source logs', 'Each tab keeps its last snapshot. Follow polls only the selected source while Logs is visible.')
        self.log_card = logs.parentWidget()
        controls = QHBoxLayout()
        logs.addLayout(controls)
        self.load = button('Load devices', self.window.load_router_targets)
        controls.addWidget(self.load)
        self.device = QComboBox()
        self.device.setAccessibleName('Log device')
        controls.addWidget(self.device)
        self.log = QComboBox()
        self.log.setAccessibleName('Log source')
        controls.addWidget(self.log)
        self.reload = button('Refresh log', self.refresh_log)
        controls.addWidget(self.reload)
        self.follow = QCheckBox('Follow live')
        controls.addWidget(self.follow)
        self.log_status = label('', 'sub')
        logs.addWidget(self.log_status)
        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setAccessibleName('Router source log')
        self.log_text.setMinimumHeight(300)
        from .log_view_gui import LogView
        self.viewer = LogView(self,logs)
        self.device.currentIndexChanged.connect(self.device_changed)
        self.log.currentIndexChanged.connect(self.log_changed)
        self.follow.toggled.connect(lambda checked: self.tick() if checked else None)
        self.timer = QTimer(window)
        self.timer.setInterval(2500)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def build_logs(self,layout):
        layout.addWidget(self.log_card)
        self.log_card.show()

    def open_logs(self):
        self.window.nav.setCurrentRow(9)

    def supports(self, operation, method):
        if self.window.remote:
            return self.window.backend.supports(operation)
        return callable(getattr(self.window.backend, method, None))

    def set_targets(self, targets):
        previous_main = self.targets.get('MAIN')
        if targets != self.targets:
            self.follow.setChecked(False)
            self.viewer.reset()
        self.targets = dict(targets)
        self.devices.targets(targets)
        if previous_main != self.targets.get('MAIN'):
            self.action = None
        selected = self.device.currentData()
        self.device.blockSignals(True)
        self.device.clear()
        for role, router in targets.items():
            trust = 'pinned' if router.get('fingerprint') else 'untrusted'
            self.device.addItem(f'{role} · {trust}', role)
        previous = self.device.findData(selected)
        self.device.setCurrentIndex(previous if previous >= 0 else 0)
        self.device.blockSignals(False)
        self.device_changed()

    def device_changed(self):
        previous = self.log.currentData()
        self.log.blockSignals(True)
        self.log.clear()
        role = self.device.currentData()
        if role:
            self.log.addItem('VLAN manager', 'manager')
            self.log.addItem('Boot & Startup', 'boot')
            if role == 'MAIN':
                self.log.addItem('CLI output', 'cli')
            else:
                self.log.addItem('Latest node Apply', 'apply')
                self.log.addItem('MAIN Sync worker CLI', 'worker-cli')
                self.log.addItem('MAIN Sync worker VLAN', 'worker-vlan')
                self.log.addItem('MAIN Sync worker stdout', 'worker-stdout')
        index = self.log.findData(previous)
        self.log.setCurrentIndex(index if index >= 0 else 0)
        self.log.blockSignals(False)
        self.log_changed()

    def log_changed(self):
        self.current_log = None
        self.viewer.select()
        self.update_state()

    def update_state(self):
        busy = self.window.worker is not None or self.window._closing_remote or self.confirming
        main = bool(self.targets.get('MAIN', {}).get('fingerprint'))
        nodes = any(role != 'MAIN' for role in self.targets)
        can_act = self.supports('router.action', 'run_router_action')
        waiting = self.action is not None
        for control, _, needs_node in self.controls.values():
            control.setEnabled(not busy and not waiting and main and can_act and (nodes or not needs_node))
        can_settings = self.supports('router.settings-review', 'review_router_settings')
        self.settings.setEnabled(not busy and not waiting and main and can_settings)
        self.settings_preview.setEnabled(not busy and not waiting and main and can_settings)
        if not waiting:
            if not main and not self.targets:
                self.action_status.setText('Load devices to select a pinned MAIN.')
            elif not main:
                self.action_status.setText('Verify MAIN in Diagnostics.')
            elif not can_act:
                self.action_status.setText('Select router action permission in the saved connection and reconnect.')
            elif self.action_status.text() in (
                'Load devices to select a pinned MAIN.',
                'Verify MAIN in Diagnostics.',
                'Select router action permission in the saved connection and reconnect.',
            ):
                self.action_status.clear()
        can_read = self.supports('router.logs', 'read_router_log')
        role = self.device.currentData()
        source = self.log.currentData() or ''
        log_role = 'MAIN' if source.startswith('worker-') else role
        trusted = bool(self.targets.get(log_role, {}).get('fingerprint'))
        self.load.setEnabled(not busy and not waiting and self.supports('router.targets', 'router_targets'))
        self.device.setEnabled(not busy)
        self.log.setEnabled(not busy)
        self.reload.setEnabled(not busy and trusted and can_read)
        self.follow.setEnabled(trusted and can_read)
        self.viewer.tabs.setEnabled(not busy)
        if not can_read:
            self.log_status.setText('Enable router actions in the saved connection and reconnect.')
        elif not role:
            self.log_status.setText('Load devices to select a source.')
        elif not trusted:
            self.log_status.setText('Verify this device in Diagnostics first.')
        self.devices.update()

    def confirm_action(self, action):
        control, text, _ = self.controls[action]
        if not control.isEnabled() or self.window.draft_settings() != self.window.config:
            return
        main = self.targets['MAIN']
        target = {key: main[key] for key in ('role', 'host', 'port', 'fingerprint')}
        self.confirming = True
        try:
            choice = QMessageBox.question(
                self.window, 'Confirm router action',
                f"{text} on MAIN at {target['host']}:{target['port']}?\n{target['fingerprint']}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        finally:
            self.confirming = False
        if choice == QMessageBox.StandardButton.Yes:
            self.window.start(text, lambda: self.window.backend.run_router_action(
                self.window.config, action, target, True), self.action_started)

    def action_started(self, result):
        self.action = result
        self.deadline = monotonic() + 180
        self.last_action_check = 0
        state = 'Dispatch unverified' if result['status'] == 'unknown' else 'Submitted'
        self.action_status.setText(f"{state} · {result['token']}")
        self.on_status(self.action_status.text())
        self.window.footer.setText('Waiting for MerVLAN action status')

    def check_action(self):
        pending = self.action
        self.last_action_check = monotonic()
        self.window.start('Checking MerVLAN action status', lambda: self.window.backend.read_router_action(
            self.window.config, pending['action'], pending['token']), self.action_checked)

    def action_checked(self, result):
        status = result['status']
        app_log.emit(1 if status in ('failed','stale','unknown') else 2,'router.status',reason=status)
        text = self.controls[result['action']][1]
        if status in ('complete', 'failed', 'stale') or monotonic() >= self.deadline:
            self.action = None
            if status not in ('complete', 'failed'):
                status = 'Outcome unknown. Inspect the router logs before retrying.'
            self.action_status.setText(f"{text} · {status} · {result['token']}")
        else:
            self.action_status.setText(f"{text} · {status} · {result['token']}")
        self.on_status(self.action_status.text())
        self.window.footer.setText(self.action_status.text())
        # Status polling and log reads share a sequential transport.
        if (self.log_text.isVisible() and self.follow.isEnabled() and not self.viewer.pause.isChecked()
                and self.window.draft_settings() == self.window.config):
            role, source = self.device.currentData(), self.log.currentData()
            self.window.pending_operation = ('Refreshing action log',
                lambda: self.window.backend.read_router_log(self.window.config, role, source),
                self.log_received)

    def refresh_log(self):
        if not self.reload.isEnabled() or self.window.worker or self.window.draft_settings() != self.window.config:
            return
        self.viewer.pause.blockSignals(True)
        self.viewer.pause.setChecked(False)
        self.viewer.pause.blockSignals(False)
        role, source = self.device.currentData(), self.log.currentData()
        self.window.start('Reading router source log', lambda: self.window.backend.read_router_log(
            self.window.config, role, source), self.log_received)

    def log_received(self, result):
        status, text = result['status'], result['text']
        state = {'ok': 'Log updated', 'truncated': 'Showing the last 64 KiB',
                 'missing': 'Log missing', 'unavailable': 'Log unavailable'}[status]
        app_log.emit(1 if status!='ok' else 3,'ui.log_received',size=len(text),reason=status,
                     severity='warning' if status!='ok' else 'debug',paused=self.viewer.pause.isChecked(),
                     changed=text!=self.current_log,follow=self.follow.isChecked())
        self.viewer.receive(text,state)
        self.window.footer.setText(state)

    def handle_failure(self, callback, msg):
        if callback == self.action_checked and self.action is not None:
            pending, self.action = self.action, None
            text = self.controls[pending['action']][1]
            self.action_status.setText(f"{text} · Status check failed · {pending['token']}")
            self.on_status(self.action_status.text())
        elif callback == self.log_received:
            self.follow.setChecked(False)
            self.log_status.setText('Log refresh failed')

    def tick(self):
        if self.action or self.follow.isChecked():
            app_log.emit(3,'ui.poll',visible=self.log_text.isVisible(),follow=self.follow.isChecked(),
                         paused=self.viewer.pause.isChecked(),busy=bool(self.window.worker))
        if (self.window.worker or self.confirming or QApplication.activeModalWidget()
                or self.window._closing_remote or getattr(self.window, '_switch_pending', False)):
            return
        if (self.action and self.supports('router.action-status', 'read_router_action')
                and monotonic() - self.last_action_check >= 4):
            self.check_action()
        elif (self.log_text.isVisible() and self.follow.isChecked() and not self.viewer.pause.isChecked()):
            self.refresh_log()
