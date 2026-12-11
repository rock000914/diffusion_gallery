import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
ISOLATED = tempfile.TemporaryDirectory(prefix="dg_fx_view_11_")
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(Path(ISOLATED.name) / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = ISOLATED.name
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(ROOT))

from PIL import Image
from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication, QWidget

import png_viewer as pv
from hmv.contracts import AudioSnapshot


class _Parent(QWidget):
    def __init__(self, config):
        super().__init__()
        self._cfg = config

    def _compose_overlay(self, pixmap, path, width, height, source_ratio=1.0):
        return pixmap


class FxViewMode11Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = Path(ISOLATED.name) / "images"
        folder.mkdir()
        cls.paths = []
        for index, color in enumerate(((50, 80, 160), (150, 60, 100))):
            path = folder / f"fx_{index}.png"
            Image.new("RGB", (128, 96), color).save(path)
            cls.paths.append(str(path))
            pv._mem_put(pv._fv_cache_key(str(path), 0), QImage(str(path)))
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.config = dict(pv.HMV_PRESET_DEFAULTS)
        self.config.update({"ss_bgm_folder": "", "ss_voice_folder": "",
                            "ss_reactive_enabled": True,
                            # FX鑑賞の分離検証は CPU 経路の update 呼び出しを検査する
                            # ため、GPU 経路が追加された現在は CPU 固定で検証する
                            "fx_renderer": "cpu",
                            "fullviewer_fit_mode": "fit"})
        self.parent = _Parent(self.config)
        self.viewer = pv.FullViewer(self.parent, self.paths[0], self.paths)
        self.viewer._bgm_player = Mock()
        self.viewer._bgm_player.playbackState.return_value = QMediaPlayer.PlaybackState.PlayingState
        self.viewer._bgm_player.position.return_value = 0
        self.viewer._bgm_player.duration.return_value = 60000
        self.viewer._music_on = True
        self.viewer.show()
        self.app.processEvents()

    def tearDown(self):
        self.viewer.close()
        self.parent.close()
        self.app.processEvents()

    def test_mode_freezes_slides_keeps_hmv_active_and_restores_running(self):
        self.viewer._start_ss()
        for _ in range(100):
            self.app.processEvents()
            if self.viewer._cur_path == self.paths[0]:
                break
        self.assertEqual(self.viewer._cur_path, self.paths[0])
        self.viewer._bgm_player = Mock()
        self.viewer._bgm_player.playbackState.return_value = QMediaPlayer.PlaybackState.PlayingState
        self.viewer._bgm_player.position.return_value = 0
        self.viewer._bgm_player.duration.return_value = 60000
        self.viewer._sync_reactive_timer()
        self.assertTrue(self.viewer._ss_running())
        self.viewer._fx_view_btn.setChecked(True)
        self.assertFalse(self.viewer._ss_running())
        self.assertFalse(self.viewer._ss_job.isActive())
        self.assertTrue(self.viewer._reactive_enabled())
        self.assertTrue(self.viewer._hmv_visuals_active())
        self.assertTrue(self.viewer._reactive_timer.isActive())
        self.assertFalse(self.viewer._beat_pulse_timer.isActive())   # [v2.43.39] FX鑑賞では毎拍グリッドパルスを止める
        self.viewer._hmv_slide_step()
        self.viewer._on_beat_slide()
        self.assertEqual(self.viewer._cur_path, self.paths[0])
        self.viewer._fx_view_btn.setChecked(False)
        self.assertTrue(self.viewer._ss_running())

    def test_mode_restores_stopped_state_and_never_writes_config(self):
        before = dict(self.config)
        self.viewer._bgm_player.playbackState.return_value = QMediaPlayer.PlaybackState.StoppedState
        with patch.object(self.viewer, "_start_audio_playback") as start_audio, \
                patch.object(self.viewer, "_stop_audio_playback") as stop_audio:
            self.viewer._fx_view_btn.setChecked(True)
            start_audio.assert_called_once_with()
            stop_audio.assert_not_called()
            self.viewer._fx_view_btn.setChecked(False)
            stop_audio.assert_called_once_with()
        self.assertFalse(self.viewer._ss_running())
        self.assertEqual(self.config, before)
        self.viewer.close()
        self.viewer = pv.FullViewer(self.parent, self.paths[0], self.paths)
        self.assertFalse(self.viewer._fx_view_mode)

    def test_manual_navigation_works_and_every_effect_is_isolated(self):
        self.viewer._fx_view_btn.setChecked(True)
        self.viewer._next()
        # [v2.43.49] image load completion is async; pump until shown
        # (same pattern as test_mode_freezes... above). Without this the
        # assert races the loader when another fx test ran before it.
        for _ in range(100):
            self.app.processEvents()
            if self.viewer._cur_path == self.paths[1]:
                break
        self.assertEqual(self.viewer._cur_path, self.paths[1])
        for index, spec in enumerate(pv.EFFECT_SPECS):
            self.viewer._fx_view_index = index
            self.viewer._sync_fx_view_controls()
            self.assertEqual(self.viewer._fx_analyzing_lbl.text(),
                             self.viewer._fx_analysis_indicator_text())
            with patch.object(self.viewer._hmv_effects, "update") as effect_update, \
                    patch.object(self.viewer._hmv_p2, "update") as p2_update:
                self.viewer._hmv_render_snapshot(AudioSnapshot(playing=True))
                enabled = effect_update.call_args.args[0].enabled
                self.assertEqual({key for key, value in enabled.items() if value}, {spec.key})
                self.assertEqual(p2_update.call_args.args[0].enabled, enabled)
        self.viewer._fx_next_btn.click()
        self.assertEqual(self.viewer._fx_view_index, 0)
        self.viewer._fx_prev_btn.click()
        self.assertEqual(self.viewer._fx_view_index, len(pv.EFFECT_SPECS) - 1)

    def test_fx_combo_selects_effect_and_buttons_stay_in_sync(self):
        # [v2.43.49] V38 M: dropdown over all effects, immediate switch,
        # buttons remain and the dropdown follows button cycling.
        # [v2.43.50] V38 Part5 S: rows are grouped under category
        # headings (10 heading rows + 39 effect rows).
        self.viewer._fx_view_btn.setChecked(True)
        combo = self.viewer._fx_combo
        effect_rows = [i for i in range(combo.count())
                       if combo.itemData(i) is not None]
        heading_rows = [i for i in range(combo.count())
                        if combo.itemData(i) is None]
        self.assertEqual(len(effect_rows), len(pv.EFFECT_SPECS))
        self.assertEqual(len(heading_rows), len(pv.EFFECT_CATEGORIES))
        self.assertTrue(combo.isVisible())
        combo.setCurrentIndex(combo.findData(pv.EFFECT_SPECS[5].key))
        self.app.processEvents()
        self.assertEqual(self.viewer._fx_view_index, 5)
        self.assertEqual(self.viewer._fx_view_effect_key(),
                         pv.EFFECT_SPECS[5].key)
        self.assertEqual(self.viewer._fx_analyzing_lbl.text(),
                         self.viewer._fx_analysis_indicator_text())
        self.viewer._fx_next_btn.click()
        self.assertEqual(self.viewer._fx_view_index, 6)
        self.assertEqual(combo.currentData(), pv.EFFECT_SPECS[6].key)
        self.viewer._fx_prev_btn.click()
        self.viewer._fx_prev_btn.click()
        self.assertEqual(self.viewer._fx_view_index, 4)
        self.assertEqual(combo.currentData(), pv.EFFECT_SPECS[4].key)

    def test_fx_indicator_and_combo_widths_are_fixed(self):
        # [v2.43.58] V48 #2: the name label is replaced by the fixed
        # 79px analyzing indicator; combo/indicator widths never change
        # with the selected effect, so neighbouring buttons do not move.
        self.viewer._fx_view_btn.setChecked(True)
        self.app.processEvents()
        name_w = self.viewer._fx_analyzing_lbl.width()
        combo_w = self.viewer._fx_combo.width()
        self.assertEqual(name_w, 79)
        longest = max(range(len(pv.EFFECT_SPECS)),
                      key=lambda i: len(pv.EFFECT_SPECS[i].label))
        for index in (0, longest, len(pv.EFFECT_SPECS) - 1, 3):
            self.viewer._fx_view_index = index
            self.viewer._sync_fx_view_controls()
            self.app.processEvents()
            self.assertEqual(self.viewer._fx_analyzing_lbl.width(), name_w)
            self.assertEqual(self.viewer._fx_combo.width(), combo_w)

    def test_settings_dialog_initial_height(self):
        # [v2.43.49] V38 L: taller initial size (was capped at 480/820).
        dialog = pv.SettingsDialog(self.parent, self.config, [".png"], "loop")
        try:
            self.assertGreaterEqual(dialog.height(), 600)
            self.assertGreaterEqual(dialog.width(), 720)
        finally:
            dialog.close()

    def test_settings_overall_strength_slider_saves(self):
        # [v2.43.50] V38 Part5 T: overall-strength slider 0-200%
        # (default 100%) persisted under ss_overall_strength.
        dialog = pv.SettingsDialog(self.parent, self.config, [".png"], "loop")
        try:
            slider = dialog._ss_overall_strength
            self.assertEqual(slider.minimum(), 0)
            self.assertEqual(slider.maximum(), 200)
            self.assertEqual(slider.value(), 100)
            self.assertEqual(dialog._ss_overall_value.text(), "100%")
            slider.setValue(150)
            self.app.processEvents()
            self.assertEqual(dialog._ss_overall_value.text(), "150%")
            dialog._save()
            self.assertEqual(dialog._cfg["ss_overall_strength"], 150)
        finally:
            dialog.close()

    def test_pool_row_visibility_preserves_checks(self):
        self.config.update({"ss_anim_type": "fade", "ss_anim_pool": ["slide_lr"]})
        dialog = pv.SettingsDialog(self.parent, self.config, [".png"], "loop")
        dialog.show()
        self.app.processEvents()
        try:
            self.assertTrue(dialog._ss_anim_pool_widget.isHidden())
            self.assertFalse(dialog._ss_anim_pool_label.isVisible())
            dialog._ss_anim_type.setCurrentIndex(dialog._ss_anim_type.findData("random"))
            self.assertFalse(dialog._ss_anim_pool_widget.isHidden())
            self.assertFalse(dialog._ss_anim_pool_label.isHidden())
            self.assertTrue(dialog._ss_anim_pool_boxes["slide_lr"].isChecked())
            dialog._ss_anim_type.setCurrentIndex(dialog._ss_anim_type.findData("fade"))
            self.assertTrue(dialog._ss_anim_pool_widget.isHidden())
            dialog._ss_anim_type.setCurrentIndex(dialog._ss_anim_type.findData("random"))
            self.assertTrue(dialog._ss_anim_pool_boxes["slide_lr"].isChecked())
        finally:
            dialog.close()


if __name__ == "__main__":
    unittest.main()

