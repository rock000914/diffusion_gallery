"""P0/P1 引き継ぎ監査用の GUI 非依存回帰テスト。"""

from collections import OrderedDict
import gc
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import weakref

import numpy as np

_TEMP = tempfile.TemporaryDirectory(prefix="dg_handoff_tests_")
for _key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_key] = str(Path(_TEMP.name) / _key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _TEMP.name
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication
import png_viewer as pv
from hmv.audio import AudioAnalysisResult
from hmv.contracts import AudioSnapshot, MusicEvent, MusicEventKind
from hmv.slideshow import SlideshowEngine, SyncMode


def _analysis_result():
    frame_times = np.linspace(0.0, 1.0, 5)
    vector = lambda value: np.full(frame_times.shape, value, dtype=np.float32)
    return AudioAnalysisResult(
        duration_ms=2000,
        sample_rate=22050,
        frame_times=frame_times,
        rms=vector(0.0),
        sub_bass=vector(0.0),
        bass=vector(0.0),
        mid=vector(0.0),
        high=vector(0.0),
        spectrum=np.zeros((frame_times.size, 24), dtype=np.float32),
        onset=vector(0.0),
        beat=vector(0.0),
        beat_index=np.zeros(frame_times.size, dtype=np.int32),
        bar_index=np.zeros(frame_times.size, dtype=np.int32),
        beat_phase=vector(0.0),
        bar_phase=vector(0.0),
        section_ids=np.zeros(frame_times.size, dtype=np.int32),
        section_strength=vector(0.0),
        drop_intensity=vector(0.0),
        bpm=120.0,
        beat_origin_seconds=0.0,
        beats_per_bar=4,
        bar_offset=0,
        beat_times=np.arange(0.0, 2.0, 0.5),
        events=(MusicEvent(MusicEventKind.KICK, position_ms=500),),
    )


def _acceptance_viewer(position_ms, *, offset_ms=0, complete=True):
    player = Mock()
    player.position.return_value = position_ms
    progress = SimpleNamespace(state=lambda stage: SimpleNamespace(status="running"))
    return SimpleNamespace(
        _bgm_queue=["track.wav"],
        _bgm_idx=0,
        _bgm_player=player,
        _hmv_analysis_result=None,
        _hmv_analysis_path="",
        _hmv_analysis_identity=lambda path: None,
        _hmv_analysis_cache=OrderedDict(),
        _beat_times=[],
        _recompute_slide_times=Mock(),
        _wavesync_enabled=lambda: True,
        _reset_reactive_frame=Mock(),
        _hmv_director=Mock(),
        _reactive_offset_ms=lambda: offset_ms,
        _hmv_init_progress=progress,
        _hmv_show_init_update=Mock(),
        _hmv_complete_init_stage=Mock(),
        _sync_reactive_timer=Mock(),
        _ss_running=lambda: True,
        _start_beat_sync=Mock(),
    )


def test_calibration_rebuilds_all_beat_grid_metadata():
    result = _analysis_result()
    with patch.object(pv, "detect_bpm_details", return_value=(120.0, [0.1, 0.6])):
        calibrated = pv._calibrate_hmv_result("track.wav", result)

    np.testing.assert_allclose(calibrated.beat_times, [0.1, 0.6, 1.1, 1.6])
    assert calibrated.beat_numbers.shape == calibrated.beat_times.shape
    assert calibrated.beat_bpms.shape == calibrated.beat_times.shape
    np.testing.assert_array_equal(calibrated.beat_numbers, [0, 1, 2, 3])
    np.testing.assert_allclose(calibrated.beat_bpms, [120.0] * 4)
    assert len(calibrated.tempo_regions) == 1
    region = calibrated.tempo_regions[0]
    assert (region.start_seconds, region.end_seconds, region.beat_count) == (0.1, 1.6, 4)
    assert calibrated.events[0].beat_index == 0


def test_analysis_acceptance_uses_reactive_offset_for_cursor_and_coverage():
    viewer = _acceptance_viewer(1000, offset_ms=-250)
    result = SimpleNamespace(
        beat_times=np.asarray([0.0, 0.5]),
        bpm=120.0,
        complete=False,
        duration_ms=60_000,
        # 実 media position では 31.0s 必要だが、offset 後は 30.75s で足りる。
        frame_times=np.asarray([0.0, 30.78]),
        analyzed_ranges=((0.0, 30.8),),
    )

    pv.FullViewer._accept_hmv_analysis(viewer, "track.wav", result, partial=True)

    assert viewer._hmv_event_cursor_ms == 750
    assert viewer._hmv_last_snapshot_position == 750
    viewer._hmv_complete_init_stage.assert_called_once()


def _reactive_viewer(position_ms):
    event = MusicEvent(MusicEventKind.KICK, position_ms=120)
    result = Mock()
    result.events_between.return_value = (event,)
    player = Mock()
    player.playbackState.return_value = QMediaPlayer.PlaybackState.PlayingState
    return SimpleNamespace(
        _bgm_player=player,
        _reactive_enabled=lambda: True,
        _hmv_visuals_active=lambda: True,
        _reactive_timer=Mock(),
        _reset_reactive_frame=Mock(),
        _music_on=True,
        _hmv_paused=False,
        _hmv_analysis_result=result,
        _hmv_last_snapshot_position=100,
        _hmv_event_cursor_ms=101,
        _hmv_last_tick_ms=None,
        _hmv_director=Mock(),
        _hmv_audio_snapshot=lambda: AudioSnapshot(
            position_ms=position_ms, duration_ms=10_000,
            playing=True, speed=1.0, timestamp_monotonic=1.0),
        _hmv_render_snapshot=Mock(),
    )


def test_forward_seek_under_1000ms_rebases_instead_of_event_burst():
    viewer = _reactive_viewer(200)
    viewer._hmv_last_tick_ms = time.monotonic() * 1000.0 - 1.0

    pv.FullViewer._reactive_step(viewer)

    viewer._hmv_analysis_result.events_between.assert_called_once_with(200, 201)
    viewer._hmv_director.reset.assert_called_once_with()
    assert viewer._hmv_event_cursor_ms == 201


def test_normal_100ms_advance_does_not_rebase():
    viewer = _reactive_viewer(150)
    viewer._hmv_last_tick_ms = time.monotonic() * 1000.0 - 100.0

    pv.FullViewer._reactive_step(viewer)

    viewer._hmv_analysis_result.events_between.assert_called_once_with(101, 151)
    viewer._hmv_director.reset.assert_not_called()
    assert viewer._hmv_event_cursor_ms == 151


def _audio_error_viewer():
    viewer = SimpleNamespace(
        _audio_errors={},
        _bgm_queue=["broken.wav", "next.wav"],
        _bgm_idx=0,
        _ss_running=lambda: True,
        _refresh_audio_warning=Mock(),
        _update_music_button=Mock(),
    )
    viewer._play_bgm_current = Mock()
    return viewer


def test_media_error_advances_only_once_per_source_generation():
    viewer = _audio_error_viewer()
    player = Mock()
    player.errorString.return_value = "decode failed"

    # 同一 source/generation で errorOccurred が重複しても次曲へ進むのは一度だけ。
    pv.FullViewer._on_audio_error(
        viewer, "bgm", QMediaPlayer.Error.FormatError, player)
    pv.FullViewer._on_audio_error(
        viewer, "bgm", QMediaPlayer.Error.FormatError, player)

    viewer._play_bgm_current.assert_called_once_with(advance=True)


def _resume_viewer(*, wavesync_active=False):
    timer = Mock()
    engine = SlideshowEngine(interval_ms=1000)
    viewer = SimpleNamespace(
        _REACTIVE_INTERVAL=pv.FullViewer._REACTIVE_INTERVAL,
        _hmv_start_pending=False,
        _hmv_init_started=True,
        _hmv_filter_active=lambda: False,
        _hmv_filter_pending=lambda: False,
        _hmv_random_cycle_initialized=True,
        _manual_view_override=False,
        _hmv_paused=True,
        _music_on=False,
        _wavesync_enabled=lambda: False,
        _wavesync_active=wavesync_active,
        _beat_times=[],
        _ss_job=timer,
        _hmv_slide_engine=engine,
        _sync_hmv_slide_plan=Mock(),
        _audio_cfg=lambda key, default: 4 if key == "ss_bgm_beat" else default,
        _ss_spin=SimpleNamespace(value=lambda: 60),
        _resume_audio_playback=Mock(),
        _schedule_next_beat_slide=Mock(),
        _mark_hmv_playback_started=Mock(),
        _sync_reactive_timer=Mock(),
        _update_hmv_buttons=Mock(),
    )
    viewer._configure_hmv_slide_scheduler = pv.FullViewer._configure_hmv_slide_scheduler.__get__(viewer)
    viewer._current_ss_interval_ms = pv.FullViewer._current_ss_interval_ms.__get__(viewer)
    viewer._beat_interval_ms = pv.FullViewer._beat_interval_ms.__get__(viewer)
    return viewer


def test_bgmless_resume_rebases_timer_before_restart():
    viewer = _resume_viewer()
    scheduler = viewer._hmv_slide_engine.scheduler
    # pause 前の deadline が残っていれば、再開直後に即時発火する。
    scheduler.update(None, now=10.0)
    assert scheduler.update(None, now=12.1) is not None
    scheduler.reset()
    calls = []

    def start_timer(interval_ms):
        calls.append(("start", interval_ms))
        # timer 再開後の最初の tick は anchor 作成だけで、送らない。
        assert scheduler.update(None, now=20.0) is None

    viewer._ss_job.start.side_effect = start_timer

    pv.FullViewer._start_ss(viewer)

    assert calls == [("start", 16)]
    assert scheduler.mode is SyncMode.TIMER
    assert scheduler.update(None, now=20.5) is None
    assert scheduler.update(None, now=21.0).reason is SyncMode.TIMER
    viewer._mark_hmv_playback_started.assert_called_once_with()


def test_wavesync_resume_keeps_one_shot_path_without_timer_rebase():
    viewer = _resume_viewer(wavesync_active=True)
    viewer._configure_hmv_slide_scheduler = Mock()

    pv.FullViewer._start_ss(viewer)

    viewer._schedule_next_beat_slide.assert_called_once_with()
    viewer._configure_hmv_slide_scheduler.assert_not_called()
    viewer._ss_job.start.assert_not_called()


def test_fullviewer_close_releases_images_and_defers_worker_deletion():
    app = QApplication.instance() or QApplication([])
    viewer = pv.FullViewer(None, "", [])
    assert viewer.testAttribute(pv.Qt.WidgetAttribute.WA_DeleteOnClose)

    class StoppedWorker(QObject):
        def cancel(self):
            pass

        def isRunning(self):
            return False

    path = str(Path(_TEMP.name) / "close-test.png")
    viewer._paths = [path]
    viewer._hmv_source_paths = [path]
    pixmap = QPixmap(32, 32)
    pixmap.fill(pv.Qt.GlobalColor.red)
    viewer._pix_item.setPixmap(pixmap)
    viewer._scene.setSceneRect(0, 0, 32, 32)
    viewer._slideshow_overlay_cache[path] = pixmap
    viewer._voice_boost_cache[path] = path
    viewer._hmv_analysis_cache[path] = (None, object())
    viewer._reactive_outline_cache[path] = pixmap
    cache_key = f"__fv__{path}:test:0"
    pv._mem_put(cache_key, QImage(32, 32, QImage.Format.Format_RGB888))
    worker = StoppedWorker()
    worker_destroyed = []
    worker.destroyed.connect(lambda: worker_destroyed.append(True))
    viewer._voice_boost_worker = worker
    viewer_destroyed = []
    viewer.destroyed.connect(lambda: viewer_destroyed.append(True))
    viewer_ref = weakref.ref(viewer)
    worker_ref = weakref.ref(worker)

    assert viewer.close()
    # DeferredDelete により worker は closeEvent 内では破棄されない。
    assert not worker_destroyed
    assert cache_key not in pv._mem
    viewer = None
    worker = None
    gc.collect()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()

    assert viewer_destroyed == [True]
    assert worker_destroyed == [True]
    assert viewer_ref() is None
    assert worker_ref() is None


def load_tests(loader, tests, pattern):
    """pytest 非導入環境でも既存・追加の関数形式テストを unittest で実行する。"""
    suite = unittest.TestSuite()
    for name, test in sorted(globals().items()):
        if name.startswith("test_") and callable(test):
            suite.addTest(unittest.FunctionTestCase(test))
    return suite


if __name__ == "__main__":
    unittest.main()
