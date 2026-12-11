import json
import os
import sys
import threading
from collections import OrderedDict
from pathlib import Path
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TEMP = tempfile.TemporaryDirectory(prefix="dg_pre_hmv_tests_")
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(Path(_TEMP.name) / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _TEMP.name

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QWidget
import png_viewer as pv
from hmv.contracts import AudioSnapshot, MusicEvent, MusicEventKind
from hmv.initialization import InitializationProgress


class _DetachedWorker(QObject):
    loaded = Signal(str, object)
    failed = Signal(str, str)
    finished = Signal()

    def __init__(self):
        super().__init__()
        self.running = True
        self.cancel = Mock()
        self.wait = Mock(return_value=False)
        self.deleteLater = Mock()

    def isRunning(self):
        return self.running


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

    def test_analysis_failure_updates_status_outside_image(self):
        progress = InitializationProgress()
        progress.begin("analysis", 100)
        status = Mock()
        viewer = SimpleNamespace(
            _hmv_init_progress=progress,
            _hmv_status_lbl=status,
        )
        viewer._set_hmv_status = lambda message, error=False: \
            pv.FullViewer._set_hmv_status(viewer, message, error)
        pv.FullViewer._hmv_fail_init_stage(viewer, "analysis", "decode failed")
        self.assertEqual(progress.state("analysis").status, "failed")
        status.setText.assert_called_once_with("音声解析: decode failed")
        status.show.assert_called_once_with()

    def test_reactive_events_are_half_open_and_seeks_do_not_burst(self):
        event = MusicEvent(MusicEventKind.KICK, position_ms=100)
        snapshot = AudioSnapshot(position_ms=100, duration_ms=10000,
                                 playing=True, timestamp_monotonic=1.0)
        analysis = Mock()
        analysis.events_between.side_effect = [(event,), ()]
        player = Mock()
        player.playbackState.return_value = QMediaPlayer.PlaybackState.PlayingState
        render = Mock()
        director = Mock()
        viewer = SimpleNamespace(
            _bgm_player=player,
            _reactive_enabled=lambda: True,
            _hmv_visuals_active=lambda: True,
            _music_on=True,
            _hmv_paused=False,
            _hmv_analysis_result=analysis,
            _hmv_last_snapshot_position=0,
            _hmv_event_cursor_ms=0,
            _hmv_last_tick_ms=None,
            _hmv_director=director,
            _hmv_audio_snapshot=lambda: snapshot,
            _hmv_render_snapshot=render,
        )
        viewer._hmv_last_tick_ms = time.monotonic() * 1000.0 - 100.0
        pv.FullViewer._reactive_step(viewer)
        pv.FullViewer._reactive_step(viewer)
        self.assertEqual(analysis.events_between.call_args_list, [call(0, 101)])
        self.assertEqual(render.call_args_list[0].args[1], (event,))
        self.assertEqual(render.call_args_list[1].args[1], ())
        self.assertEqual(viewer._hmv_event_cursor_ms, 101)

        viewer._hmv_last_snapshot_position = 0
        viewer._hmv_event_cursor_ms = 0
        viewer._hmv_audio_snapshot = lambda: AudioSnapshot(
            position_ms=5000, duration_ms=10000, playing=True, timestamp_monotonic=2.0)
        analysis.events_between.side_effect = None
        analysis.events_between.return_value = ()
        pv.FullViewer._reactive_step(viewer)
        analysis.events_between.assert_called_with(5000, 5001)
        director.reset.assert_called_once_with()
        self.assertEqual(viewer._hmv_event_cursor_ms, 5001)

        director.reset.reset_mock()
        viewer._hmv_last_snapshot_position = 10000
        viewer._hmv_event_cursor_ms = 10001
        viewer._hmv_audio_snapshot = lambda: AudioSnapshot(
            position_ms=9500, duration_ms=10000, playing=True, timestamp_monotonic=3.0)
        analysis.events_between.reset_mock()
        analysis.events_between.return_value = ()
        pv.FullViewer._reactive_step(viewer)
        analysis.events_between.assert_called_once_with(9500, 9501)
        director.reset.assert_called_once_with()
        self.assertEqual(viewer._hmv_event_cursor_ms, 9501)

        viewer._hmv_last_snapshot_position = 100
        viewer._hmv_event_cursor_ms = 101
        viewer._hmv_last_tick_ms = time.monotonic() * 1000.0 - 100.0
        viewer._hmv_audio_snapshot = lambda: AudioSnapshot(
            position_ms=500, duration_ms=10000, playing=True, timestamp_monotonic=4.0)
        analysis.events_between.reset_mock()
        analysis.events_between.return_value = ()
        pv.FullViewer._reactive_step(viewer)
        analysis.events_between.assert_called_once_with(500, 501)
        self.assertEqual(viewer._hmv_event_cursor_ms, 501)

    def test_calibration_keeps_timeline_and_frame_beat_numbers_separate(self):
        import numpy as np
        from hmv.audio import AudioAnalysisResult

        frame_times = np.linspace(0.0, 1.0, 5)
        vector = lambda value: np.full(frame_times.shape, value, dtype=np.float32)
        result = AudioAnalysisResult(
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
        with patch.object(pv, "detect_bpm_details", return_value=(120.0, [0.1, 0.6])):
            calibrated = pv._calibrate_hmv_result("track.wav", result)
        self.assertEqual(calibrated.beat_numbers.shape, calibrated.beat_times.shape)
        self.assertEqual(calibrated.beat_index.shape, calibrated.frame_times.shape)
        np.testing.assert_allclose(calibrated.beat_times, [0.1, 0.6, 1.1, 1.6])
        np.testing.assert_array_equal(calibrated.beat_index, [-1, 0, 0, 1, 1])
        self.assertEqual(calibrated.tempo_regions[0].beat_count, 4)
        self.assertEqual(calibrated.events[0].beat_index, 0)

    def test_analysis_acceptance_initializes_cursor_with_reactive_offset(self):
        import numpy as np

        player = Mock()
        player.position.return_value = 1000
        progress = SimpleNamespace(state=lambda stage: SimpleNamespace(status="completed"))
        viewer = SimpleNamespace(
            _bgm_queue=["track.wav"], _bgm_idx=0, _bgm_player=player,
            _hmv_analysis_result=None, _hmv_analysis_path="",
            _hmv_analysis_identity=lambda path: None,
            _hmv_analysis_cache=OrderedDict(), _beat_times=[],
            _recompute_slide_times=Mock(), _wavesync_enabled=lambda: True,
            _reset_reactive_frame=Mock(), _hmv_director=Mock(),
            _reactive_offset_ms=lambda: 250, _hmv_init_progress=progress,
            _sync_reactive_timer=Mock(), _ss_running=lambda: True,
            _start_beat_sync=Mock(),
        )
        result = SimpleNamespace(beat_times=np.asarray([0.0, 0.5]), bpm=120.0)
        pv.FullViewer._accept_hmv_analysis(viewer, "track.wav", result)
        self.assertEqual(viewer._hmv_event_cursor_ms, 1250)
        self.assertEqual(viewer._hmv_last_snapshot_position, 1250)

    def test_partial_analysis_enables_playback_and_final_result_replaces_it(self):
        import numpy as np

        player = Mock()
        player.position.return_value = 1000
        progress = SimpleNamespace(state=lambda stage: SimpleNamespace(status="running"))
        viewer = SimpleNamespace(
            _bgm_queue=["track.wav"], _bgm_idx=0, _bgm_player=player,
            _hmv_analysis_result=None, _hmv_analysis_path="",
            _hmv_analysis_identity=lambda path: None,
            _hmv_analysis_cache=OrderedDict(), _beat_times=[],
            _recompute_slide_times=Mock(), _wavesync_enabled=lambda: True,
            _reset_reactive_frame=Mock(), _hmv_director=Mock(),
            _reactive_offset_ms=lambda: 0, _hmv_init_progress=progress,
            _hmv_show_init_update=Mock(), _hmv_complete_init_stage=Mock(),
            _sync_reactive_timer=Mock(), _ss_running=lambda: True,
            _start_beat_sync=Mock(),
        )
        unrelated = SimpleNamespace(
            beat_times=np.asarray([150.0, 150.5]), bpm=120.0, complete=False,
            duration_ms=180_000, frame_times=np.linspace(150.0, 180.0, 31),
            analyzed_ranges=((150.0, 180.0),),
        )
        pv.FullViewer._accept_hmv_analysis(viewer, "track.wav", unrelated, partial=True)
        viewer._hmv_complete_init_stage.assert_not_called()
        viewer._start_beat_sync.reset_mock()

        player.position.return_value = 120_000
        short_features = SimpleNamespace(
            beat_times=np.asarray([0.0, 0.5]), bpm=120.0, complete=False,
            duration_ms=180_000, frame_times=np.linspace(0.0, 60.0, 61),
            analyzed_ranges=((0.0, 180.0),),
        )
        pv.FullViewer._accept_hmv_analysis(viewer, "track.wav", short_features, partial=True)
        viewer._hmv_complete_init_stage.assert_not_called()
        viewer._start_beat_sync.reset_mock()
        player.position.return_value = 1000

        partial = SimpleNamespace(
            beat_times=np.asarray([0.0, 0.5]), bpm=120.0, complete=False,
            duration_ms=180_000, frame_times=np.linspace(0.0, 120.0, 121),
            analyzed_ranges=((0.0, 120.0),),
        )
        pv.FullViewer._accept_hmv_analysis(viewer, "track.wav", partial, partial=True)
        self.assertIs(viewer._hmv_analysis_result, partial)
        self.assertEqual(viewer._beat_times, [0.0, 0.5])
        self.assertFalse(viewer._hmv_analysis_cache)
        viewer._start_beat_sync.assert_called_once_with()
        viewer._hmv_complete_init_stage.assert_called_once_with(
            "analysis", "優先範囲の音声解析完了。再生開始可能",
        )

        final = SimpleNamespace(
            beat_times=np.asarray([0.0, 0.5, 1.0]), bpm=120.0, complete=True,
        )
        pv.FullViewer._accept_hmv_analysis(viewer, "track.wav", final)
        self.assertIs(viewer._hmv_analysis_result, final)
        self.assertEqual(viewer._beat_times, [0.0, 0.5, 1.0])
        self.assertFalse(viewer._hmv_analysis_cache)

    def test_analysis_worker_emits_partial_before_final_result(self):
        partial = SimpleNamespace(complete=False)
        final = SimpleNamespace(complete=True)
        delivered = []

        class Analyzer:
            def analyze(self, path, report, cancel_event, **kwargs):
                kwargs["result_callback"](partial)
                delivered.append(("final_returned", final))
                return final

        worker = pv._HmvAnalysisWorker("track.wav", priority_position_ms=0)
        worker.partial_ready.connect(lambda path, result: delivered.append(("partial", result)))
        worker.finished_ok.connect(lambda path, result: delivered.append(("finished", result)))
        with patch.object(pv, "AudioAnalysisEngine", return_value=Analyzer()), \
                patch.object(pv, "_calibrate_hmv_result", side_effect=lambda path, result: result):
            worker.run()
        self.assertEqual([kind for kind, _ in delivered], ["partial", "final_returned", "finished"])
        self.assertIs(delivered[0][1], partial)
        self.assertIs(delivered[1][1], final)
        self.assertIs(delivered[2][1], final)

    def test_unanalyzed_seek_requests_a_new_priority_region(self):
        import numpy as np

        partial = SimpleNamespace(
            complete=False, duration_ms=180_000,
            frame_times=np.linspace(0.0, 135.0, 136),
            analyzed_ranges=((0.0, 135.0),),
        )
        viewer = SimpleNamespace(
            _music_on=True, _ss_running=lambda: True,
            _bgm_queue=["track.wav"], _bgm_idx=0,
            _hmv_analysis_worker=None, _hmv_analysis_result=partial,
            _hmv_analysis_path="track.wav", _start_hmv_analysis=Mock(),
        )
        pv.FullViewer._request_hmv_analysis_priority(viewer, 90_000)
        viewer._start_hmv_analysis.assert_not_called()
        pv.FullViewer._request_hmv_analysis_priority(viewer, 130_000)
        viewer._start_hmv_analysis.assert_called_once_with("track.wav", 130_000)

        viewer._hmv_analysis_result = SimpleNamespace(
            complete=False, duration_ms=135_000,
            frame_times=np.linspace(0.0, 135.0, 136),
            analyzed_ranges=((0.0, 135.0),),
        )
        viewer._start_hmv_analysis.reset_mock()
        pv.FullViewer._request_hmv_analysis_priority(viewer, 130_000)
        viewer._start_hmv_analysis.assert_not_called()

        viewer._hmv_analysis_result = SimpleNamespace(complete=True)
        viewer._start_hmv_analysis.reset_mock()
        pv.FullViewer._request_hmv_analysis_priority(viewer, 300_000)
        viewer._start_hmv_analysis.assert_not_called()

    def test_running_priority_worker_restarts_before_lookahead_expires(self):
        worker = Mock(
            isRunning=Mock(return_value=True),
            _path="track.wav", _priority_position_ms=0,
        )
        viewer = SimpleNamespace(
            _music_on=True, _ss_running=lambda: True,
            _bgm_queue=["track.wav"], _bgm_idx=0,
            _hmv_analysis_worker=worker, _hmv_analysis_result=None,
            _hmv_analysis_path="track.wav", _start_hmv_analysis=Mock(),
        )
        pv.FullViewer._request_hmv_analysis_priority(viewer, 90_000)
        viewer._start_hmv_analysis.assert_not_called()
        pv.FullViewer._request_hmv_analysis_priority(viewer, 90_001)
        viewer._start_hmv_analysis.assert_called_once_with("track.wav", 90_001)

    def test_analysis_failure_keeps_usable_partial_result(self):
        worker = Mock()
        progress = InitializationProgress()
        progress.begin("analysis", 100)
        progress.complete_stage("analysis", "priority range ready")
        partial = SimpleNamespace(complete=False)
        viewer = SimpleNamespace(
            sender=lambda: worker, _hmv_analysis_worker=worker,
            _hmv_analysis_path="track.wav", _hmv_analysis_result=partial,
            _hmv_init_progress=progress, _hmv_fail_init_stage=Mock(),
            _set_hmv_status=Mock(), _sync_reactive_timer=Mock(),
            _ss_running=lambda: True, _resync_ss=Mock(),
        )
        pv.FullViewer._on_hmv_analysis_failed(viewer, "track.wav", "decode failed")
        self.assertIs(viewer._hmv_analysis_result, partial)
        self.assertEqual(progress.state("analysis").status, "completed")
        viewer._hmv_fail_init_stage.assert_not_called()
        viewer._resync_ss.assert_called_once_with()
        worker.deleteLater.assert_called_once_with()

    def test_audio_error_advances_to_next_track(self):
        player = Mock()
        player.errorString.return_value = "decode failed"
        viewer = SimpleNamespace(
            _audio_errors={}, _bgm_queue=["bad.wav", "good.wav"], _voice_queue=[],
            _ss_running=lambda: True, _play_bgm_current=Mock(), _play_voice_current=Mock(),
            _refresh_audio_warning=Mock(), _update_music_button=Mock(),
        )
        pv.FullViewer._on_audio_error(
            viewer, "bgm", QMediaPlayer.Error.FormatError, player)
        viewer._play_bgm_current.assert_called_once_with(advance=True)
        self.assertEqual(viewer._audio_errors["bgm"], "decode failed")

        viewer._play_bgm_current.reset_mock()
        viewer._bgm_queue = ["only.wav"]
        pv.FullViewer._on_audio_error(
            viewer, "bgm", QMediaPlayer.Error.FormatError, player)
        viewer._play_bgm_current.assert_not_called()

    def test_audio_queue_detects_external_file_changes(self):
        folder = self.root / "audio"
        folder.mkdir()
        first = folder / "a.wav"
        first.write_bytes(b"first")
        viewer = SimpleNamespace(
            _resolved_audio_folder=lambda kind: str(folder) if kind == "bgm" else "",
            _audio_cfg=lambda key, default: False if key == "ss_audio_random" else default,
            _bgm_folder=str(folder), _voice_folder="",
            _bgm_queue=[str(first)], _voice_queue=[], _bgm_idx=0, _voice_idx=0,
            _bgm_playing_path=str(first), _voice_playing_path=None,
            _audio_cycle_remaining={"bgm": [], "voice": []},
            _audio_cycle_anchor={"bgm": str(first), "voice": None},
            _reset_audio_cycle=Mock(), _refresh_audio_warning=Mock(),
        )
        viewer._scan_audio_folder = pv.FullViewer._scan_audio_folder.__get__(viewer)
        viewer._order_paths = pv.FullViewer._order_paths
        added = folder / "b.wav"
        added.write_bytes(b"second")
        changed = pv.FullViewer._sync_audio_queues(viewer)
        self.assertEqual(changed, (True, False))
        self.assertEqual(set(viewer._bgm_queue), {str(first), str(added)})
        self.assertEqual(viewer._bgm_idx, 0)
        self.assertEqual(viewer._bgm_playing_path, str(first))

        first.unlink()
        changed = pv.FullViewer._sync_audio_queues(viewer)
        self.assertEqual(changed, (True, False))
        self.assertEqual(viewer._bgm_queue, [str(added)])
        self.assertIsNone(viewer._bgm_playing_path)

    def test_stopped_media_does_not_cancel_running_slide_intent(self):
        timer = Mock()
        timer.isActive.return_value = True
        viewer = SimpleNamespace(
            _sync_reactive_timer=Mock(),
            _ss_running=lambda: True,
            _configure_hmv_slide_scheduler=Mock(),
            _current_ss_interval_ms=lambda: 33,
            _hmv_paused=False,
            _music_on=True,
            _ss_job=timer,
            _beat_sync_timer=Mock(),
        )
        pv.FullViewer._on_bgm_playback_state(viewer, QMediaPlayer.PlaybackState.StoppedState)
        timer.stop.assert_not_called()

    def test_stale_cache_reanalysis_preserves_previous_grid(self):
        path = self.root / "changed.wav"
        path.write_bytes(b"first")
        stale = object()
        previous = object()
        viewer = SimpleNamespace(
            _hmv_analysis_worker=None,
            _hmv_analysis_identity=pv.FullViewer._hmv_analysis_identity,
            _hmv_analysis_cache=OrderedDict([(str(path), ((1, 1), stale))]),
            _accept_hmv_analysis=Mock(),
            _retire_hmv_analysis_worker=Mock(),
            _hmv_analysis_result=previous,
            _hmv_analysis_path=str(path),
            _hmv_director=Mock(),
            _hmv_event_cursor_ms=0,
            _hmv_last_snapshot_position=0,
            _hmv_init_progress=SimpleNamespace(state=lambda stage: SimpleNamespace(status="completed")),
            _hmv_show_init_update=Mock(),
            _on_hmv_analysis_progress=Mock(),
            _on_hmv_analysis_partial_ready=Mock(),
            _on_hmv_analysis_ready=Mock(),
            _on_hmv_analysis_failed=Mock(),
            _on_hmv_analysis_cancelled=Mock(),
        )
        worker = Mock()
        with patch.object(pv, "_HmvAnalysisWorker", return_value=worker):
            pv.FullViewer._start_hmv_analysis(viewer, str(path))
        viewer._accept_hmv_analysis.assert_not_called()
        self.assertNotIn(str(path), viewer._hmv_analysis_cache)
        self.assertIs(viewer._hmv_analysis_result, previous)
        worker.start.assert_called_once_with()

    def test_prefetch_does_not_show_status_before_hmv_starts(self):
        status = Mock()
        viewer = SimpleNamespace(
            _paths=["a.png", "b.png"],
            _idx=0,
            _rot=0,
            _ss_running=lambda: False,
            _slide_dir=1,
            _hmv_init_started=False,
            _hmv_prefetch_accounted=False,
            _hmv_init_progress=InitializationProgress(),
            _hmv_status_lbl=status,
            _prefetch={},
            _retired_image_loaders=[],
        )
        loader = Mock()
        with patch.object(pv, "_mem_get", return_value=None), \
                patch.object(pv, "_PixmapLoader", return_value=loader):
            pv.FullViewer._prefetch_neighbors(viewer)
            pv.FullViewer._hmv_prefetch_item_done(viewer)
        status.setText.assert_not_called()
        status.show.assert_not_called()

    def test_forward_slideshow_prefetches_only_next_image(self):
        viewer = SimpleNamespace(
            _paths=["a.png", "b.png", "c.png"], _idx=1, _rot=0,
            _ss_running=lambda: True, _slide_dir=1,
            _hmv_init_started=False, _hmv_prefetch_accounted=False,
            _hmv_init_progress=InitializationProgress(),
            _hmv_status_lbl=Mock(), _prefetch={}, _retired_image_loaders=[],
        )
        loader = Mock()
        with patch.object(pv, "_mem_get", return_value=None), \
                patch.object(pv, "_PixmapLoader", return_value=loader) as constructor:
            pv.FullViewer._prefetch_neighbors(viewer)
        constructor.assert_called_once_with("c.png", 0, viewer)
        self.assertEqual(set(viewer._prefetch), {"c.png"})
        loader.start.assert_called_once_with()

    def test_forward_slideshow_wraps_fixed_filter_cycle(self):
        viewer = SimpleNamespace(
            _paths=["a.png", "b.png", "c.png"], _idx=2, _rot=0,
            _ss_running=lambda: True, _slide_dir=1, _loop_mode="loop",
            _hmv_filter_active=lambda: True,
            _hmv_init_started=False, _hmv_prefetch_accounted=False,
            _hmv_init_progress=InitializationProgress(),
            _hmv_status_lbl=Mock(), _prefetch={}, _retired_image_loaders=[],
        )
        loader = Mock()
        with patch.object(pv, "_mem_get", return_value=None), \
                patch.object(pv, "_PixmapLoader", return_value=loader) as constructor:
            pv.FullViewer._prefetch_neighbors(viewer)
        constructor.assert_called_once_with("a.png", 0, viewer)

    def test_reverse_slideshow_wraps_previous_at_first_image(self):
        viewer = SimpleNamespace(
            _paths=["a.png", "b.png", "c.png"], _idx=0, _rot=0,
            _ss_running=lambda: True, _slide_dir=-1, _loop_mode="loop",
            _hmv_init_started=False, _hmv_prefetch_accounted=False,
            _hmv_init_progress=InitializationProgress(),
            _hmv_status_lbl=Mock(), _prefetch={}, _retired_image_loaders=[],
        )
        loader = Mock()
        with patch.object(pv, "_mem_get", return_value=None), \
                patch.object(pv, "_PixmapLoader", return_value=loader) as constructor:
            pv.FullViewer._prefetch_neighbors(viewer)
        self.assertEqual([item.args[0] for item in constructor.call_args_list],
                         ["b.png", "c.png"])

    def test_random_cycle_boundary_prefetches_new_next_image(self):
        viewer = SimpleNamespace(
            _paths=["a.png", "b.png", "c.png"], _idx=2,
            _loop_mode="loop", _hmv_filter_pending=lambda: False,
            _hmv_filter_active=lambda: False,
            _manual_view_available=lambda: True,
            _randomize_image_cycle=Mock(), _prefetch_neighbors=Mock(),
            _show_image=Mock(),
        )
        pv.FullViewer._next(viewer)
        viewer._randomize_image_cycle.assert_called_once_with(current_last=True)
        viewer._prefetch_neighbors.assert_called_once_with()
        viewer._show_image.assert_called_once_with()

    def test_forward_random_cycle_does_not_prefetch_unknown_wrap_image(self):
        viewer = SimpleNamespace(
            _paths=["a.png", "b.png", "c.png"], _idx=2, _rot=0,
            _ss_running=lambda: True, _slide_dir=1, _loop_mode="loop",
            _hmv_filter_active=lambda: False,
            _hmv_init_started=False, _hmv_prefetch_accounted=False,
            _hmv_init_progress=InitializationProgress(),
            _hmv_status_lbl=Mock(), _prefetch={}, _retired_image_loaders=[],
        )
        with patch.object(pv, "_mem_get", return_value=None), \
                patch.object(pv, "_PixmapLoader") as constructor:
            pv.FullViewer._prefetch_neighbors(viewer)
        constructor.assert_not_called()

    def test_paused_viewer_prefetches_both_neighbors(self):
        viewer = SimpleNamespace(
            _paths=["a.png", "b.png", "c.png"], _idx=1, _rot=0,
            _ss_running=lambda: False, _slide_dir=1,
            _hmv_init_started=False, _hmv_prefetch_accounted=False,
            _hmv_init_progress=InitializationProgress(),
            _hmv_status_lbl=Mock(), _prefetch={}, _retired_image_loaders=[],
        )
        loader = Mock()
        with patch.object(pv, "_mem_get", return_value=None), \
                patch.object(pv, "_PixmapLoader", return_value=loader) as constructor:
            pv.FullViewer._prefetch_neighbors(viewer)
        self.assertEqual([item.args[0] for item in constructor.call_args_list],
                         ["c.png", "a.png"])
        self.assertEqual(set(viewer._prefetch), {"a.png", "c.png"})

    def test_slide_transition_delays_neighbor_prefetch(self):
        image = QImage(2, 2, QImage.Format.Format_RGBA8888)
        image.fill(QColor(10, 20, 30, 255))
        old_pixmap = Mock()
        old_pixmap.isNull.return_value = False
        pixmap_item = Mock()
        pixmap_item.pixmap.return_value = old_pixmap
        viewer = SimpleNamespace(
            _is_current_image_request=lambda *_: True,
            _busy_timer=Mock(), _load_pending_key=("new.png", 0), _pix_loader=Mock(),
            _overlay_signature=lambda path: path, _slideshow_overlay_cache={},
            parent=lambda: SimpleNamespace(), _pix_item=pixmap_item,
            _anim_enabled=lambda: False, _cur_path="old.png", _commit_new=Mock(),
            _consume_transition_suppression=Mock(return_value=False),
            _shown_once=False, _placeholder_path=None, _open_t0=None,
            _set_image_info=Mock(), _anim_state={"dur": 350},
            _ss_running=lambda: True, _prefetch_timer=Mock(), _prefetch_neighbors=Mock(),
        )
        pv.FullViewer._on_pixmap_loaded(viewer, "new.png", image, None)
        viewer._prefetch_timer.start.assert_called_once_with(400)
        viewer._prefetch_neighbors.assert_not_called()

    def test_prefetch_neon_uses_overlay_composited_image(self):
        image = QImage(2, 2, QImage.Format.Format_RGBA8888)
        image.fill(QColor(10, 20, 30, 255))
        composed_image = QImage(2, 2, QImage.Format.Format_RGBA8888)
        composed_image.fill(QColor(200, 100, 50, 255))
        composed = QPixmap.fromImage(composed_image)
        viewer = SimpleNamespace(
            _prefetch_overlay=Mock(return_value=composed),
            _prefetch_hmv_assets=Mock(),
        )
        pv.FullViewer._prefetch_slide_assets(viewer, "a.png", image)
        path, neon_image = viewer._prefetch_hmv_assets.call_args.args
        self.assertEqual(path, "a.png")
        self.assertEqual(
            neon_image.convertToFormat(QImage.Format.Format_RGBA8888), composed_image)

    def test_overlay_signature_includes_file_revision(self):
        parent = SimpleNamespace(_rating_badge_text=lambda path: "")
        viewer = SimpleNamespace(parent=lambda: parent, _rot=0)
        with patch.object(pv, "_file_cache_token", return_value="new-token"):
            signature = pv.FullViewer._overlay_signature(viewer, "a.png")
            viewer._rot = 90
            rotated = pv.FullViewer._overlay_signature(viewer, "a.png")
        self.assertEqual(signature[1], 0)
        self.assertEqual(signature[2], "new-token")
        self.assertNotEqual(signature, rotated)

    def test_hmv_asset_identity_tracks_file_and_overlay_revision(self):
        viewer = SimpleNamespace(
            _rot=0,
            _overlay_signature=Mock(side_effect=[
                ("a.png", "token1", "overlay1", ""),
                ("a.png", "token2", "overlay2", ""),
            ]),
        )
        first = pv.FullViewer._hmv_asset_identity(viewer, "a.png")
        second = pv.FullViewer._hmv_asset_identity(viewer, "a.png")
        self.assertNotEqual(first, second)

    def test_disabled_neon_config_reaches_effect_layer_before_prepare(self):
        effects = Mock()
        viewer = SimpleNamespace(
            _hmv_effect_config=lambda: {
                "ss_reactive_outline": False,
                "ss_reactive_glow": False,
            },
            _hmv_effects=effects,
            _hmv_p2=Mock(),
            _reactive_enabled=lambda: False,
            _hmv_visuals_active=lambda: True,
            _sync_hmv_source_visibility=Mock(),
        )
        pv.FullViewer._hmv_prepare_image(viewer, None, None)
        effects.set_neon_enabled.assert_called_once_with(False, False)
        effects.set_source_pixmap.assert_called_once_with(None)

    def test_failed_analysis_is_skipped_when_bgm_is_disabled(self):
        progress = InitializationProgress()
        progress.begin("analysis", 100)
        with self.assertRaises(pv.HmvInitializationError):
            progress.fail("analysis", "decode failed")
        viewer = SimpleNamespace(
            _audio_cfg=lambda key, default: False,
            _bgm_queue=[],
            _bgm_player=None,
            _hmv_init_progress=progress,
            _set_hmv_status=Mock(),
        )
        viewer._hmv_complete_init_stage = lambda stage, message="": \
            pv.FullViewer._hmv_complete_init_stage(viewer, stage, message)
        pv.FullViewer._mark_hmv_playback_started(viewer)
        self.assertEqual(progress.state("analysis").status, "completed")
        self.assertEqual(progress.state("playback").status, "completed")

    def test_failed_analysis_can_restart(self):
        path = self.root / "retry.wav"
        path.write_bytes(b"audio")
        progress = InitializationProgress()
        progress.begin("analysis", 100)
        with self.assertRaises(pv.HmvInitializationError):
            progress.fail("analysis", "decode failed")
        viewer = SimpleNamespace(
            _hmv_analysis_worker=None,
            _hmv_analysis_identity=pv.FullViewer._hmv_analysis_identity,
            _hmv_analysis_cache=OrderedDict(),
            _accept_hmv_analysis=Mock(),
            _retire_hmv_analysis_worker=Mock(),
            _hmv_analysis_result=None,
            _hmv_analysis_path="",
            _hmv_director=Mock(),
            _hmv_event_cursor_ms=0,
            _hmv_last_snapshot_position=0,
            _hmv_init_progress=progress,
            _hmv_show_init_update=Mock(),
            _on_hmv_analysis_progress=Mock(),
            _on_hmv_analysis_partial_ready=Mock(),
            _on_hmv_analysis_ready=Mock(),
            _on_hmv_analysis_failed=Mock(),
            _on_hmv_analysis_cancelled=Mock(),
        )
        worker = Mock()
        with patch.object(pv, "_HmvAnalysisWorker", return_value=worker):
            pv.FullViewer._start_hmv_analysis(viewer, str(path))
        self.assertEqual(progress.state("analysis").status, "running")
        worker.start.assert_called_once_with()

    def test_cached_analysis_recovers_failed_stage(self):
        path = self.root / "cached.wav"
        path.write_bytes(b"audio")
        identity = pv.FullViewer._hmv_analysis_identity(str(path))
        result = object()
        progress = InitializationProgress()
        progress.begin("analysis", 100)
        with self.assertRaises(pv.HmvInitializationError):
            progress.fail("analysis", "decode failed")
        viewer = SimpleNamespace(
            _hmv_analysis_worker=None,
            _hmv_analysis_identity=pv.FullViewer._hmv_analysis_identity,
            _hmv_analysis_cache=OrderedDict([(str(path), (identity, result))]),
            _hmv_init_progress=progress,
        )

        def accept(_path, _result):
            self.assertEqual(progress.state("analysis").status, "running")
            self.assertIs(_result, result)

        viewer._accept_hmv_analysis = Mock(side_effect=accept)
        pv.FullViewer._start_hmv_analysis(viewer, str(path))
        viewer._accept_hmv_analysis.assert_called_once_with(str(path), result)

    def test_empty_audio_folders_default_to_app_local_directories(self):
        with patch.object(pv, "APP_ROOT", self.root):
            for kind in ("bgm", "voice"):
                resolved = pv.resolve_audio_folder("", kind)
                self.assertEqual(resolved, str(self.root / kind))
                self.assertTrue((self.root / kind).is_dir())
            missing = str(self.root / "missing-music")
            self.assertEqual(pv.resolve_audio_folder(missing, "bgm"), missing)

    def test_default_audio_directories_exist_with_custom_or_missing_folders(self):
        default_root = self.root / "defaults"
        custom_music = self.root / "custom-music"
        custom_music.mkdir()
        with patch.object(pv, "APP_ROOT", default_root):
            self.assertEqual(pv.resolve_audio_folder(str(custom_music), "bgm"), str(custom_music))
            self.assertTrue((default_root / "bgm").is_dir())
            missing = str(self.root / "missing-voice")
            self.assertEqual(pv.resolve_audio_folder(missing, "voice"), missing)
            self.assertTrue((default_root / "voice").is_dir())

    def test_missing_audio_folders_do_not_create_warnings(self):
        viewer = SimpleNamespace(
            _audio_cfg=lambda key, default: True if key.endswith("_enabled") else default,
            _bgm_folder="", _voice_folder=str(self.root / "missing"),
            _bgm_queue=[], _voice_queue=[], _audio_errors={}, _music_on=False,
        )
        with patch.object(pv, "HAS_MULTIMEDIA", True):
            pv.FullViewer._refresh_audio_warning(viewer)
        self.assertEqual(viewer._audio_warning, "")

    def test_hmv_arm_without_audio_is_silent(self):
        viewer = SimpleNamespace(
            _music_on=False, _bgm_queue=[], _voice_queue=[],
            _audio_cfg=lambda key, default: True if key.endswith("_enabled") else default,
            _sync_audio_queues=Mock(), _update_music_button=Mock(),
        )
        with patch.object(pv, "HAS_MULTIMEDIA", True), \
                patch.object(pv.QMessageBox, "warning") as warning:
            pv.FullViewer._toggle_music(viewer)
        warning.assert_not_called()
        self.assertFalse(viewer._music_on)

    def test_bpm_autodetect_without_music_is_silent(self):
        dialog = SimpleNamespace(
            _bpm_worker=None,
            _ss_bgm_edit=Mock(), _ss_bgm_bpm_result=Mock(),
        )
        dialog._ss_bgm_edit.text.return_value = ""
        with patch.object(pv, "HAS_LIBROSA", True), \
                patch.object(pv.QMessageBox, "warning") as warning, \
                patch.object(pv.QMessageBox, "information") as information:
            pv.SettingsDialog._on_auto_detect_bpm(dialog)
        warning.assert_not_called()
        information.assert_not_called()
        dialog._ss_bgm_bpm_result.setText.assert_called_once_with(
            "解析可能な音楽ファイルがありません")

    def test_audio_random_cycles_do_not_repeat_within_a_cycle(self):
        for _ in range(20):
            viewer = SimpleNamespace(
                _bgm_queue=["a.wav", "b.wav", "c.wav", "d.wav"],
                _bgm_idx=0,
                _audio_cycle_remaining={"bgm": []},
                _audio_cycle_anchor={"bgm": None},
                _audio_cfg=lambda key, default: True,
            )
            pv.FullViewer._reset_audio_cycle(viewer, "bgm")
            indices = []
            for _ in range(12):
                viewer._bgm_idx = pv.FullViewer._advance_audio_index(viewer, "bgm")
                indices.append(viewer._bgm_idx)
            for start in range(0, 12, 4):
                self.assertEqual(set(indices[start:start + 4]), {0, 1, 2, 3})

    def test_fresh_audio_scans_randomize_the_first_track(self):
        names = ["a.wav", "b.wav", "c.wav", "d.wav"]
        for name in names:
            (self.root / name).touch()
        viewer = SimpleNamespace(
            _audio_cfg=lambda key, default: True if key == "ss_audio_random" else default,
            _order_paths=pv.FullViewer._order_paths,
        )
        first_tracks = set()
        orders = set()
        for _ in range(20):
            queue = pv.FullViewer._scan_audio_folder(viewer, str(self.root))
            self.assertEqual(set(queue), {str(self.root / name) for name in names})
            first_tracks.add(queue[0])
            orders.add(tuple(queue))
        self.assertGreaterEqual(len(first_tracks), 3)
        self.assertGreaterEqual(len(orders), 3)

    def test_grid_rows_keep_a_positive_gap_at_multiple_thumbnail_sizes(self):
        grid = pv.VirtualGrid()
        try:
            for size in (120, 240, 480):
                cell = pv._ThumbCell("gap-check.png", size, grid._canvas)
                grid._thumb_size = size
                for columns in (3, 5, 8):
                    upper_x, upper_y = grid._cell_xy(0, columns)
                    lower_x, lower_y = grid._cell_xy(columns, columns)
                    self.assertEqual(lower_x, upper_x)
                    self.assertEqual(
                        lower_y - (upper_y + cell.height()), 4)
                    self.assertGreater(lower_y, upper_y + cell.height())
        finally:
            grid.close()

    def test_reactive_timer_and_fallback_run_only_during_slideshow(self):
        player = Mock()
        player.playbackState.return_value = QMediaPlayer.PlaybackState.PlayingState
        player.position.return_value = 250
        player.duration.return_value = 10000
        timer = Mock()
        timer.isActive.return_value = False
        viewer = SimpleNamespace(
            _bgm_player=player,
            _bgm_clock_playing=False,
            _bgm_clock_monotonic=0.0,
            _bgm_clock_position_ms=0,
            _bgm_clock_rate=1.0,
            _reactive_timer=timer,
            _beat_pulse_timer=Mock(),
            _beat_pulse_started_at=None,
            _beat_pulse_last_index=-1,
            _hmv_effects=Mock(),
            _pix_item=Mock(),
            _anim_state=None,
            _ss_running=lambda: True,
            _hmv_filter_pending=lambda: False,
            _reactive_enabled=lambda: True,
            _music_on=True,
            _hmv_paused=False,
            _hmv_analysis_result=None,
            _reactive_offset_ms=lambda: 0,
            _audio_cfg=lambda key, default: 1.0 if key == "ss_bgm_speed" else default,
            _reset_reactive_frame=Mock(),
        )
        viewer._bgm_position_ms = pv.FullViewer._bgm_position_ms.__get__(viewer)
        render = Mock()
        director = Mock()
        viewer._hmv_audio_snapshot = lambda: AudioSnapshot(position_ms=250)
        viewer._hmv_render_snapshot = render
        viewer._hmv_director = director
        viewer._hmv_visuals_active = lambda: False
        pv.FullViewer._sync_reactive_timer(viewer)
        timer.start.assert_not_called()
        viewer._reset_reactive_frame.assert_called_once_with()
        pv.FullViewer._reactive_step(viewer)
        render.assert_not_called()

        viewer._hmv_visuals_active = lambda: True
        viewer._reset_reactive_frame.reset_mock()
        pv.FullViewer._sync_reactive_timer(viewer)
        timer.start.assert_called_once_with()
        snapshot = pv.FullViewer._hmv_audio_snapshot(viewer)
        self.assertEqual(snapshot.bpm, 120.0)
        self.assertEqual(snapshot.beat_index, 0)
        self.assertAlmostEqual(snapshot.beat_phase, 0.5)
        self.assertAlmostEqual(snapshot.bar_phase, 0.125)
        self.assertGreater(snapshot.beat, 0.0)

        snapshot = pv.FullViewer._hmv_audio_snapshot(viewer)
        viewer._hmv_last_tick_ms = None
        viewer._hmv_last_snapshot_position = snapshot.position_ms - 10
        viewer._hmv_event_cursor_ms = snapshot.position_ms - 10
        start = viewer._hmv_event_cursor_ms
        pv.FullViewer._reactive_step(viewer)
        rendered_snapshot = render.call_args.args[0]
        self.assertEqual(render.call_args.args[1], ())
        self.assertEqual(viewer._hmv_event_cursor_ms,
                         max(start, rendered_snapshot.position_ms + 1))

    def test_audio_restart_advances_instead_of_resetting_to_first(self):
        queue = ["a.wav", "b.wav", "c.wav", "d.wav"]
        viewer = SimpleNamespace(
            _bgm_queue=queue,
            _bgm_idx=2,
            _bgm_playing_path="c.wav",
            _voice_queue=[],
            _audio_cycle_remaining={"bgm": ["d.wav", "a.wav"]},
            _audio_cycle_anchor={"bgm": "c.wav"},
            _audio_cfg=lambda key, default: True if key == "ss_bgm_enabled" else False,
            _ensure_audio_players=Mock(),
            _sync_audio_queues=Mock(),
            _play_bgm_current=Mock(),
            _play_voice_current=Mock(),
        )
        viewer._advance_audio_index = pv.FullViewer._advance_audio_index.__get__(
            viewer)
        pv.FullViewer._start_audio_playback(viewer)
        self.assertEqual(viewer._bgm_idx, 3)
        viewer._play_bgm_current.assert_called_once_with(advance=False)
        viewer._play_voice_current.assert_not_called()

    def test_repeated_restarts_advance_bgm_and_voice_cycles(self):
        queue = ["a.wav", "b.wav", "c.wav", "d.wav"]
        for kind in ("bgm", "voice"):
            with self.subTest(kind=kind):
                played = []
                viewer = SimpleNamespace(
                    _bgm_queue=queue if kind == "bgm" else [],
                    _voice_queue=queue if kind == "voice" else [],
                    _bgm_idx=0,
                    _voice_idx=0,
                    _bgm_playing_path=queue[0] if kind == "bgm" else None,
                    _voice_playing_path=queue[0] if kind == "voice" else None,
                    _audio_cycle_remaining={"bgm": [], "voice": []},
                    _audio_cycle_anchor={"bgm": None, "voice": None},
                    _audio_cfg=lambda key, default: key == f"ss_{kind}_enabled",
                    _ensure_audio_players=Mock(),
                    _sync_audio_queues=Mock(),
                )
                viewer._reset_audio_cycle = pv.FullViewer._reset_audio_cycle.__get__(viewer)
                viewer._advance_audio_index = pv.FullViewer._advance_audio_index.__get__(viewer)
                player = Mock()
                setattr(viewer, f"_play_{kind}_current", player)
                def record_current(advance=False):
                    path = getattr(viewer, f"_{kind}_queue")[getattr(viewer, f"_{kind}_idx")]
                    setattr(viewer, f"_{kind}_playing_path", path)
                    played.append(path)

                player.side_effect = record_current
                viewer._reset_audio_cycle(kind)
                for _ in range(12):
                    pv.FullViewer._start_audio_playback(viewer)
                for start in range(0, 12, 4):
                    self.assertEqual(set(played[start:start + 4]), set(queue))
                self.assertNotEqual(played[0], queue[0])
                self.assertTrue(all(left != right for left, right in zip(played, played[1:])))

    def test_safety_inference_requires_explicit_tag(self):
        self.assertEqual(pv.infer_tag_safety([]), "unknown")
        self.assertEqual(pv.infer_tag_safety(["1girl", "blue eyes"]), "unknown")
        self.assertEqual(pv.infer_tag_safety(["safe"]), "sfw")
        self.assertEqual(pv.infer_tag_safety(["nude"]), "nsfw")
        # 両方の明示タグがある場合は従来どおりNSFWを優先する。
        self.assertEqual(pv.infer_tag_safety(["safe", "nude"]), "nsfw")

    def test_playlist_excludes_unknown_in_every_classified_mode(self):
        paths = ["sfw.png", "ordinary.png", "empty.png", "nsfw.png"]
        meta = {
            "sfw.png": {"prompt": "safe, 1girl"},
            "ordinary.png": {"prompt": "1girl, blue eyes"},
            "empty.png": {},
            "nsfw.png": {"prompt": "nude"},
        }
        expected = {
            "all": paths,
            "sfw": ["sfw.png"],
            "nsfw": ["nsfw.png"],
            "both": ["sfw.png", "nsfw.png"],
        }
        with patch.object(pv, "SAFETY_OVERRIDES", {}):
            for mode, allowed in expected.items():
                with self.subTest(mode=mode):
                    self.assertEqual(
                        pv.hmv_build_playlist(paths, meta, [], safety_mode=mode), allowed)

    def _run_grid_filter(self, mode):
        paths = ["sfw.png", "ordinary.png", "empty.png", "nsfw.png"]
        meta = {
            "sfw.png": {"prompt": "safe"},
            "ordinary.png": {"prompt": "1girl"},
            "empty.png": {},
            "nsfw.png": {"prompt": "nude"},
        }
        owner = SimpleNamespace(_cfg={"hmv_safety_mode": mode})
        with patch.object(pv.META, "snapshot", return_value=meta), \
                patch.object(pv, "SAFETY_OVERRIDES", {}):
            return pv.MainWindow._apply_grid_safety(owner, paths)

    def test_grid_filter_excludes_unknown_but_all_keeps_every_image(self):
        self.assertEqual(self._run_grid_filter("sfw"), ["sfw.png"])
        self.assertEqual(self._run_grid_filter("nsfw"), ["nsfw.png"])
        self.assertEqual(self._run_grid_filter("both"), ["sfw.png", "nsfw.png"])
        self.assertEqual(
            self._run_grid_filter("all"),
            ["sfw.png", "ordinary.png", "empty.png", "nsfw.png"])

    def test_grid_keeps_unfiltered_search_results_for_viewer_switching(self):
        paths = ["sfw.png", "ordinary.png", "nsfw.png"]
        owner = SimpleNamespace(
            _cfg={"hmv_safety_mode": "nsfw"},
            _filter_worker=object(), _grid_source_paths=[],
            _all_paths=paths, _count_lbl=Mock(), _grid=Mock(),
            _update_quality_footer=Mock(),
        )
        owner._apply_grid_safety = lambda items: pv.MainWindow._apply_grid_safety(owner, items)
        meta = {"sfw.png": {"prompt": "safe"},
                "ordinary.png": {"prompt": "1girl"},
                "nsfw.png": {"prompt": "nude"}}
        with patch.object(pv.META, "snapshot", return_value=meta), \
                patch.object(pv, "SAFETY_OVERRIDES", {}):
            pv.MainWindow._on_filter_done_guarded(owner, paths, owner._filter_worker)
        self.assertEqual(owner._grid_source_paths, paths)
        self.assertEqual(owner._filtered, ["nsfw.png"])
        owner._grid.set_images.assert_called_once_with(["nsfw.png"])

    def test_full_viewer_startup_applies_saved_safety_before_display(self):
        image = QImage(8, 8, QImage.Format.Format_RGB32)
        image.fill(QColor(40, 50, 60))
        paths = []
        meta = {}
        for name, prompt in (("sfw", "safe"), ("ordinary", "1girl"),
                             ("nsfw", "nude")):
            path = self.root / f"{name}.png"
            self.assertTrue(image.save(str(path)))
            paths.append(str(path))
            meta[str(path)] = {"prompt": prompt}
        parent = QWidget()
        parent._cfg = {"hmv_safety_mode": "nsfw"}
        parent._preload_complete = True
        parent._all_paths = paths
        viewer = pv.FullViewer(parent, paths[0], paths)
        self.assertTrue(viewer.testAttribute(pv.Qt.WidgetAttribute.WA_DeleteOnClose))
        self.assertTrue(viewer._hmv_startup_filter)
        with patch.object(pv.META, "snapshot", return_value=meta), \
                patch.object(pv.META, "peek", side_effect=lambda path: meta.get(path)), \
                patch.object(pv, "SAFETY_OVERRIDES", {}):
            QTest.qWait(60)
            for _ in range(100):
                self.app.processEvents()
                if not viewer._hmv_startup_filter and not viewer._hmv_filter_pending():
                    break
                QTest.qWait(10)
            self.assertFalse(viewer._hmv_startup_filter)
            self.assertEqual(viewer._paths, [paths[2]])
            self.assertEqual(viewer._paths[viewer._idx], paths[2])
            viewer._next()
            viewer._prev()
            self.assertEqual(viewer._paths, [paths[2]])
            self.assertEqual(viewer._paths[viewer._idx], paths[2])
            viewer._set_hmv_safety_mode("sfw")
            for _ in range(100):
                self.app.processEvents()
                if not viewer._hmv_filter_pending():
                    break
                QTest.qWait(10)
            self.assertEqual(viewer._paths, [paths[0]])
            self.assertEqual(viewer._paths[viewer._idx], paths[0])
            viewer._set_hmv_safety_mode("all")
            for _ in range(100):
                self.app.processEvents()
                if not viewer._hmv_filter_pending():
                    break
                QTest.qWait(10)
            self.assertEqual(viewer._paths, paths)
        viewer.close()
        viewer.deleteLater()
        parent.deleteLater()
        self.app.processEvents()

    def test_hmv_waiting_preserves_current_image_and_progress(self):
        pixmap = QPixmap(8, 8)
        pixmap.fill(QColor(30, 40, 50))
        item = Mock()
        item.pixmap.return_value = pixmap
        viewer = SimpleNamespace(
            _hmv_waiting_completed=25, _hmv_waiting_total=100,
            _paths=["current.png"], _idx=0, _pix_item=item,
            _info_lbl=Mock(), _seekbar=Mock(), _ss_btn=Mock(),
            _ss_running=lambda: False, _load_pixmap_async=Mock(),
        )
        pv.FullViewer._show_hmv_waiting(viewer)
        item.setPixmap.assert_not_called()
        viewer._load_pixmap_async.assert_not_called()
        viewer._ss_btn.setEnabled.assert_called_once_with(True)
        self.assertIn("25/100", viewer._info_lbl.setText.call_args.args[0])

    def test_hmv_waiting_loads_first_image_without_blanking_scene(self):
        item = Mock()
        item.pixmap.return_value = QPixmap()
        viewer = SimpleNamespace(
            _hmv_waiting_completed=0, _hmv_waiting_total=10,
            _paths=["current.png"], _idx=0, _rot=0, _pix_item=item,
            _info_lbl=Mock(), _seekbar=Mock(), _ss_btn=Mock(),
            _ss_running=lambda: False, _load_pending_key=None,
            _load_pending_seq=-1, _image_load_seq=0,
            _load_pixmap_async=Mock(),
        )
        pv.FullViewer._show_hmv_waiting(viewer)
        viewer._load_pixmap_async.assert_called_once_with("current.png")
        item.setPixmap.assert_not_called()

    def test_start_request_survives_filter_wait(self):
        viewer = SimpleNamespace(
            _hmv_start_pending=False, _hmv_init_started=True,
            _hmv_filter_active=lambda: True, _hmv_playlist_applied=True,
            _hmv_filter_pending=lambda: True, _show_hmv_waiting=Mock(),
        )
        pv.FullViewer._start_ss(viewer)
        self.assertTrue(viewer._hmv_start_pending)
        viewer._show_hmv_waiting.assert_called_once_with()

    def test_hmv_metadata_ready_accepts_fully_cached_range(self):
        parent = QWidget()
        parent._preload_complete = False
        viewer = SimpleNamespace(
            parent=lambda: parent, _hmv_source_paths=["a.png", "b.png"],
        )
        with patch.object(pv.META, "snapshot", return_value={"a.png": {}, "b.png": {}}):
            self.assertTrue(pv.FullViewer._hmv_metadata_ready(viewer))
        with patch.object(pv.META, "snapshot", return_value={"a.png": {}}):
            self.assertFalse(pv.FullViewer._hmv_metadata_ready(viewer))
        parent.deleteLater()

    def test_preload_resumes_while_full_viewer_is_visible(self):
        viewer = Mock()
        viewer.isVisible.return_value = True
        worker = Mock()
        owner = SimpleNamespace(
            _full_viewer=viewer, _preload_worker=None, _all_paths=["a.png"],
            _preload_complete=False, _scan_stats={}, _on_preload_progress=Mock(),
            _on_preload_done=Mock(),
        )
        with patch.object(pv, "PreloadWorker", return_value=worker):
            pv.MainWindow._resume_preload_after_interaction(owner)
        self.assertIs(owner._preload_worker, worker)
        worker.start.assert_called_once_with()

    def test_preload_completion_is_not_discarded_during_ai_scan(self):
        owner = SimpleNamespace(
            _quality_ai_worker=object(), _preload_complete=False,
            _set_status=Mock(), _log=Mock(), _update_model_list=Mock(),
            _full_viewer=None, _has_active_filter=lambda: False,
        )
        pv.MainWindow._on_preload_done(owner)
        self.assertTrue(owner._preload_complete)
        owner._log.assert_called_once()
        owner._set_status.assert_not_called()

    def test_voice_boost_worker_writes_audio_outside_caller(self):
        import numpy as np
        import soundfile as sf
        source = self.root / "voice.wav"
        output = self.root / "voice-boost.wav"
        audio = np.full((2205, 1), 0.4, dtype=np.float32)
        sf.write(source, audio, 22050, subtype="FLOAT")
        worker = pv.VoiceBoostWorker(str(source), 1.5, output)
        emitted = []
        worker.result_ready.connect(lambda *args: emitted.append(args))
        worker.run()
        self.assertEqual(emitted, [(str(source), str(output), True)])
        boosted, rate = sf.read(output, always_2d=True)
        self.assertEqual(rate, 22050)
        self.assertAlmostEqual(float(np.max(boosted)), 0.6, delta=0.001)

    def test_voice_boost_cache_uses_file_identity_and_lru(self):
        source = self.root / "voice-cache.wav"
        stale_output = self.root / "stale-boost.wav"
        source.write_bytes(b"first")
        stale_output.write_bytes(b"stale")
        viewer = SimpleNamespace(
            _VOICE_BOOST_CACHE_SIZE=pv.FullViewer._VOICE_BOOST_CACHE_SIZE,
            _audio_cfg=lambda key, default: 150 if key == "ss_voice_volume" else default,
            _voice_boost_cache=OrderedDict(), _voice_boost_worker=None,
            _voice_boost_pending_path=None,
        )
        viewer._remember_voice_boost_source = pv.FullViewer._remember_voice_boost_source.__get__(viewer)
        viewer._on_voice_boost_ready = pv.FullViewer._on_voice_boost_ready.__get__(viewer)
        stat = source.stat()
        old_key = f"{source}|150|{stat.st_mtime_ns}|{stat.st_size}"
        viewer._voice_boost_cache[old_key] = str(stale_output)
        viewer._voice_boost_cache[f"{source}|150"] = str(stale_output)
        source.write_bytes(b"changed voice contents")
        worker = Mock()
        with patch.object(pv, "HAS_NUMPY", True), \
                patch.object(pv, "HAS_SOUNDFILE", True), \
                patch.object(pv, "APP_DIR", self.app_dir), \
                patch.object(pv, "VoiceBoostWorker", return_value=worker):
            prepared = pv.FullViewer._prepare_voice_source(viewer, str(source))
        self.assertEqual(Path(prepared.toLocalFile()), source)
        worker.start.assert_called_once_with()
        self.assertNotEqual(worker._cache_key, old_key)
        self.assertIn(str(source.stat().st_size), worker._cache_key)

        for index in range(pv.FullViewer._VOICE_BOOST_CACHE_SIZE + 1):
            viewer._remember_voice_boost_source(f"key-{index}", f"output-{index}")
        self.assertEqual(len(viewer._voice_boost_cache), pv.FullViewer._VOICE_BOOST_CACHE_SIZE)
        self.assertNotIn("key-0", viewer._voice_boost_cache)
        self.assertIn(f"key-{pv.FullViewer._VOICE_BOOST_CACHE_SIZE}", viewer._voice_boost_cache)

    def test_randomize_never_reintroduces_unfiltered_source(self):
        viewer = SimpleNamespace(
            _hmv_filter_pending=lambda: False,
            _hmv_filter_active=lambda: True,
            _hmv_source_paths=["sfw.png", "ordinary.png", "nsfw.png"],
            _paths=["nsfw-a.png", "nsfw-b.png"],
            _idx=0, _seekbar=Mock(), _sync_hmv_slide_plan=Mock(),
        )
        pv.FullViewer._randomize_image_cycle(viewer)
        self.assertEqual(set(viewer._paths), {"nsfw-a.png", "nsfw-b.png"})
        self.assertNotIn("ordinary.png", viewer._paths)

    def test_pending_metadata_allows_manual_navigation_but_not_unfiltered_random(self):
        seekbar = Mock()
        seekbar.value.return_value = 1
        viewer = SimpleNamespace(
            _hmv_startup_filter=True, _hmv_playlist_worker=None,
            _hmv_filter_active=lambda: True, _hmv_metadata_ready=lambda: True,
            _hmv_filter_pending=lambda: (viewer._hmv_startup_filter
                                         or viewer._hmv_playlist_worker is not None),
            _paths=["sfw.png", "nsfw.png"], _idx=0, _seekbar=seekbar,
            _seek_lbl=Mock(), _info_lbl=Mock(),
            _zoom=1.0, _at_end=False, _slide_dir=1, _loop_mode="loop",
            _ss_running=lambda: False, _manual_view_override=False,
            _manual_view_available=lambda: pv.FullViewer._manual_view_available(viewer),
            _hmv_safety_mode=lambda: "all", _hmv_playlist_applied=False,
            _hmv_source_paths=["sfw.png", "ordinary.png", "nsfw.png"],
            _sync_hmv_slide_plan=Mock(),
            _show_image=Mock(), _show_hmv_waiting=Mock(),
        )
        pv.FullViewer._next(viewer)
        pv.FullViewer._prev(viewer)
        pv.FullViewer._on_seek_move(viewer, 1)
        pv.FullViewer._on_seek_release(viewer)
        self.assertEqual(viewer._idx, 1)
        self.assertEqual(viewer._show_image.call_count, 3)
        self.assertTrue(viewer._manual_view_override)
        pv.FullViewer._randomize_image_cycle(viewer)
        self.assertEqual(viewer._paths, ["sfw.png", "nsfw.png"])

        viewer._manual_view_override = False
        viewer._hmv_startup_filter = False
        viewer._hmv_playlist_worker = object()
        viewer._hmv_safety_mode = lambda: "sfw"
        viewer._hmv_playlist_applied = True
        calls = viewer._show_image.call_count
        pv.FullViewer._next(viewer)
        self.assertEqual(viewer._idx, 1)
        self.assertFalse(viewer._manual_view_override)
        self.assertEqual(viewer._show_image.call_count, calls)

        viewer._hmv_playlist_worker = None
        pv.FullViewer._next(viewer)
        self.assertEqual(viewer._idx, 0)
        self.assertTrue(viewer._manual_view_override)

    def test_reapplying_hmv_filter_blocks_manual_access_until_ready(self):
        worker = Mock()
        viewer = SimpleNamespace(
            _hmv_playlist_applied=True, _hmv_startup_filter=False,
            _hmv_playlist_worker=None, _hmv_filter_active=lambda: True,
            _hmv_metadata_ready=lambda: True, _hmv_safety_mode=lambda: "nsfw",
            _show_hmv_waiting=Mock(), _refresh_hmv_tag_summary=Mock(),
        )
        viewer._hmv_filter_pending = lambda: pv.FullViewer._hmv_filter_pending(viewer)
        viewer._manual_view_available = lambda: pv.FullViewer._manual_view_available(viewer)
        self.assertTrue(viewer._manual_view_available())
        viewer._hmv_metadata_ready = lambda: False
        pv.FullViewer._apply_hmv_playlist(viewer)
        self.assertFalse(viewer._hmv_playlist_applied)
        self.assertFalse(viewer._manual_view_available())

        viewer._hmv_metadata_ready = lambda: True
        viewer._audio_cfg = lambda key, default: key == "hmv_tag_filter"
        viewer._hmv_selected_tags = lambda: ["tag"]
        viewer._hmv_source_paths = ["sfw.png", "nsfw.png"]
        viewer._hmv_group_by_tag = lambda: False
        viewer._cancel_hmv_playlist = Mock()
        viewer._hmv_playlist_request = 3
        viewer._hmv_playlist_options = None
        with patch.object(pv, "HmvPlaylistWorker", return_value=worker), \
                patch.object(pv.META, "snapshot", return_value={}):
            pv.FullViewer._apply_hmv_playlist(viewer)
        self.assertFalse(viewer._hmv_playlist_applied)
        self.assertFalse(viewer._manual_view_available())
        worker.start.assert_called_once_with()

    def test_safety_change_immediately_refreshes_main_grid(self):
        parent = QWidget()
        parent._cfg = {"hmv_safety_mode": "sfw"}
        parent._apply_filter = Mock()
        viewer = SimpleNamespace(
            parent=lambda: parent,
            _save_hmv_option=lambda key, value: parent._cfg.__setitem__(key, value),
            _apply_hmv_playlist=Mock(return_value=True),
            _sync_hmv_filter_ui=Mock(),
        )
        pv.FullViewer._set_hmv_safety_mode(viewer, "nsfw")
        parent._apply_filter.assert_called_once_with()
        self.assertEqual(parent._cfg["hmv_safety_mode"], "nsfw")
        parent.deleteLater()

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

    def test_click_prefetch_retires_only_a_different_running_loader(self):
        previous = Mock()
        previous._path = "old.png"
        previous.isRunning.return_value = True
        owner = SimpleNamespace(
            _click_prefetch=previous,
            _click_prefetch_seq=0,
            _retire_click_prefetch=Mock(),
        )
        replacement = Mock()
        with patch.object(pv, "_mem_get", return_value=None), \
                patch.object(pv, "_PixmapLoader", return_value=replacement):
            pv.MainWindow._prefetch_full_for_open(owner, "new.png")
        owner._retire_click_prefetch.assert_called_once_with(previous)
        replacement.start.assert_called_once_with()

        same_owner = SimpleNamespace(
            _click_prefetch=previous,
            _click_prefetch_seq=1,
            _retire_click_prefetch=Mock(),
        )
        previous._path = "same.png"
        with patch.object(pv, "_mem_get", return_value=None), \
                patch.object(pv, "_PixmapLoader") as loader_class:
            pv.MainWindow._prefetch_full_for_open(same_owner, "same.png")
        same_owner._retire_click_prefetch.assert_not_called()
        loader_class.assert_not_called()

    def test_pixmap_loader_caches_and_emits_the_shared_qimage(self):
        path = self.root / "loader.png"
        image = QImage(16, 12, QImage.Format.Format_RGB32)
        image.fill(QColor(20, 40, 80))
        self.assertTrue(image.save(str(path)))
        captured = {}
        emitted = []
        loader = pv._PixmapLoader(str(path), 0)
        loader.loaded.connect(lambda _path, value: emitted.append(value))
        with patch.object(pv, "_preview_from_full_image"), \
                patch.object(pv, "_record_load"), \
                patch.object(pv, "_mem_put", side_effect=lambda key, value: captured.update(
                    key=key, value=value)):
            loader.run()
        self.assertIsInstance(captured["value"], QImage)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(captured["value"], emitted[0])

    def test_overlay_auto_apply_defers_and_coalesces_save(self):
        logo = self.root / "logo.png"
        logo.write_bytes(b"logo")
        with patch.object(pv.OverlayManager, "save") as save:
            manager = pv.OverlayManager()
            manager.tag_to_logo = {"tag": str(logo)}
            manager.auto_apply("first.png", "TAG")
            manager.auto_apply("second.png", "tag")
            save.assert_not_called()
            self.assertTrue(manager._save_timer.isActive())
            manager._save_timer.stop()
            manager._save_timer.timeout.emit()
            save.assert_called_once_with()
            manager._save_timer.stop()

    def test_settings_lock_wait_is_bounded_to_three_seconds(self):
        lock = Mock()
        lock.tryLock.return_value = False
        lock_error = pv.QLockFile.LockFailedError
        lock.error.return_value = lock_error
        lock_type = Mock(return_value=lock)
        lock_type.LockFailedError = lock_error
        with patch.object(pv, "QLockFile", lock_type):
            with self.assertRaises(OSError):
                pv._lock_settings()
        self.assertEqual(lock.tryLock.call_count, 3)

    def test_meta_cache_serializes_outside_data_lock(self):
        cache_file = self.root / "meta_cache.json"
        cache = object.__new__(pv.MetaCache)
        cache._d = {"image.png": {"mtime": 1.0}}
        cache._lock = threading.Lock()
        original_dumps = json.dumps

        def checked_dumps(*args, **kwargs):
            acquired = cache._lock.acquire(blocking=False)
            self.assertTrue(acquired)
            cache._lock.release()
            return original_dumps(*args, **kwargs)

        with patch.object(pv.MetaCache, "_CACHE_FILE", cache_file), \
                patch.object(pv, "APP_DIR", self.root), \
                patch.dict(sys.modules, {"orjson": None}), \
                patch.object(pv.json, "dumps", side_effect=checked_dumps):
            cache.save_to_disk()
        self.assertEqual(json.loads(cache_file.read_text("utf-8")), cache._d)

    def test_detached_view_loader_is_deleted_after_finished(self):
        worker = _DetachedWorker()
        worker.loaded.connect(lambda *_args: None)
        pv.FullViewer._retire_view_loader(SimpleNamespace(), worker, timeout=0)
        self.assertIn(worker, pv._DETACHED_HMV_WORKERS)
        self.assertEqual(worker.receivers("loaded()"), 0)
        worker.running = False
        worker.finished.emit()
        self.assertNotIn(worker, pv._DETACHED_HMV_WORKERS)
        worker.deleteLater.assert_called_once_with()

    def test_click_prefetch_release_uses_shared_cleanup_once(self):
        worker = _DetachedWorker()
        owner = QObject()
        owner._retired_click_prefetches = []
        owner._release_click_prefetch = lambda loader: pv.MainWindow._release_click_prefetch(
            owner, loader)
        pv.MainWindow._retire_click_prefetch(owner, worker)
        self.assertEqual(owner._retired_click_prefetches, [worker])
        worker.running = False
        worker.finished.emit()
        self.assertEqual(owner._retired_click_prefetches, [])
        self.assertNotIn(worker, pv._DETACHED_HMV_WORKERS)
        worker.deleteLater.assert_called_once_with()

    def test_lora_analysis_cancels_inside_inner_matching_loop(self):
        checks = 0

        def current(_generation):
            nonlocal checks
            checks += 1
            return checks != 7

        ready = Mock()
        viewer = SimpleNamespace(
            _lora_folder=str(self.root),
            _analysis_is_current=current,
            _results_ready=ready,
        )
        with patch.object(pv.os, "walk", return_value=[(
                str(self.root), [], ["a.safetensors", "b.safetensors"])]), \
                patch.object(pv.META, "snapshot", return_value={
                    "image.png": {"loras": ["zzz"]}}):
            pv.LoraStatsWindow._worker(viewer, 1)
        self.assertEqual(checks, 7)
        ready.emit.assert_not_called()

    def test_quality_cache_migration_merges_disk_and_removes_old_key(self):
        cache_file = self.root / "quality_cache.json"
        old_path = str(self.root / "old.png")
        new_path = str(self.root / "new.png")
        disk_cache = {
            old_path: {"score": 0.2, "label": "low"},
            "disk-only": {"score": 0.3, "label": "mid"},
        }
        cache_file.write_text(json.dumps(disk_cache), encoding="utf-8")
        viewer = SimpleNamespace(
            _ratings={},
            _quality_cache={
                old_path: {"score": 0.9, "label": "high"},
                "memory-only": {"score": 0.4, "label": "mid"},
            },
        )
        with patch.object(pv, "QUALITY_CACHE_FILE", cache_file), \
                patch.object(pv.OVERLAY, "rename_path") as rename:
            pv.MainWindow._migrate_path_data(viewer, old_path, new_path)
        expected = {
            pv._path_key(new_path): {"score": 0.9, "label": "high"},
            "disk-only": {"score": 0.3, "label": "mid"},
            "memory-only": {"score": 0.4, "label": "mid"},
        }
        self.assertEqual(viewer._quality_cache, expected)
        self.assertEqual(json.loads(cache_file.read_text(encoding="utf-8")), expected)
        rename.assert_called_once_with(old_path, new_path)

    def test_quality_cache_migration_moves_disk_only_old_key(self):
        cache_file = self.root / "quality_cache.json"
        old_path = str(self.root / "old.png")
        new_path = str(self.root / "new.png")
        unrelated = str(self.root / "unrelated.png")
        cache_file.write_text(json.dumps({
            old_path: {"score": 0.2, "label": "low"},
            new_path: {"score": 0.1, "label": "stale"},
            unrelated: {"score": 0.3, "label": "mid"},
        }), encoding="utf-8")
        viewer = SimpleNamespace(
            _ratings={},
            _quality_cache={new_path: {"score": 0.9, "label": "memory"}},
        )
        with patch.object(pv, "QUALITY_CACHE_FILE", cache_file), \
                patch.object(pv.OVERLAY, "rename_path"):
            pv.MainWindow._migrate_path_data(viewer, old_path, new_path)
        expected = {
            pv._path_key(new_path): {"score": 0.2, "label": "low"},
            pv._path_key(unrelated): {"score": 0.3, "label": "mid"},
        }
        self.assertEqual(viewer._quality_cache, expected)
        self.assertEqual(json.loads(cache_file.read_text("utf-8")), expected)


if __name__ == "__main__":
    unittest.main()
