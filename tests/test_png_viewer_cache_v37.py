"""FIX_PROMPT_V37 #1/#2: png_viewer-side caches must survive an mtime-only
change (Google Drive sync touches mtime without changing content).

Covers the BPM reference path (detect_bpm_reference, which used to save
entries without a digest while its check required one) and the beat cache
(_audio_entry_valid used to compare mtime).

Run:  python -m unittest tests.test_png_viewer_cache_v37 -v
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

_TEMP = tempfile.TemporaryDirectory(prefix="dg_pv_cache_37_")
for _key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_key] = str(Path(_TEMP.name) / _key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _TEMP.name
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np                      # noqa: E402
import soundfile as sf                  # noqa: E402

import png_viewer as pv                 # noqa: E402


def _write_audio(path: Path, seconds: float = 3.0) -> None:
    t = np.linspace(0, seconds, int(22050 * seconds), endpoint=False)
    gate = (np.mod(t, 0.5) < 0.06).astype(np.float32)     # clear beat onsets
    signal = (0.5 * np.sin(2 * np.pi * 110 * t) * gate).astype(np.float32)
    sf.write(path, signal, 22050)


class PngViewerCacheTests(unittest.TestCase):
    def setUp(self):
        folder = Path(_TEMP.name) / "audio"
        folder.mkdir(exist_ok=True)
        self.wav = folder / "tone.wav"
        _write_audio(self.wav)
        for attribute, value in (("BPM_CACHE_FILE", Path(_TEMP.name) / "bpm_cache.json"),
                                 ("BEAT_CACHE_FILE", Path(_TEMP.name) / "beat_cache.json")):
            patcher = patch.object(pv, attribute, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        pv._bpm_cache = None
        pv._beat_cache = None
        self.addCleanup(setattr, pv, "_bpm_cache", None)
        self.addCleanup(setattr, pv, "_beat_cache", None)

    def _touch_mtime_only(self):
        stat = self.wav.stat()
        os.utime(self.wav, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))

    # ---------------------------------------------------------- item 1
    def test_bpm_reference_reuses_its_own_entry_after_mtime_touch(self):
        calls = []

        def fake_probe(path, sample_sec=30):
            calls.append(path)
            return 128.0, (0.1, 0.6, 1.1)

        with patch.object(pv, "_bpm_reference_subprocess", fake_probe):
            first = pv.detect_bpm_reference(str(self.wav))
            self.assertEqual(len(calls), 1)
            entry = pv._load_bpm_cache()[str(self.wav)]
            self.assertIsNotNone(entry.get("digest"),
                                 "the reference must save a digest with its entry")
            self._touch_mtime_only()
            pv._bpm_cache = None            # simulate an app restart
            second = pv.detect_bpm_reference(str(self.wav))
            self.assertEqual(len(calls), 1,
                             "the BPM probe re-ran after an mtime-only change")
        self.assertEqual(first, second)

    def test_bpm_reference_reprobes_after_content_change(self):
        calls = []

        def fake_probe(path, sample_sec=30):
            calls.append(path)
            return 128.0, (0.1, 0.6, 1.1)

        with patch.object(pv, "_bpm_reference_subprocess", fake_probe):
            pv.detect_bpm_reference(str(self.wav))
            with self.wav.open("ab") as handle:
                handle.write(b"\0" * 2048)
            pv._bpm_cache = None
            pv.detect_bpm_reference(str(self.wav))
        self.assertEqual(len(calls), 2)

    # ---------------------------------------------------------- item 2
    @unittest.skipUnless(getattr(pv, "HAS_LIBROSA", False), "librosa unavailable")
    def test_beat_cache_reuses_entry_after_mtime_touch(self):
        first = pv.detect_audio_features(str(self.wav))
        self.assertIsNotNone(first)
        entry = pv._load_beat_cache()[str(self.wav)]
        self.assertIsNotNone(entry.get("digest"),
                             "the beat cache must save a digest with its entry")
        self._touch_mtime_only()
        pv._beat_cache = None
        with patch.object(pv, "_analyze_audio_features",
                          side_effect=AssertionError("re-analyzed")):
            second = pv.detect_audio_features(str(self.wav))
        self.assertIsNotNone(second)
        self.assertEqual(first[0], second[0])

    @unittest.skipUnless(getattr(pv, "HAS_LIBROSA", False), "librosa unavailable")
    def test_detect_beats_reuses_entry_after_mtime_touch(self):
        before = pv.detect_beats(str(self.wav))
        self._touch_mtime_only()
        pv._beat_cache = None
        with patch.object(pv, "_analyze_audio_features",
                          side_effect=AssertionError("re-analyzed")):
            after = pv.detect_beats(str(self.wav))
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
