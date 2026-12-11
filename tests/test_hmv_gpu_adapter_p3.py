import math
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATED_ROOT = tempfile.TemporaryDirectory(prefix="dg_gpu_adapter_p3_")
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
from hmv.gpu_adapter import (
    GPU_EFFECT_KEYS,
    PHASE3_EFFECT_KEYS,
    GpuFxAdapter,
)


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


def _playing():
    return AudioSnapshot(playing=True)


class GpuFxAdapterPhase3Tests(unittest.TestCase):
    def setUp(self):
        self.adapter = GpuFxAdapter()

    def test_phase3_keys_are_in_app_facing_set(self):
        # Phase 3B + V24: all 23 effects are app-facing GPU keys now.
        self.assertEqual(len(GPU_EFFECT_KEYS), 39)   # [v2.43.49] V38 D: kaleidoscope removed (40 -> 39)
        self.assertEqual(len(PHASE3_EFFECT_KEYS), 3)
        for key in PHASE3_EFFECT_KEYS:
            self.assertIn(key, GPU_EFFECT_KEYS)

    def test_arc_idle_without_events(self):
        context = _context(keys=("electric_arc",), snapshot=_playing())
        params = self.adapter.update(context, (), 16)
        self.assertEqual(params.arc_opacity, 0.0)
        self.assertEqual(params.arc_energy, 0.0)

    def test_arc_triggers_on_onset_and_decays(self):
        context = _context(keys=("electric_arc",), snapshot=_playing())
        first = self.adapter.update(
            context, (MusicEvent(MusicEventKind.ONSET, strength=0.8),), 16)
        self.assertGreater(first.arc_opacity, 0.8)
        self.assertLessEqual(first.arc_opacity, 0.90)
        second = self.adapter.update(context, (), 16)
        ratio = second.arc_energy / first.arc_energy
        self.assertAlmostEqual(ratio, math.exp(-7.0 * 0.016), delta=0.01)
        self.assertLess(second.arc_opacity, first.arc_opacity)

    def test_arc_opacity_scales_with_strength(self):
        context = _context(keys=("electric_arc",), strength=50,
                           snapshot=_playing())
        params = self.adapter.update(
            context, (MusicEvent(MusicEventKind.DROP, strength=1.0),), 16)
        self.assertAlmostEqual(params.arc_opacity,
                               params.arc_energy * 0.5, delta=0.01)

    def test_particles_spawn_on_beat(self):
        context = _context(keys=("particles",), snapshot=_playing())
        params = self.adapter.update(
            context, (MusicEvent(MusicEventKind.BEAT, strength=0.9),), 16)
        self.assertGreaterEqual(len(params.particles), 20)
        self.assertLessEqual(len(params.particles), 28)
        for entry in params.particles:
            self.assertEqual(len(entry), 7)
            self.assertGreaterEqual(entry[2], 0.010)   # diameter range
            self.assertLessEqual(entry[2], 0.023)      # (ambient sizes)
            self.assertGreater(entry[6], 0.5)          # alpha near full

    def test_particle_burst_spawns_more_on_drop(self):
        context = _context(keys=("particle_burst",), snapshot=_playing())
        params = self.adapter.update(
            context, (MusicEvent(MusicEventKind.DROP, strength=1.0),), 16)
        self.assertGreaterEqual(len(params.particles), 38)
        self.assertLessEqual(len(params.particles), 46)

    def test_particles_cap_at_96(self):
        context = _context(keys=("particles",), snapshot=_playing())
        params = None
        for _ in range(6):
            params = self.adapter.update(
                context,
                (MusicEvent(MusicEventKind.BEAT, strength=0.9),), 16)
            self.assertLessEqual(len(params.particles), 96)
        self.assertEqual(len(params.particles), 96)

    def test_particles_expire_after_life(self):
        context = _context(keys=("particles",), snapshot=_playing())
        self.adapter.update(
            context, (MusicEvent(MusicEventKind.BEAT, strength=0.9),), 16)
        params = self.adapter.update(context, (), 800)
        self.assertEqual(params.particles, ())

    def test_particles_retire_when_disabled(self):
        context = _context(keys=("particles",), snapshot=_playing())
        self.adapter.update(
            context, (MusicEvent(MusicEventKind.BEAT, strength=0.9),), 16)
        params = self.adapter.update(_context(snapshot=_playing()), (), 16)
        self.assertEqual(params.particles, ())

    def test_particle_alpha_fades_with_age(self):
        context = _context(keys=("particles",), snapshot=_playing())
        first = self.adapter.update(
            context, (MusicEvent(MusicEventKind.BEAT, strength=0.9),), 0)
        alpha0 = first.particles[0][6]
        later = self.adapter.update(context, (), 300)
        self.assertGreater(len(later.particles), 0)
        self.assertLess(later.particles[0][6], alpha0)
        self.assertGreater(later.particles[0][6], 0.0)

    def test_particle_ballistic_motion(self):
        # Second difference of the position over equal steps isolates
        # the acceleration: x has none, y has gravity (0.015 short/s^2
        # for ambient particles, y down).
        context = _context(keys=("particles",), snapshot=_playing())
        p0 = self.adapter.update(
            context, (MusicEvent(MusicEventKind.BEAT, strength=0.9),), 0)
        p1 = self.adapter.update(context, (), 100)
        p2 = self.adapter.update(context, (), 100)
        x0, y0 = p0.particles[0][0], p0.particles[0][1]
        x1, y1 = p1.particles[0][0], p1.particles[0][1]
        x2, y2 = p2.particles[0][0], p2.particles[0][1]
        self.assertAlmostEqual(x2 - 2 * x1 + x0, 0.0, delta=1e-6)
        self.assertAlmostEqual(y2 - 2 * y1 + y0, 0.015 * 0.01, delta=1e-6)

    def test_reset_clears_phase3_state(self):
        context = _context(keys=("particles", "electric_arc"),
                           snapshot=_playing())
        self.adapter.update(
            context,
            (MusicEvent(MusicEventKind.BEAT, strength=0.9),
             MusicEvent(MusicEventKind.ONSET, strength=0.8)), 16)
        self.adapter.reset()
        params = self.adapter.update(context, (), 16)
        self.assertEqual(params.particles, ())
        self.assertEqual(params.arc_opacity, 0.0)


if __name__ == "__main__":
    unittest.main()
