"""Client-local graphical onboarding for the shared SSH transport."""
from . import app_log
from pathlib import Path
import sys
from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QFormLayout,QWidget,
    QScrollArea,QLineEdit,QComboBox,QSpinBox,QCheckBox,QFileDialog,QMessageBox,QApplication)
from .gui import Worker, label, button, card, form_layout, detail_dialog
from . import remote_client as rc
from .remote_gui_adapter import RemoteGuiBackend, setup_command, FINGERPRINT_COMMAND


class NoWheelSpinBox(QSpinBox):
    def wheelEvent(self, event):
        event.ignore()


class ConnectionDialog(QDialog):
    def __init__(self,parent=None,*,store=None):
        super().__init__(parent)
        self.store=store if store is not None else rc.ConnectionStore()
        self.worker=None; self.reviewed=None; self.connected_backend=None
        self._accept_pending=False; self.pending_operation=None; self._callback=None; self.controls=[]; self.candidates=[]
        self._handling_terminal=False; self._finish_pending=False
        self.setWindowTitle('MerVLAN Tools — Development server connection')
        self.resize(790,720); self.setMinimumSize(570,450)
        outer=QVBoxLayout(self)
        outer.addWidget(label('Ubuntu connection','heading'))
        outer.addWidget(label('Connect to your Ubuntu development host. All MerVLAN operations run there. This client identity is separate from the ASUS router identity.','sub'))
        scroll=QScrollArea(); scroll.setWidgetResizable(True); content=QWidget(); layout=QVBoxLayout(content); scroll.setWidget(content); outer.addWidget(scroll,1)
        c=card(layout,'Saved development servers')
        row=QHBoxLayout(); self.profiles=QComboBox(); row.addWidget(self.profiles,1)
        self.new_btn=button('New',self.new_profile); row.addWidget(self.new_btn)
        self.remove_btn=button('Remove profile…',self.remove_profile); row.addWidget(self.remove_btn); c.addLayout(row)
        self.controls += [self.profiles,self.new_btn,self.remove_btn]
        if sys.platform == 'win32':
            c=card(layout,'Client OpenSSH runtime','Use the Windows system client or select a trusted extracted OpenSSH ZIP. Applies to all saved connections on this client.')
            self.runtime_label=label('','sub'); c.addWidget(self.runtime_label)
            row=QHBoxLayout()
            for text,fn in [('Choose folder…',self.choose_runtime),('Use system',self.system_runtime),('Check version',self.check_runtime)]:
                b=button(text,fn); row.addWidget(b); self.controls.append(b)
            c.addLayout(row); self.show_runtime()
        c=card(layout,'1 · Server information','Run MerVLAN Tools on your Ubuntu host over its existing OpenSSH service. No additional port or daemon is needed.')
        form=form_layout(c); self.fields={}
        for k,title,placeholder in [('name','Connection name','e.g. development'),('host','Hostname / IP','Ubuntu host address'),('user','SSH user','Ubuntu login account'),('tools_path','Ubuntu toolkit directory','Absolute path to extracted toolkit (contains tools.sh)')]:
            e=QLineEdit(); e.setPlaceholderText(placeholder); self.fields[k]=e; form.addRow(title,e); self.controls.append(e)
        self.port=NoWheelSpinBox(); self.port.setRange(1,65535); self.port.setValue(22); form.addRow('SSH port',self.port); self.controls.append(self.port)
        self.connect_timeout=NoWheelSpinBox(); self.connect_timeout.setRange(1,120); self.connect_timeout.setValue(10); form.addRow('Connection timeout (s)',self.connect_timeout)
        self.request_timeout=NoWheelSpinBox(); self.request_timeout.setRange(1,86400); self.request_timeout.setValue(300); form.addRow('Operation timeout (s)',self.request_timeout)
        self.allow_create=QCheckBox('Request permission to create Light / Full audit ZIPs (no overwrite)'); c.addWidget(self.allow_create); self.controls += [self.connect_timeout,self.request_timeout,self.allow_create]
        self.allow_config=QCheckBox('Request host configuration and onboarding permission'); c.addWidget(self.allow_config); self.controls.append(self.allow_config)
        self.allow_collect=QCheckBox('Request permission to collect private router evidence on Ubuntu')
        c.addWidget(self.allow_collect); self.controls.append(self.allow_collect)
        self.allow_deployment = QCheckBox('Allow reviewed backups and router scratch staging')
        self.allow_download = QCheckBox('Allow private artifact downloads to this client')
        self.allow_live_replacement = QCheckBox('Allow reviewed live file replacement and restore')
        self.allow_router_actions = QCheckBox('Allow confirmed Router Actions and MAIN settings saves')
        self.allow_router_backups = QCheckBox('Allow MAIN router backup pull, push, and local deletion')
        self.allow_tests = QCheckBox('Allow tests from trusted Ubuntu checkouts and pinned router selftests')
        self.allow_restarts = QCheckBox('Allow test reboots and wireless restarts (requires tests and collection)')
        self.allow_device_restarts = QCheckBox('Allow confirmed device restarts in Router Actions')
        for control in (self.allow_device_restarts, self.allow_tests, self.allow_restarts, self.allow_deployment, self.allow_live_replacement, self.allow_router_actions, self.allow_router_backups, self.allow_download):
            c.addWidget(control)
            self.controls.append(control)
        c=card(layout,'2 · Client SSH identity','Generate a new key or use an existing key on this client computer. The private key never leaves this client.')
        row=QHBoxLayout(); self.key=QLineEdit(); self.key.setPlaceholderText('Recommended private client location if empty'); row.addWidget(self.key,1)
        b=button('Browse…',self.browse_key); row.addWidget(b); c.addLayout(row); self.controls += [self.key,b]
        row=QHBoxLayout(); b=button('Generate new key…',self.generate); row.addWidget(b); self.controls.append(b)
        b=button('Copy public key',self.copy_public); row.addWidget(b); self.controls.append(b); c.addLayout(row)
        c=card(layout,'3 · Authorize on Ubuntu','Copy the complete setup command. Paste it once into a trusted Ubuntu terminal as the configured SSH user. It authorizes the public key and prints the host fingerprints for the next step. If your key is already authorized, skip this command and use Copy fingerprint command in step 4.')
        row=QHBoxLayout(); b=button('Copy setup command',self.copy_setup,True); row.addWidget(b); self.controls.append(b)
        b=button('Review command…',self.review_setup); row.addWidget(b); self.controls.append(b); c.addLayout(row)
        row=QHBoxLayout()
        b=button('Review Ubuntu revocation command…',self.review_revocation); row.addWidget(b); self.controls.append(b)
        b=button('Retire unused managed key…',self.review_retirement); row.addWidget(b); self.controls.append(b)
        c.addLayout(row)
        self.save_btn=button('Save connection settings',self.save,True); self.controls.append(self.save_btn)
        c=card(layout,'4 · Verify host identity','Scan discovers offered keys but does not authenticate them. Select only the fingerprint matching the trusted Ubuntu terminal output. No fingerprint needs to be pasted into a command.')
        self.trust_label=label('No host identity enrolled.','warning'); c.addWidget(self.trust_label)
        row=QHBoxLayout(); self.scan_btn=button('Discover host keys',self.scan); row.addWidget(self.scan_btn)
        b=button('Copy fingerprint command',lambda:self.copy_text(FINGERPRINT_COMMAND,'Fingerprint command copied. Run in the trusted Ubuntu terminal.')); row.addWidget(b); self.controls.append(b); c.addLayout(row)
        self.fingerprints=QComboBox(); c.addWidget(self.fingerprints); self.controls.append(self.fingerprints)
        row=QHBoxLayout(); self.trust_btn=button('Confirm verified fingerprint…',self.trust,True); row.addWidget(self.trust_btn)
        self.clear_btn=button('Forget saved trust…',self.clear_trust); row.addWidget(self.clear_btn); c.addLayout(row)
        self.controls += [self.scan_btn,self.trust_btn,self.clear_btn]
        c=card(layout,'5 · Connect','The toolkit checks authentication, protocol compatibility and the server workspace.')
        row=QHBoxLayout(); self.test_btn=button('Test connection',self.test); row.addWidget(self.test_btn); self.connect_btn=button('Connect',self.connect_server,True); row.addWidget(self.connect_btn); c.addLayout(row); self.controls += [self.test_btn,self.connect_btn]
        self.status=label('Choose a saved connection or create one.','sub'); outer.addWidget(self.status)
        footer=QHBoxLayout(); self.cancel_btn=button('Back',self.reject); footer.addWidget(self.cancel_btn); footer.addWidget(self.save_btn); outer.addLayout(footer)
        self.profiles.currentIndexChanged.connect(self.select_profile); self.fingerprints.currentIndexChanged.connect(self.update_controls)
        self.reload_profiles()

    def show_runtime(self):
        try: self.runtime_label.setText(rc.tool('ssh'))
        except Exception as exc: self.runtime_label.setText(str(exc))

    def choose_runtime(self):
        path=QFileDialog.getExistingDirectory(self,'Select trusted OpenSSH directory containing ssh.exe, ssh-keyscan.exe and ssh-keygen.exe',str(Path.home()))
        if not path:return
        if QMessageBox.question(self,'Use this OpenSSH runtime?', 'Only select binaries from a trusted source. All client SSH operations will use this directory:\n'+path, QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        try: rc.set_runtime(path); self.show_runtime(); self.status.setText('Client runtime saved. Existing keys and host trust are unchanged.')
        except Exception as exc:self.error(exc)

    def system_runtime(self):
        try:rc.set_runtime(None); self.show_runtime(); self.status.setText('Using Windows system OpenSSH.')
        except Exception as exc:self.error(exc)

    def check_runtime(self):
        self.run_worker('Checking local OpenSSH version',rc.runtime_info,lambda r:detail_dialog(self,'OpenSSH runtime',r['version']+'\n'+'\n'.join(r['paths'].values())))

    def reload_profiles(self, selected=None):
        profiles=self.store.list(); self.profiles.blockSignals(True); self.profiles.clear()
        self.profiles.addItem('New connection',None)
        for p in profiles:self.profiles.addItem(p['name']+' — '+p['host'],p['name'])
        index=self.profiles.findData(selected) if selected else (1 if profiles else 0)
        self.profiles.setCurrentIndex(max(0,index)); self.profiles.blockSignals(False); self.select_profile()

    def select_profile(self,*args):
        name=self.profiles.currentData()
        p=self.store.load(name) if name else None
        self.reviewed=p
        for k,e in self.fields.items(): e.setText(p[k] if p else '')
        self.key.setText(p['key_path'] if p else '')
        self.port.setValue(p['port'] if p else 22); self.connect_timeout.setValue(p['connect_timeout'] if p else 10); self.request_timeout.setValue(p['request_timeout'] if p else 300)
        self.allow_create.setChecked(p['allow_archive_create'] if p else False)
        self.allow_config.setChecked(bool(p and p.get('allow_config_write')))
        self.allow_collect.setChecked(bool(p and p.get('allow_router_collect')))
        self.allow_live_replacement.setChecked(bool(p and p.get('allow_live_replacement')))
        self.allow_device_restarts.setChecked(bool(p and p.get('allow_device_restarts')))
        self.allow_restarts.setChecked(bool(p and p.get('allow_test_restarts')))
        self.allow_tests.setChecked(bool(p and p.get('allow_tests')))
        self.allow_router_actions.setChecked(bool(p and p.get('allow_router_actions')))
        self.allow_router_backups.setChecked(bool(p and p.get('allow_router_backups')))
        self.allow_deployment.setChecked(bool(p and p.get('allow_deployment_write')))
        self.allow_download.setChecked(bool(p and p.get('allow_artifact_download')))
        self.fingerprints.clear(); self.candidates=[]
        self.trust_label.setText('Pinned: '+p['pin']['fingerprint'] if p and p['pin'] else 'No host identity enrolled.')
        self.update_controls()

    def new_profile(self): self.profiles.setCurrentIndex(0); self.select_profile()

    def key_path(self):
        path=self.key.text().strip()
        if not path:path=rc.suggested_key(self.fields['name'].text().strip()); self.key.setText(path)
        return path

    def draft(self):
        return rc.validate_profile({**{k:e.text().strip() for k,e in self.fields.items()},
            'key_path':self.key_path(),'port':self.port.value(),'connect_timeout':self.connect_timeout.value(),
            'request_timeout':self.request_timeout.value(),'allow_archive_create':self.allow_create.isChecked(),'allow_config_write':self.allow_config.isChecked(),'allow_router_collect':self.allow_collect.isChecked(),
            'allow_deployment_write':self.allow_deployment.isChecked(),
            'allow_live_replacement': self.allow_live_replacement.isChecked(),
            'allow_device_restarts': self.allow_device_restarts.isChecked(),
            'allow_test_restarts': self.allow_restarts.isChecked(),
            'allow_tests': self.allow_tests.isChecked(),
            'allow_router_actions': self.allow_router_actions.isChecked(),
            'allow_router_backups': self.allow_router_backups.isChecked(),
            'allow_artifact_download':self.allow_download.isChecked(),'pin':None})

    def saved(self):
        p=self.draft()
        if not self.reviewed or {**self.reviewed,'pin':None}!=p or self.store.load(p['name'])!=self.reviewed:
            raise ValueError('Save the current connection settings before discovering, trusting or connecting.')
        return self.reviewed.copy()

    def save(self):
        try:
            p=self.draft()
            if self.reviewed and self.store.load(self.reviewed['name'])!=self.reviewed:raise ValueError('Profile changed externally; reopen this dialog.')
            saved=self.store.save(p,edit=self.reviewed is not None)
            self.reload_profiles(saved['name']); self.status.setText('Connection settings saved locally. No connection made.')
        except Exception as exc:self.error(exc)

    def remove_profile(self):
        if not self.reviewed:return
        if QMessageBox.question(self,'Remove connection profile?','Remove the saved settings and pinned host identity for '+self.reviewed['name']+'? The SSH key and host authorization will NOT be removed.',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        try:self.store.remove(self.reviewed['name'],self.reviewed); self.reload_profiles(); self.status.setText('Profile removed; key and host authorization preserved.')
        except Exception as exc:self.error(exc)

    def browse_key(self):
        path=QFileDialog.getOpenFileName(self,'Select client private key',self.key.text() or str(Path.home()/'.ssh'),'All files (*)')[0]
        if path:self.key.setText(path)

    def generate(self):
        try:
            target=self.key_path()
            if QMessageBox.question(self,'Create new client key?','Create an unencrypted ED25519 client key at:\n'+target+'\n\nExisting keys are never overwritten. Choose another path to use a different key.',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
            self.run_worker('Generating client identity',lambda:rc.create_identity(target,True),self.generated)
        except Exception as exc:self.error(exc)

    def generated(self,result):
        self.key.setText(result['key_path']); self.status.setText('Key created and checked. Copy the complete setup command in step 3.')

    def copy_text(self,text,message):QApplication.clipboard().setText(text); self.status.setText(message)
    def copy_public(self):
        try:self.copy_text(rc.public_identity(self.key_path())['public_key'],'Public key copied (not private key).')
        except Exception as exc:self.error(exc)
    def copy_setup(self):
        try:self.copy_text(setup_command(self.key_path()),'Setup command copied. Run once on your trusted Ubuntu terminal as the intended login user.')
        except Exception as exc:self.error(exc)
    def review_setup(self):
        try:detail_dialog(self,'Ubuntu setup command — public key only',setup_command(self.key_path()))
        except Exception as exc:self.error(exc)

    def review_revocation(self):
        try:
            target=self.key_path()
            self.run_worker('Preparing manual Ubuntu revocation', lambda: rc.revocation_command(target),
                            self.show_revocation)
        except Exception as exc:
            self.error(exc)

    def show_revocation(self,result):
        self.status.setText('Manual revocation command ready')
        detail_dialog(self, 'Ubuntu revocation command · public key only', result['command'])

    def review_retirement(self):
        try:
            target=self.key_path()
            self.run_worker('Reviewing unused managed client identity',
                            lambda: rc.review_client_retirement(target,self.store), self.confirm_retirement)
        except Exception as exc:
            self.error(exc)

    def confirm_retirement(self,review):
        message='\n'.join((review['path'],review['public_path'],review['fingerprint'],
                           'The pair moves to private retirement storage. Ubuntu authorization is separate.'))
        if QMessageBox.question(self,'Retire this exact client identity?',message,
                               QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
                               QMessageBox.StandardButton.No)==QMessageBox.StandardButton.Yes:
            self.pending_operation=('Retiring reviewed client identity',lambda:rc.retire_client_identity(review,self.store),
                                    lambda result:self.status.setText('Client identity retired to '+result['retired_path']))
        else:
            self.status.setText('Retirement cancelled.')

    def scan(self):
        try:
            p=self.saved()
            if p['pin']:raise ValueError('Forget saved trust explicitly before enrolling a replacement.')
            self.run_worker('Discovering unverified host keys',lambda:rc.scan_host(p),self.scanned)
        except Exception as exc:self.error(exc)
    def scanned(self,result):
        self.candidates=result; self.fingerprints.clear(); self.fingerprints.addItem('Select a matching fingerprint',None)
        for candidate in result:self.fingerprints.addItem(candidate['type']+' · '+candidate['fingerprint'],candidate['fingerprint'])
        self.status.setText('Compare with the trusted Ubuntu terminal. Do not trust scan results alone.')
    def trust(self):
        try:
            p=self.saved(); fingerprint=self.fingerprints.currentData()
            if not fingerprint or p['pin']:raise ValueError('Select an independently verified fingerprint.')
            if QMessageBox.question(self,'Confirm independently verified host identity?',p['host']+':'+str(p['port'])+'\n'+fingerprint+'\n\nConfirm that this exactly matches the fingerprint from your trusted Ubuntu terminal.',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
            self.run_worker('Enrolling verified identity',lambda:self.store.enroll(p['name'],fingerprint),self.trusted)
        except Exception as exc:self.error(exc)
    def trusted(self,p):self.reload_profiles(p['name']); self.status.setText('Host identity pinned. You can now connect.')
    def clear_trust(self):
        try:
            p=self.saved()
            if not p['pin']:return
            if QMessageBox.question(self,'Forget pinned host identity?', 'Remove this saved fingerprint only? Re-enrollment requires independent verification.\n'+p['pin']['fingerprint'],QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
            self.trusted(self.store.clear_trust(p['name'],p['pin']['fingerprint'])); self.status.setText('Old trust removed. Verify the new host identity independently.')
        except Exception as exc:self.error(exc)

    def test(self):
        try:
            p=self.saved()
            def run():
                adapter=RemoteGuiBackend.connect(p,root=self.store.root)
                try:
                    w=adapter.workspace(adapter.load_config()); inventory=adapter.list_audits(adapter.load_config())
                    return {'repo':w['context'].get('repo','No repository selected'),'version':adapter.session.capabilities['version'],'count':len(inventory['entries'])}
                finally:adapter.close()
            self.run_worker('Testing SSH connection',run,lambda r:self.status.setText(f"PASS — server {r['version']} · {r['count']} audit ZIP(s)\n{r['repo']}"))
        except Exception as exc:self.error(exc)
    def connect_server(self):
        try:
            p=self.saved(); self.run_worker('Connecting to Ubuntu workspace',lambda:RemoteGuiBackend.connect(p,root=self.store.root),self.connected)
        except Exception as exc:self.error(exc)
    def connected(self,adapter):self.connected_backend=adapter; self._accept_pending=True; self.status.setText('Connected.')

    def update_controls(self,*args):
        idle=self.worker is None
        for control in self.controls:control.setEnabled(idle)
        saved=self.reviewed is not None; pinned=saved and self.reviewed['pin'] is not None
        self.fields['name'].setEnabled(idle and not saved)
        self.remove_btn.setEnabled(idle and saved); self.scan_btn.setEnabled(idle and saved and not pinned)
        self.clear_btn.setEnabled(idle and pinned); self.trust_btn.setEnabled(idle and saved and not pinned and bool(self.fingerprints.currentData()))
        self.test_btn.setEnabled(idle and pinned); self.connect_btn.setEnabled(idle and pinned); self.cancel_btn.setEnabled(idle)

    def error(self,exc):
        app_log.emit(1,'ssh.setup',exc=exc)
        self.status.setText('Refused / failed: '+str(exc)); QMessageBox.warning(self,'Connection setup',str(exc))
    def run_worker(self,message,fn,callback):
        if self.worker:return
        self.status.setText(message+'…'); self._callback=callback; self.worker=Worker(fn)
        queued=Qt.ConnectionType.QueuedConnection
        self.worker.result.connect(self.worker_result,queued); self.worker.failed.connect(self.failed,queued); self.worker.finished.connect(self.worker_finished,queued)
        self.update_controls(); self.worker.start()
    @Slot(object)
    def worker_result(self,value):
        self._handling_terminal=True
        try:self._callback(value)
        except Exception as exc:self.error(exc)
        finally:self._finish_terminal()
    @Slot(str)
    def failed(self,message):
        self._handling_terminal=True
        try:self.error(message)
        finally:self._finish_terminal()
    def _finish_terminal(self):
        self._handling_terminal=False
        if self._finish_pending:
            self._finish_pending=False
            self.worker_finished()
    @Slot()
    def worker_finished(self):
        if self._handling_terminal:
            self._finish_pending=True
            return
        worker=self.worker; self.worker=None; worker.deleteLater(); self.update_controls()
        if self.pending_operation:
            action,self.pending_operation=self.pending_operation,None
            self.run_worker(*action)
        elif self._accept_pending:self.accept()
    def reject(self):
        if not self.worker:super().reject()
    def closeEvent(self,event):
        if self.worker:event.ignore()
        else:super().closeEvent(event)


class SavedWorkspaceDialog(QDialog):
    """Fast saved-profile chooser; detailed onboarding stays in ConnectionDialog."""
    def __init__(self,parent=None,*,store=None):
        super().__init__(parent)
        self.store=store if store is not None else rc.ConnectionStore()
        self.worker=None; self.connected_backend=None; self.rows={}
        self.setWindowTitle('MerVLAN Tools — SSH connections')
        self.resize(650,390); self.setMinimumSize(480,300)
        outer=QVBoxLayout(self)
        outer.addWidget(label('SSH connections','heading'))
        outer.addWidget(label('Connect to a saved Ubuntu host, or edit its connection settings.','sub'))
        scroll=QScrollArea(); scroll.setWidgetResizable(True)
        self.content=QWidget(); self.rows_layout=QVBoxLayout(self.content)
        self.rows_layout.setContentsMargins(0,0,0,0); scroll.setWidget(self.content); outer.addWidget(scroll,1)
        self.status=label('Connect to Ubuntu to choose a checkout.','sub'); outer.addWidget(self.status)
        footer=QHBoxLayout(); self.new_btn=button('Add connection…',lambda:self.edit_profile(None),True); footer.addWidget(self.new_btn)
        self.refresh_btn=button('Refresh',self.reload_rows); footer.addWidget(self.refresh_btn); footer.addStretch()
        from . import support_gui
        support=button('Logging and support…',lambda:support_gui.show())
        support.setAutoDefault(False)
        footer.addWidget(support)
        self.cancel_btn=button('Cancel',self.reject); footer.addWidget(self.cancel_btn); outer.addLayout(footer)
        for control in (self.new_btn,self.refresh_btn,self.cancel_btn):control.setAutoDefault(False)
        self.reload_rows()

    def reload_rows(self):
        if self.worker:return
        while self.rows_layout.count():
            item=self.rows_layout.takeAt(0)
            if item.widget() is not None:item.widget().hide(); item.widget().deleteLater()
        self.rows={}
        try:profiles=self.store.list()
        except Exception as exc:
            self.status.setText('Cannot load saved connections: '+str(exc)); return
        if not profiles:
            self.rows_layout.addWidget(label('No saved connections. Choose Add connection to set up a connection.','sub'))
        for profile in profiles:
            name=profile['name']; pinned=profile['pin'] is not None
            c=card(self.rows_layout,name)
            row=QHBoxLayout(); info=QVBoxLayout()
            info.addWidget(label(f"{profile['user']}@{profile['host']}  ·  Port {profile['port']}",'sub'))
            info.addWidget(label('Host identity verified at enrollment' if pinned else 'Setup required · verify host identity','status' if pinned else 'warning'))
            row.addLayout(info,1)
            edit=button('Edit',lambda checked=False,n=name:self.edit_profile(n)); edit.setAutoDefault(False); row.addWidget(edit)
            connect=button('Connect',lambda checked=False,p=profile:self.connect_profile(p),True); connect.setAutoDefault(False); row.addWidget(connect)
            if not pinned:connect.setToolTip('Edit this connection to verify its host identity first.')
            c.addLayout(row); self.rows[name]=(profile,edit,connect)
        self.rows_layout.addStretch(); self.update_controls()

    def update_controls(self):
        idle=self.worker is None
        for control in (self.new_btn,self.refresh_btn,self.cancel_btn):control.setEnabled(idle)
        for profile,edit,connect in self.rows.values():
            edit.setEnabled(idle); connect.setEnabled(idle and profile['pin'] is not None)

    def edit_profile(self,name):
        if self.worker:return
        editor=None
        try:
            editor=ConnectionDialog(self,store=self.store)
            if name is None:editor.new_profile()
            else:editor.reload_profiles(name)
            if editor.exec()==QDialog.DialogCode.Accepted:
                if editor.connected_backend is None:raise RuntimeError('No connected remote session.')
                self.connected_backend=editor.connected_backend
        except Exception as exc:self.status.setText('Connection setup failed: '+str(exc))
        finally:
            if editor is not None:editor.deleteLater()
        if self.connected_backend is not None:self.accept()
        else:self.reload_rows()

    def connect_profile(self,reviewed):
        if self.worker:return
        try:
            profile=self.store.load(reviewed['name'])
            if profile!=reviewed:raise ValueError('Saved connection changed; refresh and review it first.')
            if not profile['pin']:raise ValueError('Verify the host identity in Edit first.')
        except Exception as exc:self.status.setText('Connection refused: '+str(exc)); return
        self.status.setText('Connecting to '+profile['name']+'…')
        self.worker=Worker(lambda:RemoteGuiBackend.connect(profile,root=self.store.root))
        queued=Qt.ConnectionType.QueuedConnection
        self.worker.result.connect(self.worker_result,queued); self.worker.failed.connect(self.worker_failed,queued)
        self.worker.finished.connect(self.worker_finished,queued)
        self.update_controls(); self.worker.start()

    @Slot(object)
    def worker_result(self,adapter):
        self.connected_backend=adapter
        self.status.setText('Connected.')

    @Slot(str)
    def worker_failed(self,message):self.status.setText('Connection failed: '+message)

    @Slot()
    def worker_finished(self):
        worker=self.worker; self.worker=None; worker.deleteLater(); self.update_controls()
        if self.connected_backend is not None:self.accept()

    def reject(self):
        if not self.worker:super().reject()

    def closeEvent(self,event):
        if self.worker:event.ignore()
        else:super().closeEvent(event)
