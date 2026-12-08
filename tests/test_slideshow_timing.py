from collections import OrderedDict
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TEMP = tempfile.TemporaryDirectory(prefix="dg_slideshow_timing_tests_")
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(Path(_TEMP.name) / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _TEMP.name

from PySide6.QtCore import QPointF
from PySide6.QtGui import QPixmap
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication, QGraphicsPixmapItem, QGraphicsScene
import png_viewer as pv


class SlideshowTimingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_commit_new_preserves_pulse_origin_without_position_drift(self):
        config = {"ss_anim_pulse_origin": "center"}
        scene = QGraphicsScene()
        item = QGraphicsPixmapItem()
        scene.addItem(item)
        viewer = SimpleNamespace(
            _audio_cfg=lambda key, default: config.get(key, default),
            _pix_item=item, _scene=scene,
            _hide_fx=Mock(), _hide_stripe=Mock(), _apply_view=Mock(),
            _sync_reactive_timer=Mock(),
        )
        viewer._pulse_origin = lambda: pv.FullViewer._pulse_origin(viewer)
        viewer._apply_pulse_origin = lambda target, width, height: \
            pv.FullViewer._apply_pulse_origin(viewer, target, width, height)
        pixmap = QPixmap(200, 100)
        expected = {
            "center": QPointF(100, 50), "top": QPointF(100, 0),
            "bottom": QPointF(100, 100), "left": QPointF(0, 50),
            "right": QPointF(200, 50),
        }
        for origin, point in expected.items():
            with self.subTest(origin=origin):
                config["ss_anim_pulse_origin"] = origin
                pv.FullViewer._commit_new(viewer, pixmap)
                self.assertEqual(item.transformOriginPoint(), point)
                item.setScale(1.1)
                self.assertEqual(item.pos(), QPointF(0, 0))
                item.setScale(1.0)

    def test_commit_new_passes_new_path_to_reactive_prepare(self):
        scene = QGraphicsScene()
        item = QGraphicsPixmapItem()
        scene.addItem(item)
        prepare = Mock()
        viewer = SimpleNamespace(
            _audio_cfg=lambda key, default: default,
            _pix_item=item, _scene=scene, _cur_path="old.png",
            _hide_fx=Mock(), _hide_stripe=Mock(), _apply_view=Mock(),
            _reactive_prepare_image=prepare,
            _sync_reactive_timer=Mock(),
        )
        viewer._pulse_origin = lambda: pv.FullViewer._pulse_origin(viewer)
        viewer._apply_pulse_origin = lambda target, width, height: \
            pv.FullViewer._apply_pulse_origin(viewer, target, width, height)
        pixmap = QPixmap(200, 100)
        pv.FullViewer._commit_new(viewer, pixmap, "new.png")
        prepare.assert_called_once_with("new.png", pixmap)
        viewer._sync_reactive_timer.assert_called_once_with(prepare_path="new.png")

    def test_sync_reactive_timer_prepares_the_explicit_new_path(self):
        timer = Mock()
        timer.isActive.return_value = False
        prepare = Mock()
        pixmap = QPixmap(200, 100)
        viewer = SimpleNamespace(
            _bgm_player=Mock(), _music_on=True, _hmv_paused=False,
            _reactive_enabled=lambda: True, _hmv_visuals_active=lambda: True,
            _ss_running=lambda: True,
            _reactive_timer=timer, _hmv_prepare_image=prepare,
            _anim_state=None, _cur_path="old.png",
            _pix_item=SimpleNamespace(pixmap=lambda: pixmap, setScale=Mock()),
            _audio_cfg=lambda key, default: False,
            _beat_pulse_timer=Mock(), _hmv_effects=Mock(),
            _beat_pulse_started_at=None, _beat_pulse_last_index=-1,
            _reset_reactive_frame=Mock(),
        )
        viewer._bgm_player.playbackState.return_value = \
            QMediaPlayer.PlaybackState.PlayingState
        pv.FullViewer._sync_reactive_timer(viewer, prepare_path="new.png")
        prepare.assert_called_once_with("new.png", pixmap)
        timer.start.assert_called_once_with()

    def test_pulse_curve_matches_decided_attack_and_decay(self):
        expected = ((0, 1.000), (10, 1.074), (20, 1.097), (35, 1.100),
                    (70, 1.068), (100, 1.049), (175, 1.021),
                    (250, 1.009), (350, 1.003))
        for elapsed_ms, scale in expected:
            self.assertAlmostEqual(pv._transition_pulse_scale(elapsed_ms, 350), scale,
                                   delta=0.0011)
        self.assertEqual(pv._transition_pulse_scale(30, 60), 1.100)
        self.assertAlmostEqual(pv._transition_pulse_scale(60, 60), 1.071653, places=6)

    def test_hmv_analysis_does_not_bypass_real_beat_schedule(self):
        timer = Mock()
        viewer = SimpleNamespace(
            _hmv_paused=False,
            _wavesync_active=True,
            _beat_slide_times=[0.0, 2.0, 4.0],
            _bgm_player=object(),
            _bgm_position_ms=lambda: 1000,
            _beat_sync_timer=timer,
            _mark_hmv_playback_started=Mock(),
            _hmv_analysis_result=object(),
        )
        pv.FullViewer._schedule_next_beat_slide(viewer)
        timer.start.assert_called_once_with(1000)

    def test_beat_timer_converts_media_delay_at_playback_rate(self):
        timer = Mock()
        viewer = SimpleNamespace(
            _hmv_paused=False,
            _wavesync_active=True,
            _beat_slide_times=[0.0, 2.0, 4.0],
            _bgm_player=object(),
            _bgm_position_ms=lambda: 1500,
            _bgm_clock_rate=1.5,
            _beat_sync_timer=timer,
            _mark_hmv_playback_started=Mock(),
        )
        pv.FullViewer._schedule_next_beat_slide(viewer)
        timer.start.assert_called_once_with(333)
        self.assertEqual(viewer._beat_slide_due_s, 2.0)

    def test_wave_sync_transition_duration_modes(self):
        config = {"ss_anim_ms": 350, "ss_anim_sync_mode": "short"}
        viewer = SimpleNamespace(
            _wavesync_active=True,
            _audio_cfg=lambda key, default: config.get(key, default),
        )
        self.assertEqual(pv.FullViewer._anim_ms(viewer), 80)
        config["ss_anim_sync_mode"] = "normal"
        self.assertEqual(pv.FullViewer._anim_ms(viewer), 350)
        config["ss_anim_sync_mode"] = "off"
        self.assertEqual(pv.FullViewer._anim_ms(viewer), 0)
        viewer._wavesync_active = False
        config["ss_anim_sync_mode"] = "off"
        self.assertEqual(pv.FullViewer._anim_ms(viewer), 350)

    def test_speed_change_reanchors_media_clock_without_position_jump(self):
        player = Mock()
        player.position.return_value = 1000
        player.playbackRate.return_value = 1.0
        player.playbackState.return_value = QMediaPlayer.PlaybackState.PlayingState
        parent = SimpleNamespace(_cfg={})
        viewer = SimpleNamespace(
            _bgm_player=player,
            _voice_player=None,
            _bgm_position_ms=Mock(return_value=1750),
            _bgm_clock_position_ms=1000,
            _bgm_clock_monotonic=10.0,
            _bgm_clock_rate=1.0,
            _bgm_clock_playing=True,
            _resync_ss=Mock(),
            parent=lambda: parent,
        )
        with patch.object(pv, "save_cfg"), patch.object(pv.time, "perf_counter", return_value=20.0):
            self.assertEqual(pv.FullViewer._set_speed(viewer, "bgm", 1.5), 1.5)
        self.assertEqual(viewer._bgm_clock_position_ms, 1750)
        self.assertEqual(viewer._bgm_clock_monotonic, 20.0)
        self.assertEqual(viewer._bgm_clock_rate, 1.5)
        self.assertTrue(viewer._bgm_clock_playing)
        player.setPlaybackRate.assert_called_once_with(1.5)
        viewer._resync_ss.assert_called_once_with()

    def test_early_beat_timer_reschedules_without_double_advance(self):
        timer = Mock()
        position = [1.99]
        viewer = SimpleNamespace(
            _hmv_paused=False,
            _wavesync_active=True,
            _beat_slide_times=[2.0, 4.0],
            _beat_slide_due_s=2.0,
            _bgm_player=object(),
            _bgm_position_ms=lambda: int(position[0] * 1000),
            _beat_sync_timer=timer,
            _mark_hmv_playback_started=Mock(),
            _next=Mock(),
        )
        viewer._schedule_next_beat_slide = lambda after_s=None: \
            pv.FullViewer._schedule_next_beat_slide(viewer, after_s)
        pv.FullViewer._on_beat_slide(viewer)
        viewer._next.assert_not_called()
        timer.start.assert_called_once_with(10)

        position[0] = 2.0
        timer.reset_mock()
        pv.FullViewer._on_beat_slide(viewer)
        viewer._next.assert_called_once_with()
        self.assertEqual(viewer._beat_slide_due_s, 4.0)
        timer.start.assert_called_once_with(2000)

    def test_start_beat_sync_recomputes_detected_slide_times(self):
        timer = Mock()
        viewer = SimpleNamespace(
            _beat_times=[0.0, 0.5, 1.0, 1.5],
            _recompute_slide_times=Mock(),
            _beat_slide_times=[0.0, 1.0, 2.0],
            _ss_job=Mock(),
            _schedule_next_beat_slide=Mock(),
            _hmv_analysis_result=object(),
        )
        viewer._ss_job.isActive.return_value = True
        self.assertTrue(pv.FullViewer._start_beat_sync(viewer))
        self.assertTrue(viewer._wavesync_active)
        viewer._recompute_slide_times.assert_called_once_with()
        viewer._ss_job.stop.assert_called_once_with()
        viewer._schedule_next_beat_slide.assert_called_once_with()

    def test_every_beat_pulse_uses_full_configured_duration_and_logs_transition_beats(self):
        class Player:
            def playbackState(self):
                return QMediaPlayer.PlaybackState.PlayingState

        viewer = SimpleNamespace(
            _bgm_player=Player(), _music_on=True, _hmv_paused=False,
            _ss_running=lambda: True, _beat_pulse_timer=Mock(),
            _beat_pulse_last_index=-1, _beat_pulse_log=[],
            _anim_state=None, _beat_pulse_started_at=None,
            _pix_item=Mock(), _hmv_effects=Mock(),
            _audio_cfg=lambda key, default: 350 if key == "ss_anim_ms" else default,
            _hmv_audio_snapshot=Mock(),
        )
        for beat_index in range(4):
            viewer._hmv_audio_snapshot.return_value = SimpleNamespace(
                beat_index=beat_index, position_ms=int(beat_index * 500))
            with patch.object(pv.time, "perf_counter", return_value=beat_index * 0.5):
                pv.FullViewer._beat_pulse_step(viewer)
            with patch.object(pv.time, "perf_counter", return_value=beat_index * 0.5 + 0.035):
                pv.FullViewer._beat_pulse_step(viewer)
            self.assertAlmostEqual(viewer._pix_item.setScale.call_args.args[0], 1.1)
        self.assertEqual([entry["beat_index"] for entry in viewer._beat_pulse_log],
                         [0, 1, 2, 3])
        viewer._anim_state = {"kind": "fade"}
        viewer._hmv_audio_snapshot.return_value = SimpleNamespace(
            beat_index=4, position_ms=2000)
        with patch.object(pv.time, "perf_counter", return_value=2.0):
            pv.FullViewer._beat_pulse_step(viewer)
        self.assertTrue(viewer._beat_pulse_log[-1]["during_transition"])
        self.assertEqual(viewer._beat_pulse_started_at, 1.5)

    def test_render_snapshot_ignores_removed_sequence_mode(self):
        effect_config = {"ss_effect_order_mode": "sequence"}
        viewer = SimpleNamespace(
            _anim_state=None, _reactive_enabled=lambda: True,
            _hmv_visuals_active=lambda: True,
            _sync_hmv_source_visibility=Mock(),
            _hmv_director=SimpleNamespace(update=lambda *args: SimpleNamespace(
                effect_multipliers={}, master_intensity=1.0)),
            _hmv_effect_config=lambda: effect_config,
            _hmv_effects=Mock(), _hmv_p2=Mock(),
            _scene_widget=SimpleNamespace(viewport=lambda: SimpleNamespace(
                width=lambda: 800, height=lambda: 600), devicePixelRatioF=lambda: 1.0),
            _effect_sequence_index=2, _reactive_intensity=lambda: 100,
            _reactive_base_view_scale=1.0,
            _audio_cfg=lambda key, default: effect_config.get(key, default),
        )
        viewer._pulse_origin = lambda: pv.FullViewer._pulse_origin(viewer)
        snapshot = SimpleNamespace(position_ms=0)
        pv.FullViewer._hmv_render_snapshot(viewer, snapshot, dt_ms=0.0)
        context = viewer._hmv_effects.update.call_args.args[0]
        # [v2.43.38] FEATURE_PROMPT_V24：ss_effect_order_mode は撤去。旧値が残っていても
        # 無視し、ランダムローテーションを適用する。sequence_mode は常に False。
        self.assertFalse(context.sequence_mode)
        self.assertEqual(context.sequence_index, 0)

    def test_transition_progress_uses_elapsed_time_not_tick_count(self):
        fx = Mock()
        finish = Mock()
        viewer = SimpleNamespace(
            _anim_state={"kind": "fade", "dur": 350, "started_at": 100.0,
                         "w": 100, "h": 100},
            _anim_timer=Mock(),
            _fx_item=fx,
            _finish_transition=finish,
        )
        with patch.object(pv.time, "perf_counter", return_value=100.175):
            pv.FullViewer._anim_step(viewer)
        self.assertAlmostEqual(fx.setOpacity.call_args.args[0], 0.5, places=3)
        finish.assert_not_called()

        with patch.object(pv.time, "perf_counter", return_value=100.4):
            pv.FullViewer._anim_step(viewer)
        self.assertEqual(fx.setOpacity.call_args.args[0], 0.0)
        finish.assert_called_once_with()

    def test_audio_clock_interpolates_playback_rate(self):
        player = Mock()
        player.position.return_value = 1000
        player.playbackRate.return_value = 1.5
        player.playbackState.return_value = QMediaPlayer.PlaybackState.PlayingState
        viewer = SimpleNamespace(
            _bgm_player=player,
            _bgm_clock_playing=True,
            _bgm_clock_monotonic=10.0,
            _bgm_clock_position_ms=1000,
            _bgm_clock_rate=1.5,
        )
        with patch.object(pv.time, "perf_counter", return_value=12.0):
            self.assertEqual(pv.FullViewer._bgm_position_ms(viewer), 4000)

    def test_detected_bpm_updates_fixed_bpm_mode(self):
        config = {"ss_bgm_bpm": 120}
        parent = SimpleNamespace(_cfg=config)
        result = SimpleNamespace(bpm=127.6, beat_times=[0.0, 0.5, 1.0])
        progress = SimpleNamespace(state=lambda stage: SimpleNamespace(status="completed"))
        viewer = SimpleNamespace(
            _bgm_queue=["song.wav"],
            _bgm_idx=0,
            _hmv_analysis_identity=lambda path: "identity",
            _hmv_analysis_cache=OrderedDict(),
            _recompute_slide_times=Mock(),
            _wavesync_enabled=lambda: False,
            parent=lambda: parent,
            _reset_reactive_frame=Mock(),
            _hmv_director=Mock(),
            _bgm_player=None,
            _reactive_offset_ms=lambda: 0,
            _hmv_init_progress=progress,
            _sync_reactive_timer=Mock(),
            _ss_running=lambda: False,
        )
        with patch.object(pv, "save_cfg") as save:
            pv.FullViewer._accept_hmv_analysis(viewer, "song.wav", result)
        self.assertEqual(config["ss_bgm_bpm"], 128)
        save.assert_called_once_with(config)

    def test_waveform_mode_keeps_configured_bpm(self):
        config = {"ss_bgm_bpm": 120}
        parent = SimpleNamespace(_cfg=config)
        result = SimpleNamespace(bpm=127.6, beat_times=[0.0, 0.5, 1.0])
        progress = SimpleNamespace(state=lambda stage: SimpleNamespace(status="completed"))
        viewer = SimpleNamespace(
            _bgm_queue=["song.wav"],
            _bgm_idx=0,
            _hmv_analysis_identity=lambda path: "identity",
            _hmv_analysis_cache=OrderedDict(),
            _recompute_slide_times=Mock(),
            _wavesync_enabled=lambda: True,
            parent=lambda: parent,
            _reset_reactive_frame=Mock(),
            _hmv_director=Mock(),
            _bgm_player=None,
            _reactive_offset_ms=lambda: 0,
            _hmv_init_progress=progress,
            _sync_reactive_timer=Mock(),
            _ss_running=lambda: False,
        )
        with patch.object(pv, "save_cfg") as save:
            pv.FullViewer._accept_hmv_analysis(viewer, "song.wav", result)
        self.assertEqual(config["ss_bgm_bpm"], 120)
        save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
