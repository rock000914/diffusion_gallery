import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import QRectF, Qt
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
        self.assertLessEqual(self.renderer._flash.opacity(), 0.16)

    def test_source_aspect_ratio_is_not_changed(self):
        self.assertEqual(self.renderer._source.size().width(), 400)
        self.assertEqual(self.renderer._source.size().height(), 300)
        self.assertEqual(self.renderer._rect.width(), 400)
        self.assertEqual(self.renderer._rect.height(), 300)
        for item in self.renderer._prism_items:
            self.assertEqual(item.pixmap().size(), self.renderer._source.size())


if __name__ == "__main__":
    unittest.main()
