import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
ISOLATED = tempfile.TemporaryDirectory(prefix="dg_silent_14_")
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(Path(ISOLATED.name) / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = ISOLATED.name
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(ROOT))

from PIL import Image
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication, QGraphicsScene, QWidget
import png_viewer as pv
from hmv.contracts import AudioSnapshot, EffectContext, MusicEvent, MusicEventKind
from hmv.effects import HmvEffectLayer, _IMPLEMENTED_KEYS


def snapshot(energy=0.5, beat_index=2):
    return AudioSnapshot(position_ms=1000, duration_ms=30000, playing=True,
                         rms=energy, beat=0.8, beat_index=beat_index,
                         bar_index=0, sub_bass=0.0,
                         bass=0.5 if energy >= 0.05 else 0.0)


class _Parent(QWidget):
    def __init__(self, config):
        super().__init__()
        self._cfg = config

    def _compose_overlay(self, pixmap, path, width, height, source_ratio=1.0):
        return pixmap


class SilentBeatPulse14Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = Path(ISOLATED.name) / "images"
        folder.mkdir()
        cls.path = str(folder / "0.png")
        Image.new("RGB", (100, 80), (50, 70, 90)).save(cls.path)
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def layer(self):
        scene = QGraphicsScene()
        layer = HmvEffectLayer(scene)
        layer.reset()
        self.addCleanup(scene.clear)
        self.addCleanup(layer.dispose)
        return layer

    def test_suppression_blocks_events_resynthesis_and_phases(self):
        layer = self.layer()
        layer._process_events(EffectContext(snapshot=snapshot(), intensity=1.0,
            enabled={}, strengths={}, suppress_beat_events=True), (
                MusicEvent(MusicEventKind.BEAT, 0, 0.9),
                MusicEvent(MusicEventKind.DOWNBEAT, 0, 1.0),
                MusicEvent(MusicEventKind.KICK, 0, 0.6)), 0.016,
            {key: False for key in _IMPLEMENTED_KEYS})
        self.assertAlmostEqual(layer._beat_env, 0.0)
        self.assertAlmostEqual(layer._bar_env, 0.0)
        self.assertAlmostEqual(layer._laser_pulse, 0.0)
        self.assertGreater(layer._kick_env, 0.0)

    def test_unsuppressed_events_and_phase_still_pulse(self):
        layer = self.layer()
        context = EffectContext(snapshot=snapshot(), intensity=1.0,
                                enabled={}, strengths={})
        layer._process_events(context, (MusicEvent(
            MusicEventKind.BEAT, 0, 0.9),), 0.016,
            {key: False for key in _IMPLEMENTED_KEYS})
        self.assertGreater(layer._beat_env, 0.0)
        layer._last_beat_index = -1
        layer._last_bar_index = -1
        layer._process_events(context, (), 0.016,
            {key: False for key in _IMPLEMENTED_KEYS})
        self.assertGreater(layer._bar_env, 0.0)

    def make_viewer(self):
        config = dict(pv.HMV_PRESET_DEFAULTS)
        config.update({"ss_bgm_folder": "", "ss_voice_folder": "",
                       "ss_reactive_enabled": True})
        parent = _Parent(config)
        viewer = pv.FullViewer(parent, self.path, [self.path])
        viewer._bgm_player = Mock()
        viewer._bgm_player.playbackState.return_value = QMediaPlayer.PlaybackState.PlayingState
        viewer._bgm_player.position.return_value = 1000
        viewer._bgm_player.duration.return_value = 30000
        viewer._music_on = True
        viewer._fx_view_btn.setChecked(True)
        viewer.show()
        self.addCleanup(parent.close)
        self.addCleanup(viewer.close)
        return viewer

    def test_analyzed_silence_resets_beat_pulse_and_playing_audio_pulses(self):
        viewer = self.make_viewer()
        viewer._hmv_analysis_result = Mock()
        viewer._ss_running = lambda: True   # [v2.43.39] FX鑑賞ではパルスを止めるが本テストは通常経路
        with patch.object(viewer, "_hmv_audio_snapshot", return_value=snapshot(energy=0.01)):
            viewer._beat_pulse_started_at = 1.0
            viewer._beat_pulse_step()
            self.assertIsNone(viewer._beat_pulse_started_at)
            self.assertEqual(viewer._pix_item.scale(), 1.0)
        with patch.object(viewer, "_hmv_audio_snapshot", return_value=snapshot(energy=0.5)):
            viewer._beat_pulse_last_index = -1
            viewer._beat_pulse_step()
            self.assertIsNotNone(viewer._beat_pulse_started_at)
            self.assertEqual(len(viewer._beat_pulse_log), 1)

    def test_no_analysis_grid_fallback_keeps_pulsing(self):
        viewer = self.make_viewer()
        viewer._hmv_analysis_result = None
        viewer._ss_running = lambda: True   # [v2.43.39] FX鑑賞ではパルスを止めるが本テストは通常経路
        with patch.object(viewer, "_hmv_audio_snapshot", return_value=snapshot(energy=0.01)):
            viewer._beat_pulse_last_index = -1
            viewer._beat_pulse_step()
        self.assertEqual(len(viewer._beat_pulse_log), 1)

    def test_silent_event_filter_only_removes_beat_events(self):
        viewer = self.make_viewer()
        viewer._hmv_analysis_result = Mock()
        events = (MusicEvent(MusicEventKind.BEAT, 0, 1.0),
                  MusicEvent(MusicEventKind.DOWNBEAT, 0, 1.0),
                  MusicEvent(MusicEventKind.KICK, 0, 0.8),
                  MusicEvent(MusicEventKind.ONSET, 0, 0.8))
        with patch.object(viewer._hmv_director, "update", return_value=Mock(
                effect_multipliers={}, master_intensity=1.0)) as update, \
                patch.object(viewer._hmv_effects, "update"):
            viewer._hmv_render_snapshot(snapshot(energy=0.01), events)
            kinds = {event.kind for event in update.call_args.args[1]}
            self.assertNotIn(MusicEventKind.BEAT, kinds)
            self.assertNotIn(MusicEventKind.DOWNBEAT, kinds)
            self.assertIn(MusicEventKind.KICK, kinds)
            self.assertIn(MusicEventKind.ONSET, kinds)
            viewer._hmv_analysis_result = None
            viewer._hmv_render_snapshot(snapshot(energy=0.01), events)
            self.assertEqual(update.call_args.args[1], events)


if __name__ == "__main__":
    unittest.main()
