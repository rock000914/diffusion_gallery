"""FIX_PROMPT_V32 verification (v2.43.47): line ripple sample redesign,
the fifteen new effects (CPU visible output + GPU parameters) and DJ mode.

Run:  python -m unittest tests.test_v32_v35 -v
"""
import os
import random
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATED_ROOT = tempfile.TemporaryDirectory(prefix="dg_v32_v35_")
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
    HmvSection,
    MusicEvent,
    MusicEventKind,
)
from hmv.effects import HmvEffectLayer
from hmv.gpu_adapter import GpuFxAdapter
from hmv.gpu_effects import GpuFxParams
from hmv.rotation import DjRotation, SECTION_POOLS

W, H = 480, 360
PRESENTATION = QRectF(40, 30, 400, 300)
NEW_KEYS = (
    # [v2.43.49] V38 D: kaleidoscope removed from the final set (15 -> 14).
    "moving_light", "laser_curtain", "flare_burst",
    "liquid_metal", "pixel_sort", "color_liquid", "motion_echo",
    "confetti", "spark_shower", "wireframe_space", "plasma_burst",
    "audio_ring", "time_stop", "beat_shock",
)


def _photo_pixmap() -> QPixmap:
    image = QImage(160, 100, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    for y in range(100):
        for x in range(0, 160, 8):
            shade = 90 + ((x * 3 + y * 5) % 70)
            painter.fillRect(x, y, 8, 1, QColor(shade, shade // 2 + 40, min(255, shade + 40)))
    painter.fillRect(20, 15, 60, 45, QColor(200, 120, 60))
    painter.fillRect(90, 55, 50, 35, QColor(60, 140, 200))
    painter.end()
    return QPixmap.fromImage(image)


def _photo_pixmap_alt() -> QPixmap:
    """[v2.43.49] V38 G: a clearly different second image for echo tests."""
    image = QImage(160, 100, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    painter.fillRect(image.rect(), QColor(35, 40, 70))
    painter.fillRect(10, 10, 60, 40, QColor(230, 190, 60))
    painter.fillRect(90, 45, 55, 45, QColor(60, 200, 160))
    painter.end()
    return QPixmap.fromImage(image)


def _loud(beat_index: int = 5) -> AudioSnapshot:
    return AudioSnapshot(
        playing=True, rms=0.9, sub_bass=0.9, bass=0.9, mid=0.9, high=0.9,
        onset=0.9, beat=0.9, beat_index=beat_index, beat_phase=0.5,
        bpm=128.0, bar_index=1, bar_phase=0.5, spectrum=(0.8,) * 24,
        section=HmvSection.DROP, drop_intensity=0.9)


def _context(keys, snapshot, strength=150) -> EffectContext:
    return EffectContext(
        snapshot=snapshot,
        intensity=1.0,
        enabled={spec.key: spec.key in keys for spec in EFFECT_SPECS},
        strengths={key: strength for key in keys},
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


class _App(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])


class LineRippleTests(_App):
    def _layer(self, scene):
        layer = HmvEffectLayer(scene)
        layer.set_source_pixmap(_photo_pixmap(), PRESENTATION)
        layer.reset()
        self.addCleanup(scene.clear)
        self.addCleanup(layer.dispose)
        return layer

    def test_line_ripple_sample_style(self):
        scene = QGraphicsScene(0, 0, W, H)
        layer = self._layer(scene)
        layer.update(_context((), _loud()), (), 16)
        base = _render(scene)
        layer.update(_context(("line_ripple",), _loud()), (), 16)
        item = layer._line_ripple_item
        phase1 = item.phase
        first = _render(scene)
        for _ in range(3):
            layer.update(_context(("line_ripple",), _loud()), (), 16)
        phase2 = item.phase
        second = _render(scene)
        quiet = _context(("line_ripple",), AudioSnapshot(playing=True))
        for _ in range(120):
            layer.update(quiet, (), 16)
        quiet_strength = item.strength
        layer.update(_context(("line_ripple",), _loud()), (), 16)
        loud_strength = item.strength
        print(f"\n[V32 #1 line_ripple] lines={item.LINE_COUNT} "
              f"phase {phase1:.3f}->{phase2:.3f} strength quiet120={quiet_strength:.5f} "
              f"loud={loud_strength:.3f} changed px={_changed(base, first)}")
        self.assertEqual(item.LINE_COUNT, 20)
        self.assertGreater(phase2, phase1)
        self.assertLess(quiet_strength, 0.01)      # [v2.43.48] V37 #3: fades out
        self.assertGreater(loud_strength, 0.5)
        self.assertGreater(_changed(base, first), 5000)
        self.assertGreater(_changed(first, second), 500)


class NewEffectTests(_App):
    def _layer(self, scene):
        layer = HmvEffectLayer(scene)
        layer.set_source_pixmap(_photo_pixmap(), PRESENTATION)
        layer.reset()
        self.addCleanup(scene.clear)
        self.addCleanup(layer.dispose)
        return layer

    def test_each_new_effect_has_visible_cpu_output(self):
        results = {}
        for key in NEW_KEYS:
            scene = QGraphicsScene(0, 0, W, H)
            layer = self._layer(scene)
            layer.update(_context((), _loud()), (), 16)
            base = _render(scene)
            events = (
                MusicEvent(MusicEventKind.KICK, strength=1.0),
                MusicEvent(MusicEventKind.BEAT, strength=1.0),
                MusicEvent(MusicEventKind.ONSET, strength=1.0),
                MusicEvent(MusicEventKind.DROP, strength=1.0),
            )
            if key == "motion_echo":
                # [v2.43.49] V38 G: echo now shows the PREVIOUS image
                # after a switch (full-size normal-alpha ghost), not a
                # same-frame trail. Compare against the no-effect render
                # of the NEW image: the ghost must be visible over it.
                for frame in range(3):
                    layer.update(_context((key,), _loud()), (), 16)
                layer.set_source_pixmap(_photo_pixmap_alt(), PRESENTATION)
                for frame in range(3):
                    layer.update(_context((key,), _loud()), (), 16)
                after = _render(scene)
                scene2 = QGraphicsScene(0, 0, W, H)
                layer2 = HmvEffectLayer(scene2)
                layer2.set_source_pixmap(_photo_pixmap_alt(), PRESENTATION)
                layer2.reset()
                self.addCleanup(scene2.clear)
                self.addCleanup(layer2.dispose)
                layer2.update(_context((), _loud()), (), 16)
                results[key] = _changed(_render(scene2), after)
                continue
            # [v2.43.58] V48 #3: confetti now spawns just above the top
            # edge and needs ~0.25 s to enter the fitted rect.
            _frames = 40 if key == "confetti" else 6
            for frame in range(_frames):
                layer.update(_context((key,), _loud(beat_index=5 + frame // 2)),
                             events if frame == 0 else (), 16)
            results[key] = _changed(base, _render(scene))
        print(f"\n[V32 #2 CPU changed px] {results}")
        for key, count in results.items():
            self.assertGreater(count, 100, f"{key}: {count}")

    def test_each_new_effect_sets_gpu_params(self):
        adapter = GpuFxAdapter()
        results = {}
        for key in NEW_KEYS:
            adapter.reset()
            events = (
                MusicEvent(MusicEventKind.KICK, strength=1.0),
                MusicEvent(MusicEventKind.BEAT, strength=1.0),
                MusicEvent(MusicEventKind.ONSET, strength=1.0),
                MusicEvent(MusicEventKind.DROP, strength=1.0),
            )
            params = GpuFxParams()
            for frame in range(4):
                params = adapter.update(_context((key,), _loud(beat_index=5 + frame // 2)),
                                        events if frame == 0 else (), 16)
            differs = params != GpuFxParams()
            results[key] = differs
        print(f"\n[V32 #2 GPU params set] {results}")
        for key, differs in results.items():
            self.assertTrue(differs, key)


def _region_mean(image: QImage, x0: int, y0: int, x1: int, y1: int) -> float:
    total = 0.0
    count = 0
    img = image.convertToFormat(QImage.Format.Format_RGBA8888)
    for y in range(max(0, y0), min(img.height(), y1)):
        for x in range(max(0, x0), min(img.width(), x1)):
            c = QColor(img.pixel(x, y))
            total += (c.red() + c.green() + c.blue()) / 3.0
            count += 1
    return total / max(1, count)


def _region_changed(first: QImage, second: QImage, x0: int, y0: int,
                    x1: int, y1: int, threshold: int = 18) -> int:
    a = first.convertToFormat(QImage.Format.Format_RGBA8888)
    b = second.convertToFormat(QImage.Format.Format_RGBA8888)
    count = 0
    for y in range(max(0, y0), min(a.height(), y1)):
        for x in range(max(0, x0), min(a.width(), x1)):
            ca = QColor(a.pixel(x, y))
            cb = QColor(b.pixel(x, y))
            if (abs(ca.red() - cb.red()) + abs(ca.green() - cb.green())
                    + abs(ca.blue() - cb.blue())) >= threshold:
                count += 1
    return count


def _brightest(image: QImage, x0: int, y0: int, x1: int, y1: int):
    img = image.convertToFormat(QImage.Format.Format_RGBA8888)
    best = (-1, 0, 0)
    for y in range(max(0, y0), min(img.height(), y1)):
        for x in range(max(0, x0), min(img.width(), x1)):
            c = QColor(img.pixel(x, y))
            lum = c.red() + c.green() + c.blue()
            if lum > best[0]:
                best = (lum, x, y)
    return best[1], best[2]


class V38EffectTests(_App):
    def _layer(self, scene, pixmap=None):
        layer = HmvEffectLayer(scene)
        layer.set_source_pixmap(pixmap or _photo_pixmap(), PRESENTATION)
        layer.reset()
        self.addCleanup(scene.clear)
        self.addCleanup(layer.dispose)
        return layer

    def test_spectrum_bars_reflection_and_silence(self):
        # [v2.43.49] V38 Part 1: loud bars + floor reflection appear;
        # in silence the bars and reflection are gone.
        scene = QGraphicsScene(0, 0, W, H)
        layer = self._layer(scene)
        layer.update(_context((), _loud()), (), 16)
        base = _render(scene)
        for _ in range(8):
            layer.update(_context(("spectrum",), _loud()), (), 16)
        loud_img = _render(scene)
        self.assertEqual(layer._spectrum_item.BAR_COUNT, 64)
        loud_changed = _changed(base, loud_img)
        # Reflection band: below the baseline inside the fitted rect
        # (presentation 40,30,400x300; baseline at 70% -> y=240..320).
        # The reflection is DARKENED colour, so over a bright photo the
        # band mean can drop - count changed pixels in the band instead.
        band_loud = _region_changed(base, loud_img, 60, 250, 420, 320)
        refl_loud = _region_mean(loud_img, 60, 250, 420, 320)
        quiet = AudioSnapshot(playing=True)
        for _ in range(120):
            layer.update(_context(("spectrum",), quiet), (), 16)
        quiet_img = _render(scene)
        band_quiet = _region_changed(base, quiet_img, 60, 250, 420, 320)
        print(f"\n[V38 spectrum] changed={loud_changed} band_loud={band_loud} "
              f"band_quiet={band_quiet} refl_loud_mean={refl_loud:.1f} "
              f"levels_max={max(layer._spectrum_item.levels):.3f}")
        self.assertGreater(loud_changed, 3000)
        self.assertGreater(band_loud, 1500)
        self.assertLess(band_quiet, 400)
        self.assertLess(max(layer._spectrum_item.levels), 0.02)

    def test_time_stop_freezes_then_resumes(self):
        # [v2.43.49] V38 I: while held, the layer clock (line phase)
        # stands still; after the hold it advances again.
        scene = QGraphicsScene(0, 0, W, H)
        layer = self._layer(scene)
        ctx = _context(("line_ripple", "time_stop"), _loud())
        layer.update(ctx, (), 16)
        self.assertIsNotNone(getattr(layer, "_tstop_held", None))
        phase1 = layer._line_ripple_item.phase
        for _ in range(5):
            layer.update(ctx, (), 16)
        phase2 = layer._line_ripple_item.phase
        self.assertEqual(phase1, phase2)          # frozen solid
        self.assertIsNotNone(layer._tstop_held)
        for _ in range(80):                        # outlast the hold
            layer.update(ctx, (), 16)
        self.assertGreater(layer._line_ripple_item.phase, phase2)
        print(f"\n[V38 time_stop] frozen phase={phase2:.3f} resumed="
              f"{layer._line_ripple_item.phase:.3f}")

    def test_spark_shower_falls_warm(self):
        # [v2.43.49] V38 J: sparks spawn in the top band moving DOWN
        # with strong gravity and warm colours (vs ambient drift).
        scene = QGraphicsScene(0, 0, W, H)
        layer = self._layer(scene)
        layer._spawn_particles(1.0, True, kind="spark")
        sparks = [p for p in layer._particles if p.kind == "spark"]
        self.assertTrue(sparks)
        minimum = min(layer._fitted.width(), layer._fitted.height())
        for p in sparks:
            self.assertGreater(p.vy, minimum * 0.3)
            self.assertGreater(p.gravity, minimum * 0.4)
            self.assertLess(p.y, layer._fitted.top() + layer._fitted.height() * 0.35)
            col = p.item._color
            self.assertGreaterEqual(col.red(), 240)
            self.assertLess(col.blue(), 210)
        print(f"\n[V38 spark] count={len(sparks)} vy0={sparks[0].vy:.1f} "
              f"g={sparks[0].gravity:.1f}")

    def test_moving_light_fixture_stays_put(self):
        # [v2.43.49] V38 B: the lamp head is fixed; only the beam moves.
        dark = QImage(160, 100, QImage.Format.Format_ARGB32_Premultiplied)
        painter = QPainter(dark)
        painter.fillRect(dark.rect(), QColor(25, 28, 38))
        painter.fillRect(120, 70, 35, 25, QColor(180, 180, 180))
        painter.end()
        scene = QGraphicsScene(0, 0, W, H)
        layer = self._layer(scene, QPixmap.fromImage(dark))
        for _ in range(30):
            layer.update(_context(("moving_light",), _loud()), (), 16)
        first = _render(scene)
        for _ in range(60):
            layer.update(_context(("moving_light",), _loud()), (), 16)
        second = _render(scene)
        x1, y1 = _brightest(first, 40, 30, 220, 150)
        x2, y2 = _brightest(second, 40, 30, 220, 150)
        moved = _changed(first, second)
        print(f"\n[V38 moving_light] brightest ({x1},{y1})->({x2},{y2}) "
              f"frame_diff={moved}")
        self.assertLessEqual(abs(x1 - x2) + abs(y1 - y2), 12)
        self.assertGreater(moved, 300)   # the beam itself swept


class DjModeTests(unittest.TestCase):
    def test_section_pools_change_the_selection(self):
        rotation = DjRotation(rng=random.Random(7))
        candidates = [spec.key for spec in EFFECT_SPECS]
        sections = [
            HmvSection.BREAKDOWN, HmvSection.BREAKDOWN, HmvSection.BREAKDOWN,
            HmvSection.BUILD_UP, HmvSection.BUILD_UP, HmvSection.BUILD_UP,
            HmvSection.DROP, HmvSection.DROP, HmvSection.DROP,
            HmvSection.NORMAL,
        ]
        beat = 0
        selections = []
        for index, section in enumerate(sections):
            for _ in range(5):
                beat += 1
                chosen = rotation.update(beat, candidates, section=section,
                                         drop_intensity=0.9 if section is HmvSection.DROP else 0.2)
            selections.append((section, frozenset(chosen)))
        log = rotation.section_log
        print(f"\n[V32 #3 DJ] transitions={[(b, getattr(s, 'value', s), sorted(c)) for b, s, c in log]}")
        self.assertGreaterEqual(len({(s, c) for s, c in selections}), 4)
        break_pool = set(SECTION_POOLS["breakdown"])
        break_choice = next(c for s, c in selections if s is HmvSection.BREAKDOWN)
        self.assertTrue(break_choice <= break_pool)
        drop_choice = next(c for s, c in selections if s is HmvSection.DROP)
        self.assertGreaterEqual(len(drop_choice), 5)   # peak: several at once


if __name__ == "__main__":
    unittest.main()
