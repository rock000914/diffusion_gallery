"""FIX_PROMPT_V49 verification (v2.43.59): motion-echo afterimage plateau.

The GPU motion_echo history is an RGBA8 ping-pong FBO blended with
``mix(cur, prev, u_decay)``. With decay ~0.93/frame the quantized
recurrence has fixed points (e.g. a history delta of 7/255 at decay
0.9328), so a step ghost stops decaying at a mean diff of about
1.0-1.6/255 and never reaches 0. The fix shrinks the per-channel
delta by an epsilon before blending::

    eps = max(0.5, 0.5 * (1.0 - decay) / 0.0672) / 255.0
    diff = sign(diff) * max(abs(diff) - eps, 0.0)
    out = cur + diff * decay

Retention, echo_op and the kick zoom/offset are unchanged; the CPU
echo path already fades linearly to 0 in 0.9 s and is not touched.

Covered here:
- shader text carries the epsilon pull (not the bare mix),
- numeric RGBA8-rounded recurrence simulation: finite convergence to
  exactly 0 within 1.0 s at 30/60/120 fps (both rounding modes), the
  pre-fix model plateauing as documented, and the 0.3 s tail at full
  contrast staying at least half of the pre-fix tail,
- real-GL step-ghost readback (skips offscreen): seeded image A ->
  switch to B, mean diff must reach exactly 0.0 within 1.0 s at
  60/120 fps while the 0.3 s tail remains clearly visible, and a
  still/silent frame must diff 0 against the no-echo baseline.

Run:  python -m unittest tests.test_v49_v35 -v
"""
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISO = tempfile.TemporaryDirectory(prefix="dg_v49_")
for _k in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_k] = str(Path(_ISO.name) / _k)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _ISO.name
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(_ROOT))

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from hmv.contracts import EFFECT_SPECS, AudioSnapshot, EffectContext
from hmv.gpu_adapter import GpuFxAdapter
from hmv.gpu_effects import ECHO_FRAG, ShaderEffectView


def _decay_for_fps(fps: float) -> float:
    """Mirror of GpuFxAdapter's retention clamp (exp(-4.35*dt))."""
    return min(0.97, max(0.80, math.exp(-4.35 / fps)))


def _eps_lsb(decay: float) -> float:
    """Mirror of the ECHO_FRAG epsilon, in 1/255 units per frame."""
    return max(0.5, 0.5 * (1.0 - decay) / 0.0672)


def _simulate(fps: float, delta0: float, use_eps: bool, rounding: str):
    """Scalar RGBA8 recurrence for one channel delta (in 1/255 units).

    Returns (zero_time_s or None, delta_at_0.3s, delta_at_2s).
    """
    decay = _decay_for_fps(fps)
    eps = _eps_lsb(decay) if use_eps else 0.0
    rnd = (lambda x: math.floor(x + 0.5)) if rounding == "half_up" else round
    delta = int(round(delta0))
    frames_total = int(round(2.0 * fps))
    at_03 = None
    zero_time = None
    for frame in range(1, frames_total + 1):
        shrunk = max(delta - eps, 0.0)
        delta = int(rnd(shrunk * decay))
        if zero_time is None and delta == 0:
            zero_time = frame / fps
        if frame == int(round(0.3 * fps)):
            at_03 = delta
    return zero_time, at_03, delta


class EpsilonSimulationTests(unittest.TestCase):
    def test_shader_carries_epsilon_pull(self):
        self.assertIn("max(abs(diff) - eps, 0.0)", ECHO_FRAG)
        self.assertIn("/ 0.0672", ECHO_FRAG)
        self.assertIn("sign(diff) * max(abs(diff) - eps", ECHO_FRAG)
        self.assertNotIn("mix(cur, prev, clamp(u_decay, 0.0, 1.0))", ECHO_FRAG)

    def test_pre_fix_model_plateaus(self):
        # Sanity: without eps the documented fixed points appear
        # (delta stuck > 0 at 2 s for every fps).
        for fps in (30, 60, 120):
            for rounding in ("half_up", "half_even"):
                zero_t, _, at_2s = _simulate(fps, 255, False, rounding)
                self.assertIsNone(zero_t, (fps, rounding))
                self.assertGreater(at_2s, 0, (fps, rounding))

    def test_finite_convergence_within_1s_all_fps(self):
        for fps in (30, 60, 120):
            for rounding in ("half_up", "half_even"):
                for d0 in (60, 255):
                    zero_t, _, _ = _simulate(fps, d0, True, rounding)
                    print(f"\n[V49 sim] fps={fps} d0={d0} {rounding} "
                          f"zero_t={zero_t}")
                    self.assertIsNotNone(zero_t, (fps, rounding, d0))
                    self.assertLessEqual(zero_t, 1.0, (fps, rounding, d0))

    def test_tail_at_03s_keeps_half_for_full_contrast(self):
        for fps in (30, 60, 120):
            for rounding in ("half_up", "half_even"):
                _, before, _ = _simulate(fps, 255, False, rounding)
                _, after, _ = _simulate(fps, 255, True, rounding)
                print(f"\n[V49 sim tail] fps={fps} {rounding} "
                      f"before={before} after={after}")
                self.assertGreaterEqual(after, 0.5 * before,
                                        (fps, rounding, before, after))


