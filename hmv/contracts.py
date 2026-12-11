from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum, IntEnum
from types import MappingProxyType
from typing import Mapping


def _clamp(value: float, low: float, high: float) -> float:
    v = float(value)
    if v != v:  # NaN は安全側（low）へ倒す（従来は high になっていた）
        return low
    return max(low, min(high, v))


class HmvSection(str, Enum):
    NORMAL = "normal"
    BUILD_UP = "build_up"
    PRE_DROP = "pre_drop"
    DROP = "drop"
    BREAKDOWN = "breakdown"


class MusicEventKind(str, Enum):
    KICK = "kick"
    BEAT = "beat"
    DOWNBEAT = "downbeat"
    ONSET = "onset"
    BUILD_UP = "build_up"
    DROP = "drop"
    BREAKDOWN = "breakdown"


SPECTRUM_BIN_COUNT = 24
PULSE_ORIGINS = ("center", "top", "bottom", "left", "right")
SPOTLIGHT_DIRECTIONS = ("top", "bottom", "both")
SMOKE_MODES = ("burst", "drift", "both")

# [v2.43.55] V45 #4: one continuous hue turn every 10 s (the old outline
# palette was 4 discrete colors on a 24 s staircase).
OUTLINE_HUE_PERIOD_S = 10.0


def outline_hue(elapsed: float) -> float:
    return (max(0.0, float(elapsed)) / OUTLINE_HUE_PERIOD_S) % 1.0


def hue_rgb(hue: float) -> tuple[float, float, float]:
    """Fully saturated HSV hue (0..1) -> RGB (0..1), pure python."""
    h = (float(hue) % 1.0) * 6.0
    index = int(h)
    f = h - index
    q = 1.0 - f
    return (
        (1.0, f, 0.0), (q, 1.0, 0.0), (0.0, 1.0, f),
        (0.0, q, 1.0), (f, 0.0, 1.0), (1.0, 0.0, q),
    )[index % 6]


def normalize_smoke_mode(value: object) -> str:
    mode = str(value or "both").strip().lower()
    return mode if mode in SMOKE_MODES else "both"


def normalize_spotlight_direction(value: object) -> str:
    direction = str(value or "top").strip().lower()
    return direction if direction in SPOTLIGHT_DIRECTIONS else "top"


def spotlight_cones(elapsed: float, beat: int, direction: object,
                    count: int = 3) -> tuple[tuple[float, float, float, float], ...]:
    """[v2.43.46] V31 #4: deterministic cone geometry shared by CPU/GPU.

    Returns (source_x, source_y, focus_x, focus_y) in display fractions
    (x: 0..1 left→right, y: 0..1 top→bottom). The source sits on the edge
    selected by ``direction``; the focus drifts slowly and jumps with the
    beat, so each cone aims at a point of the image instead of radiating
    straight down.

    [v2.43.55] V45 #6: the pivot is FIXED per cone, like moving_light's
    fixtures - only the focus moves (no beat-phase jump on the pivot).
    """
    mode = normalize_spotlight_direction(direction)
    t = max(0.0, float(elapsed))
    b = float(max(0, int(beat)))
    total = max(1, min(4, int(count)))
    cones = []
    for index in range(total):
        focus_x = 0.5 + 0.30 * math.sin(t * 0.50 + index * 2.10 + b * 0.35)
        focus_y = 0.5 + 0.22 * math.sin(t * 0.72 + 1.10 + index * 1.70 + b * 0.22)
        source_x = (index + 1.0) / (total + 1.0)
        if mode == "bottom":
            source_y = 1.0
        elif mode == "both":
            source_y = 0.0 if index % 2 == 0 else 1.0
        else:
            source_y = 0.0
        cones.append((source_x, source_y, focus_x, focus_y))
    return tuple(cones)


# [v2.43.58] V48 #7: laser_sweep radial geometry shared by CPU/GPU.
# Centers (2-3) are re-placed per bar via a deterministic hash of the bar
# index; beams (4-5 per center) rotate slowly and continuously (no
# per-bar angle jump): the base angle and speed are fixed per center
# slot, only the center placement/count changes on bar boundaries.
LASER_RADIAL_MAX_BEAMS = 15


def _hash01(a: float, b: float, c: float = 0.0) -> float:
    x = math.sin(a * 127.1 + b * 311.7 + c * 74.7) * 43758.5453
    return x - math.floor(x)


