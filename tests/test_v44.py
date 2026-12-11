"""FIX_PROMPT_V44 regression tests.

H1: worker signal disconnect really disconnects (retired workers)
H2: thumbnail cache deletion limited to real cache-file pattern
H3: HmvTagDialog catalog worker cannot call back into a dead dialog
(appended M1-M31 tests below as they are implemented)
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(tempfile.mkdtemp(prefix="dg_v44_"))
for _k in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_k] = str(ROOT / _k)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = str(ROOT / "imgs")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QApplication

import png_viewer as pv


class _FakeProgressWorker(QThread):
    progress = Signal(int)
    done = Signal()

    def run(self):
        pass


class H1DisconnectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_disconnect_prevents_delivery_to_retired_receiver(self):
        worker = _FakeProgressWorker()
        calls = []
        worker.progress.connect(calls.append)
        worker.progress.emit(1)
        self.assertEqual(calls, [1])          # sanity: connected now
        pv._disconnect_worker_signals(worker, ("progress", "done", "missing"))
        worker.progress.emit(2)
        self.assertEqual(calls, [1], "retired worker still delivered after disconnect")

    def test_disconnect_noop_safe_when_nothing_connected(self):
        worker = _FakeProgressWorker()
        pv._disconnect_worker_signals(worker, ("progress",))  # must not raise
        worker.progress.emit(3)  # must not raise


class H2ThumbCachePatternTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_pattern_matching(self):
        md5name = "a" * 32
        self.assertTrue(pv._is_thumb_cache_file(f"{md5name}.webp"))
        self.assertTrue(pv._is_thumb_cache_file(f"{md5name}.raw"))
        self.assertTrue(pv._is_thumb_cache_file(f"{md5name}.pkl"))
        self.assertTrue(pv._is_thumb_cache_file(f"{md5name}.WEBP"))
        self.assertFalse(pv._is_thumb_cache_file("photo.webp"))
        self.assertFalse(pv._is_thumb_cache_file("a" * 31 + ".webp"))
        self.assertFalse(pv._is_thumb_cache_file("g" * 32 + ".webp"))
        self.assertFalse(pv._is_thumb_cache_file(f"{md5name}.png"))
        self.assertFalse(pv._is_thumb_cache_file(".fmt_version"))

    def _make_cache_dir(self):
        d = ROOT / "cachecase"
        d.mkdir(parents=True, exist_ok=True)
        (d / "photo.webp").write_bytes(b"real user image")
        (d / f"{'b' * 32}.webp").write_bytes(b"cache webp")
        (d / f"{'c' * 32}.pkl").write_bytes(b"cache pkl")
        (d / "keep.txt").write_text("keep")
        return d

    def test_clear_cache_preserves_foreign_files(self):
        d = self._make_cache_dir()
        with patch.object(pv, "CACHE_DIR", d):
            pv.clear_cache()
        self.assertTrue((d / "photo.webp").exists(), "foreign .webp was deleted")
        self.assertTrue((d / "keep.txt").exists())
        self.assertFalse((d / f"{'b' * 32}.webp").exists())
        self.assertFalse((d / f"{'c' * 32}.pkl").exists())

    def test_startup_purge_preserves_foreign_files(self):
        d = self._make_cache_dir()
        ver = d / ".fmt_version"
        ver.write_text("0")  # stale format stamp
        with patch.object(pv, "CACHE_DIR", d), patch.object(pv, "_CACHE_VER_FILE", ver):
            pv._purge_stale_thumb_cache()
        self.assertTrue((d / "photo.webp").exists(), "foreign .webp was purged")
        self.assertFalse((d / f"{'b' * 32}.webp").exists())
        self.assertFalse((d / f"{'c' * 32}.pkl").exists())
        self.assertEqual(ver.read_text().strip(), pv._CACHE_FORMAT_VERSION)

    def test_foreign_count_helper(self):
        d = self._make_cache_dir()
        self.assertEqual(pv._thumb_cache_foreign_count(d), 1)
        listed = {p.name for p in pv._iter_thumb_cache_files(d)}
        self.assertEqual(listed, {f"{'b' * 32}.webp", f"{'c' * 32}.pkl"})


class _FakeCatalogWorker(QThread):
    result_ready = Signal(object)

    def __init__(self):
        super().__init__()
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        pass


class H3TagDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_close_during_scan_no_callback_no_exception(self):
        dlg = pv.HmvTagDialog(None, None, [])
        worker = _FakeCatalogWorker()
        dlg._catalog_worker = worker
        worker.result_ready.connect(dlg.set_catalog)
        worker.finished.connect(dlg._on_catalog_worker_finished)
        dlg.done(0)   # close while "scanning"
        self.assertTrue(worker._cancelled)
        category = pv.HMV_TAG_CATEGORIES[0]
        before_catalog = dlg._catalog
        worker.result_ready.emit({category: [("blue", 3, "tag:blue")]})
        self.assertFalse(dlg._catalog_ready)
        self.assertEqual(dlg._catalog, before_catalog)
        dlg.deleteLater()
        self.app.processEvents()

    def test_set_catalog_sender_guard_after_done(self):
        dlg = pv.HmvTagDialog(None, None, [])
        worker = _FakeCatalogWorker()
        dlg._catalog_worker = worker
        dlg.done(0)
        # even if something reconnects it, the guard must reject the stale sender
        worker.result_ready.connect(dlg.set_catalog)
        category = pv.HMV_TAG_CATEGORIES[0]
        worker.result_ready.emit({category: [("blue", 3, "tag:blue")]})
        self.assertFalse(dlg._catalog_ready)
        dlg.deleteLater()
        self.app.processEvents()


class M1SaveVisibilityTests(unittest.TestCase):
    def test_save_cfg_failure_is_reported(self):
        pv._SAVE_ERROR = None
        with patch.object(pv, "_lock_settings", side_effect=OSError("locked")):
            self.assertFalse(pv.save_cfg({}))
        self.assertIsNotNone(pv._SAVE_ERROR)
        self.assertIn("settings.json", pv._SAVE_ERROR)

    def test_atomic_write_failure_is_reported(self):
        pv._SAVE_ERROR = None
        target = ROOT / "atomic_fail.json"
        with patch.object(pv.json, "dump", side_effect=OSError("disk full")):
            self.assertFalse(pv._atomic_write_json(target, {"a": 1}))
        self.assertIsNotNone(pv._SAVE_ERROR)
        self.assertIn("atomic_fail.json", pv._SAVE_ERROR)


class M3CfgGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_cfg_int_float_bool_guards(self):
        cfg = {"i": "42", "bad": None, "lst": [1], "f": "2.5", "b": True,
               "nan": float("nan"), "range": 9999}
        self.assertEqual(pv._cfg_int(cfg, "i", 7), 42)
        self.assertEqual(pv._cfg_int(cfg, "bad", 7), 7)
        self.assertEqual(pv._cfg_int(cfg, "lst", 7), 7)
        self.assertEqual(pv._cfg_int(cfg, "b", 7), 7)      # bool rejected as int
        self.assertEqual(pv._cfg_int(cfg, "range", 7, hi=100), 100)
        self.assertEqual(pv._cfg_float(cfg, "f", 1.0), 2.5)
        self.assertEqual(pv._cfg_float(cfg, "nan", 1.5), 1.5)
        self.assertEqual(pv._cfg_float(cfg, "bad", 1.5), 1.5)
        self.assertIs(pv._cfg_bool(cfg, "b", False), True)
        self.assertIs(pv._cfg_bool(cfg, "i", True), True)  # non-bool falls to default
        self.assertIs(pv._cfg_bool({"x": 0}, "x", True), False)

    def test_enabled_exts_string_not_charset(self):
        result = pv._sanitize_enabled_exts(".png")
        self.assertEqual(result, list(pv.SUPPORTED_EXTS))
        self.assertEqual(pv._sanitize_enabled_exts(["PNG", ".jpg", 3, ""]), [".png", ".jpg"])
        self.assertEqual(pv._sanitize_enabled_exts(None), list(pv.SUPPORTED_EXTS))
        self.assertEqual(pv._sanitize_enabled_exts([]), list(pv.SUPPORTED_EXTS))

    def test_settings_dialog_survives_corrupt_values(self):
        cfg = {
            "pane_left": None, "pane_right": "abc", "ss_anim_ms": {},
            "ss_bgm_speed": [1], "ss_bgm_bpm": None, "ss_overall_strength": "x",
            "ss_reactive_intensity": {"a": 1}, "ss_reactive_offset_ms": "zz",
            "ss_voice_speed": None, "ss_bgm_beat": [],
        }
        dlg = pv.SettingsDialog(None, dict(cfg), list(pv.SUPPORTED_EXTS), "loop")
        self.assertEqual(dlg._pane_left_spin.value(), 190)
        self.assertEqual(dlg._pane_right_spin.value(), 380)
        self.assertEqual(dlg._ss_anim_ms.value(), 350)
        dlg.deleteLater()
        self.app.processEvents()


class M4SafetyOverrideTests(unittest.TestCase):
    def setUp(self):
        self.dir = ROOT / "safetycase"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.file = self.dir / "safety_overrides.json"

    def test_corrupt_file_preserved(self):
        self.file.write_text("{broken json", encoding="utf-8")
        with patch.object(pv, "SAFETY_FILE", self.file):
            self.assertEqual(pv.load_safety_overrides(), {})
        preserved = list(self.dir.glob("safety_overrides.json.corrupt*"))
        self.assertTrue(preserved, "corrupt safety file was not preserved")

    def test_case_normalization_and_roundtrip(self):
        self.file.write_text('{"C:\\\\Img\\\\A.PNG": "NSFW", "b.png": "SFW", "c.png": 5}',
                             encoding="utf-8")
        with patch.object(pv, "SAFETY_FILE", self.file):
            loaded = pv.load_safety_overrides()
        self.assertEqual(loaded[pv._path_key(r"C:\Img\A.PNG")], "nsfw")
        self.assertEqual(loaded[pv._path_key("b.png")], "sfw")
        self.assertNotIn("c.png", loaded)

    def test_apply_remove_case_variant(self):
        saved = {}

        def fake_save(d):
            saved.update(d)
            return True

        original = dict(pv.SAFETY_OVERRIDES)
        try:
            pv.SAFETY_OVERRIDES.clear()
            with patch.object(pv, "save_safety_overrides", fake_save):
                pv.apply_safety_overrides([r"C:\Img\A.PNG"], "nsfw")
                self.assertEqual(pv.image_safety(r"c:\img\a.png", {}), "nsfw")
                pv.remove_safety_overrides([r"c:\IMG\a.PNG"])
                self.assertEqual(pv.image_safety(r"C:\Img\A.PNG", {}), "unknown")
        finally:
            pv.SAFETY_OVERRIDES.clear()
            pv.SAFETY_OVERRIDES.update(original)


class M5OverlaySaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_save_atomic_and_failure_visible(self):
        import json as _json
        target = ROOT / "overlay_case" / "overlay_settings.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        with patch.object(pv.OverlayManager, "_SAVE_FILE", target):
            mgr = pv.OverlayManager()
            mgr.set_overlay(r"C:\Img\A.PNG", "logo.png")
            self.assertIn(pv._path_key(r"C:\Img\A.PNG"), mgr.overlay_data)
            data = _json.loads(target.read_text("utf-8"))
            self.assertIn(pv._path_key(r"C:\Img\A.PNG"), data["overlay_data"])
            leftovers = [p for p in target.parent.iterdir() if p.name.endswith(".tmp.json")]
            self.assertEqual(leftovers, [])
            with patch.object(pv, "_atomic_write_json", return_value=False):
                self.assertFalse(mgr.save())


class M6M7CacheFileTests(unittest.TestCase):
    def setUp(self):
        self.dir = ROOT / "bpmcase"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._orig_bpm = pv._bpm_cache
        self._orig_beat = pv._beat_cache

    def tearDown(self):
        pv._bpm_cache = self._orig_bpm
        pv._beat_cache = self._orig_beat

    def test_load_bpm_cache_validates_types(self):
        f = self.dir / "bpm_cache.json"
        f.write_text('{"good.png": {"bpm": 120}, "bad.png": "oops", "bad2.png": [1]}',
                     encoding="utf-8")
        pv._bpm_cache = None
        with patch.object(pv, "BPM_CACHE_FILE", f):
            loaded = pv._load_bpm_cache()
        self.assertEqual(set(loaded), {"good.png"})

    def test_load_bpm_cache_top_level_list(self):
        f = self.dir / "bpm_cache.json"
        f.write_text('[1, 2, 3]', encoding="utf-8")
        pv._bpm_cache = None
        with patch.object(pv, "BPM_CACHE_FILE", f):
            self.assertEqual(pv._load_bpm_cache(), {})

    def test_save_bpm_cache_unique_tmp_and_roundtrip(self):
        import json as _json
        f = self.dir / "bpm_cache.json"
        pv._bpm_cache = {"x.png": {"bpm": 128.0, "beats": [0.5, 1.0]}}
        with patch.object(pv, "BPM_CACHE_FILE", f):
            self.assertTrue(pv._save_bpm_cache())
            self.assertTrue(pv._save_bpm_cache())  # second save also fine
        self.assertEqual(_json.loads(f.read_text("utf-8"))["x.png"]["bpm"], 128.0)
        fixed_tmp = f.with_suffix(".json.tmp")
        self.assertFalse(fixed_tmp.exists(), "fixed-name tmp file used")

    def test_beat_cache_load_save(self):
        import json as _json
        f = self.dir / "beat_cache.json"
        f.write_text('{"a.wav": {"beats": [1.0]}, "b.wav": 42}', encoding="utf-8")
        pv._beat_cache = None
        with patch.object(pv, "BEAT_CACHE_FILE", f):
            self.assertEqual(set(pv._load_beat_cache()), {"a.wav"})
            self.assertTrue(pv._save_beat_cache())
        self.assertEqual(_json.loads(f.read_text("utf-8"))["a.wav"]["beats"], [1.0])


class MWCorruptSettingsTests(unittest.TestCase):
    """M2/M3/M9/M10 against a real MainWindow (offscreen)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)
        cls.dir = ROOT / "mwcase"
        cls.dir.mkdir(parents=True, exist_ok=True)
        cls.settings = cls.dir / "settings.json"
        cls.settings.write_text(json.dumps({
            "enabled_exts": ".png", "pane_left": None, "thumb_size": [170],
        }), encoding="utf-8")
        cls._patchers = [
            patch.object(pv, "SETTINGS_FILE", cls.settings),
        ]
        for p in cls._patchers:
            p.start()
        cls.win = pv.MainWindow(initial_path="")

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        cls.app.processEvents()
        for p in cls._patchers:
            p.stop()

    def test_enabled_exts_string_falls_back_to_default(self):
        self.assertEqual(self.win._enabled_exts, list(pv.SUPPORTED_EXTS))

    def test_thumb_cache_dir_blank_propagates(self):
        win = self.win
        win._cfg["thumb_cache_dir"] = str(self.dir)

        class _FakeDlg:
            _result_exts = list(pv.SUPPORTED_EXTS)
            _result_loop = win._loop_mode

            def __init__(self, parent, cfg, exts, loop):
                self._cfg = {}  # dialog pops thumb_cache_dir (blank field)
                from PySide6.QtWidgets import QDialog as _QD
                # インスタンス属性として仕込み、クラス定義側に exec 名を持たせない。
                self.exec = lambda: _QD.DialogCode.Accepted

        with patch.object(pv, "SettingsDialog", _FakeDlg), \
                patch.object(pv, "save_cfg", return_value=True):
            win._open_settings()
        self.assertNotIn("thumb_cache_dir", win._cfg)

    def test_purge_path_stores_removes_ratings_and_quality(self):
        win = self.win
        path = str(self.dir / "gone.png")
        win._ratings = {pv._path_key(path): 5}
        win._quality_cache = {pv._path_key(path): {"score": 0.9, "label": "hq"}}
        ratings_file = self.dir / "ratings.json"
        quality_file = self.dir / "quality_cache.json"
        with patch.object(pv, "RATINGS_FILE", ratings_file), \
                patch.object(pv, "QUALITY_CACHE_FILE", quality_file):
            win._purge_path_stores(path)
        self.assertEqual(win._ratings, {})
        self.assertEqual(win._quality_cache, {})


