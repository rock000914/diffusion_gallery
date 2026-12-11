"""FullViewer の HMV 演出がスライドショー実行中だけに限定されることを検証する。"""

import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

REPO = Path(__file__).resolve().parents[1]
ISOLATED_ROOT = tempfile.TemporaryDirectory(prefix="dg_viewer_hmv_scope_")
ROOT = Path(ISOLATED_ROOT.name)
IMAGE_FOLDER = ROOT / "images"
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(ROOT / key)
    (ROOT / key).mkdir()
IMAGE_FOLDER.mkdir()
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = str(IMAGE_FOLDER)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(REPO))

from PIL import Image
from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication, QWidget

import png_viewer as pv
from hmv.contracts import AudioSnapshot


class _ViewerParent(QWidget):
    def __init__(self, config):
        super().__init__()
        self._cfg = config

    def _compose_overlay(self, pixmap, path, width, height, source_ratio=1.0):
        return pixmap


class ViewerHmvScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.paths = []
        for index, color in enumerate(((40, 90, 170), (170, 70, 110))):
            path = IMAGE_FOLDER / f"scope_{index}.png"
            Image.new("RGB", (96, 64), color).save(path)
            cls.paths.append(str(path))
            pv._mem_put(pv._fv_cache_key(str(path), 0), QImage(str(path)))
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.config = {
            "ss_bgm_folder": "",
            "ss_voice_folder": "",
            "ss_reactive_enabled": True,
            "ss_reactive_outline": True,
            "ss_reactive_glow": True,
            "ss_anim_enabled": False,
            "fullviewer_fit_mode": "fit",
            "hmv_tag_filter": False,
            "hmv_safety_mode": "all",
        }
        self.parent = _ViewerParent(self.config)
        self.viewer = pv.FullViewer(
            self.parent, self.paths[0], self.paths,
            loop_mode="loop", fit_mode="fit")
        self.viewer._ss_spin.setValue(6000)
        self.viewer.resize(900, 600)
        self.viewer.show()
        self.assertTrue(self.pump_until(
            lambda: self.viewer._cur_path == self.paths[0]
            and not self.viewer._pix_item.pixmap().isNull()))

    def tearDown(self):
        if self.viewer is not None:
            self.viewer.close()
        self.parent.close()
        self.app.processEvents()
        self.viewer = None
        self.parent = None

    def pump_until(self, predicate, timeout=3.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.005)
        return False

    def assert_manual_view(self):
        self.assertFalse(self.viewer._hmv_visuals_active())
        self.assertTrue(self.viewer._pix_item.isVisible())
        self.assertFalse(self.viewer._hmv_effects._source_item.isVisible())
        self.assertFalse(any(
            item.isVisible() for item in self.viewer._hmv_effects._items
            if item is not self.viewer._hmv_effects._source_item))
        self.assertFalse(any(
            item.isVisible() for item in self.viewer._hmv_p2._items))
        self.assertFalse(self.viewer._reactive_timer.isActive())
        self.assertFalse(self.viewer._beat_pulse_timer.isActive())

    def assert_effect_source_view(self):
        self.assertTrue(self.viewer._hmv_visuals_active())
        self.assertTrue(self.viewer._hmv_effects._source_item.isVisible())
        self.assertFalse(self.viewer._hmv_effects._source.isNull())
        self.assertFalse(self.viewer._pix_item.isVisible())

    def activate_slideshow_with_current_image(self):
        """演出の発生条件を安定して確認するため、実行中タイマーと実画像描画を組む。"""
        self.assertFalse(self.viewer._ss_running())
        self.viewer._hmv_paused = False
        self.viewer._ss_job = QTimer(self.viewer)
        self.viewer._ss_job.start(60000)
        self.viewer._show_image()
        self.assertTrue(self.pump_until(
            lambda: self.viewer._hmv_effects._source_item.isVisible()))
        self.assert_effect_source_view()

    def test_reactive_on_but_manual_view_has_no_hmv_visuals_or_timer(self):
        self.assertTrue(self.viewer._reactive_enabled())
        self.assert_manual_view()

    def test_starting_slideshow_shows_hmv_source(self):
        self.viewer._start_ss()
        self.assertTrue(self.viewer._ss_running())
        self.assertTrue(self.pump_until(
            lambda: self.viewer._hmv_effects._source_item.isVisible()),
            "スライドショー開始後も HMV source が可視にならない")
        self.assert_effect_source_view()

    def test_pause_and_stop_restore_normal_pixmap(self):
        self.activate_slideshow_with_current_image()
        self.viewer._pause_ss()
        self.assert_manual_view()

        self.activate_slideshow_with_current_image()
        self.viewer._stop_ss()
        self.assertTrue(self.pump_until(
            lambda: self.viewer._cur_path == self.paths[0]
            and self.viewer._pix_item.isVisible()))
        self.assert_manual_view()

    def test_pause_stops_active_beat_pulse_timer(self):
        self.activate_slideshow_with_current_image()
        self.viewer._music_on = True
        self.viewer._bgm_player = Mock()
        self.viewer._bgm_player.playbackState.return_value = \
            QMediaPlayer.PlaybackState.PlayingState
        self.viewer._sync_reactive_timer()
        self.assertTrue(self.viewer._beat_pulse_timer.isActive())
        self.viewer._pause_ss()
        self.assertFalse(self.viewer._beat_pulse_timer.isActive())
        self.assert_manual_view()

    def test_manual_next_does_not_generate_hmv_source(self):
        self.assertFalse(self.viewer._ss_running())
        with patch.object(
                self.viewer._hmv_effects, "set_source_pixmap",
                wraps=self.viewer._hmv_effects.set_source_pixmap) as effect_source, \
                patch.object(
                    self.viewer._hmv_p2, "set_source_pixmap",
                    wraps=self.viewer._hmv_p2.set_source_pixmap) as p2_source:
            self.viewer._next()
            self.assertTrue(self.pump_until(
                lambda: self.viewer._cur_path == self.paths[1]
                and not self.viewer._pix_item.pixmap().isNull()))
        self.assertTrue(effect_source.called)
        self.assertTrue(p2_source.called)
        self.assertTrue(all(
            call.args and (call.args[0] is None or call.args[0].isNull())
            for call in effect_source.call_args_list))
        self.assertTrue(all(
            call.args and call.args[0].isNull()
            for call in p2_source.call_args_list))
        self.assert_manual_view()

    def test_direct_reactive_calls_do_not_update_effects_before_slideshow(self):
        player = Mock()
        player.playbackState.return_value = QMediaPlayer.PlaybackState.PlayingState
        player.position.return_value = 500
        player.duration.return_value = 60000
        self.viewer._bgm_player = player
        self.viewer._music_on = True
        self.viewer._reactive_features = object()

        with patch.object(
                self.viewer._hmv_effects, "update",
                wraps=self.viewer._hmv_effects.update) as effect_update, \
                patch.object(
                    self.viewer._hmv_p2, "update",
                    wraps=self.viewer._hmv_p2.update) as p2_update, \
                patch.object(
                    self.viewer, "_sample_reactive_features",
                    wraps=self.viewer._sample_reactive_features) as sample:
            for step in (self.viewer._reactive_step,
                         self.viewer._legacy_reactive_step):
                with self.subTest(step=step.__name__):
                    step()
                    effect_update.assert_not_called()
                    p2_update.assert_not_called()
                    sample.assert_not_called()
            self.viewer._hmv_render_snapshot(AudioSnapshot(
                position_ms=500, duration_ms=60000, playing=True,
                bpm=120.0, beat_index=1, bar_index=0), dt_ms=16.0)
            effect_update.assert_not_called()
            p2_update.assert_not_called()
        self.assert_manual_view()


if __name__ == "__main__":
    unittest.main(verbosity=2)
