"""Desktop read-only source history and diff viewer."""
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QComboBox,
                               QPlainTextEdit, QListWidget, QMessageBox)
from .gui import button, label


def build(window, layout):
    def inspect():
        if window.worker:
            return
        if window.draft_settings()!=window.config:
            QMessageBox.information(window,'Workspace','Save or reload Settings first.')
            return
        window.start('Reading local commit history and private source diffs',
                     lambda: window.backend.inspect_workspace(window.config),
                     lambda result: show(window,result))
    allowed = not window.remote or window.backend.supports('workspace.inspect')
    control = button('Git history && diffs…',inspect)
    control.setEnabled(allowed)
    row = QHBoxLayout()
    row.addWidget(control)
    row.addWidget(label('Read-only · Local commits and private source previews'
                        if allowed else 'Requires a v0.021 host and private artifact download permission.', 'sub'),1)
    layout.addLayout(row)
    window.inspect_git = control
    report = None

    def details():
        if not report:
            return
        dialog = QDialog(window)
        dialog.setWindowTitle('Checkout compatibility')
        dialog.resize(780,540)
        body = QVBoxLayout(dialog)
        body.addWidget(label(window.current_context.get('repo',''), 'sub'))
        body.addWidget(label('Static checks only. Refresh the workspace after changes. Router files, installed versions and live readiness are checked separately.'))
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText('\n\n'.join(['REVIEW',*(report['issues'] or ['No differences identified.']),
                                      'CHECKS',*report['checks']]))
        body.addWidget(view)
        body.addWidget(button('Close',dialog.accept))
        dialog.exec()
        dialog.deleteLater()

    compatibility = button('Compatibility…',details)
    row.addWidget(compatibility)

    def update(value):
        nonlocal report
        report = value
        compatibility.setEnabled(bool(report))
        if not report:
            compatibility.setText('Compatibility unavailable')
            compatibility.setToolTip('Refresh a checkout on v0.021 or later.')
            return
        issues = report['issues']
        compatibility.setText(f'Review {len(issues)} compatibility notes…' if issues else 'Compatibility checks passed…')
        compatibility.setToolTip('\n'.join(issues[:3] or report['checks'][:3]))

    window.show_compatibility = update
    update(None)


def show(window, data):
    dialog = QDialog(window)
    dialog.resize(970,660)
    dialog.setWindowTitle('Git inspection · Read only')
    layout = QVBoxLayout(dialog)
    layout.addWidget(label(data['repo'],'sub'))
    history = QPlainTextEdit()
    history.setReadOnly(True)
    history.setLineWrapMode(QPlainTextEdit.NoWrap)
    history.setMaximumHeight(125)
    for entry in data['recent']:
        sha,date,subject = entry.split('\t',2)
        history.appendPlainText(f'{date}   {sha[:10]}   {subject}')
    history.moveCursor(history.textCursor().MoveOperation.Start)
    layout.addWidget(label('Recent commits · latest first, with commit dates', 'section'))
    history.setToolTip('Commit times are independent of when this workspace last changed.')
    layout.addWidget(history)
    layout.addWidget(label('Changes · mapped runtime files, README and HELP only', 'section'))
    selector = QComboBox()
    rows = data['changes']
    for group in dict.fromkeys(['Working tree vs HEAD',*(r['view'] for r in rows)]):
        selector.addItem(f"{group}  ({sum(r['view']==group for r in rows)})", group)
    layout.addWidget(selector)
    panel = QHBoxLayout()
    layout.addLayout(panel,1)
    paths = QListWidget()
    patch = QPlainTextEdit()
    patch.setReadOnly(True)
    patch.setLineWrapMode(QPlainTextEdit.NoWrap)
    panel.addWidget(paths,1)
    panel.addWidget(patch,2)

    def update():
        paths.clear()
        patches.clear()
        for row in rows:
            if row['view']==selector.currentData():
                paths.addItem(row['path'])
                patches.append(row['text'])
        if patches:
            paths.setCurrentRow(0)
        else:
            patch.setPlainText('No changes in this view.')

    patches = []
    paths.currentRowChanged.connect(lambda i: patch.setPlainText(patches[i] if 0<=i<len(patches) else ''))
    selector.currentIndexChanged.connect(update)
    update()
    layout.addWidget(button('Close',dialog.accept))
    window.footer.setText('Read-only Git inspection finished')
    dialog.exec()
    dialog.deleteLater()