class M8MetaPeriodicSaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_periodic_save_survives_without_close(self):
        import json as _json
        import time as _time
        d = ROOT / "metacase"
        d.mkdir(parents=True, exist_ok=True)
        cache_file = d / "meta_cache.json"
        from PIL import Image as _Image
        img = d / "one.png"
        _Image.new("RGB", (8, 8), (1, 2, 3)).save(img)
        with patch.object(pv.MetaCache, "_CACHE_FILE", cache_file):
            cache = pv.MetaCache()
            cache._d[pv._path_key(str(img))] = {"mtime": 1.0, "fsize": img.stat().st_size}
            cache._dirty_count = 499
            cache._last_save_ts = 0.0
            cache._note_dirty()  # crosses 500 -> async save thread
            deadline = _time.time() + 10
            ok = False
            while _time.time() < deadline:
                if cache_file.exists():
                    try:
                        data = _json.loads(cache_file.read_text("utf-8"))
                    except Exception:
                        data = {}
                    if pv._path_key(str(img)) in data:
                        ok = True
                        break
                _time.sleep(0.05)
            self.assertTrue(ok, "periodic meta save did not happen")


class M9RatingsLoadTests(unittest.TestCase):
    def test_load_ratings_validates_and_normalizes(self):
        d = ROOT / "ratingscase"
        d.mkdir(parents=True, exist_ok=True)
        f = d / "ratings.json"
        f.write_text(json.dumps({
            r"C:\Img\Good.PNG": 5,
            "str.png": "5",
            "list.png": [1],
            "bool.png": True,
            "range.png": 9,
            "float.png": 3.0,
            "zero.png": 0,
        }), encoding="utf-8")
        with patch.object(pv, "RATINGS_FILE", f):
            loaded = pv.load_ratings()
        self.assertEqual(loaded.get(pv._path_key(r"c:\img\good.png")), 5)
        self.assertEqual(loaded.get(pv._path_key("zero.png")), 0)
        self.assertNotIn(pv._path_key("str.png"), loaded)
        self.assertNotIn(pv._path_key("list.png"), loaded)
        self.assertNotIn(pv._path_key("bool.png"), loaded)
        self.assertNotIn(pv._path_key("range.png"), loaded)
        self.assertNotIn(pv._path_key("float.png"), loaded)


