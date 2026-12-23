"""Private per-profile annotations and review of deployment receipts."""
from datetime import datetime
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox,QDialog,QHBoxLayout,QLineEdit,QPlainTextEdit,
    QTreeWidget,QTreeWidgetItem,QVBoxLayout)
from . import records_gui


def compatible(item,target,repo):
    if not item['id'].startswith('backup-') or item['status']!='verified':
        return False
    saved = item.get('target',{})
    return bool(target.get('fingerprint') and
                all(saved.get(k)==target.get(k) for k in ('role','host','port','fingerprint'))
                and item.get('checkout',{}).get('repo',repo)==repo)


def show(w,result,role=None):
    from .gui import button,label
    rows=result['entries']
    if role:
        rows=[row for row in rows if compatible(row,w.router_rows.get(role,{}),w.current_context.get('repo'))]
    dialog=QDialog(w)
    dialog.setWindowTitle(f'{role} · Restore originals' if role else 'Deployment backups and receipts')
    dialog.resize(970,650)
    layout=QVBoxLayout(dialog)
    total=result.get('total',len(result['entries']))
    size=sum(r.get('payload_bytes',0) for r in rows)
    layout.addWidget(label(f"{len(rows)} matching records from the latest {len(result['entries'])} of {total}"
                           f"  ·  {size:,} bytes of recorded backup payloads  ·  Stars and notes stay on this client.",'sub'))
    line=QHBoxLayout()
    layout.addLayout(line)
    search=QLineEdit()
    search.setPlaceholderText('Find device, filename, branch, revision, receipt or saved note')
    search.setClearButtonEnabled(True)
    line.addWidget(search,1)
    favorites=QCheckBox('Starred only')
    line.addWidget(favorites)
    tree=QTreeWidget()
    tree.setRootIsDecorated(False)
    tree.setHeaderLabels(['Receipt time · local','Device','Operation','Result','Files','Payload','Checkout'])
    for i,width in enumerate((175,78,152,120,54,102)):
        tree.setColumnWidth(i,width)
    layout.addWidget(tree,2)
    details=QPlainTextEdit()
    details.setReadOnly(True)
    layout.addWidget(details,1)
    note=QLineEdit()
    note.setMaxLength(200)
    note.setPlaceholderText('Private note for this receipt')
    layout.addWidget(note)
    controls=QHBoxLayout()
    layout.addLayout(controls)
    def selected():
        item=tree.currentItem()
        return item.data(0,Qt.UserRole) if item else None
    def key(row):
        return 'deploymentNotes/'+row['id']+'/'+row.get('plan_id','unknown')
    def populate(*_):
        active=selected()
        tree.clear()
        restore_item=None
        for row in rows:
            prefix=key(row)
            star=w.settings.value(prefix+'/star',False,type=bool)
            description=w.settings.value(prefix+'/note','',type=str)
            if favorites.isChecked() and not star:
                continue
            if search.text().casefold() not in (json.dumps(row,ensure_ascii=False)+' '+description).casefold():
                continue
            checkout=row.get('checkout',{})
            stamp=datetime.fromtimestamp(row['timestamp']).strftime('%Y-%m-%d %H:%M') if 'timestamp' in row else 'Unknown'
            payload=f"{row['payload_bytes']:,} B" if 'payload_bytes' in row else '—'
            item=QTreeWidgetItem([('★ ' if star else '')+stamp,row.get('target',{}).get('role','—'),
                row['id'],row['status'],str(len(row.get('paths',[]))),payload,checkout.get('branch','—')])
            item.setData(0,Qt.UserRole,row)
            item.setToolTip(2,description)
            tree.addTopLevelItem(item)
            if row==active:
                restore_item=item
        tree.setCurrentItem(restore_item or tree.topLevelItem(0))
        update()

    def update(*_):
        row=selected()
        valid=bool(row and row['id'].startswith('backup-') and row['status']=='verified')
        target=row.get('target',{}) if row else {}
        ready=bool(row and compatible(row,w.router_rows.get(target.get('role'),{}),w.current_context.get('repo')))
        pending = getattr(getattr(w,'router_actions_page',None),'action',None)
        restore.setEnabled(ready and not pending and (not w.remote or
                           all(w.backend.supports(op) for op in ('deployment.restore-review','deployment.restore'))))
        download.setEnabled(valid)
        for widget in (note,save,star):
            widget.setEnabled(bool(row))
        note.clear()
        if not row:
            details.setPlainText('No matching receipts. Load the pinned device and select its original checkout before restoring.')
            return
        prefix=key(row)
        star.setText('Unstar' if w.settings.value(prefix+'/star',False,type=bool) else 'Star')
        note.setText(w.settings.value(prefix+'/note','',type=str))
        checkout=row.get('checkout',{})
        related=[r['id']+' · '+r['status'] for r in result['entries']
                 if r.get('backup_id')==row['id'] or r['id'] in (row.get('backup_id'),row.get('live_id'))]
        lines=[row['id']+' · '+row['status']+' · '+target.get('host','Unknown device')]
        if checkout:
            lines += [checkout['repo'],checkout['branch']+' · '+checkout['head']+
                      (' · modified checkout' if checkout.get('dirty') else '')]
        if valid and not ready:
            lines.append('Restore requires the original checkout and matching loaded router pin.')
        if related:
            lines.append('Related receipts · '+', '.join(related))
        lines+=row.get('paths',[])
        lines+=['','Receipt details',json.dumps(row,indent=2)]
        details.setPlainText('\n'.join(lines))

    def annotate(toggle=False):
        prefix=key(selected())
        w.settings.setValue(prefix+'/note',note.text())
        if toggle:
            w.settings.setValue(prefix+'/star',not w.settings.value(prefix+'/star',False,type=bool))
        w.settings.sync()
        populate()

    def proceed(export):
        row=selected()
        if w.draft_settings()!=w.config:
            details.setPlainText('Save or reload Settings first.')
            return
        dialog.accept()
        if export:
            records_gui.schedule(w,'Reviewing private artifact',
                lambda:w.backend.review_download('backup',row['id'],''),w.download_review_ready)
        else:
            records_gui.schedule(w,'Checking live files against verified originals',
                lambda:w.backend.review_live_restore(w.config,row['id'],role=row['target']['role']),
                w.select_live_restore_paths)

    save=button('Save note',lambda:annotate())
    star=button('Star',lambda:annotate(True))
    download=button('Download…',lambda:proceed(True))
    download.setVisible(w.remote and w.backend.supports('artifact.review'))
    restore=button('Review restore…',lambda:proceed(False),True)
    for control in (save,star,download,restore,button('Close',dialog.reject)):
        control.setAutoDefault(False)
        controls.addWidget(control)
    search.textChanged.connect(populate)
    favorites.toggled.connect(populate)
    tree.currentItemChanged.connect(update)
    populate()
    dialog.exec()
    # Release the parent link before callbacks retaining the window are destroyed.
    dialog.setParent(None)
    dialog.deleteLater()


