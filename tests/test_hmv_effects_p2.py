import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QGraphicsPixmapItem, QGraphicsScene

from hmv.contracts import EFFECT_SPEC_BY_KEY, AudioSnapshot, EffectContext, HmvSection, MusicEvent, MusicEventKind
from hmv.effects_p2 import P2EffectRenderer


def make_pixmap():
    pixmap = QPixmap(400, 300)
    pixmap.fill(QColor(18, 24, 38))
    painter = QPainter(pixmap)
    for x in range(0, 400, 40):
        painter.fillRect(x, 0, 18, 300, QColor(210, 70, 120))
    for y in range(0, 300, 30):
        painter.fillRect(0, y, 400, 14, QColor(30, 180, 205))
    painter.setBrush(QColor(240, 210, 90))
    painter.setPen(QColor(255, 255, 255))
    painter.drawEllipse(QRectF(120, 60, 160, 180))
    painter.end()
    return pixmap


def render_scene(scene):
    rect = scene.sceneRect()
    image = QImage(400, 300, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.black)
    painter = QPainter(image)
    scene.render(painter, QRectF(image.rect()), rect)
    painter.end()
    return image


def difference(left, right):
    a = np.frombuffer(left.bits(), dtype=np.uint8).reshape(-1, 4).astype(np.int16)
    b = np.frombuffer(right.bits(), dtype=np.uint8).reshape(-1, 4).astype(np.int16)
    return int(np.count_nonzero(np.any(a != b, axis=1)))


