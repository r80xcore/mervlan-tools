"""Static source bootstrap contract; actual Windows dialogs need native tests."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class WindowsBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.prepare = (ROOT / 'Prepare-Windows.cmd').read_text()

    def test_python_install_requires_graphical_consent(self):
        block = self.prepare.split('where winget.exe', 1)[1].split(':create', 1)[0]
        self.assertIn('call :ask "Python 3.13', block)
        self.assertLess(block.index('if "%errorlevel%"=="1" goto manual'), block.index('winget install'))
        self.assertLess(block.index('if not "%errorlevel%"=="0" goto prompt_failed'), block.index('winget install'))
        self.assertNotIn('choice /C', self.prepare)

    def test_qt_install_requires_graphical_consent(self):
        block = self.prepare.split('echo Qt is missing', 1)[1].split(':ready', 1)[0]
        self.assertIn('call :ask "The graphical Qt', block)
        self.assertLess(block.index('if "%errorlevel%"=="1" goto cancelled'), block.index('-m pip install'))
        self.assertLess(block.index('if not "%errorlevel%"=="0" goto prompt_failed'), block.index('-m pip install'))

    def test_prompt_is_native_default_no_and_fails_closed(self):
        prompt = self.prepare.split('\n:ask\n', 1)[1]
        self.assertIn('WindowsPowerShell', prompt)
        self.assertIn('System.Windows.Forms.MessageBox]::Show', prompt)
        self.assertIn('MessageBoxDefaultButton]::Button2', prompt)
        self.assertIn('DialogResult]::Yes) { exit 0 }', prompt)
        self.assertIn('exit 1', prompt)
        self.assertIn('exit 2', prompt)
        self.assertIn('exit /b %errorlevel%', prompt)
        self.assertNotIn('ExecutionPolicy', prompt)


if __name__ == '__main__':
    unittest.main()
