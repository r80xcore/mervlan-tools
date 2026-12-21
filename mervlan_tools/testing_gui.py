"""Desktop test planner. Each worker handles one reviewed step at a time."""
from . import app_log
import json
from . import records_gui, debug_records, device_gui
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QHBoxLayout, QVBoxLayout, QGridLayout, QComboBox,
    QLineEdit, QPlainTextEdit, QMessageBox, QDialog, QDialogButtonBox, QSpinBox,
    QCheckBox, QProgressBar, QTreeWidget, QTreeWidgetItem, QHeaderView)
from .gui import button, card, label
from .profiles_gui import Profiles
from .suite_runner import GROUPS, arguments


class SuiteDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle('Run All · Ubuntu')
        self.resize(550, 385)
        panel = QVBoxLayout(self)
        panel.addWidget(label('run_all.sh', 'section'))
        panel.addWidget(label('Uses the checkout runner independently of the checked tests. The device options on Tests also apply.'))
        line = QHBoxLayout()
        panel.addLayout(line)
        self.mode = QComboBox()
        for title, key in [('All tests or groups','all'),('Rerun last failures','rerun'),('Check metadata only','metadata')]:
            self.mode.addItem(title, key)
        line.addWidget(self.mode, 1)
        line.addWidget(label('Workers', 'sub', False))
        self.workers = QSpinBox()
        self.workers.setRange(1,20)
        from hashlib import sha256
        self.worker_key='suiteWorkersByRepo/'+sha256(window.current_context.get('repo','').encode()).hexdigest()
        self.workers.setValue(window.settings.value(self.worker_key,window.settings.value('suiteWorkers',1,type=int),type=int))
        line.addWidget(self.workers)
        panel.addWidget(label('Groups · leave empty for all', 'sub'))
        grid = QGridLayout()
        panel.addLayout(grid)
        self.group_names=(window.tests_panel.catalog or {}).get("groups",GROUPS)
        self.groups = []
        for i, group in enumerate(self.group_names):
            check = QCheckBox(group.replace('_',' '))
            grid.addWidget(check, i//3, i%3)
            self.groups.append(check)
            check.toggled.connect(self.update_preview)
        self.nolog = QCheckBox('Skip runner log and full log retention')
        for widget in (self.nolog,):
            panel.addWidget(widget)
            widget.toggled.connect(self.update_preview)
        panel.addWidget(label('Rerun reads this checkout’s last logged suite. A logged run replaces that log.', 'sub'))
        self.presets=Profiles(self,panel,'suite')
        self.preview = label('', 'status')
        panel.addWidget(self.preview)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText('Review run…')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        panel.addWidget(buttons)
        self.mode.currentIndexChanged.connect(self.update_preview)
        self.workers.valueChanged.connect(self.update_preview)
        self.update_preview()

    def options(self):
        mode = self.mode.currentData()
        return dict(mode=mode,workers=self.workers.value(),plain=True,
                    nolog=self.nolog.isChecked(),groups=[name for name,box in zip(self.group_names,self.groups)
                                                        if mode=='all' and box.isChecked()])

    def update_preview(self, *_):
        for widget in self.groups:
            widget.setEnabled(self.mode.currentData() == 'all')
        for widget in (self.workers, self.nolog,):
            widget.setEnabled(self.mode.currentData() != 'metadata')
        self.preview.setText('sh dev-tools/tests/local/run_all.sh '+' '.join(arguments(self.options(),self.group_names)))


def line(layout, *items):
    row = QHBoxLayout()
    layout.addLayout(row)
    for widget in items:
        row.addWidget(widget)


class TestPanel:
    def __init__(self, window, layout):
        self.window = w = window
        self.catalog = None
        self.plan = None
        self.last_record = None
        box = card(layout, 'Test selection')
        self.kind = QComboBox()
        self.kind.addItem('All tests', '')
        self.kind.addItem('Ubuntu checkout', 'Ubuntu')
        self.kind.addItem('Router selftests', 'Router')
        self.search = QLineEdit()
        self.search.setPlaceholderText('Filter by name')
        self.scan = button('Discover tests', self.discover)
        self.suite = button('Run All…', self.run_all)
        line(box, self.kind, self.search, self.scan, self.suite)
        self.cases = QTreeWidget()
        self.cases.setRootIsDecorated(False)
        self.cases.setHeaderLabels(['Test', 'Runs on'])
        self.cases.header().setStretchLastSection(False)
        self.cases.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.cases.setMinimumHeight(168)
        self.cases.setStyleSheet('QTreeWidget {background:#121d28;} QTreeWidget::item {padding:3px;} QHeaderView::section {background:#263b4c; padding:4px;}')
        box.addWidget(self.cases)
        self.select = button('Check visible', lambda: self.mark(True))
        self.clear = button('Clear all', lambda: self.mark(False))
        self.count = label('', 'sub')
        line(box,self.select,self.clear,self.count)
        self.capture = QCheckBox('Capture router state before and after tests')
        self.wireless = QCheckBox('Wireless restart')
        self.reboot = QCheckBox('Reboot')
        line(box,self.capture,self.wireless,self.reboot)
        self.repeat = QCheckBox('Repeat router tests after each recovery')
        self.recovery = button('Recovery settings…',lambda:device_gui.configure(w))
        line(box,self.repeat,self.recovery)
        self.devices = QComboBox()
        self.devices.setPlaceholderText('Select pinned device')
        self.load = button('Load devices', w.load_router_targets)
        self.mode = QComboBox()
        self.mode.addItem('Confirm each restart', False)
        self.mode.addItem('Automatic', True)
        line(box,self.devices,self.load,self.mode)
        self.note = label('', 'sub')
        box.addWidget(self.note)
        self.profiles=Profiles(self,box,"cases")
        self.run = button('Run selected…', self.confirm, True)
        self.stop = button('Stop after step', self.stop_run)
        line(box,self.run,self.stop)
        results = card(layout, 'Run results')
        self.status = label('No run yet', 'section')
        results.addWidget(self.status)
        self.captures = QComboBox()
        self.review = button('Review evidence', self.open_capture)
        line(results,self.captures,self.review)
        self.history = button('History…',lambda:records_gui.history(w))
        self.export = button('Debug ZIP…',lambda:records_gui.export(w,self.last_record))
        self.failures = QCheckBox('Failures only')
        self.failures.toggled.connect(self.render)
        line(results,self.history,self.export,self.failures)
        self.metrics = label('', 'sub')
        self.bar = QProgressBar()
        results.addWidget(self.metrics)
        results.addWidget(self.bar)
        self.bar.hide()
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setMinimumHeight(240)
        self.output.setMaximumBlockCount(12000)
        results.addWidget(self.output)
        self.kind.currentIndexChanged.connect(self.filter)
        self.search.textChanged.connect(self.filter)
        self.devices.currentIndexChanged.connect(self.update)
        self.cases.itemChanged.connect(self.update)
        for widget in (self.capture,self.wireless,self.reboot):
            widget.toggled.connect(self.update)
        self.update()

    def reset(self):
        self.catalog = None
        self.cases.clear()
        self.devices.clear()
        self.captures.clear()
        for check in (self.capture,self.wireless,self.reboot):
            check.setChecked(False)
        self.mode.setCurrentIndex(0)
        self.last_record = None
        self.metrics.clear()
        self.bar.hide()
        self.repeat.setChecked(False)
        self.output.clear()
        self.status.setText('No run yet')
        self.update()

    def targets(self, rows):
        self.devices.clear()
        for role, row in rows.items():
            if row.get('fingerprint'):
                target = {key:row[key] for key in ('role','host','port','fingerprint')}
                self.devices.addItem(f"{role} · {row['host']}", target)
        if self.devices.count():
            self.devices.setCurrentIndex(0)
        self.update()

    def discover(self):
        w = self.window
        self.catalog = None
        self.cases.clear()
        w.start('Discovering checkout tests', lambda: w.backend.test_catalog(w.config), self.display)

    def display(self, result):
        self.catalog = result
        self.cases.blockSignals(True)
        self.cases.clear()
        for row in result['rows']:
            item = QTreeWidgetItem([row['name'], row['kind']])
            item.setData(0,Qt.UserRole,row)
            item.setCheckState(0,Qt.Unchecked)
            self.cases.addTopLevelItem(item)
        self.cases.blockSignals(False)
        self.filter()
        self.window.footer.setText(f"{len(result['rows'])} focused tests discovered")

    def items(self):
        for i in range(self.cases.topLevelItemCount()):
            yield self.cases.topLevelItem(i)

    def checked(self):
        return [item.data(0,Qt.UserRole) for item in self.items() if item.checkState(0)==Qt.Checked]

    def filter(self, *_):
        for item in self.items():
            item.setHidden(self.kind.currentData() not in ('',item.text(1))
                           or self.search.text().casefold() not in item.text(0).casefold())
        self.update()

    def mark(self, checked):
        self.cases.blockSignals(True)
        for item in self.items():
            if not checked or not item.isHidden():
                item.setCheckState(0,Qt.Checked if checked else Qt.Unchecked)
        self.cases.blockSignals(False)
        self.update()

    def supports(self, op):
        return not self.window.remote or self.window.backend.supports(op)

    def phases(self):
        return [name for name, widget in [('wireless',self.wireless),('reboot',self.reboot)] if widget.isChecked()]

    def device_reason(self, needed):
        if not needed:
            return ''
        if not self.supports('router.collect'):
            return 'Enable evidence collection in the SSH connection and reconnect.'
        if self.phases() and not self.supports('tests.restart'):
            return 'Enable test reboots and wireless restarts in the SSH connection and reconnect.'
        if self.phases() and not (self.catalog or {}).get('guard'):
            return 'This checkout needs dev-tools/safety/mervlan_live_test_guard.sh.'
        if not self.devices.currentData():
            return 'Load devices and choose a pinned router. Verify trust in Diagnostics.'
        return ''

    def suite_capture(self):
        optional=self.optional_capture if getattr(self,'required',False) else self.capture.isChecked()
        return bool(self.phases() or optional)

    def update(self, *_):
        w = self.window
        idle = (not w.worker and not w._closing_remote and self.plan is None
                and not getattr(getattr(w,'router_actions_page',None),'action',None))
        rows = self.checked()
        router = any(r['kind']=='Router' for r in rows)
        required = router or bool(self.phases())
        for widget in (self.search,self.cases,self.kind,self.select,self.clear,self.wireless,self.reboot):
            widget.setEnabled(idle)
        self.mode.setEnabled(idle and bool(self.phases()))
        if required != getattr(self, 'required', False):
            self.required = required
            self.capture.blockSignals(True)
            if required:
                self.optional_capture = self.capture.isChecked()
            self.capture.setChecked(True if required else self.optional_capture)
            self.capture.blockSignals(False)
        needed = required or self.capture.isChecked()
        self.capture.setEnabled(idle and not required)
        self.capture.setText('Automatic router snapshots' if required else 'Capture router state before and after tests')
        self.devices.setEnabled(idle and needed)
        self.load.setEnabled(idle and needed)
        ready = w.current_context.get('repo_status') == 'ready'
        self.scan.setEnabled(idle and ready and self.supports('tests.list'))
        reason = ''
        if not self.supports('tests.list'):
            reason = 'Connect to a v0.021 Ubuntu toolkit.'
        elif not ready:
            reason = 'Choose a checkout on the dashboard.'
        elif not self.catalog:
            reason = 'Discover tests to begin.'
        elif not self.supports('tests.run'):
            reason = 'Enable Allow tests in the SSH connection and reconnect.'
        suite_ok = bool((self.catalog or {}).get('suite')) and self.supports('tests.suite')
        self.suite.setEnabled(idle and not reason and suite_ok and not self.device_reason(self.suite_capture()))
        self.suite.setToolTip('Configure workers, groups and reruns.' if suite_ok else 'Requires a compatible run_all.sh and v0.021 host.')
        reason = reason or self.device_reason(needed)
        self.repeat.setEnabled(idle and router and bool(self.phases()))
        self.recovery.setEnabled(idle)
        self.profiles.enable(idle and bool(self.catalog))
        self.history.setEnabled(idle)
        self.export.setEnabled(idle and self.last_record is not None)
        self.run.setEnabled(idle and bool(rows or self.phases()) and not reason)
        self.run.setText(f'Run selected ({len(rows)})…' if rows else 'Check recovery…' if self.phases() else 'Run selected…')
        self.stop.setEnabled(self.plan is not None and not self.plan['stop'])
        self.review.setEnabled(idle and bool(self.captures.count()) and self.supports('artifact.review'))
        self.count.setText(f"{len(rows)} checked · {sum(not i.isHidden() for i in self.items())} visible")
        self.note.setText(reason or ('Capture before the plan and after each stage. Restarts follow the selected tests.' if required else
                                     'Run All requires a compatible run_all.sh and v0.021 host.' if not suite_ok else
                                     'Check tests or configure the full Ubuntu runner with Run All.'))

    def run_all(self):
        dialog = SuiteDialog(self.window)
        if dialog.exec():
            options = dialog.options()
            self.window.settings.setValue(dialog.worker_key,options['workers'])
            self.confirm(options=options)

    def confirm(self, checked=False, *, options=None):
        w = self.window
        if w.router_actions_page.action:
            QMessageBox.information(w, 'Router action pending', 'Check the pending result in Router Actions first.')
            return
        if w.draft_settings() != w.config:
            QMessageBox.information(w, 'Unsaved settings', 'Save or reload Settings first.')
            return
        rows = self.checked() if options is None else []
        phases = self.phases()
        needed = self.suite_capture() or any(r['kind']=='Router' for r in rows)
        reason = self.device_reason(needed)
        if reason or (options and options['mode']=='metadata' and phases):
            QMessageBox.information(w,'Test settings',reason or 'Clear restarts for a metadata-only check.')
            return
        checkout = self.catalog['checkout']
        target = self.devices.currentData() if needed else None
        automatic = self.mode.currentData()
        title = ('Run All · '+' '.join(arguments(options,self.catalog.get("groups",GROUPS))) if options else f'{len(rows)} selected tests')
        summary = [title,checkout['repo'],checkout['branch']+' · '+checkout['head'][:12],
                   'Only run trusted checkout code.']
        if options and not options['nolog']:
            summary.append('Retain private full suite output on Ubuntu for debug packages.')
        if target:
            summary += [f"{target['role']} · {target['host']}:{target['port']}",target['fingerprint'],
                        'Capture and analyse private router evidence before and after each stage. With download access this client reads captures for comparisons.']
        if phases:
            summary += [self.mode.currentText()+' · '+' then '.join(phases),
                        'Network access will be interrupted. Confirm an idle device, a safe management path and physical recovery access. The 600s live guard may invoke manager recovery on expiry. It cannot survive a reboot.',
                        'Automatic mode will dispatch the selected actions without more prompts.' if automatic else
                        'You will be asked before each interruption.']
            for phase in phases:
                settings = device_gui.timing(w,phase)
                summary.append(f"{phase} · {settings['seconds']}s · "+('finish when stable' if settings['early'] else 'full wait'))
            if rows and self.repeat.isEnabled() and self.repeat.isChecked():
                summary.append('Repeat selected router tests after each recovery.')
        summary.append('Private results and output are saved in local History.')
        msg = QMessageBox(QMessageBox.Warning,'Review test plan','\n\n'.join(summary),QMessageBox.Yes|QMessageBox.No,w)
        msg.setTextFormat(Qt.PlainText)
        msg.setDefaultButton(QMessageBox.No)
        if rows:
            msg.setDetailedText('\n'.join(r['kind']+' · '+r['name'] for r in rows))
        if msg.exec()!=QMessageBox.Yes:
            return
        self.begin(rows,options,phases,target,automatic,title)

    def begin(self, rows, options, phases, target, automatic, title):
        checkout = self.catalog['checkout']
        base = dict(repo=checkout['repo'],head=checkout['head'])
        self.plan = dict(target=target,auto=automatic,title=title,stop=False,failed=False,
                         run='tests-'+uuid4().hex[:12],queue=[],passed=0)
        queue = self.plan['queue']
        if target:
            queue.append(('capture','before',None))
        for row in rows:
            queue.append(('test',row['name'],dict(base,row=row,target=target if row['kind']=='Router' else None)))
        if options:
            queue.append(('suite',title,dict(base,options=options,suite=self.catalog['suite'])))
        if target and (rows or options):
            queue.append(('capture','after-tests',None))
        for phase in phases:
            queue.append(('restart',phase,dict(base,action=phase,target=target,guard=self.catalog['guard'],
                                                            **device_gui.timing(self.window,phase))))
            if self.repeat.isChecked():
                for row in rows:
                    if row['kind']=='Router':
                        queue.append(('test',phase+' · '+row['name'],dict(base,row=row,target=target)))
            queue.append(('capture','after-'+phase,None))
        self.metrics.clear()
        self.bar.setVisible(bool(options and options['mode']!='metadata'))
        self.bar.setValue(0)
        self.failures.setChecked(False)
        self.plan.update(refs=records_gui.baselines(self.window),previous={},review=self.supports('artifact.review'))
        self.last_record = dict(run=self.plan['run'],started=debug_records.stamp(),checkout=checkout,
                                target=target,automatic=automatic,title=title,steps=list(queue),captures=[],stages=[])
        self.output.setPlainText(self.plan['run']+' · '+checkout['repo']+' · '+checkout['head'][:12])
        if target:
            self.output.appendPlainText(f"{target['role']} · {target['host']}:{target['port']}")
        self.last_record['header']=self.output.toPlainText()
        self.captures.clear()
        self.advance()
        scroll = self.window.stack.currentWidget()
        if self.output.isVisible():
            scroll.ensureWidgetVisible(self.output,0,20)

    def connection_lost(self):
        self.plan=None
        self.status.setText('Connection lost · unfinished steps cancelled. Inspect the host before retrying.')
        self.last_record.update(status='Unknown',summary=self.status.text())
        self.render()
        records_gui.remember(self.window,self.last_record)

    def stop_run(self):
        self.plan['stop'] = True
        self.stop.setEnabled(False)
        self.status.setText('Stopping after this step and final evidence')

    def advance(self):
        p = self.plan
        w = self.window
        queue = p['queue']
        if not queue:
            status = 'Stopped' if p['stop'] else 'Incomplete / failed' if p['failed'] else 'Passed'
            self.status.setText(f"{status} · {p['passed']} passed · {p['run']}")
            w.footer.setText(self.status.text())
            self.plan = None
            self.last_record.update(status=status,summary=self.status.text())
            self.render()
            records_gui.remember(w,self.last_record)
            self.update()
            return
        kind, name, review = queue.pop(0)
        if kind=='restart' and not p['auto']:
            if QMessageBox.question(w,'Confirm interruption',
                    f"Run {name} on {p['target']['role']} at {p['target']['host']} now? Verify recovery access first.",
                    QMessageBox.Yes | QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                p['stop']=True
                queue.clear()
                self.advance()
                return
        p['current'] = kind,name
        self.status.setText('Running · '+name)
        if self.failures.isChecked():
            self.render()
        elif self.last_record['stages']:
            previous=self.last_record['stages'][-1]['text']
            if self.output.document().characterCount()+len(previous)>512*1024:
                self.render()
            else:
                self.output.appendPlainText(previous)
        p['started'] = monotonic()
        def work(progress):
            try:
                if kind=='capture':
                    target = p['target']
                    targets = w.backend.router_targets(w.config)['targets']
                    if not any(all(t.get(k)==v for k,v in target.items()) for t in targets):
                        raise ValueError('Pinned device changed. Reload devices.')
                    result = w.backend.collect_router(w.config,[target['role']],'evidence',p['run']+'-'+name,True,progress)
                    if p['review']:
                        debug_records.annotate(w.backend,w.config,result,p['previous'],p['refs'])
                    return result
                if kind=='test':
                    return w.backend.run_test(w.config,review,True)
                if kind=='suite':
                    return w.backend.run_suite(w.config,review,True,progress)
                return w.backend.restart_test(w.config,review,True,progress)
            except Exception as exc:
                app_log.emit(1,'tests.stage',exc=exc,callback=kind)
                return dict(status='Unknown / refused',output=str(exc),code=None)
        operation = ('Running '+name,work,self.finished,True)
        if w.worker:
            w.pending_operation = operation
        else:
            w.start(*operation)

    def finished(self, result):
        p = self.plan
        kind,name = p['current']
        status = result['status']
        if kind=='capture' and result.get('path'):
            self.last_record['captures'].append(result['path'].rsplit('/',1)[-1])
            self.captures.addItem(name+' · '+status,result['path'])
            self.captures.setCurrentIndex(self.captures.count()-1)
        if 'metrics' in result and not self.bar.isHidden():
            self.dashboard(result['metrics'])
        detail = result.get('output','')
        if kind=='capture':
            detail = json.dumps(result,indent=2,ensure_ascii=False)
        code = result.get('code')
        elapsed = monotonic()-p['started']
        text = f'▶ {name} · {status} · {elapsed:.1f}s' + (f' · exit {code}' if code is not None else '') + '\n' + str(detail)
        self.last_record['stages'].append(dict(kind=kind,name=name,result=result,text=text))
        failed = status not in ('PASS','Passed')
        app_log.emit(1 if failed else 2,'tests.stage',code=code,duration_ms=int(elapsed*1000),
                     callback=kind,reason='failed' if failed else None)
        if failed:
            p['failed'] = True
        elif kind!='capture':
            p['passed'] += 1
        if failed or p['stop']:
            # Always try the next recovery capture, never another interruption.
            if kind!='capture':
                p['queue'] = [step for step in p['queue'] if step[0]=='capture'][:1]
            else:
                p['queue'].clear()
        self.advance()

    def progress(self,message):
        if message.startswith('suite:') and not self.bar.isHidden():
            try:
                self.dashboard(json.loads(message[6:]))
            except (ValueError,TypeError,KeyError):
                return

    def dashboard(self,m):
        self.bar.show()
        self.bar.setRange(0,max(m['total'],m['completed'],1))
        self.bar.setValue(m['completed'])
        self.metrics.setText(f"{m['completed']} / {m['total'] or '?'} done · {m['failed']} failed · "
                             f"{m['skipped']} skipped · {m['workers']} workers · {m['elapsed']}s\n"+
                             (m['active'] or ', '.join(m.get('failures',[])[:10])))

    def render(self,*_):
        record = self.last_record
        if not record or 'header' not in record:
            return
        lines = [record['header']]
        failed = []
        for stage in record['stages']:
            lines.append(stage['text'])
            result = stage['result']
            if result['status'] not in ('PASS','Passed'):
                names = result.get('metrics',{}).get('failures',[])
                failed.append(stage['name']+'\n'+'\n'.join(names) if names else stage['text'])
        lines.append(record.get('summary',self.status.text()))
        record['output']='\n\n'.join(lines)
        text=('\n\n'.join(failed) or 'No failed steps recorded.') if self.failures.isChecked() else record['output']
        if len(text)>512*1024:
            text='[Last 524,288 characters · export recorded output from History]\n'+text[-512*1024:]
        self.output.setPlainText(text)
        self.output.verticalScrollBar().setValue(self.output.verticalScrollBar().maximum())

    def open_capture(self):
        from .evidence_gui import view
        w = self.window
        path = self.captures.currentData()
        previous = self.captures.itemData(self.captures.currentIndex()-1)
        def read():
            from .evidence_report import analyse
            files = w.backend.read_evidence(w.config,path.rsplit('/',1)[-1])
            ref = None
            if previous:
                cid = previous.rsplit('/',1)[-1]
                try:
                    ref = cid,analyse(w.backend.read_evidence(w.config,cid))
                except Exception:
                    ref = cid,{}
            return files,ref
        w.start('Reading evidence',read,lambda result:view(w,path,*result))
