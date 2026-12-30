# SPDX-License-Identifier: GPL-3.0-or-later
"""Brand resources and non-destructive migration to the renamed application."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from PySide6.QtGui import QIcon, QImage
from PySide6.QtWidgets import QApplication
from mihomehub import APP_NAME, resource_path
from mihomehub.core import _json_store


class BrandingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_window_and_tray_icons_have_charcoal_background_and_white_mark(self):
        self.assertEqual(APP_NAME, 'MiHomeHub')
        for file in ('icon.png', 'tray_icon.png', 'tray_icon_light.png'):
            image = QImage(str(resource_path(f'mihomehub/ui/{file}')))
            self.assertFalse(image.isNull())
            scale = image.width() / 512
            self.assertEqual(image.pixelColor(round(256 * scale), round(30 * scale)).name(), '#303238')
            self.assertEqual(image.pixelColor(round(120 * scale), round(150 * scale)).name(), '#ffffff')
        icon = QIcon(str(resource_path('mihomehub/ui/icon.ico')))
        self.assertEqual({s.width() for s in icon.availableSizes()}, {16, 24, 32, 48, 64, 128, 256})

    def test_renamed_packaged_data_copies_old_settings_without_overwriting_new_data(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            old = root / 'MiHome-Windows'
            target = root / 'MiHomeHub'
            bundle = root / 'bundle'
            for path in (old, target, bundle):
                path.mkdir()
            (old / 'settings.json').write_text('{"theme":"dark"}', encoding='utf-8')
            (old / 'tray.json').write_text('{"source":"legacy"}', encoding='utf-8')
            (target / 'tray.json').write_text('{"source":"new"}', encoding='utf-8')
            (old / 'board.json').write_text('{"enabled":true}', encoding='utf-8')
            (bundle / 'workbench.json').write_text('{"position":8}', encoding='utf-8')
            with patch.dict(os.environ, {'LOCALAPPDATA': temp}), \
                 patch.dict(os.environ, {'MIHOMEHUB_DATA_DIR': '', 'MIJIADECK_DATA_DIR': ''}), \
                 patch('mihomehub.is_packaged', return_value=True), \
                 patch.object(_json_store, '_migrated', False), \
                 patch('sys.argv', [str(bundle / 'MiHomeHub.exe')]), \
                 patch('sys.executable', str(bundle / 'python.exe')):
                self.assertEqual(_json_store.data_file('settings.json'), target / 'settings.json')
                self.assertEqual(_json_store.read_json(target / 'settings.json', {}), {'theme': 'dark'})
                self.assertEqual(_json_store.read_json(target / 'tray.json', {}), {'source': 'new'})
                self.assertEqual(_json_store.read_json(target / 'workbench.json', {}), {'position': 8})
                self.assertTrue((old / 'settings.json').exists())
                self.assertTrue(_json_store.read_json(target / 'board.json', {})['enabled'])

    def test_source_mode_retains_existing_local_settings_location(self):
        # conftest 给整个测试进程设了临时数据目录，这条断言要的是「没有覆盖时」
        with patch.dict(os.environ, {'MIHOMEHUB_DATA_DIR': '', 'MIJIADECK_DATA_DIR': ''}), \
             patch('mihomehub.is_packaged', return_value=False):
            self.assertEqual(_json_store.data_dir(), Path(_json_store.__file__).resolve().parents[2])


if __name__ == '__main__':
    unittest.main()


def test_about_links_and_update_source():
    from PySide6.QtCore import QUrl
    from PySide6.QtWidgets import QPushButton
    from mihomehub import __version__
    from mihomehub.core.update_checker import LATEST_API, RELEASES_PAGE
    from mihomehub.ui.about_dialog import AboutDialog, QDesktopServices

    app = QApplication.instance() or QApplication([])
    repo = "https://github.com/ShengTong1/MiHomeHub"
    assert RELEASES_PAGE == repo + "/releases/latest"
    assert LATEST_API == "https://api.github.com/repos/ShengTong1/MiHomeHub/releases/latest"
    dlg = AboutDialog()
    try:
        assert __version__ in dlg._version_label.text()
        assert "huanyuejue/MiHome-Windows" in dlg._dep_label.text()
        assert "GPL-3.0-or-later" in dlg._dep_label.text()
        assert dlg._dep_label.openExternalLinks()
        assert not any("更新" in b.text() for b in dlg.findChildren(QPushButton))
        with patch.object(QDesktopServices, "openUrl") as launch:
            dlg._github_btn.click()
            launch.assert_called_once_with(QUrl(repo))
    finally:
        dlg.deleteLater()
        app.processEvents()


def test_current_data_override_takes_precedence_over_legacy(monkeypatch, tmp_path):
    monkeypatch.setenv("MIJIADECK_DATA_DIR", str(tmp_path / "legacy"))
    monkeypatch.setenv("MIHOMEHUB_DATA_DIR", str(tmp_path))
    assert _json_store.data_dir() == tmp_path
