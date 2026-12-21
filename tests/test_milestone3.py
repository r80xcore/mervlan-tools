"""Release preparation gates. No SSH, real startup entries or production writes."""

import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
import zipfile

from mervlan_tools import core, release_docs, ubuntu_desktop
from mervlan_tools.backend import LocalBackend
from mervlan_tools.remote_session import Session
from test_remote_session import HELLO, frames, request

ARCHIVE = 'https://codeload.github.com/r80xcore/mervlan/tar.gz/refs/heads/dev'
INSTALL = '''```sh
(
BRANCH=dev
BASE=/jffs/addons/mervlan

/usr/sbin/curl -fsL --retry 3 --connect-timeout 15 \\
    "https://raw.githubusercontent.com/r80xcore/mervlan/refs/heads/$BRANCH/install.sh" \\
    -o "$BASE/install.sh"
)
```
'''
UPDATE = '''```sh
(
BRANCH=dev
/bin/sh /jffs/addons/mervlan/functions/update_mervlan.sh \\
    update "$BRANCH"
)
```
'''
REPAIR = '''```sh
(
BRANCH=dev
        curl -fsSL --proto '=https' --proto-redir '=https' \\
            -o - "https://raw.githubusercontent.com/r80xcore/mervlan/$BRANCH/functions/update_mervlan_repair.sh"
)
```
'''
TARBALLS = rf'''
   ```powershell
   Invoke-WebRequest -Uri "{ARCHIVE}" -OutFile "$HOME\Downloads\mervlan-local.tar.gz"
   ```

   ```sh
   curl -fL --retry 3 "{ARCHIVE}" -o "$HOME/Downloads/mervlan-local.tar.gz"
   ```
'''
README = '''# MerVLAN
<h2 id="install">Install <sub><sup><a href="#index">. . . [back to index]</a></sup></sub></h2>
Stable guide: https://github.com/r80xcore/mervlan/tree/main
''' + INSTALL + '''
For directed pre-release testing, change `BRANCH=dev` in the installation command to the requested branch name. Select **Custom branch (advanced)** in the installer and enter the same branch name when prompted. Custom branches must contain a compatible MerVLAN installer and support files.

### Historical installer
''' + INSTALL
HELP = '''# Help
#### Install
''' + INSTALL + '''
#### Install from a Local Tarball
deliberately want an offline installation. Download the `dev` branch archive
''' + TARBALLS + '''
#### Update
The examples explicitly select `dev` for v0.53.29-dev. The updater defaults to `main` when no source is supplied. For directed testing, set `BRANCH` to the supplied compatible source.

##### Ordinary Update (Repair OFF)
''' + UPDATE + '''
##### Integrated Repair + Update
''' + UPDATE + '''
##### Source selectors and short commands
| `BRANCH=refs/heads/dev` | Explicit development branch example |
| `BRANCH=refs/tags/vX.Y.Z` | Historical tag example |

##### Update from a Local Tarball
Download the `dev` branch archive for v0.53.29-dev. For a directed test,
''' + TARBALLS + '''
##### Standalone Repair
''' + REPAIR + '''
##### Emergency Repair followed by ordinary Update
''' + REPAIR + '''
##### Historical combined Update transactions (development builds only)
''' + REPAIR


class ReleaseFixture(unittest.TestCase):
    def setUp(self):
        disposable = tempfile.TemporaryDirectory()
        self.addCleanup(disposable.cleanup)
        self.temp = Path(disposable.name)
        self.root = self.temp / 'source'
        self.root.mkdir()
        (self.root / 'docs').mkdir()
        (self.root / 'functions').mkdir()
        (self.root / 'www').mkdir()
        (self.root / 'install.sh').touch()
        (self.root / 'www/index.html').touch()
        (self.root / 'README.md').write_bytes(README.replace('\n', '\r\n').encode())
        (self.root / 'docs/HELP.md').write_text(HELP)
        self.git('init', '-q')
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'fixture')
        self.config = {**core.DEFAULTS, 'repo': str(self.root), 'data': str(self.temp / 'custom data')}
        self.settings = self.temp / 'config' / 'config.json'
        self.env = {**os.environ, 'MERVLAN_TOOLS_CONFIG': str(self.settings),
                    'XDG_DATA_HOME': str(self.temp / 'default-data'), 'MERVLAN_PROJECT_ROOT': '',
                    'MERVLAN_SSH_PROFILE': '', 'MERVLAN_TOOLS_PYTHON': sys.executable}
        with patch.dict(os.environ, self.env):
            core.save_config(self.config)

    def git(self, *args, **kwargs):
        return subprocess.run(['git', '-C', self.root, *args], check=True, capture_output=True, **kwargs).stdout

    def cli(self, *args, **kwargs):
        return subprocess.run([core.TOOLS / 'tools.sh', *args], cwd=self.temp, env=self.env,
                              text=True, capture_output=True, timeout=15, **kwargs)


