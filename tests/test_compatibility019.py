import json
import subprocess
import unittest

import test_checkout_picker as fixture
from mervlan_tools import deployment as dep
from mervlan_tools.backend import LocalBackend
from mervlan_tools.checkout_compatibility import check


class Compatibility(unittest.TestCase):
    setUp = fixture.CheckoutTests.setUp

    def test_workspace_drift(self):
        manifest=self.one/dep.CONTRACT_PATH
        manifest.write_bytes(dep.CONTRACT_BYTES.replace(b'0644 www/index.html',b'0755 www/index.html'))
        (self.one/'functions/sync_nodes.sh').write_text('FILES_TO_COPY="\nfunctions/foo.sh\n"\n')
        missing='functions/mervlan_manager.sh'
        (self.one/missing).touch()
        subprocess.run(['git','-C',self.one,'add','--',missing],check=True)
        (self.one/missing).unlink()
        index=self.one/'.git/index'
        before=index.stat().st_mtime_ns
        report=LocalBackend().workspace(self.config)['compatibility']
        issues='\n'.join(report['issues'])
        self.assertIn('New tracked runtime candidates outside the deployment map · functions/foo.sh',issues)
        self.assertIn('No longer tracked',issues)
        self.assertIn('Missing, protected or linked mapped paths · '+missing,issues)
        self.assertIn('Repair mode · www/index.html · expected 0644, found 0755',issues)
        self.assertIn('New Sync Nodes entries · functions/foo.sh',issues)
        self.assertIn('Router selftest driver unavailable',issues)
        self.assertIn('unqualified · settings/lib_json.sh',issues)
        self.assertEqual(index.stat().st_mtime_ns,before)

    def test_protected(self):
        name='functions/foo.sh'
        (self.one/name).write_text('do not disclose')
        report=json.dumps(check(self.one,{self.one/name}))
        self.assertNotIn(name,report)
        self.assertNotIn('do not disclose',report)

    def test_driver(self):
        driver=self.one/'dev-tools/tests/router/mervlan_selftest.sh'
        driver.parent.mkdir()
        driver.write_text('shell-syntax) test_syntax ;;\n')
        report=check(self.one,set())
        self.assertIn('Router selftest · 1 of 15 known cases recognized',report['checks'])