def _photo() -> QImage:
    image = QImage(320, 180, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    painter.fillRect(image.rect(), QColor(60, 70, 90))
    painter.fillRect(20, 20, 120, 90, QColor(200, 120, 60))
    painter.fillRect(150, 60, 140, 100, QColor(60, 140, 200))
    painter.end()
    return image


def _photo_alt() -> QImage:
    image = QImage(320, 180, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    painter.fillRect(image.rect(), QColor(190, 170, 60))
    painter.fillRect(20, 20, 120, 90, QColor(40, 60, 200))
    painter.fillRect(150, 60, 140, 100, QColor(60, 200, 120))
    painter.end()
    return image


def _ctx(keys) -> EffectContext:
    return EffectContext(
        snapshot=AudioSnapshot(playing=True, bpm=120.0, beat_index=6,
                               bar_index=1),
        intensity=1.2,
        enabled={s.key: s.key in keys for s in EFFECT_SPECS},
        strengths={k: 150.0 for k in keys})


def _rgb_array(image: QImage) -> np.ndarray:
    a = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return np.frombuffer(bytes(a.bits()), dtype=np.uint8).reshape(
        a.height(), a.bytesPerLine())[:, :a.width() * 4].reshape(-1, 4)[:, :3].astype(np.int16)


@unittest.skipIf(os.environ.get("QT_QPA_PLATFORM") == "offscreen",
                 "offscreen: real OpenGL readback unavailable")
class EchoPlateauGlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.view = ShaderEffectView()
        self.view.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.view.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.view.resize(320, 240)
        self.view.move(40, 40)
        self.view.set_image(_photo())
        self.view.set_quality_mode("high")
        self.view.show()
        self.app.processEvents()
        for _ in range(3):
            self.app.processEvents()
            self.view.grabFramebuffer()
        if not self.view.gl_ready:
            self.view.close()
            raise unittest.SkipTest(
                "real OpenGL context unavailable: " + (self.view.gl_error or "gl_ready False"))

    def tearDown(self):
        self.view.close()
        self.view.deleteLater()
        self.app.processEvents()

    def _drive(self, adapter, keys, dt_ms, frames):
        params = None
        for _ in range(frames):
            params = adapter.update(_ctx(keys), (), dt_ms)
            self.view.set_frame_params(params)
            self.view.grabFramebuffer()
        return params

    def test_step_ghost_converges_to_exact_zero(self):
        for fps, tail_floor in ((60, 2.0), (120, 1.5)):
            dt_ms = 1000.0 / fps
            adapter = GpuFxAdapter()
            # No-echo baseline of image B (also leaves history dirty).
            self.view.set_image(_photo_alt())
            adapter.reset()
            self._drive(adapter, (), dt_ms, 3)
            baseline_b = _rgb_array(self.view.grabFramebuffer())
            # No-echo baseline of image A for the still/silent check.
            self.view.set_image(_photo())
            adapter.reset()
            self._drive(adapter, (), dt_ms, 2)
            baseline_a = _rgb_array(self.view.grabFramebuffer())
            # Seed the echo history with A under motion_echo.
            adapter.reset()
            self._drive(adapter, ("motion_echo",), dt_ms, 5)
            still = _rgb_array(self.view.grabFramebuffer())
            self.assertEqual(float(np.abs(still - baseline_a).mean()), 0.0,
                             f"fps={fps} still/silent must diff 0")
            # Switch to B and follow the ghost.
            self.view.set_image(_photo_alt())
            series = []
            frames = int(round(1.1 * fps))
            for _ in range(frames):
                params = adapter.update(_ctx(("motion_echo",)), (), dt_ms)
                self.view.set_frame_params(params)
                frame = _rgb_array(self.view.grabFramebuffer())
                series.append(float(np.abs(frame - baseline_b).mean()))
            mean_03 = series[int(round(0.3 * fps)) - 1]
            mean_10 = series[int(round(1.0 * fps)) - 1]
            zero_at = next((i + 1 for i, v in enumerate(series) if v == 0.0), None)
            print(f"\n[V49 GL] fps={fps} first={series[0]:.4f} "
                  f"@0.3s={mean_03:.4f} @1.0s={mean_10:.4f} "
                  f"zero_frame={zero_at}")
            self.assertGreater(series[0], 5.0, f"fps={fps} ghost present")
            self.assertGreaterEqual(mean_03, tail_floor,
                                    f"fps={fps} tail at 0.3s kept")
            self.assertIsNotNone(zero_at, f"fps={fps} must reach 0")
            self.assertLessEqual(zero_at / fps, 1.0, f"fps={fps}")
            self.assertEqual(mean_10, 0.0, f"fps={fps} @1.0s exactly 0")


if __name__ == "__main__":
    unittest.main()