def laser_radial_beams(elapsed: float, bar_index: int) -> tuple[tuple[float, float, float], ...]:
    """Returns (center_x, center_y, angle_radians) per beam in display
    fractions (x: 0..1 left->right, y: 0..1 top->bottom, angle measured
    clockwise from +x in that y-down space), at most 15 beams."""
    t = max(0.0, float(elapsed))
    bar = max(0, int(bar_index))
    center_count = 2 + int(_hash01(bar, 11.3) * 2.0)  # 2 or 3
    beams = []
    for ci in range(center_count):
        cx = 0.18 + 0.64 * _hash01(bar, ci * 3.1 + 1.7)
        cy = 0.18 + 0.64 * _hash01(bar + 57, ci * 5.3 + 2.9)
        per = 4 + int(_hash01(bar, ci * 7.7 + 4.1) * 2.0)  # 4 or 5
        direction = 1.0 if ci % 2 == 0 else -1.0
        speed = direction * (0.20 + 0.10 * _hash01(ci, 9.4))
        base = _hash01(ci, 3.3) * math.tau
        for bi in range(per):
            jitter = (_hash01(ci * 13.1, bi * 7.3) - 0.5) * 0.35
            angle = base + t * speed + bi * math.tau / per + jitter
            beams.append((cx, cy, angle))
    return tuple(beams[:LASER_RADIAL_MAX_BEAMS])


def normalize_pulse_origin(value: object) -> str:
    origin = str(value or "center").strip().lower()
    return origin if origin in PULSE_ORIGINS else "center"


def pulse_origin_xy(width: float, height: float, value: object) -> tuple[float, float]:
    origin = normalize_pulse_origin(value)
    x = 0.0 if origin == "left" else width if origin == "right" else width * 0.5
    y = 0.0 if origin == "top" else height if origin == "bottom" else height * 0.5
    return x, y


class SlideDirection(IntEnum):
    PREVIOUS = -1
    NEXT = 1


class SlideLoadState(str, Enum):
    IDLE = "idle"
    LOADING = "loading"
    READY = "ready"
    DISPLAYING = "displaying"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class AudioSnapshot:
    position_ms: int = 0
    duration_ms: int = 0
    playing: bool = False
    speed: float = 1.0
    rms: float = 0.0
    sub_bass: float = 0.0
    bass: float = 0.0
    mid: float = 0.0
    high: float = 0.0
    spectrum: tuple[float, ...] = ()
    onset: float = 0.0
    beat: float = 0.0
    bpm: float = 0.0
    beat_index: int = -1
    bar_index: int = -1
    beat_phase: float = 0.0
    bar_phase: float = 0.0
    section: HmvSection = HmvSection.NORMAL
    section_strength: float = 0.0
    drop_intensity: float = 0.0
    timestamp_monotonic: float = 0.0

    def __post_init__(self) -> None:
        duration = max(0, int(self.duration_ms))
        object.__setattr__(self, "duration_ms", duration)
        object.__setattr__(self, "position_ms", max(0, min(duration, int(self.position_ms))))
        object.__setattr__(self, "speed", _clamp(self.speed, 0.25, 4.0))
        for name in ("rms", "sub_bass", "bass", "mid", "high", "onset", "beat",
                     "section_strength", "drop_intensity"):
            object.__setattr__(self, name, _clamp(getattr(self, name), 0.0, 1.0))
        object.__setattr__(self, "spectrum", tuple(_clamp(value, 0.0, 1.0)
                                                   for value in self.spectrum))
        object.__setattr__(self, "bpm", _clamp(self.bpm, 0.0, 300.0))
        object.__setattr__(self, "beat_index", max(-1, int(self.beat_index)))
        object.__setattr__(self, "bar_index", max(-1, int(self.bar_index)))
        object.__setattr__(self, "beat_phase", _clamp(self.beat_phase, 0.0, 1.0))
        object.__setattr__(self, "bar_phase", _clamp(self.bar_phase, 0.0, 1.0))
        object.__setattr__(self, "timestamp_monotonic", max(0.0, float(self.timestamp_monotonic)))
        if not isinstance(self.section, HmvSection):
            object.__setattr__(self, "section", HmvSection.NORMAL)

    @property
    def energy(self) -> float:
        return _clamp(self.rms * 0.30 + self.sub_bass * 0.22 + self.bass * 0.22
                      + self.mid * 0.14 + self.high * 0.07 + self.onset * 0.05, 0.0, 1.0)

    @property
    def is_drop(self) -> bool:
        return self.section is HmvSection.DROP


