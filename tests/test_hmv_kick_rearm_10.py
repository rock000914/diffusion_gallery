import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QGraphicsScene

from hmv.contracts import AudioSnapshot, EffectContext, MusicEvent, MusicEventKind
from hmv.effects import HmvEffectLayer


def _snapshot(low=0.0, onset=0.0, position_ms=0):
    return AudioSnapshot(position_ms=position_ms, duration_ms=30000,
                         playing=True, sub_bass=low, bass=low,
                         onset=onset)


def _peaks(values, threshold=0.15):
    peaks = []
    for index in range(1, len(values) - 1):
        if (values[index] >= threshold and values[index] > values[index - 1]
                and values[index] >= values[index + 1]):
            peaks.append(index)
    return peaks


class HmvKickRearmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.scene = QGraphicsScene()
        self.layer = HmvEffectLayer(self.scene)
        self.active = {key: False for key in (
            "outline", "glow", "beat_zoom", "line_ripple", "distortion_ripple",
            "particles", "flash", "color_rotation", "bass_shockwave",
            "rgb_glitch", "particle_burst", "laser_sweep", "warp_tunnel",
        )}
        self.strength = 100

    def tearDown(self):
        self.layer.dispose()
        self.scene.clear()

    def _step(self, low=0.0, onset=0.0, events=()):
        dt = 0.016
        self.layer._elapsed += dt
        context = EffectContext(snapshot=_snapshot(low, onset),
                                intensity=1.0, enabled={"kick_pulse": True},
                                strengths={"kick_pulse": self.strength})
        self.layer._process_events(context, events, dt, self.active)
        return self.layer._kick_env

    def _run(self, frames, low=0.0, onset=0.0, events=()):
        return [self._step(low, onset, events) for _ in range(frames)]

    def test_real_kick_disarms_until_low_falls_below_rearm_threshold(self):
        kick = (MusicEvent(MusicEventKind.KICK, strength=0.7),)
        self._step(0.8, 0.7, kick)
        self.assertFalse(self.layer._fallback_kick_armed)
        self._run(20, low=0.8, onset=0.7)
        self.assertFalse(self.layer._fallback_kick_armed)
        values = self._run(15, low=0.8, onset=0.0)
        values.append(self.layer._kick_env)
        self.assertEqual(len(_peaks(values)), 0)
        self._step(low=0.19)
        self.assertTrue(self.layer._fallback_kick_armed)
        self._run(12)
        self._step(low=0.8, onset=0.7)
        self.assertGreater(self.layer._kick_env, 0.15)
        self.assertFalse(self.layer._fallback_kick_armed)

    def test_fallback_rearms_after_quiet_and_respects_minimum_interval(self):
        self._step(low=0.0, onset=0.0)
        self._step(low=0.8, onset=0.7)
        self.assertGreater(self.layer._kick_env, 0.15)
        self.assertFalse(self.layer._fallback_kick_armed)
        self._run(20, low=0.8, onset=0.7)
        self.assertLess(self.layer._kick_env, 0.15)
        self.layer._last_fallback_kick = self.layer._elapsed
        self._step(low=0.19)
        self._step(low=0.8, onset=0.7)
        self.assertLess(self.layer._kick_env, 0.15)
        self._run(12)
        self._step(low=0.0, onset=0.0)
        self._step(low=0.8, onset=0.7)
        self.assertGreater(self.layer._kick_env, 0.15)

    def test_real_sixteenth_events_are_never_suppressed(self):
        peaks = []
        values = [0.0]
        kick = (MusicEvent(MusicEventKind.KICK, strength=0.7),)
        for _ in range(128):
            values.append(self._step(0.8, 0.7, kick))
            values.extend(self._run(6, low=0.8, onset=0.0))
            values.extend(self._run(1, low=0.0, onset=0.0))
        values.append(self.layer._kick_env)
        values.append(self._step(low=0.0, onset=0.0))
        peaks = _peaks(values)
        self.assertEqual(len(peaks), 128)
        for index, peak in enumerate(peaks):
            self.assertLessEqual(abs(peak - (index * 8 + 1)), 1)

    def test_reset_clears_rearm_state_and_elapsed(self):
        self._step(0.8, 0.7, (MusicEvent(MusicEventKind.KICK, strength=0.7),))
        self.assertFalse(self.layer._fallback_kick_armed)
        self.layer.reset()
        self.assertTrue(self.layer._fallback_kick_armed)
        self.assertEqual(self.layer._last_fallback_kick, -1.0)
        self.assertEqual(self.layer._elapsed, 0.0)


if __name__ == "__main__":
    unittest.main()
