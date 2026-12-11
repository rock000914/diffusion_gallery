from __future__ import annotations

from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Mapping

from .contracts import AudioSnapshot, HmvSection, MusicEvent, MusicEventKind, _clamp


@dataclass(frozen=True, slots=True)
class PerformanceDirective:
    section: HmvSection = HmvSection.NORMAL
    master_intensity: float = 1.0
    effect_multipliers: Mapping[str, float] = field(default_factory=dict)
    transition_sync: str = "beat"
    reason: str = ""

    def __post_init__(self) -> None:
        # [v2.43.54] V44 M20: NaN は _clamp で low(0.0) 側へ倒す。
        object.__setattr__(self, "master_intensity", _clamp(self.master_intensity, 0.0, 2.0))
        clean = {str(key): _clamp(value, 0.0, 2.0)
                 for key, value in self.effect_multipliers.items()}
        object.__setattr__(self, "effect_multipliers", MappingProxyType(clean))


class PerformanceDirector:
    def __init__(self, *, drop_cooldown_ms: float = 4000.0,
                 min_section_ms: float = 120.0) -> None:
        self._drop_cooldown_ms = max(0.0, float(drop_cooldown_ms))
        self._min_section_ms = max(0.0, float(min_section_ms))
        self._section = HmvSection.NORMAL
        self._candidate = HmvSection.NORMAL
        self._candidate_since = 0.0
        self._was_paused = False
        self._last_drop_ms = float("-inf")
        self._directive = PerformanceDirective(reason="initial")

    @property
    def directive(self) -> PerformanceDirective:
        return self._directive

    @property
    def section(self) -> HmvSection:
        return self._section

    def reset(self) -> None:
        self._section = HmvSection.NORMAL
        self._candidate = HmvSection.NORMAL
        self._candidate_since = 0.0
        self._was_paused = False
        self._last_drop_ms = float("-inf")
        self._directive = PerformanceDirective(reason="reset")

    def update(self, snapshot: AudioSnapshot, events: tuple[MusicEvent, ...] = (),
               now_ms: float | None = None) -> PerformanceDirective:
        now = float(snapshot.timestamp_monotonic * 1000.0 if now_ms is None else now_ms)
        if not snapshot.playing:
            # [v2.43.54] V44 M21: 停止中は sectionも倍率も古いまま返さない。
            # 滞留判定（_candidate_since）にも停止時間を含めない（再開時にリセット）。
            self._was_paused = True
            self._directive = PerformanceDirective(
                section=HmvSection.NORMAL,
                master_intensity=min(self._directive.master_intensity, 0.65),
                effect_multipliers={},
                transition_sync="beat",
                reason="paused",
            )
            return self._directive
        if self._was_paused:
            self._was_paused = False
            self._candidate_since = now

        requested = self._requested_section(snapshot, events, now)
        if requested is not self._candidate:
            self._candidate = requested
            self._candidate_since = now
        stable = now - self._candidate_since >= self._min_section_ms
        if stable and requested is not self._section:
            if requested is HmvSection.DROP and now - self._last_drop_ms < self._drop_cooldown_ms:
                requested = HmvSection.BUILD_UP
            else:
                self._section = requested
                if requested is HmvSection.DROP:
                    self._last_drop_ms = now
        self._directive = self._make_directive(snapshot, self._section)
        return self._directive

    def _requested_section(self, snapshot: AudioSnapshot, events: tuple[MusicEvent, ...],
                           now_ms: float) -> HmvSection:
        has_drop_event = any(event.kind is MusicEventKind.DROP for event in events)
        drop_requested = has_drop_event and snapshot.drop_intensity >= 0.45
        if drop_requested or snapshot.section is HmvSection.DROP and snapshot.drop_intensity >= 0.35:
            if self._section is HmvSection.DROP:
                return HmvSection.DROP
            if now_ms - self._last_drop_ms >= self._drop_cooldown_ms:
                return HmvSection.DROP
            return HmvSection.BUILD_UP
        if snapshot.section is HmvSection.PRE_DROP and snapshot.section_strength >= 0.35:
            return HmvSection.PRE_DROP
        if snapshot.section is HmvSection.BUILD_UP and snapshot.section_strength >= 0.25:
            return HmvSection.BUILD_UP
        if snapshot.section is HmvSection.BREAKDOWN:
            return HmvSection.BREAKDOWN
        if self._section in {HmvSection.DROP, HmvSection.PRE_DROP}:
            return HmvSection.BREAKDOWN if snapshot.energy < 0.24 else HmvSection.NORMAL
        return HmvSection.NORMAL

    @staticmethod
    def _make_directive(snapshot: AudioSnapshot, section: HmvSection) -> PerformanceDirective:
        if section is HmvSection.DROP:
            return PerformanceDirective(
                section=section,
                master_intensity=2.0,
                effect_multipliers={
                    "kick_pulse": 1.25,
                    "outline": 1.10,
                    "glow": 1.15,
                    "bass_shockwave": 1.50,
                    "rgb_glitch": 1.20,
                    "particle_burst": 1.35,
                    "warp_tunnel": 1.20,
                    "energy_aura": 1.20,
                },
                transition_sync="bar",
                reason="drop",
            )
        if section is HmvSection.PRE_DROP:
            return PerformanceDirective(
                section=section,
                master_intensity=1.35,
                effect_multipliers={"outline": 1.15, "spectrum": 1.20,
                                    "laser_sweep": 1.10, "energy_ring": 1.10},
                transition_sync="bar",
                reason="pre_drop",
            )
        if section is HmvSection.BUILD_UP:
            return PerformanceDirective(
                section=section,
                master_intensity=1.10 + snapshot.section_strength * 0.25,
                effect_multipliers={"beat_zoom": 1.10, "spectrum": 1.15,
                                    "particle_burst": 1.10, "laser_sweep": 1.10},
                transition_sync="beat",
                reason="build_up",
            )
        if section is HmvSection.BREAKDOWN:
            return PerformanceDirective(
                section=section,
                master_intensity=0.80,
                effect_multipliers={"outline": 0.85, "glow": 0.90,
                                    "line_ripple": 0.85, "energy_aura": 1.05},
                transition_sync="beat",
                reason="breakdown",
            )
        return PerformanceDirective(
            section=HmvSection.NORMAL,
            master_intensity=1.0,
            transition_sync="beat",
            reason="normal",
        )
