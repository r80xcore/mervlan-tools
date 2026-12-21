"""Reviewed standalone device actions. SSH dispatch stays on the operational host."""
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox,QComboBox,QDialog,QDialogButtonBox,QFormLayout,
    QHBoxLayout,QHeaderView,QMessageBox,QSpinBox,QTreeWidget,QTreeWidgetItem)
from .gui import button,card,label
from . import records_gui, debug_records


def timing(w, action):
    maximum=900 if action=='reboot' else 420
    try:
        seconds=int(w.settings.value('recovery/'+action,maximum))
    except (TypeError,ValueError,OverflowError):
        seconds=maximum
    early=str(w.settings.value('recovery/early',True)).lower() in ('true','1')
    return dict(seconds=seconds if 45<=seconds<=maximum else maximum,early=early)


def configure(w):
    dialog = QDialog(w)
    dialog.setWindowTitle('Recovery settings · Tests and Router Actions')
    layout = QFormLayout(dialog)
    layout.addRow(label('Three consecutive healthy checks are required. The wireless recovery guard expires at 600 seconds.'))
    fields = {}
    for key, maximum in [('wireless',420),('reboot',900)]:
        spin = QSpinBox()
        spin.setRange(45,maximum)
        spin.setSuffix(' s')
        spin.setValue(timing(w,key)['seconds'])
        layout.addRow(key.title()+' timeout',spin)
        fields[key] = spin
    early = QCheckBox('Finish early once all recovery checks pass')
    early.setChecked(timing(w,'reboot')['early'])
    layout.addRow(early)
    buttons = QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)
    dialog.resize(470,220)
    if dialog.exec():
        for key,spin in fields.items():
            w.settings.setValue('recovery/'+key,spin.value())
        w.settings.setValue('recovery/early',early.isChecked())


