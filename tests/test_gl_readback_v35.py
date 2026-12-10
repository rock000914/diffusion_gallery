"""Real-GL verification (FIX_PROMPT_V35 絶対条件2-1/2-4).

Runs only when a real OpenGL context can be created (not offscreen):
skips with a reason otherwise. Checks that every shader program links
with an empty gl_error, then renders each of the 39 effects through the
actual GPU pipeline and measures the readback difference per effect.

The window is a frameless tool window with WA_ShowWithoutActivating so
the test never takes focus from the user.

Run:  python -m unittest tests.test_gl_readback_v35 -v
"""
import math
import os
from pathlib import Path
import tempfile
import unittest

_ISOLATED_ROOT = tempfile.TemporaryDirectory(prefix="dg_gl_v35_")
for _key in ("LOCALAPPDATA", "APPDATA"):
    os.environ.setdefault(_key, str(Path(_ISOLATED_ROOT.name) / _key))

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from hmv.contracts import (
    EFFECT_SPECS,
    AudioSnapshot,
    EffectContext,
    HmvSection,
    MusicEvent,
    MusicEventKind,
)
from hmv.gpu_adapter import GpuFxAdapter
from hmv.gpu_effects import GpuFxParams, ShaderEffectView

SIZE = (320, 240)


def _photo() -> QImage:
    # 16:9 source inside the 4:3 view: the letterbox bands are where the
    # energy_aura halo is drawn (it lives outside the fitted rect).
    image = QImage(SIZE[0], 180, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    painter.fillRect(image.rect(), QColor(60, 70, 90))
    painter.fillRect(20, 20, 120, 90, QColor(200, 120, 60))
    painter.fillRect(150, 60, 140, 100, QColor(60, 140, 200))
    painter.end()
    return image


def _photo_alt() -> QImage:
    """[v2.43.49] V38 G: a clearly different second image (echo ghost source)."""
    image = QImage(SIZE[0], 180, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    painter.fillRect(image.rect(), QColor(190, 170, 60))
    painter.fillRect(20, 20, 120, 90, QColor(40, 60, 200))
    painter.fillRect(150, 60, 140, 100, QColor(60, 200, 120))
    painter.end()
    return image


def _loud(beat: int) -> AudioSnapshot:
    return AudioSnapshot(
        playing=True, rms=0.9, sub_bass=0.9, bass=0.9, mid=0.9, high=0.9,
        onset=0.9, beat=0.9, beat_index=beat, beat_phase=0.5, bpm=128.0,
        bar_index=beat // 4, bar_phase=0.5, spectrum=(0.8,) * 24,
        section=HmvSection.DROP, drop_intensity=0.9)


def _context(keys, beat: int, snapshot: AudioSnapshot | None = None) -> EffectContext:
    return EffectContext(
        snapshot=snapshot if snapshot is not None else _loud(beat),
        intensity=1.2,
        enabled={spec.key: spec.key in keys for spec in EFFECT_SPECS},
        strengths={key: 150.0 for key in keys},
    )


def _mean_abs_diff(first: QImage, second: QImage) -> float:
    a = first.convertToFormat(QImage.Format.Format_RGBA8888)
    b = second.convertToFormat(QImage.Format.Format_RGBA8888)
    pa, pb = bytes(a.bits()), bytes(b.bits())
    total = 0
    for offset in range(0, len(pa), 4):
        total += (abs(pa[offset] - pb[offset])
                  + abs(pa[offset + 1] - pb[offset + 1])
                  + abs(pa[offset + 2] - pb[offset + 2]))
    return total / max(1, (len(pa) // 4) * 3)


def _changed(before: QImage, after: QImage, threshold: int = 6) -> int:
    if before.size() != after.size():
        return -1
    first = before.convertToFormat(QImage.Format.Format_RGBA8888)
    second = after.convertToFormat(QImage.Format.Format_RGBA8888)
    a, b = bytes(first.bits()), bytes(second.bits())
    count = 0
    for offset in range(0, len(a), 4):
        if (abs(a[offset] - b[offset]) + abs(a[offset + 1] - b[offset + 1])
                + abs(a[offset + 2] - b[offset + 2])) >= threshold:
            count += 1
    return count


@unittest.skipIf(os.environ.get("QT_QPA_PLATFORM") == "offscreen",
                 "offscreen: real OpenGL readback unavailable")
class RealGlReadbackTests(unittest.TestCase):
    # [v2.43.49] V38 Q: a FRESH view per test. The class-shared view let
    # the previous test's FBO residue (motion_echo history / bloom
    # ping-pong state from test_all_39_effects) leak into the silence
    # baseline, making test_line_ripple_fades_in_silence unstable
    # (ratio 0.0018 alone vs 0.074 after the full-effect test on the
    # author's xcb/llvmpipe stack). Per-test isolation cuts that coupling.
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.view = ShaderEffectView()
        self.view.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.view.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.view.resize(*SIZE)
        self.view.move(40, 40)
        self.view.set_image(_photo())
        # [v2.43.51] V41 #0: pin full quality for deterministic readback.
        # Root cause of the full-suite-only silence residual (ratio
        # 0.079 / silent=1.127): on slower GL stacks the frame-time
        # QualityGovernor degrades mid-test (Lv2 = 0.75x scene), so the
        # silent frames render at a reduced internal scale and every
        # pixel differs from the Lv0 baseline by resampling alone.
        # Reproduced exactly with set_frame_budget_ms(0.1): silent=1.125,
        # ratio=0.0780, level=2. Pinning "high" (Lv0) removes it.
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

    def test_shaders_compile_without_errors(self):
        self.assertTrue(self.view.gl_ready)
        self.assertEqual(self.view.gl_error, "")
        programs = sorted(self.view._programs)
        print(f"\n[GL] renderer={self.view.renderer_info}")
        print(f"[GL] programs={programs}")
        for name in ("displace", "extract", "blur", "composite", "echo", "particles"):
            self.assertIn(name, self.view._programs)

    def test_all_39_effects_produce_gpu_readback_difference(self):
        adapter = GpuFxAdapter()
        events = (
            MusicEvent(MusicEventKind.KICK, strength=1.0),
            MusicEvent(MusicEventKind.BEAT, strength=1.0),
            MusicEvent(MusicEventKind.ONSET, strength=1.0),
            MusicEvent(MusicEventKind.DROP, strength=1.0),
        )
        # Baseline: same view, no effects.
        adapter.reset()
        for frame in range(3):
            params = adapter.update(_context((), frame), (), 16)
            self.view.set_frame_params(params)
            baseline = self.view.grabFramebuffer()
        results = {}
        for key in (spec.key for spec in EFFECT_SPECS):
            if key == "motion_echo":
                # [v2.43.49] V38 G: the echo ghost is the PREVIOUS image
                # fading out - identical consecutive frames show no
                # difference by design. Measure across an image switch:
                # no-echo baseline of image B vs echo frames after A->B.
                self.view.set_image(_photo_alt())
                adapter.reset()
                for frame in range(2):
                    params = adapter.update(_context((), 6), (), 16)
                    self.view.set_frame_params(params)
                    baseline_b = self.view.grabFramebuffer()
                adapter.reset()
                self.view.set_image(_photo())
                for frame in range(3):
                    params = adapter.update(
                        _context((key,), 6), events if frame == 0 else (), 16)
                    self.view.set_frame_params(params)
                    self.view.grabFramebuffer()
                self.view.set_image(_photo_alt())
                for frame in range(3):
                    params = adapter.update(
                        _context((key,), 7), events if frame == 0 else (), 16)
                    self.view.set_frame_params(params)
                    frame_image = self.view.grabFramebuffer()
                self.view.set_image(_photo())
                results[key] = _changed(baseline_b, frame_image)
                continue
            adapter.reset()
            for frame in range(4):
                params = adapter.update(
                    _context((key,), 6 + frame // 2),
                    events if frame == 0 else (), 16)
                self.view.set_frame_params(params)
                frame_image = self.view.grabFramebuffer()
            results[key] = _changed(baseline, frame_image)
        print(f"\n[GL readback changed px per effect] {results}")
        self.assertEqual(len(results), 39)   # [v2.43.49] V38 D: kaleidoscope removed
        for key, count in results.items():
            self.assertGreater(count, 20, f"{key}: {count}")


    def _v45_params(self, **kwargs):
        params = GpuFxParams()
        for name, value in kwargs.items():
            setattr(params, name, value)
        return params

    def _brightest_column(self, image: QImage, row: int, x0: int, x1: int) -> int:
        best_x, best = x0, -1
        for x in range(x0, x1):
            color = image.pixelColor(x, row)
            value = color.red() + color.green() + color.blue()
            if value > best:
                best, best_x = value, x
        return best_x

    def test_v45_1_spectrum_bars_touch_the_fitted_bottom(self):
        baseline = None
        image = None
        for frame in range(3):
            params = self._v45_params(spectrum=(0.85,) * 24, spectrum_opacity=0.68)
            self.view.set_frame_params(params)
            rendered = self.view.grabFramebuffer()
            if frame == 2:
                image = rendered
        params = self._v45_params()
        self.view.set_frame_params(params)
        baseline = self.view.grabFramebuffer()
        first = baseline.convertToFormat(QImage.Format.Format_RGBA8888)
        second = image.convertToFormat(QImage.Format.Format_RGBA8888)
        a, b = bytes(first.bits()), bytes(second.bits())
        stride = first.bytesPerLine()
        lowest = -1
        for y in range(first.height()):
            row = y * stride
            for x in range(first.width()):
                offset = row + x * 4
                if (abs(a[offset] - b[offset]) + abs(a[offset + 1] - b[offset + 1])
                        + abs(a[offset + 2] - b[offset + 2])) > 12:
                    lowest = y
                    break
        # 16:9 photo inside a narrower view: fitted width = framebuffer
        # width, fitted height = width / (320/180), centred. The last row
        # whose centre lies inside the fitted rect is ceil(edge-0.5)-1.
        edge = (first.height() + first.width() / (320.0 / 180.0)) / 2.0
        expected_bottom = math.ceil(edge - 0.5) - 1
        print(f"\n[V45 #1 GL spectrum] lowest changed row={lowest} "
              f"(fitted bottom row={expected_bottom})")
        self.assertEqual(lowest, expected_bottom)

    def test_v45_2_laser_slope_matches_angle(self):
        angle = 0.4
        params = self._v45_params(laser_phase=0.5, laser_angle=angle,
                                  laser_color=(0.2, 0.9, 1.0), laser_opacity=0.9)
        self.view.set_frame_params(params)
        image = self.view.grabFramebuffer()
        row_a, row_b = 80, 160
        x_a = self._brightest_column(image, row_a, 0, image.width())
        x_b = self._brightest_column(image, row_b, 0, image.width())
        measured = (x_b - x_a) / float(row_b - row_a)
        # iuv is letterboxed: for a 16:9 image in a 4:3 view the row axis is
        # stretched by ta/va, so the pixel slope is tan(angle) * tex aspect.
        expected = math.tan(angle) * (320.0 / 180.0)
        print(f"\n[V45 #2 GL laser] x@80={x_a} x@160={x_b} slope={measured:.3f} "
              f"expected={expected:.3f}")
        self.assertAlmostEqual(measured, expected, delta=0.08)

    def test_v45_3_audio_ring_radius_follows_levels(self):
        self.view.set_frame_params(self._v45_params())
        baseline_image = self.view.grabFramebuffer().convertToFormat(
            QImage.Format.Format_RGBA8888)
        baseline = bytes(baseline_image.bits())

        def mean_radius(levels):
            params = self._v45_params(
                aring=tuple(tuple(levels[i * 4:i * 4 + 4]) for i in range(6)),
                aring_op=0.9, aring_color=(0.2, 0.9, 1.0))
            self.view.set_frame_params(params)
            image = self.view.grabFramebuffer().convertToFormat(QImage.Format.Format_RGBA8888)
            data = bytes(image.bits())
            stride = image.bytesPerLine()
            cx, cy = image.width() / 2.0, image.height() / 2.0
            total = 0.0
            count = 0
            for y in range(image.height()):
                for x in range(image.width()):
                    offset = y * stride + x * 4
                    changed = (abs(data[offset] - baseline[offset])
                               + abs(data[offset + 1] - baseline[offset + 1])
                               + abs(data[offset + 2] - baseline[offset + 2]))
                    if changed > 25:
                        total += math.hypot(x - cx, y - cy)
                        count += 1
            return total / max(1, count)
        low = mean_radius([0.05] * 24)
        high = mean_radius([0.95] * 24)
        print(f"\n[V45 #3 GL audio_ring] mean radius low={low:.2f} high={high:.2f}")
        self.assertGreater(high, low + 3.0)

    def test_v45_5_smoke_coverage(self):
        adapter = GpuFxAdapter()
        adapter.reset()
        for _ in range(3):
            params = adapter.update(_context((), 6), (), 16)
            self.view.set_frame_params(params)
            baseline = self.view.grabFramebuffer()
        for frame in range(90):
            params = adapter.update(
                _context(("smoke",), 6, snapshot=AudioSnapshot(playing=True)),
                (), 16)
            self.view.set_frame_params(params)
            image = self.view.grabFramebuffer()
        changed = _changed(baseline, image, threshold=6)
        fitted = min(baseline.width() * baseline.height(),
                     baseline.width() * (baseline.width() / (320.0 / 180.0)))
        coverage = changed / float(fitted)
        print(f"\n[V45 #5 GL smoke] changed px={changed} coverage(of fitted)={coverage:.3f}")
        self.assertGreaterEqual(coverage, 0.20)
        self.assertLessEqual(coverage, 0.55)

    def test_v45_7_scanline_is_fixed_cyan_without_kick(self):
        adapter = GpuFxAdapter()
        frames = []
        for frame in range(3):
            adapter.update(_context(("scanline",), 6), (), 16)
            params = adapter.update(_context(("scanline",), 6), (), 0)
            self.view.set_frame_params(params)
            frames.append(self.view.grabFramebuffer().convertToFormat(QImage.Format.Format_RGBA8888))
        kicked = adapter.update(_context(("scanline",), 6),
                                (MusicEvent(MusicEventKind.KICK, strength=1.0),), 0)
        self.view.set_frame_params(kicked)
        kick_frame = self.view.grabFramebuffer().convertToFormat(QImage.Format.Format_RGBA8888)
        differ = _changed(frames[-1], kick_frame, threshold=1)
        print(f"\n[V45 #7 GL scanline] kick frame diff px={differ}")
        self.assertEqual(differ, 0)

    def test_line_ripple_fades_in_silence(self):        # [v2.43.48] V37 #3: after 120 silent frames the average |diff| must
        # be under 5% of the loud average.
        adapter = GpuFxAdapter()
        adapter.reset()
        for _ in range(3):
            params = adapter.update(_context((), 6), (), 16)
            self.view.set_frame_params(params)
            baseline = self.view.grabFramebuffer()
        loud_diffs = []
        for frame in range(120):
            params = adapter.update(_context(("line_ripple",), 6), (), 16)
            self.view.set_frame_params(params)
            image = self.view.grabFramebuffer()
            if frame >= 60:
                loud_diffs.append(_mean_abs_diff(baseline, image))
        silent = AudioSnapshot(playing=True, beat_index=6, beat_phase=0.5)
        silent_diffs = []
        for frame in range(120):
            params = adapter.update(
                _context(("line_ripple",), 6, snapshot=silent), (), 16)
            self.view.set_frame_params(params)
            image = self.view.grabFramebuffer()
            if frame >= 90:
                silent_diffs.append(_mean_abs_diff(baseline, image))
        loud_mean = sum(loud_diffs) / max(1, len(loud_diffs))
        silent_mean = sum(silent_diffs) / max(1, len(silent_diffs))
        ratio = silent_mean / max(1e-9, loud_mean)
        print(f"\n[V37 #3 line_ripple] mean|diff| loud={loud_mean:.2f} "
              f"silent120={silent_mean:.3f} ratio={ratio:.4f}")
        self.assertLess(ratio, 0.05)


if __name__ == "__main__":
    unittest.main()
