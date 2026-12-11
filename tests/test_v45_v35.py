"""FIX_PROMPT_V45 verification (v2.43.55): the seven real-machine findings.

CPU/contract-level checks; the real-GL evidence lives in
tests/test_gl_readback_v35.py (same measurement style as the report).

Run:  python -m unittest tests.test_v45_v35 -v
"""
import math
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TEMP = tempfile.TemporaryDirectory(prefix="dg_v45_")
for _key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_key] = str(Path(_TEMP.name) / _key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _TEMP.name

from PySide6.QtCore import QRectF, QSize
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from hmv.contracts import (
    EFFECT_SPECS,
    AudioSnapshot,
    EffectContext,
    MusicEvent,
    MusicEventKind,
    hue_rgb,
    outline_hue,
    spotlight_cones,
)
from hmv.effects import HmvEffectLayer
from hmv.effects_p2 import P2EffectRenderer
from hmv.gpu_adapter import GpuFxAdapter
from hmv.gpu_effects import GpuFxParams


class _App(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])


def _loud(beat=8):
    return AudioSnapshot(playing=True, rms=0.9, sub_bass=0.9, bass=0.9,
                         mid=0.9, high=0.9, onset=0.9, beat=0.9,
                         beat_index=beat, beat_phase=0.5, bpm=128.0,
                         bar_index=beat // 4, bar_phase=0.5,
                         spectrum=tuple(0.5 + 0.4 * math.sin(i * 0.7) for i in range(24)))


def _context(keys, snapshot, strength=150):
    return EffectContext(
        snapshot=snapshot,
        intensity=1.0,
        enabled={spec.key: spec.key in keys for spec in EFFECT_SPECS},
        strengths={key: strength for key in keys},
    )


