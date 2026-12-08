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
    "moving_light", "laser_curtain", "kaleidoscope", "flare_burst",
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
            for frame in range(6):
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
