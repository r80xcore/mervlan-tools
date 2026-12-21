import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from mervlan_tools import core
from mervlan_tools.backend import LocalBackend
from mervlan_tools.remote_session import Session


class CheckoutTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        env = patch.dict(os.environ, MERVLAN_TOOLS_CONFIG=str(self.base/'config/config.json'),
                         QT_QPA_PLATFORM='offscreen', XDG_DATA_HOME=str(self.base/'data'))
        env.start()
        self.addCleanup(env.stop)
        for key in ('MERVLAN_PROJECT_ROOT', 'MERVLAN_SSH_PROFILE'):
            os.environ.pop(key, None)
        self.one = self.base/'first'/'source'
        self.two = self.base/'second'/'other worktree'
        self.roots = [str(x.parent) for x in (self.one, self.two)]
        for name in ('install.sh', 'www/index.html', 'functions/foo.sh', 'dev-tools/tests/local/run_all.sh'):
            file = self.one/name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.touch()
        def git(*args):
            subprocess.run(['git', '-C', self.one, *args], check=True)
        git('init', '-q', '-b', 'example')
        git('add', '.')
        git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
        git('worktree', 'add', '-q', '--detach', self.two)
        (self.one/core.PROFILE_REL).write_text('private fixture')
        (self.one.parent/'alias').symlink_to(self.two)
        self.config = core.save_config({'repo': str(self.one)})

    def test_protocol(self):
        for allowed in (False, True):
            req = [('hello', dict(protocol=1)), ('workspace.discover', dict(roots=self.roots)),
                   ('session.close', {})]
            frames = ''.join(json.dumps(dict(id=i, op=op, params=params))+'\n'
                             for i, (op, params) in enumerate(req, 1))
            output = io.BytesIO()
            Session(LocalBackend(), io.BytesIO(frames.encode()), output, allow_config_write=allowed).run()
            hello, result, *_ = map(json.loads, output.getvalue().splitlines())
            self.assertEqual('workspace.discover' in hello['result']['operations'], allowed)
            self.assertNotIn(b'private fixture', output.getvalue())
            if allowed:
                rows = result['result']['rows']
                self.assertEqual([r['branch'] for r in rows], ['example', '(detached)'])
                self.assertTrue(all(r['local'] and not r['router'] for r in rows))
            else:
                self.assertNotIn('result', result)
        self.assertEqual(self.config, core.load_config())

    def test_companion_switch_over_pipes(self):
        import sys
        from test_remote_gui_adapter import fixture_session
        from mervlan_tools.remote_gui_adapter import RemoteGuiBackend
        profile = dict(fixture_session()[0].profile, allow_config_write=True)
        argv = [sys.executable, '-m', 'mervlan_tools', 'remote-session', '--allow-config-write']
        with patch('mervlan_tools.remote_client.ssh_argv', return_value=argv):
            adapter = RemoteGuiBackend.connect(profile, root=self.base/'client')
            try:
                self.assertTrue(adapter.supports('workspace.discover'))
                result = adapter.checkouts(self.config, self.roots)
                self.assertEqual(len(result['rows']), 2)
                adapter.save_config(dict(self.config, repo=result['rows'][1]['repo']))
                self.assertEqual(adapter.workspace({})['context']['repo'], str(self.two))
            finally:
                adapter.close()

    def test_invalid_folders(self):
        backend = LocalBackend()
        for roots in ([], ['/'], ['relative'], ['/tmp/../home'], ['/tmp']*13, 'invalid'):
            with self.assertRaises(core.Refusal):
                backend.checkouts(self.config, roots)
        self.assertTrue(backend.checkouts(self.config, [str(self.base/'missing')])['warnings'])

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt unavailable')
    def test_switch(self):
        from PySide6.QtWidgets import QApplication, QDialog
        from mervlan_tools.gui import Window, STYLE
        app = QApplication.instance() or QApplication([])
        app.setStyleSheet(STYLE)
        window = Window()
        window.show()
        def wait():
            deadline = time.monotonic()+10
            while window.worker and time.monotonic()<deadline:
                app.processEvents()
                time.sleep(.01)
            self.assertIsNone(window.worker)
        try:
            wait()
            picker = window.picker
            self.assertEqual(picker.roots, [])
            self.assertIn('Folders', picker.note.text())
            picker.scan(roots=self.roots[:1])
            wait()
            self.assertEqual(len(picker.rows), 1)
            picker.scan(roots=self.roots)
            wait()
            picker.search.setText('detached')
            self.assertTrue(picker.tree.topLevelItem(0).isHidden())
            picker.tree.setCurrentItem(picker.tree.topLevelItem(1))
            picker.toggle()
            self.assertEqual(picker.favorites, [str(self.two)])
            with patch.object(QDialog, 'exec', return_value=0):
                picker.switch()
            self.assertEqual(core.load_config(), self.config)
            with patch.object(QDialog, 'exec', return_value=1):
                picker.switch()
            wait()
            self.assertEqual(window.current_context['repo'], str(self.two))
            self.assertEqual(core.load_config()['profile'], str(self.one/core.PROFILE_REL))
            self.assertFalse(picker.open.isEnabled())
        finally:
            window.close()
            app.processEvents()
        from mervlan_tools.desktop import LocalDesktop
        settings = LocalDesktop().preferences()
        self.assertEqual(settings.value('checkoutRoots', type=list), self.roots)
        self.assertEqual(settings.value('checkoutFavorites', type=list), [str(self.two)])