class M10MetaKeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_meta_keys_normalized_case_insensitive(self):
        from PIL import Image as _Image
        d = ROOT / "metakey"
        d.mkdir(parents=True, exist_ok=True)
        img = d / "CaseFile.PNG"
        _Image.new("RGB", (8, 8), (9, 9, 9)).save(img)
        pv.META.clear()
        try:
            pv.META.get(str(img))
            variant = str(img).replace("CaseFile.PNG", "casefile.png")
            self.assertIsNotNone(pv.META.peek(variant))
            self.assertTrue(pv.META.has(variant))
            snap = pv.META.snapshot()
            self.assertIn(pv._path_key(str(img)), snap)
            self.assertIsNotNone(pv._dict_get_path(snap, str(img)))
        finally:
            pv.META.clear()


class M11ScanWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def _run_worker(self, root, sub=True):
        results = {}
        worker = pv.ScanWorker(str(root), sub, {".png"})
        worker.finished.connect(lambda files, stats: results.update(files=files, stats=stats))
        worker.failed.connect(lambda msg: results.update(failed=msg))
        worker.warning.connect(lambda msg: results.update(warning=msg))
        worker.start()
        self.assertTrue(worker.wait(15000))
        for _ in range(5):
            self.app.processEvents()
        return results

    def _png(self, path: Path):
        from PIL import Image as _Image
        path.parent.mkdir(parents=True, exist_ok=True)
        _Image.new("RGB", (8, 8), (1, 1, 1)).save(path)

    def test_root_unreadable_emits_failed_not_empty(self):
        missing = ROOT / "no_such_dir_xyz"
        results = self._run_worker(missing)
        self.assertIn("failed", results)
        self.assertNotIn("files", results)

    def test_deleted_dir_excluded(self):
        base = ROOT / "scandeleted"
        if base.exists():
            import shutil
            shutil.rmtree(base)
        self._png(base / "a.png")
        self._png(base / ".deleted" / "gone.png")
        self._png(base / "sub" / ".deleted" / "gone2.png")
        self._png(base / "sub" / "b.png")
        results = self._run_worker(base)
        names = {os.path.basename(p) for p in results.get("files", [])}
        self.assertIn("a.png", names)
        self.assertIn("b.png", names)
        self.assertNotIn("gone.png", names)
        self.assertNotIn("gone2.png", names)

    def test_symlinks_followed(self):
        base = ROOT / "scanwitch"
        if base.exists():
            import shutil
            shutil.rmtree(base)
        self._png(base / "a.png")
        outside = ROOT / "scanoutside"
        outside.mkdir(parents=True, exist_ok=True)
        self._png(outside / "linked.png")
        link_file = base / "link.png"
        link_dir = base / "linkdir"
        try:
            os.symlink(outside / "linked.png", link_file)
            os.symlink(outside, link_dir, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink unavailable: {exc}")
        results = self._run_worker(base)
        names = {os.path.basename(p) for p in results.get("files", [])}
        self.assertIn("a.png", names)
        self.assertIn("link.png", names)          # file symlink followed
        self.assertIn("linked.png", names)        # dir symlink followed


    def test_subdir_unreadable_warns_but_finishes(self):
        base = ROOT / "scanblocked"
        if base.exists():
            import shutil
            shutil.rmtree(base, ignore_errors=True)
        self._png(base / "a.png")
        self._png(base / "blocked" / "b.png")
        self._png(base / "open" / "c.png")
        real_scandir = os.scandir

        def fake_scandir(path):
            if str(path).endswith(os.sep + "blocked"):
                raise PermissionError("denied")
            return real_scandir(path)

        results = {}
        worker = pv.ScanWorker(str(base), True, {".png"})
        worker.finished.connect(lambda files, stats: results.update(files=files))
        worker.failed.connect(lambda msg: results.update(failed=msg))
        worker.warning.connect(lambda msg: results.update(warning=msg))
        with patch.object(os, "scandir", fake_scandir):
            worker.start()
            self.assertTrue(worker.wait(15000))
        for _ in range(5):
            self.app.processEvents()
        self.assertIn("warning", results)
        names = {os.path.basename(p) for p in results.get("files", [])}
        self.assertEqual(names, {"a.png", "c.png"})


class _FakeBpmWorker(QThread):
    progress = Signal(int, int, str)
    finished_all = Signal(list, int)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        import time as _t
        for _ in range(60):
            if self._cancelled:
                break
            _t.sleep(0.1)


class M14BpmRetireTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_retire_does_not_block_gui_thread(self):
        import time as _t
        dlg = pv.SettingsDialog(None, {}, list(pv.SUPPORTED_EXTS), "loop")
        worker = _FakeBpmWorker()
        dlg._bpm_worker = worker
        worker.progress.connect(dlg._on_bpm_progress)
        worker.finished_all.connect(dlg._on_bpm_done)
        worker.failed.connect(dlg._on_bpm_failed)
        worker.start()
        _t.sleep(0.2)
        t0 = _t.perf_counter()
        dlg._retire_bpm_worker()
        elapsed = _t.perf_counter() - t0
        self.assertLess(elapsed, 1.0, f"retire blocked GUI for {elapsed:.2f}s")
        self.assertIn(worker, pv._DETACHED_HMV_WORKERS)
        self.assertTrue(worker.wait(8000))
        for _ in range(10):
            self.app.processEvents()
        dlg.deleteLater()
        self.app.processEvents()


class M15AudioSetupDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def _running_proc_dialog(self):
        from PySide6.QtCore import QProcess
        dlg = pv.AudioSetupDialog(None, ["soundfile"])
        proc = QProcess(dlg)
        proc.start(sys.executable, ["-c", "import time; time.sleep(30)"])
        self.assertTrue(proc.waitForStarted(5000))
        dlg._proc = proc
        return dlg, proc

    def test_reject_blocked_when_user_says_no(self):
        from PySide6.QtWidgets import QMessageBox as _MB
        dlg, proc = self._running_proc_dialog()
        try:
            with patch.object(_MB, "question", return_value=_MB.StandardButton.No):
                dlg.reject()
            # dialog was not rejected and the process is still running
            self.assertTrue(dlg._proc_running())
            self.assertIs(dlg._proc, proc)
        finally:
            if dlg._proc_running():
                dlg._proc.kill()
                dlg._proc.waitForFinished(3000)
            dlg.deleteLater()
            self.app.processEvents()

    def test_reject_yes_terminates_and_closes(self):
        from PySide6.QtCore import QProcess as _QP
        from PySide6.QtWidgets import QMessageBox as _MB
        dlg, proc = self._running_proc_dialog()
        with patch.object(_MB, "question", return_value=_MB.StandardButton.Yes):
            dlg.reject()
        self.assertIsNone(dlg._proc)
        self.assertEqual(proc.state(), _QP.ProcessState.NotRunning)
        dlg.deleteLater()
        self.app.processEvents()


class M12M13RetiredLoaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)
        cls.folder = ROOT / "fvretire"
        cls.folder.mkdir(parents=True, exist_ok=True)
        from PIL import Image as _Image
        cls.path = cls.folder / "one.png"
        _Image.new("RGB", (16, 16), (3, 3, 3)).save(cls.path)
        cls.win = pv.MainWindow(initial_path=str(cls.folder))
        cls.win.show()
        cls.win._load_folder(str(cls.folder))
        import time as _t
        deadline = _t.time() + 10
        while _t.time() < deadline:
            cls.app.processEvents()
            if cls.win._all_paths:
                break
            _t.sleep(0.01)

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        cls.app.processEvents()

    def _make_viewer(self):
        fv = pv.FullViewer(self.win, str(self.path), [str(self.path)], "loop")
        fv.show()
        for _ in range(10):
            self.app.processEvents()
        return fv

    def test_cleanup_removes_finished_keeps_running(self):
        import time as _t
        fv = self._make_viewer()
        try:
            done = _FakeBpmWorker()
            done.start()
            self.assertTrue(done.wait(8000))
            running = _FakeBpmWorker()
            running.start()
            _t.sleep(0.2)
            fv._retired_image_loaders.extend([done, running])
            fv._cleanup_retired_image_loaders()
            self.assertNotIn(done, fv._retired_image_loaders)
            self.assertIn(running, fv._retired_image_loaders)
            # periodic timer path as well
            self.assertTrue(running.wait(8000))
            fv._cleanup_retired_image_loaders()
            self.assertNotIn(running, fv._retired_image_loaders)
        finally:
            fv.close()
            self.app.processEvents()

    def test_close_does_not_block_serially(self):
        import time as _t
        fv = self._make_viewer()
        slow = _FakeBpmWorker()
        fv._retired_image_loaders.append(slow)
        slow.start()
        _t.sleep(0.2)
        t0 = _t.perf_counter()
        fv.close()
        elapsed = _t.perf_counter() - t0
        self.assertLess(elapsed, 2.0, f"close blocked {elapsed:.2f}s")
        self.assertTrue(slow.wait(8000))
        self.app.processEvents()


