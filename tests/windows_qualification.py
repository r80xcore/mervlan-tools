"""Run client-only fixtures on Windows; exclude Linux operational-host fixtures."""
import os
import sys
import unittest
from pathlib import Path

if sys.platform != 'win32':
    raise SystemExit('Run this native qualification on Windows.')
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Real server fixtures in shared remote tests already explicitly skip Windows.
names = [
    'test_icon022',
    'test_windows_client',
    'test_runtime_selection',
    'test_windows_startup',
    'test_windows_bootstrap',
    'test_logs018',
    'test_support_gui021',
    'test_app_log021',
    'test_evidence019',
    'test_router_identity.ProtocolGuideTests',
    'test_router_identity.RouterGuideGuiTests',
    'test_router_management.ManagementClientTests',
    'test_router_management.ManagementGuiTests',
    'test_remote_client',
    'test_remote_gui_adapter',
    'test_connection_gui',
    'test_milestone3.ReleaseGuiClientTests',
    'test_gui_smoke.GuiSmoke.test_injected_adapters_no_local_defaults',
    'test_gui_smoke.GuiSmoke.test_populated_audit_sort_all_columns',
    'test_workspace_gui.WorkspaceGuiTests.test_worker_accepts_real_dialog',
    'test_workspace_gui.WorkspaceGuiTests.test_dialog_reject_and_window_close',
    'test_workspace_gui.WorkspaceGuiTests.test_remote_only_mode_has_no_local_workspace',
    'test_workspace_gui.WorkspaceGuiTests.test_saved_workspace_one_click_connect',
    'test_workspace_gui.WorkspaceGuiTests.test_saved_workspace_failure_and_stale_review',
    'test_workspace_gui.WorkspaceGuiTests.test_saved_workspace_edit_and_add_are_separate',
]
result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(names))
raise SystemExit(0 if result.wasSuccessful() else 1)