class ReleaseDocsTests(ReleaseFixture):
    def test_patch_replays_and_fixture_apply_is_idempotent(self):
        before, _ = release_docs.prepare(self.root, 'test/rc3')
        self.assertEqual(before['diff'].count('@@ -'), 14)
        self.git('apply', '--check', '--unidiff-zero', input=before['diff'].encode())
        result = release_docs.apply_fixture(self.config, self.root, 'test/rc3', before['id'])
        output = Path(result['fixture'])
        self.assertEqual(result['status'], 'fixture-created')
        self.assertEqual(output.parent.parent, Path(self.config['data']))
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        self.assertEqual(self.git('status', '--porcelain'), b'')
        repeated = release_docs.apply_fixture(self.config, self.root, 'test/rc3', before['id'])
        self.assertEqual(repeated['status'], 'fixture-exists')
        self.assertEqual(result['fixture_sha256'], repeated['fixture_sha256'])
        self.git('apply', '--unidiff-zero', input=before['diff'].encode())
        with zipfile.ZipFile(output) as fixture:
            self.assertEqual(fixture.namelist(), ['README.md', 'docs/HELP.md'])
            for name in fixture.namelist():
                self.assertEqual((self.root / name).read_bytes(), fixture.read(name))
            readme = fixture.read('README.md').decode().replace('\r\n', '\n')
            help_text = fixture.read('docs/HELP.md').decode()
        self.assertEqual(readme.partition('### Historical installer')[2], README.partition('### Historical installer')[2])
        self.assertEqual(help_text.partition('##### Historical combined')[2], HELP.partition('##### Historical combined')[2])
        self.assertIn('https://github.com/r80xcore/mervlan/tree/main', readme)
        self.assertIn('| `BRANCH=refs/heads/dev` | Explicit development branch example |', help_text)
        self.assertEqual(help_text.count('refs/heads/test/rc3'), 4)
        after, _ = release_docs.prepare(self.root, 'test/rc3')
        self.assertEqual(after['status'], 'unchanged')
        self.assertEqual(after['diff'], '')
        self.assertEqual(release_docs.apply_fixture(self.config, self.root, 'test/rc3', after['id'])['status'], 'unchanged')

    def test_stale_review_refuses_even_while_checkout_already_dirty(self):
        doc = self.root / 'docs/HELP.md'
        doc.write_text(HELP + '\nfirst edit\n')
        review, _ = release_docs.prepare(self.root, 'test/rc3')
        self.assertTrue(review['checkout']['dirty'])
        doc.write_text(HELP + '\nsecond edit\n')
        with self.assertRaisesRegex(core.Refusal, 'review changed'):
            release_docs.apply_fixture(self.config, self.root, 'test/rc3', review['id'])
        self.assertFalse(Path(self.config['data']).exists())

    def test_missing_ambiguous_mixed_and_unsafe_sources_refuse(self):
        doc = self.root / 'docs/HELP.md'
        for content in (
            HELP.replace('##### Standalone Repair', '##### Different heading'),
            HELP.replace('#### Install\n', '#### Install\n' + INSTALL),
            HELP.replace('BRANCH=dev', 'BRANCH=test/other', 1),
            HELP + '\n##### Standalone Repair\n',
            HELP.replace('/refs/heads/$BRANCH/install.sh', '/refs/heads/dev/install.sh'),
        ):
            with self.subTest(content=content[:34]):
                doc.write_text(content)
                with self.assertRaises(core.Refusal):
                    release_docs.prepare(self.root, 'test/rc3')
        doc.unlink()
        doc.symlink_to(self.root / 'README.md')
        with self.assertRaises(core.Refusal):
            release_docs.prepare(self.root, 'test/rc3')

    def test_branch_validation_and_containment(self):
        for branch in ('', '-x', 'refs/tags/x', 'bad..branch', 'bad//branch', 'bad.lock/a',
                       'x/.dot', 'bad branch', 'x/', 'release`cmd`', '$BRANCH', '2' * 40, 'b' * 41):
            with self.subTest(branch=branch), self.assertRaises(core.Refusal):
                release_docs.validate_branch(branch)
        review, _ = release_docs.prepare(self.root, 'test/rc3')
        for data in (self.root / 'private-data', core.TOOLS / 'private-data'):
            with self.assertRaisesRegex(core.Refusal, 'outside source'):
                release_docs.apply_fixture({**self.config, 'data': str(data)}, self.root, 'test/rc3', review['id'])
            self.assertFalse(data.exists())

    def test_no_overwrite_on_conflicting_fixture(self):
        review, _ = release_docs.prepare(self.root, 'test/rc3')
        folder = release_docs.fixture_directory(self.config, self.root)
        filename = folder / (review['id'] + '.zip')
        filename.write_bytes(b'other contents')
        filename.chmod(0o600)
        with self.assertRaisesRegex(core.Refusal, 'preserved'):
            release_docs.apply_fixture(self.config, self.root, 'test/rc3', review['id'])
        self.assertEqual(filename.read_bytes(), b'other contents')
        self.assertEqual(list(folder.iterdir()), [filename])

    def test_system_cli_from_other_directory_default_data_and_invalid_config(self):
        self.config['data'] = ''
        self.settings.write_text(json.dumps(self.config))
        self.env['MERVLAN_TOOLS_PYTHON'] = '/usr/bin/python3'
        preview = self.cli('docs', 'preview', '--branch', 'test/rc3')
        self.assertEqual(preview.returncode, 0, preview.stderr)
        review = json.loads(preview.stdout)
        self.assertEqual(review['schema'], 1)
        self.assertEqual(self.cli('docs', 'apply-fixture', '--branch', 'test/rc3').returncode, 2)
        result = self.cli('docs', 'apply-fixture', '--branch', 'test/rc3', '--reviewed', review['id'])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(Path(json.loads(result.stdout)['fixture']).is_relative_to(self.env['XDG_DATA_HOME']))
        self.settings.write_text('invalid json')
        self.assertEqual(self.cli('docs', 'preview', '--branch', 'test/rc3').returncode, 3)

    def test_stdio_preview_matches_native_and_refuses_writes_and_path_parameters(self):
        sink = io.BytesIO()
        source = io.BytesIO(frames(HELLO, request(2, 'docs.preview', branch='test/rc3'),
                                  request(3, 'docs.preview', branch='test/rc3', repo='/other'),
                                  request(4, 'docs.apply-fixture', branch='test/rc3')))
        with patch.dict(os.environ, self.env):
            backend = LocalBackend()
            session = Session(backend, source, sink, allow_deployment_write=True)
            self.assertEqual(session.run(), 0)
            messages = [json.loads(line) for line in sink.getvalue().splitlines()]
            self.assertIn('docs.preview', messages[0]['result']['operations'])
            self.assertEqual(messages[1]['result'], backend.preview_docs(self.config, 'test/rc3'))
            self.assertEqual([msg['code'] for msg in messages[2:]], ['refused', 'refused'])
            self.assertFalse(Path(self.config['data']).exists())

    def test_companion_cli_emits_review_and_respects_optional_capability(self):
        from mervlan_tools.cli import main
        review, _ = release_docs.prepare(self.root, 'test/rc3')
        session = Mock()
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(return_value=False)
        session.profile = {'name': 'fixture', 'user': 'tester', 'host': 'example.invalid', 'port': 22}
        session.state = 'connected'
        session.capabilities = {'operations': ['docs.preview']}
        session._request.return_value = review
        command = ['remote', 'docs', 'preview', 'fixture', '--branch', 'test/rc3']
        with (patch('mervlan_tools.remote_cli.ConnectionStore'),
              patch('mervlan_tools.remote_cli.RemoteBackend', return_value=session),
              patch('sys.stdout', new=io.StringIO()) as output,
              patch('sys.stderr', new=io.StringIO()) as errors):
            self.assertEqual(main(command), 0)
            self.assertEqual(json.loads(output.getvalue()), {'schema': 1, **review})
            session._request.assert_called_once_with('docs.preview', {'branch': 'test/rc3'})
            session._request.reset_mock()
            session.capabilities['operations'] = []
            self.assertEqual(main(command), 3)
            self.assertIn('unavailable', errors.getvalue())
            session._request.assert_not_called()

    def test_interactive_menu_accepts_review_and_cancel(self):
        from mervlan_tools.cli import interactive
        with (patch.dict(os.environ, self.env), patch('sys.stdin.isatty', return_value=True),
              patch('builtins.input', side_effect=['14', 'test/rc3', 'n', 'q']),
              patch('sys.stdout', new=io.StringIO()) as output):
            self.assertEqual(interactive(), 0)
            self.assertIn('test/rc3', json.loads(output.getvalue().split('Q  Quit\n', 1)[1]
                                                .split('\nMerVLAN Tools', 1)[0])['diff'])
        self.assertFalse(Path(self.config['data']).exists())