@dataclass(frozen=True, slots=True)
class MusicEvent:
    kind: MusicEventKind
    position_ms: int = 0
    strength: float = 1.0
    beat_index: int = -1
    bar_index: int = -1
    section: HmvSection = HmvSection.NORMAL

    def __post_init__(self) -> None:
        if not isinstance(self.kind, MusicEventKind):
            object.__setattr__(self, "kind", MusicEventKind.ONSET)
        if not isinstance(self.section, HmvSection):
            object.__setattr__(self, "section", HmvSection.NORMAL)
        object.__setattr__(self, "position_ms", max(0, int(self.position_ms)))
        object.__setattr__(self, "strength", _clamp(self.strength, 0.0, 1.0))
        object.__setattr__(self, "beat_index", max(-1, int(self.beat_index)))
        object.__setattr__(self, "bar_index", max(-1, int(self.bar_index)))


@dataclass(frozen=True, slots=True)
class EffectSpec:
    key: str
    config_key: str
    label: str
    category: str
    default_enabled: bool = True
    default_strength: int = 100
    legacy_config_keys: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.key or not self.config_key or not self.label:
            raise ValueError("effect key, config_key and label are required")
        if self.category not in {"existing", "p1", "p2"}:
            raise ValueError(f"unknown effect category: {self.category}")
        object.__setattr__(self, "default_strength", max(0, min(200, int(self.default_strength))))


EFFECT_SPECS: tuple[EffectSpec, ...] = (
    EffectSpec("kick_pulse", "ss_reactive_pulse", "Kick同期パルス", "existing"),
    EffectSpec("outline", "ss_reactive_outline", "ネオン輪郭", "existing"),
    EffectSpec("glow", "ss_reactive_glow", "発光", "existing"),
    EffectSpec("beat_zoom", "ss_reactive_zoom", "拍ズーム", "existing"),
    EffectSpec("line_ripple", "ss_reactive_line_ripple", "ライン波紋", "existing",
               legacy_config_keys=("ss_reactive_ripple",)),
    EffectSpec("distortion_ripple", "ss_reactive_distortion_ripple", "歪み波紋", "existing",
               legacy_config_keys=("ss_reactive_ripple",)),
    EffectSpec("particles", "ss_reactive_particles", "パーティクル", "existing", False),
    EffectSpec("flash", "ss_reactive_flash", "安全フラッシュ", "existing", False),
    EffectSpec("color_rotation", "ss_reactive_color_rotation", "EDMカラー切替", "existing",
               legacy_config_keys=("ss_reactive_edm",)),
    EffectSpec("bass_shockwave", "ss_reactive_bass_shockwave", "低域衝撃波", "p1"),
    EffectSpec("rgb_glitch", "ss_reactive_rgb_glitch", "RGBグリッチ", "p1", False),
    EffectSpec("spectrum", "ss_reactive_spectrum", "音声スペクトラム", "p1", False),
    EffectSpec("particle_burst", "ss_reactive_particle_burst", "パーティクルバースト", "p1"),
    EffectSpec("laser_sweep", "ss_reactive_laser_sweep", "レーザースイープ", "p1", False),
    EffectSpec("warp_tunnel", "ss_reactive_warp_tunnel", "ワープトンネル", "p1", False),
    EffectSpec("energy_ring", "ss_reactive_energy_ring", "エネルギーリング", "p2"),
    EffectSpec("electric_arc", "ss_reactive_electric_arc", "放電アーク", "p2", False),
    EffectSpec("prism_distortion", "ss_reactive_prism_distortion", "プリズム歪み", "p2", False),
    EffectSpec("vortex", "ss_reactive_vortex", "渦", "p2", False),
    EffectSpec("scanline", "ss_reactive_scanline", "走査線", "p2", False),
    EffectSpec("energy_aura", "ss_reactive_energy_aura", "エネルギーオーラ", "p2"),
    EffectSpec("beat_flash", "ss_reactive_beat_flash", "拍フラッシュ", "p2", False),
    EffectSpec("spotlight_laser", "ss_reactive_spotlight_laser", "スポットライトレーザー", "p2", False),
    EffectSpec("screen_split", "ss_reactive_screen_split", "画面分割", "p1", False),
    EffectSpec("smoke", "ss_reactive_smoke", "スモーク", "p1", False),
    EffectSpec("moving_light", "ss_reactive_moving_light", "ムービングライト", "p2", False),
    EffectSpec("laser_curtain", "ss_reactive_laser_curtain", "レーザーカーテン", "p2", False),
    # [v2.43.49] V38 D: kaleidoscope removed (40 -> 39 effects).
    EffectSpec("flare_burst", "ss_reactive_flare_burst", "レンズフレアバースト", "p2", False),
    EffectSpec("liquid_metal", "ss_reactive_liquid_metal", "リキッドメタル", "p2", False),
    EffectSpec("pixel_sort", "ss_reactive_pixel_sort", "ピクセルソート", "p2", False),
    EffectSpec("color_liquid", "ss_reactive_color_liquid", "カラーリキッド", "p2", False),
    EffectSpec("motion_echo", "ss_reactive_motion_echo", "モーションエコー", "p2", False),
    EffectSpec("confetti", "ss_reactive_confetti", "コンフェッティ", "p2", False),
    EffectSpec("spark_shower", "ss_reactive_spark_shower", "スパークシャワー", "p2", False),
    EffectSpec("wireframe_space", "ss_reactive_wireframe_space", "ワイヤーフレーム空間", "p2", False),
    EffectSpec("plasma_burst", "ss_reactive_plasma_burst", "プラズマ爆発", "p2", False),
    EffectSpec("audio_ring", "ss_reactive_audio_ring", "オーディオリング", "p2", False),
    EffectSpec("time_stop", "ss_reactive_time_stop", "タイムストップ", "p2", False),
    EffectSpec("beat_shock", "ss_reactive_beat_shock", "ビートショック", "p2", False),
)
EFFECT_SPEC_BY_KEY: Mapping[str, EffectSpec] = MappingProxyType(
    {spec.key: spec for spec in EFFECT_SPECS})