class DevicePanel:
    def __init__(self, owner, layout):
        self.owner = owner
        self.w = w = owner.window
        self.rows = {}
        self.record = None
        self.active = False
        box = card(layout,'Device actions','Checked devices apply only to the two restart buttons below.')
        self.table = QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setHeaderLabels(['Device','Endpoint','Recovery'])
        self.table.setColumnWidth(0,100)
        self.table.setColumnWidth(1,152)
        self.table.setMinimumHeight(108)
        self.table.setMaximumHeight(215)
        box.addWidget(self.table)
        self.load = button('Load devices',w.load_router_targets)
        self.all = button('Select all',lambda:self.mark(True))
        self.clear = button('Clear',lambda:self.mark(False))
        self.settings = button('Recovery…',lambda:configure(w))
        self.mode = QComboBox()
        for key in ('sequential','simultaneous','staggered'):
            self.mode.addItem(key.title(),key)
        self.delay = QSpinBox()
        self.delay.setRange(1,120)
        self.delay.setValue(30)
        self.delay.setSuffix(' s')
        self.delay.hide()
        self.mode.currentIndexChanged.connect(lambda:self.delay.setVisible(self.mode.currentData()=='staggered'))
        self.capture = QCheckBox('Capture before and after')
        self.wireless = button('Restart wireless…',lambda:self.confirm('wireless'))
        self.reboot = button('Reboot…',lambda:self.confirm('reboot'))
        self.export = button('Debug ZIP…',lambda:records_gui.export(w,self.record))
        for controls in [(self.load,self.all,self.clear,self.mode,self.delay,self.settings),
                         (self.capture,self.wireless,self.reboot,self.export)]:
            row = QHBoxLayout()
            for widget in controls:
                row.addWidget(widget)
            box.addLayout(row)
        self.note = label('', 'sub')
        box.addWidget(self.note)
        self.table.itemChanged.connect(self.update)

    def targets(self, targets):
        self.rows.clear()
        self.table.clear()
        for role,row in targets.items():
            pinned = all(row.get(k) for k in ('host','port','fingerprint'))
            item = QTreeWidgetItem([role,f"{row.get('host','?')}:{row.get('port','?')}",'Ready' if pinned else 'Verify in Diagnostics'])
            if pinned:
                item.setCheckState(0,Qt.Unchecked)
                self.rows[role]=item
            self.table.addTopLevelItem(item)
        self.update()

    def mark(self,checked):
        for item in self.rows.values():
            item.setCheckState(0,Qt.Checked if checked else Qt.Unchecked)

    def update(self,*_):
        w = self.w
        idle = not w.worker and not self.owner.action and not self.owner.confirming and not w._closing_remote
        available = self.owner.supports('router.restart-group','restart_group')
        for widget in (self.table,self.all,self.clear,self.mode,self.delay,self.settings):
            widget.setEnabled(idle)
        self.capture.setEnabled(idle and self.owner.supports('router.collect','collect_router'))
        self.load.setEnabled(idle and self.owner.supports('router.targets','router_targets'))
        selected = sum(i.checkState(0)==Qt.Checked for i in self.rows.values())
        for widget in (self.wireless,self.reboot):
            widget.setEnabled(bool(idle and selected and available))
        self.export.setEnabled(bool(idle and self.record))
        if not available:
            self.note.setText('Enable confirmed device restarts in the saved v0.021 connection.')
        elif not self.rows:
            self.note.setText('Load pinned devices to begin.')
        elif idle and not self.record:
            self.note.setText('Choose one or more pinned devices. Review all targets in one confirmation.')

    def confirm(self,action):
        w = self.w
        if w.draft_settings()!=w.config:
            QMessageBox.information(w,'Unsaved settings','Save or reload Settings first.')
            return
        targets = [{k:self.owner.targets[role][k] for k in ('role','host','port','fingerprint')}
                   for role,item in self.rows.items() if item.checkState(0)==Qt.Checked]
        mode = self.mode.currentData()
        capture = self.capture.isChecked()
        config = timing(w,action)
        description = 'Reboot' if action=='reboot' else 'Restart wireless'
        names = '\n'.join(f"{r['role']} · {r['host']}:{r['port']} · {r['fingerprint']}" for r in targets)
        text = (f"{description} · {mode} · {config['seconds']}s recovery limit\n{names}\n\n"
                + (f'Start interval {self.delay.value()}s. ' if mode=='staggered' else '')
                + ('Finish when stable. ' if config['early'] else 'Monitor for the full window. ')
                + 'Save results in private client history. '
                + ('Capture private evidence before and after. With download access, read it locally for comparisons. ' if capture else '')
                + 'Network access will be interrupted. Verify wired management and physical recovery access. '
                'The live guard can run manager recovery at 600s and cannot survive reboot.')
        if mode=='simultaneous' and len(targets)>1:
            text+=' All selected devices may go offline together.'
        self.owner.confirming=True
        try:
            if QMessageBox.question(w,'Confirm device interruption',text,QMessageBox.Yes|QMessageBox.No,
                                    QMessageBox.No)!=QMessageBox.Yes:
                return
        finally:
            self.owner.confirming=False
        ctx = w.current_context
        plan = dict(repo=ctx.get('repo'),head=ctx.get('head'),action=action,targets=targets,
                    mode=mode,delay=self.delay.value(),**config)
        run='actions-'+uuid4().hex[:12]
        for target in targets:
            self.rows[target['role']].setText(2,'Queued')
        refs = records_gui.baselines(w)
        review = not w.remote or w.backend.supports('artifact.review')
        self.active = True
        self.note.setText('Checking devices…')
        def work(progress):
            record = dict(run=run,plan=plan,captures=[],stages=[],started=debug_records.stamp())
            previous = {}
            def collect(stage):
                complete = True
                for target in targets:
                    role = target['role']
                    progress(role+' · Collecting '+stage)
                    try:
                        rows = w.backend.router_targets(w.config)['targets']
                        if not any(all(row.get(k)==v for k,v in target.items()) for row in rows):
                            raise ValueError('Pinned endpoint changed.')
                        result = w.backend.collect_router(w.config,[role],'evidence',run+'-'+stage+'-'+role,True,progress)
                        record['captures'].append(result['path'].rsplit('/',1)[-1])
                        result.update(stage=stage,role=role)
                        if review:
                            debug_records.annotate(w.backend,w.config,result,previous,refs)
                        record['stages'].append(result)
                        complete &= result['status']=='PASS'
                    except Exception as exc:
                        complete=False
                        record['stages'].append(dict(role=role,stage=stage,error=str(exc)))
                return complete
            try:
                cat = w.backend.test_catalog(w.config)
                plan['guard'] = cat.get('guard')
                if not plan['guard'] or cat['checkout']['head']!=plan['head'] or cat['checkout']['repo']!=plan['repo']:
                    raise ValueError('Select a current development checkout with a matching live guard.')
                if capture and not collect('before'):
                    raise ValueError('Incomplete baseline. No restart sent.')
                try:
                    record.update(w.backend.restart_group(w.config,plan,True,progress))
                finally:
                    if capture and not collect('after'):
                        record['status']='Incomplete'
            except Exception as exc:
                record.update(status='Stopped or unknown',error=str(exc))
            record['output']=debug_records.encode(record).decode()
            return record
        w.start(description,work,self.finished,True)

    def progress(self,message):
        role,_,text = message.partition(' · ')
        if role in self.rows:
            self.rows[role].setText(2,text)

    def finished(self,result):
        self.active=False
        self.record=result
        details=[]
        for target in result['plan']['targets']:
            role=target['role']
            row=result.get('results',{}).get(role,{})
            self.rows[role].setText(2,row.get('status',result['status']))
            self.rows[role].setToolTip(2,row.get('output',''))
            if row:
                details.append(role+' · '+row['output'])
        self.note.setText(result['status']+' · '+result.get('error',result['run'])+'\n'+'\n'.join(details))
        self.w.footer.setText(result['status'])
        records_gui.remember(self.w,result)
