import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TEMP = tempfile.TemporaryDirectory(prefix="dg_pre_hmv_tests_")
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(Path(_TEMP.name) / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _TEMP.name

from PySide6.QtWidgets import QApplication, QDialog
import png_viewer as pv


class PreHmvFixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="dg_case_", dir=_TEMP.name))
        self.settings = self.root / "settings.json"
        self.backup = self.root / "settings.json.bak"
        self.legacy = self.root / "legacy"
        self.legacy.mkdir()
        self.app_dir = self.root / "app"
        self.app_dir.mkdir()

    def _patches(self):
        return (
            patch.object(pv, "SETTINGS_FILE", self.settings),
            patch.object(pv, "LEGACY_APP_DIR", self.legacy),
            patch.object(pv, "APP_DIR", self.app_dir),
        )

    def test_valid_current_settings_do_not_restore_deleted_language(self):
        self.settings.write_text(json.dumps({"favorites": []}), encoding="utf-8")
        self.backup.write_text(json.dumps({"language": "en"}), encoding="utf-8")
        (self.legacy / "settings.json").write_text(
            json.dumps({"language": "ko"}), encoding="utf-8")
        patches = self._patches()
        with patches[0], patches[1], patches[2]:
            self.assertEqual(pv._load_ui_language(), "ja")

    def test_corrupt_current_settings_restore_language_from_backup(self):
        self.settings.write_text("{broken", encoding="utf-8")
        self.backup.write_text(json.dumps({"language": "en"}), encoding="utf-8")
        patches = self._patches()
        with patches[0], patches[1], patches[2]:
            self.assertEqual(pv._load_ui_language(), "en")

    def test_valid_current_settings_do_not_restore_deleted_cache_dir(self):
        self.settings.write_text(json.dumps({"favorites": []}), encoding="utf-8")
        old_cache = self.root / "old_cache"
        self.backup.write_text(
            json.dumps({"thumb_cache_dir": str(old_cache)}), encoding="utf-8")
        patches = self._patches()
        with patches[0], patches[1], patches[2]:
            self.assertEqual(pv._resolve_cache_dir(), self.app_dir / "thumbs")

    def test_corrupt_current_settings_restore_cache_dir_from_backup(self):
        self.settings.write_text("{broken", encoding="utf-8")
        old_cache = self.root / "old_cache"
        self.backup.write_text(
            json.dumps({"thumb_cache_dir": str(old_cache)}), encoding="utf-8")
        patches = self._patches()
        with patches[0], patches[1], patches[2]:
            self.assertEqual(pv._resolve_cache_dir(), old_cache)

    def test_catalog_worker_reference_is_cleared_before_dialog_closes(self):
        dlg = pv.HmvTagDialog(None, None, [], [])
        worker = pv.HmvCatalogWorker([], {})
        dlg._catalog_worker = worker
        worker.finished.connect(dlg._on_catalog_worker_finished)
        worker.finished.connect(worker.deleteLater)
        worker.start()
        self.assertTrue(worker.wait(5000))
        self.app.processEvents()
        self.assertIsNone(dlg._catalog_worker)
        dlg.done(QDialog.DialogCode.Rejected)
        dlg.deleteLater()
        self.app.processEvents()

    def test_empty_tag_fallback_preserves_safety_mode(self):
        cfg = {"hmv_tag_filter": True, "hmv_safety_mode": "sfw"}
        fake = SimpleNamespace(
            _save_hmv_option=lambda key, value: cfg.__setitem__(key, value),
            _apply_hmv_playlist=lambda **kwargs: True,
            _sync_hmv_filter_ui=lambda: None,
        )
        self.assertTrue(pv.FullViewer._fallback_hmv_filters(fake, show_image=False))
        self.assertFalse(cfg["hmv_tag_filter"])
        self.assertEqual(cfg["hmv_safety_mode"], "sfw")


if __name__ == "__main__":
    unittest.main()
