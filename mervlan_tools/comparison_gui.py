"""Client-only file filters, selection and verified text diff presentation."""
from collections import Counter
from itertools import zip_longest

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor, QFontDatabase, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout,
    QPlainTextEdit, QSplitter, QTabWidget, QVBoxLayout, QWidget)



TITLES = {
    'changed': 'Modified',
    'local-only': 'Missing on router',
    'remote-only': 'Missing in checkout',
    'metadata-mismatch': 'Bytes match · mode',
    'identical': 'Identical',
    'unknown': 'Read unavailable',
    'content-identical': 'Bytes match',
    'protected': 'Protected',
    'absent': 'Absent on both',
    'checkout-only': 'Checkout only',
}
COLORS = {'changed':'#f4c578', 'local-only':'#88caff', 'remote-only':'#88caff',
          'metadata-mismatch':'#90ccba', 'identical':'#90ccba', 'unknown':'#ff9999'}
MODIFIED = {'changed','checkout-only'}
MISSING = {'local-only','remote-only'}
FILTERS = [
    ('Modified and missing', MODIFIED | MISSING),
    ('Modified only', MODIFIED),
    ('Missing only', MISSING),
    ('Permission only', {'metadata-mismatch'}),
    ('Unavailable or protected', {'unknown','protected'}),
    ('All files', None),
]


def install(window, layout):
    from .gui import button, label
    tree = window.deploy_tree
    tree.header().setStretchLastSection(False)
    window.deploy_resize.resize_list(window.settings.value('compare/height',210,type=int))
    widths = window.settings.value('compare/widths', '', type=str).split(',')
    if len(widths)==tree.columnCount():
        for i,width in enumerate(widths):
            if width.isdecimal() and len(width)<=4:
                tree.setColumnWidth(i,max(60,min(int(width),1600)))
    tree.setAlternatingRowColors(False)
    window.deploy_filter.setClearButtonEnabled(True)
    controls = QHBoxLayout()
    layout.removeWidget(window.deploy_filter)
    controls.addWidget(window.deploy_filter,1)
    layout.insertLayout(layout.indexOf(tree),controls)
    window.file_scope = QComboBox()
    window.file_scope.addItems([name for name,_ in FILTERS])
    window.include_modes = QCheckBox('Include modes')
    window.include_modes.setToolTip('Also show files with matching contents but different installation permissions.')
    window.clear_checks = button('Clear all checks',lambda:_mark(window,clear=True))
    for widget in (window.file_scope,window.include_modes,window.clear_checks):
        controls.addWidget(widget)
    window.file_counts = label('', 'sub')
    layout.insertWidget(layout.indexOf(tree),window.file_counts)

    def refilter(*_):
        filter_rows(window,window.deploy_filter.text())

    def open_diff(item,_column):
        if item.parent() and window.deploy_controls['deployment.diff'].isEnabled():
            window.diff_deployment()

    window.file_scope.currentIndexChanged.connect(refilter)
    window.include_modes.toggled.connect(refilter)
    tree.itemDoubleClicked.connect(open_diff)


def save(window):
    tree = window.deploy_tree
    window.settings.setValue('compare/height',tree.height())
    window.settings.setValue('compare/widths',','.join(str(tree.columnWidth(i)) for i in range(tree.columnCount())))


def remember_view(window):
    tree = window.deploy_tree
    window.previous_files = (window.deploy_selection,tree.verticalScrollBar().value(),
        {tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())
         if not tree.topLevelItem(i).isExpanded()})


def restore_view(window):
    role,scroll,collapsed = window.previous_files
    if role and role == window.deploy_selection:
        tree = window.deploy_tree
        for i in range(tree.topLevelItemCount()):
            group = tree.topLevelItem(i)
            group.setExpanded(group.text(0) not in collapsed)
        tree.doItemsLayout()
        tree.verticalScrollBar().setValue(scroll)


def decorate(item,row):
    status = row['status']
    item.setText(1,TITLES.get(status,status))
    if status in COLORS:
        item.setForeground(1,QColor(COLORS[status]))
    def mode(value):
        return f'{value:04o}' if isinstance(value,int) else 'unknown'
    if row['remote']['state']=='file':
        tip = (f"Expected installation mode {mode(row.get('mode'))}\n"
               f"Checkout mode {mode(row['local'].get('mode'))}\n"
               f"Router mode {mode(row['remote'].get('mode'))}\n"
               "Live replacement preserves router permissions.")
        item.setToolTip(1,tip+'\n'+item.toolTip(1))