class UbuntuDesktopTests(unittest.TestCase):
    def test_explicit_shortcut_and_autostart_are_separate_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            env = {'XDG_DATA_HOME': str(root / 'data'), 'XDG_CONFIG_HOME': str(root / 'config')}
            with patch.dict(os.environ, env):
                with self.assertRaises(core.Refusal):
                    ubuntu_desktop.create_entry('autostart', False)
                self.assertEqual(list(root.iterdir()), [])
                shortcut = Path(ubuntu_desktop.create_entry('shortcut', True)['path'])
                self.assertFalse((root / 'config').exists())
                launch = Path(ubuntu_desktop.create_entry('autostart', True)['path'])
                self.assertEqual(shortcut.read_bytes(), launch.read_bytes())
                with self.assertRaises(core.Refusal):
                    ubuntu_desktop.create_entry('autostart', True)
                self.assertIn('mervlan.png', launch.read_text())
                if shutil.which('desktop-file-validate'):
                    subprocess.run(['desktop-file-validate', launch], check=True)

    @unittest.skipUnless(shutil.which('gio'), 'desktop entry launch requires gio')
    def test_desktop_entry_launches_an_executable_from_a_path_with_spaces(self):
        with tempfile.TemporaryDirectory(prefix='mervlan desktop ') as temp:
            root = Path(temp)
            marker = root / 'started'
            launcher = root / 'launch-gui.sh'
            launcher.write_text('#!/bin/sh\n' + 'touch "$(dirname "$0")/started"\n')
            launcher.chmod(0o755)
            icon = root / 'mervlan_tools/assets/mervlan.png'
            icon.parent.mkdir(parents=True)
            shutil.copyfile(core.TOOLS / 'mervlan_tools/assets/mervlan.png', icon)
            with patch.object(core, 'TOOLS', root), patch.dict(os.environ, {'XDG_DATA_HOME': temp}):
                entry = ubuntu_desktop.create_entry('shortcut', True)
            subprocess.run(['gio', 'launch', entry['path']], cwd='/tmp', check=True, timeout=10)
            deadline = time.monotonic() + 5
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(marker.exists())


