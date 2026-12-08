"""BGM/音声フォルダが PC ごとのドライブレター変更に耐えることを確認する。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TEMP = tempfile.TemporaryDirectory(prefix="dg_audio_portability_")
for _key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_key] = str(Path(_TEMP.name) / _key)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import png_viewer as pv


class AudioFolderPortabilityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="case_", dir=_TEMP.name))

    @staticmethod
    def _put_audio(folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "track.mp3").write_bytes(b"audio")
        return folder

    def test_default_folder_falls_back_to_parent_when_exe_dir_is_empty(self):
        app_root = self.root / "dist"
        app_root.mkdir()
        expected = self._put_audio(self.root / "bgm")
        with patch.object(pv, "APP_ROOT", app_root):
            resolved = pv.resolve_audio_folder("", "bgm")
            stored = pv.to_portable_audio_folder(resolved)
            self.assertEqual(stored, "app:../bgm")
            self.assertEqual(Path(pv.resolve_audio_folder(stored, "bgm")), expected)
        self.assertEqual(Path(resolved), expected)

    def test_stale_drive_letter_folder_is_relocated(self):
        expected = self._put_audio(self.root / "workspace" / "custom_music")
        with patch.object(pv, "APP_ROOT", self.root / "app"), \
                patch.object(pv, "_drive_roots", return_value=[str(self.root)]):
            resolved = pv.resolve_audio_folder(
                "Q:/workspace/custom_music", "bgm")
        self.assertEqual(Path(resolved), expected)

    def test_app_local_folder_is_stored_portably(self):
        expected = self._put_audio(self.root / "bgm")
        with patch.object(pv, "APP_ROOT", self.root):
            stored = pv.to_portable_audio_folder(str(expected))
            self.assertEqual(stored, "app:bgm")
            self.assertEqual(Path(pv.resolve_audio_folder(stored, "bgm")), expected)

    def test_unrelated_missing_folder_is_kept_for_warning(self):
        missing = str(self.root / "no_such_music")
        with patch.object(pv, "APP_ROOT", self.root / "app"):
            self.assertEqual(pv.resolve_audio_folder(missing, "bgm"), missing)


if __name__ == "__main__":
    unittest.main()
