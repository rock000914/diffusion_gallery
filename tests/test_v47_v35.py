"""FIX_PROMPT_V47 verification (v2.43.57): WebP thumb-cache stride fix.

The pre-fix ``_qimage_to_pil`` ignored ``QImage.bytesPerLine()`` padding,
so RGB (Format_RGB888) thumbnails whose width was not a multiple of 4
were stored into .webp with accumulating row shift (measured MAE 46-57
at widths 161-163). These tests cover, for widths 160-163 (pad 0-3),
both RGB and RGBA images through cache generation -> memory clear ->
disk reload pixel comparison, the RAWX fallback path, and the cache
format generation bump "3" -> "4" with the startup purge deleting stale
generation files while preserving foreign files.

Run:  python -m unittest tests.test_v47_v35 -v
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISO = tempfile.TemporaryDirectory(prefix="dg_v47_")
for _k in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_k] = str(Path(_ISO.name) / _k)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _ISO.name
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(_ROOT))

import numpy as np
from PIL import Image
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import png_viewer as pv

_WIDTHS = (160, 161, 162, 163)
_SIZE = 240


def _pattern_image(mode: str, w: int, h: int = 120) -> Image.Image:
    """Smooth gradient: correct WebP quality-80 MAE stays ~1-2, while a
    one-byte-per-row stride shift becomes a large diagonal error."""
    img = Image.new(mode, (w, h))
    px = img.load()
    for y in range(h):
        for x in range(w):
            r = (x * 255) // max(1, w - 1)
            g = (y * 255) // max(1, h - 1)
            b = ((x + y) * 255) // max(1, w + h - 2)
            if mode == "RGBA":
                px[x, y] = (r, g, b, 200 + ((x // 32) % 2) * 55)
            else:
                px[x, y] = (r, g, b)
    return img


def _to_array(qi) -> np.ndarray:
    """Stride-respecting QImage -> array conversion, independent of the
    code under test (pv._qimage_to_pil)."""
    fmt = (QImage.Format.Format_RGBA8888 if qi.hasAlphaChannel()
           else QImage.Format.Format_RGB888)
    src = qi.convertToFormat(fmt)
    ch = 4 if fmt == QImage.Format.Format_RGBA8888 else 3
    arr = np.frombuffer(src.bits(), dtype=np.uint8).reshape(
        src.height(), src.bytesPerLine())[:, :src.width() * ch]
    return arr.reshape(src.height(), src.width(), ch).astype(np.int16)


def _mae(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.mean(np.abs(a - b)))


class StrideWebpRoundtripTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(_ISO.name) / "imgs_stride"
        cls.folder.mkdir(exist_ok=True)
        cls.webp_files = {}
        cls.rawx_files = {}
        for mode in ("RGB", "RGBA"):
            for w in _WIDTHS:
                p = cls.folder / f"{mode.lower()}_w{w}.png"
                _pattern_image(mode, w).save(p)
                cls.webp_files[(mode, w)] = p
                q = cls.folder / f"{mode.lower()}_w{w}_rawx.png"
                _pattern_image(mode, w).save(q)
                cls.rawx_files[(mode, w)] = q

    def _clear_mem(self):
        with pv._mem_lock:
            pv._mem.clear()

    def _roundtrip_mae(self, path: Path, expected_width: int):
        self._clear_mem()
        first = pv.load_thumb_image(str(path), _SIZE)
        self.assertIsNotNone(first)
        self.assertFalse(first.isNull())
        self.assertEqual(first.width(), expected_width)
        first_arr = _to_array(first)
        self._clear_mem()
        second = pv.load_thumb_image(str(path), _SIZE)
        self.assertIsNotNone(second)
        self.assertFalse(second.isNull())
        self.assertEqual((second.width(), second.height()),
                         (first.width(), first.height()))
        return first, _mae(first_arr, _to_array(second))

    def test_webp_rgb_widths_160_to_163_mae_under_3(self):
        for w in _WIDTHS:
            with self.subTest(mode="RGB", width=w):
                path = self.webp_files[("RGB", w)]
                _, value = self._roundtrip_mae(path, w)
                ck = pv._cache_key(str(path), pv._thumb_pixel_size(_SIZE, 1.0))
                self.assertTrue(str(ck).endswith(".webp"), ck)
                self.assertTrue(ck.exists(), ck)
                print(f"\n[V47 webp RGB w={w}] MAE={value:.3f}")
                self.assertLess(value, 3.0, f"RGB width {w} MAE={value}")

    def test_webp_rgba_widths_160_to_163_mae_under_3(self):
        for w in _WIDTHS:
            with self.subTest(mode="RGBA", width=w):
                path = self.webp_files[("RGBA", w)]
                second, value = self._roundtrip_mae(path, w)
                self.assertTrue(second.hasAlphaChannel())
                print(f"\n[V47 webp RGBA w={w}] MAE={value:.3f}")
                self.assertLess(value, 3.0, f"RGBA width {w} MAE={value}")

    def test_rawx_fallback_widths_160_to_163_mae_zero(self):
        for mode in ("RGB", "RGBA"):
            for w in _WIDTHS:
                with self.subTest(mode=mode, width=w):
                    path = self.rawx_files[(mode, w)]
                    with patch.object(pv, "_webp_supported", lambda: False):
                        _, value = self._roundtrip_mae(path, w)
                    ck = pv._cache_key(str(path), pv._thumb_pixel_size(_SIZE, 1.0))
                    self.assertTrue(pv._raw_cache_key(ck).exists(), ck)
                    print(f"\n[V47 rawx {mode} w={w}] MAE={value:.3f}")
                    self.assertEqual(value, 0.0, f"{mode} width {w} MAE={value}")

    def test_cache_generation_4_purge_and_regeneration(self):
        self.assertEqual(pv._CACHE_FORMAT_VERSION, "4")
        d = Path(_ISO.name) / "purge_case"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{'a' * 32}.webp").write_bytes(b"broken stride webp")
        (d / f"{'b' * 32}.raw").write_bytes(b"stale rawx")
        (d / f"{'c' * 32}.pkl").write_bytes(b"stale pkl")
        (d / "photo.webp").write_bytes(b"real user image")
        ver = d / ".fmt_version"
        ver.write_text("3")  # previous (broken) generation stamp
        path = self.webp_files[("RGB", 161)]
        with patch.object(pv, "CACHE_DIR", d), patch.object(pv, "_CACHE_VER_FILE", ver):
            pv._purge_stale_thumb_cache()
            self.assertFalse((d / f"{'a' * 32}.webp").exists(), "stale .webp survived purge")
            self.assertFalse((d / f"{'b' * 32}.raw").exists(), "stale .raw survived purge")
            self.assertFalse((d / f"{'c' * 32}.pkl").exists(), "stale .pkl survived purge")
            self.assertTrue((d / "photo.webp").exists(), "foreign .webp was purged")
            self.assertEqual(ver.read_text().strip(), "4")
            # regeneration: first load after the purge writes a fresh .webp
            self._clear_mem()
            img = pv.load_thumb_image(str(path), _SIZE)
            self.assertIsNotNone(img)
            self.assertFalse(img.isNull())
            ck = pv._cache_key(str(path), pv._thumb_pixel_size(_SIZE, 1.0))
            self.assertEqual(ck.parent, d)
            self.assertTrue(ck.exists(), ck)
            first_arr = _to_array(img)
            self._clear_mem()
            again = pv.load_thumb_image(str(path), _SIZE)
            self.assertIsNotNone(again)
            value = _mae(first_arr, _to_array(again))
            print(f"\n[V47 purge regen RGB w=161] MAE={value:.3f} cache={ck.name}")
            self.assertLess(value, 3.0, f"regenerated RGB width 161 MAE={value}")


if __name__ == "__main__":
    unittest.main()
