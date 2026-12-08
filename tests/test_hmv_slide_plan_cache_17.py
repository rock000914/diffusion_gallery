"""v2.43.33: スライド開始時の「固まる」問題の回帰テスト。

41,000 枚規模で ▶ 押下時に `image_safety` + `SlideSource` を全件組み立てていたため
UI が 6 秒以上固まり、その間に押されたクリックが後から ON/OFF 交互に処理されて
スライドが止まったままになっていた。計画生成を軽量化し、押下中の連打を捨てる。
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
ISOLATED = tempfile.TemporaryDirectory(prefix="dg_slide_plan_17_")
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(Path(ISOLATED.name) / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = ISOLATED.name
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(ROOT))

import png_viewer as pv
from hmv.slideshow import SlideshowEngine


def _viewer(paths, filter_active=False):
    stub = SimpleNamespace(
        _paths=list(paths),
        _hmv_slide_sources={},
        _hmv_slide_source_worker=None,
        _hmv_slide_source_pending=set(),
        _hmv_slide_plan_dirty=False,
        _hmv_slide_engine=SlideshowEngine(),
        _schedule_calls=[],
    )
    stub._hmv_filter_active = lambda: filter_active
    stub._ss_running = lambda: False
    stub._schedule_hmv_slide_sources = (
        lambda paths, need: stub._schedule_calls.append((len(paths), need)))
    return stub


class SlidePlanCacheTests(unittest.TestCase):
    def test_unfiltered_plan_skips_safety_scan(self):
        stub = _viewer([f"img{i}.png" for i in range(200)])
        with patch.object(pv, "META", SimpleNamespace(peek=lambda p: {})), \
                patch.object(pv, "image_safety",
                             side_effect=AssertionError("safety scan must be skipped")):
            pv.FullViewer._sync_hmv_slide_plan(stub)
        self.assertEqual(len(stub._hmv_slide_engine.plan), 200)
        self.assertEqual(stub._schedule_calls, [])

    def test_second_build_reuses_cached_sources(self):
        paths = [f"img{i}.png" for i in range(200)]
        stub = _viewer(paths)
        with patch.object(pv, "META", SimpleNamespace(peek=lambda p: {})), \
                patch.object(pv, "image_safety", return_value="sfw"):
            pv.FullViewer._sync_hmv_slide_plan(stub)
            first = stub._hmv_slide_engine.plan.sources
            stub._paths = list(reversed(paths))
            pv.FullViewer._sync_hmv_slide_plan(stub)
            second = stub._hmv_slide_engine.plan.sources
        self.assertEqual({s.path for s in first}, {s.path for s in second})
        by_path = {s.path: s for s in first}
        # 同じパスは同一オブジェクト（作り直していない）
        self.assertIs(by_path[paths[0]], {s.path: s for s in second}[paths[0]])
        self.assertFalse(stub._hmv_slide_plan_dirty)

    def test_filtered_plan_defers_safety_to_worker(self):
        stub = _viewer([f"img{i}.png" for i in range(50)], filter_active=True)
        with patch.object(pv, "META", SimpleNamespace(peek=lambda p: {})), \
                patch.object(pv, "image_safety",
                             side_effect=AssertionError("must run in worker")):
            pv.FullViewer._sync_hmv_slide_plan(stub)
        self.assertEqual(stub._schedule_calls, [(50, True)])
        self.assertTrue(all(s.safety == "unknown"
                            for s in stub._hmv_slide_engine.plan.sources))

    def test_unchanged_paths_skip_rebuild(self):
        stub = _viewer(["a.png", "b.png"])
        with patch.object(pv, "META", SimpleNamespace(peek=lambda p: {})), \
                patch.object(pv, "image_safety", return_value="sfw"):
            pv.FullViewer._sync_hmv_slide_plan(stub)
            generation = stub._hmv_slide_engine.plan.generation
            pv.FullViewer._sync_hmv_slide_plan(stub)
        self.assertEqual(stub._hmv_slide_engine.plan.generation, generation)


class ToggleBusyGuardTests(unittest.TestCase):
    def _toggle_stub(self, *, running, busy=False, started_ago=10.0):
        import time
        stub = SimpleNamespace(
            _fx_view_mode=False,
            _ss_busy=busy,
            _last_ss_toggle=0.0,
            _ss_started_at=time.monotonic() - started_ago,
            _paths=["a.png"],
            _ss_btn=Mock(),
        )
        stub._ss_running = lambda: running
        stub._start_ss = Mock()
        stub._pause_ss = Mock()
        stub._update_hmv_buttons = Mock()
        return stub

    def test_click_during_start_is_dropped(self):
        stub = self._toggle_stub(running=False, busy=True)
        pv.FullViewer._toggle_ss(stub)
        stub._start_ss.assert_not_called()
        stub._pause_ss.assert_not_called()

    def test_immediate_click_after_start_does_not_pause(self):
        stub = self._toggle_stub(running=True, started_ago=0.1)
        pv.FullViewer._toggle_ss(stub)
        stub._pause_ss.assert_not_called()

    def test_intentional_stop_still_works(self):
        stub = self._toggle_stub(running=True, started_ago=5.0)
        pv.FullViewer._toggle_ss(stub)
        stub._pause_ss.assert_called_once()

    def test_busy_flag_is_cleared(self):
        stub = self._toggle_stub(running=False)
        pv.FullViewer._toggle_ss(stub)
        stub._start_ss.assert_called_once()
        self.assertFalse(stub._ss_busy)


if __name__ == "__main__":
    unittest.main()
