import importlib.util
import io
import os
import sys
import tarfile
import unittest
from unittest.mock import patch, Mock

from mervlan_tools import core, diagnostics, deployment, release_docs
from mervlan_tools.backend import LocalBackend
from mervlan_tools.remote_gui_adapter import RemoteGuiBackend
import test_checkout_picker as fixture
from test_remote_gui_adapter import fixture_session


class WorkflowTests(unittest.TestCase):
    setUp = fixture.CheckoutTests.setUp

    def adapter(self, allow):
        profile = dict(fixture_session()[0].profile, allow_tests=allow, allow_artifact_download=True)
        argv = [sys.executable, '-m', 'mervlan_tools', 'remote-session', '--allow-artifact-download']
        if allow:
            argv.append('--allow-tests')
        with patch('mervlan_tools.remote_client.ssh_argv', return_value=argv):
            adapter = RemoteGuiBackend.connect(profile, root=self.base/'client')
        self.addCleanup(adapter.close)
        return adapter

    def test_remote_focused(self):
        folder = self.one/'dev-tools/tests/local'
        (folder/'a_test.sh').write_text('echo fixture\nexit 3\n')
        (folder/'alias_test.sh').symlink_to(folder/'a_test.sh')
        (folder/'run_all.sh').write_text('test "$1" = --queue-shell-case && sh dev-tools/tests/local/"$2"')
        for allowed in (False, True):
            remote = self.adapter(allowed)
            cat = remote.test_catalog({})
            self.assertEqual(len(cat['rows']), 1)
            review = dict(repo=str(self.one),head=cat['checkout']['head'],target=None,row=cat['rows'][0])
            self.assertEqual(remote.supports('tests.run'), allowed)
            if allowed:
                result = remote.run_test({},review,True)
                self.assertEqual((result['code'],result['output']),(3,'fixture\n'))
                (folder/'a_test.sh').write_text('exit 0')
                with self.assertRaises(core.Refusal):
                    LocalBackend().run_test(self.config,review,True)
            else:
                with self.assertRaises(core.Refusal):
                    remote.run_test({},review,True)

    def test_private_evidence(self):
        root = diagnostics.evidence_directory(self.config, self.one, create=True)/'capture-abcd1234'
        root.mkdir(mode=0o700)
        deployment.write_new(root/'summary.json', b'{"status":"partial"}')
        logs = root/'MAIN'/'MAIN'/'logs'
        logs.mkdir(parents=True)
        for directory in (logs, logs.parent, logs.parent.parent):
            directory.chmod(0o700)
        deployment.write_new(logs/'example.log', b'hello')
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive,mode='w') as stream:
            entry = tarfile.TarInfo('node/cli.log')
            entry.size = 3
            stream.addfile(entry,io.BytesIO(b'foo'))
        deployment.write_new(logs/'workers.tar',archive.getvalue())
        local = LocalBackend().read_evidence(self.config,root.name)
        self.assertEqual(local['MAIN/MAIN/logs/workers.tar/node/cli.log'],b'foo')
        self.assertEqual(local,self.adapter(False).read_evidence({},root.name))

    def test_release(self):
        lines = ['BRANCH=main', '<details>', '<summary>Switch to <code>dev</code> branch</summary>',
                 '```sh','BRANCH=dev',release_docs.INSTALL_COMMAND,'```','</details>']
        text = '\n'.join(lines).encode()
        out, found, changes = release_docs.rewrite('README.md',text,'test/v15')
        self.assertEqual(found,{'dev'})
        self.assertEqual(len(changes),2)
        self.assertIn(b'BRANCH=main',out)
        self.assertIn(b'BRANCH=test/v15',out)
        with self.assertRaises(core.Refusal):
            release_docs.rewrite('README.md', text.replace(b'BRANCH=dev',b'BRANCH=other'),'test/v15')

    def test_router_script(self):
        import re
        from mervlan_tools.focused_tests import router_test
        device = dict(role='MAIN',host='fake',port=22,fingerprint='abc')
        router = Mock(target=device)
        def request(script, **kwargs):
            root = re.search('mkdir (/tmp/mervlan_tmp/selftest.tools-[a-f0-9]+)',script)[1]
            self.assertIn('sha256sum',script)
            self.assertIn('shell-syntax',script)
            return f'selftest: passes=1 failures=0 root={root}\n\nTOOLS_EXIT=0\n'.encode()
        router._request.side_effect = request
        row = dict(name='shell-syntax',sha='a'*64)
        with patch('mervlan_tools.router_actions._pinned',return_value=router):
            self.assertEqual(router_test(Mock(),{},row,device)['status'],'Passed')
            with self.assertRaises(core.Refusal):
                router_test(Mock(),{},dict(row,name='all'),device)
            with self.assertRaises(core.Refusal):
                router_test(Mock(),{},row,dict(device,host='changed'))

    @unittest.skipUnless(importlib.util.find_spec('PySide6'),'Qt unavailable')
    def test_action_and_tabs(self):
        from PySide6.QtWidgets import QApplication,QWidget,QVBoxLayout
        from mervlan_tools.router_actions_gui import RouterActionsPage
        from mervlan_tools.evidence_gui import EvidenceTab, category
        app = QApplication.instance() or QApplication([])
        win = QWidget()
        win.remote = win._closing_remote = False
        win.worker = None
        win.backend = Mock()
        win.config = {}
        win.draft_settings = lambda: {}
        win.footer = Mock()
        win.load_router_targets = Mock()
        page = RouterActionsPage(win,QVBoxLayout(win))
        page.set_targets({'MAIN':dict(role='MAIN',fingerprint='abc')})
        win.show()
        app.processEvents()
        try:
            page.action_started(dict(status='submitted',action='rebuild-mac',token='test'))
            for status in ('running','complete'):
                win.pending_operation = None
                page.action_checked(dict(status=status,action='rebuild-mac',token='test'))
                _, fn, callback = win.pending_operation
                win.backend.read_router_log.return_value=dict(status='ok',text=status)
                callback(fn())
                self.assertEqual(page.log_text.toPlainText(),status)
            self.assertIsNone(page.action)
            self.assertEqual(category('MAIN/MAIN/network/routes.txt'),'Network')
            tab = EvidenceTab({'log':b'abc'*65536},['log'])
            tab.next.click()
            self.assertEqual(tab.page,1)
            tab.query.setText('abc')
            tab.find()
            self.assertEqual(tab.body.textCursor().selectedText(),'abc')
        finally:
            page.timer.stop()
            win.close()
