"""FIX_PROMPT_V48 verification (v2.43.58):

#1 FX adjustment bar row under the toolbar (visible only in FX viewing,
NoFocus slider, synced to the saved per-effect strength, saved through
the existing _on_effect_control_changed path)
#2 analysis indicator replaces the duplicated name label (fixed 79px)
#3 confetti spawns at the image top edge, lives 2.2-3.4 s, median fall
distance ~90% of the screen height (GPU adapter + CPU layer)
#4 motion echo retention ~0.90-0.95/frame (half-life 0.12-0.23 s),
lowered composite coefficient, kick ghost visible on a still (CPU)
#5 electric arc: 3 lines with staggered ignition (GPU adapter + CPU P2)
#6 scanline (CPU): pitch short*0.012, slow readable scroll, cyan fixed,
no kick reaction at dt=0
#7 laser radial contract: 2-3 centers re-placed per bar, 4-5 beams
each, slow continuous rotation (shared contracts geometry)

Run:  python -m unittest tests.test_v48_v35 -v
"""
import math
import os
import statistics
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

_ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISO = tempfile.TemporaryDirectory(prefix="dg_v48_")
for _k in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_k] = str(Path(_ISO.name) / _k)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _ISO.name
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(_ROOT))

from PIL import Image
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication, QGraphicsScene, QWidget

import png_viewer as pv
from hmv.contracts import (
    EFFECT_SPECS, AudioSnapshot, EffectContext, MusicEvent, MusicEventKind,
    laser_radial_beams,
)
from hmv.gpu_adapter import GpuFxAdapter


def _ctx(keys, snapshot=None, strength=100):
    return EffectContext(
        snapshot=snapshot if snapshot is not None else AudioSnapshot(playing=True),
        enabled={s.key: s.key in keys for s in EFFECT_SPECS},
        strengths={k: strength for k in keys},
    )


def _app():
    return QApplication.instance() or QApplication([])


def _changed(a: QImage, b: QImage, threshold=18) -> int:
    if a.size() != b.size():
        return -1
    pa = bytes(a.convertToFormat(QImage.Format.Format_RGBA8888).bits())
    pb = bytes(b.convertToFormat(QImage.Format.Format_RGBA8888).bits())
    n = 0
    for o in range(0, len(pa), 4):
        if abs(pa[o] - pb[o]) + abs(pa[o + 1] - pb[o + 1]) + abs(pa[o + 2] - pb[o + 2]) >= threshold:
            n += 1
    return n


class _Parent(QWidget):
    def __init__(self, config):
        super().__init__()
        self._cfg = config

    def _compose_overlay(self, pixmap, path, width, height, source_ratio=1.0):
        return pixmap


class FxAdjustmentBarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = Path(_ISO.name) / "images"
        folder.mkdir(exist_ok=True)
        cls.path = folder / "fx48.png"
        Image.new("RGB", (128, 96), (80, 120, 200)).save(cls.path)
        pv._mem_put(pv._fv_cache_key(str(cls.path), 0), QImage(str(cls.path)))
        cls.app = _app()

    def setUp(self):
        self.config = dict(pv.HMV_PRESET_DEFAULTS)
        self.config.update({"ss_bgm_folder": "", "ss_voice_folder": "",
                            "ss_reactive_enabled": True, "fx_renderer": "cpu",
                            "fullviewer_fit_mode": "fit"})
        self.parent = _Parent(self.config)
        self.viewer = pv.FullViewer(self.parent, str(self.path), [str(self.path)])
        self.viewer._bgm_player = Mock()
        self.viewer._bgm_player.playbackState.return_value = QMediaPlayer.PlaybackState.PlayingState
        self.viewer._bgm_player.position.return_value = 0
        self.viewer._bgm_player.duration.return_value = 60000
        self.viewer._music_on = True
        self.viewer.show()
        self.app.processEvents()

    def tearDown(self):
        self.viewer.close()
        self.parent.close()
        self.app.processEvents()

    def test_bar_visible_only_in_fx_view_and_slider_nofocus(self):
        v = self.viewer
        self.assertFalse(v._fx_bar.isVisible())
        v._fx_view_btn.setChecked(True)
        self.app.processEvents()
        self.assertTrue(v._fx_bar.isVisible())
        self.assertEqual(v._fx_bar.height(), 28)
        self.assertEqual(v._fx_bar_slider.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertEqual((v._fx_bar_slider.minimum(), v._fx_bar_slider.maximum()), (0, 200))
        v._fx_view_btn.setChecked(False)
        self.app.processEvents()
        self.assertFalse(v._fx_bar.isVisible())

    def test_slider_syncs_to_saved_strength_and_saves(self):
        v = self.viewer
        spec0, spec1 = pv.EFFECT_SPECS[0], pv.EFFECT_SPECS[1]
        self.config[f"{spec0.config_key}_strength"] = 137
        self.config[f"{spec1.config_key}_strength"] = 42
        v._fx_view_btn.setChecked(True)
        self.app.processEvents()
        v._fx_view_index = 0
        v._sync_fx_view_controls()
        self.assertEqual(v._fx_bar_name.text(), spec0.label)
        self.assertEqual(v._fx_bar_slider.value(), 137)
        self.assertEqual(v._fx_bar_value.text(), "137%")
        v._fx_view_index = 1
        v._sync_fx_view_controls()
        self.assertEqual(v._fx_bar_name.text(), spec1.label)
        self.assertEqual(v._fx_bar_slider.value(), 42)
        # changing the slider saves through _on_effect_control_changed
        v._fx_bar_slider.setValue(60)
        self.assertEqual(self.config[f"{spec1.config_key}_strength"], 60)
        self.assertEqual(v._fx_bar_value.text(), "60%")

    def test_indicator_fixed_79_and_analysis_text(self):
        v = self.viewer
        self.assertEqual(v._fx_analyzing_lbl.width(), 79)
        self.assertEqual(v._fx_analyzing_lbl.text(), "")
        v._bgm_queue = [str(self.path)]
        v._bgm_idx = 0
        v._hmv_analysis_path = ""
        v._hmv_analysis_result = None
        v._fx_view_btn.setChecked(True)
        self.app.processEvents()
        self.assertEqual(v._fx_analyzing_lbl.text(), "解析中…")
        self.assertEqual(v._fx_analyzing_lbl.width(), 79)
        v._bgm_queue = []
        v._sync_fx_view_controls()
        self.assertEqual(v._fx_analyzing_lbl.text(), "")


class ConfettiAdapterTests(unittest.TestCase):
    def test_gpu_confetti_top_edge_life_and_fall_distance(self):
        snap = AudioSnapshot(playing=True)
        spawn = []
        for _ in range(4):
            a = GpuFxAdapter()
            a.update(_ctx(("confetti",), snap),
                     (MusicEvent(MusicEventKind.KICK, strength=1.0),), 16)
            for p in a._particles:
                if p[0] == "confetti":
                    spawn.append((p[4], p[6], p[7], p[2]))
        self.assertGreater(len(spawn), 40)
        for (y, _vy, _g, life) in spawn:
            self.assertTrue(-0.56 <= y <= -0.51, y)
            self.assertTrue(2.2 <= life <= 3.4, life)
        dists = [vy * life + 0.5 * g * life * life for (_y, vy, g, life) in spawn]
        med = statistics.median(dists)
        print(f"\n[V48 #3 GPU confetti] n={len(spawn)} fall median={med:.3f} short units")
        self.assertTrue(0.80 <= med <= 1.05, med)


class EchoAdapterTests(unittest.TestCase):
    def test_retention_and_opacity(self):
        a = GpuFxAdapter()
        p = a.update(_ctx(("motion_echo",)), (), 16)
        print(f"\n[V48 #4 echo] retention={p.echo_decay:.3f} op={p.echo_op:.3f}")
        self.assertTrue(0.90 <= p.echo_decay <= 0.95, p.echo_decay)
        half_life = math.log(0.5) / math.log(p.echo_decay) / 60.0
        self.assertTrue(0.12 <= half_life <= 0.23, half_life)
        self.assertLessEqual(p.echo_op, 0.45)


class ScanlineAdapterTests(unittest.TestCase):
    def test_scroll_rate_readable(self):
        a = GpuFxAdapter()
        snap = AudioSnapshot(playing=True, high=0.3)
        first = a.update(_ctx(("scanline",), snap), (), 16)
        for _ in range(59):
            p = a.update(_ctx(("scanline",), snap), (), 16)
        px_s = (p.scan_scroll - first.scan_scroll) / (59 * 0.016) * 720
        print(f"\n[V48 #6 scan] {px_s:.1f} px/s @720p")
        self.assertTrue(15.0 <= px_s <= 40.0, px_s)


class LaserContractTests(unittest.TestCase):
    def test_centers_per_bar_and_continuous_rotation(self):
        seen_centers = []
        for bar in range(8):
            beams0 = laser_radial_beams(1.0, bar)
            beams1 = laser_radial_beams(2.0, bar)
            centers0 = {(round(c[0], 6), round(c[1], 6)) for c in beams0}
            centers1 = {(round(c[0], 6), round(c[1], 6)) for c in beams1}
            self.assertEqual(centers0, centers1)          # fixed within bar
            self.assertTrue(2 <= len(centers0) <= 3)
            self.assertTrue(8 <= len(beams0) <= 15)
            seen_centers.append(tuple(sorted(centers0)))
            # 4-5 beams per center
            per = {}
            for c in beams0:
                key = (round(c[0], 6), round(c[1], 6))
                per[key] = per.get(key, 0) + 1
            self.assertTrue(all(4 <= n <= 5 for n in per.values()), per)
            # rotation advances with elapsed and is slow
            moved = abs(beams1[0][2] - beams0[0][2]) % math.tau
            self.assertTrue(0.15 < moved < 0.35, moved)   # ~0.2-0.3 rad/s
        self.assertGreater(len(set(seen_centers)), 1)     # re-placed per bar


class _LayerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _layer(self):
        scene = QGraphicsScene()
        scene.setSceneRect(QRectF(0, 0, 480, 360))
        from hmv.effects import HmvEffectLayer
        layer = HmvEffectLayer(scene)
        pix = QPixmap(160, 100)
        pix.fill(QColor(70, 90, 120))
        painter = QPainter(pix)
        painter.fillRect(QRectF(20, 20, 60, 50), QColor(220, 100, 80))
        painter.setBrush(QColor(80, 200, 230))
        painter.drawEllipse(QRectF(90, 15, 55, 55))
        painter.end()
        layer.set_source_pixmap(pix)
        layer.set_presentation_rect(QRectF(40, 30, 400, 300))
        self.addCleanup(scene.clear)
        self.addCleanup(layer.dispose)
        return scene, layer

    def _render(self, scene):
        image = QImage(480, 360, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QColor(12, 16, 24))
        painter = QPainter(image)
        scene.render(painter, QRectF(0, 0, 480, 360), QRectF(0, 0, 480, 360))
        painter.end()
        return image


class CpuConfettiEchoTests(_LayerCase):
    def test_cpu_confetti_top_edge_and_fall(self):
        scene, layer = self._layer()
        layer.update(_ctx(("confetti",)),
                     (MusicEvent(MusicEventKind.KICK, strength=1.0),), 16)
        parts = [p for p in layer._particles if p.kind == "confetti"]
        self.assertGreater(len(parts), 10)
        fitted = layer._fitted
        minimum = min(fitted.width(), fitted.height())
        dists = []
        for p in parts:
            rel = (fitted.top() - p.y) / minimum
            self.assertTrue(0.015 <= rel <= 0.055, rel)
            self.assertTrue(2.2 <= p.life <= 3.4, p.life)
            dists.append((p.vy * p.life + 0.5 * p.gravity * p.life ** 2) / minimum)
        med = statistics.median(dists)
        print(f"\n[V48 #3 CPU confetti] n={len(parts)} fall median={med:.3f}")
        self.assertTrue(0.80 <= med <= 1.05, med)

    def test_cpu_echo_visible_on_still_with_kick(self):
        scene, layer = self._layer()
        snap = AudioSnapshot(playing=True, bpm=120.0, beat_index=4, bar_index=1)
        for _ in range(3):
            layer.update(_ctx((), snap), (), 16)
        baseline = self._render(scene)
        layer.update(_ctx(("motion_echo",), snap),
                     (MusicEvent(MusicEventKind.KICK, strength=1.0),), 16)
        kicked = self._render(scene)
        changed = _changed(baseline, kicked, threshold=18)
        print(f"\n[V48 #4 CPU echo still] kick changed px={changed}")
        self.assertGreater(changed, 100)


class CpuArcScanlineTests(_LayerCase):
    def _p2(self, scene):
        from hmv.effects_p2 import P2EffectRenderer
        pix = QPixmap(320, 240)
        pix.fill(QColor(90, 90, 110))
        renderer = P2EffectRenderer(scene)
        renderer.set_source_pixmap(pix, QRectF(40, 30, 400, 300))
        self.addCleanup(renderer.dispose)
        return renderer

    def test_cpu_arc_three_lines_staggered(self):
        scene = QGraphicsScene(0, 0, 480, 360)
        self.addCleanup(scene.clear)
        renderer = self._p2(scene)
        ctx = _ctx(("electric_arc",))
        renderer.update(ctx, (MusicEvent(MusicEventKind.ONSET, strength=1.0),), 16)
        first_visible = [i for i, it in enumerate(renderer._arc_items) if it.isVisible()]
        print(f"\n[V48 #5 CPU arc] first-frame visible={first_visible}")
        self.assertEqual(first_visible, [0])       # ignition stagger
        for _ in range(12):
            renderer.update(ctx, (), 16)
        later = [i for i, it in enumerate(renderer._arc_items) if it.isVisible()]
        print(f"[V48 #5 CPU arc] after delays visible={later}")
        self.assertEqual(later, [0, 1, 2])

    def test_cpu_scanline_pitch_and_flow(self):
        scene = QGraphicsScene(0, 0, 480, 360)
        self.addCleanup(scene.clear)
        renderer = self._p2(scene)
        snap = AudioSnapshot(playing=True, high=0.3)
        ctx = _ctx(("scanline",), snap)
        renderer.update(ctx, (), 16)
        self.assertAlmostEqual(renderer._scanline_pitch, max(4.0, 300 * 0.012),
                               delta=0.01)
        first = self._render(scene)
        for _ in range(30):
            renderer.update(ctx, (), 16)
        later = self._render(scene)
        changed = _changed(first, later, threshold=6)
        print(f"\n[V48 #6 CPU scanline] flow changed px over 0.48s={changed}")
        self.assertGreater(changed, 200)


if __name__ == "__main__":
    unittest.main()
