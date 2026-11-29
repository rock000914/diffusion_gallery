import faulthandler
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
ROOT = Path(tempfile.mkdtemp(prefix="dg_click_smoke_"))
FOLDER_A = ROOT / "images_a"
FOLDER_B = ROOT / "images_b"
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(ROOT / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = str(FOLDER_A)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(REPO))

import numpy as np
from PIL import Image
from shiboken6 import isValid
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QGraphicsTextItem
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QWidget
import png_viewer as pv
import hmv.effects as effects_module


class _ViewerParent(QWidget):
    def __init__(self, config):
        super().__init__()
        self._cfg = config

    def _compose_overlay(self, pixmap, path, width, height, source_ratio=1.0):
        return pixmap


class ClickFreezeSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        FOLDER_A.mkdir()
        FOLDER_B.mkdir()
        for index in range(40):
            Image.new("RGB", (96, 64), ((index * 17) % 256, 80, 140)).save(
                FOLDER_A / f"{index + 2:03d}_small.png")
        for index in range(12):
            Image.new("RGB", (128, 96), (60, 160, index * 15)).save(
                FOLDER_B / f"{index + 1:03d}_other.png")
        rng = np.random.default_rng(2435)
        pixels = rng.integers(0, 256, size=(2160, 3840, 3), dtype=np.uint8)
        cls.target = FOLDER_A / "001_large_4k.png"
        Image.fromarray(pixels).save(cls.target, compress_level=1)
        cls.other_target = FOLDER_B / "001_other.png"
        cls.app = QApplication.instance() or QApplication(sys.argv)
        cls.watchdog_dir = ROOT / "watchdog"
        cls.watchdog_dir.mkdir()
        cls.last_heartbeat = time.perf_counter()
        cls.max_heartbeat_gap = 0.0
        cls.watchdog_fired = threading.Event()
        cls.watchdog_stop = threading.Event()
        cls.watchdog_thread = threading.Thread(target=cls._watchdog, daemon=True)
        cls.watchdog_thread.start()
        cls.heartbeat_timer = QTimer()
        cls.heartbeat_timer.setTimerType(Qt.TimerType.PreciseTimer)
        cls.heartbeat_timer.setInterval(10)
        cls.heartbeat_timer.timeout.connect(cls._heartbeat)
        cls.heartbeat_timer.start()
        cls.win = None

    @classmethod
    def _heartbeat(cls):
        now = time.perf_counter()
        cls.max_heartbeat_gap = max(cls.max_heartbeat_gap, now - cls.last_heartbeat)
        cls.last_heartbeat = now

    @classmethod
    def _watchdog(cls):
        while not cls.watchdog_stop.wait(0.05):
            if time.perf_counter() - cls.last_heartbeat <= 3.0 or cls.watchdog_fired.is_set():
                continue
            cls.watchdog_fired.set()
            dump = cls.watchdog_dir / f"freeze-{time.time_ns()}.txt"
            with dump.open("w", encoding="utf-8") as stream:
                faulthandler.dump_traceback(file=stream, all_threads=True)

    @classmethod
    def tearDownClass(cls):
        if cls.win is not None:
            cls.win.close()
        cls.app.processEvents()
        cls.heartbeat_timer.stop()
        cls.watchdog_stop.set()
        cls.watchdog_thread.join(timeout=2.0)

    def pump_until(self, predicate, timeout=60.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.005)
        return False

    def visible_cell(self, path, wait_thumbnail=False):
        target = str(path)
        index = self.win._grid._pos.get(target, -1)
        self.assertGreaterEqual(index, 0)
        self.win._grid._scroll_to_idx(index)
        self.win._grid._render_visible()
        ready = self.pump_until(lambda: target in self.win._grid._visible_cells)
        self.assertTrue(ready, f"セル未生成: {target}")
        if wait_thumbnail:
            ready = self.pump_until(
                lambda: not self.win._grid._visible_cells[target].pixmap().isNull())
            self.assertTrue(ready, f"サムネイル未読込: {target}")
        return self.win._grid._visible_cells[target]

    def open_by_double_click(self, cell, path):
        started = time.perf_counter()
        QTest.mouseDClick(cell, Qt.MouseButton.LeftButton)
        ready = self.pump_until(
            lambda: self.win._full_viewer is not None
            and self.win._full_viewer.isVisible()
            and not self.win._full_viewer._pix_item.pixmap().isNull())
        elapsed = (time.perf_counter() - started) * 1000.0
        self.assertTrue(ready, f"FullViewer未表示: {path}")
        viewer = self.win._full_viewer
        self.assertEqual(viewer._cur_path, str(path))
        self.assertFalse(hasattr(viewer, "_hmv_init_widget"))
        self.assertFalse(viewer._hmv_status_lbl.isVisible())
        self.assertEqual(viewer._scene_widget.toolTip(), "")
        self.assertTrue(all(
            not button.toolTip()
            for button in viewer._toolbar.findChildren(QAbstractButton)))
        self.assertFalse(any(
            isinstance(item, QGraphicsTextItem) for item in viewer._scene.items()))
        self.assertEqual(viewer._scene_widget.findChildren(QLabel), [])
        self.assertLess(elapsed, 3000.0)
        viewer.close()
        self.app.processEvents()
        self.assertTrue(self.pump_until(lambda: self.win._full_viewer is None))
        return elapsed

    def test_click_double_click_and_folder_switch_without_freeze(self):
        self.win = pv.MainWindow(initial_path=str(FOLDER_A))
        self.win._cfg.update({
            "ss_reactive_enabled": True,
            "ss_reactive_outline": False,
            "ss_reactive_glow": False,
            "ss_anim_enabled": False,
            "fullviewer_fit_mode": "fit",
        })
        self.win.resize(1400, 900)
        self.win.show()
        self.assertTrue(self.pump_until(
            lambda: str(self.target) in self.win._grid._pos))

        original_build = pv.HmvEffectLayer._build_neon_pixmaps
        builds = 0

        def counted_build(layer):
            nonlocal builds
            builds += 1
            return original_build(layer)

        durations = []
        with patch.object(pv.HmvEffectLayer, "_build_neon_pixmaps", counted_build):
            cell = self.visible_cell(self.target, wait_thumbnail=True)
            click_started = time.perf_counter()
            QTest.mouseClick(cell, Qt.MouseButton.LeftButton)
            self.assertTrue(self.pump_until(
                lambda: self.win._preview_label.property("_preview_path") == str(self.target)
                and not self.win._preview_label.pixmap().isNull()))
            self.assertLess((time.perf_counter() - click_started) * 1000.0, 3000.0)
            for _ in range(20):
                durations.append(self.open_by_double_click(cell, self.target))

            self.win._load_folder(str(FOLDER_B))
            self.assertTrue(self.pump_until(
                lambda: str(self.other_target) in self.win._grid._pos))
            other_cell = self.visible_cell(self.other_target)
            durations.append(self.open_by_double_click(other_cell, self.other_target))

        self.assertEqual(builds, 0)
        self.assertFalse(self.watchdog_fired.is_set())
        self.assertEqual(list(self.watchdog_dir.glob("freeze-*.txt")), [])
        print("CLICK_FREEZE_SMOKE", {
            "platform": os.environ["QT_QPA_PLATFORM"],
            "cycles": len(durations),
            "max_ms": round(max(durations), 2),
            "neon_builds": builds,
            "watchdog_files": 0,
        })

    def test_neon_enabled_fullviewer_stays_responsive(self):
        config = {
            "ss_bgm_folder": "",
            "ss_voice_folder": "",
            "ss_reactive_enabled": True,
            "ss_reactive_outline": True,
            "ss_reactive_glow": True,
            "ss_anim_enabled": False,
            "fullviewer_fit_mode": "fit",
        }
        parent = _ViewerParent(config)
        target = str(self.target)
        with effects_module._neon_cache_lock:
            effects_module._neon_cache.clear()
        pv._mem_put(pv._fv_cache_key(target, 0), QImage(target))
        original_run = effects_module._NeonAssetLoader.run
        durations = []

        def timed_run(loader):
            started = time.perf_counter()
            result = original_run(loader)
            durations.append((time.perf_counter() - started) * 1000.0)
            return result

        type(self).last_heartbeat = time.perf_counter()
        type(self).max_heartbeat_gap = 0.0
        viewer = None
        try:
            with patch.object(effects_module._NeonAssetLoader, "run", timed_run):
                viewer = pv.FullViewer(parent, target, [target], fit_mode="fit")
                viewer.resize(1400, 900)
                started = time.perf_counter()
                viewer.show()
                ready = self.pump_until(
                    lambda: not viewer._pix_item.pixmap().isNull()
                    and not viewer._hmv_effects._outline_item.pixmap().isNull()
                    and not viewer._hmv_effects._glow_item.pixmap().isNull(),
                    timeout=10.0)
                elapsed = (time.perf_counter() - started) * 1000.0
            self.assertTrue(ready)
            viewer._set_hmv_status("解析を準備中")
            self.assertTrue(viewer._hmv_status_lbl.isVisible())
            self.assertGreater(
                viewer._hmv_status_lbl.y(), viewer._scene_widget.y())
            viewer._hmv_status_lbl.hide()
            self.assertGreaterEqual(len(durations), 1)
            self.assertLess(max(durations), 1500.0)
            self.assertLess(elapsed, 3000.0)
            self.assertLess(type(self).max_heartbeat_gap * 1000.0, 3000.0)
            self.assertFalse(self.watchdog_fired.is_set())
            print("NEON_CLICK_SMOKE", {
                "platform": os.environ["QT_QPA_PLATFORM"],
                "open_ms": round(elapsed, 2),
                "max_build_ms": round(max(durations), 2),
                "max_gui_gap_ms": round(type(self).max_heartbeat_gap * 1000.0, 2),
                "watchdog_files": 0,
            })
        finally:
            if viewer is not None:
                viewer.close()
            parent.close()
            self.app.processEvents()

    def test_close_stops_delayed_prefetch(self):
        config = {
            "ss_bgm_folder": "",
            "ss_voice_folder": "",
            "ss_reactive_enabled": False,
            "ss_anim_enabled": False,
            "fullviewer_fit_mode": "fit",
        }
        parent = _ViewerParent(config)
        target = str(self.target)
        viewer = pv.FullViewer(parent, target, [target], fit_mode="fit")
        viewer.show()
        try:
            self.assertTrue(self.pump_until(
                lambda: viewer._cur_path == target
                and not viewer._pix_item.pixmap().isNull()))
            with patch.object(pv, "_PixmapLoader") as loader:
                viewer._prefetch_timer.start(0)
                viewer.close()
                self.assertFalse(viewer._prefetch_timer.isActive())
                self.app.processEvents()
                loader.assert_not_called()
        finally:
            if isValid(viewer):
                viewer.close()
            parent.close()
            self.app.processEvents()

    def test_transition_hides_reactive_layers_and_restores_new_source(self):
        first = ROOT / "transition_first.png"
        second = ROOT / "transition_second.png"
        Image.new("RGB", (320, 240), (30, 90, 160)).save(first)
        Image.new("RGB", (320, 240), (150, 60, 90)).save(second)
        paths = [str(first), str(second)]
        for path in paths:
            pv._mem_put(pv._fv_cache_key(path, 0), QImage(path))
        config = {
            spec.config_key: True for spec in pv.EFFECT_SPECS
        }
        config.update({
            "ss_bgm_folder": "",
            "ss_voice_folder": "",
            "ss_reactive_enabled": True,
            "ss_reactive_intensity": 100,
            "ss_anim_enabled": True,
            "ss_anim_type": "fade",
            "ss_anim_ms": 350,
            "fullviewer_fit_mode": "fit",
        })
        parent = _ViewerParent(config)
        viewer = pv.FullViewer(parent, paths[0], paths, fit_mode="fit")
        viewer.resize(800, 600)
        try:
            viewer.show()
            self.assertTrue(self.pump_until(
                lambda: not viewer._pix_item.pixmap().isNull()
                and not viewer._hmv_effects._source_item.pixmap().isNull()))
            viewer._start_transition(viewer._pix_item.pixmap(), QPixmap(paths[1]), paths[1])
            self.assertIsNotNone(viewer._anim_state)
            self.assertFalse(viewer._hmv_effects._source_item.isVisible())
            self.assertFalse(any(item.isVisible() for item in viewer._hmv_p2._items))
            self.assertTrue(viewer._pix_item.isVisible())
            self.assertTrue(viewer._fx_item.isVisible())
            self.assertTrue(all(
                not item.isVisible()
                for item in viewer._scene.items()
                if item not in (viewer._pix_item, viewer._fx_item)))
            viewer._anim_state["started_at"] -= 1.0
            viewer._anim_step()
            self.assertIsNone(viewer._anim_state)
            self.assertTrue(viewer._hmv_effects._source_item.isVisible())
            self.assertFalse(viewer._pix_item.isVisible())
            self.assertFalse(viewer._fx_item.isVisible())
        finally:
            viewer.close()
            parent.close()
            self.app.processEvents()

    def test_settings_effect_bulk_controls_and_sync_mode_persist(self):
        config = dict(pv.HMV_PRESET_DEFAULTS)
        config.update({"ss_reactive_edm": True, "ss_anim_sync_mode": "normal"})
        parent = _ViewerParent(config)
        dialog = pv.SettingsDialog(parent, config, [".png"], "loop")
        try:
            self.assertEqual(len(dialog._hmv_setting_grid.controls), len(pv.EFFECT_SPECS))
            self.assertEqual(dialog._hmv_setting_grid._layout.rowCount(), 11)
            dialog._hmv_setting_all_on.click()
            self.assertTrue(all(
                control.toggle.isChecked()
                for control in dialog._hmv_setting_grid.controls.values()))
            dialog._hmv_setting_all_off.click()
            self.assertTrue(all(
                not control.toggle.isChecked()
                for control in dialog._hmv_setting_grid.controls.values()))
            self.assertTrue(dialog._ss_reactive_edm.isChecked())
            dialog._ss_anim_sync_mode.setCurrentIndex(
                dialog._ss_anim_sync_mode.findData("off"))
            dialog._save()
            self.assertEqual(dialog._cfg["ss_anim_sync_mode"], "off")
            self.assertFalse(dialog._cfg["ss_reactive_color_rotation"])
            self.assertTrue(dialog._cfg["ss_reactive_edm"])
        finally:
            dialog.close()
            parent.close()
            self.app.processEvents()

    def test_transition_keeps_aspect_ratio_for_different_image_sizes(self):
        portrait = ROOT / "portrait_512x768.png"
        square = ROOT / "square_1024x1024.png"
        Image.new("RGB", (512, 768), (30, 90, 160)).save(portrait)
        Image.new("RGB", (1024, 1024), (150, 60, 90)).save(square)
        paths = [str(portrait), str(square)]
        images = [QImage(path) for path in paths]
        for path, image in zip(paths, images):
            pv._mem_put(pv._fv_cache_key(path, 0), image)
        config = {
            "ss_bgm_folder": "",
            "ss_voice_folder": "",
            "ss_reactive_enabled": True,
            "ss_reactive_outline": False,
            "ss_reactive_glow": False,
            "ss_anim_enabled": True,
            "ss_anim_type": "fade",
            "ss_anim_ms": 350,
            "fullviewer_fit_mode": "fit",
        }
        parent = _ViewerParent(config)
        original_fit = pv.FullViewer._fit_transition_pixmap
        fit_calls = []

        def recorded_fit(pixmap, size):
            fitted = pixmap.scaled(
                size, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation)
            fit_calls.append((pixmap.width(), pixmap.height(),
                              fitted.width(), fitted.height()))
            return original_fit(pixmap, size)

        viewer = pv.FullViewer(parent, paths[0], paths, fit_mode="fit")
        viewer.resize(1400, 900)
        try:
            with patch.object(pv.FullViewer, "_fit_transition_pixmap",
                              staticmethod(recorded_fit)):
                viewer.show()
                self.assertTrue(self.pump_until(
                    lambda: viewer._cur_path == paths[0]
                    and not viewer._pix_item.pixmap().isNull()))
                for cycle in range(4):
                    index = 1 if cycle % 2 == 0 else 0
                    source = images[index]
                    viewer._idx = index
                    viewer._slide_dir = 1 if index else -1
                    before_calls = len(fit_calls)
                    viewer._show_image()
                    self.app.processEvents()
                    self.assertIsNotNone(viewer._anim_state)
                    self.assertEqual(
                        viewer._pix_item.pixmap().size(), source.size())
                    self.assertTrue(self.pump_until(
                        lambda: viewer._anim_state is None, timeout=5.0))
                    rect = viewer._pix_item.boundingRect()
                    source_ratio = source.width() / source.height()
                    final_ratio = rect.width() / rect.height()
                    self.assertAlmostEqual(
                        final_ratio, source_ratio,
                        delta=1.0 / source.height())
                    calls = fit_calls[before_calls:]
                    self.assertGreaterEqual(len(calls), 1)
                    for width, height, fitted_width, fitted_height in calls:
                        self.assertAlmostEqual(
                            fitted_width / fitted_height, width / height,
                            delta=1.0 / height)
        finally:
            viewer.close()
            parent.close()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
