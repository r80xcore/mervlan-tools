"""Windows client routing/preflight fixtures; no SSH or device contact."""
import contextlib
import io
import os
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from mervlan_tools import cli, environment, remote_client


class WindowsClientTests(unittest.TestCase):
    def test_windows_default_qt_preflight_ignores_x11(self):
        with patch.object(environment.os, 'name', 'nt'), patch.dict(os.environ, {}, clear=True), \
             patch.object(environment.importlib.util, 'find_spec', return_value=SimpleNamespace(submodule_search_locations=['fixture'])), \
             patch.object(environment.subprocess, 'run', side_effect=AssertionError('No ldd on Windows')):
            r = environment.gui_environment()
            self.assertTrue(r['ready']); self.assertEqual(r['platform'], 'windows')
            self.assertFalse(r['display'])

    def test_windows_missing_qt_has_local_setup_guidance(self):
        with patch.object(environment.os, 'name', 'nt'), patch.dict(os.environ, {}, clear=True), \
             patch.object(environment.importlib.util, 'find_spec', return_value=None):
            r = environment.gui_environment()
            self.assertFalse(r['ready']); self.assertIn('Prepare-Windows.cmd', r['error'])

    def test_windows_cli_routes_to_remote_only(self):
        with patch.object(cli.sys, 'platform', 'win32'), patch.object(cli, 'launch_gui', return_value=0) as gui, \
             patch.object(cli.core, 'load_config', side_effect=AssertionError('Local config access')), \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main([]), 0); gui.assert_called_once_with(remote=True)
            gui.reset_mock()
            self.assertEqual(cli.main(['gui']), 0); gui.assert_called_once_with(None, None, True, False)
            gui.reset_mock()
            for args in (['gui','--local'], ['status'], ['remote-session'], ['archive','list'], ['--repo','/x','gui']):
                self.assertEqual(cli.main(args), 3)
            gui.assert_not_called()

    def test_windows_ssh_process_options(self):
        with patch.object(remote_client.os, 'name', 'nt'), patch.object(subprocess, 'CREATE_NO_WINDOW', 0x08000000, create=True):
            self.assertEqual(remote_client.ssh_process_options(), {'creationflags':0x08000000})
        with patch.object(remote_client.os, 'name', 'posix'):
            self.assertEqual(remote_client.ssh_process_options(), {})

    @unittest.skipUnless(sys.platform == 'win32', 'Native Windows OpenSSH required')
    def test_native_windows_system_openssh(self):
        for name in ('ssh','ssh-keygen','ssh-keyscan'):
            with self.subTest(name=name):
                path = remote_client.tool(name)
                self.assertTrue(os.path.isfile(path))
                self.assertTrue(path.lower().endswith(name + '.exe'))

    @unittest.skipUnless(sys.platform == 'win32', 'Native Windows required')
    def test_native_windows_gui_preflight(self):
        with patch.dict(os.environ, {'QT_QPA_PLATFORM':'windows'}):
            self.assertTrue(environment.gui_environment()['ready'])


if __name__ == '__main__':
    unittest.main()
