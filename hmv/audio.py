"""Qt-free, deterministic audio analysis for HMV playback visualisation.

The analyser reads native-rate audio in bounded blocks and stores only one feature
vector per STFT hop.  ``position_ms`` is always a media position (the value
reported by QMediaPlayer), so seeking, pause and playback rate need no special
clock arithmetic in the core.
"""
from __future__ import annotations

import hashlib
import json
from bisect import bisect_left, bisect_right
import math
import os
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

import numpy as np
import soundfile as sf
# [v2.43.26] 起動高速化: scipy.signal / scipy.ndimage は import が重く
# (起動時間の大半を占める)、音声解析時にしか使わないため、解析関数の
# 入口で初回だけ読み込んでグローバルへ束縛する。
find_peaks = None
median_filter = None
uniform_filter1d = None


def _load_scipy() -> None:
    global find_peaks, median_filter, uniform_filter1d
    if find_peaks is None:
        from scipy.ndimage import median_filter as _median_filter
        from scipy.ndimage import uniform_filter1d as _uniform_filter1d
        from scipy.signal import find_peaks as _find_peaks
        median_filter = _median_filter
        uniform_filter1d = _uniform_filter1d
        find_peaks = _find_peaks

from .contracts import (
    SPECTRUM_BIN_COUNT,
    AudioSnapshot,
    HmvSection,
    MusicEvent,
    MusicEventKind,
    ProgressUpdate,
)


ANALYZER_VERSION = "hmv-audio-16"
_CACHE_FORMAT = 6
_LOCAL_TEMPO_WINDOW_SECONDS = 12.0
_LOCAL_TEMPO_STEP_SECONDS = 6.0
_LOCAL_PRIORITY_CONTEXT_SECONDS = 15.0
_LOCAL_PRIORITY_LOOKAHEAD_SECONDS = 120.0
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
_ResultCallback = Callable[["AudioAnalysisResult"], None]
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
    _load_scipy()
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
    _load_scipy()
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
class BeatRegion:
    start_seconds: float
    end_seconds: float
    bpm: float
    origin_seconds: float
    beat_count: int


