"""One history view for private run records and desktop requests."""
from . import app_log
import json
import platform
import sys
import os
from PySide6 import __version__ as qt_binding
from PySide6.QtCore import Qt,QSignalBlocker
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QTreeWidget,QTreeWidgetItem,
    QPlainTextEdit,QLineEdit,QMessageBox,QFileDialog,QCheckBox,QHeaderView)
from . import VERSION,operation_history as log,records_gui,debug_records
from .gui import button,label


class Journal:
    def __init__(self,w):
        self.w=w
        self.root=records_gui.folder(w)
        self.operation=None
        self.action=None
        self.notice=label('','warning')
        self.notice.hide()
        self.refresh()

    def warn(self,exc):
        app_log.emit(1,'history.failed',exc=exc)
        self.notice.setText('History unavailable · '+str(exc)[:160])
        self.notice.show()

    def refresh(self):
        try:
            skipped=[]
            self.pending=sum(log.unresolved(e) for e in log.events(self.root,skipped))
            if skipped:
                self.notice.setText(f'{self.pending} pending · {len(skipped)} unreadable records. Review History before retrying.')
                self.notice.show()
                return
            self.notice.setText(f'{self.pending} unfinished or uncertain operations. Review History before retrying.')
            self.notice.setVisible(bool(self.pending))
        except (OSError,ValueError) as exc:
            self.warn(exc)

    def start(self,message):
        try:
            self.operation=log.begin(self.root,message,self.w.current_context)
            panel=self.w.tests_panel
            if self.operation and panel.plan and panel.last_record:
                self.operation['run']=panel.last_record['run']
                self.operation['device']=(panel.plan.get('target') or {}).get('role','Ubuntu')
                log.write(self.root,self.operation)
        except (OSError,ValueError) as exc:
            self.operation=None
            self.warn(exc)

    def checkpoint(self,**fields):
        # Called on the single deployment worker, before its terminal signal.
        if self.operation:
            self.operation.update(fields)
            try:
                log.write(self.root,self.operation)
            except (OSError,ValueError) as exc:
                self.operation['checkpoint_error']=str(exc)

    def finish(self,result=None,error=None):
        row,self.operation=self.operation,None
        w=self.w
        try:
            if w._on_result==w.router_actions_page.action_started and row and isinstance(result,dict):
                row['target']={k:w.router_rows.get('MAIN',{}).get(k) for k in ('role','host','port','fingerprint')}
                self.action=row
            if w._on_result==w.router_actions_page.action_checked and self.action and (error or not w.router_actions_page.action):
                row,self.action=self.action,None
                if error:
                    error='Unknown action outcome · '+error
                if isinstance(result,dict) and result.get('status') not in ('complete','failed'):
                    result=dict(result,status='Unknown')
            log.finish(self.root,row,result,error)
            if row and log.unresolved(row) and row is not self.action:
                self.refresh()
        except (OSError,ValueError,TypeError) as exc:
            self.warn(exc)