class M16SlideSourceFailureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_worker_reports_failed_paths(self):
        real_source = pv.SlideSource

        def flaky(path, metadata=None, safety="unknown"):
            if "bad" in str(path):
                raise RuntimeError("boom")
            return real_source(path, metadata=metadata, safety=safety)

        results = {}
        worker = pv.SlideSourceBuildWorker(["good.png", "bad.png"], False)
        worker.failed_paths.connect(lambda failures: results.update(failures=failures))
        worker.ready.connect(lambda items: results.update(items=items))
        with patch.object(pv, "SlideSource", flaky):
            worker.start()
            self.assertTrue(worker.wait(15000))
        for _ in range(5):
            self.app.processEvents()
        self.assertEqual([p for p, _ in results.get("failures", [])], ["bad.png"])
        self.assertIn("boom", results["failures"][0][1])
        self.assertEqual([p for p, _ in results.get("items", [])], ["good.png"])

    def test_receiver_discards_pending_and_reports(self):
        from PySide6.QtWidgets import QLabel as _QLabel
        fv = pv.FullViewer.__new__(pv.FullViewer)
        fv._hmv_slide_source_pending = {("bad.png", True)}
        fv._hmv_status_lbl = _QLabel("")
        fv._on_hmv_slide_sources_failed([("bad.png", "RuntimeError: boom")], True)
        self.assertEqual(fv._hmv_slide_source_pending, set())
        self.assertIn("1", fv._hmv_status_lbl.text())
        fv._hmv_status_lbl.deleteLater()
        self.app.processEvents()


