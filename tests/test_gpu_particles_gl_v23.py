"""v2.43.37 (FIX_PROMPT_V23) regression tests.

症状1: パーティクル/バーストが表示されない — `_GL_ONE` 未定義で Pass6 が NameError。
症状2: パーティクル表示で画面全体が加算蓄積して白化する — GL ステート漏れ。
症状3: スライド時に画像が右下へ約1ドットずれる — CPU fitted 原点が float。

CPU 部分はオフスクリーンで検証。実GL部分は実 windows プラットフォーム +
gl_ready のときのみ実行（offscreen QOpenGLWidget は動かないため）。
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATED = tempfile.TemporaryDirectory(prefix="dg_gl_v23_")
for _key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_key] = str(Path(_ISOLATED.name) / _key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _ISOLATED.name

from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtCore import QRectF
from PySide6.QtWidgets import QApplication, QGraphicsScene

_app = QApplication.instance() or QApplication(sys.argv[:1])

from hmv import gpu_effects as ge
from hmv.effects import HmvEffectLayer

# 1x1 パーティクル (x,y,diameter,r,g,b,a)
_PARTICLES = tuple([(0.0, 0.0, 0.2, 1.0, 0.4, 0.8, 0.9)] * 48)


class GlConstantTests(unittest.TestCase):
    def test_gl_one_defined(self):
        # 症状1: 未定義 _GL_ONE が Pass6 で NameError になっていた
        self.assertEqual(ge._GL_ONE, 0x0001)
        self.assertEqual(ge._GL_SRC_ALPHA, 0x0302)
        self.assertEqual(ge._GL_ONE_MINUS_SRC_ALPHA, 0x0303)
        self.assertEqual(ge._GL_BLEND, 0x0BE2)

    def test_particle_pass_uses_additive_with_restore(self):
        src = Path(ge.__file__).read_text(encoding="utf-8")
        self.assertIn("gl.glBlendFunc(_GL_SRC_ALPHA, _GL_ONE)", src)
        # 保存/復元が入っている
        for token in ("_GL_BLEND_SRC", "_GL_BLEND_DST", "_GL_VERTEX_ARRAY_BINDING",
                      "_GL_ARRAY_BUFFER_BINDING", "_GL_CURRENT_PROGRAM",
                      "gl.glBlendFunc(_prev_src, _prev_dst)", "_prev_blend"):
            self.assertIn(token, src)
        # 症状2 防御の2重
        self.assertIn("gl.glDisable(_GL_BLEND)", src)
        self.assertIn("gl.glClear(_GL_COLOR_BUFFER_BIT)", src)

    def test_kick_rule_and_sampler_untouched(self):
        # V22 キック1拍1回ルール + v2.43.27 サンプラ割り当てを壊していない
        ga_src = Path(ge.__file__).with_name("gpu_adapter.py").read_text(encoding="utf-8")
        self.assertIn("_KICK_ONSET_REFRACTORY_S", ga_src)
        gl_src = Path(ge.__file__).read_text(encoding="utf-8")
        # v2.43.27: initializeGL で raw glUniform1i により u_scene=0/u_bloom=1/u_tex=0
        self.assertIn('("u_scene", 0)', gl_src)
        self.assertIn('("u_bloom", 1)', gl_src)
        self.assertIn('("u_tex", 0)', gl_src)
        self.assertIn("core.glUniform1i(location, unit)", gl_src)


class FittedSnapTests(unittest.TestCase):
    """症状3: CPU fitted 原点をデバイスピクセル整数へスナップ。"""

    def _fitted(self, vw, vh, imgw=867, imgh=650):
        img = QImage(imgw, imgh, QImage.Format.Format_ARGB32)
        img.fill(QColor(120, 120, 120, 255))
        px = QPixmap.fromImage(img)
        scene = QGraphicsScene()
        scene.setSceneRect(0, 0, vw, vh)
        layer = HmvEffectLayer(scene)
        layer.set_source_pixmap(px, QRectF(0, 0, imgw, imgh), "x")
        layer.set_presentation_rect(QRectF(0, 0, vw, vh))
        layer.view_scale(1.0)
        return layer._fitted

    def test_origin_is_integer_across_parity(self):
        # 偶×偶 / 奇×偶 / 偶×奇
        for vw, vh in [(936, 650), (937, 650), (936, 651), (800, 600), (801, 600), (800, 601)]:
            f = self._fitted(vw, vh)
            self.assertEqual(f.x(), float(int(f.x())), f"{vw}x{vh} x={f.x()}")
            self.assertEqual(f.y(), float(int(f.y())), f"{vw}x{vh} y={f.y()}")
            self.assertEqual(f.width(), float(int(f.width())))
            self.assertEqual(f.height(), float(int(f.height())))

    def test_half_pixel_case_snapped(self):
        # 監修側実測 fitted=(34.5,0,867x650)@936x650 → 34 へスナップ
        f = self._fitted(936, 650)
        self.assertEqual((f.x(), f.y(), f.width(), f.height()), (34.0, 0.0, 867.0, 650.0))


class RealGlParticleTests(unittest.TestCase):
    """実 windows プラットフォーム + 実GLで paintGL を30回。offscreenではスキップ。"""

    def _view(self):
        if os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal", "vnc"):
            self.skipTest("offscreen QOpenGLWidget は実GLで動かない")
        view = ge.ShaderEffectView()
        view.resize(96, 96)
        view.showMinimized()
        view.show()
        _app.processEvents()
        if not view.gl_ready or view.gl_error:
            self.skipTest(f"real GL not ready: {view.gl_error!r}")
        return view

    def test_particles_no_exception_stable_restores(self):
        view = self._view()
        img = QImage(32, 32, QImage.Format.Format_RGBA8888)
        img.fill(QColor(24, 24, 32, 255))
        view.set_image(img)
        _app.processEvents()

        gl = view._gl

        def grab():
            from array import array
            buf = array("B", b"\x00" * (96 * 96 * 4))
            try:
                gl.glReadPixels(0, 0, 96, 96, 0x1908, 0x1401, buf)
            except Exception:
                return None
            n = 96 * 96 * 4
            return sum(buf) / n

        def render(with_particles):
            view.set_frame_params(ge.GpuFxParams(particles=_PARTICLES if with_particles else ()))
            view.update(); _app.processEvents()
            return grab()

        base = render(False)
        # ベース画像を保存して状態比較
        def state():
            return (gl.glIsEnabled(0x0BE2), gl.glGetIntegerv(0x0BE1), gl.glGetIntegerv(0x0BE0),
                    gl.glGetIntegerv(0x85B5), gl.glGetIntegerv(0x8894),
                    gl.glGetIntegerv(0x8B8D), gl.glIsEnabled(0x8642))
        vals = [render(True) for _ in range(30)]
        after = render(False)
        nums = [v for v in vals if v is not None]
        if not nums or base is None or after is None:
            self.skipTest("glReadPixels unavailable")
        # 症状1: 例外なく描画でき、症状2: 30回 paint で平均輝度 ±2 以内に収まり完全復元
        self.assertLessEqual(max(nums) - min(nums), 2.0, nums[:5] + nums[-5:])
        self.assertLessEqual(abs(max(nums) - base), 2.0, (base, nums[:3]))
        self.assertAlmostEqual(after, base, delta=2.0)
        view.hide()


if __name__ == "__main__":
    unittest.main()