_AnchorGrid = tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]
# [v2.43.53] V43 #2: raw (pre-smoothing) features persisted for resume.
_RAW_FEATURE_KEYS = (
    "rms", "sub_bass", "bass", "mid", "high", "spectrum", "onset", "low_flux",
)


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
    spectrum: np.ndarray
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
    beat_numbers: np.ndarray | None = None
    beat_bpms: np.ndarray | None = None
    tempo_regions: tuple[BeatRegion, ...] = ()
    analyzed_ranges: tuple[tuple[float, float], ...] = ()
    complete: bool = True
    local_anchors: _AnchorGrid | None = None

    def __post_init__(self) -> None:
        for name in (
            "frame_times", "rms", "sub_bass", "bass", "mid", "high", "spectrum", "onset",
            "beat", "beat_index", "bar_index", "beat_phase", "bar_phase",
            "section_ids", "section_strength", "drop_intensity", "beat_times",
        ):
            _readonly(getattr(self, name))
        if self.beat_numbers is None:
            period = 60.0 / self.bpm if self.bpm > 0.0 else 0.5
            first = math.ceil(-self.beat_origin_seconds / period)
            numbers = np.arange(first, first + self.beat_times.size, dtype=np.int64)
        else:
            numbers = np.asarray(self.beat_numbers, dtype=np.int64)
        if numbers.shape != self.beat_times.shape:
            raise ValueError("beat_numbers must match beat_times")
        if self.beat_bpms is None:
            bpms = np.full(self.beat_times.shape, self.bpm, dtype=np.float64)
        else:
            bpms = np.asarray(self.beat_bpms, dtype=np.float64)
        if bpms.shape != self.beat_times.shape or not np.isfinite(bpms).all():
            raise ValueError("beat_bpms must contain finite values matching beat_times")
        object.__setattr__(self, "beat_numbers", _readonly(numbers))
        object.__setattr__(self, "beat_bpms", _readonly(bpms))
        object.__setattr__(self, "tempo_regions", tuple(self.tempo_regions))
        object.__setattr__(self, "events", tuple(self.events))
        ranges = tuple((float(start), float(end)) for start, end in self.analyzed_ranges)
        if any(not math.isfinite(start) or not math.isfinite(end)
               or start < 0.0 or end < start for start, end in ranges):
            raise ValueError("analyzed_ranges must contain finite ordered intervals")
        object.__setattr__(self, "analyzed_ranges", ranges)
        object.__setattr__(self, "complete", bool(self.complete))
        if self.local_anchors is not None:
            anchors = tuple(np.asarray(array) for array in self.local_anchors)
            if len(anchors) != 4 or anchors[0].size == 0:
                raise ValueError("local_anchors must contain four non-empty arrays")
            shape = anchors[0].shape
            if any(array.shape != shape or not np.isfinite(array).all() for array in anchors):
                raise ValueError("local_anchors arrays must share a finite shape")
            if np.any(np.diff(anchors[0]) <= 0.0) or np.any(anchors[1] <= 0.0):
                raise ValueError("local_anchors contain invalid times or tempos")
            object.__setattr__(self, "local_anchors", tuple(_readonly(array) for array in anchors))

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

        local_bpm = self.bpm
        if self.beat_times.size:
            beat_index = bisect_right(self.beat_times, seconds) - 1
            if beat_index < 0:
                beat_index = 0
                current_time = float(self.beat_times[0])
                current_number = int(self.beat_numbers[0])
                local_bpm = float(self.beat_bpms[0])
            else:
                current_time = float(self.beat_times[beat_index])
                current_number = int(self.beat_numbers[beat_index])
                local_bpm = float(self.beat_bpms[beat_index])
                if beat_index + 1 < self.beat_times.size:
                    current_period = 60.0 / local_bpm if local_bpm > 0.0 else 0.5
                    next_period = float(self.beat_times[beat_index + 1] - current_time)
                    next_bpm = float(self.beat_bpms[beat_index + 1])
                    if (next_bpm != local_bpm and next_period < current_period * 0.9
                            and seconds >= current_time + current_period * 0.5):
                        local_bpm = next_bpm
            period = 60.0 / local_bpm if local_bpm > 0.0 else 0.5
            if (beat_index + 1 < self.beat_times.size
                    and 0.5 * period < self.beat_times[beat_index + 1] - current_time < 1.5 * period):
                period = float(self.beat_times[beat_index + 1] - current_time)
            beat_coordinate = (seconds - current_time) / period
            beat_number = current_number + math.floor(beat_coordinate)
            beat_phase = beat_coordinate - math.floor(beat_coordinate)
        elif self.bpm > 0.0:
            period = 60.0 / self.bpm
            beat_coordinate = (seconds - self.beat_origin_seconds) / period
            beat_number = math.floor(beat_coordinate)
            beat_phase = beat_coordinate - beat_number
        else:
            beat_number = -1
            beat_phase = 0.0
        if beat_number >= 0:
            bar_beat = beat_number - self.bar_offset
            bar_index = math.floor(bar_beat / self.beats_per_bar)
            bar_phase = (bar_beat / self.beats_per_bar) % 1.0
            displayed_beat = beat_number
            displayed_bar = bar_index
        else:
            bar_phase = 0.0
            displayed_beat = -1
            displayed_bar = -1

        section_index = 0
        if times.size:
            section_index = int(np.searchsorted(times, seconds, side="right") - 1)
            section_index = max(0, min(section_index, times.size - 1))

        if self.spectrum.size == 0:
            spectrum: tuple[float, ...] = ()
        elif times.size == 1:
            spectrum = tuple(float(value) for value in self.spectrum[0])
        else:
            spectrum = tuple(
                float(np.interp(seconds, times, self.spectrum[:, index]))
                for index in range(SPECTRUM_BIN_COUNT)
            )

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
            spectrum=spectrum,
            onset=interpolate("onset"),
            beat=interpolate("beat"),
            bpm=local_bpm,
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
        priority_position_ms: float | None = None,
        result_callback: _ResultCallback | None = None,
    ) -> AudioAnalysisResult:
        """Analyse ``path`` synchronously, returning a cacheable feature result."""
        _load_scipy()
        self._cancel_requested.clear()
        if progress_callback is not None and not callable(progress_callback):
            raise TypeError("progress_callback must be callable")
        if result_callback is not None and not callable(result_callback):
            raise TypeError("result_callback must be callable")
        check_cancel = lambda: self._check_cancel(cancel_event)
        try:
            return self._analyze(
                path, progress_callback, check_cancel, priority_position_ms, result_callback,
            )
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

    def _cache_key(self, path: Path, stat: os.stat_result, digest: str) -> str:
        # [v2.43.46] V31 #7: content digest instead of mtime. Google Drive
        # sync folders touch mtime on every sync, which invalidated the
        # cache on every launch even when the audio was unchanged.
        identity = {
            "path": os.path.normcase(str(path)),
            "size": int(stat.st_size),
            "content_digest": digest,
            "analyzer_version": ANALYZER_VERSION,
            "cache_format": _CACHE_FORMAT,
            "hop_seconds": self.hop_seconds,
            "window_seconds": self.window_seconds,
            "beats_per_bar": self.beats_per_bar,
        }
        encoded = json.dumps(identity, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def content_digest(path: str | os.PathLike[str]) -> str:
        """Size + SHA-256 of the file content (sync-safe identity).

        [v2.43.54] V44 M17: 従来の「先頭/中央/末尾1MiBのみ」サンプリングでは
        未サンプリング領域だけが異なる別音源に旧キャッシュが誤ヒットし得た。
        64MiBまでは全体をハッシュし、それより大きいファイルは256KiB間隔で
        16KiBずつ稠密サンプリング（＋末尾）する。解析自体がファイル全体を
        読むため、64MiB以下では追加の読み取りコストはほぼ無い。
        """
        file_path = Path(path)
        size = file_path.stat().st_size
        chunk = 1 << 20
        digest = hashlib.sha256()
        digest.update(str(size).encode("ascii"))
        full_limit = 64 << 20
        with file_path.open("rb") as handle:
            if size <= full_limit:
                for block in iter(lambda: handle.read(chunk), b""):
                    digest.update(block)
            else:
                stride = 256 << 10
                sample = 16 << 10
                pos = 0
                while pos < size:
                    handle.seek(pos)
                    data = handle.read(min(sample, size - pos))
                    digest.update(pos.to_bytes(8, "little"))
                    digest.update(data)
                    pos += stride
                tail_at = max(0, size - sample)
                handle.seek(tail_at)
                digest.update(tail_at.to_bytes(8, "little"))
                digest.update(handle.read(sample))
        return digest.hexdigest()

    def _cache_path(self, key: str) -> Path:
        return self.cache_dir / f"hmv-audio-{key}.npz"

    def _load_cache(self, key: str, path: Path, stat: os.stat_result,
                    digest: str) -> AudioAnalysisResult | None:
        if not self.use_cache:
            return None
        cache_path = self._cache_path(key)
        if not cache_path.is_file():
            return None
        try:
            with np.load(cache_path, allow_pickle=False) as payload:
                metadata = json.loads(str(payload["metadata"]))
                if (metadata.get("key") != key or metadata.get("version") != ANALYZER_VERSION
                        or metadata.get("cache_format") != _CACHE_FORMAT):
                    return None
                if metadata.get("size") != stat.st_size or metadata.get("content_digest") != digest:
                    return None
                arrays = {
                    name: np.asarray(payload[name])
                    for name in (
                        "frame_times", "rms", "sub_bass", "bass", "mid", "high", "spectrum", "onset",
                        "beat", "beat_index", "bar_index", "beat_phase", "bar_phase",
                        "section_ids", "section_strength", "drop_intensity", "beat_times",
                        "beat_numbers", "beat_bpms",
                    )
                }
            count = arrays["frame_times"].size
            if count == 0:
                return None
            for name, array in arrays.items():
                if name == "spectrum":
                    expected = (count, SPECTRUM_BIN_COUNT)
                elif name in {"beat_times", "beat_numbers", "beat_bpms"}:
                    expected = (arrays["beat_times"].size,)
                else:
                    expected = (count,)
                if array.shape != expected or not np.isfinite(array).all():
                    return None
            if np.any(np.diff(arrays["frame_times"]) <= 0):
                return None
            if np.any(np.diff(arrays["beat_times"]) < 0):
                return None
            if not bool(metadata.get("complete", True)):
                frame_dt = float(np.median(np.diff(arrays["frame_times"])))
                prefix_end = float(arrays["frame_times"][-1] + frame_dt)
                if (float(np.max(arrays["beat_times"], initial=0.0)) > prefix_end + 1e-6
                        or any(start < 0.0 or end > prefix_end + 1e-6
                               for start, end in metadata.get("analyzed_ranges", ()))):
                    return None
            if np.any(np.diff(arrays["beat_numbers"]) <= 0) or np.any(arrays["beat_bpms"] <= 0):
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
            local_anchors = None
            anchor_data = metadata.get("local_anchors")
            if anchor_data is not None:
                local_anchors = (
                    np.asarray(anchor_data["times"], dtype=np.float64),
                    np.asarray(anchor_data["bpms"], dtype=np.float64),
                    np.asarray(anchor_data["origins"], dtype=np.float64),
                    np.asarray(anchor_data["analyzed"], dtype=bool),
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
                tempo_regions=tuple(
                    BeatRegion(
                        float(item["start_seconds"]), float(item["end_seconds"]),
                        float(item["bpm"]), float(item["origin_seconds"]), int(item["beat_count"]),
                    )
                    for item in metadata.get("tempo_regions", ())
                ),
                analyzed_ranges=tuple(
                    (float(item[0]), float(item[1]))
                    for item in metadata.get("analyzed_ranges", ())
                ),
                complete=bool(metadata.get("complete", True)),
                local_anchors=local_anchors,
                **{
                    name: array.astype(
                        np.int64 if name == "beat_numbers"
                        else np.int32 if name in {"beat_index", "bar_index", "section_ids"}
                        else np.float64 if name in {"frame_times", "beat_times", "beat_bpms"}
                        else np.float32,
                        copy=False,
                    )
                    for name, array in arrays.items()
                },
            )
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError,
                BadZipFile, EOFError):
            return None

    def _save_cache(
        self,
        key: str,
        path: Path,
        stat: os.stat_result,
        digest: str,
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
                "cache_format": _CACHE_FORMAT,
                "path": os.path.normcase(str(path)),
                "size": int(stat.st_size),
                "mtime_ns": int(stat.st_mtime_ns),
                "content_digest": digest,
                "duration_ms": result.duration_ms,
                "sample_rate": result.sample_rate,
                "bpm": result.bpm,
                "beat_origin_seconds": result.beat_origin_seconds,
                "beats_per_bar": result.beats_per_bar,
                "bar_offset": result.bar_offset,
                "complete": result.complete,
                "analyzed_ranges": [list(item) for item in result.analyzed_ranges],
                "local_anchors": None if result.local_anchors is None else {
                    "times": result.local_anchors[0].tolist(),
                    "bpms": result.local_anchors[1].tolist(),
                    "origins": result.local_anchors[2].tolist(),
                    "analyzed": result.local_anchors[3].astype(bool).tolist(),
                },
                "tempo_regions": [
                    {
                        "start_seconds": region.start_seconds,
                        "end_seconds": region.end_seconds,
                        "bpm": region.bpm,
                        "origin_seconds": region.origin_seconds,
                        "beat_count": region.beat_count,
                    }
                    for region in result.tempo_regions
                ],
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
                    "frame_times", "rms", "sub_bass", "bass", "mid", "high", "spectrum", "onset",
                    "beat", "beat_index", "bar_index", "beat_phase", "bar_phase",
                    "section_ids", "section_strength", "drop_intensity", "beat_times",
                    "beat_numbers", "beat_bpms",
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

    def _resume_cache_path(self, key: str) -> Path:
        return self.cache_dir / f"hmv-audio-{key}.resume.npz"

    def _save_resume(
        self,
        key: str,
        raw: dict,
        frame_times: np.ndarray,
        count: int,
        decoded_samples: int,
        previous_magnitude: np.ndarray,
        previous_low_power: float,
    ) -> None:
        """[v2.43.53] V43 #2: 生の特徴量prefixをディスクへ退避し、
        次回はここからデコードを再開できるようにする。"""
        if not self.use_cache or count <= 0:
            return
        temporary: str | None = None
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            payload = {
                "count": np.int64(count),
                "decoded_samples": np.int64(max(0, int(decoded_samples))),
                "previous_low_power": np.float64(previous_low_power),
                "previous_magnitude": np.asarray(previous_magnitude, dtype=np.float32),
                "frame_times": np.asarray(frame_times[:count], dtype=np.float64),
            }
            for name in _RAW_FEATURE_KEYS:
                payload["raw_" + name] = np.asarray(raw[name][:count])
            with tempfile.NamedTemporaryFile(
                prefix=".hmv-resume-", suffix=".npz", dir=self.cache_dir, delete=False
            ) as handle:
                temporary = handle.name
                np.savez_compressed(handle, **payload)
            os.replace(temporary, self._resume_cache_path(key))
            temporary = None
        except (OSError, ValueError):
            return
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass

    def _load_resume(self, key: str) -> dict | None:
        if not self.use_cache:
            return None
        path = self._resume_cache_path(key)
        if not path.is_file():
            return None
        try:
            with np.load(path, allow_pickle=False) as payload:
                count = int(payload["count"])
                if count <= 0:
                    return None
                raw = {name: np.asarray(payload["raw_" + name]) for name in _RAW_FEATURE_KEYS}
                for values in raw.values():
                    if values.shape[0] != count:
                        return None
                times = np.asarray(payload["frame_times"], dtype=np.float64)
                if times.shape[0] != count:
                    return None
                return {
                    "count": count,
                    "decoded_samples": int(payload["decoded_samples"]),
                    "previous_low_power": float(payload["previous_low_power"]),
                    "previous_magnitude": np.asarray(
                        payload["previous_magnitude"], dtype=np.float32),
                    "frame_times": times,
                    "raw": raw,
                }
        except (OSError, ValueError, KeyError, TypeError, BadZipFile, EOFError):
            return None

    def _clear_resume(self, key: str) -> None:
        try:
            self._resume_cache_path(key).unlink()
        except OSError:
            pass

    def _analyze(
        self,
        path: str | os.PathLike[str],
        progress_callback: _ProgressCallback | None,
        check_cancel: Callable[[], None],
        priority_position_ms: float | None = None,
        result_callback: _ResultCallback | None = None,
    ) -> AudioAnalysisResult:
        resolved, stat = self._resolve_and_stat(path)
        info = self._audio_info(resolved)
        check_cancel()
        digest = self.content_digest(resolved)
        key = self._cache_key(resolved, stat, digest)
        cached = self._load_cache(key, resolved, stat, digest)
        # [v2.43.53] V43 #2: 前回キャンセル時の生prefixが残っていれば、
        # その範囲のデコードをスキップして続きから再開する。
        resume = self._load_resume(key)
        initial_anchors = None
        if cached is not None:
            check_cancel()
            if cached.complete:
                self._clear_resume(key)
                self._emit(progress_callback, "cache", 1, 1, "loaded analysis cache", check_cancel)
                with self._lock:
                    self._current = cached
                return cached
            initial_anchors = cached.local_anchors
            self._emit(
                progress_callback, "cache_partial", 0, 1,
                "loaded analyzed-range cache; resuming remaining ranges", check_cancel,
            )
            with self._lock:
                self._current = cached
            if result_callback is not None:
                result_callback(cached)
                check_cancel()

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
            "spectrum": np.empty((total_frames, SPECTRUM_BIN_COUNT), dtype=np.float32),
            "onset": np.empty(total_frames, dtype=np.float32),
            "low_flux": np.empty(total_frames, dtype=np.float32),
        }
        frame_times = np.empty(total_frames, dtype=np.float64)

        def features_progress(completed: int) -> None:
            self._emit(
                progress_callback, "features", completed, total_frames,
                f"processed {completed}/{total_frames} STFT windows", check_cancel,
            )

        duration_seconds = info.frames / sample_rate
        duration_ms = int(round(duration_seconds * 1000.0))
        _, range_start, range_end = self._priority_range(duration_seconds, priority_position_ms)
        previous_ranges = cached.analyzed_ranges if cached is not None else ()
        partial_delivered = False

        def analyse_features(
            count: int,
            analyzed_ranges: tuple[tuple[float, float], ...],
            complete: bool,
            prepared_anchors: _AnchorGrid | None,
            priority_only: bool = False,
            decoded_end: float | None = None,
        ) -> AudioAnalysisResult:
            _load_scipy()
            # 未初期化の未来frameを百分率・median正規化へ混ぜないよう読込済みprefixだけを扱う。
            local_raw = {name: values[:count] for name, values in raw.items()}
            local_times = frame_times[:count]
            rms = _attack_release(_db_features(local_raw["rms"]), frame_dt, 0.008, 0.14)
            sub_bass = _attack_release(_db_features(local_raw["sub_bass"]), frame_dt, 0.008, 0.16)
            bass = _attack_release(_db_features(local_raw["bass"]), frame_dt, 0.008, 0.16)
            mid = _attack_release(_db_features(local_raw["mid"]), frame_dt, 0.01, 0.13)
            high = _attack_release(_db_features(local_raw["high"]), frame_dt, 0.01, 0.12)
            spectrum = np.column_stack([
                _attack_release(_db_features(local_raw["spectrum"][:, index]), frame_dt, 0.008, 0.12)
                for index in range(SPECTRUM_BIN_COUNT)
            ]).astype(np.float32, copy=False)
            onset = _attack_release(_onset_features(local_raw["onset"]), frame_dt, 0.004, 0.075)
            low_flux = _attack_release(_onset_features(local_raw["low_flux"]), frame_dt, 0.004, 0.10)
            self._emit(progress_callback, "smoothing", count, total_frames,
                       "smoothed feature windows", check_cancel)

            bpm, beat_origin, bar_offset, pulse = self._estimate_tempo(
                onset, low_flux, frame_dt, progress_callback, check_cancel,
                anchor_start=True,
            )
            timeline = self._local_beat_timeline(
                onset, pulse, low_flux, sub_bass, bass, local_times, frame_dt,
                bpm, beat_origin, bar_offset, priority_position_ms, progress_callback,
                check_cancel, prepared_anchors=prepared_anchors, priority_only=priority_only,
            )
            (beat, beat_index, bar_index, beat_phase, bar_phase, beat_times,
             beat_numbers, beat_bpms, tempo_regions, local_bar_offset) = timeline[:10]
            if decoded_end is not None:
                visible = beat_times <= decoded_end
                beat_times = beat_times[visible]
                beat_numbers = beat_numbers[visible]
                beat_bpms = beat_bpms[visible]
            section_ids, section_strength, drop_intensity, transitions = self._classify_sections(
                rms, sub_bass, bass, mid, high, onset, low_flux, beat_phase,
                local_times, frame_dt, bpm, beat_origin, progress_callback, check_cancel,
            )
            events = self._extract_events(
                onset, low_flux, sub_bass, bass, pulse, local_times, frame_dt, bpm,
                beat_origin, beat_times, beat_numbers, section_ids, section_strength,
                local_bar_offset, transitions, progress_callback, check_cancel,
            )
            events = tuple(event for event in events if event.position_ms <= duration_ms)
            return AudioAnalysisResult(
                duration_ms=duration_ms,
                sample_rate=sample_rate,
                frame_times=local_times,
                rms=rms,
                sub_bass=sub_bass,
                bass=bass,
                mid=mid,
                high=high,
                spectrum=spectrum,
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
                bar_offset=local_bar_offset,
                beat_times=beat_times,
                events=events,
                beat_numbers=beat_numbers,
                beat_bpms=beat_bpms,
                tempo_regions=tempo_regions,
                analyzed_ranges=analyzed_ranges,
                complete=complete,
                local_anchors=timeline[10],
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
                low_mask = frequencies < 150.0
                upper_frequency = min(12000.0, nyquist * 0.98)
                lower_frequency = min(20.0, upper_frequency / 4.0)
                spectrum_edges = np.geomspace(
                    lower_frequency, upper_frequency, SPECTRUM_BIN_COUNT + 1)
                spectrum_bands: list[slice] = []
                for index in range(SPECTRUM_BIN_COUNT):
                    mask = ((frequencies >= spectrum_edges[index])
                            & (frequencies < spectrum_edges[index + 1]))
                    indices = np.flatnonzero(mask)
                    if indices.size == 0:
                        center = math.sqrt(spectrum_edges[index] * spectrum_edges[index + 1])
                        nearest = int(np.argmin(np.abs(frequencies - center)))
                        indices = np.asarray((nearest,))
                    spectrum_bands.append(slice(int(indices[0]), int(indices[-1]) + 1))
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
                # [v2.43.53] V43 #2: 退避した生prefixを復元し、音声をその位置へ
                # シークして未解析部分だけデコードする。tail は直前のホップ境界
                # から読み直して作り、STFT/onset の連続性を保つ。
                if resume is not None and 0 < resume["count"] < total_frames:
                    resumed = int(resume["count"])
                    for name in _RAW_FEATURE_KEYS:
                        raw[name][:resumed] = resume["raw"][name][:resumed]
                    frame_times[:resumed] = resume["frame_times"][:resumed]
                    previous_magnitude = np.asarray(
                        resume["previous_magnitude"], dtype=np.float32)
                    previous_low_power = float(resume["previous_low_power"])
                    frame_index = resumed
                    samples_seen = max(0, int(resume["decoded_samples"]))
                    frames_back = fft_size - hop
                    seek_to = max(0, samples_seen - frames_back)
                    audio.seek(seek_to)
                    tail_count = samples_seen - seek_to
                    tail_block = (audio.read(tail_count, dtype="float32", always_2d=True)
                                  if tail_count > 0 else np.empty((0, 1), dtype=np.float32))
                    tail = (np.mean(tail_block, axis=1).astype(np.float32)
                            if tail_block.size else np.empty(0, dtype=np.float32))
                    audio.seek(samples_seen)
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
                        for index, band in enumerate(spectrum_bands):
                            band_power = float(np.sum(magnitude[band] ** 2, dtype=np.float64)) * power_scale
                            raw["spectrum"][frame_index, index] = 10.0 * math.log10(band_power + 1e-12)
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
                    if (result_callback is not None and not partial_delivered
                            and samples_seen / sample_rate >= range_end):
                        check_cancel()
                        decoded_end = samples_seen / sample_rate
                        # 末尾の中央揃えSTFT timestampは実読込sampleを超えるため、そのframeは公開しない。
                        prefix_count = int(np.searchsorted(
                            frame_times[:frame_index], decoded_end, side="right",
                        ))
                        # cache済みrangeは過去の読込証拠であり、今回のprefixを超える公開許可にはしない。
                        usable_ranges = tuple(
                            (start, min(end, decoded_end))
                            for start, end in previous_ranges if start < decoded_end
                        )
                        usable_ranges += ((range_start, min(range_end, decoded_end)),)
                        partial = analyse_features(
                            prefix_count, self._merge_ranges(usable_ranges), False,
                            initial_anchors, priority_only=True, decoded_end=decoded_end,
                        )
                        self._save_cache(key, resolved, stat, digest, partial)
                        self._save_resume(
                            key, raw, frame_times, frame_index, samples_seen,
                            previous_magnitude, previous_low_power)
                        with self._lock:
                            self._current = partial
                        self._emit(
                            progress_callback, "partial_ready", frame_index, total_frames,
                            f"priority range {range_start:.0f}-{range_end:.0f}s ready", check_cancel,
                        )
                        result_callback(partial)
                        check_cancel()
                        partial_delivered = True
                        initial_anchors = partial.local_anchors
                if frame_index != total_frames:
                    raise AudioAnalysisError(
                        f"decoded frame count changed during analysis: {frame_index} != {total_frames}"
                    )
        except AudioAnalysisCancelled:
            # [v2.43.53] V43 #2: 閉じる/再起動でキャンセルされても、ここまでの
            # 生prefixをディスクへ残して次回に続きから再開できるようにする。
            self._save_resume(
                key, raw, frame_times, frame_index, samples_seen,
                previous_magnitude, previous_low_power)
            raise
        except (sf.LibsndfileError, OSError) as exc:
            raise AudioAnalysisError(f"could not decode audio file {resolved}: {exc}") from exc

        check_cancel()
        try:
            final_stat = resolved.stat()
            final_digest = self.content_digest(resolved)
        except OSError as exc:
            raise AudioAnalysisError(f"audio file disappeared during analysis: {resolved}") from exc
        # [v2.43.46] V31 #7: content identity, not mtime (Drive sync touches it).
        if final_stat.st_size != stat.st_size or final_digest != digest:
            raise AudioAnalysisError(f"audio file changed during analysis: {resolved}")

        result = analyse_features(
            total_frames, ((0.0, duration_seconds),), True, initial_anchors,
        )
        self._save_cache(key, resolved, stat, digest, result)
        self._clear_resume(key)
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
        preferred_bpm: float | None = None,
        anchor_start: bool = False,
        expand_candidates: bool = False,
    ) -> tuple[float, float, int, np.ndarray]:
        _load_scipy()
        count = onset.size
        pulse = np.clip(0.10 * onset + 0.90 * low_flux, 0.0, 1.0).astype(np.float32)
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
            distance=max(1, int(round(frame_rate * 0.18))),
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

        def subframe_times(indices: np.ndarray, values: np.ndarray) -> np.ndarray:
            _load_scipy()
            times = indices.astype(np.float64)
            interior = (indices > 0) & (indices < values.size - 1)
            if np.any(interior):
                selected = indices[interior]
                left = values[selected - 1].astype(np.float64)
                middle = values[selected].astype(np.float64)
                right = values[selected + 1].astype(np.float64)
                denominator = left - 2.0 * middle + right
                offsets = np.zeros(selected.size, dtype=np.float64)
                valid = denominator < -1e-12
                offsets[valid] = 0.5 * (left[valid] - right[valid]) / denominator[valid]
                times[interior] += np.clip(offsets, -0.5, 0.5)
            return times

        peak_times = subframe_times(peaks, pulse)
        peak_weights = np.sqrt(np.maximum(pulse[peaks].astype(np.float64), 1e-6))
        interval_bpm = 0.0
        interval_support = 0.0
        interval_lag = 0
        onset_threshold = float(np.percentile(onset, 60.0))
        onset_peaks, _ = find_peaks(
            onset,
            distance=max(1, int(round(frame_rate * 0.16))),
            height=onset_threshold,
            prominence=max(0.01, onset_threshold * 0.10),
        )
        intervals = np.diff(onset_peaks.astype(np.float64)) * frame_dt
        intervals = intervals[(intervals >= 0.12) & (intervals <= 1.0)]
        if intervals.size >= 64:
            bin_count = max(4, int(math.ceil((1.0 - 0.12) / frame_dt)))
            histogram, edges = np.histogram(intervals, bins=bin_count, range=(0.12, 1.0))
            mode_index = int(np.argmax(histogram))
            mode = float((edges[mode_index] + edges[mode_index + 1]) * 0.5)
            cluster = intervals[np.abs(intervals - mode) <= max(1.5 * frame_dt, mode * 0.06)]
            if cluster.size >= 8:
                subdivision = float(np.median(cluster))
                interval_support = float(cluster.size / intervals.size)
                if interval_support >= 0.12 and subdivision > 0.0:
                    base_bpm = 30.0 / subdivision
                    candidates = [base_bpm]
                    if base_bpm < 60.0:
                        candidates.append(base_bpm * 2.0)
                    elif base_bpm * 2.0 <= 200.0:
                        candidates.append(base_bpm * 2.0)
                    if base_bpm > 200.0:
                        candidates.append(base_bpm * 0.5)
                    candidates = [value for value in candidates if 60.0 <= value <= 200.0]
                    if candidates:
                        interval_bpm = min(candidates, key=lambda value: abs(math.log2(value / 120.0)))
                        interval_lag = int(round(frame_rate * 60.0 / interval_bpm))
        if expand_candidates:
            base_lags = local_maxima[:8]
            if interval_lag:
                base_lags.append(interval_lag)
            tempo_candidates: list[tuple[float, bool]] = []
            for base in base_lags:
                denominator = autocorrelation[base - 1] - 2.0 * autocorrelation[base] + autocorrelation[base + 1]
                refinement = 0.0 if abs(denominator) < 1e-12 else 0.5 * (
                    autocorrelation[base - 1] - autocorrelation[base + 1]
                ) / denominator
                refined = max(1.0, base + float(np.clip(refinement, -0.75, 0.75)))
                for ratio in (0.5, 2.0 / 3.0, 0.75, 0.8, 1.0, 1.25, 4.0 / 3.0, 1.5, 2.0):
                    candidate = refined * ratio
                    if min_lag <= candidate <= max_lag:
                        tempo_candidates.append((candidate, False))
            tempo_candidates.sort(key=lambda item: item[0])
        else:
            tempo_lags = local_maxima[:8]
            if interval_lag and autocorrelation[interval_lag] > 0.0:
                for candidate in (interval_lag // 2, interval_lag, interval_lag * 2):
                    if min_lag <= candidate <= max_lag and candidate not in tempo_lags:
                        tempo_lags.append(candidate)
            else:
                interval_lag = 0
                interval_support = 0.0
            tempo_candidates = [(float(lag), bool(interval_lag and lag == interval_lag))
                                for lag in tempo_lags]

        best_score = 0.0
        best_bpm = 0.0
        best_phase = 0.0
        bins_per_frame = 20
        peak_weight_total = float(np.sum(peak_weights)) + 1e-12
        for lag, interval_selected in tempo_candidates:
            check_cancel()
            if expand_candidates:
                period = max(1.0, lag)
                lag_autocorrelation = float(np.interp(lag, np.arange(autocorrelation.size), autocorrelation))
            else:
                integer_lag = int(round(lag))
                denominator = autocorrelation[integer_lag - 1] - 2.0 * autocorrelation[integer_lag] + autocorrelation[integer_lag + 1]
                refinement = 0.0 if abs(denominator) < 1e-12 else 0.5 * (
                    autocorrelation[integer_lag - 1] - autocorrelation[integer_lag + 1]
                ) / denominator
                period = max(1.0, integer_lag + float(np.clip(refinement, -0.75, 0.75)))
                lag_autocorrelation = float(autocorrelation[integer_lag])
            if interval_selected and interval_bpm > 0.0:
                bpm = interval_bpm
                period = frame_rate * 60.0 / bpm
            else:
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
            matched_weight = float(np.sum(peak_weights * np.exp(-(distances / (period * 0.13)) ** 2)))
            alignment = matched_weight / peak_weight_total
            preferred = float(preferred_bpm) if preferred_bpm and 60.0 <= float(preferred_bpm) <= 200.0 else 120.0
            prior_width = 0.45 if expand_candidates else (0.75 if not preferred_bpm else 1.50)
            prior = math.exp(-0.5 * (math.log2(bpm / preferred) / prior_width) ** 2)
            if expand_candidates:
                expected_beats = max(1.0, count / period)
                precision = matched_weight / (matched_weight + 0.12 * expected_beats)
                score = (0.55 * alignment * precision
                         + 0.45 * max(0.0, lag_autocorrelation) * alignment) * prior
            else:
                score = lag_autocorrelation * (0.30 + 0.70 * alignment) * prior
                if interval_selected:
                    score += interval_support
            if score > best_score:
                best_score = score
                best_bpm = bpm
                best_phase = phase
        if best_score < 0.07 or best_bpm < 60.0 or best_bpm > 200.0:
            return 0.0, 0.0, 0, pulse
        period_frames = frame_rate * 60.0 / best_bpm
        interval_selected = bool(not expand_candidates and interval_lag
                                 and abs(best_bpm - interval_bpm) < 1e-6)
        assigned: dict[int, tuple[float, float]] = {}
        for peak_time, weight in zip(peak_times, peak_weights):
            number = int(round((peak_time - best_phase) / period_frames))
            current = assigned.get(number)
            if current is None or weight > current[1]:
                assigned[number] = (float(peak_time), float(weight))
        ordered = sorted((number, value[0]) for number, value in assigned.items())
        measured_periods = [
            (right[1] - left[1]) / (right[0] - left[0])
            for left, right in zip(ordered, ordered[1:])
            if 0 < right[0] - left[0] <= 4
            and 0.85 * period_frames
            <= (right[1] - left[1]) / (right[0] - left[0])
            <= 1.15 * period_frames
        ]
        if not interval_selected and len(measured_periods) >= 4:
            refined_period = float(np.median(measured_periods))
            best_bpm = frame_rate * 60.0 / refined_period
            angles = np.mod(
                np.asarray([value[1] for value in ordered]) / refined_period,
                1.0,
            ) * (2.0 * math.pi)
            best_phase = float(
                math.atan2(float(np.mean(np.sin(angles))),
                           float(np.mean(np.cos(angles))))
                / (2.0 * math.pi) * refined_period
            ) % refined_period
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

    def _dynamic_beat_frames(
        self,
        pulse: np.ndarray,
        frame_dt: float,
        bpm_curve: np.ndarray,
        progress_callback: _ProgressCallback | None,
        check_cancel: Callable[[], None],
        tightness: float | np.ndarray = 100.0,
        maximum_beats: int | None = None,
    ) -> np.ndarray:
        _load_scipy()
        count = pulse.size
        if count < 8:
            return np.empty(0, dtype=np.int64)
        frame_rate = 1.0 / frame_dt
        frames_per_beat = np.clip(
            np.rint(frame_rate * 60.0 / np.maximum(bpm_curve, 1.0)), 2, None,
        ).astype(np.int32)
        typical_period = max(2, int(np.median(frames_per_beat)))
        normalized = pulse.astype(np.float64) / (
            float(np.std(pulse, ddof=1)) + 1e-9
        )
        offsets = np.arange(-typical_period, typical_period + 1, dtype=np.float64)
        window = np.exp(-0.5 * (offsets * 32.0 / typical_period) ** 2)
        local_score = np.convolve(normalized, window, mode="full")[
            typical_period:typical_period + count
        ]
        local_score[:typical_period + 1] -= normalized[0] * window[typical_period:]
        tightness_values = np.broadcast_to(
            np.asarray(tightness, dtype=np.float64), (count,),
        )
        cumulative = np.full(count, -np.inf, dtype=np.float64)
        backlink = np.full(count, -1, dtype=np.int32)
        for frame in range(count):
            if frame % 4096 == 0:
                self._emit(
                    progress_callback, "local_beats", frame, count,
                    "tracking local beat phase", check_cancel,
                )
                check_cancel()
            period = int(frames_per_beat[frame])
            latest = frame - max(2, period // 2)
            earliest = min(latest - 1, frame - period * 2)
            if earliest < 0:
                cumulative[frame] = float(local_score[frame])
                continue
            best_score = -np.inf
            best_previous = earliest
            log_period = math.log(period)
            for previous in range(latest, earliest - 1, -1):
                penalty = float(tightness_values[frame]) * (
                    math.log(frame - previous) - log_period
                ) ** 2
                score = float(cumulative[previous]) - penalty
                if score > best_score:
                    best_score = score
                    best_previous = previous
            if math.isinf(best_score):
                cumulative[frame] = float(local_score[frame])
                backlink[frame] = -1
            else:
                cumulative[frame] = float(local_score[frame]) + best_score
                backlink[frame] = best_previous

        maxima, _ = find_peaks(cumulative)
        if maxima.size == 0:
            maxima = np.asarray((count - 1,), dtype=np.int64)
        tail = int(np.argmax(cumulative[maxima]))
        selected: list[int] = []
        frame = int(maxima[tail])
        while frame >= 0:
            selected.append(frame)
            frame = int(backlink[frame])
        selected.reverse()
        if not selected:
            return np.empty(0, dtype=np.int64)
        frames = np.asarray(selected, dtype=np.int64)
        smooth_strength = np.convolve(local_score[frames], np.hanning(5), mode="same")
        trim_threshold = 0.5 * math.sqrt(float(np.mean(smooth_strength * smooth_strength)))
        valid = np.flatnonzero(local_score[frames] > trim_threshold)
        if valid.size:
            frames = frames[int(valid[0]):int(valid[-1]) + 1]
        if maximum_beats is not None and frames.size > maximum_beats:
            return np.empty(0, dtype=np.int64)
        return frames

    @staticmethod
    def _priority_range(
        duration: float, priority_position_ms: float | None,
    ) -> tuple[float, float, float]:
        priority = (duration * 0.5 if priority_position_ms is None
                    else max(0.0, min(duration, float(priority_position_ms) / 1000.0)))
        return (
            priority,
            max(0.0, priority - _LOCAL_PRIORITY_CONTEXT_SECONDS),
            min(duration, priority + _LOCAL_PRIORITY_LOOKAHEAD_SECONDS),
        )

    @staticmethod
    def _merge_ranges(ranges: tuple[tuple[float, float], ...]) -> tuple[tuple[float, float], ...]:
        merged: list[tuple[float, float]] = []
        for start, end in sorted(ranges):
            if merged and start <= merged[-1][1] + 1e-6:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        return tuple(merged)

    def _prepare_local_anchors(
        self,
        onset: np.ndarray,
        low_kick: np.ndarray,
        frame_times: np.ndarray,
        frame_dt: float,
        bpm: float,
        beat_origin: float,
        priority_position_ms: float | None,
        progress_callback: _ProgressCallback | None,
        check_cancel: Callable[[], None],
        initial: _AnchorGrid | None = None,
        priority_only: bool = False,
    ) -> _AnchorGrid:
        duration = float(frame_times[-1] + frame_dt)
        priority, range_start, range_end = self._priority_range(duration, priority_position_ms)
        anchor_times = np.arange(0.0, duration, _LOCAL_TEMPO_STEP_SECONDS, dtype=np.float64)
        if anchor_times.size == 0:
            anchor_times = np.asarray((0.0,), dtype=np.float64)
        if (initial is not None and initial[0].shape == anchor_times.shape
                and np.allclose(initial[0], anchor_times, atol=frame_dt * 0.5, rtol=0.0)):
            anchor_bpms = np.asarray(initial[1], dtype=np.float64).copy()
            anchor_origins = np.asarray(initial[2], dtype=np.float64).copy()
            analyzed = np.asarray(initial[3], dtype=bool).copy()
        else:
            anchor_bpms = np.full(anchor_times.shape, bpm, dtype=np.float64)
            anchor_origins = np.full(anchor_times.shape, beat_origin, dtype=np.float64)
            analyzed = np.zeros(anchor_times.shape, dtype=bool)
        priority_indices = np.flatnonzero(
            (anchor_times >= range_start) & (anchor_times <= range_end)
        ).tolist()
        priority_set = set(priority_indices)
        remaining = sorted(
            (index for index in range(anchor_times.size) if index not in priority_set),
            key=lambda index: (abs(float(anchor_times[index]) - priority), index),
        )
        ordered_anchors = priority_indices if priority_only else priority_indices + remaining
        for order, anchor_index in enumerate(ordered_anchors):
            anchor = float(anchor_times[anchor_index])
            self._emit(
                progress_callback, "local_beats", order, len(ordered_anchors),
                f"local tempo lookahead at {anchor:.0f}s (priority {priority:.0f}s)",
                check_cancel,
            )
            if not analyzed[anchor_index]:
                start_time = max(0.0, anchor - _LOCAL_TEMPO_WINDOW_SECONDS * 0.5)
                end_time = min(duration, anchor + _LOCAL_TEMPO_WINDOW_SECONDS * 0.5)
                start = int(np.searchsorted(frame_times, start_time, side="left"))
                end = int(np.searchsorted(frame_times, end_time, side="right"))
                if end - start >= 8:
                    local_bpm, local_phase, _, _ = self._estimate_tempo(
                        onset[start:end], low_kick[start:end],
                        frame_dt, None, check_cancel, preferred_bpm=bpm,
                        expand_candidates=True,
                    )
                    if local_bpm > 0.0:
                        if bpm > 0.0 and not (bpm / 1.20 <= local_bpm <= bpm * 1.20):
                            local_bpm = bpm
                            local_phase = (beat_origin - start_time) % (60.0 / bpm)
                        anchor_bpms[anchor_index] = local_bpm
                        anchor_origins[anchor_index] = start_time + local_phase
                        analyzed[anchor_index] = True
        return anchor_times, anchor_bpms, anchor_origins, analyzed

    def _local_beat_timeline(
        self,
        onset: np.ndarray,
        pulse: np.ndarray,
        low_flux: np.ndarray,
        sub_bass: np.ndarray,
        bass: np.ndarray,
        frame_times: np.ndarray,
        frame_dt: float,
        bpm: float,
        beat_origin: float,
        bar_offset: int,
        priority_position_ms: float | None,
        progress_callback: _ProgressCallback | None,
        check_cancel: Callable[[], None],
        prepared_anchors: _AnchorGrid | None = None,
        priority_only: bool = False,
    ) -> tuple[
        np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray,
        np.ndarray, np.ndarray, np.ndarray, tuple[BeatRegion, ...], int, _AnchorGrid,
    ]:
        _load_scipy()
        count = frame_times.size
        low_energy = np.maximum(sub_bass, bass)
        low_kick = _onset_features(np.maximum(low_energy - _shift(low_energy, 2), 0.0))
        (fallback_beat, fallback_index, fallback_bar, fallback_phase,
         fallback_bar_phase, fallback_times, bar_offset) = self._beat_timeline(
            pulse, low_flux, frame_times, frame_dt, bpm, beat_origin, bar_offset,
            progress_callback, check_cancel,
        )
        if bpm <= 0.0 or fallback_times.size < 4:
            period = 60.0 / bpm if bpm > 0.0 else 0.5
            first = math.ceil(-beat_origin / period)
            numbers = np.arange(first, first + fallback_times.size, dtype=np.int64)
            bpms = np.full(fallback_times.shape, bpm, dtype=np.float64)
            regions = (BeatRegion(0.0, float(frame_times[-1]), bpm, beat_origin,
                                  int(fallback_times.size)),) if bpm > 0.0 else ()
            anchors = (
                np.asarray((0.0,), dtype=np.float64),
                np.asarray((bpm if bpm > 0.0 else 120.0,), dtype=np.float64),
                np.asarray((beat_origin,), dtype=np.float64),
                np.asarray((True,), dtype=bool),
            )
            return (fallback_beat, fallback_index, fallback_bar, fallback_phase,
                    fallback_bar_phase, fallback_times, numbers, bpms, regions, bar_offset, anchors)

        anchor_times, anchor_bpms, anchor_origins, analyzed = self._prepare_local_anchors(
            onset, low_kick, frame_times, frame_dt, bpm, beat_origin, priority_position_ms,
            progress_callback, check_cancel, initial=prepared_anchors,
            priority_only=priority_only,
        )
        anchors = (anchor_times, anchor_bpms, anchor_origins, analyzed)
        bpm_curve = np.interp(
            frame_times, anchor_times, anchor_bpms,
        ).astype(np.float64)
        for index in range(anchor_times.size - 1):
            change = abs(float(anchor_bpms[index + 1] - anchor_bpms[index])) / max(
                float(anchor_bpms[index]), 1.0,
            )
            if change > 0.12:
                active = ((frame_times >= anchor_times[index])
                          & (frame_times < anchor_times[index + 1]))
                bpm_curve[active] = anchor_bpms[index]
        balance_window = max(3, int(round(12.0 / frame_dt)) | 1)
        onset_energy = uniform_filter1d(
            onset.astype(np.float64), size=balance_window,
        )
        kick_energy = uniform_filter1d(
            low_kick.astype(np.float64), size=balance_window,
        )
        kick_balance = kick_energy / np.maximum(onset_energy, 1e-6)
        fast_tempo = bpm_curve >= 140.0
        slow_pulse = np.where(
            (kick_balance > 0.35) & (kick_energy > 0.075),
            np.maximum(onset, 0.75 * low_kick),
            np.where(kick_energy > 0.075, np.maximum(onset, low_kick), onset),
        )
        tracking_pulse = np.where(
            fast_tempo, np.maximum(onset, low_kick), slow_pulse,
        )
        tightness_curve = np.where(fast_tempo, 200.0, 100.0)
        duration = float(frame_times[-1] + frame_dt)
        maximum_beats = int(math.ceil(duration * max(200.0, bpm * 1.5) / 60.0)) + 4
        tracked_frames = self._dynamic_beat_frames(
            tracking_pulse, frame_dt, bpm_curve, progress_callback, check_cancel,
            tightness=tightness_curve, maximum_beats=maximum_beats,
        )
        if tracked_frames.size == 0:
            first_number = math.ceil(-beat_origin / (60.0 / bpm))
            return (fallback_beat, fallback_index, fallback_bar, fallback_phase,
                    fallback_bar_phase, fallback_times,
                    np.arange(first_number, first_number + fallback_times.size, dtype=np.int64),
                    np.full(fallback_times.shape, bpm, dtype=np.float64), (), bar_offset, anchors)

        duration = float(frame_times[-1] + frame_dt)
        fast_frames = fast_tempo[tracked_frames]
        beat_dominance = uniform_filter1d(
            (onset[tracked_frames] >= low_kick[tracked_frames]).astype(np.float64),
            size=17, mode="nearest",
        )
        alignment = np.where(
            fast_frames & (beat_dominance >= 0.75), 0.75, -0.25,
        )
        times = np.minimum(
            frame_times[tracked_frames] + alignment * frame_dt, duration,
        )
        beat_frames = np.clip(
            np.rint(tracked_frames + alignment).astype(np.int64), 0, count - 1,
        )
        support = np.maximum(onset, low_kick)
        support_floor = max(float(np.percentile(support, 90.0)) * 0.20, 1e-5)

        def supported_frame(time: float) -> int | None:
            if time < 0.0 or time > duration:
                return None
            center = int(np.searchsorted(frame_times, time))
            left = max(0, center - 1)
            right = min(count, center + 2)
            window = support[left:right]
            if not window.size or float(np.max(window)) < support_floor:
                return None
            return left + int(np.argmax(window))

        first_period = 60.0 / float(bpm_curve[tracked_frames[0]])
        leading_times: list[float] = []
        leading_frames: list[int] = []
        candidate = float(times[0]) - first_period
        while candidate >= 0.0:
            supported = supported_frame(candidate)
            if supported is None:
                break
            leading_times.append(candidate)
            leading_frames.append(supported)
            candidate -= first_period
        first_time = min(float(times[0]), leading_times[0]) if leading_times else float(times[0])
        if first_time < first_period * 1.5:
            supported = supported_frame(0.0)
            if supported is not None:
                leading_times.append(0.0)
                leading_frames.append(supported)
        if leading_times:
            times = np.concatenate((np.asarray(leading_times[::-1]), times))
            beat_frames = np.concatenate((np.asarray(leading_frames[::-1], dtype=np.int64), beat_frames))

        trailing_times: list[float] = []
        trailing_frames: list[int] = []
        candidate = float(times[-1]) + 60.0 / float(bpm_curve[beat_frames[-1]])
        while candidate <= duration:
            supported = supported_frame(candidate)
            if supported is None:
                break
            trailing_times.append(candidate)
            trailing_frames.append(supported)
            candidate += 60.0 / float(bpm_curve[supported])
        if trailing_times:
            times = np.concatenate((times, np.asarray(trailing_times)))
            beat_frames = np.concatenate((beat_frames, np.asarray(trailing_frames, dtype=np.int64)))

        bpms = bpm_curve[beat_frames]
        numbers = np.zeros(times.size, dtype=np.int64)
        if times.size > 1:
            numbers[1:] = np.cumsum(np.maximum(
                1,
                np.rint(np.diff(times) * bpms[:-1] / 60.0).astype(np.int64),
            ))
        numbers -= int(numbers[0])
        if times.size == 0:
            first_number = math.ceil(-beat_origin / (60.0 / bpm))
            return (fallback_beat, fallback_index, fallback_bar, fallback_phase,
                    fallback_bar_phase, fallback_times,
                    np.arange(first_number, first_number + fallback_times.size, dtype=np.int64),
                    np.full(fallback_times.shape, bpm, dtype=np.float64), (), bar_offset, anchors)

        frame_indices = np.searchsorted(times, frame_times, side="right") - 1
        frame_indices = np.maximum(frame_indices, 0)
        current_times = times[frame_indices]
        current_numbers = numbers[frame_indices]
        periods = 60.0 / np.maximum(bpms[frame_indices], 1.0)
        next_times = np.empty_like(times)
        next_times[:-1] = times[1:]
        next_times[-1] = times[-1] + periods[-1]
        intervals = next_times - times
        periods = np.where(
            (intervals[frame_indices] > periods * 0.5)
            & (intervals[frame_indices] < periods * 1.5),
            intervals[frame_indices], periods,
        )
        coordinates = (frame_times - current_times) / periods
        whole_beats = np.floor(coordinates).astype(np.int64)
        beat_index = (current_numbers + whole_beats).astype(np.int32)
        beat_phase = (coordinates - whole_beats).astype(np.float32)
        bar_beats = beat_index - bar_offset
        bar_index = np.floor_divide(bar_beats, self.beats_per_bar).astype(np.int32)
        bar_phase = np.mod(bar_beats / self.beats_per_bar, 1.0).astype(np.float32)

        strengths = tracking_pulse[beat_frames]
        bar_scores = [
            float(np.mean(strengths[offset::self.beats_per_bar]))
            if strengths[offset::self.beats_per_bar].size else 0.0
            for offset in range(self.beats_per_bar)
        ]
        bar_offset = max(range(self.beats_per_bar), key=lambda offset: (bar_scores[offset], -offset))
        bar_beats = beat_index - bar_offset
        bar_index = np.floor_divide(bar_beats, self.beats_per_bar).astype(np.int32)
        bar_phase = np.mod(bar_beats / self.beats_per_bar, 1.0).astype(np.float32)
        beat = np.zeros(count, dtype=np.float32)
        for frame_index in beat_frames:
            beat[frame_index] = max(beat[frame_index], tracking_pulse[frame_index], low_flux[frame_index] * 0.5)
        beat = _attack_release(beat, frame_dt, 0.005, 0.11)

        regions: list[BeatRegion] = []
        region_start = 0
        reference_bpm = float(np.median(bpms[:min(8, bpms.size)]))
        for index in range(1, times.size):
            changed = abs(float(bpms[index]) - reference_bpm) / reference_bpm > 0.03
            if changed and times[index] - times[region_start] >= 8.0:
                region_times = times[region_start:index]
                region_bpms = bpms[region_start:index]
                regions.append(BeatRegion(
                    float(region_times[0]), float(region_times[-1]),
                    float(np.median(region_bpms)), float(region_times[0]), int(region_times.size),
                ))
                region_start = index
                reference_bpm = float(np.median(bpms[index:min(index + 8, bpms.size)]))
        if times.size:
            region_times = times[region_start:]
            regions.append(BeatRegion(
                float(region_times[0]), float(region_times[-1]),
                float(np.median(bpms[region_start:])), float(region_times[0]),
                int(region_times.size),
            ))
        self._emit(
            progress_callback, "local_beats", len(anchor_times), len(anchor_times),
            f"tracked {times.size} locally re-anchored beats", check_cancel,
        )
        return (beat, beat_index, bar_index, beat_phase, bar_phase,
                times, numbers, bpms, tuple(regions), bar_offset, anchors)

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
        beat_numbers: np.ndarray,
        section_ids: np.ndarray,
        section_strength: np.ndarray,
        bar_offset: int,
        transitions: list[tuple[int, int]],
        progress_callback: _ProgressCallback | None,
        check_cancel: Callable[[], None],
    ) -> tuple[MusicEvent, ...]:
        _load_scipy()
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
            beat_number = (int(beat_numbers[event_index])
                           if event_index < beat_numbers.size else first_beat + event_index)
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
