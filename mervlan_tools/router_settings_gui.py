"""Dialogs for review and save of the supported MAIN settings."""

import json
from PySide6.QtCore import Qt
from .settings_merge import IDENTITY
from PySide6.QtWidgets import (QTableWidget, QTableWidgetItem, QLineEdit, QMessageBox, QHeaderView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QLabel, QPlainTextEdit, QVBoxLayout)


FIELD_LABELS = {
    'EXPERIMENTAL': ('Experimental features', {'0': 'Off', '1': 'On'}),
    'HTML_CLIENT_REFRESH_MINUTES': ('WebUI client refresh', {'0': 'Off', **{
        str(value): f'{value} min' for value in (5, 10, 15, 30, 60)}}),
    'NODE_PARALLELISM': ('Concurrent node jobs', {str(value): str(value) for value in range(1, 6)}),
}


class RouterSettingsDialog(QDialog):
    def __init__(self, parent, review, writable):
        super().__init__(parent)
        self.review = review
        self.setWindowTitle('Review live MAIN settings')
        self.resize(840, 660)
        layout = QVBoxLayout(self)
        description = QLabel('Edit MAIN settings. Double-click a value below. Arrays use JSON. Device identity is read-only. Saving verifies the reviewed file and keeps '
                             'a private copy of the original on Ubuntu.')
        description.setWordWrap(True)
        layout.addWidget(description)
        form = QFormLayout()
        layout.addLayout(form)
        self.fields = {}
        for key, (title, choices) in FIELD_LABELS.items():
            if key not in review['values']:
                continue
            select = QComboBox(self)
            for value, label in choices.items():
                select.addItem(label, value)
            select.setCurrentIndex(select.findData(review['values'][key]))
            select.setEnabled(writable)
            self.fields[key] = select
            form.addRow(title, select)
        self.disable_sync = QCheckBox('Disable automatic settings sync', self)
        self.disable_sync.setChecked(review['disable_auto_sync'])
        self.disable_sync.setEnabled(writable and review['can_toggle'])
        if not review['nodes_configured']:
            self.disable_sync.setToolTip('No nodes are configured in the live settings.')
        layout.addWidget(self.disable_sync)
        self.search = QLineEdit()
        self.search.setPlaceholderText('Filter settings by section or name')
        layout.addWidget(self.search)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(['Setting', 'Value'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table, 1)
        self.originals = {}
        for path, value in review.get('fields', {}).items():
            if path in {'General.' + k for k in self.fields} or (
                    path == 'General.AUTO_SYNC_SETTINGS' and review['can_toggle']):
                continue
            row = self.table.rowCount()
            self.table.insertRow(row)
            name = QTableWidgetItem(path)
            name.setFlags(name.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, 0, name)
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            cell = QTableWidgetItem(text)
            if path in IDENTITY or not writable:
                cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, 1, cell)
            self.originals[path] = text
        self.table.itemChanged.connect(self.update_save)
        self.search.textChanged.connect(self.filter_fields)
        self.sync_after = QCheckBox('Sync settings only to configured nodes after verification')
        self.sync_after.setEnabled(writable)
        layout.addWidget(self.sync_after)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                        | QDialogButtonBox.StandardButton.Cancel)
        self.save_button = self.buttons.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.setText('Save reviewed settings')
        self.save_button.setAutoDefault(False)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        layout.addWidget(self.buttons)
        for select in self.fields.values():
            select.currentIndexChanged.connect(self.update_save)
        self.disable_sync.toggled.connect(self.update_save)
        self.writable = writable
        self.update_save()
        self.buttons.accepted.connect(self.validate_changes)
        self.buttons.rejected.connect(self.reject)

    def filter_fields(self, text):
        for i in range(self.table.rowCount()):
            self.table.setRowHidden(i, text.casefold() not in self.table.item(i,0).text().casefold())

    def validate_changes(self):
        try:
            self.changes()
        except ValueError:
            QMessageBox.warning(self, 'Invalid setting', 'Check the JSON syntax of edited arrays and numeric values.')
            return
        self.accept()

    def changes(self, raw=False):
        result = {key: select.currentData() for key, select in self.fields.items()
                if select.currentData() != self.review['values'][key]}

        for i in range(self.table.rowCount()):
            path = self.table.item(i,0).text()
            text = self.table.item(i,1).text()
            if text != self.originals[path]:
                result[path] = text if raw or isinstance(self.review['fields'][path], str) else json.loads(text)
                if not raw:
                    json.dumps(result[path], allow_nan=False)
        return result

    def update_save(self, *_):
        self.save_button.setEnabled(self.writable and bool(self.changes(raw=True) or
            self.disable_sync.isChecked() != self.review['disable_auto_sync']))


def show_migration_preview(parent, review):
    dialog = QDialog(parent)
    dialog.setWindowTitle('Preview MAIN settings schema changes')
    dialog.resize(640, 450)
    layout = QVBoxLayout(dialog)
    note = QLabel('Checkout schema compared with current MAIN values. '
                  'Select settings/settings.json in Files & Deploy to migrate.')
    note.setWordWrap(True)
    layout.addWidget(note)
    paths = [group.title() + ' · ' + key for group in ('added','removed','incompatible','preserved')
             for key in review['migration'].get(group, [])]
    content = QPlainTextEdit('\n'.join(paths) if paths else 'No new keys found.')
    content.setReadOnly(True)
    layout.addWidget(content)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.exec()
