from __future__ import annotations

import math
import os
import tempfile
import threading
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from hmv.audio import (
    ANALYZER_VERSION,
    AudioAnalysisCancelled,
    AudioAnalysisEngine,
    AudioAnalysisError,
    AudioFeatureAnalyzer,
)
from hmv.contracts import AudioSnapshot, HmvSection, MusicEventKind, ProgressUpdate


SAMPLE_RATE = 22050


def add_kick(
    audio: np.ndarray,
    at: float,
    amplitude: float = 0.5,
    frequency: float = 55.0,
    decay: float = 0.075,
) -> None:
    start = int(round(at * SAMPLE_RATE))
    length = min(int(0.30 * SAMPLE_RATE), audio.size - start)
    if length <= 0:
        return
    time = np.arange(length, dtype=np.float64) / SAMPLE_RATE
    envelope = np.exp(-time / decay) * (1.0 - np.exp(-time / 0.0015))
    phase = 2.0 * math.pi * (frequency * time - 0.5 * 18.0 * time * time / 0.30)
    audio[start:start + length] += amplitude * envelope * np.sin(phase)


def beat_track(duration: float = 6.0, bpm: float = 120.0) -> np.ndarray:
    count = int(duration * SAMPLE_RATE)
    time = np.arange(count, dtype=np.float64) / SAMPLE_RATE
    audio = 0.008 * np.sin(2.0 * math.pi * 220.0 * time)
    rng = np.random.default_rng(120)
    period = 60.0 / bpm
    for index, at in enumerate(np.arange(0.0, duration, period)):
        add_kick(audio, float(at), amplitude=0.46 if index % 4 == 0 else 0.38)
        start = int(at * SAMPLE_RATE)
        length = min(int(0.018 * SAMPLE_RATE), count - start)
        click_time = np.arange(length) / SAMPLE_RATE
        audio[start:start + length] += (
            0.035 * np.exp(-click_time / 0.004) * rng.standard_normal(length)
        )
    return audio.astype(np.float32)


def build_up_drop_track() -> np.ndarray:
    duration = 12.0
    count = int(duration * SAMPLE_RATE)
    time = np.arange(count, dtype=np.float64) / SAMPLE_RATE
    rng = np.random.default_rng(8128)
    audio = 0.012 * np.sin(2.0 * math.pi * 110.0 * time)
    audio += 0.004 * np.sin(2.0 * math.pi * 440.0 * time)
    for at in np.arange(0.0, duration, 0.5):
        amplitude = 0.07 if at < 4.0 or at >= 10.0 else 0.11
        if 8.0 <= at < 10.0:
            amplitude = 0.58
        add_kick(audio, float(at), amplitude=amplitude, frequency=52.0, decay=0.09)
    for at in np.arange(4.0, 8.0, 0.25):
        ramp = (at - 4.0) / 4.0
        add_kick(audio, float(at), amplitude=0.035 + 0.11 * ramp, frequency=72.0, decay=0.045)
    riser_start = int(5.5 * SAMPLE_RATE)
    riser_end = int(8.0 * SAMPLE_RATE)
    riser_time = np.arange(riser_end - riser_start) / SAMPLE_RATE
    riser_envelope = np.linspace(0.0, 1.0, riser_time.size) ** 1.5
    audio[riser_start:riser_end] += (
        0.075 * riser_envelope * rng.standard_normal(riser_time.size)
    )
    add_kick(audio, 8.0, amplitude=0.90, frequency=46.0, decay=0.20)
    crash_start = int(8.0 * SAMPLE_RATE)
    crash_length = int(1.0 * SAMPLE_RATE)
    crash_time = np.arange(crash_length) / SAMPLE_RATE
    audio[crash_start:crash_start + crash_length] += (
        0.16 * np.exp(-crash_time / 0.35) * rng.standard_normal(crash_length)
    )
    audio[int(10.0 * SAMPLE_RATE):] = (
        0.009 * np.sin(2.0 * math.pi * 110.0 * time[int(10.0 * SAMPLE_RATE):])
    )
    return audio.astype(np.float32)


class HmvAudioTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="hmv-audio-test-")
        self.root = Path(self.temporary.name)
        self.cache_dir = self.root / "cache"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def write_audio(self, name: str, audio: np.ndarray) -> Path:
        path = self.root / name
        sf.write(path, audio, SAMPLE_RATE, subtype="FLOAT")
        return path

    def analyzer(self) -> AudioFeatureAnalyzer:
        return AudioFeatureAnalyzer(self.cache_dir)

    def test_known_bpm_beats_downbeats_and_low_frequency_kicks(self):
        path = self.write_audio("beats.wav", beat_track())
        result = self.analyzer().analyze(path)
        self.assertAlmostEqual(result.bpm, 120.0, delta=2.0)
        beats = [event for event in result.events if event.kind is MusicEventKind.BEAT]
        downbeats = [event for event in result.events if event.kind is MusicEventKind.DOWNBEAT]
        kicks = [event for event in result.events if event.kind is MusicEventKind.KICK]
        self.assertGreaterEqual(len(beats), 10)
        self.assertGreaterEqual(len(downbeats), 2)
        self.assertGreaterEqual(len(kicks), 8)
        for event in beats[:4]:
            expected = (event.beat_index * 500) % 6000
            self.assertLess(abs(event.position_ms - expected), 70)
        kick_snapshot = result.snapshot(60, timestamp_monotonic=1.0)
        tail_snapshot = result.snapshot(250, timestamp_monotonic=1.0)
        self.assertGreater(kick_snapshot.sub_bass + kick_snapshot.bass,
                           tail_snapshot.sub_bass + tail_snapshot.bass + 0.15)
        self.assertGreater(float(np.max(result.high)), 0.0)
        self.assertTrue(all(0.0 <= value <= 1.0 for value in (
            kick_snapshot.rms, kick_snapshot.sub_bass, kick_snapshot.bass,
            kick_snapshot.mid, kick_snapshot.high, kick_snapshot.onset, kick_snapshot.beat,
        )))

    def test_build_up_pre_drop_drop_and_breakdown_are_combined(self):
        path = self.write_audio("build-drop.wav", build_up_drop_track())
        result = self.analyzer().analyze(path)
        observed = {result.snapshot(position).section for position in (5000, 7500, 8200, 10500)}
        self.assertTrue({HmvSection.BUILD_UP, HmvSection.PRE_DROP,
                         HmvSection.DROP, HmvSection.BREAKDOWN}.issubset(observed))
        drops = [event for event in result.events if event.kind is MusicEventKind.DROP]
        self.assertEqual(len(drops), 1)
        self.assertLess(abs(drops[0].position_ms - 8000), 180)
        self.assertGreater(result.snapshot(8200).drop_intensity, 0.4)
        self.assertGreater(result.snapshot(7500).section_strength, 0.0)

    def test_single_volume_peak_does_not_create_a_drop(self):
        audio = beat_track(duration=8.0)
        add_kick(audio, 5.13, amplitude=0.95, frequency=46.0, decay=0.12)
        path = self.write_audio("single-peak.wav", audio)
        result = self.analyzer().analyze(path)
        self.assertFalse(any(event.kind is MusicEventKind.DROP for event in result.events))
        self.assertFalse(any(section is HmvSection.DROP for section in result.sections))

    def test_snapshot_interpolation_and_seek_are_position_based(self):
        path = self.write_audio("seek.wav", beat_track())
        result = self.analyzer().analyze(path)
        first = result.snapshot(1250, timestamp_monotonic=10.0)
        second = result.snapshot(1260, timestamp_monotonic=10.0)
        self.assertLess(abs(first.rms - second.rms), 0.08)
        self.assertLess(abs(first.sub_bass - second.sub_bass), 0.08)
        result.snapshot(100, timestamp_monotonic=10.0)
        sought = result.snapshot(3700, timestamp_monotonic=10.0)
        direct = result.snapshot(3700, timestamp_monotonic=10.0)
        self.assertEqual(sought, direct)
        self.assertEqual(sought.position_ms, 3700)
        self.assertEqual(result.snapshot(-50).position_ms, 0)
        self.assertEqual(result.snapshot(result.duration_ms + 500).position_ms,
                         result.duration_ms)

    def test_events_are_deterministic_half_open_and_deduplicated(self):
        path = self.write_audio("events.wav", build_up_drop_track())
        result = self.analyzer().analyze(path)
        first = result.events_between(0, 8000)
        second = result.events_between(8000, result.duration_ms)
        self.assertEqual(first + second, result.events)
        self.assertEqual(result.events_between(1000, 7000),
                         result.events_between(1000, 7000))
        keys = [(event.kind, event.position_ms) for event in result.events]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(sum(event.kind is MusicEventKind.DROP for event in result.events), 1)
        self.assertEqual(result.events_between(5000, 5000), ())

    def test_pause_and_playback_speed_do_not_warp_media_features(self):
        path = self.write_audio("speed.wav", beat_track())
        result = self.analyzer().analyze(path)
        paused = result.snapshot(1500, playing=False, speed=1.0, timestamp_monotonic=4.0)
        paused_fast = result.snapshot(1500, playing=False, speed=2.0, timestamp_monotonic=5.0)
        playing_fast = result.snapshot(1500, playing=True, speed=2.0, timestamp_monotonic=6.0)
        for field in ("rms", "sub_bass", "bass", "mid", "high", "onset", "beat",
                      "bpm", "beat_index", "bar_index", "beat_phase", "bar_phase", "section"):
            self.assertEqual(getattr(paused, field), getattr(paused_fast, field))
            self.assertEqual(getattr(paused, field), getattr(playing_fast, field))
        self.assertEqual(paused_fast.speed, 2.0)
        self.assertTrue(playing_fast.playing)
        self.assertEqual(playing_fast.timestamp_monotonic, 6.0)

    def test_disk_cache_reuse_and_metadata_invalidation(self):
        path = self.write_audio("cached.wav", beat_track(duration=4.0))
        progress: list[ProgressUpdate] = []
        first = self.analyzer().analyze(path, progress_callback=progress.append)
        self.assertFalse(first.from_cache)
        feature_updates = [update for update in progress if update.stage == "features"]
        self.assertTrue(any(0 < update.completed < update.total for update in feature_updates))
        self.assertEqual(progress[-1].stage, "done")
        self.assertEqual(progress[-1].fraction, 1.0)
        self.assertTrue(any(self.cache_dir.glob(f"hmv-audio-*.npz")))

        second = self.analyzer().analyze(path)
        self.assertTrue(second.from_cache)
        self.assertEqual(first.events, second.events)
        self.assertEqual(first.snapshot(1234, timestamp_monotonic=1.0),
                         second.snapshot(1234, timestamp_monotonic=1.0))
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
        third = self.analyzer().analyze(path)
        self.assertFalse(third.from_cache)

    def test_cancellation_event_and_engine_cancel(self):
        path = self.write_audio("cancel.wav", beat_track(duration=8.0))
        cancel_event = threading.Event()

        def cancel_from_progress(update: ProgressUpdate) -> None:
            if update.stage == "features" and update.completed > 0:
                cancel_event.set()

        with self.assertRaises(AudioAnalysisCancelled):
            self.analyzer().analyze(path, progress_callback=cancel_from_progress,
                                    cancel_event=cancel_event)
        analyzer = self.analyzer()

        def cancel_analyzer(update: ProgressUpdate) -> None:
            if update.stage == "features" and update.completed > 0:
                analyzer.cancel()

        with self.assertRaises(AudioAnalysisCancelled):
            analyzer.analyze(path, progress_callback=cancel_analyzer)

    def test_explicit_errors_for_missing_invalid_and_empty_files(self):
        analyzer = self.analyzer()
        with self.assertRaises(AudioAnalysisError):
            analyzer.analyze(self.root / "missing.wav")
        invalid = self.root / "invalid.wav"
        invalid.write_bytes(b"this is not audio")
        with self.assertRaises(AudioAnalysisError):
            analyzer.analyze(invalid)
        empty = self.write_audio("empty.wav", np.empty(0, dtype=np.float32))
        with self.assertRaises(AudioAnalysisError):
            analyzer.analyze(empty)
        with self.assertRaises(AudioAnalysisError):
            analyzer.snapshot(0)

    def test_public_engine_alias_and_analyzer_version(self):
        self.assertIs(AudioAnalysisEngine, AudioFeatureAnalyzer)
        analyzer = AudioAnalysisEngine(self.cache_dir)
        path = self.write_audio("alias.wav", beat_track(duration=2.0))
        result = analyzer.analyze_file(path)
        self.assertIsInstance(result.snapshot(), AudioSnapshot)
        self.assertEqual(analyzer.snapshot_at(250, True, 1.5, 3.0),
                         result.snapshot(250, True, 1.5, 3.0))
        self.assertEqual(analyzer.events(), result.events)
        self.assertEqual(analyzer.events(0, 500), result.events_between(0, 500))
        self.assertEqual(analyzer.version, ANALYZER_VERSION)


if __name__ == "__main__":
    unittest.main()