# [v2.43.50] V38 Part5 R: the single category definition shared by the
# rotation/DJ selection, the settings UI and the FX dropdown. Every
# effect belongs to exactly one category; rotation shows at most one
# effect per category at a time.
EFFECT_CATEGORIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("拡大・パルス", ("kick_pulse", "beat_zoom", "beat_shock")),
    ("歪み・変形", ("distortion_ripple", "warp_tunnel", "prism_distortion",
                    "vortex", "liquid_metal", "pixel_sort")),
    ("色・干渉", ("rgb_glitch", "color_rotation", "color_liquid", "scanline")),
    ("発光・輪郭", ("outline", "glow", "flash", "beat_flash", "energy_aura",
                   "flare_burst", "plasma_burst")),
    ("波形・リング", ("line_ripple", "bass_shockwave", "energy_ring",
                     "audio_ring", "spectrum")),
    ("光線", ("laser_sweep", "spotlight_laser", "laser_curtain",
             "moving_light", "electric_arc")),
    ("粒子", ("particles", "particle_burst", "confetti", "spark_shower")),
    ("残像・時間", ("motion_echo", "time_stop")),
    ("空間・分割", ("screen_split", "wireframe_space")),
    ("雰囲気", ("smoke",)),
)
EFFECT_CATEGORY_BY_KEY: Mapping[str, str] = MappingProxyType(
    {key: label for label, keys in EFFECT_CATEGORIES for key in keys})


def effect_category(key: str) -> str:
    """Category label for an effect key ('' when uncategorised)."""
    return EFFECT_CATEGORY_BY_KEY.get(key, "")


