"""Client-only, named selections. Profiles never dispatch or bind a device."""
import json
from PySide6.QtCore import Qt,QSignalBlocker
from PySide6.QtWidgets import QHBoxLayout,QComboBox,QMessageBox,QInputDialog
from .gui import button,label

KEY='namedTestProfilesV1'


def valid(kind, item):
    if not isinstance(item,dict):
        return False
    if kind=='suite':
        from . import suite_runner,core
        groups=item.get('groups')
        if not isinstance(groups,list) or not all(isinstance(g,str) for g in groups):
            return False
        try:
            suite_runner.arguments(item,groups_allowed=groups)
            return True
        except core.Refusal:
            return False
    return (all(type(item.get(k)) is bool for k in ('automatic','repeat','capture'))
            and isinstance(item.get('phases'),list)
            and all(p in ('wireless','reboot') for p in item['phases'])
            and isinstance(item.get('cases'),list)
            and all(isinstance(c,list) and len(c)==2 and all(isinstance(s,str) for s in c)
                    for c in item['cases']))


def load(settings):
    try:
        data=json.loads(settings.value(KEY,'{}',type=str))
        if isinstance(data,dict):
            return {kind:{name:item for name,item in group.items() if valid(kind,item)}
                    for kind,group in data.items() if kind in ('cases','suite') and isinstance(group,dict)}
    except ValueError:
        pass
    return {}


class Profiles:
    def __init__(self,parent,layout,kind):
        self.parent=parent
        self.kind=kind
        self.w=parent.window if kind=='cases' else parent.parent()
        self.combo=QComboBox()
        self.combo.setMinimumWidth(120)
        row=QHBoxLayout()
        layout.addLayout(row)
        row.addWidget(label('Test profile' if kind=='cases' else 'Suite preset','sub',False))
        row.addWidget(self.combo,1)
        self.apply=button('Load',self.restore)
        self.save=button('Save as…',self.prompt)
        self.remove=button('Delete',self.delete)
        for b in (self.apply,self.save,self.remove):
            row.addWidget(b)
        self.enabled=True
        self.reload()

    def reload(self,name=''):
        self.items=load(self.w.settings).get(self.kind,{})
        self.combo.clear()
        self.combo.addItems(sorted(self.items,key=str.casefold))
        if name in self.items:
            self.combo.setCurrentText(name)
        self.enable(self.enabled)

    def enable(self,enabled):
        self.enabled=enabled
        self.save.setEnabled(enabled)
        for b in (self.combo,self.apply,self.remove):
            b.setEnabled(enabled and bool(self.items))

    def store(self,name,data):
        all_items=load(self.w.settings)
        group=all_items.setdefault(self.kind,{})
        if data is None:
            group.pop(name,None)
        else:
            group[name]=data
        self.w.settings.setValue(KEY,json.dumps(all_items))
        self.w.settings.sync()
        self.reload(name)

    def prompt(self):
        p=self.parent
        if self.kind=='cases':
            data=dict(cases=[[r['kind'],r['name']] for r in p.checked()],phases=p.phases(),
                      capture=p.optional_capture if getattr(p,"required",False) else p.capture.isChecked(),
                      repeat=p.repeat.isChecked(),automatic=p.mode.currentData())
            if not (data['cases'] or data['phases']):
                QMessageBox.information(p.window,'Empty profile','Check tests or a recovery step first.')
                return
        else:
            data=p.options()
        name,ok=QInputDialog.getText(self.w,'Save selection','Name for this connection. Loading never starts a run.')
        name=name.strip()
        if not ok or not name:
            return
        if name in self.items and not self.confirm('Replace',name):
            return
        self.store(name,data)

    def confirm(self,verb,name=None):
        return QMessageBox.question(self.w,verb+' selection',verb+' saved selection '+(name or self.combo.currentText())+'?',
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes

    def delete(self):
        if self.confirm('Delete'):
            self.store(self.combo.currentText(),None)

    def restore(self):
        p=self.parent
        data=self.items[self.combo.currentText()]
        if self.kind=='suite':
            missing=set(data['groups'])-set(p.group_names)
            if not missing:
                p.mode.setCurrentIndex(p.mode.findData(data['mode']))
                p.workers.setValue(data['workers'])
                p.nolog.setChecked(data['nolog'])
                for group,box in zip(p.group_names,p.groups):
                    box.setChecked(group in data['groups'])
                return
        else:
            selected={tuple(row) for row in data['cases']}
            items={(i.text(1),i.text(0)):i for i in p.items()}
            missing={name for kind,name in selected-items.keys()}
            if not missing:
                with QSignalBlocker(p.cases):
                    for key,item in items.items():
                        item.setCheckState(0,Qt.Checked if key in selected else Qt.Unchecked)
                p.search.clear()
                p.kind.setCurrentIndex(0)
                p.wireless.setChecked('wireless' in data['phases'])
                p.reboot.setChecked('reboot' in data['phases'])
                p.repeat.setChecked(data['repeat'])
                p.mode.setCurrentIndex(int(data['automatic']))
                p.update()
                p.optional_capture=data['capture']
                if not getattr(p,'required',False):
                    p.capture.setChecked(data['capture'])
                p.devices.setCurrentIndex(-1)
                p.update()
                return
        QMessageBox.warning(self.w,'Selection unavailable',
            'No changes applied. Missing from this checkout\n'+'\n'.join(sorted(missing)))
