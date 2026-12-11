"""FIX_PROMPT_V38 Part 5 verification (v2.43.50): effect categories,
category-capped rotation (incl. DJ pools), grouped settings/FX UI
data, and the overall-strength multiplier.

Run:  python -m unittest tests.test_v38_part5 -v
"""
import os
import random
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATED = tempfile.TemporaryDirectory(prefix="dg_v38_p5_")
for _key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_key] = str(Path(_ISOLATED.name) / _key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _ISOLATED.name
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QGraphicsScene

from hmv.contracts import (
    EFFECT_CATEGORIES,
    EFFECT_CATEGORY_BY_KEY,
    EFFECT_SPECS,
    AudioSnapshot,
    EffectContext,
    HmvSection,
    effect_category,
)
from hmv.effects import HmvEffectLayer
from hmv.gpu_adapter import GpuFxAdapter
from hmv.rotation import DjRotation, RandomRotation, SECTION_POOLS

ALL_KEYS = [s.key for s in EFFECT_SPECS]
W, H = 480, 360
PRESENTATION = QRectF(40, 30, 400, 300)


def _loud(beat_index=8):
    return AudioSnapshot(
        playing=True, rms=0.9, sub_bass=0.9, bass=0.9, mid=0.9, high=0.9,
        onset=0.9, beat=0.9, beat_index=beat_index, beat_phase=0.5,
        bpm=128.0, bar_index=beat_index // 4, bar_phase=0.5,
        spectrum=(0.85,) * 24, section=HmvSection.DROP, drop_intensity=0.9)


def _context(keys, overall=1.0, strength=100.0):
    return EffectContext(
        snapshot=_loud(), intensity=1.0, overall_strength=overall,
        enabled={s.key: s.key in keys for s in EFFECT_SPECS},
        strengths={k: strength for k in keys})


def _photo_pixmap():
    image = QImage(160, 100, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    painter.fillRect(image.rect(), QColor(46, 54, 78))
    painter.fillRect(20, 15, 60, 45, QColor(200, 120, 60))
    painter.fillRect(90, 55, 50, 35, QColor(60, 140, 200))
    painter.end()
    return QPixmap.fromImage(image)


def _render(scene):
    image = QImage(W, H, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(12, 16, 24))
    painter = QPainter(image)
    scene.render(painter, QRectF(0, 0, W, H), QRectF(0, 0, W, H))
    painter.end()
    return image


def _changed(a, b, threshold=18):
    ca = a.convertToFormat(QImage.Format.Format_RGBA8888)
    cb = b.convertToFormat(QImage.Format.Format_RGBA8888)
    pa, pb = bytes(ca.bits()), bytes(cb.bits())
    return sum(1 for i in range(0, len(pa), 4)
               if (abs(pa[i] - pb[i]) + abs(pa[i + 1] - pb[i + 1])
                   + abs(pa[i + 2] - pb[i + 2])) >= threshold)


class CategoryDefinitionTests(unittest.TestCase):
    def test_categories_partition_all_effects_exactly_once(self):
        self.assertEqual(len(EFFECT_CATEGORIES), 10)
        flat = [key for _label, keys in EFFECT_CATEGORIES for key in keys]
        self.assertEqual(len(flat), 39)                 # kaleidoscope removed
        self.assertEqual(len(flat), len(set(flat)))     # no duplicates
        self.assertEqual(sorted(flat), sorted(ALL_KEYS))
        for key in ALL_KEYS:
            self.assertEqual(effect_category(key),
                             EFFECT_CATEGORY_BY_KEY[key])
            self.assertTrue(effect_category(key))
        self.assertEqual(effect_category("no_such_effect"), "")


class RotationCategoryTests(unittest.TestCase):
    def _assert_capped(self, selection, candidates):
        cats = [effect_category(k) or k for k in selection]
        self.assertEqual(len(cats), len(set(cats)),
                         f"same-category pair in {sorted(selection)}")
        self.assertTrue(set(selection).issubset(set(candidates)))

    def test_long_run_random_rotation_never_repeats_category(self):
        rng = random.Random(20261209)
        rot = RandomRotation(rng=rng)
        for beat in range(4000):
            rot.update(beat, ALL_KEYS)
        selections = [sel for _beat, sel in rot.log]
        self.assertGreater(len(selections), 300)
        for sel in selections:
            self._assert_capped(sel, ALL_KEYS)
            self.assertTrue(3 <= len(sel) <= 5, sorted(sel))
        print(f"\n[V38P5 rotation] selections={len(selections)} "
              f"sizes={sorted({len(s) for s in selections})}")

    def test_long_run_dj_rotation_never_repeats_category(self):
        rng = random.Random(99)
        rot = DjRotation(rng=rng)
        sections = [HmvSection.BREAKDOWN, HmvSection.BUILD_UP,
                    HmvSection.PRE_DROP, HmvSection.DROP, HmvSection.NORMAL]
        beat = 0
        for section in sections * 30:
            for _ in range(16):
                beat += 1
                rot.update(beat, ALL_KEYS, section=section,
                           drop_intensity=0.95 if section is HmvSection.DROP else 0.2)
        self.assertTrue(rot.section_log)
        for _beat, section, sel in rot.section_log:
            self._assert_capped(sel, ALL_KEYS)
            name = getattr(section, "value", section)
            pool = SECTION_POOLS.get(str(name or "normal"), ())
            if pool:
                self.assertTrue(set(sel).issubset(set(pool)),
                                f"{name}: {sorted(sel)}")
        print(f"\n[V38P5 DJ] selections={len(rot.section_log)} all category-unique")

    def test_partial_enabled_pool_still_capped(self):
        # Only same-category pairs available plus one outsider: the
        # selection must still hold at most one per category.
        rot = RandomRotation(rng=random.Random(4))
        pool = ["glow", "flash", "outline", "smoke"]
        for beat in range(0, 400):
            sel = rot.update(beat, pool)
            self._assert_capped(sel, pool)


class OverallStrengthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_context_scaled_strength_multiplies_overall(self):
        for overall, expected in ((0.0, 0.0), (0.5, 0.5), (1.0, 1.0), (2.0, 2.0)):
            ctx = _context(("glow",), overall=overall, strength=100.0)
            self.assertAlmostEqual(ctx.scaled_strength("glow"), expected)
        clamped = _context(("glow",), overall=9.0, strength=100.0)
        self.assertEqual(clamped.overall_strength, 2.0)
        self.assertAlmostEqual(clamped.scaled_strength("glow"), 2.0)

    def test_cpu_glow_opacity_and_pixels_follow_overall(self):
        results = {}
        for overall in (0.5, 1.0, 2.0):
            scene = QGraphicsScene(0, 0, W, H)
            layer = HmvEffectLayer(scene)
            layer.set_source_pixmap(_photo_pixmap(), PRESENTATION)
            layer.reset()
            layer.update(_context((), overall=overall), (), 16)
            base = _render(scene)
            for _ in range(6):
                layer.update(_context(("glow",), overall=overall), (), 16)
            results[overall] = (layer._glow_item.opacity(),
                                _changed(base, _render(scene)))
            layer.dispose()
            scene.clear()
        print(f"\n[V38P5 overall CPU glow] {results}")
        self.assertLess(results[0.5][0], results[1.0][0])
        self.assertLess(results[1.0][0], results[2.0][0])
        self.assertLess(results[0.5][1], results[2.0][1])
        self.assertGreater(results[0.5][1], 0)

    def test_gpu_params_follow_overall(self):
        blooms = {}
        for overall in (0.5, 1.0, 2.0):
            adapter = GpuFxAdapter()
            params = adapter.update(_context(("glow",), overall=overall), (), 16)
            blooms[overall] = params.bloom_str
        print(f"\n[V38P5 overall GPU bloom_str] {blooms}")
        self.assertLess(blooms[0.5], blooms[1.0])
        self.assertLess(blooms[1.0], blooms[2.0])

    def test_zero_overall_disables_effect(self):
        ctx = _context(("glow",), overall=0.0)
        self.assertEqual(ctx.scaled_strength("glow"), 0.0)
        adapter = GpuFxAdapter()
        params = adapter.update(ctx, (), 16)
        self.assertEqual(params.bloom_str, 0.0)


if __name__ == "__main__":
    unittest.main()
