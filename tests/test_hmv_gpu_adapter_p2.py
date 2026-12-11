import math
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATED_ROOT = tempfile.TemporaryDirectory(prefix="dg_gpu_adapter_p2_")
for _key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_key] = str(Path(_ISOLATED_ROOT.name) / _key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _ISOLATED_ROOT.name

from hmv.contracts import (
    EFFECT_SPECS,
    AudioSnapshot,
    EffectContext,
    MusicEvent,
    MusicEventKind,
    hue_rgb,
    outline_hue,
)
from hmv.gpu_adapter import (
    GPU_EFFECT_KEYS,
    PHASE2_EFFECT_KEYS,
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


class GpuFxAdapterPhase2Tests(unittest.TestCase):
    def setUp(self):
        self.adapter = GpuFxAdapter()

    def test_phase2_keys_are_in_app_facing_set(self):
        # Phase 2B integration: the Phase 2A graphic effects are now
        # accepted by the app path decision.
        self.assertEqual(len(GPU_EFFECT_KEYS), 39)   # [v2.43.49] V38 D: kaleidoscope removed (40 -> 39)
        self.assertEqual(len(PHASE2_EFFECT_KEYS), 8)
        for key in PHASE2_EFFECT_KEYS:
            self.assertIn(key, GPU_EFFECT_KEYS)

    def test_line_ripple_flow_follows_audio(self):
        # [v2.43.46] V32 #1: flowing neon lines replace the ring waves.
        loud = AudioSnapshot(playing=True, mid=0.9, high=0.9)
        context = _context(keys=("line_ripple",), snapshot=loud)
        first = self.adapter.update(context, (), 16)
        second = self.adapter.update(context, (), 160)
        phase1, strength1, energy1 = first.line_flow
        phase2, strength2, _ = second.line_flow
        self.assertGreater(strength1, 0.5)
        self.assertGreater(phase2, phase1)          # the flow advances
        self.assertGreater(energy1, 0.5)

    def test_line_ripple_settles_in_silence(self):
        loud = AudioSnapshot(playing=True, mid=0.9, high=0.9)
        quiet = AudioSnapshot(playing=True)
        self.adapter.update(_context(keys=("line_ripple",), snapshot=loud), (), 16)
        # [v2.43.48] V37 #3: a 0.30 s release - after 120 silent frames the
        # lines must be gone.
        params = None
        for _ in range(120):
            params = self.adapter.update(
                _context(keys=("line_ripple",), snapshot=quiet), (), 16)
        self.assertLess(params.line_flow[1], 0.01)

    def test_shockwave_spawns_on_kick_and_caps(self):
        context = _context(keys=("bass_shockwave",),
                           snapshot=AudioSnapshot(playing=True))
        params = None
        for _ in range(5):
            params = self.adapter.update(
                context, (MusicEvent(MusicEventKind.KICK, strength=1.0),), 16)
        self.assertLessEqual(len(params.shock_waves), 6)
        self.assertGreater(len(params.shock_waves), 0)

    def test_spectrum_synth_levels_follow_bass(self):
        snapshot = AudioSnapshot(playing=True, sub_bass=0.9, bass=0.9,
                                 mid=0.2, high=0.1, rms=0.5)
        context = _context(keys=("spectrum",), snapshot=snapshot)
        params = None
        for _ in range(30):
            params = self.adapter.update(context, (), 16)
        self.assertEqual(len(params.spectrum), 24)
        self.assertGreater(params.spectrum[0], 0.3)
        self.assertGreater(params.spectrum_opacity, 0.5)

    def test_spectrum_measured_levels_pass_through(self):
        measured = tuple(0.02 * i for i in range(24))
        snapshot = AudioSnapshot(playing=True, spectrum=measured)
        context = _context(keys=("spectrum",), snapshot=snapshot)
        params = None
        for _ in range(30):  # let the tau=0.055 rising smoothing settle
            params = self.adapter.update(context, (), 16)
        for got, want in zip(params.spectrum, measured):
            self.assertAlmostEqual(got, want, delta=0.01)

    def test_spectrum_silent_snapshot_hides_bars(self):
        context = _context(keys=("spectrum",),
                           snapshot=AudioSnapshot(playing=True))
        params = self.adapter.update(context, (), 16)
        self.assertEqual(params.spectrum_opacity, 0.0)

    def test_laser_radial_beams_and_pulse(self):
        # [v2.43.58] V48 #7: radial beams from 2-3 centers, slow
        # continuous rotation - the old top-down beam is replaced.
        snapshot = AudioSnapshot(playing=True, bpm=120.0, bar_phase=0.30,
                                 rms=1.0, bass=1.0)
        context = _context(keys=("laser_sweep",), snapshot=snapshot)
        params = self.adapter.update(
            context, (MusicEvent(MusicEventKind.BEAT, strength=0.8),), 16)
        self.assertGreaterEqual(len(params.laser_beams), 8)
        self.assertLessEqual(len(params.laser_beams), 15)
        centers = {(round(b[0], 6), round(b[1], 6)) for b in params.laser_beams}
        self.assertGreaterEqual(len(centers), 2)
        self.assertLessEqual(len(centers), 3)
        for (cx, cy) in centers:
            self.assertTrue(0.17 <= cx <= 0.83, cx)
            self.assertTrue(0.17 <= cy <= 0.83, cy)
        self.assertGreater(params.laser_opacity, 0.4)

    def test_ring_geometry_and_opacity(self):
        snapshot = AudioSnapshot(playing=True, beat=0.5, high=0.4)
        context = _context(keys=("energy_ring",), snapshot=snapshot)
        params = self.adapter.update(context, (), 16)
        self.assertAlmostEqual(params.ring_radius, 0.20 + 0.5 * 0.16,
                               delta=0.001)
        self.assertAlmostEqual(params.ring_inner,
                               params.ring_radius * (0.72 + 0.4 * 0.12),
                               delta=0.001)
        self.assertAlmostEqual(params.ring_opacity,
                               min(0.95, (0.30 + 0.5 * 0.60) * 1.0),
                               delta=0.001)

    def test_scanline_opacity_and_scroll(self):
        snapshot = AudioSnapshot(playing=True, high=1.0)
        context = _context(keys=("scanline",), snapshot=snapshot)
        first = self.adapter.update(context, (), 16)
        second = self.adapter.update(context, (), 16)
        self.assertAlmostEqual(first.scan_opacity, 0.71, delta=0.001)
        self.assertGreater(second.scan_scroll, first.scan_scroll)

    def test_aura_opacity_from_bass(self):
        snapshot = AudioSnapshot(playing=True, bass=1.0)
        context = _context(keys=("energy_aura",), snapshot=snapshot)
        params = self.adapter.update(context, (), 16)
        self.assertAlmostEqual(params.aura_opacity, 0.59, delta=0.001)
        self.assertGreater(params.aura_scale, 1.0)
        # [v2.43.40] _AURA_COLOR 固定をやめ色がゆっくり変化する。固定値ではないことを確認。
        self.assertNotEqual(params.aura_color, (55 / 255.0, 225 / 255.0, 1.0))

    def test_outline_opacity_formula_and_base_palette(self):
        snapshot = AudioSnapshot(playing=True, rms=0.5, sub_bass=0.5,
                                 bass=0.5, mid=0.5, high=0.5)
        context = _context(keys=("outline",), snapshot=snapshot)
        params = self.adapter.update(context, (), 16)
        response = 1.0 - math.exp(-3.0)
        expected = (0.36 * snapshot.energy + 0.12 * 0.0) * response   # [v2.43.46] V31 #2: no floor
        self.assertAlmostEqual(params.outline_opacity, expected * 0.85, delta=0.02)   # V26 #1 揺らぎ sin(0)=0 -> 0.85
        # [v2.43.55] V45 #4: continuous full-circle hue (no 4-color staircase).
        self.assertEqual(params.outline_color,
                         hue_rgb(outline_hue(self.adapter._elapsed)))
        later = self.adapter.update(context, (), 500)
        self.assertNotEqual(later.outline_color, params.outline_color)


if __name__ == "__main__":
    unittest.main()
