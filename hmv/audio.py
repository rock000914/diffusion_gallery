"""Qt-free, deterministic audio analysis for HMV playback visualisation.

The analyser reads native-rate audio in bounded blocks and stores only one feature
vector per STFT hop.  ``position_ms`` is always a media position (the value
reported by QMediaPlayer), so seeking, pause and playback rate need no special
clock arithmetic in the core.
"""
from __future__ import annotations

import hashlib
import json
from bisect import bisect_left
import math
import os
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy.ndimage import median_filter, uniform_filter1d
from scipy.signal import find_peaks

from .contracts import AudioSnapshot, HmvSection, MusicEvent, MusicEventKind, ProgressUpdate


ANALYZER_VERSION = "hmv-audio-1"
_CACHE_FORMAT = 1
_SECTIONS = (
    HmvSection.NORMAL,
    HmvSection.BUILD_UP,
    HmvSection.PRE_DROP,
    HmvSection.DROP,
    HmvSection.BREAKDOWN,
)
_SECTION_IDS = {section: index for index, section in enumerate(_SECTIONS)}
_EVENT_ORDER = {kind: index for index, kind in enumerate(MusicEventKind)}
_ProgressCallback = Callable[[ProgressUpdate], None]
_CancelToken = threading.Event | Callable[[], bool]


class AudioAnalysisError(RuntimeError):
    """An audio file could not be opened, decoded or analysed."""


class AudioAnalysisCancelled(AudioAnalysisError):
    """Analysis was cancelled through ``cancel()`` or a cancellation event."""


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _attack_release(
    values: np.ndarray,
    frame_dt: float,
    attack_seconds: float,
    release_seconds: float,
) -> np.ndarray:
    """One-pole smoothing with separate attack and release coefficients."""
    if values.size == 0:
        return np.empty(0, dtype=np.float32)
    attack = -math.expm1(-frame_dt / max(attack_seconds, 1e-6))
    release = -math.expm1(-frame_dt / max(release_seconds, 1e-6))
    result = np.empty(values.size, dtype=np.float32)
    state = float(values[0])
    result[0] = state
    for index in range(1, values.size):
        coefficient = attack if values[index] > state else release
        state += coefficient * (float(values[index]) - state)
        result[index] = state
    return result


def _shift(values: np.ndarray, frames: int) -> np.ndarray:
    if frames <= 0:
        return values.copy()
    result = np.empty_like(values)
    result[:frames] = values[0]
    result[frames:] = values[:-frames]
    return result


def _rolling(values: np.ndarray, frame_rate: float, seconds: float) -> np.ndarray:
    size = max(3, int(round(seconds * frame_rate)) | 1)
    return uniform_filter1d(values, size=size, mode="nearest")


def _db_features(db_values: np.ndarray) -> np.ndarray:
    """Map dBFS to [0, 1], suppressing a noise floor without erasing sustain."""
    if db_values.size == 0:
        return np.empty(0, dtype=np.float32)
    floor = float(np.percentile(db_values, 10.0)) + 3.0
    floor = max(-60.0, min(-36.0, floor))
    return np.clip((db_values - floor) / (-6.0 - floor), 0.0, 1.0).astype(np.float32)


def _onset_features(flux: np.ndarray) -> np.ndarray:
    if flux.size == 0:
        return np.empty(0, dtype=np.float32)
    # A wide median estimates the noise/continuous floor without deleting
    # legitimate multi-window kick attacks (a 5-window median did exactly that).
    baseline = median_filter(flux, size=31, mode="reflect")
    cleaned = np.maximum(flux - 1.25 * baseline, 0.0)
    scale = float(np.percentile(cleaned, 99.0))
    if scale < 1e-5:
        return np.zeros(flux.size, dtype=np.float32)
    cleaned = np.clip(cleaned / scale, 0.0, 1.0)
    cleaned[cleaned < 0.035] = 0.0
    return cleaned.astype(np.float32)


def _readonly(array: np.ndarray) -> np.ndarray:
    array.setflags(write=False)
    return array


@dataclass(frozen=True, slots=True)
class AudioAnalysisResult:
    """Time-aligned features and deterministic events for one audio file."""

    duration_ms: int
    sample_rate: int
    frame_times: np.ndarray
    rms: np.ndarray
    sub_bass: np.ndarray
    bass: np.ndarray
    mid: np.ndarray
    high: np.ndarray
    onset: np.ndarray
    beat: np.ndarray
    beat_index: np.ndarray
    bar_index: np.ndarray
    beat_phase: np.ndarray
    bar_phase: np.ndarray
    section_ids: np.ndarray
    section_strength: np.ndarray
    drop_intensity: np.ndarray
    bpm: float
    beat_origin_seconds: float
    beats_per_bar: int
    bar_offset: int
    beat_times: np.ndarray
    events: tuple[MusicEvent, ...]
    from_cache: bool = False

    def __post_init__(self) -> None:
        for name in (
            "frame_times", "rms", "sub_bass", "bass", "mid", "high", "onset",
            "beat", "beat_index", "bar_index", "beat_phase", "bar_phase",
            "section_ids", "section_strength", "drop_intensity", "beat_times",
        ):
            _readonly(getattr(self, name))
        object.__setattr__(self, "events", tuple(self.events))

    @property
    def times(self) -> np.ndarray:
        """Frame-centre times in seconds."""
        return self.frame_times

    @property
    def sections(self) -> tuple[HmvSection, ...]:
        return tuple(_SECTIONS[int(index)] for index in self.section_ids)

    def snapshot(
        self,
        position_ms: float = 0.0,
        playing: bool = False,
        speed: float = 1.0,
        timestamp_monotonic: float | None = None,
    ) -> AudioSnapshot:
        """Interpolate features at an authoritative media position.

        QMediaPlayer's position already advances according to playback speed and
        stops while paused.  Consequently ``speed`` is metadata here, not a time
        warp.  A seek is simply a call with a different ``position_ms``.
        """
        duration = self.duration_ms
        position = int(round(max(0.0, min(float(duration), float(position_ms)))))
        seconds = position / 1000.0
        times = self.frame_times

        def interpolate(name: str) -> float:
            values = getattr(self, name)
            if values.size == 0:
                return 0.0
            if times.size == 1:
                return float(values[0])
            return float(np.interp(seconds, times, values))

        if self.bpm > 0.0:
            period = 60.0 / self.bpm
            beat_coordinate = (seconds - self.beat_origin_seconds) / period
            beat_number = math.floor(beat_coordinate)
            beat_phase = beat_coordinate - beat_number
            bar_beat = beat_number - self.bar_offset
            bar_index = math.floor(bar_beat / self.beats_per_bar)
            bar_phase = (bar_beat / self.beats_per_bar) % 1.0
            displayed_beat = max(-1, beat_number)
            displayed_bar = max(-1, bar_index)
        else:
            beat_phase = 0.0
            bar_phase = 0.0
            displayed_beat = -1
            displayed_bar = -1

        section_index = 0
        if times.size:
            section_index = int(np.searchsorted(times, seconds, side="right") - 1)
            section_index = max(0, min(section_index, times.size - 1))

        return AudioSnapshot(
            position_ms=position,
            duration_ms=duration,
            playing=bool(playing),
            speed=speed,
            rms=interpolate("rms"),
            sub_bass=interpolate("sub_bass"),
            bass=interpolate("bass"),
            mid=interpolate("mid"),
            high=interpolate("high"),
            onset=interpolate("onset"),
            beat=interpolate("beat"),
            bpm=self.bpm,
            beat_index=displayed_beat,
            bar_index=displayed_bar,
            beat_phase=beat_phase,
            bar_phase=bar_phase,
            section=_SECTIONS[int(self.section_ids[section_index])],
            section_strength=interpolate("section_strength"),
            drop_intensity=interpolate("drop_intensity"),
            timestamp_monotonic=time.monotonic() if timestamp_monotonic is None else timestamp_monotonic,
        )

    def events_between(self, start_ms: float, end_ms: float) -> tuple[MusicEvent, ...]:
        """Return events in the half-open interval ``[start_ms, end_ms)``."""
        start = max(0, int(start_ms))
        end = min(self.duration_ms, max(0, int(end_ms)))
        if end <= start:
            return ()
        return tuple(event for event in self.events if start <= event.position_ms < end)

    def get_snapshot(self, position_ms: float = 0.0, **kwargs: Any) -> AudioSnapshot:
        return self.snapshot(position_ms, **kwargs)


