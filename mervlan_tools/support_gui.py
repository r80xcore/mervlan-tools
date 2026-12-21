"""Desktop and host application logs. No router operations or evidence."""
import json
import sys
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog,
                               QHBoxLayout, QPlainTextEdit, QVBoxLayout)
from . import app_log
from .gui import button, label

LEVELS = ['0 · Off', '1 · Errors and warnings', '2 · Activity', '3 · Debug']


def local_rows(scope):
    rows = app_log.events(hours=scope or 336,limit=1000 if scope else 16000)
    if scope:
        return rows
    process = app_log.PROCESS
    if scope is None:
        previous = (r for r in rows if r['process'] != process and r.get('role','desktop')=='desktop')
        process = max(previous, key=lambda r: r['time'], default={}).get('process')
    return [r for r in rows if r['process'] == process][-1000:]


class Support(QDialog):
    def __init__(self, w):
        super().__init__(w)
        self.w = w
        self.setWindowTitle('Logging and support')
        self.resize(820, 600)
        layout = QVBoxLayout(self)
        layout.addWidget(label('Use 1 for daily work. Level 2 adds operations and timings. Level 3 adds polling and display details. '
                               'Changes apply to future events. Turning logging off keeps existing logs.'))
        def line(*widgets):
            row = QHBoxLayout()
            for item in widgets:
                row.addWidget(item)
            layout.addLayout(row)

        self.local = QComboBox()
        self.local.addItems(LEVELS)
        self.local.setCurrentIndex(app_log.level())
        line(label('Windows client' if sys.platform == 'win32' else 'Local Ubuntu account'),
             self.local, button('Apply locally', self.apply_local))
        self.capacity=QComboBox()
        self.capacity.setToolTip('Storage is shared by tools processes under this local account. Apply locally saves both settings.')
        for n in app_log.CAPS:
            self.capacity.addItem(f'{n:,} events',n)
        self.capacity.setCurrentIndex(self.capacity.findData(app_log.capacity()))
        line(label('Local limit · oldest events expire first, up to 14 days'),self.capacity)
        self.include = QCheckBox('Include Ubuntu host')
        self.include.setVisible(bool(w and w.remote))
        self.readable = w and w.remote and w.backend.supports('logging.read')
        if self.readable:
            self.host = QComboBox()
            self.host.addItems(LEVELS)
            self.host.setCurrentIndex(-1)
            self.host.setPlaceholderText('Read level first')
            self.host.setEnabled(False)
            self.apply = button('Apply on host', self.apply_host)
            self.apply.setEnabled(False)
            line(label('Ubuntu host'), self.host, button('Read level', self.read_level), self.apply)
            if not w.backend.supports('logging.set'):
                layout.addWidget(label('To edit the host level, enable configuration writes and reconnect.'))
        elif w and w.remote:
            layout.addWidget(label('Host logs unavailable. Connect to a compatible Ubuntu toolkit.'))
        self.scope = QComboBox()
        for title, hours in [('Last 24 hours',24),('Last 7 days',168),
                             ('Current desktop session',0),('Previous logged desktop session',None)]:
            self.scope.addItem(title, hours)
        line(self.scope, self.include, button('Refresh preview', self.preview))
        self.note = label('')
        if app_log.problem():
            layout.addWidget(label(app_log.problem(), "warning"))
        layout.addWidget(self.note)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setLineWrapMode(QPlainTextEdit.NoWrap)
        layout.addWidget(self.view)
        layout.addWidget(label('Review the listed events before sharing. Support ZIP excludes raw router evidence. '
                               'Session filters apply only to this desktop.'))
        self.save = button('Save support ZIP…', self.export, True)
        line(self.save, button('Close', self.reject))
        self.scope.currentIndexChanged.connect(self.invalidate)
        self.include.toggled.connect(self.invalidate)
        self.invalidate()
        self.preview()

    def done(self, result):
        if self.isEnabled():
            super().done(result)

    def invalidate(self):
        self.include.setEnabled(bool(self.readable and self.scope.currentData()))
        self.view.clear()
        self.save.setEnabled(False)
        self.note.setText('Refresh preview to load the selected logs.')

    def apply_local(self):
        try:
            if self.capacity.currentData() in app_log.CAPS:
                app_log.set_capacity(self.capacity.currentData())
            app_log.set_level(self.local.currentIndex())
            self.note.setText('Local settings saved. The event limit applies on the next logged event.')
        except (OSError, ValueError):
            self.note.setText('Could not save the desktop logging level. Check local storage permissions.')
        self.local.setCurrentIndex(app_log.level())

    def request(self, fn, complete):
        w = self.w
        if w.worker or w.action_pending() or not w.backend.connected():
            self.note.setText('Host unavailable or busy. Retry when connected and idle.')
            return
        self.note.setText('Waiting for Ubuntu…')
        self.setEnabled(False)
        def received(result):
            self.setEnabled(True)
            self.host.setCurrentIndex(result['level'])
            writable = w.backend.supports('logging.set')
            self.host.setEnabled(writable)
            self.apply.setEnabled(writable)
            complete(result)
        def finished():
            if not self.isEnabled():
                self.setEnabled(True)
                self.note.setText('Host request failed. Check the connection and retry.')
        w.start('Checking application logging settings', fn, received)
        if w.worker:
            w.worker.finished.connect(finished)

    def read_level(self):
        backend = self.w.backend
        self.request(lambda: backend.log_info(0), lambda _: self.note.setText('Host level loaded.'))

    def apply_host(self):
        backend, value = self.w.backend, self.host.currentIndex()
        self.request(lambda: backend.set_log_level(value), lambda _: self.note.setText('Host level saved.'))

    def preview(self):
        self.invalidate()
        hours = self.scope.currentData()
        try:
            self.rows = local_rows(hours)
        except (OSError, ValueError):
            self.note.setText('Cannot read desktop logs. Check local storage permissions.')
            return
        if self.include.isEnabled() and self.include.isChecked():
            backend = self.w.backend
            self.request(lambda: backend.log_info(hours), self.display)
        else:
            self.display({'events': []})

    def display(self, result):
        self.host_rows = result['events']
        text = []
        for source, rows in [('Desktop',self.rows),('Ubuntu host',self.host_rows)]:
            if rows:
                text.append(source)
                text.extend(json.dumps(row, ensure_ascii=False) for row in rows)
        self.view.setPlainText('\n'.join(text))
        self.save.setEnabled(bool(text))
        counts = f'{len(self.rows)} desktop events · {len(self.host_rows)} host events'
        if len(self.rows) >= 1000 or result.get('limited'):
            counts += ' · Preview limit reached. ZIP contains only the displayed events.'
        if result.get('storage_warning'):
            counts += ' · Ubuntu log storage may be incomplete.'
        self.note.setText(counts if text or result.get('storage_warning') else 'No recorded events in this selection. Level 1 only records errors and warnings.')

    def export(self):
        path = QFileDialog.getSaveFileName(self, 'New support ZIP', 'tools-support.zip', 'ZIP (*.zip)')[0]
        if path:
            try:
                app_log.export(path, self.rows, self.host_rows)
                self.note.setText('Support ZIP saved locally.')
            except (OSError, ValueError):
                self.note.setText('Could not save ZIP. Choose a new filename in a writable folder.')


def show(w=None):
    dialog = Support(w)
    dialog.exec()
    dialog.setParent(None)
    dialog.deleteLater()