class V45Tests(_App):
    # ---------------------------------------------------------------- #1
    def test_spectrum_bars_touch_the_bottom_edge(self):
        from hmv.effects import _SpectrumItem
        item = _SpectrumItem()
        item.set_size(QSize(480, 360))
        item.levels = tuple([0.8] * 24)
        image = QImage(480, 360, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QColor(0, 0, 0, 0))
        painter = QPainter(image)
        item.paint(painter, None)
        painter.end()
        data = bytes(image.bits())
        stride = image.bytesPerLine()
        lowest = -1
        for y in range(360):
            for x in range(480):
                if data[y * stride + x * 4 + 3] > 8:
                    lowest = y
                    break
        print(f"\n[V45 #1 spectrum] lowest drawn row={lowest} (height-1={359})")
        self.assertGreaterEqual(lowest, 358)

    # ---------------------------------------------------------------- #2
    def test_laser_radial_centers_per_bar_and_continuous_rotation(self):
        # [v2.43.58] V48 #7 replaces the V45 #2 slanted-beam spec:
        # centers (2-3) are re-placed per bar, beam angles keep rotating
        # slowly WITHIN a bar (no per-bar angle jump), 4-5 beams each.
        import math as _math

        def _angle_of(beam):
            return _math.atan2(-beam[3], beam[2])

        adapter = GpuFxAdapter()
        centers_per_bar = {}
        first_angles = {}
        moved = 0.0
        for bar in range(6):
            for step in range(8):
                snapshot = AudioSnapshot(playing=True, bpm=120.0, bar_index=bar,
                                         bar_phase=0.3, beat_index=bar * 4,
                                         beat_phase=0.5, rms=1.0, bass=1.0)
                params = adapter.update(_context(("laser_sweep",), snapshot),
                                        (), 16)
                centers = {(round(b[0], 6), round(b[1], 6))
                           for b in params.laser_beams}
                centers_per_bar.setdefault(bar, set()).add(tuple(sorted(centers)))
                if step == 0:
                    first_angles[bar] = _angle_of(params.laser_beams[0])
                elif step == 7:
                    moved = max(moved, abs(_angle_of(params.laser_beams[0])
                                           - first_angles[bar]))
                self.assertGreaterEqual(len(params.laser_beams), 8)
                self.assertLessEqual(len(params.laser_beams), 15)
        for bar, variants in centers_per_bar.items():
            self.assertEqual(len(variants), 1, f"bar {bar} centers moved: {variants}")
        distinct = {next(iter(v)) for v in centers_per_bar.values()}
        print(f"\n[V48 #7 laser] distinct center sets={len(distinct)} "
              f"beam0 rotation within a bar={moved:.3f} rad")
        self.assertGreater(len(distinct), 1)       # centers re-placed per bar
        self.assertGreater(moved, 0.01)            # continuous rotation in-bar
        self.assertLess(moved, 0.2)                # ...but slow

    # ---------------------------------------------------------------- #3
    def test_audio_ring_levels_are_supplied_without_spectrum(self):
        adapter = GpuFxAdapter()
        peak = 0.0
        for frame in range(20):
            params = adapter.update(_context(("audio_ring",), _loud(8 + frame // 4)), (), 16)
            ring = [v for group in params.aring for v in group]
            peak = max(peak, max(ring or [0.0]))
        print(f"\n[V45 #3 audio_ring] peak GPU level without spectrum={peak:.3f}")
        self.assertGreater(peak, 0.2)

        from PySide6.QtWidgets import QGraphicsScene
        scene = QGraphicsScene(0, 0, 480, 360)
        layer = HmvEffectLayer(scene)
        layer.set_source_pixmap(_photo(), QRectF(40, 30, 400, 300))
        layer.reset()
        self.addCleanup(scene.clear)
        self.addCleanup(layer.dispose)
        peak_cpu = 0.0
        for frame in range(20):
            layer.update(_context(("audio_ring",), _loud(8 + frame // 4)), (), 16)
            peak_cpu = max(peak_cpu, max(layer._spectrum_levels))
        print(f"[V45 #3 audio_ring] peak CPU level without spectrum={peak_cpu:.3f}")
        self.assertGreater(peak_cpu, 0.2)

    # ---------------------------------------------------------------- #4
    def test_outline_hue_is_continuous_and_complete(self):
        samples = [outline_hue(t) for t in (i * 0.1 for i in range(120))]
        deltas = [b - a for a, b in zip(samples, samples[1:])]
        wrapped = [d + 1.0 if d < -0.5 else d for d in deltas]
        print(f"\n[V45 #4 outline] min={min(samples):.3f} max={max(samples):.3f} "
              f"delta min/max={min(wrapped):.4f}/{max(wrapped):.4f}")
        self.assertLess(min(samples), 0.02)
        self.assertGreater(max(samples), 0.98)
        self.assertGreater(min(wrapped), 0.009)          # never stalls
        self.assertLess(max(wrapped), 0.011)             # never jumps
        reds = [hue_rgb(h) for h in samples if hue_rgb(h)[0] > 0.95 and hue_rgb(h)[1] < 0.1]
        greens = [hue_rgb(h) for h in samples if hue_rgb(h)[1] > 0.95 and hue_rgb(h)[0] < 0.1]
        self.assertTrue(reds and greens)
        self.assertAlmostEqual(outline_hue(0.0), outline_hue(10.0), places=6)

    # ---------------------------------------------------------------- #5
    def test_smoke_puffs_are_slow_and_long_lived(self):
        from PySide6.QtWidgets import QGraphicsScene
        scene = QGraphicsScene(0, 0, 480, 360)
        renderer = P2EffectRenderer(scene)
        renderer.set_source_pixmap(_photo(), QRectF(40, 30, 400, 300))
        self.addCleanup(scene.clear)
        self.addCleanup(renderer.dispose)
        context = _context(("smoke",), _loud())
        context = EffectContext(snapshot=_loud(), enabled={**context.enabled, "smoke": True},
                                strengths={"smoke": 150.0}, smoke_mode="burst")
        renderer.update(context, (MusicEvent(MusicEventKind.KICK, strength=1.0),), 16)
        puffs = [p for p in renderer._smoke_particles if not p["drift"]]
        self.assertTrue(puffs)
        rise = [p["vy"] / renderer._rect.height() for p in puffs]
        life = [p["life"] for p in puffs]
        print(f"\n[V45 #5 smoke] rise/s={min(rise):.3f}..{max(rise):.3f} "
              f"life={min(life):.2f}..{max(life):.2f}s sprites={len(renderer._smoke_sprites)}")
        self.assertGreaterEqual(min(rise), 0.039)
        self.assertLessEqual(max(rise), 0.101)
        self.assertGreaterEqual(min(life), 3.9)
        self.assertEqual(len(renderer._smoke_sprites), 3)

    # ---------------------------------------------------------------- #6
    def test_spotlight_pivot_is_fixed(self):
        first = spotlight_cones(0.0, 0, "both")
        max_shift = 0.0
        focus_span = 0.0
        for frame in range(16 * 60):
            t = frame / 60.0
            cones = spotlight_cones(t, int(t * 2.0), "both")
            for (sx, sy, fx, fy), (sx0, sy0, _, _) in zip(cones, first):
                max_shift = max(max_shift, abs(sx - sx0) * 1920.0,
                                abs(sy - sy0) * 1080.0)
                focus_span = max(focus_span, abs(fx - 0.5))
        print(f"\n[V45 #6 spotlight] max pivot movement over 16 s={max_shift:.3f}px "
              f"focus span={focus_span:.3f}")
        self.assertLess(max_shift, 1e-6)
        self.assertGreater(focus_span, 0.1)


def _photo():
    from PySide6.QtGui import QPixmap
    image = QImage(160, 100, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    for y in range(100):
        for x in range(0, 160, 8):
            shade = 90 + ((x * 3 + y * 5) % 70)
            painter.fillRect(x, y, 8, 1, QColor(shade, shade // 2 + 40, min(255, shade + 40)))
    painter.end()
    return QPixmap.fromImage(image)


if __name__ == "__main__":
    unittest.main()
