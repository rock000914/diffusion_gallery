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
    AudioAnalysisResult,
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


def local_tempo_medley_track() -> tuple[np.ndarray, list[float]]:
    duration = 180.0
    count = int(duration * SAMPLE_RATE)
    time = np.arange(count, dtype=np.float64) / SAMPLE_RATE
    audio = 0.008 * np.sin(2.0 * math.pi * 220.0 * time)
    kicks: list[float] = []
    for start, bpm, phase in (
        (0.0, 120.0, 0.0),
        (60.0, 136.0, 0.19),
        (120.0, 143.55, 0.07),
    ):
        for at in np.arange(start + phase, start + 60.0, 60.0 / bpm):
            add_kick(audio, float(at), amplitude=0.42)
            kicks.append(float(at))
    return audio.astype(np.float32), kicks


def phase_reset_track() -> tuple[np.ndarray, list[float]]:
    duration = 130.0
    count = int(duration * SAMPLE_RATE)
    time = np.arange(count, dtype=np.float64) / SAMPLE_RATE
    audio = 0.008 * np.sin(2.0 * math.pi * 220.0 * time)
    kicks: list[float] = []
    for start, phase in ((0.0, 0.0), (60.0, 0.19)):
        for at in np.arange(start + phase, start + 60.0, 0.5):
            add_kick(audio, float(at), amplitude=0.42)
            kicks.append(float(at))
    return audio.astype(np.float32), kicks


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

    def test_tempo_does_not_collapse_to_half_or_double_time(self):
        for bpm in (60.0, 80.0, 128.0, 143.55, 150.0):
            with self.subTest(bpm=bpm):
                path = self.write_audio(f"tempo-{bpm:g}.wav", beat_track(duration=6.0, bpm=bpm))
                result = self.analyzer().analyze(path)
                self.assertAlmostEqual(result.bpm, bpm, delta=max(2.0, bpm * 0.025))

    def test_leading_and_trailing_beats_are_preserved(self):
        bpm = 143.55
        path = self.write_audio("boundary-beats.wav", beat_track(duration=6.0, bpm=bpm))
        result = self.analyzer().analyze(path)
        expected = np.arange(0.0, 6.0, 60.0 / bpm)
        self.assertLess(float(result.beat_times[0]), 0.050)
        self.assertLess(float(np.min(np.abs(expected - result.beat_times[-1]))), 0.050)
        self.assertLess(float(result.beat_times[-1]), float(expected[-1]) + 0.050)

    def test_local_tempo_and_phase_map_survive_medley_boundaries(self):
        audio, kicks = local_tempo_medley_track()
        path = self.write_audio("local-medley.wav", audio)
        progress: list[ProgressUpdate] = []
        result = self.analyzer().analyze(
            path, progress_callback=progress.append, priority_position_ms=145_000,
        )
        for position, expected_bpm in ((30.0, 120.0), (90.0, 136.0), (150.0, 143.55)):
            with self.subTest(position=position):
                snapshot = result.snapshot(position * 1000.0)
                self.assertAlmostEqual(snapshot.bpm, expected_bpm, delta=2.5)
                true_beats = np.asarray([at for at in kicks if at >= position])
                observed = result.beat_times[result.beat_times >= position][:8]
                for beat_time in observed:
                    self.assertLess(float(np.min(np.abs(true_beats - beat_time))), 0.050)
        self.assertGreaterEqual(len(result.tempo_regions), 3)
        local_updates = [update.message for update in progress if update.stage == "local_beats"]
        self.assertTrue(local_updates)
        self.assertIn("priority 145s", local_updates[0])
        cached = self.analyzer().analyze(path)
        self.assertTrue(cached.from_cache)
        np.testing.assert_array_equal(result.beat_times, cached.beat_times)
        np.testing.assert_array_equal(result.beat_numbers, cached.beat_numbers)
        np.testing.assert_array_equal(result.beat_bpms, cached.beat_bpms)
        alternate = AudioFeatureAnalyzer(self.cache_dir, use_cache=False).analyze(
            path, priority_position_ms=35_000)
        np.testing.assert_array_equal(result.beat_times, alternate.beat_times)
        np.testing.assert_array_equal(result.beat_numbers, alternate.beat_numbers)
        np.testing.assert_array_equal(result.beat_bpms, alternate.beat_bpms)

    def test_same_bpm_phase_reset_reanchors_without_tempo_change(self):
        audio, kicks = phase_reset_track()
        path = self.write_audio("phase-reset.wav", audio)
        result = self.analyzer().analyze(path, priority_position_ms=90_000)
        self.assertAlmostEqual(result.bpm, 120.0, delta=2.0)
        self.assertTrue(np.all(np.diff(result.beat_times) > 0.0))
        true_beats = np.asarray([at for at in kicks if at >= 65.0])
        observed = result.beat_times[
            (result.beat_times >= 65.0) & (result.beat_times < 90.0)]
        self.assertGreaterEqual(observed.size, 40)
        for beat_time in observed:
            self.assertLess(float(np.min(np.abs(true_beats - beat_time))), 0.050)
        self.assertAlmostEqual(result.snapshot(75_000).bpm, 120.0, delta=2.0)
        self.assertLess(float(result.beat_times[-1]), float(max(kicks)) + 0.55)

    def test_dynamic_tracker_rejects_beat_count_above_sanity_limit(self):
        count = 200
        pulse = np.zeros(count, dtype=np.float32)
        pulse[::8] = 1.0
        bpm_curve = np.full(count, 120.0, dtype=np.float64)
        frames = self.analyzer()._dynamic_beat_frames(
            pulse, 0.023, bpm_curve, None, lambda: None, maximum_beats=4,
        )
        self.assertEqual(frames.size, 0)

    def test_anchor_switch_from_fast_to_slow_tempo_is_strictly_monotonic(self):
        duration = 60.0
        count = int(duration * SAMPLE_RATE)
        time = np.arange(count, dtype=np.float64) / SAMPLE_RATE
        audio = 0.008 * np.sin(2.0 * math.pi * 220.0 * time)
        for start, bpm in ((0.0, 200.0), (30.0, 60.0)):
            for at in np.arange(start, start + 30.0, 60.0 / bpm):
                add_kick(audio, float(at), amplitude=0.42)
        path = self.write_audio("tempo-drop.wav", audio.astype(np.float32))
        result = self.analyzer().analyze(path, priority_position_ms=30_000)
        self.assertTrue(np.all(np.diff(result.beat_times) > 0.0))
        self.assertGreaterEqual(result.beat_times.size, 80)

    def test_priority_changes_order_but_not_analysis_result(self):
        audio, _ = local_tempo_medley_track()
        path = self.write_audio("priority-independent.wav", audio)
        baseline = AudioFeatureAnalyzer(self.cache_dir, use_cache=False).analyze(path)
        for priority in (30_000, 90_000, 150_000):
            with self.subTest(priority_ms=priority):
                actual = AudioFeatureAnalyzer(self.cache_dir, use_cache=False).analyze(
                    path, priority_position_ms=priority,
                )
                for name in (
                    "frame_times", "rms", "sub_bass", "bass", "mid", "high", "spectrum",
                    "onset", "beat", "beat_index", "bar_index", "beat_phase", "bar_phase",
                    "section_ids", "section_strength", "drop_intensity", "beat_times",
                    "beat_numbers", "beat_bpms",
                ):
                    np.testing.assert_array_equal(getattr(actual, name), getattr(baseline, name))
                self.assertEqual(actual.tempo_regions, baseline.tempo_regions)
                self.assertEqual(actual.events, baseline.events)
                self.assertEqual(actual.analyzed_ranges, baseline.analyzed_ranges)
                for actual_anchor, baseline_anchor in zip(actual.local_anchors, baseline.local_anchors):
                    np.testing.assert_array_equal(actual_anchor, baseline_anchor)

    def test_phase_only_resets_do_not_drop_beats(self):
        duration = 60.0
        count = int(duration * SAMPLE_RATE)
        time = np.arange(count, dtype=np.float64) / SAMPLE_RATE
        for shift in (0.070, 0.100, 0.140, 0.180, 0.220):
            with self.subTest(shift_ms=round(shift * 1000)):
                audio = 0.008 * np.sin(2.0 * math.pi * 220.0 * time)
                kicks = np.concatenate((
                    np.arange(0.0, 30.0, 0.5),
                    np.arange(30.0 + shift, duration, 0.5),
                ))
                for at in kicks:
                    add_kick(audio, float(at), amplitude=0.42)
                path = self.write_audio(f"phase-{shift:.3f}.wav", audio.astype(np.float32))
                result = self.analyzer().analyze(path)
                observed = result.beat_times[(result.beat_times >= 30.0) & (result.beat_times < 60.0)]
                self.assertGreaterEqual(observed.size, 55)
                self.assertTrue(np.all(np.diff(result.beat_times) > 0.0))

    def test_snapshot_bpm_switches_at_tempo_boundaries(self):
        frame_times = np.linspace(0.0, 130.0, 651, dtype=np.float64)
        vector = lambda value: np.full(frame_times.shape, value, dtype=np.float32)
        beat_times = np.concatenate((
            np.arange(0.0, 60.0, 1.0),
            np.arange(60.0, 120.0, 0.5),
            np.arange(120.0, 130.0, 60.0 / 143.55),
        ))
        beat_bpms = np.concatenate((
            np.full(60, 60.0), np.full(120, 120.0),
            np.full(beat_times.size - 180, 143.55),
        ))
        result = AudioAnalysisResult(
            duration_ms=130_000, sample_rate=SAMPLE_RATE, frame_times=frame_times,
            rms=vector(0), sub_bass=vector(0), bass=vector(0), mid=vector(0),
            high=vector(0), spectrum=np.zeros((frame_times.size, 24), dtype=np.float32),
            onset=vector(0), beat=vector(0), beat_index=vector(0), bar_index=vector(0),
            beat_phase=vector(0), bar_phase=vector(0), section_ids=vector(0),
            section_strength=vector(0), drop_intensity=vector(0), bpm=60.0,
            beat_origin_seconds=0.0, beats_per_bar=4, bar_offset=0,
            beat_times=beat_times, beat_numbers=np.arange(beat_times.size),
            beat_bpms=beat_bpms, events=(),
        )
        for position, expected in ((59_999, 60.0), (60_000, 120.0),
                                   (119_999, 120.0), (120_000, 143.55)):
            with self.subTest(position_ms=position):
                self.assertAlmostEqual(result.snapshot(position).bpm, expected, delta=0.01)

    def test_priority_partial_result_is_cached_and_resumed(self):
        audio, _ = local_tempo_medley_track()
        path = self.write_audio("partial-medley.wav", audio)
        cancel_event = threading.Event()
        partials: list[AudioAnalysisResult] = []

        def stop_after_partial(result: AudioAnalysisResult) -> None:
            partials.append(result)
            cancel_event.set()

        with self.assertRaises(AudioAnalysisCancelled):
            self.analyzer().analyze(
                path, priority_position_ms=145_000,
                result_callback=stop_after_partial, cancel_event=cancel_event,
            )
        self.assertEqual(len(partials), 1)
        partial = partials[0]
        self.assertFalse(partial.complete)
        self.assertTrue(any(start <= 130.0 and end >= 180.0
                            for start, end in partial.analyzed_ranges))
        self.assertIsNotNone(partial.local_anchors)
        self.assertTrue(np.all(partial.local_anchors[3][partial.local_anchors[0] >= 130.0]))

        resumed: list[AudioAnalysisResult] = []
        result = self.analyzer().analyze(
            path, priority_position_ms=35_000, result_callback=resumed.append,
        )
        self.assertTrue(result.complete)
        self.assertEqual(result.analyzed_ranges, ((0.0, 180.0),))
        self.assertTrue(resumed)
        self.assertTrue(resumed[0].from_cache)
        self.assertFalse(resumed[0].complete)
        self.assertTrue(all(result.local_anchors[3]))

    def test_dense_onset_subdivision_overrides_slow_low_frequency_modulation(self):
        frame_dt = 0.023
        count = 5000
        onset = np.zeros(count, dtype=np.float32)
        low_flux = np.zeros(count, dtype=np.float32)
        for at in np.arange(0.0, count * frame_dt, 0.207):
            onset[int(round(at / frame_dt))] = 1.0
        for at in np.arange(0.0, count * frame_dt, 0.759):
            low_flux[int(round(at / frame_dt))] = 1.0
        bpm, _, _, _ = self.analyzer()._estimate_tempo(
            onset, low_flux, frame_dt, None, lambda: None
        )
        self.assertAlmostEqual(bpm, 144.92753623188406, delta=1.0)

    def test_offbeat_hats_do_not_double_the_kick_tempo(self):
        audio = beat_track(duration=8.0, bpm=80.0)
        for at in np.arange(0.375, 8.0, 0.75):
            start = int(round(at * SAMPLE_RATE))
            length = min(int(0.018 * SAMPLE_RATE), audio.size - start)
            click_time = np.arange(length) / SAMPLE_RATE
            audio[start:start + length] += (
                0.06 * np.exp(-click_time / 0.004)
                * np.random.default_rng(int(at * 1000)).standard_normal(length)
            )
        path = self.write_audio("offbeat-hats.wav", audio.astype(np.float32))
        result = self.analyzer().analyze(path)
        self.assertAlmostEqual(result.bpm, 80.0, delta=2.0)

    def test_spectrum_uses_measured_frequency_bins(self):
        duration = 3.0
        count = int(duration * SAMPLE_RATE)
        time = np.arange(count, dtype=np.float64) / SAMPLE_RATE
        audio = np.zeros(count, dtype=np.float32)
        audio[:SAMPLE_RATE] = 0.35 * np.sin(2.0 * math.pi * 55.0 * time[:SAMPLE_RATE])
        audio[SAMPLE_RATE:2 * SAMPLE_RATE] = 0.35 * np.sin(
            2.0 * math.pi * 1000.0 * time[SAMPLE_RATE:2 * SAMPLE_RATE])
        audio[2 * SAMPLE_RATE:] = 0.35 * np.sin(
            2.0 * math.pi * 6000.0 * time[2 * SAMPLE_RATE:])
        path = self.write_audio("spectrum.wav", audio)
        result = self.analyzer().analyze(path)
        self.assertEqual(result.spectrum.shape, (result.frame_times.size, 24))
        low = result.snapshot(500)
        middle = result.snapshot(1500)
        high = result.snapshot(2500)
        self.assertLess(int(np.argmax(low.spectrum)), int(np.argmax(middle.spectrum)))
        self.assertLess(int(np.argmax(middle.spectrum)), int(np.argmax(high.spectrum)))
        self.assertTrue(all(0.0 <= value <= 1.0 for value in high.spectrum))
        self.assertGreater(max(high.spectrum), 0.8)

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
        # [v2.43.46] V31 #7: an mtime touch alone (Google Drive sync) must
        # NOT invalidate the cache; only content changes do.
        third = self.analyzer().analyze(path)
        self.assertTrue(third.from_cache)
        self.write_audio("cached.wav", beat_track(duration=5.0))
        fourth = self.analyzer().analyze(path)
        self.assertFalse(fourth.from_cache)

    def test_corrupt_cache_is_reanalyzed(self):
        path = self.write_audio("corrupt-cache.wav", beat_track(duration=2.0))
        first = self.analyzer().analyze(path)
        self.assertFalse(first.from_cache)
        cache_path = next(self.cache_dir.glob("hmv-audio-*.npz"))
        cache_path.write_bytes(b"not a zip archive")
        recovered = self.analyzer().analyze(path)
        self.assertFalse(recovered.from_cache)
        self.assertEqual(recovered.events, first.events)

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
