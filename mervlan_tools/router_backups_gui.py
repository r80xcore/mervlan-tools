"""MAIN router backup management panel on the Backups page."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QListWidget, QListWidgetItem, QMessageBox

from .gui import button, card, label


def _format_size(num_bytes):
    if num_bytes < 1024:
        return f'{num_bytes} B'
    if num_bytes < 1024 * 1024:
        return f'{num_bytes / 1024:.1f} KiB'
    return f'{num_bytes / (1024 * 1024):.2f} MiB'


class RouterBackupsPanel:
    def __init__(self, window, layout):
        self.window = window
        self.remote_entries = []
        self.local_entries = []
        self.local_by_name = {}
        self.local_loaded = False
        self.local_directory = ''

        remote_card = card(
            layout,
            'MAIN router backups (/jffs/addons/mervlan_backups)',
            'Inspect MerVLAN backups on pinned MAIN and pull selected archives (with .meta) to private host storage.',
        )
        remote_row = QHBoxLayout()
        self.check_remote_btn = button('Check MAIN backups', self.refresh_remote)
        self.pull_btn = button('Pull selected to host', self.pull_selected, True)
        remote_row.addWidget(self.check_remote_btn)
        remote_row.addWidget(self.pull_btn)
        remote_row.addStretch()
        remote_card.addLayout(remote_row)
        self.remote_list = QListWidget()
        self.remote_list.setAccessibleName('MAIN router backups')
        self.remote_list.setMinimumHeight(130)
        self.remote_list.currentRowChanged.connect(self.update_state)
        remote_card.addWidget(self.remote_list)
        self.remote_status = label('Click Check MAIN backups to inspect /jffs/addons/mervlan_backups.', 'sub')
        remote_card.addWidget(self.remote_status)

        local_card = card(
            layout,
            'Pulled MAIN backups on host',
            'Private local copies on the Ubuntu host. Push a backup back into /jffs/addons/mervlan_backups '
            '(creating the folder if missing) or delete local copies.',
        )
        local_row = QHBoxLayout()
        self.refresh_local_btn = button('Refresh pulled backups', self.refresh_local)
        self.push_btn = button('Push selected to MAIN…', self.push_selected, True)
        self.delete_btn = button('Delete local copy…', self.delete_selected)
        local_row.addWidget(self.refresh_local_btn)
        local_row.addWidget(self.push_btn)
        local_row.addWidget(self.delete_btn)
        local_row.addStretch()
        local_card.addLayout(local_row)
        self.local_list = QListWidget()
        self.local_list.setAccessibleName('Pulled MAIN backups on host')
        self.local_list.setMinimumHeight(130)
        self.local_list.currentRowChanged.connect(self.update_state)
        local_card.addWidget(self.local_list)
        self.local_status = label('Click Refresh pulled backups to inspect private host storage.', 'sub')
        local_card.addWidget(self.local_status)
        self.update_state()

    def supports(self, operation, method):
        if self.window.remote:
            return self.window.backend.supports(operation)
        return callable(getattr(self.window.backend, method, None))

    def selected_remote(self):
        item = self.remote_list.currentItem()
        if item is None:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def selected_local(self):
        item = self.local_list.currentItem()
        if item is None:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def ensure_local_loaded(self):
        if (not self.local_loaded and self.window.worker is None and not self.window._closing_remote
                and self.supports('router.backups-local', 'list_local_router_backups')):
            self.refresh_local()

    def reset_for_workspace(self):
        self.local_loaded = False
        self.remote_entries = []
        self.local_entries = []
        self.local_by_name = {}
        self.remote_list.clear()
        self.local_list.clear()
        self.remote_status.setText('Click Check MAIN backups to inspect /jffs/addons/mervlan_backups.')
        self.local_status.setText('Click Refresh pulled backups to inspect private host storage.')
        self.update_state()

    def refresh_remote(self):
        if self.window.worker is not None or not self.supports('router.backups-remote', 'list_remote_router_backups'):
            return
        self.remote_status.setText('Checking /jffs/addons/mervlan_backups on MAIN…')
        self.window.start(
            'Checking MAIN backups',
            lambda: self.window.backend.list_remote_router_backups(self.window.config),
            self.remote_loaded,
        )

    def remote_loaded(self, result):
        self.remote_entries = list(result.get('entries', []))
        self.remote_list.clear()
        for entry in self.remote_entries:
            kind_text = f"manual ({entry['tag']})" if entry['kind'] == 'manual' and entry['tag'] else entry['kind']
            meta_text = '.meta' if entry['meta_present'] else 'no .meta'
            local_flag = '  •  pulled locally' if entry['name'] in self.local_by_name else ''
            limit_flag = '' if entry.get('within_limit', True) else '  •  exceeds size limit'
            text = f"{entry['name']}  •  {kind_text}  •  {_format_size(entry['size'])}  •  {meta_text}{local_flag}{limit_flag}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setToolTip(
                f"{entry['name']}\nType: {kind_text}\nTimestamp: {entry['timestamp']}\n"
                f"Size: {entry['size']} bytes\nMetadata: {meta_text}"
            )
            self.remote_list.addItem(item)
        if not result.get('directory_exists', True):
            self.remote_status.setText(
                '/jffs/addons/mervlan_backups does not exist on MAIN yet. '
                'Pushing a pulled backup will create it (mode 0700).'
            )
        elif not self.remote_entries:
            self.remote_status.setText('No MerVLAN backup archives found in /jffs/addons/mervlan_backups on MAIN.')
        else:
            self.remote_status.setText(f"{len(self.remote_entries)} backup(s) found on MAIN.")
        self.window.footer.setText('MAIN backups checked')
        if not self.local_loaded and self.supports('router.backups-local', 'list_local_router_backups'):
            self.window.pending_operation = (
                'Listing pulled MAIN backups',
                lambda: self.window.backend.list_local_router_backups(self.window.config),
                self.local_list_loaded,
            )
        self.update_state()

    def refresh_local(self):
        if self.window.worker is not None or not self.supports('router.backups-local', 'list_local_router_backups'):
            return
        self.local_status.setText('Listing pulled backups on host…')
        self.window.start(
            'Listing pulled MAIN backups',
            lambda: self.window.backend.list_local_router_backups(self.window.config),
            self.local_list_loaded,
        )

    def local_list_loaded(self, result):
        self.local_loaded = True
        self.local_directory = result.get('directory', '')
        self.local_entries = list(result.get('entries', []))
        self.local_by_name = {entry['name']: entry for entry in self.local_entries}
        self.local_list.clear()
        for entry in self.local_entries:
            kind_text = f"manual ({entry['tag']})" if entry['kind'] == 'manual' and entry['tag'] else entry['kind']
            if entry['meta_present']:
                meta_text = '.meta verified' if entry['meta_valid'] else '.meta INVALID'
            else:
                meta_text = 'no .meta'
            text = f"{entry['name']}  •  {kind_text}  •  {_format_size(entry['size'])}  •  {meta_text}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setToolTip(
                f"{entry['name']}\nType: {kind_text}\nTimestamp: {entry['timestamp']}\n"
                f"Created: {entry.get('created', 'unknown')}\nSize: {entry['size']} bytes\n"
                f"SHA-256: {entry['sha256']}\nMD5: {entry['md5']}\nDirectory: {self.local_directory}"
            )
            self.local_list.addItem(item)
        # Update local-presence labels on any already-loaded MAIN entries.
        for row in range(self.remote_list.count()):
            item = self.remote_list.item(row)
            entry = item.data(Qt.ItemDataRole.UserRole)
            if not entry:
                continue
            kind_text = f"manual ({entry['tag']})" if entry['kind'] == 'manual' and entry['tag'] else entry['kind']
            meta_text = '.meta' if entry['meta_present'] else 'no .meta'
            local_flag = '  •  pulled locally' if entry['name'] in self.local_by_name else ''
            limit_flag = '' if entry.get('within_limit', True) else '  •  exceeds size limit'
            item.setText(f"{entry['name']}  •  {kind_text}  •  {_format_size(entry['size'])}  •  {meta_text}{local_flag}{limit_flag}")
        if not self.local_entries:
            self.local_status.setText(f'No pulled MAIN backups stored in {self.local_directory}.')
        else:
            self.local_status.setText(f"{len(self.local_entries)} pulled backup(s) in {self.local_directory}.")
        self.update_state()

    def pull_selected(self):
        entry = self.selected_remote()
        if not entry or self.window.worker is not None:
            return
        if not self.supports('router.backup-pull', 'pull_router_backup'):
            return
        name = entry['name']
        self.remote_status.setText(f'Pulling {name} from MAIN…')
        self.window.start(
            f'Pulling {name}',
            lambda: self.window.backend.pull_router_backup(self.window.config, name),
            self.pull_completed,
        )

    def pull_completed(self, result):
        meta_note = ' (with verified .meta)' if result.get('meta_present') else ' (no .meta)'
        self.remote_status.setText(
            f"Pulled {result['name']}{meta_note} — {_format_size(result['size'])}, SHA-256 {result['sha256'][:12]}…."
        )
        self.window.footer.setText(f"Pulled {result['name']} to host")
        self.window.pending_operation = (
            'Refreshing pulled MAIN backups',
            lambda: self.window.backend.list_local_router_backups(self.window.config),
            self.local_list_loaded,
        )

    def push_selected(self):
        entry = self.selected_local()
        if not entry or self.window.worker is not None:
            return
        if not self.supports('router.backup-push', 'push_router_backup'):
            return
        name = entry['name']
        meta_line = 'Includes verified .meta file.' if entry['meta_present'] else 'No .meta file (legacy backup).'
        message = (
            f"Push this backup to MAIN (/jffs/addons/mervlan_backups/{name})?\n\n"
            f"File: {name}\n"
            f"Size: {_format_size(entry['size'])} ({entry['size']} bytes)\n"
            f"SHA-256: {entry['sha256']}\n"
            f"MD5: {entry['md5']}\n"
            f"{meta_line}\n\n"
            "If /jffs/addons/mervlan_backups does not exist on MAIN, it will be created (mode 0700). "
            "Existing files on MAIN will not be overwritten."
        )
        if QMessageBox.question(
            self.window,
            'Push backup to MAIN?',
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        self.local_status.setText(f'Pushing {name} to MAIN…')
        self.window.start(
            f'Pushing {name} to MAIN',
            lambda: self.window.backend.push_router_backup(self.window.config, name, True),
            self.push_completed,
        )

    def push_completed(self, result):
        created_note = ' Created /jffs/addons/mervlan_backups.' if result.get('directory_created') else ''
        self.local_status.setText(
            f"Pushed {result['name']} to MAIN and verified readback.{created_note} "
            "Refresh the router WebUI backup list or use MerVLAN CLI restore."
        )
        self.window.footer.setText(f"Pushed {result['name']} to MAIN")
        self.window.pending_operation = (
            'Checking MAIN backups',
            lambda: self.window.backend.list_remote_router_backups(self.window.config),
            self.remote_loaded,
        )

    def delete_selected(self):
        entry = self.selected_local()
        if not entry or self.window.worker is not None:
            return
        if not self.supports('router.backup-delete', 'delete_local_router_backup'):
            return
        name = entry['name']
        identity = entry['identity']
        meta_note = ' and its .meta file' if entry['meta_present'] else ''
        message = (
            f"Permanently delete this locally pulled backup{meta_note} from the Ubuntu host?\n\n"
            f"File: {name}\n"
            f"Size: {_format_size(entry['size'])} ({entry['size']} bytes)\n"
            f"SHA-256: {entry['sha256']}\n\n"
            "Backups stored on MAIN are not affected."
        )
        if QMessageBox.question(
            self.window,
            'Delete local pulled backup?',
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        self.local_status.setText(f'Deleting local copy {name}…')
        self.window.start(
            f'Deleting local backup {name}',
            lambda: self.window.backend.delete_local_router_backup(self.window.config, name, identity, True),
            self.delete_completed,
        )

    def delete_completed(self, result):
        self.local_status.setText(f"Deleted local pulled backup {result['name']}.")
        self.window.footer.setText(f"Deleted local backup {result['name']}")
        self.window.pending_operation = (
            'Refreshing pulled MAIN backups',
            lambda: self.window.backend.list_local_router_backups(self.window.config),
            self.local_list_loaded,
        )

    def handle_failure(self, callback, message):
        if callback in (self.remote_loaded, self.pull_completed):
            self.remote_status.setText(message)
        elif callback in (self.local_list_loaded, self.push_completed, self.delete_completed):
            self.local_status.setText(message)

    def update_state(self):
        busy = (self.window.worker is not None or self.window._closing_remote or
                bool(getattr(getattr(self.window,'router_actions_page',None),'action',None)))
        connected = not self.window.remote or self.window.backend.connected()
        can_list_remote = connected and self.supports('router.backups-remote', 'list_remote_router_backups')
        can_list_local = connected and self.supports('router.backups-local', 'list_local_router_backups')
        can_pull = connected and self.supports('router.backup-pull', 'pull_router_backup')
        can_push = connected and self.supports('router.backup-push', 'push_router_backup')
        can_delete = connected and self.supports('router.backup-delete', 'delete_local_router_backup')

        self.check_remote_btn.setEnabled(not busy and can_list_remote)
        self.refresh_local_btn.setEnabled(not busy and can_list_local)

        remote_item = self.selected_remote()
        already_local = bool(remote_item and remote_item['name'] in self.local_by_name)
        within_limit = bool(remote_item and remote_item.get('within_limit', True))
        self.pull_btn.setEnabled(not busy and can_pull and remote_item is not None and within_limit and not already_local)
        if self.window.remote and not can_pull:
            self.pull_btn.setToolTip("Enable 'Allow MAIN router backup pull, push, and local deletion' in connection settings.")
        elif already_local:
            self.pull_btn.setToolTip('This backup is already pulled locally; delete the local copy first to re-pull.')
        elif remote_item and not within_limit:
            self.pull_btn.setToolTip('This backup exceeds the bounded transfer size limit.')
        else:
            self.pull_btn.setToolTip('Pull the selected MAIN backup (and .meta if present) to private host storage.')

        local_item = self.selected_local()
        meta_ok = bool(local_item and local_item.get('meta_valid') is not False)
        self.push_btn.setEnabled(not busy and can_push and local_item is not None and meta_ok)
        if self.window.remote and not can_push:
            self.push_btn.setToolTip("Enable 'Allow MAIN router backup pull, push, and local deletion' in connection settings.")
        elif local_item and not meta_ok:
            self.push_btn.setToolTip('Cannot push: local .meta file does not match the archive MD5.')
        else:
            self.push_btn.setToolTip('Push the selected backup back to /jffs/addons/mervlan_backups on MAIN.')

        self.delete_btn.setEnabled(not busy and can_delete and local_item is not None)
        if self.window.remote and not can_delete:
            self.delete_btn.setToolTip("Enable 'Allow MAIN router backup pull, push, and local deletion' in connection settings.")
        else:
            self.delete_btn.setToolTip('Permanently delete the selected locally pulled backup on the Ubuntu host.')