class M17DigestTests(unittest.TestCase):
    def _make_file(self, name, size):
        p = ROOT / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if not p.exists() or p.stat().st_size != size:
            p.write_bytes(b"\xab" * size)
        return p

    def test_unsampled_region_change_changes_digest(self):
        from hmv.audio import AudioAnalysisEngine
        size = 8 << 20
        p = self._make_file("digest8m.bin", size)
        before = AudioAnalysisEngine.content_digest(p)
        self.assertEqual(pv._file_content_digest(str(p)), before)
        data = bytearray(p.read_bytes())
        data[(3 << 20) // 2] ^= 0xFF   # 1.5MiB: 旧サンプリングの未対象領域
        p.write_bytes(bytes(data))
        after = AudioAnalysisEngine.content_digest(p)
        self.assertNotEqual(before, after)
        self.assertNotEqual(before, pv._file_content_digest(str(p)))


class M18SchedulerStallTests(unittest.TestCase):
    def _snap(self, index, now, playing=True):
        from hmv.contracts import AudioSnapshot
        return AudioSnapshot(
            position_ms=index * 500, duration_ms=600_000, playing=playing,
            bpm=120.0, beat_index=index, bar_index=index // 4,
            timestamp_monotonic=now)

    def test_buffering_freeze_is_not_a_seek(self):
        from hmv.slideshow import SlideScheduler, SyncMode
        s = SlideScheduler(SyncMode.BEAT, interval_ms=1000)
        self.assertIsNone(s.update(self._snap(0, 0.0), now=0.0))
        self.assertIsNotNone(s.update(self._snap(1, 0.5), now=0.5))
        # 2秒間のバッファリング凍結（playing のまま位置不変）
        self.assertIsNone(s.update(self._snap(1, 1.5), now=1.5))
        self.assertIsNone(s.update(self._snap(1, 2.5), now=2.5))
        # 復帰して次の拍でイベントが消えていないこと
        event = s.update(self._snap(2, 3.0), now=3.0)
        self.assertIsNotNone(event)
        self.assertEqual(event.reason, SyncMode.BEAT)

    def test_genuine_seek_still_rebases(self):
        from hmv.slideshow import SlideScheduler, SyncMode
        s = SlideScheduler(SyncMode.BEAT, interval_ms=1000)
        s.update(self._snap(0, 0.0), now=0.0)
        self.assertIsNone(s.update(self._snap(20, 0.1), now=0.1))  # seek: no catch-up
        self.assertIsNone(s.update(self._snap(20, 0.2), now=0.2))
        self.assertIsNotNone(s.update(self._snap(21, 0.6), now=0.6))


class M19RotationBoundaryTests(unittest.TestCase):
    def test_no_reselect_before_beat_boundary_when_candidates_vanish(self):
        import random as _random
        from hmv.rotation import RandomRotation
        rot = RandomRotation(rng=_random.Random(42))
        cands = ["outline", "glow", "particles", "laser_sweep",
                 "spectrum", "energy_ring", "kick_pulse", "bass_shockwave"]
        sel0 = rot.update(0, cands)
        self.assertTrue(sel0)
        interval = rot.interval
        # 同じ拍・候補全消失でも即時再選択しない
        self.assertEqual(rot.update(0, []), sel0)
        for beat in range(1, interval):
            self.assertEqual(rot.update(beat, []), sel0, f"changed early at beat {beat}")
        # 区間境界で初めて選び直す（新しい候補から）
        other = ["warp_tunnel", "rgb_glitch", "line_ripple", "echo"]
        sel1 = rot.update(interval, other)
        self.assertTrue(set(sel1) <= set(other))


class M20ClampNanTests(unittest.TestCase):
    def test_clamp_nan_goes_low(self):
        from hmv.contracts import _clamp, AudioSnapshot, MusicEvent, MusicEventKind
        nan = float("nan")
        self.assertEqual(_clamp(nan, 0.0, 1.0), 0.0)
        self.assertEqual(_clamp(float("inf"), 0.0, 1.0), 1.0)
        snap = AudioSnapshot(rms=nan, bpm=nan, spectrum=(nan, 0.5))
        self.assertEqual(snap.rms, 0.0)
        self.assertEqual(snap.bpm, 0.0)
        self.assertEqual(snap.spectrum, (0.0, 0.5))
        ev = MusicEvent(kind=MusicEventKind.BEAT, strength=nan)
        self.assertEqual(ev.strength, 0.0)

    def test_directive_nan_multipliers_go_zero(self):
        from hmv.director import PerformanceDirective
        d = PerformanceDirective(master_intensity=float("nan"),
                                 effect_multipliers={"x": float("nan"), "y": 3.0})
        self.assertEqual(d.master_intensity, 0.0)
        self.assertEqual(d.effect_multipliers["x"], 0.0)
        self.assertEqual(d.effect_multipliers["y"], 2.0)


class M21DirectorPauseTests(unittest.TestCase):
    def _snap(self, playing, section, now, energy_rms=0.9):
        from hmv.contracts import AudioSnapshot, HmvSection
        return AudioSnapshot(
            position_ms=1000, duration_ms=600_000, playing=playing, bpm=120.0,
            rms=energy_rms, section=section, section_strength=0.9,
            drop_intensity=0.9, timestamp_monotonic=now)

    def test_pause_resets_section_and_multipliers(self):
        from hmv.contracts import HmvSection
        from hmv.director import PerformanceDirector
        d = PerformanceDirector()
        d.update(self._snap(True, HmvSection.DROP, 0.0), now_ms=0.0)
        d.update(self._snap(True, HmvSection.DROP, 1.0), now_ms=200.0)
        self.assertEqual(d.directive.section, HmvSection.DROP)
        self.assertTrue(dict(d.directive.effect_multipliers))
        paused = d.update(self._snap(False, HmvSection.DROP, 2.0), now_ms=1000.0)
        self.assertEqual(paused.section, HmvSection.NORMAL)
        self.assertEqual(dict(paused.effect_multipliers), {})
        self.assertLessEqual(paused.master_intensity, 0.65)

    def test_pause_time_not_counted_for_stability(self):
        from hmv.contracts import HmvSection
        from hmv.director import PerformanceDirector
        d = PerformanceDirector(min_section_ms=120.0)
        drop = self._snap(True, HmvSection.DROP, 0.0)
        d.update(drop, now_ms=0.0)
        # 長い停止を挟む。停止時間で安定化したとみなされないこと。
        d.update(self._snap(False, HmvSection.DROP, 1.0), now_ms=50.0)
        resumed = d.update(drop, now_ms=100_000.0)
        self.assertNotEqual(resumed.section, HmvSection.DROP)
        settled = d.update(drop, now_ms=100_200.0)
        self.assertEqual(settled.section, HmvSection.DROP)


class M22M23HideAllEffectsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def _layer(self):
        from PySide6.QtWidgets import QGraphicsScene as _GS
        from hmv.effects import HmvEffectLayer
        scene = _GS()
        return scene, HmvEffectLayer(scene)

    def test_hide_all_effects_covers_new_items(self):
        _scene, layer = self._layer()
        named = []
        for attr in ("_line_ripple_item", "_vj_overlay", "_vj_transform",
                     "_echo_item", "_distortion_item", "_laser_item",
                     "_outline_item", "_glow_item", "_flash_item"):
            item = getattr(layer, attr)
            item.show()
            named.append(item)
        layer._hide_all_effects()
        for item in named:
            self.assertFalse(item.isVisible())

    def test_reset_clears_outline_echoes(self):
        from PySide6.QtWidgets import QGraphicsPixmapItem as _PX
        _scene, layer = self._layer()
        echo_item = _PX()
        _scene.addItem(echo_item)
        echo_item.show()
        layer._outline_echoes = [[0.0, echo_item]]
        layer.reset()
        self.assertEqual(layer._outline_echoes, [])
        self.assertFalse(echo_item.isVisible())
        self.assertIn(echo_item, layer._outline_echo_pool)


class M24GpuResetTests(unittest.TestCase):
    def test_reset_clears_lazy_state(self):
        from hmv.gpu_adapter import GpuFxAdapter
        a = GpuFxAdapter()
        a._outline_echoes = [1.0, 2.0]
        a._line_env = 0.9
        # [v2.43.58] V48 #7: the radial laser has no x/angle state; the
        # arc ignition state (lines + age) is the lazy state to clear.
        a._arc_lines_state = [(0.3, 0.1, 0.0, 0.5)]
        a._arc_age = 3.0
        a._flares = [[0.5, 0.5, 0.1, 1.0]]
        a._echo_last_reset = 3.0
        a._arc_y = 0.3
        a._arc_angle = 0.2
        a.reset()
        self.assertEqual(a._outline_echoes, [])
        self.assertEqual(a._line_env, 0.0)
        self.assertEqual(a._arc_lines_state, [])
        self.assertEqual(a._arc_age, 99.0)
        self.assertEqual(a._flares, [])
        self.assertEqual(a._echo_last_reset, -10.0)
        self.assertEqual(a._arc_y, 0.5)
        self.assertEqual(a._arc_angle, 0.0)


class M25GpuFreezeTests(unittest.TestCase):
    def _context(self, keys=("time_stop",)):
        from hmv.contracts import EFFECT_SPECS, AudioSnapshot, EffectContext, HmvSection
        return EffectContext(
            snapshot=AudioSnapshot(
                playing=True, bpm=120.0, section=HmvSection.DROP,
                duration_ms=600_000, position_ms=1000),
            intensity=1.0,
            enabled={spec.key: spec.key in keys for spec in EFFECT_SPECS},
            strengths={key: 100 for key in keys},
        )

    def test_envelope_does_not_decay_while_frozen(self):
        from hmv.gpu_adapter import GpuFxAdapter
        a = GpuFxAdapter()
        ctx = self._context()
        a.update(ctx, (), 16.0)          # 初回で凍結開始（DROP）
        self.assertTrue(a._frozen)
        a._kick_env = 1.0
        a.update(ctx, (), 500.0)         # 凍結中0.5秒経過しても減衰しない
        self.assertGreater(a._kick_env, 0.9)


class M26LaserFixedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_cpu_laser_phase_fixed_without_bpm(self):
        # [v2.43.58] V48 #7: radial beams; without BPM the bar-0 centers
        # are used deterministically (no per-frame random jumps).
        from PySide6.QtWidgets import QGraphicsScene as _GS
        from hmv.contracts import EFFECT_SPECS, AudioSnapshot, EffectContext
        from hmv.effects import HmvEffectLayer
        layer = HmvEffectLayer(_GS())
        ctx = EffectContext(
            snapshot=AudioSnapshot(playing=True, bpm=0.0, rms=0.8),
            intensity=1.0,
            enabled={s.key: s.key == "laser_sweep" for s in EFFECT_SPECS},
            strengths={"laser_sweep": 100},
        )
        seen = None
        for _ in range(5):
            layer._update_laser(ctx, {"laser_sweep": True}, 0.016)
            beams = layer._laser_item.beams
            self.assertTrue(8 <= len(beams) <= 15)
            centers = {(round(b[0], 6), round(b[1], 6)) for b in beams}
            self.assertTrue(2 <= len(centers) <= 3)
            if seen is None:
                seen = centers
            self.assertEqual(centers, seen)

    def test_gpu_laser_phase_fixed_without_bpm(self):
        # [v2.43.58] V48 #7: without BPM, bar-0 radial centers are used.
        from hmv.contracts import EFFECT_SPECS, AudioSnapshot, EffectContext
        from hmv.gpu_adapter import GpuFxAdapter
        a = GpuFxAdapter()
        ctx = EffectContext(
            snapshot=AudioSnapshot(playing=True, bpm=0.0, rms=0.8),
            intensity=1.0,
            enabled={s.key: s.key == "laser_sweep" for s in EFFECT_SPECS},
            strengths={"laser_sweep": 100},
        )
        seen = None
        for _ in range(3):
            params = a.update(ctx, (), 16.0)
            self.assertTrue(8 <= len(params.laser_beams) <= 15)
            centers = {(round(b[0], 6), round(b[1], 6)) for b in params.laser_beams}
            if seen is None:
                seen = centers
            self.assertEqual(centers, seen)


class M27AuraCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def _renderer(self):
        from PySide6.QtCore import QRectF as _RF
        from PySide6.QtWidgets import QGraphicsScene as _GS, QGraphicsPixmapItem as _PX
        from PySide6.QtGui import QPixmap as _PM
        from hmv.effects_p2 import P2EffectRenderer
        scene = _GS()
        scene.setSceneRect(_RF(0, 0, 200, 150))
        pm = _PM(120, 90)
        pm.fill(0xFF808080)
        base = _PX(pm)
        scene.addItem(base)
        r = P2EffectRenderer(scene)
        r.set_source_pixmap(pm, _RF(0, 0, 120, 90))
        return r

    def _ctx(self, on=True):
        from hmv.contracts import AudioSnapshot, EffectContext
        return EffectContext(
            snapshot=AudioSnapshot(playing=True, bass=0.8, rms=0.8),
            intensity=1.0,
            enabled={"energy_aura": on},
            strengths={"energy_aura": 200 if on else 0},
        )

    def test_aura_not_generated_when_disabled(self):
        r = self._renderer()
        r._update_aura(self._ctx(on=False), 0.0)
        self.assertFalse(r._aura_ready)
        self.assertFalse(r._aura.isVisible())

    def test_aura_color_quantized_not_every_frame(self):
        r = self._renderer()
        r._update_aura(self._ctx(), 1.0)
        key1 = r._aura.pixmap().cacheKey()
        r._update_aura(self._ctx(), 1.0)   # 同一時刻: 再生成なし
        self.assertEqual(r._aura.pixmap().cacheKey(), key1)
        r._elapsed += 1.0                  # 色相+30°: 量子化を跨ぐ
        r._update_aura(self._ctx(), 1.0)
        self.assertNotEqual(r._aura.pixmap().cacheKey(), key1)
        r.dispose()


class M28PixelSortCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_psort_result_cached_for_same_input(self):
        import time as _time
        from PySide6.QtGui import QColor as _QC, QImage as _QI, QPainter as _QP, QPixmap as _PM
        from hmv.effects import _VjTransformItem
        src = _PM(160, 120)
        src.fill(_QC(200, 200, 200))
        item = _VjTransformItem()
        item.mode = "psort"
        item.strength = 0.8
        item.setPixmap(src)
        out1 = _QI(160, 120, _QI.Format.Format_RGBA8888)
        p1 = _QP(out1)
        item.paint(p1, None)
        p1.end()
        self.assertIsNotNone(item._psort_cache_image)
        t0 = _time.perf_counter()
        out2 = _QI(160, 120, _QI.Format.Format_RGBA8888)
        p2 = _QP(out2)
        item.paint(p2, None)
        p2.end()
        second_ms = (_time.perf_counter() - t0) * 1000.0
        self.assertEqual(out1.bits().tobytes()[:64], out2.bits().tobytes()[:64])
        self.assertLess(second_ms, 50.0)


class M30DuplicateDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)
        cls.folder = ROOT / "dupmany"
        cls.folder.mkdir(parents=True, exist_ok=True)
        from PIL import Image as _Image
        cls.paths = []
        for i in range(24):
            p = cls.folder / f"d{i:02d}.png"
            if not p.exists():
                _Image.new("RGB", (320, 240), (i * 9 % 256, 100, 140)).save(p)
            cls.paths.append(str(p))
        cls.win = pv.MainWindow(initial_path=str(cls.folder))
        cls.win.show()
        cls.win._load_folder(str(cls.folder))
        import time as _t
        deadline = _t.time() + 10
        while _t.time() < deadline:
            cls.app.processEvents()
            if cls.win._all_paths:
                break
            _t.sleep(0.01)

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        cls.app.processEvents()

    def test_dialog_construction_does_not_block_on_decodes(self):
        import time as _t
        from PySide6.QtWidgets import QDialog as _QD, QToolButton as _TB
        groups = []
        for gi in range(6):
            chunk = self.paths[gi * 4:(gi + 1) * 4]
            groups.append({"id": gi + 1, "mode": "exact", "paths": chunk,
                           "keep": chunk[0]})
        captured = {}

        def fake_run_dialog(dlg_self):
            captured["dlg"] = dlg_self
            return 0

        t0 = _t.perf_counter()
        with patch.object(_QD, "exec", fake_run_dialog):
            self.win._show_duplicate_results(
                groups, {"scanned": 24, "exact_groups": 6, "similar_groups": 0,
                         "duplicate_files": 18})
        elapsed = _t.perf_counter() - t0
        self.assertLess(elapsed, 2.0, f"dialog construction blocked {elapsed:.2f}s")
        dlg = captured["dlg"]
        buttons = [b for b in dlg.findChildren(_TB)
                   if b.width() == 164 and b.height() == 164]
        self.assertGreaterEqual(len(buttons), 24)
        # 後読みでアイコンがそのうち付くこと
        deadline = _t.time() + 15
        ok = False
        while _t.time() < deadline:
            self.app.processEvents()
            if any(not b.icon().isNull() for b in buttons):
                ok = True
                break
            _t.sleep(0.02)
        self.assertTrue(ok, "async thumbnails never arrived")
        dlg.close()
        self.app.processEvents()


