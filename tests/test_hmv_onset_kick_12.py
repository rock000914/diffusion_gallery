import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ISOLATED = tempfile.TemporaryDirectory(prefix="dg_onset_12_")
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(Path(ISOLATED.name) / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = ISOLATED.name
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QGraphicsScene
from hmv.contracts import AudioSnapshot, EffectContext, MusicEvent, MusicEventKind
from hmv.effects import HmvEffectLayer, _IMPLEMENTED_KEYS


def snapshot(low=0.0, onset=0.0, beat=0.0, playing=True):
    return AudioSnapshot(position_ms=0, duration_ms=30000, playing=playing,
                         sub_bass=low, bass=low, onset=onset,
                         beat=beat, beat_index=1, bar_index=0)


class OnsetKick12Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.scene = QGraphicsScene()
        self.layer = HmvEffectLayer(self.scene)
        self.layer.reset()

    def tearDown(self):
        self.layer.dispose()
        self.scene.clear()

    def step(self, snap, events=()):
        self.layer._process_events(EffectContext(
            snapshot=snap, intensity=1.0, enabled={"kick_pulse": True},
            strengths={"kick_pulse": 100}), tuple(events), 0.016,
            {key: key == "kick_pulse" for key in _IMPLEMENTED_KEYS})

    def test_onset_at_threshold_triggers_kick_and_disarms_fallback(self):
        self.step(snapshot(low=0.0, onset=0.0))
        self.assertTrue(self.layer._fallback_kick_armed)
        self.step(snapshot(low=0.8, onset=0.30),
                  [MusicEvent(MusicEventKind.ONSET, 0, 0.30)])
        self.assertAlmostEqual(self.layer._kick_env, 0.30)
        self.assertFalse(self.layer._fallback_kick_armed)

    def test_weak_onset_does_not_trigger_kick(self):
        self.step(snapshot(low=0.0))
        self.step(snapshot(low=0.1, onset=0.29),
                  [MusicEvent(MusicEventKind.ONSET, 0, 0.29)])
        self.assertEqual(self.layer._kick_env, 0.0)
        self.assertEqual(self.layer._last_fallback_kick, -1.0)

    def test_real_kick_still_wins_and_onset_does_not_double_fire(self):
        self.step(snapshot(low=0.0))
        self.step(snapshot(low=0.8, onset=0.9), [
            MusicEvent(MusicEventKind.KICK, 0, 0.55),
            MusicEvent(MusicEventKind.ONSET, 0, 0.9)])
        self.assertAlmostEqual(self.layer._kick_env, 0.9)
        self.assertEqual(self.layer._last_fallback_kick, -1.0)
        self.step(snapshot(low=0.8, onset=0.95), [
            MusicEvent(MusicEventKind.ONSET, 16, 0.95)])
        self.assertEqual(self.layer._last_fallback_kick, -1.0)

    def test_accepted_onset_blocks_immediate_fallback_retrigger(self):
        self.step(snapshot(low=0.0))
        self.step(snapshot(low=0.8, onset=0.8),
                  [MusicEvent(MusicEventKind.ONSET, 0, 0.8)])
        self.step(snapshot(low=0.0, onset=0.9))
        self.assertEqual(self.layer._last_fallback_kick, -1.0)
        self.assertGreater(self.layer._kick_env, 0.0)

    def test_rearm_requires_low_below_existing_threshold(self):
        self.step(snapshot(low=0.19))
        self.assertTrue(self.layer._fallback_kick_armed)
        self.step(snapshot(low=0.20))
        self.assertTrue(self.layer._fallback_kick_armed)
        self.step(snapshot(low=0.5, onset=0.0))
        self.assertGreaterEqual(self.layer._last_fallback_kick, 0.0)
        self.assertFalse(self.layer._fallback_kick_armed)


if __name__ == "__main__":
    unittest.main()
