"""v2.43.39 FIX_PROMPT_V25 Part A：FX鑑賞モードで毎拍グリッドパルスを止める。"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
ISOLATED = tempfile.TemporaryDirectory(prefix="dg_fx_pulse_25_")
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(Path(ISOLATED.name) / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = ISOLATED.name
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(ROOT))

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication, QWidget

import png_viewer as pv
from hmv.contracts import AudioSnapshot


def snapshot(beat_index, energy=0.5):
    return AudioSnapshot(position_ms=1000 + beat_index * 500, duration_ms=60000,
                         playing=True, rms=energy, beat=0.8, beat_index=beat_index,
                         bar_index=beat_index // 4, sub_bass=0.3, bass=0.5)


class _Parent(QWidget):
    def __init__(self, config):
        super().__init__()
        self._cfg = config

    def _compose_overlay(self, pixmap, path, width, height, source_ratio=1.0):
        return pixmap


class FxPulseFreezeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = Path(ISOLATED.name) / "images"
        folder.mkdir(exist_ok=True)
        cls.path = str(folder / "0.png")
        Image.new("RGB", (100, 80), (50, 70, 90)).save(cls.path)
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def make_viewer(self, fx):
        parent = _Parent(dict(pv.HMV_PRESET_DEFAULTS,
                              ss_bgm_folder="", ss_voice_folder="",
                              ss_reactive_enabled=True, ss_anim_every_beat=True))
        viewer = pv.FullViewer(parent, self.path, [self.path])
        viewer._bgm_player = Mock()
        viewer._bgm_player.playbackState.return_value = QMediaPlayer.PlaybackState.PlayingState
        viewer._bgm_player.position.return_value = 0
        viewer._bgm_player.duration.return_value = 60000
        viewer._music_on = True
        viewer._hmv_analysis_result = None
        viewer._fx_view_mode = fx
        viewer.show()
        self.addCleanup(parent.close)
        self.addCleanup(viewer.close)
        return viewer

    def test_fx_mode_grid_pulse_does_not_move_image_32_beats(self):
        viewer = self.make_viewer(fx=True)
        viewer._sync_reactive_timer()
        self.assertFalse(viewer._beat_pulse_timer.isActive(), "timer must not run in FX")
        scales = []
        for beat in range(32):
            viewer._beat_pulse_last_index = beat - 1
            viewer._beat_pulse_step()
            scales.append(round(viewer._pix_item.scale(), 6))
            self.assertEqual(viewer._hmv_effects.beat_pulse_scale(), 1.0)
        self.assertTrue(all(s == 1.0 for s in scales), scales)
        print("FX 32-beat scale timeseries:", scales)

    def test_normal_slideshow_grid_pulse_unchanged(self):
        viewer = self.make_viewer(fx=False)
        viewer._ss_job = Mock()
        viewer._ss_job.isActive.return_value = True
        viewer._wavesync_active = False
        viewer._sync_reactive_timer()
        self.assertTrue(viewer._beat_pulse_timer.isActive(), "normal slideshow keeps pulsing")

    def test_ss_anim_every_beat_normal_unaffected_in_fx(self):
        viewer = self.make_viewer(fx=True)
        viewer._sync_reactive_timer()
        self.assertFalse(viewer._beat_pulse_timer.isActive())


if __name__ == "__main__":
    unittest.main()