@dataclass(frozen=True, slots=True)
class EffectContext:
    snapshot: AudioSnapshot = field(default_factory=AudioSnapshot)
    elapsed_ms: float = 0.0
    intensity: float = 1.0
    # [v2.43.50] V38 Part5 T: overall strength multiplier (0.0-2.0;
    # falls back to the ss_overall_strength setting percent / 100 in
    # the app path). Individual strengths are untouched.
    overall_strength: float = 1.0
    viewport_width: int = 0
    viewport_height: int = 0
    device_pixel_ratio: float = 1.0
    enabled: Mapping[str, bool] = field(default_factory=dict)
    strengths: Mapping[str, float] = field(default_factory=dict)
    sequence_mode: bool = False
    sequence_index: int = 0
    pulse_origin: str = "center"
    spotlight_direction: str = "top"
    smoke_mode: str = "both"
    suppress_beat_events: bool = False
    suppress_beat_zoom: bool = False
    beat_pulse_active: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "elapsed_ms", max(0.0, float(self.elapsed_ms)))
        object.__setattr__(self, "intensity", _clamp(self.intensity, 0.0, 2.0))
        object.__setattr__(self, "overall_strength",
                           _clamp(self.overall_strength, 0.0, 2.0))
        object.__setattr__(self, "viewport_width", max(0, int(self.viewport_width)))
        object.__setattr__(self, "viewport_height", max(0, int(self.viewport_height)))
        object.__setattr__(self, "device_pixel_ratio", _clamp(self.device_pixel_ratio, 0.5, 4.0))
        object.__setattr__(self, "enabled", MappingProxyType(dict(self.enabled)))
        object.__setattr__(self, "strengths", MappingProxyType(dict(self.strengths)))
        object.__setattr__(self, "sequence_index", max(0, int(self.sequence_index)))
        object.__setattr__(self, "pulse_origin", normalize_pulse_origin(self.pulse_origin))
        object.__setattr__(self, "spotlight_direction",
                           normalize_spotlight_direction(self.spotlight_direction))
        object.__setattr__(self, "smoke_mode", normalize_smoke_mode(self.smoke_mode))

    def effect_enabled(self, key: str) -> bool:
        spec = EFFECT_SPEC_BY_KEY.get(key)
        default = spec.default_enabled if spec is not None else False
        enabled = bool(self.enabled.get(key, default))
        if not enabled or not self.sequence_mode:
            return enabled
        checked = [candidate.key for candidate in EFFECT_SPECS
                   if bool(self.enabled.get(candidate.key, candidate.default_enabled))]
        return bool(checked) and key == checked[self.sequence_index % len(checked)]

    def strength(self, key: str) -> float:
        spec = EFFECT_SPEC_BY_KEY.get(key)
        default = spec.default_strength if spec is not None else 100
        return _clamp(self.strengths.get(key, default), 0.0, 200.0)

    def scaled_strength(self, key: str) -> float:
        # [v2.43.50] V38 Part5 T: final strength = intensity x overall
        # x the per-effect setting (individual settings unchanged).
        return _clamp(self.intensity * self.overall_strength
                      * self.strength(key) / 100.0, 0.0, 4.0)


@dataclass(frozen=True, slots=True)
class SlideSource:
    path: str
    metadata: Mapping[str, object] = field(default_factory=dict)
    safety: str = "unknown"
    width: int = 0
    height: int = 0

    def __post_init__(self) -> None:
        if not self.path:
            raise ValueError("slide path is required")
        if self.safety not in {"sfw", "nsfw", "unknown"}:
            object.__setattr__(self, "safety", "unknown")
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))
        object.__setattr__(self, "width", max(0, int(self.width)))
        object.__setattr__(self, "height", max(0, int(self.height)))


@dataclass(frozen=True, slots=True)
class SlidePlan:
    sources: tuple[SlideSource, ...] = ()
    generation: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "sources", tuple(self.sources))
        object.__setattr__(self, "generation", max(0, int(self.generation)))

    @property
    def paths(self) -> tuple[str, ...]:
        return tuple(source.path for source in self.sources)

    def __len__(self) -> int:
        return len(self.sources)


@dataclass(frozen=True, slots=True)
class InitStageSpec:
    key: str
    label: str
    weight: float = 1.0

    def __post_init__(self) -> None:
        if not self.key or not self.label:
            raise ValueError("stage key and label are required")
        object.__setattr__(self, "weight", max(0.0, float(self.weight)))


@dataclass(frozen=True, slots=True)
class ProgressUpdate:
    stage: str
    completed: float = 0.0
    total: float = 0.0
    message: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "completed", max(0.0, float(self.completed)))
        object.__setattr__(self, "total", max(0.0, float(self.total)))

    @property
    def fraction(self) -> float:
        if self.total <= 0.0:
            return 1.0
        return _clamp(self.completed / self.total, 0.0, 1.0)
