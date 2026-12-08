from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import soundfile as sf

from hmv.audio import AudioAnalysisCancelled, AudioFeatureAnalyzer
from tests.test_hmv_audio import local_tempo_medley_track


class HmvPartialDeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.audio, _ = local_tempo_medley_track()

    def test_priority_features_arrive_before_eof_and_final_result_is_retained(self):
        original = sf.SoundFile
        with tempfile.TemporaryDirectory(prefix="dg_partial_delivery_") as temporary:
            root = Path(temporary)
            path = root / "medley.wav"
            sf.write(path, self.audio, 22050, subtype="PCM_16")
            for priority_ms, expected_range in (
                (0, (0.0, 120.0)),
                (30_000, (15.0, 150.0)),
                (150_000, (135.0, 180.0)),
            ):
                with self.subTest(priority_ms=priority_ms):
                    state = {"eof": False, "samples_read": 0}
                    callbacks = []

                    class TrackingSoundFile(original):
                        def read(self, *args, **kwargs):
                            block = super().read(*args, **kwargs)
                            if len(block) == 0:
                                state["eof"] = True
                            else:
                                state["samples_read"] += len(block)
                            return block

                    def deliver(result):
                        callbacks.append((bool(state["eof"]), result))

                    analyzer = AudioFeatureAnalyzer(cache_dir=root / f"cache-{priority_ms}")
                    with patch.object(sf, "SoundFile", TrackingSoundFile):
                        final = analyzer.analyze(
                            path, priority_position_ms=priority_ms, result_callback=deliver,
                        )
                    self.assertTrue(callbacks)
                    eof_seen, partial = callbacks[0]
                    self.assertFalse(eof_seen)
                    self.assertFalse(partial.complete)
                    self.assertTrue(final.complete)
                    self.assertIs(analyzer.analysis, final)
                    self.assertTrue(any(
                        abs(start - expected_range[0]) < 0.01 and abs(end - expected_range[1]) < 0.01
                        for start, end in partial.analyzed_ranges
                    ))
                    # range終端がEOFでも、特徴量と拍はread()で返ったsampleだけで構成する。
                    prefix_end = state["samples_read"] / 22050
                    self.assertLessEqual(float(partial.frame_times[-1]), prefix_end)
                    self.assertLessEqual(float(partial.beat_times[-1]), prefix_end)
                    if priority_ms < 150_000:
                        self.assertGreater(float(final.frame_times[-1]), float(partial.frame_times[-1]))
                    else:
                        self.assertGreaterEqual(float(final.frame_times[-1]), float(partial.frame_times[-1]))

    def test_pre_eof_partial_is_never_cached_as_complete(self):
        with tempfile.TemporaryDirectory(prefix="dg_partial_short_") as temporary:
            root = Path(temporary)
            path = root / "short.wav"
            sf.write(path, self.audio[:20 * 22050], 22050, subtype="PCM_16")
            cancel = threading.Event()
            partials = []

            def deliver(result):
                partials.append(result)
                cancel.set()

            analyzer = AudioFeatureAnalyzer(cache_dir=root / "cache")
            with self.assertRaises(AudioAnalysisCancelled):
                analyzer.analyze(
                    path, priority_position_ms=0, result_callback=deliver,
                    cancel_event=cancel,
                )
            self.assertEqual(len(partials), 1)
            # 20秒でpriority range全尺を覆ってもEOF未到達なら、このcheckpointは部分のまま。
            self.assertFalse(partials[0].complete)

            resumed = []
            final = AudioFeatureAnalyzer(cache_dir=root / "cache").analyze(
                path, priority_position_ms=0, result_callback=resumed.append,
            )
            self.assertTrue(final.complete)
            self.assertFalse(final.from_cache)
            self.assertTrue(resumed)
            self.assertTrue(resumed[0].from_cache)
            self.assertFalse(resumed[0].complete)

    def test_resumed_partial_ranges_never_exceed_prefix_features(self):
        with tempfile.TemporaryDirectory(prefix="dg_partial_ranges_") as temporary:
            root = Path(temporary)
            path = root / "medley.wav"
            sf.write(path, self.audio, 22050, subtype="PCM_16")
            cache_dir = root / "cache"
            cancel = threading.Event()
            first_partials = []

            def deliver_first(result):
                first_partials.append(result)
                cancel.set()

            with self.assertRaises(AudioAnalysisCancelled):
                AudioFeatureAnalyzer(cache_dir=cache_dir).analyze(
                    path, priority_position_ms=150_000, result_callback=deliver_first,
                    cancel_event=cancel,
                )
            self.assertEqual(len(first_partials), 1)
            self.assertFalse(first_partials[0].complete)

            cancel = threading.Event()
            resumed = []

            def deliver_resumed(result):
                resumed.append(result)
                if len(resumed) == 2:
                    cancel.set()

            with self.assertRaises(AudioAnalysisCancelled):
                AudioFeatureAnalyzer(cache_dir=cache_dir).analyze(
                    path, priority_position_ms=0, result_callback=deliver_resumed,
                    cancel_event=cancel,
                )
            self.assertEqual(len(resumed), 2)

            cancel = threading.Event()
            cached = []

            def deliver_cached(result):
                cached.append(result)
                cancel.set()

            with self.assertRaises(AudioAnalysisCancelled):
                AudioFeatureAnalyzer(cache_dir=cache_dir).analyze(
                    path, priority_position_ms=0, result_callback=deliver_cached,
                    cancel_event=cancel,
                )
            self.assertEqual(len(cached), 1)
            partial = cached[0]
            feature_end = float(partial.frame_times[-1] + 0.01)
            self.assertTrue(all(end <= feature_end + 0.02
                                for _, end in partial.analyzed_ranges))
            self.assertFalse(any(start >= 130.0
                                 for start, _ in partial.analyzed_ranges))
            self.assertTrue(any(abs(start) < 0.01 and abs(end - 120.0) < 0.01
                                for start, end in partial.analyzed_ranges))


if __name__ == "__main__":
    unittest.main()