def history(w):
    root=records_gui.folder(w)
    try:
        skipped=[]
        events=log.events(root,skipped)
        paths=debug_records.history(root)
    except (OSError,ValueError) as exc:
        return QMessageBox.warning(w,'History unavailable',str(exc))
    dlg=QDialog(w)
    dlg.setWindowTitle('Operation history · Private to this connection')
    dlg.resize(940,680)
    layout=QVBoxLayout(dlg)
    row=QHBoxLayout()
    layout.addLayout(row)
    query=QLineEdit()
    query.setClearButtonEnabled(True)
    query.setPlaceholderText('Filter operations, devices, commits or run IDs')
    pending=QCheckBox('Needs review')
    row.addWidget(query,1)
    row.addWidget(pending)
    table=QTreeWidget()
    table.setRootIsDecorated(False)
    table.setHeaderLabels(['UTC','Operation','Result','Device / branch'])
    table.setColumnWidth(0,164)
    table.setColumnWidth(2,138)
    table.header().setStretchLastSection(False)
    table.header().setSectionResizeMode(1,QHeaderView.Stretch)
    table.setColumnWidth(3,158)
    table.setUniformRowHeights(True)
    layout.addWidget(table,2)
    pager=QHBoxLayout()
    layout.addLayout(pager)
    if skipped:
        warning=label(f'{len(skipped)} unreadable history records skipped. Their outcomes are unknown.','warning')
        warning.setToolTip('\n'.join(skipped[:20]))
        layout.addWidget(warning)
    body=QPlainTextEdit()
    body.setReadOnly(True)
    body.setLineWrapMode(QPlainTextEdit.NoWrap)
    layout.addWidget(body,1)
    rows=[]
    linked={p.stem:p for p in paths}
    summaries={}
    for event in events:
        if event.get('run') in linked:
            summaries.setdefault(event['run'],event)
        rows.append((event['started'],event,None))
    for path in paths:
        try:
            from datetime import datetime,timezone
            when=datetime.fromtimestamp(path.stat().st_mtime,timezone.utc).isoformat(timespec='seconds')
            data=summaries.get(path.stem,{})
            rows.append((when,dict(title='Run · '+path.stem,status='Saved',started=when,
                                  device=data.get('device'),checkout=data.get('checkout',{})),path))
        except OSError:
            continue
    rows.sort(key=lambda r:r[0],reverse=True)
    index=[str(data).casefold() for _,data,_ in rows]
    matches=[]
    offset=0
    page_size=100
    count=label('', 'sub')
    back=button('Previous',lambda:render(offset-page_size))
    forward=button('Next',lambda:render(offset+page_size))
    pager.addWidget(count,1)
    pager.addWidget(back)
    pager.addWidget(forward)
    def render(start):
        nonlocal offset
        offset=start
        stop=min(len(matches),start+page_size)
        back.setEnabled(start>0)
        forward.setEnabled(stop<len(matches))
        count.setText(f'{start+1}–{stop} of {len(matches)} matches · {len(rows)} total' if matches else 'No matching operations')
        with QSignalBlocker(table):
            table.clear()
            for i in matches[start:stop]:
                when,data,path=rows[i]
                branch=data.get('checkout',{}).get('branch')
                context=' · '.join(str(v) for v in (data.get('device'),branch) if v)
                state=data['status']+(' · reviewed' if data.get('reviewed') else '')
                item=QTreeWidgetItem([when[:19].replace('T',' '),data['title'],state,context])
                item.setData(0,Qt.UserRole,i)
                for col in range(4):
                    item.setToolTip(col,item.text(col))
                table.addTopLevelItem(item)
            table.setCurrentItem(table.topLevelItem(0))
        change()

    controls=QHBoxLayout()
    layout.addLayout(controls)
    selected={}
    def change(*_):
        selected.clear()
        body.clear()
        for b in (export,check,ack):
            b.setEnabled(False)
        item=table.currentItem()
        if not item or item.isHidden():
            return
        _,data,path=rows[item.data(0,Qt.UserRole)]
        if path:
            try:
                record=log.read_run(path)
                output=record['output']
                if len(output)>131072:
                    output='Showing the last 128 Ki characters. Debug ZIP includes all saved output.\n'+output[-131072:]
                body.setPlainText(output)
                selected['record']=record
                export.setEnabled(True)
            except (OSError,KeyError,ValueError,TypeError) as exc:
                body.setPlainText('Unreadable record · '+str(exc))
            return
        selected['event']=data
        if data.get('run') in linked:
            selected['path']=linked[data['run']]
            export.setEnabled(True)
        elif data.get('capture'):
            selected['record']=dict(run=data['capture'],captures=[data['capture']],output=json.dumps(data,indent=2))
            export.setEnabled(True)
        guidance=('No confirmed terminal result. Check Logs, Backups and device state before retrying.\n\n'
                  if log.unresolved(data) else '')
        checkout=data.get('checkout',{})
        headline=' · '.join(str(v) for v in (data['title'],data['status'],data.get('device')) if v)
        context=' · '.join(str(v) for v in (checkout.get('branch'),str(checkout.get('head') or '')[:12],data.get('run')) if v)
        body.setPlainText(guidance+headline+'\n'+context+'\n\n'+json.dumps(data,indent=2))
        ack.setEnabled(log.unresolved(data))
        check.setEnabled(bool(log.unresolved(data) and data.get('token') and data.get('target') and data.get('action')))
    def filter_rows(*_):
        text=query.text().strip().casefold()
        unresolved_only=pending.isChecked()
        matches[:]=[i for i,key in enumerate(index) if text in key
                    and (not unresolved_only or log.unresolved(rows[i][1]))]
        render(0)

    def download():
        try:
            record=log.read_run(selected['path']) if 'path' in selected else selected['record']
        except (OSError,ValueError) as exc:
            body.setPlainText('Unreadable linked run · '+str(exc))
            export.setEnabled(False)
            return
        if records_gui.export(w,record):
            dlg.accept()

    def acknowledge():
        if QMessageBox.question(dlg,'Mark reviewed?','Keep the original outcome and clear the reminder?',
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
            data=selected['event']
            try:
                log.write(root,dict(data,reviewed=debug_records.stamp()))
            except (ValueError,OSError) as exc:
                return QMessageBox.warning(dlg,'History unavailable',str(exc))
            w.journal.refresh()
            dlg.accept()
    def inspect():
        event=selected['event']
        def read():
            targets=w.backend.router_targets(w.config)['targets']
            pinned=event['target']
            if (not pinned.get('fingerprint') or pinned.get('role')!='MAIN' or
                    not any(all(t.get(k)==pinned[k] for k in ('role','host','port','fingerprint')) for t in targets)):
                raise ValueError('MAIN identity changed. Check the original workspace.')
            return w.backend.read_router_action(w.config,event['action'],event['token'])
        def done(result):
            if (result.get('token')==event['token'] and result.get('action')==event['action']
                    and result['status'] in ('complete','failed')):
                if event.get('replacement'):
                    event['sync_recheck']=result['status']
                    result=dict(result,status='Interrupted · sync '+result['status'])
                log.finish(root,event,result)
                w.journal.refresh()
            QMessageBox.information(w,'Action status',result['status'])
        dlg.accept()
        records_gui.schedule(w,'Rechecking prior action',read,done)
    export=button('Debug ZIP…',download)
    check=button('Recheck MAIN status',inspect)
    ack=button('Mark reviewed',acknowledge)
    for control in (export,check,ack,button('Close',dlg.accept)):
        controls.addWidget(control)
    table.currentItemChanged.connect(change)
    query.textChanged.connect(filter_rows)
    pending.toggled.connect(filter_rows)
    filter_rows()
    if not rows:
        body.setPlainText('No saved operations on this connection yet.')
    dlg.exec()
    dlg.setParent(None)
    dlg.deleteLater()


def diagnostics(w):
    report=dict(logging_level=app_log.level(),client=VERSION,python=sys.version.split()[0],platform=platform.system(),pyside=qt_binding,
                mode='companion' if w.remote else 'native',
                host=w.backend.session.capabilities.get('version') if w.remote else VERSION,
                operations=sorted(w.backend.capabilities) if w.remote else [],
                dependencies={k:bool(v) for k,v in w.current_context.get('environment',{}).get('commands',{}).items()})
    try:
        report['recent']=log.diagnostic_summary(log.events(records_gui.folder(w)))
    except (OSError,ValueError):
        report['history']='unavailable'
    text=json.dumps(report,indent=2)
    dlg=QDialog(w)
    dlg.setWindowTitle('Application diagnostics')
    dlg.resize(720,550)
    layout=QVBoxLayout(dlg)
    layout.addWidget(label('Preview the exact JSON before saving. Raw logs, paths and device addresses are excluded.'))
    view=QPlainTextEdit(text)
    view.setReadOnly(True)
    layout.addWidget(view)
    def save():
        path=QFileDialog.getSaveFileName(dlg,'New local report','tools-diagnostics.json','JSON (*.json)')[0]
        if path:
            try:
                with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w') as stream:
                    stream.write(text)
                dlg.accept()
            except OSError as exc:
                QMessageBox.warning(dlg,'Report not saved',str(exc))
    layout.addWidget(button('Save report…',save,True))
    layout.addWidget(button('Close',dlg.reject))
    dlg.exec()
    dlg.setParent(None)
    dlg.deleteLater()
