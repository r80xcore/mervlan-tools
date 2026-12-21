"""Client preferences and checkout selection for the shared dashboard."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout,
    QHeaderView, QLineEdit, QMessageBox, QPlainTextEdit, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout)
from .gui import button, card, label


class CheckoutPicker:
    def __init__(self, window, layout):
        self.window = w = window
        self.roots = w.settings.value('checkoutRoots', [], type=list) or []
        self.favorites = w.settings.value('checkoutFavorites', [], type=list)
        self.available = (w.backend.supports('workspace.discover') if w.remote
                          else callable(getattr(type(w.backend), 'checkouts', None)))
        panel = card(layout, 'MerVLAN checkouts')
        line = QHBoxLayout()
        panel.addLayout(line)
        self.search = QLineEdit()
        self.search.setPlaceholderText('Filter by folder or branch')
        line.addWidget(self.search, 1)
        self.controls = [button('Folders…', self.edit_roots), button('Scan', self.scan)]
        for control in self.controls:
            line.addWidget(control)
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setStyleSheet('QTreeWidget {background:#121d28; alternate-background-color:#172431; border:0;}'
                                'QTreeWidget::item {padding:6px;} QTreeWidget::item:selected {background:#23536a;}'
                                'QHeaderView::section {background:#263b4c; padding:6px; border:0;}')
        self.tree.setHeaderLabels(['Folder', 'Git branch', 'Commit', 'Test drivers'])
        self.tree.header().setStretchLastSection(False)
        for i in range(4):
            self.tree.header().setSectionResizeMode(i, QHeaderView.Stretch if i < 2 else QHeaderView.ResizeToContents)
        self.tree.setMinimumHeight(190)
        panel.addWidget(self.tree)
        self.note = label('Scanning Ubuntu folders…' if self.available else
                          'Checkout selection requires a v0.014 host and host configuration permission.', 'sub')
        panel.addWidget(self.note)
        actions = QHBoxLayout()
        panel.addLayout(actions)
        self.path = label('', 'sub')
        actions.addWidget(self.path, 1)
        self.favorite = button('Favorite', self.toggle)
        self.open = button('Switch checkout', self.switch, True)
        actions.addWidget(self.favorite)
        actions.addWidget(self.open)
        self.search.textChanged.connect(self.filter)
        self.tree.currentItemChanged.connect(self.update)
        self.tree.itemDoubleClicked.connect(self.switch)
        self.rows = []
        self.update()

    def selected(self):
        item = self.tree.currentItem()
        return item.data(0, Qt.UserRole) if item and not item.isHidden() else None

    def update(self, *_):
        row = self.selected()
        path = row['repo'] if row else ''
        self.path.setText(path)
        ready = (self.available and not self.window.worker
                 and not getattr(getattr(self.window,'router_actions_page',None),'action',None)
                 and (not self.window.remote or self.window.backend.connected()))
        for control in self.controls:
            control.setEnabled(ready)
        self.favorite.setEnabled(bool(ready and row))
        self.favorite.setText('Unfavorite' if path in self.favorites else 'Favorite')
        active = path == self.window.current_context.get('repo')
        self.open.setText('Active checkout' if active else 'Switch checkout')
        self.open.setEnabled(bool(ready and row and not active))

    def save_preferences(self):
        settings = self.window.settings
        settings.setValue('checkoutRoots', self.roots)
        settings.setValue('checkoutFavorites', self.favorites)
        settings.sync()

    def edit_roots(self):
        dialog = QDialog(self.window)
        dialog.setWindowTitle('Ubuntu search folders')
        layout = QVBoxLayout(dialog)
        layout.addWidget(label('Enter one trusted parent folder per line. Only immediate children are scanned.'))
        paths = QPlainTextEdit('\n'.join(self.roots))
        layout.addWidget(paths)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(510, 250)
        if dialog.exec():
            roots = list(dict.fromkeys(s.strip() for s in paths.toPlainText().splitlines() if s.strip()))
            self.scan(roots=roots)

    def scan(self, checked=False, *, roots=None):
        w = self.window
        if w.worker or not self.available:
            return
        roots = self.roots if roots is None else roots
        if not roots:
            self.note.setText('Choose Folders… to add a trusted Ubuntu parent directory for your checkouts.')
            return
        self.tree.clear()
        self.rows = []
        self.note.setText('Scanning Ubuntu folders…')
        def display(result):
            self.roots = roots
            self.rows = result['rows']
            self.note.setText('  ·  '.join([f'{len(self.rows)} checkouts', *result['warnings']]))
            self.render(w.current_context.get('repo'))
            w.footer.setText('Select a checkout to begin' if not w.current_context.get('repo') else 'Ready')
        self.scan_callback = display
        w.start('Discovering checkouts', lambda: w.backend.checkouts(w.config, roots), display)

    def render(self, selected):
        self.tree.clear()
        for row in sorted(self.rows, key=lambda r: r['repo'] not in self.favorites):
            path = row['repo']
            name = ('★ ' if path in self.favorites else '') + path.rsplit('/', 1)[-1]
            drivers = ' + '.join(key for key in ('local', 'router') if row[key])
            item = QTreeWidgetItem([name, row['branch'], row['head'][:9], drivers or '—'])
            item.setData(0, Qt.UserRole, row)
            item.setToolTip(0, path)
            self.tree.addTopLevelItem(item)
            if path == selected:
                self.tree.setCurrentItem(item)
        if self.tree.currentItem():
            self.tree.scrollToItem(self.tree.currentItem())
        self.filter()

    def filter(self, *_):
        query = self.search.text().casefold()
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            row = item.data(0, Qt.UserRole)
            item.setHidden(query not in (row['repo'] + ' ' + row['branch']).casefold())
        self.update()

    def toggle(self):
        path = self.selected()['repo']
        if path in self.favorites:
            self.favorites.remove(path)
        else:
            self.favorites.append(path)
        self.render(path)

    def switch(self, *_):
        if not self.open.isEnabled():
            return
        w = self.window
        if w.draft_settings() != w.config:
            QMessageBox.information(w, 'Unsaved settings', 'Save or reload Settings before switching.')
            return
        row = self.selected()
        current = w.current_context.get('profile_path')
        dialog = QDialog(w)
        dialog.setWindowTitle('Switch checkout')
        panel = QVBoxLayout(dialog)
        panel.addWidget(label('Use this checkout as the Ubuntu default for all clients?'))
        panel.addWidget(label(row['repo'] + '\n' + row['branch'] + ' · ' + row['head'][:12], 'section'))
        panel.addWidget(label('Router profile for this checkout\n' + row['profile']))
        keep = QCheckBox('Keep the current router profile as a custom path')
        if current and current != row['profile']:
            keep.setChecked(w.profile_available)
            panel.addWidget(keep)
            panel.addWidget(label(current, 'sub'))
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        panel.addWidget(buttons)
        dialog.resize(520, 245)
        if not dialog.exec():
            return
        config = dict(w.config, repo=row['repo'])
        if keep.isChecked():
            config.update(profile_source='custom', profile=current)

        def apply():
            if w.backend.load_config() != w.config or row not in w.backend.checkouts(w.config, self.roots)['rows']:
                raise ValueError('Checkout or settings changed. Refresh and scan again.')
            return w.backend.save_config(config)

        def saved(result):
            w.clear_deployment()
            w.audit_tree.clear()
            w.last_light = w.last_file = w.last_result = None
            w.remote_config_saved(result)
        w.start('Switching checkout', apply, saved)
