import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
_ISOLATED_ROOT = tempfile.TemporaryDirectory(prefix="dg_hmv_effects_")
for _key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_key] = str(Path(_ISOLATED_ROOT.name) / _key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _ISOLATED_ROOT.name

from PySide6.QtCore import QPoint, QPropertyAnimation, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QGraphicsScene,
)

from hmv.contracts import (
    EFFECT_SPECS,
    AudioSnapshot,
    EffectContext,
    HmvSection,
    MusicEvent,
    MusicEventKind,
)
from hmv.effect_widgets import AnimatedToggle, EffectControl
from hmv.effects import HmvEffectLayer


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

    def _context(self, keys=(), strength=100, intensity=1.0, snapshot=None) -> EffectContext:
        return EffectContext(
            snapshot=snapshot if snapshot is not None else AudioSnapshot(),
            intensity=intensity,
            enabled={spec.key: spec.key in keys for spec in EFFECT_SPECS},
            strengths={key: strength for key in keys},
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

    def test_neon_outline_is_thin_and_multicolor_without_glow(self):
        self.layer.update(self._context(), (), 0)
        before = self._render()
        self.layer.update(self._context(("outline",)), (), 0)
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

    def test_kick_pulse_is_not_triggered_by_beat_or_slide_events(self):
        context = self._context(("kick_pulse",))
        self.layer.update(context, (MusicEvent(MusicEventKind.BEAT),), 0)
        self.assertEqual(self.layer._source_item.scale(), self.layer._image_scale)
        self.layer.update(context, (MusicEvent(MusicEventKind.KICK),), 0)
        self.assertGreater(self.layer._source_item.scale(), self.layer._image_scale)
        self.layer.update(context, (), 500)
        self.assertAlmostEqual(self.layer._source_item.scale(), self.layer._image_scale,
                               delta=0.001)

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
                             self.layer._image_scale * 1.050001)

        self.layer.update(self._context(keys, strength=200, intensity=2.0), (), 1500)
        settled = self._render()
        unchanged = 1.0 - self._changed_pixels(before, settled) / (480 * 360)
        self.assertGreater(unchanged, 0.90)
        self.assertFalse(self._item("hmv.flash").isVisible())
        self.assertFalse(self._item("hmv.rgb_glitch").isVisible())
        self.assertFalse(self._item("hmv.distortion_ripple").isVisible())
        self.assertAlmostEqual(self.layer._source_item.scale(), self.layer._image_scale,
                               delta=0.00001)

    def test_two_hundred_percent_strength_is_stronger_but_bounded(self):
        context = self._context(("kick_pulse",), strength=100)
        event = (MusicEvent(MusicEventKind.KICK),)
        self.layer.update(context, event, 0)
        scale_100 = self.layer._source_item.scale()
        self.layer.reset()
        self.layer.update(self._context(("kick_pulse",), strength=200), event, 0)
        scale_200 = self.layer._source_item.scale()
        self.assertGreater(scale_200, scale_100)
        self.assertLessEqual(scale_200, self.layer._image_scale * 1.050001)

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

        QTest.mouseClick(toggle, Qt.MouseButton.LeftButton, pos=QPoint(20, 15))
        self.assertTrue(toggle.isChecked())
        self.assertEqual(toggle._animation.state(), QPropertyAnimation.State.Running)
        QTest.qWait(45)
        self.assertGreater(toggle.position, 0.0)
        self.assertLess(toggle.position, 1.0)
        QTest.qWait(190)
        self.assertAlmostEqual(toggle.position, 1.0, places=3)

        toggle.setFocus()
        QTest.keyClick(toggle, Qt.Key.Key_Space)
        self.assertFalse(toggle.isChecked())
        QTest.qWait(210)
        self.assertAlmostEqual(toggle.position, 0.0, places=3)
        self.assertEqual(len(clicked), 2)
        toggle.setEnabled(False)
        QTest.mouseClick(toggle, Qt.MouseButton.LeftButton, pos=QPoint(20, 15))
        self.assertFalse(toggle.isChecked())

    def test_effect_control_uses_exact_config_key_and_keeps_normal_checkboxes(self):
        spec = next(spec for spec in EFFECT_SPECS if spec.key == "rgb_glitch")
        control = EffectControl(spec, enabled=True, strength=200)
        self.addCleanup(control.deleteLater)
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
