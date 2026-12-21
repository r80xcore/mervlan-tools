"""Client runtime fixtures: no native binaries executed or network used."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from mervlan_tools import remote_client as rc, core

class RuntimeSelectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'config'; self.runtime=Path(self.tmp.name)/'trusted runtime'
        self.runtime.mkdir()
        for name in rc.RUNTIME_TOOLS: (self.runtime/(name+'.exe')).write_bytes(b'fixture')
    def test_explicit_selection_persists_without_profile_changes(self):
        self.assertIsNone(rc.runtime_preference(self.root))
        self.assertEqual(rc.set_runtime(self.runtime,self.root),self.runtime)
        self.assertEqual(rc.runtime_preference(self.root),self.runtime)
        self.assertEqual(rc.ConnectionStore(self.root).list(),[])
        rc.set_runtime(None,self.root);self.assertIsNone(rc.runtime_preference(self.root))
    def test_incomplete_runtime_refuses_and_preserves_selection(self):
        rc.set_runtime(self.runtime,self.root)
        broken=Path(self.tmp.name)/'broken';broken.mkdir()
        with self.assertRaises(core.Refusal):rc.set_runtime(broken,self.root)
        self.assertEqual(rc.runtime_preference(self.root),self.runtime)
        (self.runtime/'ssh-keyscan.exe').unlink()
        with self.assertRaises(core.Refusal):rc.runtime_preference(self.root)
    def test_windows_suite_selection_no_system_fallback(self):
        with patch.object(rc.os,'name','nt'),patch.object(rc,'runtime_preference',return_value=self.runtime):
            for name in rc.RUNTIME_TOOLS:self.assertEqual(rc.tool(name),str(self.runtime/(name+'.exe')))
        with patch.object(rc.os,'name','nt'),patch.object(rc,'runtime_preference',side_effect=core.Refusal('broken')):
            with self.assertRaisesRegex(core.Refusal,'broken'):rc.tool('ssh')
    def test_version_uses_selected_executable(self):
        with patch.object(rc,'tool',side_effect=lambda n:str(self.runtime/(n+'.exe'))),patch.object(rc.subprocess,'run',return_value=subprocess.CompletedProcess([],0,b'',b'OpenSSH_for_Windows_10.4')) as run:
            self.assertIn('10.4',rc.runtime_info()['version']);self.assertEqual(run.call_args.args[0],[str(self.runtime/'ssh.exe'),'-V'])
    def test_scan_reports_exact_kex_failure(self):
        p={'name':'test','host':'localhost','port':22,'user':'test','key_path':str(self.runtime/'key'),'tools_path':'/tmp/tools','connect_timeout':5,'request_timeout':30,'allow_archive_create':False,'pin':None}
        with patch.object(rc,'tool',return_value='ssh-keyscan.exe'),patch.object(rc.subprocess,'run',return_value=subprocess.CompletedProcess([],1,b'',b'choose_kex: unsupported KEX method sntrup761x25519-sha512@openssh.com')):
            with self.assertRaises(core.Refusal) as e:rc.scan_host(p)
        self.assertIn('unsupported KEX method',str(e.exception));self.assertIn('portable OpenSSH runtime',str(e.exception));self.assertIn('exit 1',str(e.exception))
if __name__=='__main__':unittest.main()