class P2EffectRendererTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.scene = QGraphicsScene()
        self.scene.setSceneRect(QRectF(0, 0, 400, 300))
        self.base = QGraphicsPixmapItem(make_pixmap())
        self.base.setPos(20, 10)
        self.scene.addItem(self.base)
        self.renderer = P2EffectRenderer(self.scene)
        self.renderer.set_source_pixmap(self.base.pixmap(), QRectF(20, 10, 400, 300))
        self.app.processEvents()
        self.flat = render_scene(self.scene)

    def tearDown(self):
        self.renderer.dispose()
        self.scene.clear()
        self.app.processEvents()

    def test_each_p2_effect_has_visible_output(self):
        cases = {
            "energy_ring": (),
            "electric_arc": (MusicEvent(MusicEventKind.ONSET, strength=1.0),),
            "prism_distortion": (MusicEvent(MusicEventKind.DROP, strength=1.0),),
            "vortex": (),
            "scanline": (),
            "energy_aura": (),
            "beat_flash": (MusicEvent(MusicEventKind.BEAT, strength=1.0),),
        }
        for key, events in cases.items():
            with self.subTest(effect=key):
                self.renderer.reset()
                context = EffectContext(
                    snapshot=AudioSnapshot(playing=True, rms=0.9, sub_bass=0.9,
                                           bass=0.9, mid=0.8, high=0.9, onset=0.9,
                                           beat=0.9, section=HmvSection.DROP,
                                           drop_intensity=0.9),
                    intensity=1.0,
                    enabled={key: True},
                    strengths={key: 200},
                )
                self.renderer.update(context, events, 16.0)
                changed = difference(self.flat, render_scene(self.scene))
                self.assertGreater(changed, 20, f"{key} changed {changed} pixels")

    def test_visual_suspend_restores_flat_source_and_blocks_updates(self):
        context = EffectContext(
            snapshot=AudioSnapshot(playing=True, rms=0.9, sub_bass=0.9,
                                   bass=0.9, mid=0.8, high=0.9, onset=0.9,
                                   beat=0.9, section=HmvSection.DROP,
                                   drop_intensity=0.9),
            intensity=1.0,
            enabled={"energy_ring": True, "beat_flash": True},
            strengths={"energy_ring": 200, "beat_flash": 200},
        )
        self.renderer.update(context, (MusicEvent(MusicEventKind.BEAT),), 16.0)
        self.assertGreater(difference(self.flat, render_scene(self.scene)), 20)
        self.renderer.set_visuals_suspended(True)
        self.assertEqual(difference(self.flat, render_scene(self.scene)), 0)
        self.renderer.update(context, (MusicEvent(MusicEventKind.BEAT),), 16.0)
        self.assertEqual(difference(self.flat, render_scene(self.scene)), 0)
        self.renderer.set_visuals_suspended(False)
        self.renderer.update(context, (MusicEvent(MusicEventKind.BEAT),), 16.0)
        self.assertGreater(difference(self.flat, render_scene(self.scene)), 20)

    def test_disabled_effects_do_not_draw(self):
        context = EffectContext(enabled={key: False for key in EFFECT_SPEC_BY_KEY}, strengths={})
        self.renderer.update(context, (MusicEvent(MusicEventKind.BEAT),), 16.0)
        current = render_scene(self.scene)
        self.assertEqual(difference(self.flat, current), 0,
                         f"flat={self.flat.pixelColor(10, 10).name()} "
                         f"current={current.pixelColor(10, 10).name()} "
                         f"visible={[type(item).__name__ for item in self.scene.items() if item.isVisible()]}")
        self.assertEqual(self.renderer.view_scale, 1.0)

    def test_beat_flash_stays_translucent(self):
        context = EffectContext(
            snapshot=AudioSnapshot(playing=True, beat=1.0),
            enabled={"beat_flash": True},
            strengths={"beat_flash": 200},
        )
        self.renderer.update(context, (MusicEvent(MusicEventKind.DOWNBEAT),), 16.0)
        self.assertGreater(self.renderer._flash.opacity(), 0.0)
        self.assertLessEqual(self.renderer._flash.opacity(), 0.38)

    def test_large_sources_are_capped_before_channel_and_aura_allocation(self):
        source = QPixmap(2400, 1200)
        source.fill(QColor(20, 40, 80))
        self.renderer.set_source_pixmap(source, QRectF(0, 0, 2400, 1200))
        self.assertTrue(self.renderer._source.isNull())
        self.assertLessEqual(max(self.renderer._display.width(), self.renderer._display.height()), 896)
        self.assertEqual(self.renderer._display.size(), QSize(896, 448))
        self.renderer._ensure_channels()
        self.renderer._ensure_aura()
        for item in self.renderer._prism_items:
            self.assertEqual(item.pixmap().size(), self.renderer._display.size())
        self.assertEqual(self.renderer._aura.pixmap().size(), self.renderer._display.size())
        for item in (*self.renderer._prism_items, self.renderer._aura):
            self.assertAlmostEqual(item.scale() * item.pixmap().width(), 2400.0, delta=1.0)
            self.assertAlmostEqual(item.scale() * item.pixmap().height(), 1200.0, delta=1.0)

    def test_late_image_callbacks_after_dispose_are_ignored(self):
        self.renderer.dispose()
        self.renderer.set_source_pixmap(make_pixmap(), QRectF(20, 10, 400, 300))
        self.renderer.set_source_pixmap(QPixmap(), QRectF())
        self.renderer.reset()
        self.renderer.update(EffectContext(snapshot=AudioSnapshot(playing=True)))
        self.renderer.dispose()

    def test_source_aspect_ratio_is_not_changed(self):
        self.assertTrue(self.renderer._source.isNull())
        self.assertEqual(self.renderer._display.size().width(), 400)
        self.assertEqual(self.renderer._display.size().height(), 300)
        self.assertEqual(self.renderer._rect.width(), 400)
        self.assertEqual(self.renderer._rect.height(), 300)
        self.assertTrue(all(item.pixmap().isNull() for item in self.renderer._prism_items))
        self.renderer._ensure_channels()
        for item in self.renderer._prism_items:
            self.assertEqual(item.pixmap().size(), self.renderer._display.size())
        self.assertEqual(self.renderer._display.width() * 3, self.renderer._display.height() * 4)


if __name__ == "__main__":
    unittest.main()
