"""Desktop controls and reviews for a deployment with optional follow-up steps."""
import hashlib
from PySide6.QtWidgets import QCheckBox,QHBoxLayout,QMessageBox,QDialog,QVBoxLayout,QPlainTextEdit
from . import deploy_run, records_gui
from .gui import button,label
from .live_replacement import NODE_FILES

SYNC_FILES = NODE_FILES | {'functions/service-event-handler.sh','functions/heal_event.sh'}


class FollowUp:
    def __init__(self,w,panel):
        self.w = w
        self.key = None
        row = QHBoxLayout()
        panel.addLayout(row)
        self.sync = QCheckBox('Sync to nodes')
        self.settings_sync = QCheckBox('Sync settings only')
        self.settings_sync.toggled.connect(self.update)
        self.tests = QCheckBox('Run checked tests')
        self.capture = QCheckBox('Before / after evidence')
        self.choose = button('Choose tests…',lambda:w.nav.setCurrentRow(8))
        for control in (self.sync,self.settings_sync,self.tests,self.choose,self.capture):
            row.addWidget(control)
        self.note = label('', 'sub')
        panel.addWidget(self.note)
        self.sync.clicked.connect(self.save)
        self.sync.setToolTip('After MAIN verification, sync runtime files and settings. Remembered for this checkout.')
        for control in (self.tests,self.capture):
            control.toggled.connect(self.update)

    def save(self,checked):
        if self.key:
            self.w.settings.setValue(self.key,checked)
            self.update()

    def update(self,*_):
        w = self.w
        if not hasattr(w,'tests_panel'):
            return
        repo = w.current_context.get('repo','')
        key = 'syncAfter/'+hashlib.sha256((repo or '').encode()).hexdigest()
        if key!=self.key:
            self.key = key
            self.tests.setChecked(False)
            self.capture.setChecked(False)
        supported = lambda name: not w.remote or w.backend.supports(name)
        role = w.deploy_devices.currentData()
        nodes = any(k.startswith('NODE') for k in w.router_rows)
        runtime = bool(set(w.checked_deployment_keys()) & SYNC_FILES)
        usable = role=='MAIN' and nodes and runtime and supported('router.action') and supported('router.action-status')
        idle = not w.worker and not w.router_actions_page.action
        migrating = role == 'MAIN' and 'settings/settings.json' in w.checked_deployment_keys()
        self.settings_sync.setVisible(migrating)
        self.sync.setVisible(not migrating)
        self.settings_sync.setEnabled(bool(idle and migrating and nodes and supported('router.action') and supported('router.action-status')))
        if not migrating or not nodes:
            self.settings_sync.setChecked(False)
        usable = usable and not migrating
        self.sync.setEnabled(bool(idle and usable))
        self.sync.setChecked(bool(usable and w.settings.value(key,False,type=bool)))
        self.tests.setEnabled(bool(idle and supported('tests.run')))
        self.choose.setEnabled(bool(idle))
        self.capture.setEnabled(bool(idle and supported('router.collect')))
        rows = w.tests_panel.checked()
        self.tests.setToolTip('Use cases checked on Tests. Router tests run on the deployment target. No restarts.')
        self.tests.setText(f'Run checked tests ({len(rows)})')
        if self.tests.isChecked() and not rows:
            note = 'Choose tests first. The deployment runs checked cases once without restart steps.'
        elif self.settings_sync.isChecked():
            note = 'After verification MAIN distributes only settings to its configured nodes.'
        elif migrating:
            note = ('Settings migration retains compatible MAIN values. Select settings-only sync to distribute them.'
                    if self.settings_sync.isEnabled() else 'Configure nodes and enable Router Actions for settings-only sync.')
        elif self.sync.isChecked():
            note = 'After verification, MAIN will sync runtime files and settings to its configured nodes.'
        elif role=='MAIN' and not nodes:
            note = 'Sync requires configured nodes.'
        elif role=='MAIN' and runtime and not usable:
            note = 'Enable Router Actions on the companion to sync after deployment.'
        elif role=='MAIN' and w.checked_deployment_keys() and not runtime:
            note = 'These files stay on MAIN. They are outside the node sync list.'
        else:
            note = 'Replacement includes backup and readback verification. Router tests include evidence.'
        self.note.setText(note)

    def review(self,plan,alternate):
        w = self.w
        role = plan['target']['role']
        tests = w.tests_panel.checked() if self.tests.isChecked() else []
        capture = self.capture.isChecked() or any(r['kind']=='Router' for r in tests)
        nodes = {k:deploy_run.identity(v) for k,v in w.router_rows.items() if k.startswith('NODE')} if self.sync.isChecked() else {}
        payload = {r['key']:r['local']['sha256'] for r in plan['rows'] if r['key'] in SYNC_FILES}
        if w.router_actions_page.action:
            return QMessageBox.information(w,'Action pending','Wait for the pending router action.')
        if self.tests.isChecked() and not tests:
            return QMessageBox.information(w,'No tests checked','Choose cases on Tests or clear Run checked tests.')
        if capture and w.remote and not w.backend.supports('router.collect'):
            return QMessageBox.information(w,'Evidence required','Enable router evidence collection and reconnect.')
        if nodes and (role!='MAIN' or not payload):
            return QMessageBox.information(w,'Sync unavailable','Select a runtime file on MAIN.')
        options = dict(settings_sync=self.settings_sync.isChecked(),nodes=nodes,tests=tests,capture=capture,payload=payload,
                       review=not w.remote or w.backend.supports('artifact.review'),refs=records_gui.baselines(w))
        steps = [f"Replace on {role} · {plan['target']['host']} · {plan['checkout']['branch']}",
                 plan['target']['fingerprint']]
        for row in plan['rows']:
            if row.get('create'):
                steps.append(f"Create {row['key']} · {row['local']['size']} bytes · {row['mode']:04o}. "
                             'Restore will leave this new file in place.')
            elif row['local'].get('size') == 0:
                steps.append('Warning · empty replacement for ' + row['key'])
            migration = row.get('migration')
            if migration:
                steps.append('Migrate MAIN settings after runtime files. '
                             f"Preserve {len(migration['preserved'])} existing values.")
                for group in ('removed','added','incompatible'):
                    if migration[group]:
                        steps.append(group.title()+' · '+', '.join(migration[group]))
        if options['settings_sync']:
            steps.append('MAIN will distribute settings only to all configured nodes after verification.')
        if plan.get('boot_recovery'):
            if nodes or tests or alternate:
                return QMessageBox.information(w,'Boot recovery','Use checkout files only. Clear tests and sync.')
            if not w.confirm_operation('Recover failed node boot?',
                    f'{role} has a stalled boot handoff. Both recorded processes are absent. '
                    'Replace only the selected boot files without clearing protection markers? '
                    'This will not restart the node or restore service automatically.', plan):
                return
            options['boot_recovery'] = True
            steps.append('Failed-boot recovery · preserve shield markers and verify the same boot before each write.')
        if alternate:
            steps.append('Alternate source · '+str(alternate['value']))
        if capture:
            steps.append('Collect private evidence before and after the workflow. With download access, compare locally.')
        steps += ['Back up originals, replace and verify each file. Preserve router permissions.']
        steps.extend('  '+(r['remote'].get('physical_path') or r['destination']) for r in plan['rows'])
        if nodes:
            steps += ['Run full MerVLAN Sync Nodes including settings and runtime files. MAIN determines recipients.',
                      'Verify selected runtime files against toolkit devices · '+', '.join(nodes)]
            for name,node in nodes.items():
                steps.append(name+' · '+node['host']+' · '+(node['fingerprint'] or 'Unpinned · cannot verify'))
        if tests:
            steps.append('Run trusted checked tests once, without restart steps. Router cases use '+role+'.')
            steps.extend('  '+r['kind']+' · '+r['name'] for r in tests)
        steps.append('Save private results in History and refresh comparison.')
        if w.confirm_operation('Review deployment','\n\n'.join(steps),dict(plan=plan,follow_up=options)):
            w.pending_operation = ('Deploying to '+role,lambda progress:deploy_run.run(
                w.backend,w.config,plan,alternate,options,progress,w.journal.checkpoint),self.finished,True)
        else:
            w.footer.setText('Deployment canceled')

    def finished(self,result):
        w = self.w
        record,comparison = result
        records_gui.remember(w,record)
        if comparison:
            w.show_deployment_comparison(comparison)
        elif 'receipt' in record or any(s['name'].startswith('Back up') for s in record['stages']):
            w.clear_deployment()
        w.footer.setText(record['title']+' · '+record['status'])
        w.activity.setText(w.footer.text())
        receipt = record.get('receipt',{})
        lines = [s['name']+'   ·   '+s['status'] for s in record['stages']]
        lines += [record.get('error','')]
        if record.get('sync'):
            lines += ['Sync token   '+record['sync']['token']]
        if receipt.get('backup_id'):
            lines += ['Backup   '+receipt['backup_id']]
        if record.get('refresh_error'):
            lines += ['Comparison unavailable · '+record['refresh_error']]
        dialog = QDialog(w)
        dialog.setWindowTitle(w.footer.text())
        dialog.resize(720,440)
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit('\n'.join(lines))
        text.setReadOnly(True)
        layout.addWidget(text)
        row = QHBoxLayout()
        layout.addLayout(row)
        row.addWidget(button('Technical details',lambda:text.setPlainText(record['output'])))
        row.addWidget(button('Debug ZIP…',lambda:records_gui.export(w,record) and dialog.accept()))
        row.addWidget(button('Close',dialog.accept,True))
        dialog.exec()
        dialog.deleteLater()
