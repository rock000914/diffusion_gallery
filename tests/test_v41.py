"""FIX_PROMPT_V41 verification (v2.43.51):
#1 duplicate detection (banding / union-find / keeper / hash cache /
threshold / fingerprint), #2 LoRA analysis (path-keyed, safe matching,
weights, missing list, sizes, thumbnail fallback), #3/#5/#6 UI
reorganization (settings tabs, menus, toolbar), #4 WebP thumb cache.

Run:  python -m unittest tests.test_v41 -v
"""
import os
from pathlib import Path
import random
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISO = tempfile.TemporaryDirectory(prefix="dg_v41_")
for _k in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_k] = str(Path(_ISO.name) / _k)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _ISO.name
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(_ROOT))

from PIL import Image
from PySide6.QtWidgets import QApplication, QWidget

import png_viewer as pv


def _app():
    return QApplication.instance() or QApplication([])


class WebpThumbCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()
        folder = Path(_ISO.name) / "webp_images"
        folder.mkdir(exist_ok=True)
        # RGBA photo-ish gradient (alpha varies across the image)
        img = Image.new("RGBA", (320, 200), (0, 0, 0, 0))
        px = img.load()
        for y in range(200):
            for x in range(320):
                px[x, y] = (x % 256, (y * 2) % 256, (x + y) % 256,
                            90 + (x // 64) * 40)
        cls.photo = folder / "photo_rgba.png"
        img.save(cls.photo)
        cls.photo_rgb = folder / "photo_rgb.jpg"
        img.convert("RGB").save(cls.photo_rgb, quality=90)

    def _clear_mem(self):
        with pv._mem_lock:
            pv._mem.clear()

    def test_webp_roundtrip_smaller_than_raw_and_alpha_kept(self):
        self._clear_mem()
        pv._LOAD_STATS.clear()
        first = pv.load_thumb_image(str(self.photo), 160)
        self.assertIsNotNone(first)
        self.assertFalse(first.isNull())
        ck = pv._cache_key(str(self.photo), pv._thumb_pixel_size(160, 1.0))
        self.assertTrue(str(ck).endswith(".webp"), ck)
        self.assertTrue(ck.exists(), ck)
        webp_size = ck.stat().st_size
        raw_estimate = first.width() * first.height() * 4 + 11
        print(f"\n[V41 webp] file={webp_size}B raw_est={raw_estimate}B "
              f"ratio={webp_size / raw_estimate:.3f}")
        self.assertLess(webp_size, raw_estimate // 3)
        # second load = disk hit, still returns an image
        self._clear_mem()
        second = pv.load_thumb_image(str(self.photo), 160)
        self.assertIsNotNone(second)
        self.assertEqual((second.width(), second.height()),
                         (first.width(), first.height()))
        disk = pv._LOAD_STATS.get("thumb_disk")
        self.assertIsNotNone(disk)
        self.assertGreaterEqual(disk[0], 1)
        # alpha is preserved (not flattened away)
        self.assertTrue(second.hasAlphaChannel())
        alpha = second.pixelColor(2, 2).alpha()
        self.assertTrue(70 <= alpha <= 175, alpha)

    def test_raw_fallback_when_webp_unavailable(self):
        self._clear_mem()
        with patch.object(pv, "_webp_supported", lambda: False):
            img = pv.load_thumb_image(str(self.photo_rgb), 160)
            self.assertIsNotNone(img)
            self._clear_mem()
            again = pv.load_thumb_image(str(self.photo_rgb), 160)
            self.assertIsNotNone(again)
            self.assertFalse(again.isNull())
        ck = pv._cache_key(str(self.photo_rgb), pv._thumb_pixel_size(160, 1.0))
        self.assertTrue(pv._raw_cache_key(ck).exists())


class DuplicateBandingTests(unittest.TestCase):
    """#1.1/#1.2/#1.4: banding pigeonhole, union-find chaining, keeper,
    hash-cache reuse (worker driven synchronously)."""

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _make_files(self, folder):
        specs = {
            "a.png": (b"A" * 100, 0xFFFFFFFFFFFFFFFF),
            # differs from A only in the top byte (3 bits) - the old
            # (ah >> 56) bucket key could never pair these two.
            "b.png": (b"BB" + b"B" * 198,
                      0xFFFFFFFFFFFFFFFF ^ (0b111 << 56)),
            # differs from B by 3 more bits, from A by 6 (chain case).
            "c.png": (b"CCC" + b"C" * 397,
                      0xFFFFFFFFFFFFFFFF ^ (0b111 << 56) ^ (0b111 << 53)),
        }
        paths = {}
        for name, (content, _h) in specs.items():
            p = folder / name
            p.write_bytes(content)
            paths[name] = (str(p), _h)
        return paths

    def _run_worker(self, paths, threshold=5):
        table = dict(paths)
        captured = []
        with patch.object(pv, "avg_hash",
                          side_effect=lambda p, size=8: table[p]):
            worker = pv.DuplicateDetectWorker(
                list(table), stats={}, meta_snap={},
                similarity_threshold=threshold)
            worker.finished.connect(lambda g, s: captured.append((g, s)))
            worker.run()
        self.assertEqual(len(captured), 1)
        return captured[0]

    def test_banding_pigeonhole_property(self):
        rng = random.Random(7)
        for threshold in (0, 1, 5, 15):
            for _ in range(300):
                base = rng.getrandbits(64)
                # flip exactly `threshold` bits
                other = base
                for bit in rng.sample(range(64), threshold):
                    other ^= 1 << bit
                self.assertEqual(pv.hamming(base, other), threshold)
                shared = (set(pv._ahash_bands(base, threshold))
                          & set(pv._ahash_bands(other, threshold)))
                self.assertTrue(shared, (base, other, threshold))

    def test_top_byte_boundary_and_chain_group_with_keeper(self):
        folder = Path(_ISO.name) / "dup1"
        folder.mkdir(exist_ok=True)
        paths = self._make_files(folder)
        groups, summary = self._run_worker(list(paths.values()))
        similar = [g for g in groups if g["mode"] == pv.T("類似")]
        print(f"\n[V41 dup] similar groups={similar} summary={summary}")
        self.assertEqual(len(similar), 1)
        grp = similar[0]
        self.assertEqual(set(grp["paths"]),
                         {paths["a.png"][0], paths["b.png"][0],
                          paths["c.png"][0]})
        # #1.3 keeper = largest file (c.png, 400B), listed first
        self.assertEqual(grp["keep"], paths["c.png"][0])
        self.assertEqual(grp["paths"][0], paths["c.png"][0])

    def test_hash_cache_avoids_recompute(self):
        folder = Path(_ISO.name) / "dup2"
        folder.mkdir(exist_ok=True)
        paths = self._make_files(folder)
        t0 = time.perf_counter()
        self._run_worker(list(paths.values()))
        cold = time.perf_counter() - t0
        calls = []
        table = {p: h for p, h in paths.values()}

        def counting(path, size=8):
            calls.append(path)
            return table[path]

        t0 = time.perf_counter()
        with patch.object(pv, "avg_hash", side_effect=counting):
            worker = pv.DuplicateDetectWorker(
                list(table), stats={}, meta_snap={}, similarity_threshold=5)
            captured = []
            worker.finished.connect(lambda g, s: captured.append((g, s)))
            worker.run()
        warm = time.perf_counter() - t0
        print(f"\n[V41 dup hash cache] cold={cold:.3f}s warm={warm:.3f}s "
              f"avg_hash calls on warm run={len(calls)}")
        self.assertEqual(len(calls), 0)
        self.assertEqual(len(captured), 1)
        self.assertTrue(captured[0][0])

    def test_keep_path_prefers_size_then_resolution_then_name(self):
        folder = Path(_ISO.name) / "dup3"
        folder.mkdir(exist_ok=True)
        small = folder / "a_big_name.png"
        big = folder / "z_small_name.png"
        small.write_bytes(b"x" * 10)
        big.write_bytes(b"y" * 5000)
        meta = {str(small): {"width": 4000, "height": 3000},
                str(big): {"width": 100, "height": 100}}
        # size wins over resolution and name
        self.assertEqual(pv._dup_keep_path([str(small), str(big)], {}, meta),
                         str(big))
        # equal size -> resolution wins
        small.write_bytes(b"x" * 5000)
        self.assertEqual(pv._dup_keep_path([str(small), str(big)], {}, meta),
                         str(small))

    def test_fingerprint_detects_same_count_replacement(self):
        folder = Path(_ISO.name) / "dup4"
        folder.mkdir(exist_ok=True)
        f = folder / "x.png"
        f.write_bytes(b"one")
        fp1 = pv._dup_folder_fingerprint(str(folder), [str(f)])
        f.write_bytes(b"one-but-longer-content")
        fp2 = pv._dup_folder_fingerprint(str(folder), [str(f)])
        self.assertNotEqual(fp1, fp2)
        self.assertEqual(fp1[1], fp2[1])   # same count, different fingerprint


class LoraAggregateTests(unittest.TestCase):
    def test_path_keyed_safe_matching_weights_and_unmatched(self):
        root = Path(_ISO.name) / "loras"
        (root / "sub1").mkdir(parents=True, exist_ok=True)
        (root / "sub2").mkdir(parents=True, exist_ok=True)
        f_a = root / "alpha.safetensors"
        f_s1 = root / "sub1" / "same.safetensors"
        f_s2 = root / "sub2" / "same.safetensors"
        f_long = root / "long_lora_name.safetensors"
        f_short = root / "abc.safetensors"
        for f in (f_a, f_s1, f_s2, f_long, f_short):
            f.write_bytes(b"x" * 100)
        meta = {
            "/imgs/1.png": {"loras": ["alpha"], "lora_weights": {"alpha": 0.5},
                            "date": "2026-01-01 10:00"},
            "/imgs/2.png": {"loras": ["<lora:alpha:0.7>"],
                            "date": "2026-02-01 10:00"},
            "/imgs/3.png": {"loras": ["sub1/same"], "date": "2026-01-15 10:00"},
            "/imgs/4.png": {"loras": ["same"], "date": "2026-01-20 10:00"},
            "/imgs/5.png": {"loras": ["long_lora"], "date": "2026-03-01 10:00"},
            "/imgs/6.png": {"loras": ["ab"], "date": "2026-01-05 10:00"},
            "/imgs/7.png": {"loras": ["ghost_lora"], "date": "2026-04-01 10:00"},
            "/imgs/8.png": {"loras": ["ghost_lora"], "date": "2026-05-01 10:00"},
        }
        usage, unmatched = pv._lora_aggregate(
            [str(f_a), str(f_s1), str(f_s2), str(f_long), str(f_short)],
            meta, lora_root=str(root))
        ua = usage[str(f_a)]
        self.assertEqual(ua["count"], 2)
        self.assertAlmostEqual(ua["weight_sum"] / ua["weight_n"], 0.6)
        self.assertEqual(ua["latest_img"], "/imgs/2.png")
        self.assertEqual(usage[str(f_s1)]["count"], 1)
        self.assertEqual(usage[str(f_s2)]["count"], 0)
        self.assertEqual(usage[str(f_long)]["count"], 1)
        self.assertEqual(usage[str(f_short)]["count"], 0)
        names = {n for n, _c, _d in unmatched}
        # ambiguous same-name ref, too-short ref, and missing ref are
        # reported as unmatched instead of being guessed.
        self.assertEqual(names, {"same", "ab", "ghost_lora"})
        ghost = next(t for t in unmatched if t[0] == "ghost_lora")
        self.assertEqual(ghost[1], 2)
        print(f"\n[V41 lora] usage={{alpha:{ua}}} unmatched={unmatched}")


class UiReorganizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()
        cls.win = pv.MainWindow(initial_path=_ISO.name)

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        cls.app.processEvents()

    def _menu_texts(self, menu):
        return [a.text() for a in menu.actions() if not a.isSeparator()]

    def test_menubar_reorganized(self):
        mb = self.win.menuBar()
        top_acts = mb.actions()          # keep wrappers alive during test
        titles = [a.text() for a in top_acts]
        print(f"\n[V41 menus] {titles}")
        self.assertEqual(len(titles), 6)
        menus = {}
        for act in top_acts:
            menu = act.menu()
            if menu is not None:
                menus[act.text().replace("&", "")] = menu
        # Keep Python wrappers alive for the whole class run: releasing
        # them lets Shiboken delete the underlying QMenu/QAction C++
        # objects, crashing later tests (observed access violation).
        type(self)._menu_keep_refs = (top_acts, menus)
        def menu_of(prefix):
            for title, menu in menus.items():
                if title.startswith(prefix):
                    return menu
            self.fail(f"menu {prefix} not found in {list(menus)}")
        file_texts = self._menu_texts(menu_of("ファイル"))
        self.assertIn("⚙ 環境設定...", file_texts)
        self.assertEqual(file_texts[-1], "終了")       # settings is last-but-quit
        self.assertEqual(file_texts[-2], "⚙ 環境設定...")
        view_texts = self._menu_texts(menu_of("表示"))
        self.assertNotIn("☑ 全選択", view_texts)
        self.assertNotIn("🔍 類似画像検索", view_texts)
        edit_texts = self._menu_texts(menu_of("編集"))
        self.assertIn("☑ 全選択", edit_texts)
        tool_texts = self._menu_texts(menu_of("ツール"))
        print(f"[V41 tool menu] {tool_texts}")
        for expected in (
            "🔍 重複画像を検出", "📊 LoRA 使用率分析", "🔍 類似画像検索",
            "🖼 サムネイルを圧縮生成",
            "🧹 サムネイルキャッシュを減らす（古い順に削除）",
            "🗑 サムネイルキャッシュを全部削除",
            "🗑 メタキャッシュを初期化", "📊 ロード統計",
        ):
            self.assertIn(expected, tool_texts)
        for removed in ("📐 パネル幅の設定", "💾 サムネキャッシュの保存先と容量",
                        "🎨 ロゴ/タグ連動設定", "🖼 全サムネイルを一括生成"):
            self.assertNotIn(removed, tool_texts)
        # 設定 menu abolished
        self.assertFalse(any(a.text().replace("&", "").startswith("設定")
                             for a in mb.actions()))

    def test_toolbar_groups_and_layout_names(self):
        win = self.win
        win.show()
        self.app.processEvents()
        win._toolbar_narrow = None
        win._reflow_toolbar()
        self.app.processEvents()
        groups = {}
        for w in win._toolbar_primary_items + win._toolbar_secondary_items:
            groups.setdefault(str(w.property("_toolbar_group")), []).append(w)
        print(f"\n[V41 toolbar groups] "
              f"{ {k: len(v) for k, v in groups.items()} }")
        self.assertIn(win._sort_cb, groups["search"])       # sort now shown
        self.assertIn(win._sort_dir_btn, groups["search"])
        self.assertIn(win._layout_combo, groups["view"])
        self.assertIn(win._log_toggle_btn, groups["panel"])
        self.assertTrue(win._sort_cb.isVisible())
        labels = [win._layout_combo.itemText(i)
                  for i in range(win._layout_combo.count())]
        datas = [win._layout_combo.itemData(i)
                 for i in range(win._layout_combo.count())]
        self.assertEqual(labels, ["右パネル", "プレビュー左", "プレビュー右",
                                  "プレビュー上", "グリッド全画面"])
        self.assertEqual(datas, ["A", "B", "C", "D", "E"])
        self.assertGreaterEqual(win._layout_combo.width(), 120)

    def test_settings_dialog_six_tabs_and_moved_settings(self):
        cfg = dict(pv.HMV_PRESET_DEFAULTS)
        cfg.update({"pane_left": 210, "pane_right": 420})
        dlg = pv.SettingsDialog(self.win, cfg, [".png"], "loop")
        try:
            titles = [dlg._tabs.tabText(i) for i in range(dlg._tabs.count())]
            print(f"\n[V41 settings tabs] {titles}")
            self.assertEqual(titles, ["一般", "エフェクト", "🎵 音楽・音声",
                                      "LoRA", "ロゴ", "キャッシュ"])
            self.assertEqual(dlg._pane_left_spin.value(), 210)
            self.assertEqual(dlg._pane_right_spin.value(), 420)
            self.assertTrue(hasattr(dlg, "_tag_logo_table"))
            self.assertTrue(hasattr(dlg, "_thumb_cache_dir_edit"))
            self.assertTrue(dlg._thumb_cache_usage_lbl.text())
            dlg._pane_left_spin.setValue(250)
            dlg._pane_right_spin.setValue(450)
            dlg._thumb_cache_dir_edit.setText(str(Path(_ISO.name) / "tc"))
            dlg._save()
            self.assertEqual(dlg._cfg["pane_left"], 250)
            self.assertEqual(dlg._cfg["pane_right"], 450)
            self.assertEqual(dlg._cfg["thumb_cache_dir"],
                             str(Path(_ISO.name) / "tc"))
        finally:
            dlg.close()


if __name__ == "__main__":
    unittest.main()
