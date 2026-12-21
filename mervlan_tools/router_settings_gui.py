"""Dialogs for review and save of the supported MAIN settings."""

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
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
        self.resize(520, 265)
        layout = QVBoxLayout(self)
        description = QLabel('Edit supported MAIN settings. Saving verifies the reviewed file and keeps '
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
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

    def changes(self):
        return {key: select.currentData() for key, select in self.fields.items()
                if select.currentData() != self.review['values'][key]}

    def update_save(self):
        self.save_button.setEnabled(self.writable and bool(self.changes() or
            self.disable_sync.isChecked() != self.review['disable_auto_sync']))


def show_migration_preview(parent, review):
    dialog = QDialog(parent)
    dialog.setWindowTitle('Preview MAIN settings schema changes')
    dialog.resize(640, 450)
    layout = QVBoxLayout(dialog)
    note = QLabel('Keys present in the checkout defaults and absent from live MAIN settings. '
                  'MerVLAN Update owns settings migration.')
    note.setWordWrap(True)
    layout.addWidget(note)
    paths = review['migration']['new_paths']
    content = QPlainTextEdit('\n'.join(paths) if paths else 'No new keys found.')
    content.setReadOnly(True)
    layout.addWidget(content)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.exec()
