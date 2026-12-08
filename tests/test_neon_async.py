import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TEMP = tempfile.TemporaryDirectory(prefix="dg_neon_async_tests_")
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(Path(_TEMP.name) / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _TEMP.name

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication, QGraphicsScene
import hmv.effects as effects


class NeonAsyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        effects.shutdown_neon_assets()
        with effects._neon_cache_lock:
            effects._neon_cache.clear()
        with effects._pending_neon_lock:
            effects._pending_neon_loaders.clear()

    def tearDown(self):
        effects.shutdown_neon_assets()
        self.app.processEvents()

    def make_image(self, size=32):
        image = QImage(size, size, QImage.Format.Format_RGBA8888)
        image.fill(QColor(20, 80, 160, 255))
        return image

    def test_worker_stores_and_emits_qimages_not_pixmaps(self):
        image = self.make_image()
        loader = effects._NeonAssetLoader("worker", image, QSize(32, 32), True, True)
        received = []
        loader.ready.connect(lambda key, outlines, glows: received.append((key, outlines, glows)))
        loader.run()
        self.assertEqual(len(received), 1)
        key, outlines, glows = received[0]
        self.assertEqual(key, "worker")
        self.assertEqual(len(outlines), 4)
        self.assertEqual(len(glows), 4)
        mask = effects._neon_mask(image)
        self.assertEqual(outlines, effects._tint_mask_images(mask, 0.96))
        glow = effects._blur_alpha(mask, max(2, min(8, round(32 * 0.012))))
        self.assertEqual(glows, effects._tint_mask_images(glow, 0.72))
        self.assertTrue(all(isinstance(item, QImage) for item in (*outlines, *glows)))
        self.assertIsNotNone(effects._neon_cache_get(key))

    def test_pending_loader_is_reused_for_same_asset(self):
        image = self.make_image()
        loader = Mock()
        loader.key = effects.neon_asset_key("same", image.size(), QRectF(0, 0, 32, 32), True, True)
        loader.isFinished.return_value = False
        receiver = Mock()
        with patch.object(effects, "_NeonAssetLoader", return_value=loader) as constructor:
            first = effects._start_neon_loader(
                image, "same", QRectF(0, 0, 32, 32), True, True)
            second = effects._start_neon_loader(
                image, "same", QRectF(0, 0, 32, 32), True, True, receiver)
        self.assertIs(first, loader)
        self.assertIs(second, loader)
        constructor.assert_called_once()
        loader.ready.connect.assert_called_once_with(receiver)
        loader.start.assert_called_once_with()

    def test_effect_layer_uses_cached_images_without_starting_loader(self):
        pixmap = QPixmap.fromImage(self.make_image(64))
        rect = QRectF(0, 0, 64, 64)
        key = effects.neon_asset_key("cached", pixmap.size(), rect, True, True)
        outlines = (self.make_image(64),)
        glows = (self.make_image(64),)
        effects._neon_cache_put(key, outlines, glows)
        scene = QGraphicsScene()
        layer = effects.HmvEffectLayer(scene)
        try:
            with patch.object(effects, "_start_neon_loader") as start:
                layer.set_source_pixmap(pixmap, rect, "cached")
            start.assert_not_called()
            self.assertFalse(layer._outline_item.pixmap().isNull())
            self.assertFalse(layer._glow_item.pixmap().isNull())
        finally:
            layer.dispose()

    def test_stale_async_result_cannot_replace_current_source(self):
        scene = QGraphicsScene()
        layer = effects.HmvEffectLayer(scene)
        old_pixmap = QPixmap.fromImage(self.make_image(32))
        new_pixmap = QPixmap.fromImage(self.make_image(48))
        rect = QRectF(0, 0, 64, 64)
        try:
            with patch.object(effects, "_start_neon_loader"):
                layer.set_source_pixmap(old_pixmap, rect, "old")
                old_key = layer._neon_key
                layer.set_source_pixmap(new_pixmap, rect, "new")
                new_key = layer._neon_key
            self.assertNotEqual(old_key, new_key)
            layer._on_neon_assets_ready(old_key, (self.make_image(32),), ())
            self.assertTrue(layer._outline_pixmaps == ())
            layer._on_neon_assets_ready(new_key, (self.make_image(48),), ())
            self.assertEqual(len(layer._outline_pixmaps), 1)
        finally:
            layer.dispose()

    def test_dispose_disconnects_pending_neon_result(self):
        scene = QGraphicsScene()
        layer = effects.HmvEffectLayer(scene)
        pixmap = QPixmap.fromImage(self.make_image(32))
        loader = Mock()
        try:
            with patch.object(effects, "_start_neon_loader", return_value=loader):
                layer.set_source_pixmap(pixmap, QRectF(0, 0, 32, 32), "pending")
            layer.dispose()
            loader.ready.disconnect.assert_called_once_with(layer._on_neon_assets_ready)
            self.assertIsNone(layer._neon_loader)
            self.assertEqual(layer._neon_key, "")
        finally:
            layer.dispose()

    def test_disabled_or_null_prefetch_does_not_start_worker(self):
        with patch.object(effects, "_start_neon_loader") as start:
            effects.prefetch_neon_assets(QImage(), "null", QRectF(0, 0, 1, 1), True, True)
            effects.prefetch_neon_assets(self.make_image(), "off", QRectF(0, 0, 32, 32), False, False)
        start.assert_not_called()

    def test_shutdown_waits_for_pending_workers(self):
        image = self.make_image(512)
        effects.prefetch_neon_assets(image, "shutdown", QRectF(0, 0, 512, 512), True, True)
        with effects._pending_neon_lock:
            loaders = tuple(effects._pending_neon_loaders)
        self.assertTrue(loaders)
        effects.shutdown_neon_assets()
        self.assertTrue(all(loader.isFinished() for loader in loaders))
        with effects._pending_neon_lock:
            self.assertFalse(any(loader.isRunning() for loader in effects._pending_neon_loaders))


if __name__ == "__main__":
    unittest.main()
