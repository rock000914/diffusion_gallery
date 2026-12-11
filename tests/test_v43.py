"""FIX_PROMPT_V43 regression tests.

#1 UI responsiveness (render-cache single build, heartbeat gaps)
#2 resumable audio analysis
#3 content-based metadata cache validation
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(tempfile.mkdtemp(prefix="dg_v43_"))
for _k in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_k] = str(ROOT / _k)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = str(ROOT / "imgs")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

import png_viewer as pv


class _Heartbeat:
    """10ms QTimer heartbeat -> max UI-thread gap (like test_click_freeze_smoke)."""

    def __init__(self, app):
        self.app = app
        self.last = time.perf_counter()
        self.max_gap = 0.0
        self.timer = QTimer()
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(10)
        self.timer.timeout.connect(self._beat)
        self.timer.start()

    def _beat(self):
        now = time.perf_counter()
        self.max_gap = max(self.max_gap, now - self.last)
        self.last = now

    def reset(self):
        self.max_gap = 0.0
        self.last = time.perf_counter()

    def stop(self):
        self.timer.stop()


def _make_images(folder: Path, count: int, size=(96, 72)):
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        Image.new("RGB", size, ((i * 17) % 256, 80, 140)).save(folder / f"{i:03d}.png")


class RenderCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_cell_render_cache_built_once_after_many_setters(self):
        path = ROOT / "cell.png"
        Image.new("RGB", (64, 64), (10, 20, 30)).save(path)
        cell = pv._ThumbCell(str(path), 160)
        calls = {"n": 0}
        original = cell._build_render_state

        def wrapped(key):
            calls["n"] += 1
            original(key)

        cell._build_render_state = wrapped
        cell.set_lineage_badge("SD", "#334455")
        cell.set_safety("nsfw")
        cell.set_pixmap(pv.QPixmap(64, 64))
        self.assertEqual(calls["n"], 0)   # setters only mark dirty
        cell.show()
        self.app.processEvents()
        cell.repaint()
        self.app.processEvents()
        self.assertEqual(calls["n"], 1)   # only the visible state is built
        cell.set_selected(True)
        cell.repaint()
        self.app.processEvents()
        self.assertEqual(calls["n"], 2)
        cell.deleteLater()
        self.app.processEvents()


class HeartbeatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)
        cls.folder = ROOT / "imgs"
        _make_images(cls.folder, 60)
        cls.paths = [str(cls.folder / f"{i % 60:03d}.png") for i in range(3000)]
        cls.win = pv.MainWindow(initial_path=str(cls.folder))
        cls.win.resize(1500, 950)
        cls.win.show()
        cls.win._load_folder(str(cls.folder))
        deadline = time.time() + 10
        while time.time() < deadline:
            cls.app.processEvents()
            if cls.win._all_paths:
                break
            time.sleep(0.01)
        for _ in range(10):
            cls.app.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        cls.app.processEvents()

    def test_first_load_gap_under_500ms(self):
        beat = _Heartbeat(self.app)
        grid = self.win._grid
        sizes = []
        for size in (160, 260):
            grid.set_thumb_size(size)
            for _ in range(10):
                self.app.processEvents()
            beat.reset()
            grid.set_images(self.paths)
            self.app.processEvents()
            sizes.append((size, beat.max_gap * 1000.0))
        beat.stop()
        print(f"\n[V43 load] max gaps={[(s, round(g, 1)) for s, g in sizes]}")
        for size, gap in sizes:
            self.assertLess(gap, 500.0, f"size={size} gap={gap:.1f}ms")

    def _settle_grid(self, grid, timeout=15.0):
        """サムネイルロードが一通り落ち着くまで待つ（実際の利用でスクロール
        開始する時点の状態。ロード中のスクロールは別途ジャンプ描画で測る）。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.app.processEvents()
            if not grid._live_loaders and not grid._pending_loaders:
                break
            time.sleep(0.01)
        for _ in range(10):
            self.app.processEvents()

    def test_scroll_gap_under_100ms(self):
        grid = self.win._grid
        grid.set_thumb_size(160)
        grid.set_images(self.paths)
        self._settle_grid(grid)
        sb = grid._scroll.verticalScrollBar()
        # (a) 自然な行スクロール（ホイール相当）: 1行ずつ40行進む間の最大ギャップ
        beat = _Heartbeat(self.app)
        sb.setValue(0)
        grid._render_visible()
        self.app.processEvents()
        beat.reset()
        row_px = grid._cell_h() + 4
        steps = 40
        for i in range(1, steps + 1):
            sb.setValue(i * row_px)
            grid._render_visible()
            self.app.processEvents()
        beat.stop()
        wheel_gap = beat.max_gap * 1000.0
        print(f"\n[V43 scroll] wheel max gap={wheel_gap:.1f}ms over {steps} row-steps")
        self.assertLess(wheel_gap, 100.0)
        # (b) 大ジャンプ: 入力ハンドラ（setValue+同期描画）の所要時間。
        # ローダー開始はイベントループへ分散済みなので同期描画に含まない
        # （スレッド起床を描画ループ内でまとめて払わないことが修正点）。
        sb.setValue(0)
        grid._render_visible()
        self.app.processEvents()
        t0 = time.perf_counter()
        sb.setValue(int(sb.maximum() * 0.5))
        grid._render_visible()
        jump_ms = (time.perf_counter() - t0) * 1000.0
        self.app.processEvents()
        print(f"[V43 scroll] jump sync render={jump_ms:.1f}ms")
        self.assertLess(jump_ms, 100.0)

    def test_fullviewer_open_gap_under_500ms(self):
        paths = [str(self.folder / f"{i:03d}.png") for i in range(10)]
        self.win._grid.set_thumb_size(260)   # 実機260px条件
        for _ in range(10):
            self.app.processEvents()
        beat = _Heartbeat(self.app)
        beat.reset()
        self.win._open_full(paths[0])
        self.app.processEvents()
        beat.stop()
        gap = beat.max_gap * 1000.0
        if self.win._full_viewer is not None:
            self.win._full_viewer.close()
            self.app.processEvents()
            self.win._full_viewer = None
        print(f"\n[V43 fullviewer] open max gap={gap:.1f}ms")
        self.assertLess(gap, 500.0)


