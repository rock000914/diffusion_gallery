import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATED_ROOT = tempfile.TemporaryDirectory(prefix="dg_gpu_adapter_")
for _key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_key] = str(Path(_ISOLATED_ROOT.name) / _key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _ISOLATED_ROOT.name

from hmv.contracts import (
    EFFECT_SPECS,
    AudioSnapshot,
    EffectContext,
    MusicEvent,
    MusicEventKind,
)
from hmv.gpu_adapter import GpuFxAdapter


def _context(keys=(), strength=100, intensity=1.0, snapshot=None,
             pulse_origin="center", sequence_mode=False, sequence_index=0):
    return EffectContext(
        snapshot=snapshot if snapshot is not None else AudioSnapshot(),
        intensity=intensity,
        enabled={spec.key: spec.key in keys for spec in EFFECT_SPECS},
        strengths={key: strength for key in keys},
        pulse_origin=pulse_origin,
        sequence_mode=sequence_mode,
        sequence_index=sequence_index,
    )


class GpuFxAdapterTests(unittest.TestCase):
    def setUp(self):
        self.adapter = GpuFxAdapter()

    def test_kick_event_scales_up(self):
        context = _context(keys=("kick_pulse",),
                           snapshot=AudioSnapshot(playing=True))
        params = self.adapter.update(
            context, (MusicEvent(MusicEventKind.KICK, strength=1.0),), 16)
        self.assertGreater(params.scale, 1.05)
        self.assertLess(params.scale, 1.12)

    def test_no_events_no_scale(self):
        context = _context(keys=("kick_pulse", "beat_zoom"))
        params = self.adapter.update(context, (), 16)
        self.assertEqual(params.scale, 1.0)

    def test_beat_pulse_scale_multiplies(self):
        self.adapter.set_beat_pulse_scale(1.05)
        context = _context(keys=("kick_pulse",),
                           snapshot=AudioSnapshot(playing=True))
        params = self.adapter.update(
            context, (MusicEvent(MusicEventKind.KICK, strength=0.5),), 16)
        self.assertAlmostEqual(params.scale, 1.038 * 1.05, delta=0.01)

    def test_flash_interval_gate(self):
        keys = ("flash",)
        context = _context(keys=keys, snapshot=AudioSnapshot(playing=True))
        first = self.adapter.update(
            context, (MusicEvent(MusicEventKind.DOWNBEAT),), 16)
        self.assertGreater(first.flash, 0.10)
        self.adapter.update(context, (), 200)
        gated = self.adapter.update(
            context, (MusicEvent(MusicEventKind.DOWNBEAT),), 16)
        self.assertLess(gated.flash, 0.05)
        self.adapter.update(context, (), 400)
        retriggered = self.adapter.update(
            context, (MusicEvent(MusicEventKind.DOWNBEAT),), 16)
        self.assertGreater(retriggered.flash, 0.10)

    def test_glitch_level_follows_onset(self):
        snapshot = AudioSnapshot(playing=False, high=0.9, onset=0.9)
        context = _context(keys=("rgb_glitch",), snapshot=snapshot)
        first = self.adapter.update(context, (), 16)
        self.assertGreater(first.glitch_amt, 0.1)
        self.assertLess(first.glitch_amt, 0.5)
        params = first
        for _ in range(30):
            params = self.adapter.update(context, (), 16)
        self.assertGreater(params.glitch_amt, 0.6)

    def test_palette_advances_on_bar(self):
        snapshot = AudioSnapshot(playing=True, rms=0.8, bass=0.8, mid=0.5)
        context = _context(keys=("color_rotation",), snapshot=snapshot)
        params = self.adapter.update(
            context, (MusicEvent(MusicEventKind.DOWNBEAT),), 16)
        self.assertGreater(params.tint_mix, 0.2)
        self.assertAlmostEqual(params.tint_color[0], 0.438, delta=0.02)
        self.assertAlmostEqual(params.tint_color[1], 0.559, delta=0.02)
        self.assertAlmostEqual(params.tint_color[2], 1.0, delta=0.02)

    def test_sequence_mode_gates_to_one_effect(self):
        snapshot = AudioSnapshot(playing=True, high=0.9, onset=0.9)
        context = _context(keys=("kick_pulse", "rgb_glitch"), snapshot=snapshot,
                           sequence_mode=True, sequence_index=0)
        params = self.adapter.update(
            context, (MusicEvent(MusicEventKind.KICK, strength=1.0),), 16)
        self.assertGreater(params.scale, 1.05)
        self.assertEqual(params.glitch_amt, 0.0)

    def test_beat_flash_decays(self):
        context = _context(keys=("beat_flash",),
                           snapshot=AudioSnapshot(playing=True))
        first = self.adapter.update(
            context, (MusicEvent(MusicEventKind.BEAT),), 16)
        # P2 applies the exp(-dt*10) decay in the same frame as the event,
        # so the first frame is 0.38 * exp(-0.16), not the full 0.38.
        self.assertAlmostEqual(first.beat_flash, 0.12, delta=0.01)
        decayed = self.adapter.update(context, (), 100)
        self.assertLess(decayed.beat_flash, 0.12)
        self.assertGreater(decayed.beat_flash, 0.0)

    def test_origin_mapping(self):
        top = self.adapter.update(_context(pulse_origin="top"), (), 16)
        self.assertEqual(top.origin, (0.5, 1.0))
        left = self.adapter.update(_context(pulse_origin="left"), (), 16)
        self.assertEqual(left.origin, (0.0, 0.5))
        bottom = self.adapter.update(_context(pulse_origin="bottom"), (), 16)
        self.assertEqual(bottom.origin, (0.5, 0.0))

    def test_reset_zeroes_state(self):
        context = _context(keys=("kick_pulse", "flash"),
                           snapshot=AudioSnapshot(playing=True))
        self.adapter.update(
            context, (MusicEvent(MusicEventKind.DOWNBEAT),), 16)
        self.adapter.reset()
        params = self.adapter.update(_context(), (), 16)
        self.assertEqual(params.scale, 1.0)
        self.assertEqual(params.flash, 0.0)
        self.assertEqual(params.ripple_phase, 0.0)


if __name__ == "__main__":
    unittest.main()
