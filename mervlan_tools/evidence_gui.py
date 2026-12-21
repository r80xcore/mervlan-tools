"""Read-only, paged evidence viewer."""
import json
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QTabWidget, QWidget,
    QPlainTextEdit, QComboBox, QLineEdit)
from .gui import button, label


def category(name):
    parts = name.split('/')
    if len(parts) < 3 or parts[-1].startswith('manifest'):
        return 'Summary'
    return parts[2 if parts[1] == parts[0] and len(parts) > 3 else 1].replace('-', ' ').title()


class EvidenceTab(QWidget):
    def __init__(self, files, names):
        super().__init__()
        self.files = files
        layout = QVBoxLayout(self)
        self.names = QComboBox()
        self.names.addItems(names)
        layout.addWidget(self.names)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.query = QLineEdit()
        self.query.setPlaceholderText('Find in this page')
        row.addWidget(self.query)
        row.addWidget(button('Find next', self.find))
        self.query.returnPressed.connect(self.find)
        self.prev = button('Previous', lambda: self.show_page(self.page-1))
        self.next = button('Next', lambda: self.show_page(self.page+1))
        self.status = label('', 'sub', False)
        for widget in (self.prev, self.status, self.next):
            row.addWidget(widget)
        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
        self.body.setLineWrapMode(QPlainTextEdit.NoWrap)
        layout.addWidget(self.body)
        self.names.currentIndexChanged.connect(lambda: self.show_page(0))
        self.show_page(0)

    def find(self):
        if not self.body.find(self.query.text()):
            self.body.moveCursor(self.body.textCursor().MoveOperation.Start)
            self.body.find(self.query.text())

    def show_page(self, page):
        self.page = page
        name = self.names.currentText()
        data = self.files[name]
        step = 128 * 1024
        chunk = data[page*step:(page+1)*step]
        text = chunk.decode('utf-8', 'replace')
        if b'\x00' in chunk:
            text = chunk.hex(' ')
        elif len(data) <= step and name.endswith('.json'):
            try:
                text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
            except (ValueError, RecursionError):
                pass
        self.body.setPlainText(text)
        total = max(1, (len(data)+step-1)//step)
        self.status.setText(f'{page+1} / {total}')
        self.prev.setEnabled(page > 0)
        self.next.setEnabled(page+1 < total)


def view(window, path, files, reference=None):
    dialog = QDialog(window)
    dialog.setWindowTitle('Private evidence')
    dialog.resize(1030, 660)
    layout = QVBoxLayout(dialog)
    layout.addWidget(label(path, 'sub'))
    from . import evidence_report as reports, records_gui
    from PySide6.QtWidgets import QMessageBox, QTreeWidget, QTreeWidgetItem, QInputDialog
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor
    current = reports.analyse(files)
    cid = path.rsplit('/',1)[-1]
    controls = QHBoxLayout()
    layout.addLayout(controls)
    device = QComboBox()
    device.addItems(sorted(current))
    controls.addWidget(device)
    overview = label('')
    layout.addWidget(overview)
    note = label('', 'sub')
    layout.addWidget(note)
    tabs = QTabWidget()
    layout.addWidget(tabs)
    findings = QTreeWidget()
    findings.setRootIsDecorated(False)
    findings.setHeaderLabels(['Severity','History','Observation','Supporting evidence','Suggested check'])
    for i,width in enumerate((80,130,200,250,265)):
        findings.setColumnWidth(i,width)
    findings.setWordWrap(True)
    tabs.addTab(findings,'Findings')
    changes = QPlainTextEdit()
    changes.setReadOnly(True)
    tabs.addTab(changes,'Changes')
    sources = {}
    groups = {'Summary': ['summary.json']}
    for name in sorted(files):
        if name != 'summary.json':
            groups.setdefault(category(name), []).append(name)
    for title, names in groups.items():
        page = EvidenceTab(files, names)
        tabs.addTab(page, f'{title} ({len(names)})')
        sources.update(dict.fromkeys(names,page))

    def go(item, *_):
        issue = item.data(0,Qt.UserRole)
        key = issue['source']
        if key in sources:
            page = sources[key]
            tabs.setCurrentWidget(page)
            page.names.setCurrentText(key)
            offset = sum(len(s) for s in files[key].splitlines(keepends=True)[:issue['line']-1])
            page.show_page(offset//(128*1024))
            page.query.setText(issue['evidence'][:60])
            page.find()

    def mark():
        item = current[device.currentText()]
        refs = records_gui.baselines(window)
        key = item['identity']
        if not key or not item['complete']:
            QMessageBox.information(dialog,'Baseline unavailable','A complete device capture with connection details is required.')
            return
        if QMessageBox.question(dialog,'Set known-good baseline?',
                f"Use {cid} for {item['role']} at {item['endpoint'][1]}? Confirm the device was healthy. This replaces its previous reference.",
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return
        refs[key] = dict(id=cid,digest=reports.fingerprint(item),**reports.capture_info(files,item['role'],item))
        window.settings.setValue('knownGoodV1',json.dumps(refs))
        window.settings.sync()
        display()

    def forget():
        item = current[device.currentText()]
        refs = records_gui.baselines(window)
        if QMessageBox.question(dialog,'Clear known good?',
                'Remove this device’s reference from this profile? The capture stays on Ubuntu.',
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
            refs.pop(item['identity'],None)
            window.settings.setValue('knownGoodV1',json.dumps(refs))
            window.settings.sync()
            display()

    def load_ref(selected=None):
        def show(result):
            view(window,path,files,result)
        def select(result):
            entries = [r for r in result['entries'] if r['path']!=path]
            if not entries:
                QMessageBox.information(window,'Compare','No other captures found.')
                show(None)
                return
            titles = [r.get('name','capture')+' · '+r['path'] for r in entries]
            title,ok = QInputDialog.getItem(window,'Compare with history','Reference capture',titles,0,False)
            if ok:
                load_ref(entries[titles.index(title)]['path'].rsplit('/',1)[-1])
            else:
                show(None)
        dialog.reject()
        if selected:
            records_gui.schedule(window,'Comparing private evidence',lambda: (selected,reports.analyse(
                window.backend.read_evidence(window.config,selected))),show)
        else:
            records_gui.schedule(window,'Listing captures',lambda: window.backend.list_evidence(window.config),select)

    def acknowledgement_key(issue):
        item = current[device.currentText()]
        return 'reviewedFindings/'+reports.fingerprint([item['identity'], reports.finding_key(issue)])

    def review_action(*_):
        row = findings.currentItem()
        enabled = bool(row and current[device.currentText()]['identity'])
        ack.setEnabled(enabled)
        marked = enabled and window.settings.value(acknowledgement_key(row.data(0,Qt.UserRole)),False,type=bool)
        ack.setText('Undo acknowledgement' if marked else 'Acknowledge selected')

    def toggle_review():
        row = findings.currentItem()
        if row:
            key = acknowledgement_key(row.data(0,Qt.UserRole))
            if window.settings.value(key,False,type=bool):
                window.settings.remove(key)
            else:
                window.settings.setValue(key,True)
            display()
            tabs.setCurrentWidget(findings)

    def display(*_):
        role = device.currentText()
        if not role:
            note.setText('No device identity available. Review the raw files.')
            return
        item = current[role]
        base = records_gui.baselines(window).get(item['identity'])
        note.setText(('Known good · '+base['id']+' · '+reports.describe(base) if base else 'No known-good reference'))
        known.setEnabled(bool(base))
        clear.setEnabled(bool(base))
        delta = None
        changes.setPlainText('Choose Compare to select a historical capture or use the known-good reference.')
        if reference:
            name,old = reference
            if role not in old:
                changes.setPlainText('Reference has no capture for '+role)
            elif base and name==base['id'] and reports.fingerprint(old[role])!=base['digest']:
                changes.setPlainText('Baseline report changed. Review the reference again.')
            else:
                try:
                    delta = reports.compare(old[role],item)
                except ValueError as exc:
                    changes.setPlainText(str(exc))
            tabs.setCurrentWidget(changes)
        existing = {}
        comparison = []
        if delta:
            existing = {reports.finding_key(i):i for i in old[role]['findings']}
            lines = [name+' → '+cid,
                     f"{len(delta['new'])} newly observed · {len(delta['existing'])} seen before · "
                     f"{len(delta['no_longer_observed'])} no longer observed",
                     'Matching log messages ignore leading timestamps. Check source times for current activity.']
            if delta['incomplete']:
                lines.append('Incomplete evidence. Absence does not prove recovery.')
            for change in delta['changes']:
                lines += ['', change['level']+' · '+change['check'],change.get('review',''),
                          'Before  '+str(change['before']),'After   '+str(change['after'])]
                if change['level'] in ('Critical','Warning'):
                    bridge = change['check']=='Bridge members'
                    path = 'network/bridge-members.txt' if bridge else 'network/proc-vlan.txt'
                    source = next((p for p in files if p.startswith(role+'/') and p.endswith('/'+path)),None)
                    if bridge and not source:
                        source = next((p for p in files if p.startswith(role+'/') and p.endswith('/network/bridges.txt')),None)
                    comparison.append(dict(level=change['level'],title=change['check']+' changed',
                        evidence=change.get('review','Compare interface lists in Changes.'),
                        suggestion='Verify intended interface placement and client access.',
                        source=source or 'summary.json',line=1))
            if not delta['changes']:
                lines.append('No changes in comparable observations.')
            for key in ('new','existing','no_longer_observed'):
                lines += ['',key.replace('_',' ').upper()+' · '+str(len(delta[key]))]
                lines += [r['level']+' · '+r['title']+' · '+r['evidence'] for r in delta[key]]
            changes.setPlainText('\n'.join(lines))
        findings.clear()
        issues = sorted(comparison+item['findings'],key=lambda i:reports.LEVELS.index(i['level']))
        acknowledged = 0
        for issue in issues:
            prior = existing.get(reports.finding_key(issue))
            if issue in comparison:
                state = 'Changed'
            elif prior:
                state = 'Repeated' if prior['evidence']!=issue['evidence'] else 'Seen before'
            elif delta:
                state = 'Newly seen'
            else:
                state = 'Log history' if issue['title'].startswith('Log signal') else 'Observed'
            marked = window.settings.value(acknowledgement_key(issue),False,type=bool)
            if marked:
                acknowledged += 1
                state += ' · noted'
            row = QTreeWidgetItem([issue['level'],state,issue['title'],issue['evidence'],issue['suggestion']])
            row.setData(0,Qt.UserRole,issue)
            colors = {'Critical':'#ff8686','Error':'#ffaba2','Warning':'#ffc775','Unknown':'#aabed2'}
            if issue['level'] in colors:
                row.setForeground(0,QColor(colors[issue['level']]))
            for column in range(5):
                row.setToolTip(column,issue['source']+' · '+str(issue['line'])+'\n'+row.text(column))
            findings.addTopLevelItem(row)
        review_action()
        counts = '   ·   '.join(f"{sum(i['level']==level for i in issues)} {level}" for level in reports.LEVELS)
        status = 'Complete capture' if item['complete'] else 'Incomplete capture'
        action = issues[0]['suggestion'] if issues else 'No matching signals. Verify client connectivity separately.'
        overview.setText(status+' · '+reports.describe(reports.capture_info(files,role,item))+
                         '\n'+counts+f'   ·   {acknowledged} acknowledged\n'+action)
        tabs.setTabText(0,f"Findings ({len(issues)})")
        tabs.setTabText(1,f"Changes ({len(delta['changes'])})" if delta else 'Changes')

    def reanalyse():
        current.update(reports.analyse(files))
        display()
        tabs.setCurrentWidget(findings)

    def package():
        if records_gui.export(window,dict(run=cid,output='Manual capture '+cid,
                captures=[reference[0],cid] if reference else [cid])):
            dialog.reject()

    known = button('Compare baseline',lambda:load_ref(records_gui.baselines(window)[current[device.currentText()]['identity']]['id']))
    clear = button('Clear baseline',forget)
    clear.setEnabled(False)
    known.setEnabled(False)
    for control in (button('Mark known good',mark),known,clear,button('Compare…',lambda:load_ref()),
                    button('Reanalyse',reanalyse),button('Debug ZIP…',package)):
        if control not in (known,clear):
            control.setEnabled(bool(current))
        controls.addWidget(control)
    review = QHBoxLayout()
    layout.addLayout(review)
    ack = button('Acknowledge selected',toggle_review)
    ack.setEnabled(False)
    ack.setToolTip('Mark matching findings on this device in this profile. They remain visible and included in counts.')
    review.addWidget(label('Double-click a finding for its source. Newly seen log messages may predate this run.', 'sub'),1)
    review.addWidget(ack)
    findings.currentItemChanged.connect(review_action)
    device.currentTextChanged.connect(display)
    findings.itemDoubleClicked.connect(go)
    display()
    layout.addWidget(button('Close', dialog.accept))
    dialog.exec()
    dialog.deleteLater()
