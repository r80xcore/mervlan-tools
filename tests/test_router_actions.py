import json
from pathlib import Path
import subprocess
import shutil
import tempfile
import unittest
from unittest.mock import patch

from mervlan_tools import core, router_actions as actions


class RouterActionTests(unittest.TestCase):
    settings = {'hosts': {'MAIN': 'main.fixture', 'NODE1': 'node.fixture'}}
    target = {'role': 'MAIN', 'host': 'main.fixture', 'port': 22, 'fingerprint': 'SHA256:fixture'}

    def test_action_dispatch_and_transport_loss(self):
        with patch.object(actions, '_pinned') as pinned:
            router = pinned.return_value
            router.target = self.target
            router._request.return_value = b'submitted\n'
            result = actions.run_action(self.settings, 'apply-with-nodes', self.target, True)
            self.assertEqual(result['status'], 'submitted')
            script = router._request.call_args.args[0]
            self.assertIn('executenodes_vlanmgr_pgt_' + result['token'].encode().hex(), script)
            self.assertNotIn('executenodesonly', script)
            self.assertEqual(router._request.call_count, 1)
            router._request.side_effect = OSError()
            result = actions.run_action(self.settings, 'sync-settings', self.target, True)
            self.assertEqual(result['status'], 'unknown')
            self.assertEqual(router._request.call_count, 2)

    def test_dispatch_shell_requires_live_main(self):
        with tempfile.TemporaryDirectory() as fixture, patch.object(actions, '_pinned') as pin:
            root = Path(fixture)
            handler = root / 'functions' / 'service-event-handler.sh'
            handler.parent.mkdir()
            handler.write_text('#!/bin/sh\nexit 0\n')
            handler.chmod(0o755)
            config = root / 'settings' / 'settings.json'
            config.parent.mkdir()
            target = pin.return_value
            target.target = self.target
            shells = [['/bin/sh']] + ([['busybox', 'sh']] if shutil.which('busybox') else [])
            for shell in shells:
                target._request.side_effect = lambda script, **_: subprocess.check_output(
                    shell, input=script.replace('/jffs/addons/mervlan', fixture).encode())
                config.write_text('{\n  "IS_NODE": "1"\n}\n')
                with self.assertRaises(core.Refusal):
                    actions.run_action(self.settings, 'apply', self.target, True)
                config.write_text('{\n  "IS_NODE": "0",\n  "fixture": "value"\n}\n')
                self.assertEqual(actions.run_action(self.settings, 'apply', self.target, True)['status'],
                                 'submitted')

    def test_refusals_do_not_send_mutations(self):
        with patch.object(actions, '_pinned') as pinned:
            pinned.return_value.target = self.target
            for action, target, acknowledged in (
                    ('apply; reboot', self.target, True), ('apply', self.target, False),
                    ('apply', {**self.target, 'port': 23}, True)):
                with self.assertRaises(core.Refusal):
                    actions.run_action(self.settings, action, target, acknowledged)
            with self.assertRaises(core.Refusal):
                actions.run_action({'hosts': {'MAIN': 'main.fixture'}}, 'apply-nodes', self.target, True)
            pinned.return_value._request.assert_not_called()

    def test_only_exact_action_and_token_report_terminal_state(self):
        token = 'tools-' + '4' * 32
        payload = {'format_version': 2, 'action': 'apply_vlanmgr', 'token': token, 'state': 'complete'}
        with patch.object(actions, '_pinned') as pinned:
            req = pinned.return_value._request
            req.return_value = json.dumps(payload).encode()
            self.assertEqual(actions.read_action(self.settings, 'apply', token)['status'], 'complete')
            self.assertEqual(actions.read_action(self.settings, 'sync', token)['status'], 'unverified')
            with self.assertRaises(core.Refusal):
                actions.read_action(self.settings, 'apply', '../something')
            self.assertEqual(req.call_count, 2)

    def test_read_log_is_bounded_and_refuses_symlinks(self):
        with tempfile.TemporaryDirectory() as fixture, patch.object(actions, '_pinned') as pin:
            root = Path(fixture)
            source = root / 'logs' / 'boot_wrap.log'
            source.parent.mkdir()
            source.write_bytes(b'A' * (actions.LOG_LIMIT + 10))
            run = pin.return_value._request
            run.side_effect = lambda script, **_: subprocess.check_output(
                ['/bin/sh', '-c', script.replace(actions.ROOT, fixture)])
            log = actions.read_log(self.settings, 'NODE1', 'boot')
            self.assertEqual(log['status'], 'truncated')
            self.assertEqual(len(log['text']), actions.LOG_LIMIT)
            source.unlink()
            source.symlink_to('/dev/null')
            self.assertEqual(actions.read_log(self.settings, 'NODE1', 'boot')['status'], 'unavailable')
            with self.assertRaises(core.Refusal):
                actions.read_log(self.settings, 'NODE1', '/etc/passwd')

    def test_latest_node_apply_reads_correlated_log(self):
        with tempfile.TemporaryDirectory() as fixture, patch.object(actions, '_pinned') as pin:
            root = Path(fixture)
            for run_id, completion, node, text in (('8-100', 18, 1, 'older'), ('6-101', 20, 1, 'newer'),
                                                    ('9-102', 30, 2, 'different node')):
                run = root / 'results' / 'node_runs' / run_id
                run.mkdir(parents=True)
                (run / 'vlan.log').write_text(text)
                (run / f'node_{node}.status').write_text(
                    f'format_version=1\nrun_id={run_id}\nnode_id={node}\nstarted_epoch=5\n'
                    f'completed_epoch={completion}\nexit_code=0\nstate=complete\n')
            pin.return_value._request.side_effect = lambda script, **_: subprocess.check_output(
                ['/bin/sh', '-c', script.replace(actions.ROOT, fixture)])
            self.assertEqual(actions.read_log(self.settings, 'NODE1', 'apply'),
                             {'status': 'ok', 'text': 'newer'})


if __name__ == '__main__':
    unittest.main()
