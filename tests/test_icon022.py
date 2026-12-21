"""Desktop identity and portable build fixtures. No display or router needed."""
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / 'mervlan_tools' / 'assets'


class IconTests(unittest.TestCase):
    def test_windows_packaging(self):
        cmd = (ROOT / 'Build-Portable-Windows.cmd').read_text()
        path = r'mervlan_tools\assets\service-link.ico'
        self.assertIn(f'--icon "{path}"', cmd)
        self.assertIn(f'--add-data "{path}:mervlan_tools/assets"', cmd)
        self.assertTrue((ASSETS / 'service-link.ico').is_file())

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt unavailable')
    def test_icons(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QImageReader
        from PySide6.QtSvg import QSvgRenderer
        from mervlan_tools.desktop import application_icon
        app = QApplication.instance() or QApplication([])
        self.assertTrue(QSvgRenderer(str(ASSETS / 'service-link.svg')).isValid())
        for platform, extension, widths in (
            ('win32', 'ico', [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]),
            ('linux', 'png', [512]),
        ):
            reader = QImageReader(str(ASSETS / ('service-link.' + extension)))
            self.assertEqual(reader.imageCount(), len(widths))
            for i, size in enumerate(widths):
                if i:
                    self.assertTrue(reader.jumpToImage(i))
                image = reader.read()
                self.assertEqual((image.width(), image.height()), (size, size))
                self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
            with patch.object(sys, 'platform', platform):
                icon = application_icon()
            self.assertEqual(sorted(s.width() for s in icon.availableSizes()), widths)
            self.assertFalse(icon.pixmap(32, 32).isNull())