def wait_for_worker(test, app, window):
    deadline = time.monotonic() + 10
    while window.worker and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)
    test.assertIsNone(window.worker)


@unittest.skipUnless(importlib.util.find_spec('PySide6'), 'optional PySide6 unavailable')
class ReleaseGuiTests(ReleaseFixture):
    def test_native_gui_reviews_real_dialog_then_publishes_fixture(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QPlainTextEdit, QPushButton
        from mervlan_tools.gui import Window

        app = QApplication.instance() or QApplication([])
        with patch.dict(os.environ, self.env):
            window = Window()
            seen = []
            timer = QTimer()
            timer.setInterval(10)

            def handle_dialog():
                dialog = app.activeModalWidget()
                if dialog is None:
                    return
                seen.append(dialog.windowTitle())
                if dialog.windowTitle() == 'Review documentation references':
                    seen.append(dialog.findChild(QPlainTextEdit).toPlainText())
                    next(button for button in dialog.findChildren(QPushButton)
                         if button.text() == 'Create private fixture ZIP').click()
                else:
                    dialog.close()

            timer.timeout.connect(handle_dialog)
            try:
                wait_for_worker(self, app, window)
                window.nav.setCurrentRow(6)
                window.docs_branch.setText('test/rc3')
                self.assertTrue(window.docs_preview.isEnabled())
                timer.start()
                window.docs_preview.click()
                self.assertFalse(window.docs_preview.isEnabled())
                wait_for_worker(self, app, window)
                self.assertEqual(seen[0], 'Review documentation references')
                self.assertIn('+BRANCH=test/rc3', seen[1])
                self.assertEqual(seen[2:], ['Documentation fixture ready'])
                self.assertIn('Documentation fixture ready', window.footer.text())
                self.assertEqual(len(list(Path(self.config['data']).glob('documentation-fixtures/*.zip'))), 1)
            finally:
                timer.stop()
                if window.worker:
                    window.worker.wait()
                    app.processEvents()
                window.close()
                app.processEvents()


@unittest.skipUnless(importlib.util.find_spec('PySide6'), 'optional PySide6 unavailable')
class ReleaseGuiClientTests(unittest.TestCase):
    def test_companion_gui_gates_old_server_and_closes_read_only_preview(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtCore import QSettings, QTimer
        from PySide6.QtWidgets import QApplication, QPlainTextEdit, QPushButton
        from mervlan_tools.gui import Window
        from mervlan_tools.remote_gui_adapter import RemoteGuiBackend

        app = QApplication.instance() or QApplication([])
        result = {'status': 'preview', 'diff': 'diff fixture', 'source_branch': 'dev',
                  'branch': 'test/rc3', 'id': 'a' * 64,
                  'checkout': {'repo': '/source', 'branch': 'dev', 'head': 'b' * 40}}
        with tempfile.TemporaryDirectory() as temp:
            for operations in ([], ['docs.preview']):
                with self.subTest(operations=operations):
                    session = Mock()
                    session.state = 'connected'
                    session.profile = {'name': 'fixture', 'user': 'tester', 'host': 'example.invalid', 'port': 22}
                    session.capabilities = {'operations': operations}
                    session.list_audits.return_value = {'entries': [], 'locations': [], 'warnings': [], 'bytes': 0}
                    session._request.return_value = result
                    settings = {'configuration': core.DEFAULTS.copy(), 'config_path': '/config/config.json',
                                'default_data': '/data'}
                    context = {'repo_status': 'ready', 'repo': '/source', 'head': 'b' * 40, 'branch': 'dev',
                               'profile_status': 'unconfigured', 'data_path': '/data', 'config_path': '/config',
                               'environment': {'python': 'fixture', 'platform': 'Ubuntu',
                                               'pyside6_available': True, 'commands': {}}}
                    workspace = {'context': context, 'profile_available': False, 'overrides_active': False,
                                 'archive_destination': '/data/archives'}
                    desktop = Mock()
                    desktop.preferences.return_value = QSettings(str(Path(temp) / 'settings.ini'), QSettings.Format.IniFormat)
                    window = Window(backend=RemoteGuiBackend(session, settings, workspace), desktop=desktop)
                    observed = []
                    timer = QTimer()
                    timer.setInterval(10)

                    def close_preview():
                        dialog = app.activeModalWidget()
                        if dialog is None:
                            return
                        observed.append((dialog.windowTitle(), [b.text() for b in dialog.findChildren(QPushButton)],
                                         dialog.findChild(QPlainTextEdit).toPlainText()))
                        dialog.close()

                    timer.timeout.connect(close_preview)
                    try:
                        wait_for_worker(self, app, window)
                        window.docs_branch.setText('test/rc3')
                        self.assertEqual(window.docs_preview.isEnabled(), bool(operations))
                        if operations:
                            timer.start()
                            window.docs_preview.click()
                            wait_for_worker(self, app, window)
                            session._request.assert_called_once_with('docs.preview', {'branch': 'test/rc3'})
                            self.assertEqual(observed, [('Review documentation references', ['Copy diff', 'Save patch…', 'Close'], 'diff fixture')])
                            self.assertEqual(window.footer.text(), 'Documentation preview ready')
                        else:
                            session._request.assert_not_called()
                    finally:
                        timer.stop()
                        if window.worker:
                            window.worker.wait()
                            app.processEvents()
                        window.close()
                        wait_for_worker(self, app, window)
                        app.processEvents()
