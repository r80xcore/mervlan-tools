import hashlib
import sys
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import test_checkout_picker as fixture
from test_remote_gui_adapter import fixture_session
from mervlan_tools import core, debug_records, suite_runner
from mervlan_tools.backend import LocalBackend
from mervlan_tools.remote_gui_adapter import RemoteGuiBackend


class FullLogs(unittest.TestCase):
    setUp = fixture.CheckoutTests.setUp

    def execute(self,backend,nolog=False):
        runner = self.one / suite_runner.RUNNER
        runner.write_text('# --queue-shell-case --q= --check-metadata\n'
                          'printf "begin\\n"\nhead -c 550000 /dev/zero\nprintf "end\\n"\n'
                          'printf "full runner file" > "$MERVLAN_TEST_LOG"\nexit 1\n')
        catalog = backend.test_catalog(self.config)
        review = dict(repo=str(self.one),head=catalog['checkout']['head'],suite=catalog['suite'],
                      options=dict(mode='all',workers=1,nolog=nolog,groups=[],plain=True))
        result = backend.run_suite(self.config,review,True)
        self.assertEqual(result['status'],'Failed')
        self.assertIn('[Last 256 KiB]',result['output'])
        return dict(stages=[dict(kind='suite',result=result)],captures=[])

    def verify(self,backend,record):
        target = self.base/'package.zip'
        self.assertTrue(debug_records.has_logs(record))
        debug_records.bundle(backend,self.config,record,target,{})
        with ZipFile(target) as z:
            self.assertEqual(z.read('logs/1-console.log'),b'begin\n'+bytes(550000)+b'end\n')
            self.assertEqual(z.read('logs/1-runner.log'),b'full runner file')
            for line in z.read('SHA256SUMS').decode().splitlines():
                digest,name=line.split('  ')
                self.assertEqual(digest,hashlib.sha256(z.read(name)).hexdigest())

    def test_native_snapshot(self):
        backend=LocalBackend()
        with patch('mervlan_tools.suite_logs.LIMIT',270000):
            record=self.execute(backend)
            self.assertFalse(debug_records.has_logs(self.execute(backend,nolog=True)))
            self.verify(backend,record)
        part=record['stages'][0]['result']['logs']['console'][0]
        path=core.default_data()/'test-runs'/part['id']
        self.assertEqual(path.stat().st_mode & 0o777,0o600)
        path.write_text('other')
        dest=self.base/'tamper.zip'
        with self.assertRaises(core.Refusal):
            debug_records.bundle(backend,self.config,record,dest,{})
        self.assertFalse(dest.exists())

    def test_pipe_private_transfer(self):
        profile=dict(fixture_session()[0].profile,allow_tests=True,allow_artifact_download=True)
        argv=[sys.executable,'-m','mervlan_tools','remote-session','--allow-tests','--allow-artifact-download']
        with patch('mervlan_tools.remote_client.ssh_argv',return_value=argv):
            adapter=RemoteGuiBackend.connect(profile,root=self.base/'client')
        self.addCleanup(adapter.close)
        self.verify(adapter,self.execute(adapter))
