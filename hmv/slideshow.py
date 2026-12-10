"""Qt-independent planning primitives for the HMV slideshow.

The module deliberately stops at request/geometry/intent boundaries.  An image
adapter owns decoding and must apply a decoded payload only after
``SlideLoadCoordinator.complete`` accepts its generation-tagged request.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import Enum
import math
import random
import time
from typing import Any

from .contracts import (
    AudioSnapshot,
    SlideDirection,
    SlideLoadState,
    SlidePlan,
    SlideSource,
)


class SyncMode(str, Enum):
    TIMER = "timer"
    BEAT = "beat"
    BAR = "bar"


class RequestPurpose(str, Enum):
    DISPLAY = "display"
    PREFETCH = "prefetch"


@dataclass(frozen=True, slots=True)
class SlideScheduleEvent:
    direction: SlideDirection
    reason: SyncMode


class CycleRandomQueue:
    """A reversible history over shuffled, no-repeat playlist cycles.

    Items are identified by their position in ``SlidePlan.sources`` rather than
    by path, so duplicate paths still consume one slot each per cycle.  Moving
    back does not create a new cycle; moving forward from the frontier does.
    ``group_keys`` names metadata fields whose values should form contiguous
    blocks.  The special key ``safety`` reads ``SlideSource.safety``.
    """

    def __init__(
        self,
        plan: SlidePlan | Iterable[SlideSource] | None = None,
        *,
        rng: random.Random | None = None,
        group_keys: Iterable[str] = (),
        reshuffle: bool = True,
    ) -> None:
        self._rng = rng if rng is not None else random.Random()
        self._group_keys = tuple(dict.fromkeys(str(key) for key in group_keys))
        if any(not key for key in self._group_keys):
            raise ValueError("group keys must not be empty")
        self._reshuffle = bool(reshuffle)
        self._sources: tuple[SlideSource, ...] = ()
        self._generation = 0
        self._orders: list[tuple[int, ...]] = []
        self._starts: list[int] = []
        self._cursor = -1
        self._frontier = -1
        if plan is not None:
            self.set_plan(plan)

    @property
    def plan(self) -> SlidePlan:
        return SlidePlan(self._sources, generation=self._generation)

    @property
    def sources(self) -> tuple[SlideSource, ...]:
        return self._sources

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def current(self) -> SlideSource | None:
        index = self.current_index
        return self._sources[index] if index is not None else None

    @property
    def current_index(self) -> int | None:
        if not self._orders or self._cursor < 0:
            return None
        cycle = bisect_right(self._starts, self._cursor) - 1
        return self._orders[cycle][self._cursor - self._starts[cycle]]

    @property
    def cycle_number(self) -> int:
        if not self._orders or self._cursor < 0:
            return 0
        return bisect_right(self._starts, self._cursor)

    @property
    def remaining_in_cycle(self) -> int:
        if not self._sources:
            return 0
        if self._cursor < 0:
            return len(self._sources)
        cycle = bisect_right(self._starts, self._cursor) - 1
        return len(self._sources) - (self._cursor - self._starts[cycle]) - 1

    def __len__(self) -> int:
        return len(self._sources)

    def set_plan(self, plan: SlidePlan | Iterable[SlideSource]) -> None:
        if isinstance(plan, SlidePlan):
            sources = plan.sources
            generation = plan.generation
        else:
            sources = tuple(plan)
            generation = 0
        if any(not isinstance(source, SlideSource) for source in sources):
            raise TypeError("plan entries must be SlideSource instances")
        self._sources = tuple(sources)
        self._generation = generation
        self._orders = []
        self._starts = []
        self._cursor = -1
        self._frontier = -1
        if self._sources:
            self._orders.append(self._make_order())
            self._starts.append(0)

    def next(self) -> SlideSource | None:
        if not self._sources:
            return None
        if self._cursor < self._frontier:
            self._cursor += 1
        else:
            cycle = bisect_right(self._starts, self._cursor) - 1
            if self._cursor - self._starts[cycle] < len(self._sources) - 1:
                self._cursor += 1
            else:
                self._starts.append(self._starts[-1] + len(self._sources))
                self._orders.append(self._make_order())
                self._cursor = self._starts[-1]
            self._frontier = self._cursor
        return self.current

    def previous(self) -> SlideSource | None:
        if self._cursor <= 0:
            return None
        self._cursor -= 1
        return self.current

    def step(self, direction: SlideDirection) -> SlideSource | None:
        direction = SlideDirection(direction)
        if direction is SlideDirection.NEXT:
            return self.next()
        return self.previous()

    def _make_order(self) -> tuple[int, ...]:
        indices = list(range(len(self._sources)))
        if not self._group_keys:
            self._rng.shuffle(indices)
            return tuple(indices)

        groups: dict[tuple[Any, ...], list[int]] = {}
        for index, source in enumerate(self._sources):
            key = tuple(self._group_value(source, name) for name in self._group_keys)
            groups.setdefault(key, []).append(index)
        blocks = list(groups.items())
        self._rng.shuffle(blocks)
        order: list[int] = []
        for _, block in blocks:
            self._rng.shuffle(block)
            order.extend(block)
        return tuple(order)

    @staticmethod
    def _group_value(source: SlideSource, key: str) -> Any:
        value = source.safety if key == "safety" else source.metadata.get(key)
        if isinstance(value, Mapping):
            return (
                "mapping",
                tuple(sorted(((str(k), CycleRandomQueue._group_token(v))
                              for k, v in value.items()), key=lambda item: item[0])),
            )
        if isinstance(value, (set, frozenset)):
            return ("set", tuple(sorted((CycleRandomQueue._group_token(v)
                                         for v in value), key=repr)))
        return CycleRandomQueue._group_token(value)

    @staticmethod
    def _group_token(value: Any) -> Any:
        if isinstance(value, (list, tuple)):
            return ("sequence", tuple(CycleRandomQueue._group_token(v) for v in value))
        try:
            hash(value)
        except TypeError:
            return ("repr", type(value).__name__, repr(value))
        return ("value", type(value).__name__, value)


class SlideScheduler:
    """Monotonic-time scheduler with optional beat/bar synchronization.

    The first observation only establishes anchors.  Timer mode advances after
    ``interval_ms``; beat/bar modes wait for the configured number of audio
    indices.  Missing, paused, or index-less audio falls back to the timer.
    A seek rebases all anchors and never emits an immediate catch-up event.
    At most one event is returned per call.
    """

    def __init__(
        self,
        mode: SyncMode | str = SyncMode.TIMER,
        interval_ms: float = 5000.0,
        *,
        beat_every: int = 1,
        bar_every: int = 1,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._mode = SyncMode(mode)
        self._interval_ms = self._validate_interval(interval_ms)
        self._beat_every = self._validate_every(beat_every, "beat_every")
        self._bar_every = self._validate_every(bar_every, "bar_every")
        self._clock = clock if clock is not None else time.monotonic
        self.reset()

    @property
    def mode(self) -> SyncMode:
        return self._mode

    @property
    def interval_ms(self) -> float:
        return self._interval_ms

    def configure(
        self,
        *,
        mode: SyncMode | str | None = None,
        interval_ms: float | None = None,
        beat_every: int | None = None,
        bar_every: int | None = None,
    ) -> None:
        new_mode = self._mode if mode is None else SyncMode(mode)
        new_interval = (self._interval_ms if interval_ms is None
                        else self._validate_interval(interval_ms))
        new_beat_every = (self._beat_every if beat_every is None
                          else self._validate_every(beat_every, "beat_every"))
        new_bar_every = (self._bar_every if bar_every is None
                         else self._validate_every(bar_every, "bar_every"))
        self._mode = new_mode
        self._interval_ms = new_interval
        self._beat_every = new_beat_every
        self._bar_every = new_bar_every
        self.reset()

    def reset(self) -> None:
        self._last_now: float | None = None
        self._timer_deadline = 0.0
        self._source_kind: SyncMode | None = None
        self._next_trigger_index: int | None = None
        self._last_sync_index = -1
        self._last_audio_position: int | None = None
        self._last_audio_time: float | None = None
        self._was_playing = False

    def update(
        self,
        snapshot: AudioSnapshot | None = None,
        *,
        now: float | None = None,
    ) -> SlideScheduleEvent | None:
        current = self._resolve_now(snapshot, now)
        if self._last_now is None:
            self._last_now = current
            self._timer_deadline = current + self._interval_ms / 1000.0
            self._observe_audio(snapshot, current)
            self._source_kind = self._audio_source(snapshot)
            self._set_audio_anchor(snapshot)
            return None
        if current <= self._last_now:
            return None

        sought = self._observe_audio(snapshot, current)
        source_kind = self._audio_source(snapshot)
        if sought or source_kind is not self._source_kind:
            self._timer_deadline = current + self._interval_ms / 1000.0
            self._source_kind = source_kind
            self._set_audio_anchor(snapshot)
            self._last_now = current
            return None

        self._last_now = current
        if source_kind is SyncMode.TIMER:
            if current < self._timer_deadline:
                return None
            interval = self._interval_ms / 1000.0
            self._timer_deadline += interval
            if self._timer_deadline <= current:
                self._timer_deadline = current + interval
            return SlideScheduleEvent(SlideDirection.NEXT, SyncMode.TIMER)

        index = self._sync_index(snapshot)
        every = self._beat_every if source_kind is SyncMode.BEAT else self._bar_every
        if index < 0 or self._next_trigger_index is None:
            self._set_audio_anchor(snapshot)
            return None
        if index < self._last_sync_index:
            self._next_trigger_index = index + every
            self._last_sync_index = index
            return None
        self._last_sync_index = index
        if index < self._next_trigger_index:
            return None
        self._next_trigger_index = index + every
        return SlideScheduleEvent(SlideDirection.NEXT, source_kind)

    def _resolve_now(self, snapshot: AudioSnapshot | None, now: float | None) -> float:
        if now is None:
            if snapshot is not None and snapshot.timestamp_monotonic > 0.0:
                value = snapshot.timestamp_monotonic
            else:
                value = self._clock()
        else:
            value = now
        value = float(value)
        if not math.isfinite(value) or value < 0.0:
            raise ValueError("now must be a finite non-negative monotonic time")
        if self._last_now is not None:
            value = max(value, self._last_now)
        return value

    def _audio_source(self, snapshot: AudioSnapshot | None) -> SyncMode:
        if self._mode is SyncMode.TIMER or snapshot is None:
            return SyncMode.TIMER
        if not snapshot.playing or snapshot.bpm <= 0.0:
            return SyncMode.TIMER
        return self._mode if self._sync_index(snapshot) >= 0 else SyncMode.TIMER

    def _sync_index(self, snapshot: AudioSnapshot | None) -> int:
        if snapshot is None:
            return -1
        if self._mode is SyncMode.BAR:
            return snapshot.bar_index
        if self._mode is SyncMode.BEAT:
            return snapshot.beat_index
        return -1

    def _set_audio_anchor(self, snapshot: AudioSnapshot | None) -> None:
        source_kind = self._audio_source(snapshot)
        if source_kind is SyncMode.TIMER:
            self._next_trigger_index = None
            self._last_sync_index = -1
            return
        index = self._sync_index(snapshot)
        every = self._beat_every if source_kind is SyncMode.BEAT else self._bar_every
        self._last_sync_index = index
        self._next_trigger_index = index + every

    def _observe_audio(self, snapshot: AudioSnapshot | None, now: float) -> bool:
        if snapshot is None:
            self._last_audio_position = None
            self._last_audio_time = None
            self._was_playing = False
            return False

        position = snapshot.position_ms
        if not snapshot.playing:
            sought = (self._last_audio_position is not None
                      and not self._was_playing
                      and position != self._last_audio_position)
            self._last_audio_position = position
            self._last_audio_time = now
            self._was_playing = False
            return sought

        if self._last_audio_position is None or self._last_audio_time is None:
            self._last_audio_position = position
            self._last_audio_time = now
            self._was_playing = True
            return False
        if position == self._last_audio_position:
            # [v2.43.54] V44 M18: 再生中でも位置が凍結（バッファリング等）している
            # 間は基準時刻を前進させ、復帰時にシークと誤検出しない。
            self._last_audio_time = now
            self._was_playing = True
            return False

        elapsed = max(0.0, now - self._last_audio_time)
        expected = self._last_audio_position + elapsed * snapshot.speed * 1000.0
        tolerance = max(500.0, self._interval_ms * 0.5)
        sought = abs(position - expected) > tolerance + 1e-6
        self._last_audio_position = position
        self._last_audio_time = now
        self._was_playing = True
        return sought

    @staticmethod
    def _validate_interval(value: float) -> float:
        value = float(value)
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError("interval_ms must be finite and positive")
        return value

    @staticmethod
    def _validate_every(value: int, name: str) -> int:
        value = int(value)
        if value < 1:
            raise ValueError(f"{name} must be at least one")
        return value


@dataclass(frozen=True, slots=True)
class SlideRequest:
    generation: int
    token: int
    source: SlideSource
    purpose: RequestPurpose
    direction: SlideDirection


@dataclass(frozen=True, slots=True)
class SlideLoadStatus:
    request: SlideRequest
    state: SlideLoadState
    payload: Any = None
    error: str = ""


@dataclass(slots=True)
class _LoadRecord:
    request: SlideRequest
    state: SlideLoadState
    payload: Any = None
    error: str = ""


class SlideLoadCoordinator:
    """Owns load-state transitions and rejects stale asynchronous results."""

    def __init__(self, plan: SlidePlan | None = None) -> None:
        self._plan = plan if plan is not None else SlidePlan()
        self._generation = self._plan.generation
        self._next_token = 0
        self._records: dict[int, _LoadRecord] = {}
        self._current_token: int | None = None

    @property
    def plan(self) -> SlidePlan:
        return self._plan

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def current_request(self) -> SlideRequest | None:
        if self._current_token is None:
            return None
        record = self._records.get(self._current_token)
        return record.request if record is not None else None

    @property
    def current_status(self) -> SlideLoadStatus | None:
        return self.status(None)

    @property
    def current_payload(self) -> Any:
        status = self.current_status
        return status.payload if status is not None else None

    def set_plan(self, plan: SlidePlan) -> None:
        self._plan = plan
        self._generation = plan.generation
        self._records.clear()
        self._current_token = None

    def request(
        self,
        source: SlideSource,
        *,
        purpose: RequestPurpose | str = RequestPurpose.DISPLAY,
        direction: SlideDirection = SlideDirection.NEXT,
    ) -> SlideRequest:
        if not isinstance(source, SlideSource):
            raise TypeError("source must be a SlideSource")
        purpose = RequestPurpose(purpose)
        direction = SlideDirection(direction)
        self._next_token += 1
        request = SlideRequest(self._generation, self._next_token, source,
                               purpose, direction)
        self._records[request.token] = _LoadRecord(request, SlideLoadState.LOADING)
        if purpose is RequestPurpose.DISPLAY:
            if self._current_token is not None:
                self._records.pop(self._current_token, None)
            self._current_token = request.token
        return request

    def complete(self, request: SlideRequest, payload: Any = None) -> SlideLoadStatus | None:
        record = self._active_record(request)
        if record is None or record.state is not SlideLoadState.LOADING:
            return None
        record.state = SlideLoadState.READY
        record.payload = payload
        record.error = ""
        return self._status(record)

    def fail(self, request: SlideRequest, error: str = "") -> SlideLoadStatus | None:
        record = self._active_record(request)
        if record is None or record.state not in (SlideLoadState.LOADING,
                                                  SlideLoadState.READY):
            return None
        record.state = SlideLoadState.FAILED
        record.payload = None
        record.error = str(error)
        return self._status(record)

    def display(self, request: SlideRequest) -> SlideLoadStatus | None:
        record = self._active_record(request)
        if (record is None or record.request.purpose is not RequestPurpose.DISPLAY
                or record.state is not SlideLoadState.READY):
            return None
        record.state = SlideLoadState.DISPLAYING
        return self._status(record)

    def cancel(self, request: SlideRequest) -> bool:
        record = self._active_record(request)
        if record is None:
            return False
        self._records.pop(request.token, None)
        if self._current_token == request.token:
            self._current_token = None
        return True

    def status(self, request: SlideRequest | int | None) -> SlideLoadStatus | None:
        if request is None:
            token = self._current_token
        else:
            token = request.token if isinstance(request, SlideRequest) else int(request)
        if token is None:
            return None
        record = self._records.get(token)
        return self._status(record) if record is not None else None

    def state(self, request: SlideRequest | int | None = None) -> SlideLoadState:
        status = self.status(request)
        return status.state if status is not None else SlideLoadState.IDLE

    def _active_record(self, request: SlideRequest) -> _LoadRecord | None:
        if not isinstance(request, SlideRequest):
            return None
        record = self._records.get(request.token)
        if record is None or request.generation != self._generation:
            return None
        if (record.request.purpose is RequestPurpose.DISPLAY
                and request.token != self._current_token):
            return None
        return record

    @staticmethod
    def _status(record: _LoadRecord) -> SlideLoadStatus:
        return SlideLoadStatus(record.request, record.state, record.payload, record.error)


@dataclass(frozen=True, slots=True)
class AdjacentSlide:
    offset: int
    index: int
    source: SlideSource


@dataclass(frozen=True, slots=True)
class PrefetchEntry:
    offset: int
    index: int
    request: SlideRequest


@dataclass(slots=True)
class _QueuedPrefetch:
    entry: PrefetchEntry
    owned: bool


def plan_adjacent_slides(
    plan: SlidePlan,
    current_index: int,
    *,
    capacity: int = 3,
) -> tuple[AdjacentSlide, ...]:
    """Plan previous/current/next, prioritizing current then next then previous."""
    capacity = int(capacity)
    if capacity < 1:
        raise ValueError("capacity must be at least one")
    if not plan.sources:
        return ()
    if not 0 <= current_index < len(plan):
        raise IndexError("current_index is outside the slide plan")
    count = len(plan)
    candidates = (
        (0, current_index),
        (1, (current_index + 1) % count),
        (-1, (current_index - 1) % count),
    )
    selected: list[AdjacentSlide] = []
    seen: set[int] = set()
    for offset, index in candidates:
        if index in seen:
            continue
        seen.add(index)
        selected.append(AdjacentSlide(offset, index, plan.sources[index]))
        if len(selected) == capacity:
            break
    return tuple(sorted(selected, key=lambda item: item.offset))


class PrefetchQueue:
    """Bounded adjacent prefetch requests with explicit cancellation."""

    def __init__(self, loads: SlideLoadCoordinator, *, capacity: int = 3) -> None:
        capacity = int(capacity)
        if capacity < 1:
            raise ValueError("capacity must be at least one")
        self._loads = loads
        self._capacity = capacity
        self._entries: dict[int, _QueuedPrefetch] = {}

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def entries(self) -> tuple[PrefetchEntry, ...]:
        return tuple(item.entry for item in self._entries.values())

    @property
    def pending_count(self) -> int:
        return sum(1 for item in self._entries.values()
                   if item.owned and self._loads.state(item.entry.request) is SlideLoadState.LOADING)

    def __len__(self) -> int:
        return len(self._entries)

    def reconcile(
        self,
        plan: SlidePlan,
        current_index: int,
        *,
        current_request: SlideRequest | None = None,
    ) -> tuple[PrefetchEntry, ...]:
        if plan.generation != self._loads.generation:
            raise ValueError("prefetch plan generation does not match the load coordinator")
        desired = plan_adjacent_slides(plan, current_index, capacity=self._capacity)
        desired_by_index = {item.index: item for item in desired}
        cancelled: list[SlideRequest] = []

        reused: SlideRequest | None = None
        if current_request is not None and plan.sources:
            current_source = plan.sources[current_index]
            if (current_request.generation == plan.generation
                    and current_request.purpose is RequestPurpose.DISPLAY
                    and current_request.source == current_source
                    and self._loads.current_request == current_request):
                reused = current_request

        for index, queued in list(self._entries.items()):
            wanted = desired_by_index.get(index)
            incompatible = (wanted is None
                            or queued.entry.request.generation != plan.generation
                            or queued.entry.request.source != wanted.source)
            replace_with_current = index == current_index and reused is not None
            if incompatible or replace_with_current:
                if queued.owned and self._loads.cancel(queued.entry.request):
                    cancelled.append(queued.entry.request)
                del self._entries[index]

        for item in desired:
            if item.index == current_index and reused is not None:
                self._entries[item.index] = _QueuedPrefetch(
                    PrefetchEntry(item.offset, item.index, reused), owned=False)
                continue
            if item.index in self._entries:
                continue
            request = self._loads.request(item.source, purpose=RequestPurpose.PREFETCH)
            self._entries[item.index] = _QueuedPrefetch(
                PrefetchEntry(item.offset, item.index, request), owned=True)
        return self.entries

    def clear(self) -> tuple[SlideRequest, ...]:
        cancelled: list[SlideRequest] = []
        for queued in self._entries.values():
            if queued.owned and self._loads.cancel(queued.entry.request):
                cancelled.append(queued.entry.request)
        self._entries.clear()
        return tuple(cancelled)


@dataclass(frozen=True, slots=True)
class SlideRectangle:
    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height


@dataclass(frozen=True, slots=True)
class SlideGeometry:
    image_width: float
    image_height: float
    viewport_width: float
    viewport_height: float
    device_pixel_ratio: float
    x: float
    y: float
    actual_width: float
    actual_height: float

    @property
    def logical_rect(self) -> SlideRectangle:
        return SlideRectangle(self.x, self.y, self.actual_width, self.actual_height)

    @property
    def physical_rect(self) -> SlideRectangle:
        ratio = self.device_pixel_ratio
        return SlideRectangle(self.x * ratio, self.y * ratio,
                              self.actual_width * ratio, self.actual_height * ratio)

    @property
    def actual_logical_size(self) -> tuple[float, float]:
        return self.actual_width, self.actual_height

    @property
    def actual_physical_size(self) -> tuple[float, float]:
        ratio = self.device_pixel_ratio
        return self.actual_width * ratio, self.actual_height * ratio


def _non_negative_finite(value: float, name: str) -> float:
    value = float(value)
    if not math.isfinite(value) or value < 0.0:
        raise ValueError(f"{name} must be finite and non-negative")
    return value


def _pixel_ratio(value: float) -> float:
    value = float(value)
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError("device_pixel_ratio must be finite and positive")
    return value


def logical_dimensions(
    physical_width: float,
    physical_height: float,
    device_pixel_ratio: float,
) -> tuple[float, float]:
    """Convert a physical Qt viewport to DPR-independent logical dimensions."""
    ratio = _pixel_ratio(device_pixel_ratio)
    width = _non_negative_finite(physical_width, "physical_width") / ratio
    height = _non_negative_finite(physical_height, "physical_height") / ratio
    return width, height


def fit_rectangle(
    image_width: float,
    image_height: float,
    viewport_width: float,
    viewport_height: float,
    *,
    device_pixel_ratio: float = 1.0,
) -> SlideGeometry:
    """Return centered fit/actual rectangles using logical viewport dimensions."""
    image_width = _non_negative_finite(image_width, "image_width")
    image_height = _non_negative_finite(image_height, "image_height")
    viewport_width = _non_negative_finite(viewport_width, "viewport_width")
    viewport_height = _non_negative_finite(viewport_height, "viewport_height")
    ratio = _pixel_ratio(device_pixel_ratio)
    if image_width <= 0.0 or image_height <= 0.0 or viewport_width <= 0.0 or viewport_height <= 0.0:
        actual_width = actual_height = 0.0
    else:
        scale = min(viewport_width / image_width, viewport_height / image_height)
        actual_width = image_width * scale
        actual_height = image_height * scale
    return SlideGeometry(
        image_width, image_height, viewport_width, viewport_height, ratio,
        (viewport_width - actual_width) / 2.0,
        (viewport_height - actual_height) / 2.0,
        actual_width, actual_height,
    )


def fit_slide(
    source: SlideSource,
    viewport_width: float,
    viewport_height: float,
    *,
    device_pixel_ratio: float = 1.0,
) -> SlideGeometry:
    return fit_rectangle(source.width, source.height, viewport_width, viewport_height,
                         device_pixel_ratio=device_pixel_ratio)


def _normalized_name(value: Any) -> str:
    name = getattr(value, "name", value)
    return "".join(character for character in str(name).lower() if character.isalnum())


def click_direction(x: float, viewport_width: float) -> SlideDirection | None:
    """Map a click on the left/right half of a logical viewport."""
    x = float(x)
    viewport_width = float(viewport_width)
    if not math.isfinite(x) or not math.isfinite(viewport_width) or viewport_width <= 0.0:
        return None
    return SlideDirection.PREVIOUS if x < viewport_width / 2.0 else SlideDirection.NEXT


def mouse_button_direction(button: Any) -> SlideDirection | None:
    """Map primary/secondary mouse buttons without importing Qt."""
    name = _normalized_name(button)
    if name in {"left", "leftbutton", "primary", "primarybutton"}:
        return SlideDirection.PREVIOUS
    if name in {"right", "rightbutton", "secondary", "secondarybutton"}:
        return SlideDirection.NEXT
    return None


def button_direction(button: Any) -> SlideDirection | None:
    name = _normalized_name(button)
    if name in {"previous", "prev", "left", "leftarrow", "arrowleft", "previousbutton"}:
        return SlideDirection.PREVIOUS
    if name in {"next", "right", "rightarrow", "arrowright", "nextbutton"}:
        return SlideDirection.NEXT
    return None


def key_direction(key: Any) -> SlideDirection | None:
    name = _normalized_name(key)
    if name in {"left", "arrowleft", "keyleft", "up", "arrowup", "keyup"}:
        return SlideDirection.PREVIOUS
    if name in {"right", "arrowright", "keyright", "down", "arrowdown", "keydown"}:
        return SlideDirection.NEXT
    return None


def navigation_direction(
    action: str,
    value: Any = None,
    *,
    viewport_width: float | None = None,
) -> SlideDirection | None:
    """Small adapter API for click, button, mouse-button, and key producers."""
    action = _normalized_name(action)
    if action == "click":
        if viewport_width is None:
            raise ValueError("viewport_width is required for click navigation")
        return click_direction(value, viewport_width)
    if action in {"mouse", "mousebutton"}:
        return mouse_button_direction(value)
    if action == "button":
        return button_direction(value)
    if action == "key":
        return key_direction(value)
    raise ValueError(f"unknown navigation action: {action}")


class SlideshowEngine:
    """Composition facade for queue, scheduling, loading, and prefetch planning."""

    def __init__(
        self,
        plan: SlidePlan | None = None,
        *,
        mode: SyncMode | str = SyncMode.TIMER,
        interval_ms: float = 5000.0,
        beat_every: int = 1,
        bar_every: int = 1,
        prefetch_capacity: int = 3,
        queue_group_keys: Iterable[str] = (),
        rng: random.Random | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        initial = plan if plan is not None else SlidePlan()
        self.loads = SlideLoadCoordinator(initial)
        self.queue = CycleRandomQueue(initial, rng=rng, group_keys=queue_group_keys)
        self.scheduler = SlideScheduler(mode, interval_ms, beat_every=beat_every,
                                        bar_every=bar_every, clock=clock)
        self.prefetch = PrefetchQueue(self.loads, capacity=prefetch_capacity)

    @property
    def plan(self) -> SlidePlan:
        return self.queue.plan

    def set_plan(self, plan: SlidePlan) -> tuple[SlideRequest, ...]:
        cancelled = self.prefetch.clear()
        self.queue.set_plan(plan)
        self.loads.set_plan(plan)
        self.scheduler.reset()
        return cancelled

    def navigate(self, direction: SlideDirection) -> SlideRequest | None:
        direction = SlideDirection(direction)
        source = self.queue.step(direction)
        if source is None:
            return None
        request = self.loads.request(source, direction=direction)
        self.prefetch.reconcile(self.plan, self.queue.current_index,
                                current_request=request)
        return request

    def update_audio(
        self,
        snapshot: AudioSnapshot | None = None,
        *,
        now: float | None = None,
    ) -> SlideRequest | None:
        event = self.scheduler.update(snapshot, now=now)
        return self.navigate(event.direction) if event is not None else None

    def complete(self, request: SlideRequest, payload: Any = None) -> SlideLoadStatus | None:
        return self.loads.complete(request, payload)

    def display(self, request: SlideRequest) -> SlideLoadStatus | None:
        return self.loads.display(request)

    def fail(self, request: SlideRequest, error: str = "") -> SlideLoadStatus | None:
        return self.loads.fail(request, error)


__all__ = [
    "AdjacentSlide",
    "CycleRandomQueue",
    "PrefetchEntry",
    "PrefetchQueue",
    "RequestPurpose",
    "SlideGeometry",
    "SlideLoadCoordinator",
    "SlideLoadStatus",
    "SlideRectangle",
    "SlideRequest",
    "SlideScheduleEvent",
    "SlideScheduler",
    "SlideshowEngine",
    "SyncMode",
    "button_direction",
    "click_direction",
    "fit_rectangle",
    "fit_slide",
    "key_direction",
    "logical_dimensions",
    "mouse_button_direction",
    "navigation_direction",
    "plan_adjacent_slides",
]