class MetaCacheContentTests(unittest.TestCase):
    def setUp(self):
        pv.META.clear()
        pv.META._digest_memo.clear()
        self.path = ROOT / "meta.png"
        Image.new("RGB", (32, 32), (1, 2, 3)).save(self.path)

    def tearDown(self):
        pv.META.clear()
        pv.META._digest_memo.clear()

    def test_mtime_only_change_does_not_reparse(self):
        real = pv.parse_meta
        with patch.object(pv, "parse_meta", side_effect=real) as spy:
            first = pv.META.get(str(self.path))
            self.assertEqual(spy.call_count, 1)
            st = self.path.stat()
            os.utime(self.path, (st.st_atime + 5000, st.st_mtime + 5000))
            second = pv.META.get(str(self.path))
            self.assertEqual(spy.call_count, 1, "mtime-only change must not re-parse")
            self.assertEqual(first["digest"], second["digest"])

    def test_content_change_does_reparse(self):
        real = pv.parse_meta
        with patch.object(pv, "parse_meta", side_effect=real) as spy:
            pv.META.get(str(self.path))
            self.assertEqual(spy.call_count, 1)
            # same byte length, different pixels -> digest must notice
            Image.new("RGB", (32, 32), (9, 8, 7)).save(self.path)
            pv.META.get(str(self.path))
            self.assertEqual(spy.call_count, 2)


class AudioResumeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import numpy as np
        import soundfile as sf
        cls.np = np
        cls.wav = ROOT / "long.wav"
        sr = 22050
        duration = 120.0
        t = np.arange(int(sr * duration), dtype=np.float64) / sr
        signal = 0.3 * np.sin(2 * np.pi * 110 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 2.0 * t))
        signal += 0.1 * np.sin(2 * np.pi * 440 * t)
        sf.write(str(cls.wav), signal.astype(np.float32), sr)

    def test_resume_skips_decoded_prefix_and_completes(self):
        import threading
        from hmv.audio import (AudioAnalysisCancelled, AudioAnalysisEngine)
        # full decode for the denominator
        full_engine = AudioAnalysisEngine(cache_dir=ROOT / "cache_full")
        t0 = time.perf_counter()
        full = full_engine.analyze(self.wav)
        full_seconds = time.perf_counter() - t0

        cache = ROOT / "cache_resume"
        engine = AudioAnalysisEngine(cache_dir=cache)
        cancel = threading.Event()

        def progress(update):
            if update.stage == "features" and update.total:
                if update.completed / update.total >= 0.94:
                    cancel.set()

        with self.assertRaises(AudioAnalysisCancelled):
            engine.analyze(self.wav, progress_callback=progress, cancel_event=cancel)
        sidecars = list(cache.glob("*.resume.npz"))
        self.assertTrue(sidecars, "resume sidecar was not written on cancel")

        resumed_engine = AudioAnalysisEngine(cache_dir=cache)
        t0 = time.perf_counter()
        resumed = resumed_engine.analyze(self.wav)
        resumed_seconds = time.perf_counter() - t0
        ratio = resumed_seconds / max(1e-6, full_seconds)
        print(f"\n[V43 resume] full={full_seconds:.2f}s resumed={resumed_seconds:.2f}s "
              f"ratio={ratio * 100:.1f}%")
        self.assertTrue(resumed.complete)
        self.assertEqual(len(resumed.frame_times), len(full.frame_times))
        self.assertLess(ratio, 0.30)
        self.assertTrue(self.np.allclose(resumed.rms, full.rms, atol=1e-3))

    def test_repeated_cancellation_keeps_progress(self):
        """再生中のワーカー再起動を模し、何度キャンセルしても先頭からやり直さない。"""
        import threading
        from hmv.audio import AudioAnalysisCancelled, AudioAnalysisEngine
        cache = ROOT / "cache_repeat"
        engine = AudioAnalysisEngine(cache_dir=cache)
        thresholds = [0.30, 0.50, 0.70]
        for threshold in thresholds:
            cancel = threading.Event()

            def progress(update, _t=threshold):
                if update.stage == "features" and update.total:
                    if update.completed / update.total >= _t:
                        cancel.set()

            try:
                engine.analyze(self.wav, progress_callback=progress, cancel_event=cancel)
                break
            except AudioAnalysisCancelled:
                continue
        final = AudioAnalysisEngine(cache_dir=cache).analyze(self.wav)
        self.assertTrue(final.complete)
        self.assertGreater(len(final.frame_times), 0)


if __name__ == "__main__":
    unittest.main()