class M29SavePngParamsTests(unittest.TestCase):
    def _chunk(self, ctype, data):
        import struct as _st
        import zlib as _zl
        return (_st.pack(">I", len(data)) + ctype + data
                + _st.pack(">I", _zl.crc32(ctype + data) & 0xFFFFFFFF))

    def _valid_png(self, with_old_params=True):
        import struct as _st
        import zlib as _zl
        sig = b"\x89PNG\r\n\x1a\n"
        ihdr = self._chunk(b"IHDR", _st.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        parts = [sig, ihdr]
        if with_old_params:
            parts.append(self._chunk(b"tEXt", b"parameters\x00old parameters"))
            parts.append(self._chunk(b"zTXt", b"parameters\x00"
                                       + bytes([0]) + _zl.compress(b"old ztxt params")))
        idat = self._chunk(b"IDAT", _zl.compress(b"\x00\xff\x00\x00\xff"))
        parts.append(idat)
        parts.append(self._chunk(b"IEND", b""))
        return b"".join(parts), idat

    def _read_chunks(self, data):
        import struct as _st
        out = []
        p = 8
        while p < len(data):
            ln = _st.unpack(">I", data[p:p + 4])[0]
            ct = data[p + 4:p + 8]
            out.append((ct, data[p + 8:p + 8 + ln]))
            p += 12 + ln
        return out

    def test_valid_png_replaces_and_strips_ztxt(self):
        d = ROOT / "pngparams"
        d.mkdir(parents=True, exist_ok=True)
        src = d / "img.png"
        raw, idat = self._valid_png()
        src.write_bytes(raw)
        pv.save_png_params(str(src), "new parameters here")
        chunks = self._read_chunks(src.read_bytes())
        param_chunks = [(ct, data) for ct, data in chunks
                        if ct in (b"tEXt", b"iTXt", b"zTXt")
                        and data.split(b"\x00", 1)[0] == b"parameters"]
        self.assertEqual(len(param_chunks), 1)
        self.assertEqual(param_chunks[0][0], b"iTXt")
        self.assertIn(b"new parameters here", param_chunks[0][1])
        self.assertIn((b"IDAT", idat[8:-4]), chunks)
        self.assertFalse(Path(str(src) + ".bak").exists())

    def test_truncated_png_fails_and_preserves_original(self):
        d = ROOT / "pngparams"
        d.mkdir(parents=True, exist_ok=True)
        src = d / "broken.png"
        raw, _idat = self._valid_png()
        truncated = raw[:len(raw) - 20]  # IDAT途中/IEND欠落
        src.write_bytes(truncated)
        with self.assertRaises(ValueError):
            pv.save_png_params(str(src), "new")
        self.assertEqual(src.read_bytes(), truncated)
        bak = Path(str(src) + ".bak")
        # 解析失敗では元ファイルを触らないため .bak は不要（作られなくてよい）。
        if bak.exists():
            self.assertEqual(bak.read_bytes(), truncated)

    def test_write_failure_keeps_bak_for_recovery(self):
        d = ROOT / "pngparams"
        d.mkdir(parents=True, exist_ok=True)
        src = d / "writefail.png"
        raw, _idat = self._valid_png()
        src.write_bytes(raw)
        with patch.object(os, "replace", side_effect=OSError("replace failed")):
            with self.assertRaises(OSError):
                pv.save_png_params(str(src), "new params")
        self.assertEqual(src.read_bytes(), raw)
        bak = Path(str(src) + ".bak")
        self.assertTrue(bak.exists(), ".bak should remain for recovery")
        self.assertEqual(bak.read_bytes(), raw)

    def test_missing_iend_fails(self):
        d = ROOT / "pngparams"
        d.mkdir(parents=True, exist_ok=True)
        src = d / "noiend.png"
        raw, _idat = self._valid_png()
        no_iend = raw[:-12]
        src.write_bytes(no_iend)
        with self.assertRaises(ValueError):
            pv.save_png_params(str(src), "new")
        self.assertEqual(src.read_bytes(), no_iend)


class M31QualityMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)
        cls.folder = ROOT / "qualitymenu"
        cls.folder.mkdir(parents=True, exist_ok=True)
        from PIL import Image as _Image
        cls.paths = []
        for i in range(4):
            p = cls.folder / f"q{i}.png"
            if not p.exists():
                _Image.new("RGB", (32, 32), (i * 60, 100, 140)).save(p)
            cls.paths.append(str(p))
        cls.win = pv.MainWindow(initial_path=str(cls.folder))
        cls.win.show()
        cls.win._load_folder(str(cls.folder))
        import time as _t
        deadline = _t.time() + 10
        while _t.time() < deadline:
            cls.app.processEvents()
            if cls.win._all_paths:
                break
            _t.sleep(0.01)

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        cls.app.processEvents()

    def _find_action(self, text_part):
        from PySide6.QtGui import QAction
        for act in self.win.findChildren(QAction):
            if text_part in act.text():
                return act
        return None

    def test_ai_menu_and_speed_actions_exist(self):
        self.assertIsNotNone(self._find_action("AI評価を開始"))
        self.assertIsNotNone(self._find_action("低だけ表示"))
        self.assertIsNotNone(self._find_action("低を全選択"))
        self.assertIsNotNone(self._find_action("低を削除"))
        self.assertEqual(set(self.win._quality_speed_actions),
                         {"auto", "eco", "standard", "fast", "max"})
        checked = [k for k, a in self.win._quality_speed_actions.items() if a.isChecked()]
        self.assertEqual(checked, [self.win._quality_perf_profile])

    def test_filter_and_select_via_actions(self):
        win = self.win
        win._quality_cache = {
            pv._path_key(win._all_paths[0]): {"score": 0.9, "label": "low"},
            pv._path_key(win._all_paths[1]): {"score": 0.9, "label": "high"},
        }
        low_action = self._find_action("低だけ表示")
        self.assertIsNotNone(low_action)
        low_action.trigger()
        import time as _t
        deadline = _t.time() + 15
        while _t.time() < deadline:
            self.app.processEvents()
            if win._quality_filter_state == "low" and win._filtered == [win._all_paths[0]]:
                break
            _t.sleep(0.02)
        self.assertEqual(win._quality_filter_state, "low")
        self.assertEqual(win._filtered, [win._all_paths[0]])
        # フィルター適用が落ち着いてから選択させる（スイート実行時の競合回避）。
        # 残っているデバウンス/先読み完了時の再フィルターが選択を消すため、
        # 先読み完了を待ち、フィルタータイマーを止めてから選択する。
        deadline = _t.time() + 15
        while _t.time() < deadline:
            self.app.processEvents()
            fw = getattr(win, "_filter_worker", None)
            if getattr(win, "_preload_complete", False) and (fw is None or not fw.isRunning()):
                break
            _t.sleep(0.02)
        win._filter_timer.stop()
        if getattr(win, "_filter_worker", None) is not None:
            win._retire_worker(win._filter_worker)
            win._filter_worker = None
        select_action = self._find_action("低を全選択")
        select_action.trigger()
        for _ in range(10):
            self.app.processEvents()
        self.assertEqual(win._grid.get_selection(), [win._all_paths[0]])
        # 速度切替の配線
        win._quality_speed_actions["eco"].trigger()
        self.assertEqual(win._quality_perf_profile, "eco")
        self.assertTrue(win._quality_speed_actions["eco"].isChecked())
        win._set_quality_filter("all")

    def test_sorter_module_contract_without_model(self):
        import image_quality_sorter as sorter
        self.assertTrue(hasattr(sorter, "HAS_TRANSFORMERS"))
        self.assertTrue(hasattr(sorter, "torch"))
        worker = sorter.QualityWorker([], {}, "cpu", False, "auto")
        got = {}

        def _done(cancelled):
            got["cancelled"] = cancelled

        worker.finished_scan.connect(_done)
        worker.failed.connect(lambda m: got.update(failed=m))
        worker.start()
        self.assertTrue(worker.wait(15000))
        for _ in range(10):
            self.app.processEvents()
        self.assertEqual(got.get("cancelled"), False)
        self.assertNotIn("failed", got)


if __name__ == "__main__":
    unittest.main()