class AudioFeatureAnalyzer:
    """Analyse local audio and retain the latest result for playback queries."""

    version = ANALYZER_VERSION

    def __init__(
        self,
        cache_dir: str | os.PathLike[str] | None = None,
        *,
        hop_seconds: float = 0.023,
        window_seconds: float = 0.093,
        block_seconds: float = 0.75,
        beats_per_bar: int = 4,
        use_cache: bool = True,
    ) -> None:
        if not 0.005 <= hop_seconds <= 0.1:
            raise ValueError("hop_seconds must be between 0.005 and 0.1")
        if window_seconds < hop_seconds * 2:
            raise ValueError("window_seconds must be at least twice hop_seconds")
        if block_seconds <= 0:
            raise ValueError("block_seconds must be positive")
        if beats_per_bar < 2:
            raise ValueError("beats_per_bar must be at least 2")
        if cache_dir is None:
            base = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".cache"))
            cache_dir = base / "png_viewer" / "hmv_audio"
        self.cache_dir = Path(cache_dir).expanduser()
        self.hop_seconds = float(hop_seconds)
        self.window_seconds = float(window_seconds)
        self.block_seconds = float(block_seconds)
        self.beats_per_bar = int(beats_per_bar)
        self.use_cache = bool(use_cache)
        self._current: AudioAnalysisResult | None = None
        self._lock = threading.RLock()
        self._cancel_requested = threading.Event()

    @property
    def analysis(self) -> AudioAnalysisResult | None:
        with self._lock:
            return self._current

    @property
    def duration_ms(self) -> int:
        result = self.analysis
        return 0 if result is None else result.duration_ms

    @property
    def bpm(self) -> float:
        result = self.analysis
        return 0.0 if result is None else result.bpm

    def cancel(self) -> None:
        """Request cancellation of the current or next synchronous analysis."""
        self._cancel_requested.set()

    def _check_cancel(self, cancel_event: _CancelToken | None) -> None:
        cancelled = self._cancel_requested.is_set()
        if cancel_event is not None:
            cancelled = cancelled or bool(cancel_event() if callable(cancel_event) else cancel_event.is_set())
        if cancelled:
            raise AudioAnalysisCancelled("audio analysis cancelled")

    @staticmethod
    def _emit(
        callback: _ProgressCallback | None,
        stage: str,
        completed: float,
        total: float,
        message: str = "",
        check_cancel: Callable[[], None] | None = None,
    ) -> None:
        if check_cancel is not None:
            check_cancel()
        if callback is not None:
            callback(ProgressUpdate(stage, completed, total, message))

    def analyze(
        self,
        path: str | os.PathLike[str],
        progress_callback: _ProgressCallback | None = None,
        cancel_event: _CancelToken | None = None,
    ) -> AudioAnalysisResult:
        """Analyse ``path`` synchronously, returning a cacheable feature result."""
        self._cancel_requested.clear()
        if progress_callback is not None and not callable(progress_callback):
            raise TypeError("progress_callback must be callable")
        check_cancel = lambda: self._check_cancel(cancel_event)
        try:
            return self._analyze(path, progress_callback, check_cancel)
        except AudioAnalysisError:
            raise
        except (OSError, sf.LibsndfileError, ValueError) as exc:
            raise AudioAnalysisError(f"could not analyse audio {str(path)!r}: {exc}") from exc

    def analyze_file(self, path: str | os.PathLike[str], **kwargs: Any) -> AudioAnalysisResult:
        return self.analyze(path, **kwargs)

    def snapshot(
        self,
        position_ms: float = 0.0,
        playing: bool = False,
        speed: float = 1.0,
        timestamp_monotonic: float | None = None,
    ) -> AudioSnapshot:
        result = self.analysis
        if result is None:
            raise AudioAnalysisError("no audio has been analysed")
        return result.snapshot(position_ms, playing, speed, timestamp_monotonic)

    def snapshot_at(
        self,
        position_ms: float = 0.0,
        playing: bool = False,
        speed: float = 1.0,
        timestamp_monotonic: float | None = None,
    ) -> AudioSnapshot:
        return self.snapshot(position_ms, playing, speed, timestamp_monotonic)

    def events_between(self, start_ms: float, end_ms: float) -> tuple[MusicEvent, ...]:
        result = self.analysis
        if result is None:
            raise AudioAnalysisError("no audio has been analysed")
        return result.events_between(start_ms, end_ms)

    def events(self, start_ms: float = 0.0, end_ms: float | None = None) -> tuple[MusicEvent, ...]:
        result = self.analysis
        if result is None:
            raise AudioAnalysisError("no audio has been analysed")
        return result.events_between(
            start_ms, result.duration_ms if end_ms is None else end_ms
        )

    def _resolve_and_stat(self, path: str | os.PathLike[str]) -> tuple[Path, os.stat_result]:
        try:
            resolved = Path(path).expanduser().resolve()
        except (TypeError, OSError) as exc:
            raise AudioAnalysisError(f"invalid audio path: {path!r}") from exc
        try:
            stat = resolved.stat()
        except FileNotFoundError as exc:
            raise AudioAnalysisError(f"audio file not found: {resolved}") from exc
        except OSError as exc:
            raise AudioAnalysisError(f"cannot access audio file {resolved}: {exc}") from exc
        if not resolved.is_file():
            raise AudioAnalysisError(f"audio path is not a file: {resolved}")
        if stat.st_size <= 0:
            raise AudioAnalysisError(f"audio file is empty: {resolved}")
        return resolved, stat

    @staticmethod
    def _audio_info(path: Path) -> sf.Info:
        try:
            info = sf.info(str(path))
        except (sf.LibsndfileError, OSError) as exc:
            raise AudioAnalysisError(f"unsupported or unreadable audio file {path}: {exc}") from exc
        if info.frames <= 0:
            raise AudioAnalysisError(f"audio file contains no frames: {path}")
        if info.samplerate <= 0 or info.channels <= 0:
            raise AudioAnalysisError(f"invalid audio stream information: {path}")
        return info

    def _cache_key(self, path: Path, stat: os.stat_result) -> str:
        identity = {
            "path": os.path.normcase(str(path)),
            "size": int(stat.st_size),
            "mtime_ns": int(stat.st_mtime_ns),
            "analyzer_version": ANALYZER_VERSION,
            "cache_format": _CACHE_FORMAT,
            "hop_seconds": self.hop_seconds,
            "window_seconds": self.window_seconds,
            "beats_per_bar": self.beats_per_bar,
        }
        encoded = json.dumps(identity, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def _cache_path(self, key: str) -> Path:
        return self.cache_dir / f"hmv-audio-{key}.npz"

    def _load_cache(self, key: str, path: Path, stat: os.stat_result) -> AudioAnalysisResult | None:
        if not self.use_cache:
            return None
        cache_path = self._cache_path(key)
        if not cache_path.is_file():
            return None
        try:
            with np.load(cache_path, allow_pickle=False) as payload:
                metadata = json.loads(str(payload["metadata"]))
                if metadata.get("key") != key or metadata.get("version") != ANALYZER_VERSION:
                    return None
                if metadata.get("size") != stat.st_size or metadata.get("mtime_ns") != stat.st_mtime_ns:
                    return None
                arrays = {
                    name: np.asarray(payload[name])
                    for name in (
                        "frame_times", "rms", "sub_bass", "bass", "mid", "high", "onset",
                        "beat", "beat_index", "bar_index", "beat_phase", "bar_phase",
                        "section_ids", "section_strength", "drop_intensity", "beat_times",
                    )
                }
            count = arrays["frame_times"].size
            if count == 0:
                return None
            for name, array in arrays.items():
                expected = (arrays["beat_times"].size,) if name == "beat_times" else (count,)
                if array.shape != expected or not np.isfinite(array).all():
                    return None
            if np.any(np.diff(arrays["frame_times"]) <= 0):
                return None
            if np.any(np.diff(arrays["beat_times"]) < 0):
                return None
            if (int(metadata["duration_ms"]) <= 0 or int(metadata["sample_rate"]) <= 0
                    or int(metadata["beats_per_bar"]) < 2
                    or not 0.0 <= float(metadata["bpm"]) <= 300.0):
                return None
            if (np.any(arrays["section_ids"] < 0) or np.any(arrays["section_ids"] >= len(_SECTIONS))):
                return None
            events = tuple(
                MusicEvent(
                    MusicEventKind(item["kind"]),
                    item["position_ms"],
                    item["strength"],
                    item["beat_index"],
                    item["bar_index"],
                    HmvSection(item["section"]),
                )
                for item in metadata["events"]
            )
            return AudioAnalysisResult(
                duration_ms=int(metadata["duration_ms"]),
                sample_rate=int(metadata["sample_rate"]),
                bpm=float(metadata["bpm"]),
                beat_origin_seconds=float(metadata["beat_origin_seconds"]),
                beats_per_bar=int(metadata["beats_per_bar"]),
                bar_offset=int(metadata["bar_offset"]),
                events=events,
                from_cache=True,
                **{
                    name: array.astype(
                        np.int32 if name in {"beat_index", "bar_index", "section_ids"}
                        else np.float64 if name in {"frame_times", "beat_times"}
                        else np.float32,
                        copy=False,
                    )
                    for name, array in arrays.items()
                },
            )
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            return None

    def _save_cache(
        self,
        key: str,
        path: Path,
        stat: os.stat_result,
        result: AudioAnalysisResult,
    ) -> None:
        if not self.use_cache:
            return
        temporary: str | None = None
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            metadata = {
                "key": key,
                "version": ANALYZER_VERSION,
                "path": os.path.normcase(str(path)),
                "size": int(stat.st_size),
                "mtime_ns": int(stat.st_mtime_ns),
                "duration_ms": result.duration_ms,
                "sample_rate": result.sample_rate,
                "bpm": result.bpm,
                "beat_origin_seconds": result.beat_origin_seconds,
                "beats_per_bar": result.beats_per_bar,
                "bar_offset": result.bar_offset,
                "events": [
                    {
                        "kind": event.kind.value,
                        "position_ms": event.position_ms,
                        "strength": event.strength,
                        "beat_index": event.beat_index,
                        "bar_index": event.bar_index,
                        "section": event.section.value,
                    }
                    for event in result.events
                ],
            }
            arrays = {
                name: getattr(result, name)
                for name in (
                    "frame_times", "rms", "sub_bass", "bass", "mid", "high", "onset",
                    "beat", "beat_index", "bar_index", "beat_phase", "bar_phase",
                    "section_ids", "section_strength", "drop_intensity", "beat_times",
                )
            }
            with tempfile.NamedTemporaryFile(
                prefix=".hmv-audio-", suffix=".npz", dir=self.cache_dir, delete=False
            ) as handle:
                temporary = handle.name
                np.savez_compressed(handle, metadata=np.asarray(json.dumps(metadata)), **arrays)
            os.replace(temporary, self._cache_path(key))
            temporary = None
        except (OSError, ValueError):
            # A cache is an optimisation; unwritable/corrupt storage must not
            # prevent playback analysis.
            return
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass

    def _analyze(
        self,
        path: str | os.PathLike[str],
        progress_callback: _ProgressCallback | None,
        check_cancel: Callable[[], None],
    ) -> AudioAnalysisResult:
        resolved, stat = self._resolve_and_stat(path)
        info = self._audio_info(resolved)
        check_cancel()
        key = self._cache_key(resolved, stat)
        cached = self._load_cache(key, resolved, stat)
        if cached is not None:
            check_cancel()
            self._emit(progress_callback, "cache", 1, 1, "loaded analysis cache", check_cancel)
            with self._lock:
                self._current = cached
            return cached

        sample_rate = int(info.samplerate)
        hop = max(1, int(round(sample_rate * self.hop_seconds)))
        fft_size = 1 << int(round(math.log2(max(2, sample_rate * self.window_seconds))))
        fft_size = max(fft_size, hop * 2)
        total_frames = int(math.ceil(info.frames / hop))
        frame_dt = hop / sample_rate
        raw = {
            "rms": np.empty(total_frames, dtype=np.float32),
            "sub_bass": np.empty(total_frames, dtype=np.float32),
            "bass": np.empty(total_frames, dtype=np.float32),
            "mid": np.empty(total_frames, dtype=np.float32),
            "high": np.empty(total_frames, dtype=np.float32),
            "onset": np.empty(total_frames, dtype=np.float32),
            "low_flux": np.empty(total_frames, dtype=np.float32),
        }
        frame_times = np.empty(total_frames, dtype=np.float64)

        def features_progress(completed: int) -> None:
            self._emit(
                progress_callback, "features", completed, total_frames,
                f"processed {completed}/{total_frames} STFT windows", check_cancel,
            )

        features_progress(0)
        try:
            with sf.SoundFile(str(resolved), "r") as audio:
                window = np.hanning(fft_size + 1)[:-1].astype(np.float32)
                window_power = float(np.sum(window.astype(np.float64) ** 2))
                frequencies = np.fft.rfftfreq(fft_size, 1.0 / sample_rate)
                nyquist = sample_rate / 2.0
                band_masks = {
                    "sub_bass": (frequencies >= 20.0) & (frequencies < 60.0),
                    "bass": (frequencies >= 60.0) & (frequencies < 250.0),
                    "mid": (frequencies >= 250.0) & (frequencies < 2000.0),
                    "high": (frequencies >= 2000.0) & (frequencies < min(12000.0, nyquist)),
                }
                low_mask = frequencies < 250.0
                previous_magnitude = np.zeros(fft_size // 2 + 1, dtype=np.float32)
                previous_low_power = 0.0
                # Hop-aligned reads keep the global STFT grid stable at block
                # boundaries and make the streamed frame count exact.
                block_frames = max(
                    hop,
                    int(round(sample_rate * self.block_seconds / hop)) * hop,
                )
                tail = np.empty(0, dtype=np.float32)
                samples_seen = 0
                frame_index = 0
                while True:
                    check_cancel()
                    block = audio.read(block_frames, dtype="float32", always_2d=True)
                    if block.shape[0] == 0:
                        break
                    if not np.isfinite(block).all():
                        raise AudioAnalysisError(f"audio contains non-finite samples: {resolved}")
                    mono = np.mean(block, axis=1, dtype=np.float32)
                    combined = mono if tail.size == 0 else np.concatenate((tail, mono))
                    for local_start in range(0, mono.size, hop):
                        if frame_index % 32 == 0:
                            check_cancel()
                        start = tail.size + local_start
                        frame = combined[start:start + fft_size]
                        if frame.size < fft_size:
                            frame = np.pad(frame, (0, fft_size - frame.size))
                        frame_times[frame_index] = (samples_seen + local_start + fft_size / 2.0) / sample_rate
                        centered = frame - np.mean(frame, dtype=np.float32)
                        rms = math.sqrt(float(np.mean(centered.astype(np.float64) ** 2)) + 1e-12)
                        raw["rms"][frame_index] = 20.0 * math.log10(rms + 1e-9)
                        magnitude = np.abs(np.fft.rfft(centered * window)).astype(np.float32)
                        power_scale = 2.0 / max(fft_size * window_power, 1e-12)
                        for name, mask in band_masks.items():
                            band_power = float(np.sum(magnitude[mask] ** 2, dtype=np.float64)) * power_scale
                            raw[name][frame_index] = 10.0 * math.log10(band_power + 1e-12)
                        difference = np.maximum(magnitude - previous_magnitude, 0.0)
                        denominator = float(np.sum(magnitude, dtype=np.float64)) + 1e-9
                        raw["onset"][frame_index] = float(np.sum(difference, dtype=np.float64)) / denominator
                        # Low-band energy flux follows kick attacks reliably;
                        # raw spectral-magnitude flux also reacts to phase changes
                        # inside a decaying low-frequency sinusoid.
                        low_power = float(np.sum(magnitude[low_mask] ** 2, dtype=np.float64))
                        raw["low_flux"][frame_index] = max(low_power - previous_low_power, 0.0) / (
                            low_power + previous_low_power + 1e-9
                        )
                        previous_low_power = low_power
                        previous_magnitude[:] = magnitude
                        frame_index += 1
                    samples_seen += mono.size
                    tail = combined[-(fft_size - hop):].copy() if combined.size else tail
                    features_progress(frame_index)
                if frame_index != total_frames:
                    raise AudioAnalysisError(
                        f"decoded frame count changed during analysis: {frame_index} != {total_frames}"
                    )
        except (sf.LibsndfileError, OSError) as exc:
            raise AudioAnalysisError(f"could not decode audio file {resolved}: {exc}") from exc

        check_cancel()
        try:
            final_stat = resolved.stat()
        except OSError as exc:
            raise AudioAnalysisError(f"audio file disappeared during analysis: {resolved}") from exc
        if (final_stat.st_size, final_stat.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
            raise AudioAnalysisError(f"audio file changed during analysis: {resolved}")

        rms = _attack_release(_db_features(raw["rms"]), frame_dt, 0.008, 0.14)
        sub_bass = _attack_release(_db_features(raw["sub_bass"]), frame_dt, 0.008, 0.16)
        bass = _attack_release(_db_features(raw["bass"]), frame_dt, 0.008, 0.16)
        mid = _attack_release(_db_features(raw["mid"]), frame_dt, 0.01, 0.13)
        high = _attack_release(_db_features(raw["high"]), frame_dt, 0.01, 0.12)
        onset = _attack_release(_onset_features(raw["onset"]), frame_dt, 0.004, 0.075)
        low_flux = _attack_release(_onset_features(raw["low_flux"]), frame_dt, 0.004, 0.10)
        self._emit(progress_callback, "smoothing", total_frames, total_frames, "smoothed feature windows", check_cancel)

        bpm, beat_origin, bar_offset, pulse = self._estimate_tempo(
            onset, low_flux, frame_dt, progress_callback, check_cancel
        )
        beat, beat_index, bar_index, beat_phase, bar_phase, beat_times, bar_offset = self._beat_timeline(
            pulse, low_flux, frame_times, frame_dt, bpm, beat_origin, bar_offset,
            progress_callback, check_cancel,
        )
        section_ids, section_strength, drop_intensity, transitions = self._classify_sections(
            rms, sub_bass, bass, mid, high, onset, low_flux, beat_phase,
            frame_times, frame_dt, bpm, beat_origin, progress_callback, check_cancel,
        )
        events = self._extract_events(
            onset, low_flux, sub_bass, bass, pulse, frame_times, frame_dt, bpm,
            beat_origin, beat_times, section_ids, section_strength, bar_offset,
            transitions, progress_callback, check_cancel,
        )
        result = AudioAnalysisResult(
            duration_ms=int(round(info.frames / sample_rate * 1000.0)),
            sample_rate=sample_rate,
            frame_times=frame_times,
            rms=rms,
            sub_bass=sub_bass,
            bass=bass,
            mid=mid,
            high=high,
            onset=onset,
            beat=beat,
            beat_index=beat_index,
            bar_index=bar_index,
            beat_phase=beat_phase,
            bar_phase=bar_phase,
            section_ids=section_ids,
            section_strength=section_strength,
            drop_intensity=drop_intensity,
            bpm=bpm,
            beat_origin_seconds=beat_origin,
            beats_per_bar=self.beats_per_bar,
            bar_offset=bar_offset,
            beat_times=beat_times,
            events=events,
        )
        self._save_cache(key, resolved, stat, result)
        self._emit(progress_callback, "done", total_frames, total_frames, "analysis complete", check_cancel)
        with self._lock:
            self._current = result
        return result

    def _estimate_tempo(
        self,
        onset: np.ndarray,
        low_flux: np.ndarray,
        frame_dt: float,
        progress_callback: _ProgressCallback | None,
        check_cancel: Callable[[], None],
    ) -> tuple[float, float, int, np.ndarray]:
        count = onset.size
        pulse = np.clip(0.45 * onset + 0.55 * low_flux, 0.0, 1.0).astype(np.float32)
        if count < 8 or float(np.max(pulse)) < 0.05:
            return 0.0, 0.0, 0, pulse
        frame_rate = 1.0 / frame_dt
        centered = pulse.astype(np.float64)
        centered -= float(np.mean(centered))
        variance = float(np.mean(centered * centered))
        if variance < 1e-8:
            return 0.0, 0.0, 0, pulse
        min_lag = max(2, int(math.ceil(frame_rate * 60.0 / 200.0)))
        max_lag = min(count // 3, int(math.floor(frame_rate * 60.0 / 60.0)))
        if max_lag <= min_lag:
            return 0.0, 0.0, 0, pulse
        fft_length = 1 << (2 * count - 1).bit_length()
        spectrum = np.fft.rfft(centered, fft_length)
        autocorrelation = np.fft.irfft(spectrum * np.conjugate(spectrum), fft_length)[:max_lag + 2]
        overlaps = np.arange(count, count - max_lag - 2, -1, dtype=np.float64)
        autocorrelation /= overlaps * variance
        local_maxima: list[int] = []
        for lag in range(min_lag, max_lag + 1):
            if lag % 4 == 0:
                self._emit(
                    progress_callback, "tempo", lag - min_lag, max_lag - min_lag + 1,
                    "evaluated tempo lags", check_cancel,
                )
            if autocorrelation[lag] >= autocorrelation[lag - 1] and autocorrelation[lag] >= autocorrelation[lag + 1]:
                local_maxima.append(lag)
        if not local_maxima:
            local_maxima = [int(np.argmax(autocorrelation[min_lag:max_lag + 1])) + min_lag]
        local_maxima.sort(key=lambda lag: autocorrelation[lag], reverse=True)
        peak_prominence = max(0.02, float(np.percentile(pulse, 90.0)) * 0.20)
        peaks, _ = find_peaks(
            pulse,
            distance=max(1, int(round(frame_rate * 0.10))),
            prominence=peak_prominence,
        )
        # find_peaks excludes endpoints; a kick at sample zero still carries
        # valid musical phase and must participate in tempo estimation.
        peak_list = peaks.tolist()
        if pulse.size > 1 and pulse[0] > pulse[1] and pulse[0] >= peak_prominence:
            peak_list.insert(0, 0)
        if pulse.size > 1 and pulse[-1] > pulse[-2] and pulse[-1] >= peak_prominence:
            peak_list.append(pulse.size - 1)
        peaks = np.asarray(sorted(set(peak_list)), dtype=np.int64)
        if peaks.size < 4:
            return 0.0, 0.0, 0, pulse
        peak_times = peaks.astype(np.float64)
        peak_weights = np.sqrt(np.maximum(pulse[peaks].astype(np.float64), 1e-6))
        best_score = 0.0
        best_bpm = 0.0
        best_phase = 0.0
        bins_per_frame = 20
        for lag in local_maxima[:8]:
            check_cancel()
            denominator = autocorrelation[lag - 1] - 2.0 * autocorrelation[lag] + autocorrelation[lag + 1]
            refinement = 0.0 if abs(denominator) < 1e-12 else 0.5 * (
                autocorrelation[lag - 1] - autocorrelation[lag + 1]
            ) / denominator
            period = max(1.0, lag + float(np.clip(refinement, -0.75, 0.75)))
            bpm = frame_rate * 60.0 / period
            bin_count = max(4, int(math.ceil(period * bins_per_frame)))
            phase_bins = np.floor(np.mod(peak_times, period) * bins_per_frame).astype(np.int64) % bin_count
            histogram = np.bincount(phase_bins, weights=peak_weights, minlength=bin_count)
            histogram = np.convolve(
                np.concatenate((histogram[-2:], histogram, histogram[:2])),
                np.array([0.15, 0.25, 0.35, 0.25, 0.15]),
                mode="valid",
            )
            phase = (int(np.argmax(histogram)) + 0.5) / bins_per_frame
            distances = np.abs(np.mod(peak_times - phase + period / 2.0, period) - period / 2.0)
            alignment = float(np.sum(peak_weights * np.exp(-(distances / (period * 0.13)) ** 2)))
            alignment /= float(np.sum(peak_weights)) + 1e-12
            # Eighth-note runs also correlate at 3/2 of the perceived tempo.
            # A broad EDM-oriented prior resolves that half/double-time ambiguity
            # without overpowering a genuinely different tempo.
            prior = math.exp(-0.5 * (math.log2(bpm / 120.0) / 0.65) ** 2)
            score = float(autocorrelation[lag]) * (0.30 + 0.70 * alignment) * prior
            if score > best_score:
                best_score = score
                best_bpm = bpm
                best_phase = phase
        if best_score < 0.07 or best_bpm < 60.0 or best_bpm > 200.0:
            return 0.0, 0.0, 0, pulse
        # When a clear attack exists at the start, anchor bar phase there rather
        # than letting a cluster of later kicks move beat zero by half a beat.
        if pulse[0] > max(0.05, float(np.percentile(pulse, 90.0)) * 0.20):
            period_frames = frame_rate * 60.0 / best_bpm
            if best_phase > period_frames * 0.25:
                best_phase = 0.0
        return float(best_bpm), float(best_phase * frame_dt), 0, pulse

    def _beat_timeline(
        self,
        pulse: np.ndarray,
        low_flux: np.ndarray,
        frame_times: np.ndarray,
        frame_dt: float,
        bpm: float,
        beat_origin: float,
        bar_offset: int,
        progress_callback: _ProgressCallback | None,
        check_cancel: Callable[[], None],
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, int]:
        count = frame_times.size
        if bpm <= 0.0:
            self._emit(progress_callback, "beats", count, count, "no periodic beat grid", check_cancel)
            return (
                np.zeros(count, dtype=np.float32),
                np.full(count, -1, dtype=np.int32),
                np.full(count, -1, dtype=np.int32),
                np.zeros(count, dtype=np.float32),
                np.zeros(count, dtype=np.float32),
                np.empty(0, dtype=np.float64),
                bar_offset,
            )
        period = 60.0 / bpm
        first = math.ceil(-beat_origin / period)
        last = math.floor((frame_times[-1] - beat_origin) / period)
        beat_numbers = np.arange(first, last + 1, dtype=np.int64)
        predicted = beat_origin + beat_numbers * period
        snapped: list[float] = []
        snapped_frames: list[int] = []
        radius = period * 0.22
        for index, predicted_time in enumerate(predicted):
            if index % 32 == 0:
                self._emit(
                    progress_callback, "beats", index, beat_numbers.size,
                    "aligned beat windows", check_cancel,
                )
            center = int(round(predicted_time / frame_dt))
            low = max(0, int(math.floor((predicted_time - radius) / frame_dt)))
            high = min(count, int(math.ceil((predicted_time + radius) / frame_dt)) + 1)
            if high > low:
                local = low + int(np.argmax(pulse[low:high]))
                if abs(frame_times[local] - predicted_time) <= radius:
                    center = local
            snapped.append(float(frame_times[min(max(center, 0), count - 1)]))
            snapped_frames.append(min(max(center, 0), count - 1))
        beat_times = np.asarray(snapped, dtype=np.float64)
        coordinates = (frame_times - beat_origin) / period
        beat_numbers_for_frames = np.floor(coordinates).astype(np.int64)
        beat_phase = (coordinates - beat_numbers_for_frames).astype(np.float32)
        bar_beats = beat_numbers_for_frames - bar_offset
        bar_index = np.floor_divide(bar_beats, self.beats_per_bar).astype(np.int32)
        bar_phase = np.mod(bar_beats / self.beats_per_bar, 1.0).astype(np.float32)
        if snapped_frames:
            strengths = pulse[np.asarray(snapped_frames, dtype=np.int64)]
            bar_scores = [
                float(np.mean(strengths[offset::self.beats_per_bar])) if strengths[offset::self.beats_per_bar].size else 0.0
                for offset in range(self.beats_per_bar)
            ]
            bar_offset = max(range(self.beats_per_bar), key=lambda offset: (bar_scores[offset], -offset))
            bar_beats = beat_numbers_for_frames - bar_offset
            bar_index = np.floor_divide(bar_beats, self.beats_per_bar).astype(np.int32)
            bar_phase = np.mod(bar_beats / self.beats_per_bar, 1.0).astype(np.float32)
        beat = np.zeros(count, dtype=np.float32)
        for frame_index in snapped_frames:
            beat[frame_index] = max(beat[frame_index], pulse[frame_index], low_flux[frame_index] * 0.5)
        beat = _attack_release(beat, frame_dt, 0.005, 0.11)
        self._emit(progress_callback, "beats", count, count, "aligned beat grid", check_cancel)
        return (
            beat, beat_numbers_for_frames.astype(np.int32), bar_index,
            beat_phase, bar_phase, beat_times, bar_offset,
        )

    def _classify_sections(
        self,
        rms: np.ndarray,
        sub_bass: np.ndarray,
        bass: np.ndarray,
        mid: np.ndarray,
        high: np.ndarray,
        onset: np.ndarray,
        low_flux: np.ndarray,
        beat_phase: np.ndarray,
        frame_times: np.ndarray,
        frame_dt: float,
        bpm: float,
        beat_origin: float,
        progress_callback: _ProgressCallback | None,
        check_cancel: Callable[[], None],
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[tuple[int, int]]]:
        count = frame_times.size
        frame_rate = 1.0 / frame_dt
        energy = np.clip(0.30 * rms + 0.23 * sub_bass + 0.22 * bass + 0.15 * mid + 0.10 * high, 0.0, 1.0)
        low = np.clip(0.60 * sub_bass + 0.40 * bass, 0.0, 1.0)
        energy = _attack_release(energy, frame_dt, 0.015, 0.24)
        low = _attack_release(low, frame_dt, 0.015, 0.22)
        event_activity = np.maximum(onset, low_flux)
        density = _rolling(event_activity, frame_rate, 1.5)
        past_energy = _shift(_rolling(energy, frame_rate, 4.0), int(2.0 * frame_rate))
        past_low = _shift(_rolling(low, frame_rate, 4.0), int(2.0 * frame_rate))
        past_density = _shift(_rolling(event_activity, frame_rate, 3.0), int(1.5 * frame_rate))
        energy_change = energy - past_energy
        low_rise = low - past_low
        density_rise = density - past_density
        if bpm > 0.0:
            distance_to_beat = np.minimum(beat_phase, 1.0 - beat_phase)
            phase_alignment = np.exp(-(distance_to_beat / 0.14) ** 2)
        else:
            phase_alignment = np.full(count, 0.5, dtype=np.float32)
        onset_count = _rolling((event_activity > 0.08).astype(np.float32), frame_rate, 2.0)
        onset_support = np.clip((onset_count - 0.5) / 2.0, 0.0, 1.0)
        density_support = np.clip((density - 0.01) / 0.10, 0.0, 1.0)
        sustained_energy = _rolling(energy, frame_rate, 0.45)
        sustained_low = _rolling(low, frame_rate, 0.45)
        score = np.clip(
            2.2 * energy_change + 1.6 * low_rise
            + 0.80 * density_support + 0.80 * np.maximum(density_rise, 0.0)
            + 0.15 * phase_alignment,
            0.0, 1.0,
        )
        eligible = (
            (phase_alignment > 0.25)
            & (onset_support > 0.05)
            & (density_support > 0.10)
            & (energy > 0.18)
            & (energy_change > 0.035)
            & (low_rise > 0.015)
            # A lone kick peak is insufficient: the energy and low-band rise
            # must persist across several adjacent analysis windows.
            & (sustained_energy - past_energy > 0.18)
            & (sustained_low - past_low > 0.10)
        )
        activation = _attack_release(np.where(eligible, score, 0.0), frame_dt, 0.025, 0.65)
        drop_intervals: list[tuple[int, int]] = []
        period = 60.0 / bpm if bpm > 0.0 else 0.5
        cooldown = int(max(1.5, period * 2.0) * frame_rate)
        index = 0
        minimum_drop_frame = int(2.0 * frame_rate)
        while index < count:
            if index < minimum_drop_frame:
                index += 1
                continue
            if index % 128 == 0:
                self._emit(
                    progress_callback, "sections", index, count,
                    "evaluated drop hysteresis windows", check_cancel,
                )
            if activation[index] > 0.48 and activation[index - 1] <= 0.48:
                end = index + 1
                while end < count and activation[end] > 0.16:
                    end += 1
                if end - index >= int(0.35 * frame_rate):
                    start = index
                    if bpm > 0.0:
                        nearest_time = beat_origin + round(
                            (frame_times[index] - beat_origin) / period
                        ) * period
                        start = int(np.searchsorted(frame_times, nearest_time, side="left"))
                        start = max(0, min(count - 1, start))
                    lookahead_end = min(count, start + int(2.0 * frame_rate))
                    drop_level = float(np.percentile(energy[start:lookahead_end], 75.0))
                    breakdown_level = max(0.08, drop_level * 0.55)
                    search = min(count, start + int(0.60 * frame_rate))
                    while search < count:
                        run_end = min(count, search + int(0.50 * frame_rate))
                        if np.all(energy[search:run_end] < breakdown_level):
                            end = search
                            break
                        search += 1
                    end = max(end, min(count, start + int(0.40 * frame_rate)))
                    drop_intervals.append((start, min(end, count - 1)))
                    index = max(end + 1, start + cooldown)
                    continue
            index += 1

        fast_energy = _rolling(energy, frame_rate, 1.2)
        slow_energy = _shift(_rolling(energy, frame_rate, 4.0), int(1.5 * frame_rate))
        fast_density = _rolling(onset, frame_rate, 1.2)
        slow_density = _shift(_rolling(onset, frame_rate, 3.5), int(1.5 * frame_rate))
        fast_high = _rolling(high, frame_rate, 1.0)
        slow_high = _shift(_rolling(high, frame_rate, 3.5), int(1.5 * frame_rate))
        build_score = np.clip(
            4.0 * (fast_energy - slow_energy)
            + 5.0 * (fast_density - slow_density)
            + 1.5 * (fast_high - slow_high),
            0.0, 1.0,
        )
        build_activation = _attack_release(build_score, frame_dt, 0.05, 0.40)
        section_ids = np.zeros(count, dtype=np.int8)
        section_strength = np.zeros(count, dtype=np.float32)
        drop_intensity = np.zeros(count, dtype=np.float32)
        transitions: list[tuple[int, int]] = []

        def paint(start: int, end: int, section: HmvSection, strength: np.ndarray | float) -> None:
            if end <= start:
                return
            section_ids[start:end] = _SECTION_IDS[section]
            if np.isscalar(strength):
                section_strength[start:end] = strength
            elif strength.shape == (end - start,):
                section_strength[start:end] = strength
            else:
                section_strength[start:end] = strength[start:end]

        # Build-up state uses hysteresis and a minimum duration.  Intervals that
        # do not precede a drop are retained only when their rise is sustained.
        build_index = 0
        while build_index < count:
            if build_activation[build_index] > 0.25:
                end = build_index + 1
                while end < count and build_activation[end] > 0.11:
                    end += 1
                if end - build_index >= int(0.70 * frame_rate):
                    precedes_drop = any(0 <= drop_start - end < int(4.0 * frame_rate)
                                        for drop_start, _ in drop_intervals)
                    if precedes_drop or float(np.max(build_activation[build_index:end])) > 0.42:
                        paint(build_index, end, HmvSection.BUILD_UP, build_activation)
                build_index = end
            else:
                build_index += 1

        for start, end in drop_intervals:
            pre_length = period * self.beats_per_bar if bpm > 0.0 else 2.0
            pre_start_time = max(0.0, frame_times[start] - pre_length)
            pre_start = int(np.searchsorted(frame_times, pre_start_time, side="left"))
            paint(pre_start, start, HmvSection.PRE_DROP, np.clip(0.35 + score[pre_start:start], 0.0, 1.0))
            paint(start, end + 1, HmvSection.DROP, np.clip(
                0.25 + 0.45 * energy[start:end + 1] + 0.20 * low[start:end + 1]
                + 0.10 * density[start:end + 1], 0.0, 1.0,
            ))
            local = np.zeros(count, dtype=np.float32)
            local[start:end + 1] = np.clip(
                0.20 + 0.50 * energy[start:end + 1] + 0.20 * low[start:end + 1]
                + 0.10 * density[start:end + 1], 0.0, 1.0,
            )
            drop_intensity = np.maximum(drop_intensity, local)
            breakdown_start = end + 1
            if breakdown_start < count:
                breakdown_threshold = max(0.16, float(np.median(energy[start:end + 1])) * 0.55)
                while breakdown_start < count and energy[breakdown_start] >= breakdown_threshold:
                    breakdown_start += 1
                breakdown_end = breakdown_start
                while breakdown_end < count:
                    if energy[breakdown_end] > max(0.28, breakdown_threshold * 1.35):
                        run = min(count, breakdown_end + int(0.40 * frame_rate))
                        if np.all(energy[breakdown_end:run] > max(0.28, breakdown_threshold * 1.35)):
                            break
                    breakdown_end += 1
                if breakdown_end - breakdown_start >= int(0.45 * frame_rate):
                    paint(
                        breakdown_start, breakdown_end, HmvSection.BREAKDOWN,
                        np.clip((breakdown_threshold - energy[breakdown_start:breakdown_end])
                                / max(breakdown_threshold, 1e-6), 0.0, 1.0),
                    )
        drop_intensity = _attack_release(drop_intensity, frame_dt, 0.02, 0.40)
        for frame_index in range(1, count):
            if section_ids[frame_index] != section_ids[frame_index - 1]:
                transitions.append((frame_index, int(section_ids[frame_index])))
        self._emit(progress_callback, "sections", count, count, "classified musical sections", check_cancel)
        return section_ids, section_strength, drop_intensity, transitions

    def _extract_events(
        self,
        onset: np.ndarray,
        low_flux: np.ndarray,
        sub_bass: np.ndarray,
        bass: np.ndarray,
        pulse: np.ndarray,
        frame_times: np.ndarray,
        frame_dt: float,
        bpm: float,
        beat_origin: float,
        beat_times: np.ndarray,
        section_ids: np.ndarray,
        section_strength: np.ndarray,
        bar_offset: int,
        transitions: list[tuple[int, int]],
        progress_callback: _ProgressCallback | None,
        check_cancel: Callable[[], None],
    ) -> tuple[MusicEvent, ...]:
        count = frame_times.size
        events: list[MusicEvent] = []
        frame_rate = 1.0 / frame_dt
        duration_ms = int(round(frame_times[-1] * 1000.0 + frame_dt * 500.0))
        period = 60.0 / bpm if bpm > 0.0 else 0.5
        first_beat = math.ceil(-beat_origin / period) if bpm > 0.0 else 0
        beat_positions: list[float] = []
        kick_threshold = max(0.08, float(np.percentile(low_flux, 85.0)) * 0.55)
        for event_index, beat_time in enumerate(beat_times):
            if event_index % 32 == 0:
                self._emit(
                    progress_callback, "events", event_index, max(1, beat_times.size),
                    "extracted beat events", check_cancel,
                )
            beat_number = first_beat + event_index
            frame_index = int(np.searchsorted(frame_times, beat_time, side="left"))
            frame_index = max(0, min(count - 1, frame_index))
            beat_positions.append(float(beat_time))
            section = _SECTIONS[int(section_ids[frame_index])]
            strength = _clamp01(0.35 + 0.65 * max(float(onset[frame_index]), float(pulse[frame_index])))
            events.append(MusicEvent(
                MusicEventKind.BEAT, int(round(beat_time * 1000.0)), strength,
                beat_number, -1, section,
            ))
            bar_beat = beat_number - bar_offset
            if bar_beat % self.beats_per_bar == 0:
                events.append(MusicEvent(
                    MusicEventKind.DOWNBEAT, int(round(beat_time * 1000.0)), strength,
                    beat_number, bar_beat // self.beats_per_bar, section,
                ))
            low_energy = 0.6 * float(sub_bass[frame_index]) + 0.4 * float(bass[frame_index])
            if float(low_flux[frame_index]) > kick_threshold and low_energy > 0.08:
                events.append(MusicEvent(
                    MusicEventKind.KICK, int(round(beat_time * 1000.0)),
                    _clamp01(0.35 + 0.65 * float(low_flux[frame_index])),
                    beat_number, bar_beat // self.beats_per_bar, section,
                ))
        onset_peaks, _ = find_peaks(
            onset,
            distance=max(1, int(round(frame_rate * 0.08))),
            prominence=max(0.025, float(np.percentile(onset, 90.0)) * 0.20),
        )
        suppression = max(0.045, period * 0.12)
        for peak in onset_peaks:
            event_time = float(frame_times[peak])
            insertion = bisect_left(beat_positions, event_time)
            neighbours = beat_positions[max(0, insertion - 1):insertion + 1]
            if any(abs(event_time - beat_time) < suppression for beat_time in neighbours):
                continue
            events.append(MusicEvent(
                MusicEventKind.ONSET, int(round(event_time * 1000.0)),
                _clamp01(float(onset[peak])), -1, -1,
                _SECTIONS[int(section_ids[peak])],
            ))
        section_event_kind = {
            HmvSection.BUILD_UP: MusicEventKind.BUILD_UP,
            HmvSection.DROP: MusicEventKind.DROP,
            HmvSection.BREAKDOWN: MusicEventKind.BREAKDOWN,
        }
        for frame_index, section_id in transitions:
            section = _SECTIONS[section_id]
            kind = section_event_kind.get(section)
            if kind is None:
                continue
            events.append(MusicEvent(
                kind, min(duration_ms, int(round(frame_times[frame_index] * 1000.0))),
                _clamp01(float(section_strength[frame_index])),
                -1, -1, section,
            ))

        # Coalesce only near-identical same-kind one-shots.  Half-open range
        # extraction then makes adjacent playback windows duplicate-free.
        events.sort(key=lambda event: (event.position_ms, _EVENT_ORDER[event.kind]))
        unique: list[MusicEvent] = []
        for event in events:
            duplicate = False
            for previous in reversed(unique):
                if event.position_ms - previous.position_ms > 30:
                    break
                if previous.kind is event.kind:
                    duplicate = True
                    break
            if not duplicate:
                unique.append(event)
        self._emit(progress_callback, "events", count, count, "extracted deterministic events", check_cancel)
        return tuple(unique)


# Both names are intentionally public for integration flexibility.
AudioAnalysisEngine = AudioFeatureAnalyzer
AudioAnalysis = AudioAnalysisResult

__all__ = [
    "ANALYZER_VERSION",
    "AudioAnalysis",
    "AudioAnalysisCancelled",
    "AudioAnalysisEngine",
    "AudioAnalysisError",
    "AudioAnalysisResult",
    "AudioFeatureAnalyzer",
]
