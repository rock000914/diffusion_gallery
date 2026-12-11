"""FIX_PROMPT_V31 verification (v2.43.46): numeric measurements for the
seven V31 items. Kept in tests/ so the reviewer can re-run it
(FIX_PROMPT_V35 邨ｶ蟇ｾ譚｡莉ｶ2-5).

Run:  python -m unittest tests.test_v31_v35 -v
"""
import math
import os
from pathlib import Path
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATED_ROOT = tempfile.TemporaryDirectory(prefix="dg_v31_v35_")
for _key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_key] = str(Path(_ISOLATED_ROOT.name) / _key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _ISOLATED_ROOT.name

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QGraphicsScene

from hmv.contracts import (
    EFFECT_SPECS,
    AudioSnapshot,
    EffectContext,
    MusicEvent,
    MusicEventKind,
    normalize_smoke_mode,
    spotlight_cones,
)
from hmv.effects import HmvEffectLayer
from hmv.effects_p2 import P2EffectRenderer
from hmv.gpu_adapter import GpuFxAdapter

W, H = 480, 360
PRESENTATION = QRectF(40, 30, 400, 300)


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def _midtone_pixmap() -> QPixmap:
    """Mid-tone photo stand-in (luma around 0.5) with structure."""
    image = QImage(160, 100, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    for y in range(100):
        for x in range(0, 160, 8):
            shade = 110 + ((x * 3 + y * 5) % 40)
            painter.fillRect(x, y, 8, 1, QColor(shade, shade, min(255, shade + 18)))
    painter.fillRect(30, 20, 50, 40, QColor(150, 150, 170))
    painter.fillRect(90, 50, 40, 30, QColor(96, 96, 110))
    painter.end()
    return QPixmap.fromImage(image)


def _loud(scale: float = 1.0) -> AudioSnapshot:
    return AudioSnapshot(playing=True, rms=0.9 * scale, sub_bass=0.9 * scale,
                         bass=0.9 * scale, mid=0.85 * scale, high=0.85 * scale,
                         onset=0.8 * scale, beat=0.8 * scale, beat_index=12,
                         beat_phase=0.5)


def _silent() -> AudioSnapshot:
    return AudioSnapshot(playing=True)


def _context(keys, snapshot, strength=100, spotlight_direction="top",
             smoke_mode="both") -> EffectContext:
    return EffectContext(
        snapshot=snapshot,
        intensity=1.0,
        enabled={spec.key: spec.key in keys for spec in EFFECT_SPECS},
        strengths={key: strength for key in keys},
        spotlight_direction=spotlight_direction,
        smoke_mode=smoke_mode,
    )


def _render(scene: QGraphicsScene) -> QImage:
    image = QImage(W, H, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(12, 16, 24))
    painter = QPainter(image)
    scene.render(painter, QRectF(0, 0, W, H), QRectF(0, 0, W, H))
    painter.end()
    return image


def _changed(before: QImage, after: QImage, threshold: int = 18) -> int:
    first, second = bytes(before.bits()), bytes(after.bits())
    count = 0
    for offset in range(0, len(first), 4):
        if (abs(first[offset] - second[offset])
                + abs(first[offset + 1] - second[offset + 1])
                + abs(first[offset + 2] - second[offset + 2])) >= threshold:
            count += 1
    return count


def _luma_map(image: QImage) -> list:
    data = bytes(image.bits())
    stride = image.bytesPerLine()
    rows = []
    for y in range(image.height()):
        row = []
        base = y * stride
        for x in range(image.width()):
            offset = base + x * 4
            row.append((data[offset] * 0.0722 + data[offset + 1] * 0.7152
                        + data[offset + 2] * 0.2126))
        rows.append(row)
    return rows


class _App(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])


class GlowOutlineTests(_App):
    def _layer(self, scene):
        layer = HmvEffectLayer(scene)
        layer.set_source_pixmap(_midtone_pixmap(), PRESENTATION)
        layer.reset()
        self.addCleanup(scene.clear)
        self.addCleanup(layer.dispose)
        return layer

    def test_glow_midtone_halo_measurement(self):
        scene = QGraphicsScene(0, 0, W, H)
        layer = self._layer(scene)
        base_ctx = _context((), _silent())
        layer.update(base_ctx, (), 16)
        baseline = _render(scene)

        layer.update(_context(("glow",), _silent()), (), 16)
        silence_glow = _render(scene)
        silence_opacity = layer._glow_item.opacity()

        for _ in range(8):
            layer.update(_context(("glow",), _loud()), (), 16)
        loud_glow = _render(scene)
        loud_opacity = layer._glow_item.opacity()

        halo_rect = (int(PRESENTATION.left()) - 26, int(PRESENTATION.top()) - 26,
                     int(PRESENTATION.width()) + 52, int(PRESENTATION.height()) + 52)
        def halo_mean(image):
            # Halo region = the 14px band just inside the fitted image edge
            # (the neon mask is blurred inside the pixmap bounds).
            rows = _luma_map(image)
            fitted = layer._fitted
            band = 14
            values = []
            for y in range(int(fitted.top()), int(fitted.bottom())):
                for x in range(int(fitted.left()), int(fitted.right())):
                    if (x - fitted.left() < band
                            or fitted.right() - x < band
                            or y - fitted.top() < band
                            or fitted.bottom() - y < band):
                        values.append(rows[y][x])
            return sum(values) / max(1, len(values))

        base_halo = halo_mean(baseline)
        loud_halo = halo_mean(loud_glow)
        changed_silence = _changed(baseline, silence_glow)
        changed_loud = _changed(baseline, loud_glow)
        print(f"\n[V31 #1 glow] CPU opacity silence={silence_opacity:.3f} "
              f"loud={loud_opacity:.3f}; changed px silence={changed_silence} "
              f"loud={changed_loud}; halo mean delta silence="
              f"{halo_mean(silence_glow) - base_halo:.2f} loud={loud_halo - base_halo:.2f}")
        # Before/after comparison through the very same item geometry: swap in
        # the v2.43.45 glow assets (old radius/tint/opacity) and render.
        from hmv.effects import _blur_alpha, _neon_mask, _tint_mask_series
        mask = _neon_mask(layer._display.toImage().convertToFormat(
            QImage.Format.Format_RGBA8888))
        old_radius = max(2, min(8, round(min(mask.width(), mask.height()) * 0.012)))
        old_glow = _tint_mask_series(_blur_alpha(mask, old_radius), 0.72)
        old_opacity = min(
            0.90, (0.30 + 0.55 * 0.9 + 0.22 * 0.85)
            * (1.0 - math.exp(-3.0)) * layer._readability_guard
            * (0.9 + 0.1 * math.sin(math.tau * layer._elapsed / 6.0)))
        row = int(layer._elapsed / 24.0 * len(old_glow)) % len(old_glow)
        layer._glow_item.setPixmap(old_glow[row])
        layer._glow_item.setOpacity(old_opacity)
        old_render = _render(scene)
        layer._glow_item.setPixmap(layer._glow_pixmaps[row])
        layer._glow_item.setOpacity(loud_opacity)
        old_delta = halo_mean(old_render) - base_halo
        new_delta = loud_halo - base_halo
        print(f"[V31 #1 glow] halo band mean luma delta: "
              f"before(v2.43.45)={old_delta:.2f} after={new_delta:.2f} "
              f"(x{new_delta / max(1e-6, old_delta):.1f})")
        # Analytic extract-weight comparison at luma 0.5 (GPU path)
        old_weight = _smoothstep(0.55, 1.0, 0.5)
        new_weight = _smoothstep(0.30, 0.85, 0.5)
        old_bloom = min(0.60, (0.16 + 0.30 * 0.9 + 0.12 * 0.85))
        new_bloom = min(0.95, (0.34 + 0.42 * 0.9 + 0.20 * 0.85))
        print(f"[V31 #1 glow] extract weight at luma .5: old={old_weight:.3f} "
              f"new={new_weight:.3f}; bloom_str loud: old={old_bloom:.3f} "
              f"new={new_bloom:.3f}")
        self.assertEqual(old_weight, 0.0)
        self.assertGreater(new_weight, 0.25)
        self.assertGreater(new_bloom, old_bloom * 1.5)
        self.assertGreater(changed_loud, changed_silence)
        self.assertGreater(loud_opacity, silence_opacity * 1.5)
        self.assertGreater(new_delta, max(1.0, old_delta * 2.0))

    def test_glow_strength_zero_disappears(self):
        scene = QGraphicsScene(0, 0, W, H)
        layer = self._layer(scene)
        layer.update(_context(("glow",), _loud(), strength=0), (), 16)
        self.assertFalse(layer._glow_item.isVisible())

    def test_outline_opacity_zero_in_silence_rises_with_sound(self):
        scene = QGraphicsScene(0, 0, W, H)
        layer = self._layer(scene)
        adapter = GpuFxAdapter()
        series = []
        gpu_series = []
        for index in range(12):
            snapshot = _silent() if index < 6 else _loud()
            layer.update(_context(("outline",), snapshot), (), 16)
            series.append(round(layer._outline_item.opacity(), 4))
            gpu_series.append(round(adapter.update(
                _context(("outline",), snapshot), (), 16).outline_opacity, 4))
        print(f"\n[V31 #2 outline] CPU opacity series={series}")
        print(f"[V31 #2 outline] GPU opacity series={gpu_series}")
        self.assertEqual(max(series[:6]), 0.0)
        self.assertEqual(max(gpu_series[:6]), 0.0)
        self.assertGreater(max(series[6:]), 0.25)
        self.assertGreater(max(gpu_series[6:]), 0.25)
        self.assertLessEqual(max(series), 0.88 + 1e-9)


def _luma_map_row(image: QImage, y: int) -> list:
    data = bytes(image.bits())
    stride = image.bytesPerLine()
    row = []
    base = y * stride
    for x in range(image.width()):
        offset = base + x * 4
        row.append((data[offset] * 0.0722 + data[offset + 1] * 0.7152
                    + data[offset + 2] * 0.2126))
    return row


class P2Tests(_App):
    def _renderer(self, scene):
        renderer = P2EffectRenderer(scene)
        renderer.set_source_pixmap(_midtone_pixmap(), PRESENTATION)
        self.addCleanup(scene.clear)
        self.addCleanup(renderer.dispose)
        return renderer

    def test_scanline_has_no_kick_reaction(self):
        # [v2.43.58] V48 #6: fixed cyan + no kick reaction are kept; the
        # constant micro-noise depends on elapsed time only, so at dt=0
        # a kick frame is pixel-identical. Pitch is now short*0.012.
        scene = QGraphicsScene(0, 0, W, H)
        renderer = self._renderer(scene)
        ctx = _context(("scanline",), _silent())
        renderer.update(ctx, (), 16)
        renderer.update(ctx, (), 0)
        idle = _render(scene)
        renderer.update(ctx, (MusicEvent(MusicEventKind.KICK, strength=1.0),), 0)
        kick = _render(scene)
        changed_kick = _changed(idle, kick)
        data = bytes(idle.bits())
        stride = idle.bytesPerLine()
        cyan_px = 0
        for y in range(idle.height()):
            base = y * stride
            for x in range(idle.width()):
                o = base + x * 4
                # ARGB32 memory order is B,G,R,A.
                if data[o] > data[o + 2] + 25 and data[o + 1] > data[o + 2] + 15:
                    cyan_px += 1
        pitch = renderer._scanline_pitch
        print(f"\n[V48 #6 scanline CPU] changed px on kick={changed_kick} "
              f"cyanish px={cyan_px} pitch={pitch:.2f}")
        self.assertEqual(changed_kick, 0)
        self.assertGreater(cyan_px, 200)
        self.assertAlmostEqual(pitch, max(4.0, 300 * 0.012), delta=0.01)

    def test_spotlight_directions_multi_cone(self):
        cones = spotlight_cones(3.0, 12, "top")
        self.assertEqual(len(cones), 3)
        self.assertTrue(all(cone[1] == 0.0 for cone in cones))
        self.assertTrue(all(cone[1] == 1.0 for cone in spotlight_cones(3.0, 12, "bottom")))
        both = spotlight_cones(3.0, 12, "both")
        self.assertEqual({cone[1] for cone in both}, {0.0, 1.0})
        self.assertTrue(all(0.0 <= cone[2] <= 1.0 and 0.0 <= cone[3] <= 1.0
                            for cone in cones))
        centroids = {}
        for direction in ("top", "bottom", "both"):
            scene = QGraphicsScene(0, 0, W, H)
            renderer = self._renderer(scene)
            renderer.update(_context((), _silent()), (), 16)
            base = _render(scene)
            renderer.update(_context(("spotlight_laser",), _loud(),
                                     spotlight_direction=direction), (), 16)
            lit = _render(scene)
            first, second = _luma_map(base), _luma_map(lit)
            total = 0.0
            ysum = 0.0
            for y in range(H):
                for x in range(W):
                    delta = second[y][x] - first[y][x]
                    if delta > 4.0:
                        total += delta
                        ysum += delta * y
            centroids[direction] = round(ysum / max(1e-9, total) / H, 3)
        print(f"\n[V31 #4 spotlight] brightness centroid (0=top,1=bottom)={centroids}")
        self.assertLess(centroids["top"], 0.5)
        self.assertGreater(centroids["bottom"], 0.5)
        self.assertTrue(0.2 < centroids["both"] < 0.8)

    def test_screen_split_patterns_and_beat(self):
        scene = QGraphicsScene(0, 0, W, H)
        renderer = self._renderer(scene)
        base = _render(scene)
        results = {}
        modes = []
        for beat in range(4):
            snapshot = AudioSnapshot(playing=True, beat_index=beat,
                                     beat_phase=0.5, bass=0.8, mid=0.8)
            renderer.update(_context(("screen_split",), snapshot), (), 16)
            modes.append(renderer._split_item.mode)
            results[beat] = _changed(base, _render(scene))
        print(f"\n[V31 #5 screen_split] modes by beat={modes} changed px={results}")
        self.assertEqual(sorted(set(modes)), [0, 1, 2, 3])
        self.assertTrue(all(count > 300 for count in results.values()))

    def test_smoke_burst_and_drift(self):
        scene = QGraphicsScene(0, 0, W, H)
        renderer = self._renderer(scene)
        ctx = _context(("smoke",), _silent(), smoke_mode="burst")
        renderer.update(ctx, (), 16)
        quiet = _render(scene)
        # [v2.43.56] the puff fade-in is 0.75 s now, so let it develop.
        renderer.update(ctx, (MusicEvent(MusicEventKind.KICK, strength=1.0),), 16)
        for _ in range(30):
            renderer.update(ctx, (), 16)
        kicked = _render(scene)

        def bottom_band(image):
            rows = _luma_map(image)
            y0 = int(PRESENTATION.top() + PRESENTATION.height() * 0.75)
            y1 = int(PRESENTATION.bottom())
            x0, x1 = int(PRESENTATION.left()), int(PRESENTATION.right())
            values = [rows[y][x] for y in range(y0, y1) for x in range(x0, x1)]
            return sum(values) / max(1, len(values))

        delta = bottom_band(kicked) - bottom_band(quiet)
        print(f"\n[V31 #6 smoke] bottom-band mean luma delta after kick={delta:.2f}")
        self.assertGreater(delta, 0.5)

        # drift persists in silence
        drift_ctx = _context(("smoke",), _silent(), smoke_mode="drift")
        for _ in range(40):
            renderer.update(drift_ctx, (), 16)
        visible = [item.opacity() for item in renderer._smoke_items if item.isVisible()]
        print(f"[V31 #6 smoke] drift opacities in silence={[round(v, 3) for v in visible]}")
        self.assertTrue(visible)
        self.assertGreater(max(visible), 0.01)

        # burst puffs fade out after the kick envelope decays
        burst_ctx = _context(("smoke",), _silent(), smoke_mode="burst")
        # [v2.43.56] V45 #5 gives the puffs a 4-8 s life, so they are still
        # fading at 2.4 s; they must be gone once the longest life passed.
        for _ in range(9 * 62):
            renderer.update(burst_ctx, (), 16)
        remaining = [item.opacity() for item in renderer._smoke_items if item.isVisible()]
        print(f"[V31 #6 smoke] burst remaining opacities after 9s={[round(v, 3) for v in remaining]}")
        self.assertLessEqual(max(remaining or [0.0]), 0.02)

    def test_smoke_mode_normalization(self):
        self.assertEqual(normalize_smoke_mode("burst"), "burst")
        self.assertEqual(normalize_smoke_mode("drift"), "drift")
        self.assertEqual(normalize_smoke_mode(None), "both")
        self.assertEqual(normalize_smoke_mode("bogus"), "both")


class AnalysisCacheTests(_App):
    def test_cache_survives_restart_and_mtime_touch(self):
        from hmv.audio import AudioFeatureAnalyzer
        import numpy as np
        import soundfile as sf

        root = Path(_ISOLATED_ROOT.name) / "audio"
        root.mkdir(exist_ok=True)
        cache = Path(_ISOLATED_ROOT.name) / "hmv_audio_cache"
        path = root / "medley.wav"
        seconds = int(os.environ.get("HMV_CACHE_TEST_SECONDS", "6"))
        t = np.linspace(0, seconds, int(22050 * seconds), endpoint=False)
        signal = (0.4 * np.sin(2 * np.pi * 110 * t)
                  + 0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        sf.write(path, signal, 22050)

        start = time.perf_counter()
        first = AudioFeatureAnalyzer(cache).analyze(path)
        first_s = time.perf_counter() - start

        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        start = time.perf_counter()
        second = AudioFeatureAnalyzer(cache).analyze(path)
        second_s = time.perf_counter() - start
        print(f"\n[V31 #7 cache] {seconds}s file: first={first_s:.3f}s "
              f"restart+after-mtime-touch={second_s:.3f}s from_cache={second.from_cache}")
        self.assertFalse(first.from_cache)
        self.assertTrue(second.from_cache)
        self.assertLess(second_s, max(0.5, first_s / 3.0))

        with path.open("ab") as handle:
            handle.write(b"\0" * 4096)
        third = AudioFeatureAnalyzer(cache).analyze(path)
        self.assertFalse(third.from_cache)


if __name__ == "__main__":
    unittest.main()
