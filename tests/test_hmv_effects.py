import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATED_ROOT = tempfile.TemporaryDirectory(prefix="dg_hmv_effects_")
for _key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_key] = str(Path(_ISOLATED_ROOT.name) / _key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _ISOLATED_ROOT.name

from PySide6.QtCore import QPoint, QPointF, QPropertyAnimation, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QGraphicsScene,
)

from hmv.contracts import (
    EFFECT_CATEGORIES,
    EFFECT_SPECS,
    AudioSnapshot,
    EffectContext,
    HmvSection,
    MusicEvent,
    MusicEventKind,
    SPECTRUM_BIN_COUNT,
)
from hmv.effect_widgets import AnimatedToggle, EffectControl, EffectGrid
from hmv.effects import (
    HmvEffectLayer,
    _MAX_IMAGE_SCALE,
    _NEON_STOPS,
    _blur_alpha,
    _neon_mask,
    _tint_mask,
    _tint_mask_series,
)


_EXISTING_KEYS = (
    "kick_pulse", "outline", "glow", "beat_zoom", "line_ripple",
    "distortion_ripple", "particles", "flash", "color_rotation",
)
_P1_KEYS = (
    "bass_shockwave", "rgb_glitch", "spectrum", "particle_burst",
    "laser_sweep", "warp_tunnel",
)


def _source_pixmap() -> QPixmap:
    pixmap = QPixmap(160, 100)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.fillRect(pixmap.rect(), QColor(25, 31, 45))
    painter.fillRect(QRectF(10, 12, 54, 62), QColor(232, 72, 126))
    painter.setBrush(QColor(48, 208, 238))
    painter.drawEllipse(QRectF(79, 17, 62, 62))
    painter.setBrush(QColor(250, 190, 72))
    painter.drawPolygon([QPoint(116, 83), QPoint(145, 58), QPoint(149, 88)])
    painter.setPen(QPen(QColor(218, 242, 250), 2))
    painter.drawLine(20, 85, 92, 85)
    painter.end()
    return pixmap


def _strong_snapshot(**overrides) -> AudioSnapshot:
    values = dict(
        position_ms=1000,
        duration_ms=60000,
        playing=True,
        rms=0.78,
        sub_bass=0.90,
        bass=0.86,
        mid=0.72,
        high=0.68,
        onset=0.76,
        beat=0.82,
        bpm=120.0,
        beat_index=4,
        bar_index=1,
        beat_phase=0.08,
        bar_phase=0.12,
    )
    values.update(overrides)
    return AudioSnapshot(**values)


class HmvEffectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="dg_hmv_case_",
                                                dir=_ISOLATED_ROOT.name)
        self.env = patch.dict(os.environ, {
            "LOCALAPPDATA": str(Path(self.temp.name) / "local"),
            "APPDATA": str(Path(self.temp.name) / "roaming"),
            "PNG_VIEWER_DEFAULT_FOLDER": self.temp.name,
            "QT_QPA_PLATFORM": "offscreen",
        })
        self.env.start()
        self.scene = QGraphicsScene()
        self.scene.setSceneRect(QRectF(0, 0, 480, 360))
        self.layer = HmvEffectLayer(self.scene)
        self.layer.set_source_pixmap(_source_pixmap())
        self.layer.set_presentation_rect(QRectF(40, 30, 400, 300))
        self.presentation = QRectF(40, 30, 400, 300)

    def tearDown(self):
        self.layer.dispose()
        self.app.processEvents()
        self.env.stop()
        self.temp.cleanup()

    def _context(self, keys=(), strength=100, intensity=1.0, snapshot=None,
                 pulse_origin="center") -> EffectContext:
        return EffectContext(
            snapshot=snapshot if snapshot is not None else AudioSnapshot(),
            intensity=intensity,
            enabled={spec.key: spec.key in keys for spec in EFFECT_SPECS},
            strengths={key: strength for key in keys},
            pulse_origin=pulse_origin,
        )

    def _render(self) -> QImage:
        image = QImage(480, 360, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QColor(12, 16, 24))
        painter = QPainter(image)
        self.scene.render(painter, QRectF(0, 0, 480, 360), QRectF(0, 0, 480, 360))
        painter.end()
        return image

    @staticmethod
    def _changed_pixels(before: QImage, after: QImage, threshold=18) -> int:
        first, second = bytes(before.bits()), bytes(after.bits())
        changed = 0
        for offset in range(0, len(first), 4):
            if (abs(first[offset] - second[offset])
                    + abs(first[offset + 1] - second[offset + 1])
                    + abs(first[offset + 2] - second[offset + 2])) >= threshold:
                changed += 1
        return changed

    def _item(self, name):
        return next(item for item in self.scene.items() if item.data(0) == name)

    def _visible_effect_names(self):
        return {item.data(0) for item in self.scene.items()
                if item.isVisible() and item.data(0) != "hmv.source"}

    def test_source_is_aspect_fitted_and_view_scale_api_is_explicit(self):
        self.layer.update(self._context(), (), 0)
        rect = self.layer._source_item.mapRectToScene(self.layer._source_item.boundingRect())
        self.assertAlmostEqual(rect.width() / rect.height(), 1.6, places=3)
        self.assertAlmostEqual(rect.width(), 400.0, delta=1.0)
        self.assertAlmostEqual(rect.center(), self.presentation.center())
        self.assertEqual(self.layer.view_scale(), 1.0)
        self.assertEqual(self.layer.view_scale(1.75), 1.75)
        self.assertEqual(self.layer.view_scale(), 1.75)

    def test_scaled_source_items_keep_fitted_scene_rect_and_center(self):
        pixmap = QPixmap(2048, 1536)
        pixmap.fill(QColor(30, 70, 120))
        self.layer.set_source_pixmap(pixmap)
        self.layer.set_presentation_rect(QRectF(0, 0, 2048, 1536))
        self.layer.update(self._context(), (), 0)
        self.assertEqual(self.layer._display.size(), pixmap.size().scaled(
            QSize(896, 672), Qt.AspectRatioMode.KeepAspectRatio))
        self.assertAlmostEqual(self.layer._image_scale, 16.0 / 7.0, delta=1e-9)
        items = (self.layer._source_item, self.layer._distortion_item,
                 self.layer._glitch_item, self.layer._outline_item,
                 self.layer._glow_item)
        for item in items:
            with self.subTest(item=item.data(0)):
                rect = item.mapRectToScene(item.boundingRect())
                self.assertAlmostEqual(rect.left(), self.layer._fitted.left(), delta=1e-6)
                self.assertAlmostEqual(rect.top(), self.layer._fitted.top(), delta=1e-6)
                self.assertAlmostEqual(rect.right(), self.layer._fitted.right(), delta=1e-6)
                self.assertAlmostEqual(rect.bottom(), self.layer._fitted.bottom(), delta=1e-6)
                self.assertAlmostEqual(rect.center(), self.layer._fitted.center(), delta=1e-6)
        self.layer.set_beat_pulse_scale(1.10)
        for item in items:
            with self.subTest(pulse_item=item.data(0)):
                rect = item.mapRectToScene(item.boundingRect())
                self.assertAlmostEqual(rect.center(), self.layer._fitted.center(), delta=1e-6)

    def test_pulse_expansion_keeps_selected_origin_fixed(self):
        item = self.layer._source_item
        for origin in ("center", "top", "bottom", "left", "right"):
            with self.subTest(origin=origin):
                self.layer.update(self._context(pulse_origin=origin), (), 0)
                self.layer.set_beat_pulse_scale(1.10)
                rect = item.mapRectToScene(item.boundingRect())
                if origin == "center":
                    self.assertAlmostEqual(rect.center().x(), self.layer._fitted.center().x())
                    self.assertAlmostEqual(rect.center().y(), self.layer._fitted.center().y())
                elif origin == "top":
                    self.assertAlmostEqual(rect.top(), self.layer._fitted.top())
                elif origin == "bottom":
                    self.assertAlmostEqual(rect.bottom(), self.layer._fitted.bottom())
                elif origin == "left":
                    self.assertAlmostEqual(rect.left(), self.layer._fitted.left())
                else:
                    self.assertAlmostEqual(rect.right(), self.layer._fitted.right())
                origin = item.transformOriginPoint()
                expected_pos = self.layer._fitted.topLeft() + QPointF(
                    origin.x() * (self.layer._image_scale - 1.0),
                    origin.y() * (self.layer._image_scale - 1.0))
                self.assertEqual(item.pos(), expected_pos)

    def test_disabled_neon_skips_pixel_map_build(self):
        layer = HmvEffectLayer(self.scene)
        self.addCleanup(layer.dispose)
        layer.set_neon_enabled(False, False)
        with patch.object(layer, "_build_neon_pixmaps") as build:
            layer.set_source_pixmap(_source_pixmap())
            layer.set_presentation_rect(self.presentation)
        build.assert_not_called()
        self.assertEqual(layer._outline_pixmaps, ())
        self.assertEqual(layer._glow_pixmaps, ())
        layer.update(self._context(("outline", "glow")), (), 0)
        outline = next(item for item in self.scene.items() if item.data(0) == "hmv.outline")
        glow = next(item for item in self.scene.items() if item.data(0) == "hmv.glow")
        self.assertFalse(outline.isVisible())
        self.assertFalse(glow.isVisible())

    def test_neon_generation_is_selective(self):
        self.layer.set_neon_enabled(True, False)
        self.assertEqual(len(self.layer._outline_pixmaps), 4)
        self.assertEqual(self.layer._glow_pixmaps, ())
        self.layer.set_neon_enabled(False, True)
        self.assertEqual(self.layer._outline_pixmaps, ())
        self.assertEqual(len(self.layer._glow_pixmaps), 4)

    def test_tint_mask_matches_pixel_reference(self):
        width, height = 13, 9
        mask = QImage(width, height, QImage.Format.Format_Alpha8)
        bits = mask.bits()
        for index in range(len(bits)):
            bits[index] = 0 if index % 3 == 0 else 255
        for phase in (0.0, 0.25, 0.5, 0.75):
            for opacity in (0.72, 0.96):
                with self.subTest(phase=phase, opacity=opacity):
                    image = _tint_mask(mask, phase, opacity).toImage()
                    for y in range(height):
                        for x in range(width):
                            position = ((phase + x / width * 0.72
                                         + y / height * 0.28) % 1.0) * 3
                            index = min(2, int(position))
                            blend = position - index
                            rgb = tuple(round(a + (b - a) * blend)
                                        for a, b in zip(_NEON_STOPS[index],
                                                        _NEON_STOPS[index + 1]))
                            alpha = round(bits[y * mask.bytesPerLine() + x] * opacity)
                            actual = image.pixelColor(x, y).getRgb()
                            self.assertEqual(actual[3], alpha)
                            if alpha:
                                for actual_channel, expected_channel in zip(actual[:3], rgb):
                                    self.assertLessEqual(abs(actual_channel - expected_channel), 1)

    def test_neon_mask_matches_pixel_reference(self):
        width, height = 17, 11
        image = QImage(width, height, QImage.Format.Format_RGBA8888)
        bits = image.bits()
        rng = np.random.default_rng(2435)
        rgba = rng.integers(0, 256, size=(height, width, 4), dtype=np.uint8)
        for y in range(height):
            for x in range(width):
                offset = (y * image.bytesPerLine() + x * 4)
                bits[offset:offset + 4] = rgba[y, x].tobytes()
        actual = _neon_mask(image)
        actual_bits = actual.bits()
        for y in range(height):
            for x in range(width):
                alpha = int(rgba[y, x, 3])
                luminance = (int(rgba[y, x, 0]) * 54
                             + int(rgba[y, x, 1]) * 183
                             + int(rgba[y, x, 2]) * 19) >> 8
                gradient = 0
                for nx, ny in ((x - 1, y), (x + 1, y),
                               (x, y - 1), (x, y + 1)):
                    if 0 <= nx < width and 0 <= ny < height:
                        other = rgba[ny, nx]
                        other_alpha = int(other[3])
                        other_luminance = (int(other[0]) * 54
                                           + int(other[1]) * 183
                                           + int(other[2]) * 19) >> 8
                    else:
                        other_alpha = 0
                        other_luminance = 0
                    gradient = max(
                        gradient,
                        abs(luminance - other_luminance)
                        + abs(alpha - other_alpha) // 3,
                    )
                expected = min(255, 110 + gradient * 2) if gradient >= 26 and alpha else 0
                self.assertEqual(
                    actual_bits[y * actual.bytesPerLine() + x], expected,
                    f"mask mismatch at ({x}, {y})")

    def test_blur_alpha_matches_pixel_reference(self):
        width, height = 13, 9
        mask = QImage(width, height, QImage.Format.Format_Alpha8)
        bits = mask.bits()
        rng = np.random.default_rng(2436)
        values = rng.integers(0, 256, size=(height, width), dtype=np.uint8)
        for y in range(height):
            for x in range(width):
                bits[y * mask.bytesPerLine() + x] = int(values[y, x])
        source = bytes(mask.bits())
        for radius in (0, 2, 8):
            with self.subTest(radius=radius):
                horizontal = bytearray(mask.bytesPerLine() * height)
                for y in range(height):
                    row = y * mask.bytesPerLine()
                    total = sum(source[row + x]
                                for x in range(min(radius + 1, width)))
                    for x in range(width):
                        if x > radius:
                            total -= source[row + x - radius - 1]
                        if x > 0 and x + radius < width:
                            total += source[row + x + radius]
                        horizontal[row + x] = total // (radius * 2 + 1)
                actual = _blur_alpha(mask, radius)
                actual_bits = actual.bits()
                for y in range(height):
                    for x in range(width):
                        total = sum(horizontal[ny * mask.bytesPerLine() + x]
                                    for ny in range(min(radius + 1, height)))
                        for ny in range(height):
                            if ny > radius:
                                total -= horizontal[(ny - radius - 1)
                                                     * mask.bytesPerLine() + x]
                            if ny > 0 and ny + radius < height:
                                total += horizontal[(ny + radius)
                                                     * mask.bytesPerLine() + x]
                            expected = total // (radius * 2 + 1)
                            self.assertEqual(
                                actual_bits[ny * actual.bytesPerLine() + x],
                                expected,
                                f"blur mismatch at ({x}, {ny})")

    def test_tint_mask_series_matches_single_frame_reference(self):
        width, height = 13, 9
        mask = QImage(width, height, QImage.Format.Format_Alpha8)
        bits = mask.bits()
        rng = np.random.default_rng(2437)
        for index in range(len(bits)):
            bits[index] = 255 if rng.integers(0, 2) else 0
        frames = _tint_mask_series(mask, 1.0)
        self.assertEqual(len(frames), 4)
        for phase, frame in zip((0.0, 0.25, 0.5, 0.75), frames):
            reference = _tint_mask(mask, phase, 1.0).toImage()
            actual = frame.toImage()
            for y in range(height):
                for x in range(width):
                    expected = reference.pixelColor(x, y).getRgb()
                    value = actual.pixelColor(x, y).getRgb()
                    self.assertEqual(value[3], expected[3])
                    for actual_channel, expected_channel in zip(value[:3], expected[:3]):
                        self.assertLessEqual(
                            abs(actual_channel - expected_channel), 1)
        for opacity in (0.72, 0.96):
            frame = _tint_mask_series(mask, opacity)[0].toImage()
            for y in range(height):
                for x in range(width):
                    expected_alpha = round(
                        bits[y * mask.bytesPerLine() + x] * opacity)
                    self.assertEqual(frame.pixelColor(x, y).alpha(), expected_alpha)

    def test_neon_outline_is_thin_and_multicolor_without_glow(self):
        loud = AudioSnapshot(playing=True, rms=0.8, sub_bass=0.8, bass=0.8,
                             mid=0.8, high=0.8, onset=0.8, beat=0.8)
        self.layer.update(self._context(snapshot=loud), (), 0)
        before = self._render()
        self.layer.update(self._context(("outline",), snapshot=loud), (), 0)
        after = self._render()
        self.assertTrue(self._item("hmv.outline").isVisible())
        self.assertFalse(self._item("hmv.glow").isVisible())
        self.assertGreater(self._changed_pixels(before, after), 100)

        first, second = bytes(before.bits()), bytes(after.bits())
        left = int(self.layer._fitted.left())
        columns = []
        for x in range(left - 1, left + 4):
            count = 0
            for y in range(int(self.layer._fitted.top()), int(self.layer._fitted.bottom())):
                offset = (y * 480 + x) * 4
                if sum(abs(first[offset + c] - second[offset + c]) for c in range(3)) >= 18:
                    count += 1
            columns.append(count)
        colors = {
            tuple(second[offset + c] for c in range(3))
            for offset in range(0, len(second), 4)
            if sum(abs(first[offset + c] - second[offset + c]) for c in range(3)) >= 18
        }
        self.assertLessEqual(sum(count > 100 for count in columns), 2)
        self.assertGreaterEqual(len(colors), 20)

    def test_line_ripple_and_distortion_ripple_are_independent(self):
        self.layer.update(self._context(), (), 0)
        before = self._render()
        source_key = self.layer._source_item.pixmap().cacheKey()
        self.layer.update(
            self._context(("line_ripple",), snapshot=_strong_snapshot()),
            (MusicEvent(MusicEventKind.BEAT),), 16)
        line_image = self._render()
        self.assertTrue(self._item("hmv.line_ripple").isVisible())
        self.assertFalse(self._item("hmv.distortion_ripple").isVisible())
        self.assertGreater(self._changed_pixels(before, line_image), 30)
        self.assertEqual(self.layer._source_item.pixmap().cacheKey(), source_key)

        self.layer.reset()
        before = self._render()
        self.layer.update(
            self._context(("distortion_ripple",), snapshot=_strong_snapshot()),
            (MusicEvent(MusicEventKind.DOWNBEAT),), 16)
        distortion_image = self._render()
        self.assertTrue(self._item("hmv.distortion_ripple").isVisible())
        self.assertFalse(any(item.isVisible() and item.data(0) == "hmv.line_ripple"
                             for item in self.scene.items()))
        self.assertGreater(self._changed_pixels(before, distortion_image), 30)
        self.assertEqual(self.layer._source_item.pixmap().cacheKey(), source_key)

    def test_strengthened_effects_change_substantial_pixels(self):
        # v2.43.17 visibility pass: stroke/particle effects must cover a
        # substantial number of pixels at strength 100 (they used to be
        # hairline-thin and effectively invisible).
        cases = {
            "line_ripple": (MusicEventKind.BEAT, 3000),
            "bass_shockwave": (MusicEventKind.KICK, 3000),
            "particle_burst": (MusicEventKind.DROP, 900),
            "particles": (MusicEventKind.BEAT, 250),
        }
        for key, (kind, floor) in cases.items():
            with self.subTest(effect=key):
                self.layer.reset()
                self.layer.update(self._context(), (), 0)
                base = self._render()
                best = 0
                for frame in range(40):
                    events = (MusicEvent(kind),) if frame == 1 else ()
                    self.layer.update(
                        self._context((key,), snapshot=_strong_snapshot()),
                        events, 16)
                    best = max(best, self._changed_pixels(base, self._render()))
                self.assertGreater(best, floor,
                                   f"{key} changed only {best} pixels")

    def test_each_p1_effect_changes_visible_pixels_during_playback(self):
        cases = {
            "bass_shockwave": (MusicEventKind.KICK,),
            "rgb_glitch": (MusicEventKind.ONSET,),
            "spectrum": (),
            "particle_burst": (MusicEventKind.DROP,),
            "laser_sweep": (MusicEventKind.DOWNBEAT,),
            "warp_tunnel": (MusicEventKind.DOWNBEAT,),
        }
        for key, kinds in cases.items():
            with self.subTest(effect=key):
                self.layer.reset()
                self.layer.update(self._context(), (), 0)
                before = self._render()
                snapshot = _strong_snapshot(
                    section=HmvSection.DROP if key == "particle_burst" else HmvSection.NORMAL,
                    drop_intensity=1.0 if key == "particle_burst" else 0.0,
                )
                self.layer.update(
                    self._context((key,), snapshot=snapshot),
                    tuple(MusicEvent(kind) for kind in kinds), 16)
                after = self._render()
                self.assertGreater(self._changed_pixels(before, after), 20)
                if key != "spectrum":
                    self.assertTrue(self._item(f"hmv.{key}").isVisible())

    def test_spectrum_renderer_uses_measured_bins_without_synthetic_modulation(self):
        measured = tuple([0.0] * (SPECTRUM_BIN_COUNT - 1) + [1.0])
        snapshot = _strong_snapshot(rms=0.0, sub_bass=0.0, bass=0.0,
                                    mid=0.0, high=0.0, spectrum=measured)
        self.layer.update(self._context(("spectrum",), snapshot=snapshot), dt_ms=1000)
        self.assertGreater(self.layer._spectrum_levels[-1], 0.99)
        self.assertLess(max(self.layer._spectrum_levels[:-1]), 0.001)
        self.assertEqual(self.layer._spectrum_item.levels, tuple(self.layer._spectrum_levels))

    def test_kick_pulse_is_not_triggered_by_beat_or_slide_events(self):
        context = self._context(("kick_pulse",))
        self.layer.update(context, (MusicEvent(MusicEventKind.BEAT),), 0)
        self.assertEqual(self.layer._source_item.scale(), self.layer._image_scale)
        self.layer.update(context, (MusicEvent(MusicEventKind.KICK),), 0)
        self.assertGreater(self.layer._source_item.scale(), self.layer._image_scale)
        self.layer.update(context, (), 700)
        self.assertAlmostEqual(self.layer._source_item.scale(), self.layer._image_scale,
                               delta=0.001)

    def test_combined_kick_beat_and_transition_pulse_respects_final_cap(self):
        context = self._context(
            ("kick_pulse", "beat_zoom"), strength=200, intensity=2.0,
            snapshot=_strong_snapshot(),
        )
        self.layer.set_beat_pulse_scale(1.10)
        self.layer.update(
            context,
            (MusicEvent(MusicEventKind.KICK), MusicEvent(MusicEventKind.BEAT)),
            0,
        )
        expected = self.layer._image_scale * _MAX_IMAGE_SCALE
        for item in (self.layer._source_item, self.layer._distortion_item,
                     self.layer._glitch_item, self.layer._outline_item,
                     self.layer._glow_item):
            with self.subTest(item=item.data(0)):
                self.assertAlmostEqual(item.scale(), expected, delta=1e-6)

    def test_beat_and_bar_indices_drive_separate_synchronized_effects(self):
        keys = ("beat_zoom", "line_ripple", "distortion_ripple")
        self.layer.update(
            self._context(keys, snapshot=_strong_snapshot(beat_index=1, bar_index=-1)),
            (), 0)
        self.assertGreater(self.layer._source_item.scale(), self.layer._image_scale)
        self.assertTrue(self._item("hmv.line_ripple").isVisible())
        self.assertFalse(self._item("hmv.distortion_ripple").isVisible())

        self.layer.reset()
        self.layer.update(
            self._context(keys, snapshot=_strong_snapshot(beat_index=2, bar_index=0)),
            (), 0)
        self.assertTrue(self._item("hmv.line_ripple").isVisible())
        self.assertTrue(self._item("hmv.distortion_ripple").isVisible())

    def test_drop_combination_is_capped_and_does_not_destroy_readability(self):
        keys = _EXISTING_KEYS + _P1_KEYS
        snapshot = _strong_snapshot(section=HmvSection.DROP, drop_intensity=1.0)
        events = tuple(MusicEvent(kind) for kind in (
            MusicEventKind.KICK, MusicEventKind.BEAT, MusicEventKind.DOWNBEAT,
            MusicEventKind.ONSET, MusicEventKind.DROP,
        ))
        self.layer.update(self._context(), (), 0)
        before = self._render()
        self.layer.update(self._context(keys, strength=200, intensity=2.0,
                                        snapshot=snapshot), events, 16)
        combined = self._render()
        self.assertGreater(self._changed_pixels(before, combined), 500)
        self.assertLessEqual(self._item("hmv.flash").opacity(), 0.120001)
        self.assertLessEqual(self.layer._source_item.scale(),
                             self.layer._image_scale * 1.120001)

        self.layer.update(self._context(keys, strength=200, intensity=2.0), (), 1500)
        settled = self._render()
        unchanged = 1.0 - self._changed_pixels(before, settled) / (480 * 360)
        self.assertGreater(unchanged, 0.90)
        self.assertFalse(self._item("hmv.flash").isVisible())
        self.assertFalse(self._item("hmv.rgb_glitch").isVisible())
        self.assertFalse(self._item("hmv.distortion_ripple").isVisible())
        self.assertAlmostEqual(self.layer._source_item.scale(), self.layer._image_scale,
                               delta=0.0002)

    def test_two_hundred_percent_strength_is_stronger_but_bounded(self):
        context = self._context(("kick_pulse",), strength=100)
        event = (MusicEvent(MusicEventKind.KICK),)
        self.layer.update(context, event, 0)
        scale_100 = self.layer._source_item.scale()
        self.assertGreaterEqual(scale_100, self.layer._image_scale * 1.06)
        self.layer.reset()
        self.layer.update(self._context(("kick_pulse",), strength=200), event, 0)
        scale_200 = self.layer._source_item.scale()
        self.assertGreater(scale_200, scale_100)
        self.assertLessEqual(scale_200, self.layer._image_scale * 1.100001)

    def test_motion_is_frame_rate_independent(self):
        def render_after(frame_ms):
            self.layer.reset()
            snapshot = _strong_snapshot(bpm=0.0, beat_index=-1, bar_index=-1,
                                        section=HmvSection.DROP, drop_intensity=0.8)
            context = self._context(("particle_burst", "rgb_glitch", "warp_tunnel"),
                                    snapshot=snapshot)
            self.layer.update(context, (MusicEvent(MusicEventKind.DROP),), frame_ms)
            for _ in range(320 // frame_ms - 1):
                self.layer.update(context, (), frame_ms)
            return self._render()

        at_30 = render_after(32)
        at_60 = render_after(16)
        self.assertLessEqual(self._changed_pixels(at_30, at_60, threshold=4), 2)

    def test_disabled_effects_hide_immediately_even_with_dt_zero(self):
        self.layer.update(self._context(), (), 0)
        baseline = self._render()
        events = (MusicEvent(MusicEventKind.KICK), MusicEvent(MusicEventKind.DROP))
        self.layer.update(self._context(snapshot=_strong_snapshot()), events, 16)
        self.assertEqual(self._visible_effect_names(), set())
        self.assertEqual(self._changed_pixels(baseline, self._render()), 0)

        self.layer.update(self._context(("outline",)), (), 0)
        self.assertIn("hmv.outline", self._visible_effect_names())
        self.layer.update(self._context(("outline",), strength=0), (), 0)
        self.assertEqual(self._visible_effect_names(), set())
        self.layer.update(self._context(("outline",), intensity=0.0), (), 0)
        self.assertEqual(self._visible_effect_names(), set())
        self.assertEqual(self._changed_pixels(baseline, self._render()), 0)

    def test_reset_and_dispose_clear_owned_scene_items(self):
        self.layer.update(
            self._context(("particle_burst",), snapshot=_strong_snapshot()),
            (MusicEvent(MusicEventKind.DROP),), 16)
        self.assertGreater(len(self.scene.items()), 10)
        self.layer.reset()
        self.assertEqual(self._visible_effect_names(), set())
        self.layer.dispose()
        self.assertEqual(self.scene.items(), [])
        self.layer.dispose()
        self.layer.update(self._context(), (), 16)

    def test_effect_grid_is_two_column_and_bulk_toggle_preserves_strength(self):
        grid = EffectGrid(columns=2)
        self.addCleanup(grid.deleteLater)
        states = []
        for index, spec in enumerate(EFFECT_SPECS):
            control = EffectControl(spec, enabled=bool(index % 2), strength=100 + index)
            control.state_changed.connect(states.append)
            grid.add_control(control)
        grid.show()
        self.app.processEvents()
        self.assertEqual(len(grid.controls), len(EFFECT_SPECS))
        # [v2.43.50] V38 Part5 S: grouped under category headings -
        # one heading row per category plus ceil(n/2) control rows.
        expected_rows = sum(1 + (len(keys) + 1) // 2
                            for _label, keys in EFFECT_CATEGORIES)
        self.assertEqual(grid._layout.rowCount(), expected_rows)
        self.assertEqual(len(grid.headings), len(EFFECT_CATEGORIES))
        for control in grid.controls.values():
            position = grid._layout.getItemPosition(grid._layout.indexOf(control))
            self.assertEqual(position[2:], (1, 1))
            self.assertTrue(control._compact)
        before = len(states)
        grid.set_all_enabled(True)
        self.assertEqual(len(states), before)
        self.assertTrue(all(control.toggle.isChecked() for control in grid.controls.values()))
        self.assertEqual(
            [control.strength for control in grid.controls.values()],
            [100 + index for index in range(len(EFFECT_SPECS))],
        )
        grid.set_all_enabled(False, emit=True)
        self.assertEqual(len(states), before + len(EFFECT_SPECS))
        self.assertTrue(all(not control.toggle.isChecked() for control in grid.controls.values()))

    def test_visual_suspend_hides_effects_and_blocks_updates(self):
        context = self._context(("outline", "glow", "kick_pulse"), strength=160)
        self.layer.update(context, (), 16.0)
        self.assertTrue(self._visible_effect_names())
        self.layer.set_visuals_suspended(True)
        self.layer.set_source_visible(False)
        self.assertEqual(self._visible_effect_names(), set())
        before = self._render()
        self.layer.update(context, (), 16.0)
        self.assertEqual(self._changed_pixels(before, self._render()), 0)
        self.layer.set_visuals_suspended(False)
        self.layer.set_source_visible(True)
        self.layer.update(context, (), 16.0)
        self.assertTrue(self._visible_effect_names())

    def test_animated_toggle_supports_mouse_keyboard_focus_and_animation(self):
        toggle = AnimatedToggle("ネオン輪郭")
        toggle.resize(190, 30)
        toggle.show()
        self.app.processEvents()
        self.addCleanup(toggle.deleteLater)
        self.assertEqual(toggle.accessibleName(), "ネオン輪郭")
        self.assertEqual(toggle.focusPolicy(), Qt.FocusPolicy.StrongFocus)
        clicked = []
        toggle.clicked.connect(lambda: clicked.append(True))

        def wait_for_position(predicate, timeout=2.0):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline and not predicate():
                QTest.qWait(5)
            self.assertTrue(predicate(), f"animation position={toggle.position}")

        QTest.mouseClick(toggle, Qt.MouseButton.LeftButton, pos=QPoint(20, 15))
        self.assertTrue(toggle.isChecked())
        self.assertEqual(toggle._animation.state(), QPropertyAnimation.State.Running)
        wait_for_position(lambda: 0.0 < toggle.position < 1.0)
        wait_for_position(lambda: abs(toggle.position - 1.0) < 0.001)

        toggle.setFocus()
        QTest.keyClick(toggle, Qt.Key.Key_Space)
        self.assertFalse(toggle.isChecked())
        wait_for_position(lambda: abs(toggle.position) < 0.001)
        self.assertEqual(len(clicked), 2)
        toggle.setEnabled(False)
        QTest.mouseClick(toggle, Qt.MouseButton.LeftButton, pos=QPoint(20, 15))
        self.assertFalse(toggle.isChecked())

    def test_effect_control_uses_exact_config_key_and_keeps_normal_checkboxes(self):
        spec = next(spec for spec in EFFECT_SPECS if spec.key == "rgb_glitch")
        control = EffectControl(spec, enabled=True, strength=200)
        self.addCleanup(control.deleteLater)
        control.resize(520, 90)
        control.show()
        self.app.processEvents()
        self.assertEqual(control.layout().count(), 2)
        self.assertIsNotNone(control.layout().itemAt(0).layout())
        self.assertIsNotNone(control.layout().itemAt(1).layout())
        self.assertLess(control.toggle.y(), control.strength_slider.y())
        self.assertEqual(control.config, {spec.config_key: True})
        self.assertEqual(control.strength_slider.maximum(), 200)
        self.assertEqual(control.context_mappings(),
                         ({"rgb_glitch": True}, {"rgb_glitch": 200}))
        states = []
        control.state_changed.connect(states.append)
        control.set_config({spec.config_key: False})
        control.strength = 150
        self.assertEqual(control.config, {spec.config_key: False})
        self.assertEqual(control.effect_state(), {"enabled": False, "strength": 150})
        self.assertEqual(states[-1], {"enabled": False, "strength": 150})

        normal = QCheckBox("multi-select")
        self.addCleanup(normal.deleteLater)
        self.assertNotIsInstance(normal, AnimatedToggle)
        self.assertEqual(normal.styleSheet(), "")
        self.assertEqual(self.app.styleSheet(), "")


if __name__ == "__main__":
    unittest.main()
