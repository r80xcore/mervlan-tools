"""Offline recovery probes. No router operations."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

from mervlan_tools import boot_recovery as boot, core, deployment as dep, live_replacement as live


class BootRecovery(unittest.TestCase):
    def test_scoped_review(self):
        router = Mock()
        router._request.return_value = b'clear\n'
        self.assertIsNone(boot.review(router, ['www/index.html']))
        router._request.return_value = b'blocked\n'
        with self.assertRaises(core.Refusal):
            boot.review(router, boot.FILES)
        router._request.return_value = b'a'*64+b'\n'
        with self.assertRaises(core.Refusal):
            boot.review(router, ['www/index.html'])
        plan = dict(id='123', boot_recovery=boot.review(router, boot.FILES))
        with self.assertRaises(core.Refusal):
            boot.confirmed(plan, '123')
        self.assertEqual(boot.confirmed(plan, 'boot-recovery-123'), '123')
        with self.assertRaises(core.Refusal):
            boot.guard('a'*64, b'other', live.REPAIR_SHA, dep.digest)

    @unittest.skipUnless(shutil.which('busybox') and shutil.which('openssl'), 'requires BusyBox and OpenSSL')
    def test_snapshot_and_runtime_guards(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        def put(name, value):
            path = root / ('merv_boot_shield.'+name)
            path.write_text(value+'\n')
            path.chmod(0o600)
        def run(script):
            script = (script.replace('/tmp/mervlan_tmp/locks', str(root))
                      .replace(':1:0:0', f':1:{os.getuid()}:{os.getgid()}')
                      .replace('/proc/uptime', str(root/'uptime'))
                      .replace('/proc/sys/kernel/random/boot_id', str(root/'boot')))
            return subprocess.run(['busybox','sh'], input=script, text=True,
                                  capture_output=True, check=True).stdout.strip()
        (root/'uptime').write_text('1000 0\n')
        (root/'boot').write_text('boot-one\n')
        self.assertEqual(run(boot.CHECK), 'clear')
        put('active','run_id=boot-123-4194303')
        self.assertEqual(run(boot.CHECK), 'blocked')
        put('handoff', '\n'.join(['parent_run_id=boot-123-4194303',
                                  'handoff_id=pending', 'watchdog_state=owner-active']))
        put('pid','4194302')
        put('pid.start','100')
        token = run(boot.CHECK)
        self.assertRegex(token, '^[a-f0-9]{64}$')
        repair = b'''admission_runtime_owners() {
  runtime=/tmp/mervlan_tmp/locks
  for path in "$runtime/merv_boot_shield.active" "$runtime/merv_dhcp_hold.active"; do
    if [ -e "$path" ]; then return 1; fi
  done
  path="$runtime/merv_boot_shield.handoff"
  return 1
}
'''
        script = boot.guard(token, repair, dep.digest(repair), dep.digest) + 'admission_runtime_owners && echo ok || echo refused'
        self.assertEqual(run(script), 'ok')
        hold = root/'merv_dhcp_hold.active'
        hold.touch()
        self.assertEqual(run(script), 'refused')
        hold.unlink()
        (root/'boot').write_text('boot-two\n')
        self.assertEqual(run(script), 'refused')
        put('pid',str(os.getpid()))
        self.assertEqual(run(boot.CHECK), 'blocked')
        put('pid','4194302')
        (root/'uptime').write_text('100 0\n')
        self.assertEqual(run(boot.CHECK), 'blocked')
        (root/'uptime').write_text('1000 0\n')
        put('ready','1')
        self.assertEqual(run(boot.CHECK), 'blocked')