def filter_rows(window,text):
    tree = window.deploy_tree
    counts = Counter()
    query = text.casefold().strip()
    scope = FILTERS[window.file_scope.currentIndex()][1]
    window.file_scope.setEnabled(not window.deploy_fixture)
    window.include_modes.setEnabled(not window.deploy_fixture and scope is not None and 'metadata-mismatch' not in scope)
    visible = 0
    with QSignalBlocker(tree):
        for index in range(tree.topLevelItemCount()):
            group = tree.topLevelItem(index)
            any_visible = False
            for i in range(group.childCount()):
                item = group.child(i)
                row = item.data(0,Qt.UserRole)
                status = row['status']
                if not item.data(0,Qt.UserRole+1):
                    decorate(item,row)
                    item.setData(0,Qt.UserRole+1,True)
                counts[status] += 1
                included = (window.deploy_fixture or scope is None or status in scope
                            or (status=='metadata-mismatch' and window.include_modes.isChecked()))
                haystack = ' '.join((row['key'],status,item.text(0),item.text(1)))
                shown = included and query in haystack.casefold()
                item.setHidden(not shown)
                any_visible |= shown
                visible += int(shown)
            group.setHidden(not any_visible)
    total = sum(counts.values())
    description = f'{visible} of {total} visible'
    if total and not window.deploy_fixture:
        description += (f"   ·   {counts['changed']} modified   ·   {counts['local-only']} missing on router"
                        f"   ·   {counts['remote-only']} router only   ·   {counts['metadata-mismatch']} permission only"
                        f"   ·   {counts['unknown']+counts['protected']} unavailable or protected")
    window.file_counts.setText(description if total else '')
    window.file_counts.setVisible(bool(total))
    window.update_action_state()


def _mark(window,clear=False):
    with QSignalBlocker(window.deploy_tree):
        for item in window.deployment_rows():
            row = item.data(0,Qt.UserRole)
            if row['local']['state']!='file' or (item.isHidden() and not clear):
                continue
            check = not clear and row['status'] in MODIFIED
            item.setCheckState(0,Qt.Checked if check else Qt.Unchecked)
    window.deployment_selection_changed()
    window.footer.setText(summary(window))


def select_modified(window):
    _mark(window)


def summary(window):
    items = [i for i in window.deployment_rows() if i.checkState(0)==Qt.Checked]
    hidden = sum(i.isHidden() or not i.parent().isExpanded() for i in items)
    text = f'{len(items)} checked'
    if hidden:
        text += f' · {hidden} hidden or collapsed, still selected'
    if not items:
        text = 'Double-click a file to compare text. Select modified skips permission-only and missing files.'
    window.deploy_selection_status.setText(text)
    window.clear_checks.setEnabled(bool(items) and window.deploy_tree.isEnabled())
    if not window.deploy_tree.topLevelItemCount():
        window.file_counts.hide()
        window.file_scope.setEnabled(True)
    return text


def aligned(diff):
    """Align +/- runs between context lines, keeping hunk boundaries visible."""
    left,right = [],[]
    def flush():
        yield from zip_longest(left,right,fillvalue='')
        left.clear()
        right.clear()
    for line in diff.splitlines()[2:]:
        if line.startswith('-'):
            left.append(line)
        elif line.startswith('+'):
            right.append(line)
        elif line.startswith('\\') and (left or right):
            (right or left)[-1] += '  ⟨no final newline⟩'
        else:
            yield from flush()
            yield line,line
    yield from flush()


class Highlight(QSyntaxHighlighter):
    def highlightBlock(self,text):
        colors = {'+':'#94e4bb','-':'#ffa99b','@':'#84d8ff'}
        if text[:1] in colors:
            style = QTextCharFormat()
            style.setForeground(QColor(colors[text[0]]))
            self.setFormat(0,len(text),style)


def show_diff(window,result):
    from .gui import button, label
    window.footer.setText('File diff ready')
    dialog = QDialog(window)
    dialog.setWindowTitle('Review file differences')
    dialog.resize(1080,655)
    layout = QVBoxLayout(dialog)
    diff = result['diff']
    if result['truncated']:
        layout.addWidget(label('Output truncated at the host limit. Only part of this comparison is visible.'))
    if diff:
        layout.addWidget(label('   →   '.join(s[4:] for s in diff.splitlines()[:2]),'sub'))
    tabs = QTabWidget()
    layout.addWidget(tabs)
    def editor(content):
        box = QPlainTextEdit()
        box.setReadOnly(True)
        box.setLineWrapMode(QPlainTextEdit.NoWrap)
        box.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        box.highlighter = Highlight(box.document())
        box.setPlainText(content)
        return box
    if diff:
        rows = list(aligned(diff))
        split = QSplitter()
        panes = []
        for i,title in enumerate(('Router  −','Checkout  +')):
            pane = QWidget()
            column = QVBoxLayout(pane)
            column.addWidget(label(title,'section'))
            box = editor('\n'.join(pair[i] for pair in rows))
            column.addWidget(box)
            panes.append(box)
            split.addWidget(pane)
        for a,b in (panes,panes[::-1]):
            a.verticalScrollBar().valueChanged.connect(b.verticalScrollBar().setValue)
        tabs.addTab(split,'Side by side')
    tabs.addTab(editor(diff or ('Diff exceeds display limit.' if result['truncated'] else 'No text differences.')),'Unified')
    layout.addWidget(button('Close',dialog.accept))
    dialog.exec()
    dialog.deleteLater()