def select_paths(w,review):
    from .gui import button,label
    role=review['target']['role']
    dialog=QDialog(w)
    dialog.setWindowTitle(f"{role} · {review['backup_id']} · Compare originals")
    dialog.resize(850,460)
    layout=QVBoxLayout(dialog)
    layout.addWidget(label('Only files matching the deployed candidate can be restored. Conflicts stay untouched. '
                           'Hover over a size for the full SHA-256.'))
    tree=QTreeWidget()
    tree.setRootIsDecorated(False)
    tree.setHeaderLabels(['File','State','Current','Original'])
    tree.setColumnWidth(0,335)
    tree.setColumnWidth(1,180)
    tree.setColumnWidth(2,145)
    layout.addWidget(tree)
    choices=[]
    for row in review['rows']:
        item=QTreeWidgetItem([row['key'],'Ready'])
        for col,side in enumerate(('current','remote'),2):
            item.setText(col,f"{row[side]['size']:,} B · {row[side]['sha256'][:8]}")
            item.setToolTip(col,row[side]['sha256'])
        item.setCheckState(0,Qt.Checked)
        tree.addTopLevelItem(item)
        choices.append(item)
    for key,state in [('created','Created · kept'),('conflicts','Conflict · skipped'),('already_original','Already original')]:
        for name in review.get(key,[]):
            tree.addTopLevelItem(QTreeWidgetItem([name,state]))
    confirm=button('Review selected originals…',dialog.accept,True)
    def update(*_):
        confirm.setEnabled(any(i.checkState(0)==Qt.Checked for i in choices))
    tree.itemChanged.connect(update)
    update()
    layout.addWidget(confirm)
    layout.addWidget(button('Cancel',dialog.reject))
    if dialog.exec():
        keys=[i.text(0) for i in choices if i.checkState(0)==Qt.Checked]
        if keys:
            records_gui.schedule(w,'Rechecking selected originals',
                lambda:w.backend.review_live_restore(w.config,review['backup_id'],keys,role=role),
                w.confirm_live_restore)
    # Release the parent link before callbacks retaining the window are destroyed.
    dialog.setParent(None)
    dialog.deleteLater()
