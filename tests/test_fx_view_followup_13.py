import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
ISOLATED = tempfile.TemporaryDirectory(prefix="dg_fx_13_")
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(Path(ISOLATED.name) / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = ISOLATED.name
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(ROOT))

from PIL import Image
from PySide6.QtWidgets import QApplication, QWidget
import png_viewer as pv


class _Parent(QWidget):
    def __init__(self, config):
        super().__init__()
        self._cfg = config

    def _compose_overlay(self, pixmap, path, width, height, source_ratio=1.0):
        return pixmap


class FxFollowup13Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = Path(ISOLATED.name) / "images"
        folder.mkdir()
        cls.paths = []
        for index in range(2):
            path = folder / f"{index}.png"
            Image.new("RGB", (100, 80), (30 * index, 50, 90)).save(path)
            cls.paths.append(str(path))
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.config = dict(pv.HMV_PRESET_DEFAULTS)
        self.config.update({"ss_bgm_folder": "", "ss_voice_folder": ""})
        self.parent = _Parent(self.config)
        self.viewer = pv.FullViewer(self.parent, self.paths[0], self.paths)
        self.viewer.show()
        self.app.processEvents()

    def tearDown(self):
        self.viewer.close()
        self.parent.close()
        self.app.processEvents()

    def test_slideshow_controls_stay_enabled_and_toggle_exits_fx(self):
        self.viewer._fx_view_btn.setChecked(True)
        self.assertTrue(self.viewer._fx_view_mode)
        self.assertTrue(self.viewer._ss_btn.isEnabled())
        with patch.object(self.viewer, "_start_ss") as start:
            self.viewer._toggle_ss()
            start.assert_called_once_with()
        self.assertFalse(self.viewer._fx_view_mode)

    def test_missing_analysis_starts_detection_and_pending_label_clears(self):
        self.viewer._bgm_queue = [self.paths[0]]
        self.viewer._bgm_idx = 0
        self.viewer._hmv_analysis_path = ""
        self.viewer._hmv_analysis_result = None
        with patch.object(self.viewer, "_kick_beat_detect") as detect:
            self.viewer._fx_view_btn.setChecked(True)
            detect.assert_called_once_with()
        # [v2.43.58] V48 #2: indicator shows only "解析中…" (no name).
        self.assertEqual(self.viewer._fx_analyzing_lbl.text(), "解析中…")
        self.assertEqual(self.viewer._fx_analyzing_lbl.width(), 79)
        self.assertGreaterEqual(self.viewer._fx_analyzing_lbl.width(),
                                self.viewer._fx_analyzing_lbl.fontMetrics().horizontalAdvance(
                                    self.viewer._fx_analyzing_lbl.text()))
        result = Mock(complete=False, beat_times=[], bpm=120.0, duration_ms=0,
                      frame_times=(), analyzed_ranges=())
        self.viewer._accept_hmv_analysis(self.paths[0], result, partial=True)
        self.assertTrue(self.viewer._fx_view_mode)
        self.assertEqual(self.viewer._fx_analyzing_lbl.text(), "解析中…")
        result.complete = True
        self.viewer._accept_hmv_analysis(self.paths[0], result)
        self.assertEqual(self.viewer._fx_analyzing_lbl.text(), "")

    def test_existing_analysis_does_not_restart_detection(self):
        self.viewer._bgm_queue = [self.paths[0]]
        self.viewer._bgm_idx = 0
        self.viewer._hmv_analysis_path = self.paths[0]
        self.viewer._hmv_analysis_result = Mock(complete=True, beat_times=[], bpm=120.0)
        with patch.object(self.viewer, "_kick_beat_detect") as detect:
            self.viewer._fx_view_btn.setChecked(True)
            detect.assert_not_called()
        self.assertEqual(self.viewer._fx_analyzing_lbl.text(), "")


if __name__ == "__main__":
    unittest.main()
