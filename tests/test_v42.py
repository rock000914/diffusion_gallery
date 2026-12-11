"""FIX_PROMPT_V42 regression tests (v2.43.52).

#1 toolbar: one row whenever the window is wide enough, otherwise wrap by
   whole purpose groups (2 rows, then 3).
#2 Return key: address bar gets its native Return, grid Return still opens
   the full viewer, numpad Enter too.
#3/#4 GPU shaders: audio_ring radius is continuous at the atan wrap, and
   moving_light no longer has a hard half-plane step.  These two need a
   real OpenGL context and are skipped when QT_QPA_PLATFORM=offscreen.

Run:  python -m unittest tests.test_v42 -v
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parents[1]
_ISO = tempfile.TemporaryDirectory(prefix="dg_v42_")
for _k in ("LOCALAPPDATA", "APPDATA"):
    os.environ.setdefault(_k, str(Path(_ISO.name) / _k))
os.environ.setdefault("PNG_VIEWER_DEFAULT_FOLDER", _ISO.name)
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(_ROOT))

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import png_viewer as pv
from hmv.contracts import (EFFECT_SPECS, AudioSnapshot, EffectContext)


def _app():
    return QApplication.instance() or QApplication([])


# ────────────────────────────────────────────────────────────── toolbar #1
class ToolbarSingleRowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()
        cls.win = pv.MainWindow(initial_path=_ISO.name)
        cls.win.show()
        cls.app.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        cls.app.processEvents()

    def _reflow_at(self, width):
        self.win.resize(width, 900)
        for _ in range(4):
            self.app.processEvents()
        self.win._toolbar_mode = None
        self.win._reflow_toolbar()
        self.app.processEvents()
        return self.win._toolbar_mode

    def _row_groups(self):
        rows = {}
        for idx, layout in enumerate(
                (self.win._toolbar_row1, self.win._toolbar_row2,
                 self.win._toolbar_row3), 1):
            names = set()
            for i in range(layout.count()):
                item = layout.itemAt(i)
                w = item.widget() if item is not None else None
                if w is not None:
                    name = str(w.property("_toolbar_group") or "")
                    if name:
                        names.add(name)
            rows[idx] = names
        return rows

    def test_wide_window_keeps_all_groups_on_one_row(self):
        mode = self._reflow_at(1920)
        print(f"\n[V42 toolbar] 1920px mode={mode} "
              f"one_row_min={self.win._toolbar_one_row_min_px}px")
        # 1920 is above the measured one-row minimum: must be a single row.
        self.assertEqual(mode, "one")
        self.assertFalse(self.win._toolbar_row2_widget.isVisible())
        self.assertFalse(self.win._toolbar_row3_widget.isVisible())
        self.assertEqual(self._row_groups()[1],
                         {"place", "search", "view", "panel"})
        # single-row toolbar is about one control row tall
        self.assertLessEqual(self.win._tool_bar.height(), 48)

    def test_narrow_window_wraps_by_whole_groups(self):
        mode = self._reflow_at(1100)
        print(f"[V42 toolbar] 1100px mode={mode}")
        self.assertEqual(mode, "two")
        self.assertTrue(self.win._toolbar_row2_widget.isVisible())
        self.assertFalse(self.win._toolbar_row3_widget.isVisible())
        rows = self._row_groups()
        self.assertEqual(rows[1], {"place", "search"})
        self.assertEqual(rows[2], {"view", "panel"})
        # no group is split across rows
        self.assertNotIn("search", rows[2])
        self.assertNotIn("view", rows[1])

    def test_very_narrow_window_uses_three_rows(self):
        mode = self._reflow_at(720)
        print(f"[V42 toolbar] 720px mode={mode}")
        self.assertEqual(mode, "three")
        self.assertTrue(self.win._toolbar_row3_widget.isVisible())
        rows = self._row_groups()
        self.assertEqual(rows[1], {"place"})
        self.assertEqual(rows[2], {"search"})
        self.assertEqual(rows[3], {"view", "panel"})


# ──────────────────────────────────────────────────────── Return key #2
class ReturnKeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()
        cls.win = pv.MainWindow(initial_path=_ISO.name)
        cls.win.show()
        cls.app.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        cls.app.processEvents()

    def test_address_bar_return_moves_folder_via_real_key(self):
        # ASCII-only path: QTest.keyClicks cannot synthesise non-Latin text.
        target = Path("C:/Windows/Temp") / "dg_v42_addr_target"
        target.mkdir(parents=True, exist_ok=True)
        # 起動時単発タイマー(300ms)の初回 _load_folder を先に排出する
        # （実行中環境の遅延でテスト途中に発火すると記録が混ざるため）。
        import time as _time
        _time.sleep(0.35)
        self.app.processEvents()
        calls = []
        with patch.object(self.win, "_load_folder",
                          side_effect=lambda p: calls.append(p)):
            self.win._path_edit.clear()
            self.win._path_edit.setFocus()
            self.app.processEvents()
            # real key delivery: QTest -> QLineEdit (shortcut system in front)
            QTest.keyClicks(self.win._path_edit, str(target))
            QTest.keyClick(self.win._path_edit, Qt.Key.Key_Return)
            self.app.processEvents()
        print(f"\n[V42 enter] address bar load_folder calls={calls}")
        self.assertTrue(calls)
        self.assertEqual(Path(calls[-1]), target)

    def test_grid_return_still_opens_full_viewer(self):
        opened = []
        self.win._sel_path = str(Path(_ISO.name) / "dummy.png")
        self.win._grid.setFocus()
        self.app.processEvents()
        with patch.object(self.win, "_open_full",
                          side_effect=lambda p: opened.append(p)):
            QTest.keyClick(self.win._grid, Qt.Key.Key_Return)
            self.app.processEvents()
            QTest.keyClick(self.win._grid, Qt.Key.Key_Enter)   # numpad
            self.app.processEvents()
        print(f"[V42 enter] grid open_full calls={opened}")
        self.assertEqual(len(opened), 2)
        self.assertEqual(opened[0], self.win._sel_path)

    def test_text_field_is_not_hijacked(self):
        opened = []
        self.win._sel_path = str(Path(_ISO.name) / "dummy.png")
        with patch.object(self.win, "_open_full",
                          side_effect=lambda p: opened.append(p)):
            self.win._path_edit.setText("not_a_folder")
            self.win._path_edit.setFocus()
            self.app.processEvents()
            QTest.keyClick(self.win._path_edit, Qt.Key.Key_Return)
            self.app.processEvents()
        self.assertEqual(opened, [])


# ────────────────────────────────────────────── GPU geometry #3 / #4
_VIEW_W, _VIEW_H = 320, 240
# [V42] the photo fills the view (same aspect) so the moving_light fixtures
# at iuv.y=0.94 are not letterboxed out of the fitted rect.
_IMG_W, _IMG_H = 320, 240
_TA = _IMG_W / _IMG_H
_VA = _VIEW_W / _VIEW_H


def _dark_photo() -> QImage:
    image = QImage(_IMG_W, _IMG_H, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    painter.fillRect(image.rect(), QColor(4, 4, 6))
    painter.end()
    return image


def _context(keys, beat, spectrum=None):
    snap = AudioSnapshot(
        playing=True, rms=0.9, sub_bass=0.9, bass=0.9, mid=0.9, high=0.9,
        onset=0.9, beat=0.9, beat_index=beat, beat_phase=0.5, bpm=128.0,
        bar_index=beat // 4, bar_phase=0.5,
        spectrum=spectrum or ((0.8,) * 24))
    return EffectContext(
        snapshot=snap, intensity=1.2,
        enabled={spec.key: spec.key in keys for spec in EFFECT_SPECS},
        strengths={key: 150.0 for key in keys},
    )


def _pixels(image: QImage):
    conv = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return conv, bytes(conv.bits())


def _luma_at(data: bytes, w: int, h: int, x: float, y: float) -> float:
    x = min(max(x, 0.0), w - 1.001)
    y = min(max(y, 0.0), h - 1.001)
    x0, y0 = int(x), int(y)
    fx, fy = x - x0, y - y0
    x1, y1 = min(x0 + 1, w - 1), min(y0 + 1, h - 1)

    def px(xx, yy):
        o = (yy * w + xx) * 4
        return (0.2126 * data[o] + 0.7152 * data[o + 1]
                + 0.0722 * data[o + 2])

    top = px(x0, y0) * (1 - fx) + px(x1, y0) * fx
    bot = px(x0, y1) * (1 - fx) + px(x1, y1) * fx
    return top * (1 - fy) + bot * fy


def _iuv_to_px(iuv_x: float, iuv_y: float):
    # inverse of the shader's letterbox() for a 320x240 view / 320x180 image
    vx = iuv_x
    vy = (iuv_y - 0.5) * (_TA / _VA) + 0.5
    return vx * (_VIEW_W - 1), (1.0 - vy) * (_VIEW_H - 1)


@unittest.skipIf(os.environ.get("QT_QPA_PLATFORM") == "offscreen",
                 "offscreen: real OpenGL readback unavailable")
class GpuRingAndMovingLightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        from hmv.gpu_effects import ShaderEffectView
        self.view = ShaderEffectView()
        self.view.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.view.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.view.resize(_VIEW_W, _VIEW_H)
        self.view.move(40, 40)
        self.view.set_image(_dark_photo())
        self.view.set_quality_mode("high")
        self.view.show()
        self.app.processEvents()
        for _ in range(3):
            self.app.processEvents()
            self.view.grabFramebuffer()
        if not self.view.gl_ready:
            self.view.close()
            raise unittest.SkipTest(
                "real OpenGL context unavailable: "
                + (self.view.gl_error or "gl_ready False"))

    def tearDown(self):
        self.view.close()
        self.view.deleteLater()
        self.app.processEvents()

    def _render(self, keys, frames, spectrum=None):
        from hmv.gpu_adapter import GpuFxAdapter
        adapter = GpuFxAdapter()
        adapter.reset()
        image = None
        for frame in range(frames):
            params = adapter.update(_context(keys, 7, spectrum), (), 16)
            self.view.set_frame_params(params)
            image = self.view.grabFramebuffer()
        return image

    # #3 audio_ring: radius as a function of angle must be continuous,
    # including the atan wrap at 9 o'clock (180 deg).
    def test_audio_ring_radius_is_continuous_at_wrap(self):
        spectrum = tuple(0.25 + 0.5 * ((i * 7) % 24) / 23.0 for i in range(24))
        image = self._render(("audio_ring",), 40, spectrum)
        conv, data = _pixels(image)
        radii = []
        angles = [168.0 + 0.5 * i for i in range(49)]   # 168..192 deg
        from math import cos, sin
        for deg in angles:
            th = deg * 3.141592653589793 / 180.0
            best_r, best_v = 0.0, -1.0
            r = 0.23
            while r <= 0.44:
                ix = 0.5 + (r * cos(th)) / _TA
                iy = 0.5 + r * sin(th)
                px, py = _iuv_to_px(ix, iy)
                v = _luma_at(data, conv.width(), conv.height(), px, py)
                if v > best_v:
                    best_v, best_r = v, r
                r += 0.001
            radii.append(best_r)
        jumps = [abs(radii[i + 1] - radii[i]) for i in range(len(radii) - 1)]
        worst = max(jumps)
        worst_deg = angles[jumps.index(worst)]
        print(f"\n[V42 audio_ring] max radius jump={worst:.5f} "
              f"({worst * 100:.2f}% of height) at {worst_deg:.1f} deg")
        self.assertLess(worst, 0.01)

    # #4 moving_light: luminance across the line perpendicular to the beam
    # through the fixture must not step.
    def test_moving_light_has_no_hard_half_plane_step(self):
        from hmv.gpu_adapter import GpuFxAdapter
        import math
        adapter = GpuFxAdapter()
        adapter.reset()
        image = None
        measures = []
        control = []
        for frame in range(12):
            params = adapter.update(_context(("moving_light",), 7), (), 16)
            self.view.set_frame_params(params)
            image = self.view.grabFramebuffer()
            if frame < 5:
                continue
            conv, data = _pixels(image)
            p = self.view.frame_params()
            if p.move_count < 1:
                continue
            aspect = _TA
            pos = (0.16, 0.94)
            ang = -2.2 + 0.65 * math.sin(p.move_phase * 0.5)
            bdir = (math.cos(ang), math.sin(ang))
            perp = (-bdir[1], bdir[0])
            vals = []
            # adjacent pixels on either side of the line perpendicular to the
            # beam (offset ALONG the beam by one pixel = 1/240)
            for s in (-1.0 / _IMG_H, 1.0 / _IMG_H):
                ix = pos[0] + s * bdir[0] / aspect
                iy = pos[1] + s * bdir[1]
                px, py = _iuv_to_px(ix, iy)
                vals.append(_luma_at(data, conv.width(), conv.height(), px, py))
            # control: a point well inside the beam must actually be lit,
            # otherwise this test would pass vacuously.
            cx = pos[0] + 0.05 * bdir[0] / aspect
            cy = pos[1] + 0.05 * bdir[1]
            cpx, cpy = _iuv_to_px(cx, cy)
            control.append(
                _luma_at(data, conv.width(), conv.height(), cpx, cpy))
            measures.append(abs(vals[1] - vals[0]))
        print(f"[V42 moving_light] max |luma| across beam line="
              f"{max(measures):.2f}/255 over {len(measures)} phases, "
              f"in-beam control luma={max(control):.1f}")
        self.assertTrue(measures)
        self.assertGreater(max(control), 8.0)   # beam is really rendered
        self.assertLess(max(measures), 3.0)


if __name__ == "__main__":
    unittest.main()
