"""Adapter from EffectContext to GPU shader parameters.

Mirrors the envelope state machine of the CPU layer (hmv/effects.py
HmvEffectLayer._process_events and the P2 renderer) for the effects
that the GPU pipeline implements, and converts the result into
GpuFxParams. Keeping the formulas in one place here means the CPU and
GPU paths react to the same events with the same timing; any formula
change in the CPU layer must be mirrored here (and vice versa).

GPU_EFFECT_KEYS is the app-facing set (what FullViewer's path decision
accepts): all 19 effects the GPU pipeline implements (Phase 1 + Phase 2).
PHASE2_EFFECT_KEYS names the 8 graphic effects added in Phase 2A and
enabled for the app in Phase 2B; it stays as a subset of
GPU_EFFECT_KEYS for the Phase 2 harness and tests.
PHASE3_EFFECT_KEYS names the last 3 effects (particles, particle_burst,
electric_arc) added in Phase 3A and enabled for the app in Phase 3B;
it stays as a subset of GPU_EFFECT_KEYS for the Phase 3 harness and
tests. With this, all 22 effects are GPU-implemented.
"""
from __future__ import annotations

import math
import random
from typing import Iterable

from hmv.contracts import (
    EffectContext,
    HmvSection,
    MusicEvent,
    MusicEventKind,
    hue_rgb,
    laser_radial_beams,
    normalize_pulse_origin,
    outline_hue,
    spotlight_cones,
)
from hmv.gpu_effects import GpuFxParams

GPU_EFFECT_KEYS = (
    "kick_pulse", "beat_zoom", "distortion_ripple", "vortex",
    "warp_tunnel", "rgb_glitch", "prism_distortion", "color_rotation",
    "glow", "flash", "beat_flash",
    "outline", "line_ripple", "bass_shockwave", "spectrum",
    "laser_sweep", "energy_ring", "scanline", "energy_aura",
    "particles", "particle_burst", "electric_arc", "spotlight_laser",
    "screen_split", "smoke",
    "moving_light", "laser_curtain", "flare_burst",  # [v2.43.49] V38 D: kaleidoscope removed
    "liquid_metal", "pixel_sort", "color_liquid", "motion_echo",
    "confetti", "spark_shower", "wireframe_space", "plasma_burst",
    "audio_ring", "time_stop", "beat_shock",
)

# The Phase 2A graphic effects, kept as a named subset (the Phase 2
# harness and tests iterate it). Since Phase 2B these are also part of
# GPU_EFFECT_KEYS above.
PHASE2_EFFECT_KEYS = (
    "outline", "line_ripple", "bass_shockwave", "spectrum",
    "laser_sweep", "energy_ring", "scanline", "energy_aura",
)

# The Phase 3A effects. Since Phase 3B these are also part of
# GPU_EFFECT_KEYS above.
PHASE3_EFFECT_KEYS = (
    "particles", "particle_burst", "electric_arc",
)

_ALL_KEYS = GPU_EFFECT_KEYS + PHASE3_EFFECT_KEYS

_MAX_PARTICLES = 96

_SPECTRUM_BIN_COUNT = 24
_LINE_RIPPLE_LIFE_S = 0.88
_SHOCKWAVE_LIFE_S = 0.72
_AURA_COLOR = (55 / 255.0, 225 / 255.0, 1.0)

_NEON_STOPS = (
    (72, 225, 255),
    (125, 115, 255),
    (255, 82, 214),
    (112, 255, 218),
)

_MAX_FLASH_OPACITY = 0.12
_MIN_FLASH_INTERVAL_S = 0.50
_KICK_ONSET_REFRACTORY_S = 0.20
_MAX_IMAGE_SCALE = 1.12
_DISTORTION_LIFE_S = 0.92

# [v2.43.32] 渦（vortex）は旧実装が角度を加算し続けたため、スライドを流すほど
# ねじれが強くなり最終的に画像が崩れて見えた。位相を 0..2π で循環させ、
# 中心での最大ねじれ角と強度を固定して「一定の渦」に収める。
_VORTEX_PHASE_RATE = 1.1        # 位相の進行速度 (rad/s)
_VORTEX_MAX_TWIST = 0.85        # 中心での最大ねじれ角 (rad ≒ 49°)
_VORTEX_STRENGTH_SCALE = 0.55   # 旧 1.0 相当から弱める


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def _neon_color(t: float) -> tuple:
    """Same 4-stop palette interpolation as hmv.effects._neon_color."""
    pos = (t % 1.0) * (len(_NEON_STOPS) - 1)
    idx = min(int(pos), len(_NEON_STOPS) - 2)
    frac = pos - idx
    a, b = _NEON_STOPS[idx], _NEON_STOPS[idx + 1]
    return tuple((a[i] + (b[i] - a[i]) * frac) / 255.0 for i in range(3))


def _origin_uv(value: object) -> tuple:
    """Pulse origin as shader UV (displayed top is v=1 after the
    vertically mirrored texture upload in ShaderEffectView)."""
    origin = normalize_pulse_origin(value)
    x = 0.0 if origin == "left" else 1.0 if origin == "right" else 0.5
    y = 1.0 if origin == "top" else 0.0 if origin == "bottom" else 0.5
    return (x, y)


class GpuFxAdapter:
    """Stateful converter: one instance per viewer, fed once per frame."""

    def __init__(self) -> None:
        self._beat_pulse_scale = 1.0
        self.reset()

    # ------------------------------------------------------------- public
    def set_beat_pulse_scale(self, scale: float) -> None:
        self._beat_pulse_scale = max(0.05, float(scale))

    def beat_pulse_scale(self) -> float:
        return self._beat_pulse_scale

    def reset_vortex(self) -> None:
        """[v2.43.32] 画像切替時に渦の位相を先頭へ戻す。

        渦は位相を循環させて上限内に収めているが、スライドごとに 0 から
        始めた方が「切替のたびに巻き直す」見え方になり、前の画像の渦が
        残って崩れて見えるのを防げる。
        """
        self._vortex_phase = 0.0

    def reset(self) -> None:
        self._elapsed = 0.0
        self._kick_env = 0.0
        self._beat_env = 0.0
        self._bar_env = 0.0
        self._glitch_burst = 0.0
        self._glitch_level = 0.0
        self._glitch_phase = 0.0
        self._flash_env = 0.0
        self._last_flash_time = -10.0
        self._beat_flash_energy = 0.0
        self._laser_pulse = 0.0
        self._line_ripples: list = []   # [age, strength, radius_offset]
        self._shockwaves: list = []     # [age, strength, radius_offset]
        self._spectrum_levels: list = [0.0] * _SPECTRUM_BIN_COUNT
        self._spectrum_was_active = False
        self._distortions: list = []  # [age, strength]
        self._palette_index = 0
        self._tunnel_phase = 0.0
        self._vortex_phase = 0.0
        self._last_beat_index = -1
        self._last_bar_index = -1
        self._last_section = None
        self._fallback_kick_armed = True
        self._last_fallback_kick = -10.0
        self._last_onset_kick = -10.0
        self._last_kick_trigger_s = -10.0
        self._last_kick_beat_index = -2
        self._previous_onset = 0.0
        self._previous_low = 0.0
        # [v2.43.49] V38 I: clear the freeze state on reset.
        self._tstop_clock = 0.0
        self._tstop_start = -10.0
        self._tstop_last_start = -10.0
        self._tstop_dur = 0.0
        self._tstop_held = None
        self._frozen = False
        self._context: EffectContext | None = None
        self._arc_energy = 0.0
        # [v2.43.54] V44 M24: 遅延生成されていた状態も全て初期化する。
        self._arc_y = 0.5
        self._arc_angle = 0.0
        self._arc_lines_state: list = []   # [v2.43.58] V48 #5: (y, angle, delay, seed) x3
        self._arc_age = 99.0
        self._outline_echoes: list = []
        self._line_env = 0.0
        self._flares: list = []
        self._echo_last_reset = -10.0
        self._particles: list = []  # [kind, age, life, x, y, vx, vy,
                                    #  gravity, strength, size, color]
        self._rng = random.Random(0x484D56)

    def update(
        self,
        context: EffectContext,
        events: Iterable[MusicEvent] = (),
        dt_ms: float = 16.0,
    ) -> GpuFxParams:
        self._context = context
        dt = max(0.0, float(dt_ms)) / 1000.0
        event_list = tuple(events or ())
        active = {
            key: bool(context.effect_enabled(key)
                      and context.scaled_strength(key) > 0.0)
            for key in _ALL_KEYS
        }
        # [v2.43.49] V38 I: time_stop freeze. The hold runs on a real
        # clock; while held, _elapsed (every effect phase) stands still
        # and particles age by 0 - the frame visibly stops, then resumes
        # on the beat. Cooldown 6 s from the trigger, as before.
        self._tstop_clock = getattr(self, "_tstop_clock", 0.0) + dt
        self._tstop_held = None
        if active.get("time_stop"):
            snapshot0 = context.snapshot
            if (snapshot0.is_drop
                    and self._tstop_clock
                    - getattr(self, "_tstop_last_start", -10.0) > 6.0):
                self._tstop_last_start = self._tstop_clock
                self._tstop_start = self._tstop_clock
                self._tstop_dur = max(
                    0.7, min(2.0, 120.0 / max(60.0, snapshot0.bpm or 120.0)))
            start = getattr(self, "_tstop_start", -10.0)
            held = self._tstop_clock - start
            if held < getattr(self, "_tstop_dur", 0.0):
                self._tstop_held = held
        self._frozen = self._tstop_held is not None
        if not self._frozen:
            self._elapsed += dt
        # [v2.43.54] V44 M25: 凍結中はエンベロープ減衰・粒子の加齢も止める。
        # CPU 経路（dt_eff=0 を全体に渡す）と挙動を揃える。
        dt_eff = 0.0 if self._frozen else dt
        visual_count = sum(active.values())
        guard = 1.0 / (1.0 + 0.10 * max(0, visual_count - 4))
        if visual_count >= 8:
            guard *= 1.0 - 0.18 * context.snapshot.drop_intensity
        guard = _clamp(guard, 0.80, 1.0)
        strengths = self._process_events(context, event_list, dt_eff, active,
                                         guard)
        return self._build_params(context, active, guard, strengths, dt_eff)

    # ------------------------------------------------------------- events
    def _response(self, key: str) -> float:
        context = self._context
        if context is None or not context.effect_enabled(key):
            return 0.0
        return 1.0 - math.exp(-3.0 * context.scaled_strength(key))

    def _process_events(self, context, events, dt, active, guard) -> dict:
        """Mirror of HmvEffectLayer._process_events (GPU-relevant parts)."""
        snapshot = context.snapshot
        strengths = {kind: 0.0 for kind in MusicEventKind}
        for event in events:
            strengths[event.kind] = max(strengths[event.kind], event.strength)

        if context.suppress_beat_events:
            strengths[MusicEventKind.BEAT] = 0.0
            strengths[MusicEventKind.DOWNBEAT] = 0.0
        beat_index = snapshot.beat_index
        bar_index = snapshot.bar_index
        beat_changed = beat_index >= 0 and beat_index != self._last_beat_index
        bar_changed = bar_index >= 0 and bar_index != self._last_bar_index
        if (snapshot.playing and beat_changed and not context.suppress_beat_events
                and not (strengths[MusicEventKind.BEAT]
                         or strengths[MusicEventKind.DOWNBEAT])):
            strengths[MusicEventKind.BEAT] = max(0.55, snapshot.beat)
            if bar_changed or beat_index % 4 == 0:
                strengths[MusicEventKind.DOWNBEAT] = max(0.7, snapshot.beat)
        if (snapshot.playing and bar_changed and not context.suppress_beat_events
                and not strengths[MusicEventKind.DOWNBEAT]):
            strengths[MusicEventKind.DOWNBEAT] = max(0.65, snapshot.beat)
        if snapshot.is_drop and self._last_section is not HmvSection.DROP:
            strengths[MusicEventKind.DROP] = max(
                strengths[MusicEventKind.DROP],
                0.75 + snapshot.drop_intensity * 0.25)

        low = max(snapshot.sub_bass, snapshot.bass)
        same_beat = (snapshot.beat_index >= 0
                     and snapshot.beat_index == self._last_kick_beat_index)
        if low < 0.20:
            self._fallback_kick_armed = True
        if strengths[MusicEventKind.KICK] > 0:
            self._fallback_kick_armed = False
        elif strengths[MusicEventKind.ONSET] >= 0.30:
            self._last_onset_kick = self._elapsed
            self._fallback_kick_armed = False
        elif (snapshot.playing and self._fallback_kick_armed
              and not context.beat_pulse_active and not same_beat):
            onset_kick = (snapshot.onset > max(0.30, self._previous_onset + 0.08)
                          and low > 0.26)
            bass_kick = low > max(0.42, self._previous_low + 0.12)
            if ((onset_kick or bass_kick)
                    and self._elapsed - self._last_fallback_kick > 0.18
                    and self._elapsed - self._last_onset_kick > 0.18):
                strengths[MusicEventKind.KICK] = _clamp(
                    low * 0.65 + snapshot.onset * 0.35)
                self._last_fallback_kick = self._elapsed
                self._fallback_kick_armed = False

        kick = strengths[MusicEventKind.KICK]
        onset = strengths[MusicEventKind.ONSET]
        # ONSET sharing (wave 12) must not manufacture a second pulse in the
        # same beat.  A KICK is always honoured immediately (never gated
        # here); only the ONSET-as-kick merge is de-duplicated.  The 200 ms
        # window handles the other detector's lag, and the beat-index guard
        # stops a later off-beat onset in a beat that already pulsed.
        if (onset >= 0.30
                and not same_beat
                and self._elapsed - self._last_kick_trigger_s
                >= _KICK_ONSET_REFRACTORY_S):
            kick = max(kick, onset)
        if kick > 0.0:
            self._last_kick_trigger_s = self._elapsed
            if beat_index >= 0:
                self._last_kick_beat_index = beat_index
        beat = strengths[MusicEventKind.BEAT]
        downbeat = strengths[MusicEventKind.DOWNBEAT]
        drop_event = strengths[MusicEventKind.DROP]
        bar = max(downbeat, drop_event)
        self._kick_env = max(self._kick_env * math.exp(-dt / 0.12), kick)
        beat_phase = (snapshot.beat * math.exp(-snapshot.beat_phase * 5.0)
                      if snapshot.playing and not context.suppress_beat_events
                      else 0.0)
        bar_phase = (snapshot.beat * math.exp(-snapshot.bar_phase * 5.0)
                     if snapshot.playing and not context.suppress_beat_events
                     else 0.0)
        self._beat_env = max(
            self._beat_env * math.exp(-dt / 0.16), beat, beat_phase * 0.75)
        self._bar_env = max(
            self._bar_env * math.exp(-dt / 0.26), bar, bar_phase * 0.55)
        self._laser_pulse = max(
            self._laser_pulse * math.exp(-dt / 0.20), beat, downbeat)
        self._glitch_burst = max(
            self._glitch_burst * math.exp(-dt / 0.11), onset, drop_event)
        flash_trigger = max(kick, downbeat, drop_event)
        if (flash_trigger > 0.35
                and self._elapsed - self._last_flash_time >= _MIN_FLASH_INTERVAL_S):
            self._last_flash_time = self._elapsed
        else:
            flash_trigger = 0.0
        self._flash_env = max(
            self._flash_env * math.exp(-dt / 0.09), flash_trigger)

        if active["distortion_ripple"] and bar > 0.0:
            if len(self._distortions) >= 3:
                self._distortions.pop(0)
            self._distortions.append([0.0, bar])
        if active["bass_shockwave"] and max(kick, downbeat, drop_event) > 0.0:
            self._spawn_ripple(
                self._shockwaves, max(kick, downbeat, drop_event), 6)
        if active["particles"] and beat > 0.0:
            self._spawn_particles(beat, burst=False, guard=guard)
        burst_trigger = max(drop_event, downbeat,
                            kick if not drop_event else 0.0, onset)
        if active["particle_burst"] and burst_trigger > 0.0:
            self._spawn_particles(burst_trigger, burst=True, guard=guard)
        # [v2.43.46] V32: confetti on kicks/downbeats, sparks on transients.
        if active["confetti"] and max(kick, downbeat) > 0.0:
            self._spawn_particles(max(kick, downbeat), burst=True, guard=guard,
                                  kind="confetti")
        if active["spark_shower"] and max(onset, kick, drop_event) > 0.0:
            self._spawn_particles(max(onset, kick, drop_event), burst=True,
                                  guard=guard, kind="spark")
        if active["color_rotation"] and bar > 0.0:
            self._palette_index = (self._palette_index + 1) % 4
        if active["warp_tunnel"] and downbeat > 0.0:
            self._tunnel_phase = 0.0
        self._last_beat_index = beat_index
        self._last_bar_index = bar_index
        self._last_section = snapshot.section
        self._previous_onset = snapshot.onset
        self._previous_low = low
        return strengths

    @staticmethod
    def _spawn_ripple(states: list, strength: float, cap: int) -> None:
        """Mirror of _spawn_ripple: main wave + companion at 45%."""
        if len(states) >= cap:
            return
        states.append([0.0, strength, 0.0])
        if len(states) < cap:
            states.append([0.0, strength * 0.45, 0.035])

    def _spawn_particles(self, strength: float, burst: bool, guard: float,
                         kind: str | None = None) -> None:
        """Mirror of HmvEffectLayer._spawn_particles.

        Simulation space is short-side units relative to the fitted
        center with y down (the CPU layer's scene axes); the renderer
        converts to screen space. Sizes are diameters. The CPU size
        floor (1.2 scene px) and view_scale division are renderer-side
        concerns; the point size is clamped in the vertex shader.
        """
        if len(self._particles) >= _MAX_PARTICLES:
            return
        spawn_kind = kind or ("burst" if burst else "ambient")
        key = {"burst": "particle_burst", "ambient": "particles",
               "confetti": "confetti", "spark": "spark_shower"}[spawn_kind]
        response = self._response(key)
        count = min(_MAX_PARTICLES - len(self._particles),
                    max(2, round((28 if burst else 16) * (0.55 + response)
                                 * guard)))
        # [v2.43.38] 出現ごとに中心点を変える。端を避け、中央 70%×70%（short-side 単位）。
        ox = self._rng.uniform(-0.35, 0.35)
        oy = self._rng.uniform(-0.35, 0.35)
        for _ in range(count):
            if spawn_kind == "confetti":
                # [v2.43.58] V48 #3: spawn just above the top edge
                # (y=-0.5 is the edge in short-side units), live
                # 2.2-3.4 s so the median fall distance reaches ~90% of
                # the screen height at the same paper-like fall speed.
                x = self._rng.uniform(-0.5, 0.5)
                y = self._rng.uniform(-0.55, -0.52)
                vx = self._rng.uniform(-0.08, 0.08)
                vy = self._rng.uniform(0.07, 0.21)
                gravity = 0.135
                size = self._rng.uniform(0.010, 0.020)
                life = self._rng.uniform(2.2, 3.4)
                color = _neon_color(self._rng.random())
            elif spawn_kind == "spark":
                # [v2.43.49] V38 J: sparks shower DOWN from the top band
                # - thin, fast, gravity-pulled, warm colours. Ambient
                # particles drift radially from the centre in neon hues;
                # sparks must read completely differently.
                ctx = self._context
                vw = float(getattr(ctx, "viewport_width", 0) or 0)
                vh = float(getattr(ctx, "viewport_height", 0) or 0)
                half_w = 0.5 * (vw / vh) if vw > 0 and vh > 0 else 0.89
                x = self._rng.uniform(-half_w, half_w)
                y = self._rng.uniform(-0.5, -0.18)
                vx = self._rng.uniform(-0.06, 0.06)
                vy = self._rng.uniform(0.45, 0.95)
                gravity = 0.55
                size = self._rng.uniform(0.004, 0.009)
                life = self._rng.uniform(0.5, 1.1)
                roll = self._rng.random()
                color = ((1.0, 0.93, 0.78) if roll < 0.4
                         else (1.0, 0.80, 0.50) if roll < 0.75
                         else (1.0, 0.62, 0.28))
            else:
                angle = self._rng.uniform(0.0, math.tau)
                radius = self._rng.uniform(0.08, 0.24)
                speed = self._rng.uniform(0.32, 0.72) * (1.25 if burst else 0.65)
                x = ox + math.cos(angle) * radius
                y = oy + math.sin(angle) * radius
                vx = math.cos(angle) * speed
                vy = math.sin(angle) * speed
                gravity = 0.05 if burst else 0.015
                size = self._rng.uniform(0.012, 0.026) * (1.15 if burst else 0.85)
                life = self._rng.uniform(0.55, 1.05 if burst else 0.75)
                color = _neon_color(self._rng.random())
            self._particles.append([
                spawn_kind, 0.0, life, x, y, vx, vy, gravity, strength, size, color,
            ])

    # ------------------------------------------------------------- params
    def _build_params(self, context, active, guard, strengths, dt) -> GpuFxParams:
        snapshot = context.snapshot
        p = GpuFxParams()
        p.origin = _origin_uv(context.pulse_origin)

        kick_add = (min(0.10, 0.080 * self._response("kick_pulse") * self._kick_env)
                    if active["kick_pulse"] else 0.0)
        beat_envelope = max(self._beat_env, self._bar_env * 0.6)
        beat_add = (min(0.08, 0.060 * self._response("beat_zoom") * beat_envelope)
                    if active["beat_zoom"] else 0.0)
        if context.suppress_beat_zoom and active["kick_pulse"]:
            # The beat pulse already owns this beat: adding the grid zoom
            # would produce a second thump between the KICK/ONSET pulses.
            beat_add = 0.0
        p.scale = min(_MAX_IMAGE_SCALE,
                      (1.0 + kick_add + beat_add) * self._beat_pulse_scale)

        for wave in self._distortions:
            wave[0] += dt
        self._distortions = [w for w in self._distortions
                             if w[0] < _DISTORTION_LIFE_S]
        waves = self._distortions[:2]
        if waves:
            p.ripple_str = waves[0][1]
            p.ripple_phase = waves[0][0] / _DISTORTION_LIFE_S
        if len(waves) > 1:
            p.ripple2_str = waves[1][1]
            p.ripple2_phase = waves[1][0] / _DISTORTION_LIFE_S
        p.ripple_shift = (
            0.040 * (0.35 + 0.65 * min(
                1.5, context.scaled_strength("distortion_ripple"))) * guard
            if active["distortion_ripple"] else 0.0)

        if active["vortex"]:
            # [v2.43.38] FEATURE_PROMPT_V24：「左回転して戻る」→「左右に振る」。
            # ねじれ角 = max_twist × sin(phase) で正負対称に振動（右→左→右）。
            # [v2.43.32] 上限・強度スケール・画像切替時の位相リセットは維持。
            self._vortex_phase = (
                self._vortex_phase + dt * _VORTEX_PHASE_RATE) % math.tau
            p.vortex_angle = _VORTEX_MAX_TWIST * math.sin(self._vortex_phase)
            p.vortex_str = _clamp(
                min(0.80, (0.22 + snapshot.mid * 0.45)
                    * context.scaled_strength("vortex")) / 0.80
            ) * _VORTEX_STRENGTH_SCALE
        else:
            # 無効時は位相を戻し、再び有効化したときに 0 から始める。
            self._vortex_phase = 0.0

        if active["warp_tunnel"]:
            if snapshot.playing and snapshot.bpm > 0.0:
                self._tunnel_phase = snapshot.bar_phase
            else:
                self._tunnel_phase = (
                    self._tunnel_phase
                    + dt * (0.10 + snapshot.bass * 0.28
                            + snapshot.drop_intensity * 0.20)) % 1.0
            p.tunnel_phase = self._tunnel_phase
            opacity = _clamp(0.28 + snapshot.bass * 0.30 + self._bar_env * 0.20,
                             0.0, 0.80)
            p.tunnel_str = self._response("warp_tunnel") * guard * opacity

        if active["rgb_glitch"]:
            target = _clamp(max(snapshot.high * 0.78, snapshot.onset * 0.92,
                                snapshot.drop_intensity * 0.72,
                                self._glitch_burst)
                            * self._response("rgb_glitch"))
            tau = 0.045 if target > self._glitch_level else 0.13
            blend = 1.0 if dt <= 0.0 else 1.0 - math.exp(-dt / tau)
            self._glitch_level += (target - self._glitch_level) * blend
            self._glitch_phase += dt * (2.0 + snapshot.high * 4.0)
            p.glitch_amt = self._glitch_level
            p.glitch_phase = self._glitch_phase

        if active["prism_distortion"]:
            onset_event = any(
                kind in (MusicEventKind.ONSET, MusicEventKind.DROP)
                for kind, value in strengths.items() if value > 0.0)
            amount = max(snapshot.onset, snapshot.high * 0.55,
                         1.0 if onset_event else 0.0)
            if amount > 0.08:
                # [v2.43.38] FEATURE_PROMPT_V24：最大変位/色収差を現行の1.6〜2倍に。
                p.prism_amt = _clamp(
                    amount * min(3.6, context.scaled_strength("prism_distortion")), 0.0, 2.0)

        # [v2.43.46] V31 #5: screen_split - pattern switches every beat,
        # offset follows the beat phase and the strength.
        if active["screen_split"]:
            beat_index = int(snapshot.beat_index) if snapshot.playing else int(self._elapsed)
            p.split_mode = beat_index % 4
            p.split_amt = _clamp(0.35 + 0.65 * min(
                1.0, context.scaled_strength("screen_split")))
            p.split_off = (0.030 * math.sin(math.pi * _clamp(snapshot.beat_phase))
                           * p.split_amt)

        palette = _neon_color(self._palette_index / 4.0)
        if active["color_rotation"]:
            p.tint_color = palette
            p.tint_mix = min(
                0.45, 0.30 * self._response("color_rotation")
                * (snapshot.energy + self._bar_env * 0.5) * guard)

        if active["glow"]:
            # Linear in the strength setting (not the saturating
            # _response curve). The base is kept low enough that the
            # product stays below the cap at strength 100 even in loud
            # sections, so the slider keeps working up to 200
            # (v2.43.23). Screen blending in the renderer keeps bright
            # photos from blowing out (v2.43.22).
            # [v2.43.41] V26 #2：呼吸(4〜8秒,0.8〜1.1倍) + 拍併用、上限を守る
            _breath = 0.9 + 0.1 * math.sin(math.tau * self._elapsed / 6.0)
            # [v2.43.46] FIX_PROMPT_V31 #1: the old 0.16 base was below the
            # bloom extract threshold on mid-tone photos, so glow barely
            # moved the frame. Raise the base and cap; the renderer keeps
            # the screen-blend (no blow-out) and the 0.12 safety flash is
            # untouched.
            p.bloom_str = min(
                0.95, (0.16 + 0.52 * snapshot.bass + 0.30 * snapshot.mid)
                * min(2.0, context.scaled_strength("glow")) * guard * _breath)
            # [v2.43.41] glow 色相ドリフトは outline と同じ palette 位相。
            # p.tint_color(color_rotation) は破壊しない。

        if active["flash"]:
            p.flash = min(
                _MAX_FLASH_OPACITY,
                _MAX_FLASH_OPACITY * self._response("flash")
                * self._flash_env * guard)

        beat_event = any(
            strengths.get(kind, 0.0) > 0.0
            for kind in (MusicEventKind.BEAT, MusicEventKind.DOWNBEAT,
                         MusicEventKind.KICK))
        if beat_event:
            self._beat_flash_energy = 1.0
        self._beat_flash_energy *= math.exp(-dt * 10.0)
        if active["beat_flash"]:
            p.beat_flash = min(
                _MAX_FLASH_OPACITY, self._beat_flash_energy * 0.38
                * context.scaled_strength("beat_flash"))   # [v2.43.39] 安全上限0.12
            # [v2.43.39] FIX_PROMPT_V25：拍ごとにパレットから色を選ぶ。
            p.beat_color = _neon_color((snapshot.beat_index % 8) / 8.0)

        # ---- Phase 3A: electric_arc + particles ----
        arc_event = any(
            strengths.get(kind, 0.0) > 0.0
            for kind in (MusicEventKind.ONSET, MusicEventKind.DROP))
        if arc_event:
            self._arc_energy = 1.0
            self._arc_age = 0.0
        self._arc_energy *= math.exp(-dt * 7.0)
        self._arc_age = getattr(self, "_arc_age", 99.0) + dt
        if active["electric_arc"]:
            p.arc_opacity = min(
                0.90, self._arc_energy
                * context.scaled_strength("electric_arc"))
            p.arc_energy = self._arc_energy
            p.arc_time = self._elapsed
            # [v2.43.58] V48 #5: three arcs per ignition, each with its
            # own y spread / angle / phase seed and a staggered ignition
            # delay (0 / 0.06 / 0.12 s). Regenerated on arc events and
            # beats, as the single arc was before.
            if (arc_event or beat_event or not getattr(self, "_arc_lines_state", None)):
                _base_y = self._rng.uniform(0.30, 0.70)
                _lines = []
                for _off, _delay in ((-0.16, 0.0), (0.0, 0.06), (0.16, 0.12)):
                    _y = min(0.88, max(0.12, _base_y + _off + self._rng.uniform(-0.05, 0.05)))
                    _lines.append((_y, self._rng.uniform(-0.2618, 0.2618),
                                   _delay, self._rng.random()))
                self._arc_lines_state = _lines
                self._arc_age = 0.0
                self._arc_y, self._arc_angle = _lines[1][0], _lines[1][1]
            _lines_out = []
            for (_y, _ang, _delay, _seed) in getattr(self, "_arc_lines_state", []):
                if self._arc_age < _delay or self._arc_energy <= 0.001:
                    _rel = 0.0
                else:
                    _rel = min(2.0, math.exp(-7.0 * (self._arc_age - _delay))
                               / max(self._arc_energy, 1e-4))
                _lines_out.append((_y, _ang, _rel, _seed))
            p.arc_lines = tuple(_lines_out)
        p.particles = tuple(self._update_particles(active, guard, dt))

        # [v2.43.46] V31 #4: 2-3 cones from an edge source aiming at a
        # drifting focus point. contracts.spotlight_cones keeps the CPU and
        # GPU geometry identical (display fractions, y down); the shader
        # receives iuv space (y up).
        if active["spotlight_laser"]:
            _strength = context.scaled_strength("spotlight_laser")
            _beat = snapshot.beat_index if snapshot.playing else 0
            cones = spotlight_cones(self._elapsed, _beat,
                                    context.spotlight_direction)
            p.spotlight_cones = tuple(
                (sx, 1.0 - sy, fx, 1.0 - fy) for (sx, sy, fx, fy) in cones)
            p.spotlight_color = _neon_color((self._elapsed * 0.15 + _beat * 0.1) % 1.0)
            p.spotlight_opacity = min(0.85, 0.55 * _strength * guard)

        # ---- Phase 2A graphic effects ----
        if active["outline"]:
            # [v2.43.55] V45 #4: continuous hue rotation, full circle in 10 s
            # (same phase/speed as the CPU path via contracts.outline_hue).
            p.outline_color = hue_rgb(outline_hue(self._elapsed))
            p.outline_opacity = min(
                0.88, (0.36 * snapshot.energy + 0.12 * self._beat_env)
                * self._response("outline") * guard
                * (0.85 + 0.15 * math.sin(math.tau * self._elapsed / 6.0)))   # V26 #1 濃さの揺らぎ
            # [v2.43.42] GPU 輪郭エコー（CPU _update_outline_echoes と同じ拡大/フェード/上限）
            if not hasattr(self, "_outline_echoes"):
                self._outline_echoes = []
            if (self._bar_env > 0.5 or self._beat_env > 0.8) and (not self._outline_echoes or (self._elapsed - self._outline_echoes[-1]) > 0.25):
                if len(self._outline_echoes) < 3:
                    self._outline_echoes.append(self._elapsed)
            self._outline_echoes = [s for s in self._outline_echoes if self._elapsed - s < 0.9]   # 0.5〜0.9秒で消える
            if self._outline_echoes:
                _p = min(1.0, (self._elapsed - self._outline_echoes[-1]) / 0.7)
                p.outline_echo_scale = 1.0 + 0.09 * _p      # 1.0→1.06〜1.12
                p.outline_echo_opacity = max(0.0, 1.0 - _p) * 0.8 * p.outline_opacity

        if not active["line_ripple"]:
            self._line_ripples.clear()
        # [v2.43.46] V32 #1: flowing neon lines (SAMPLE_line_ripple); the
        # same phase/energy formulas as the CPU _LineRippleItem.
        _line_energy = _clamp(0.25 + snapshot.mid * 0.42 + snapshot.high * 0.33)
        _line_audio = _clamp(snapshot.mid * 0.6 + snapshot.high * 0.4)
        # [v2.43.48] V37 #3: 0.30 s release so the lines vanish in silence
        # (mirrors the CPU _LineRippleItem envelope).
        self._line_env = max(_line_audio, getattr(self, "_line_env", 0.0)
                             * math.exp(-dt / 0.30))
        p.line_flow = (self._elapsed * 0.85,
                       self._response("line_ripple") * guard * self._line_env,
                       _line_energy)
        # [v2.43.49] V38 K: shockwave hue rotates per beat (was fixed 0.12).
        p.shock_color = _neon_color(
            (0.12 + int(snapshot.beat_index) * 0.137) % 1.0)
        if not active["bass_shockwave"]:
            self._shockwaves.clear()
        p.shock_waves = tuple(
            self._age_waves(self._shockwaves, dt, _SHOCKWAVE_LIFE_S,
                            0.05, 0.62,
                            self._response("bass_shockwave") * guard * 0.95))

        self._update_spectrum(context, active["spectrum"] or active["audio_ring"], dt)
        p.spectrum = tuple(self._spectrum_levels)
        if active["spectrum"] and max(self._spectrum_levels) > 0.01:
            # Levels pass through unchanged at strength <= 100 (the
            # measured-levels contract); above 100 they grow up to
            # x1.15 so the slider still does something at 200.
            level_scale = 1.0 + 0.3 * max(
                0.0, min(1.5, context.scaled_strength("spectrum")) - 1.0)
            p.spectrum = tuple(
                min(1.0, level * level_scale)
                for level in self._spectrum_levels)
            # [v2.43.55] V45 #1: translucent cap (the body also caps at 0.62).
            p.spectrum_opacity = min(
                0.68, self._response("spectrum") * guard)

        if active["laser_sweep"]:
            # [v2.43.58] V48 #7: radial beams from 2-3 centers (re-placed
            # per bar), rotating slowly and continuously. Shared geometry
            # comes from contracts.laser_radial_beams (y down); the shader
            # receives iuv space (y up), so cy and the direction flip.
            _bar = snapshot.bar_index if snapshot.playing else 0
            p.laser_beams = tuple(
                (cx, 1.0 - cy, math.cos(angle), -math.sin(angle))
                for (cx, cy, angle) in laser_radial_beams(self._elapsed, _bar))
            p.laser_color = _neon_color((self._elapsed * 0.05) % 1.0)
            if snapshot.playing or snapshot.energy > 0.02:
                p.laser_opacity = _clamp(
                    self._response("laser_sweep")
                    * (0.35 + snapshot.energy * 0.45
                       + self._laser_pulse * 0.35)
                    * (0.7 + 0.45 * min(
                        1.5, context.scaled_strength("laser_sweep")))
                    * guard, 0.0, 0.95)

        if active["energy_ring"]:
            ring_strength = context.scaled_strength("energy_ring")
            pulse = max(snapshot.beat, snapshot.drop_intensity)
            p.ring_radius = 0.20 + pulse * 0.16
            p.ring_inner = p.ring_radius * (0.72 + snapshot.high * 0.12)
            p.ring_opacity = min(0.95, (0.30 + pulse * 0.60) * ring_strength)
            # [v2.43.49] V38 K: hue rotates slowly per beat (0.53 = cyan).
            p.ring_hue = (0.53 + int(snapshot.beat_index) * 0.021) % 1.0

        # [v2.43.58] V48 #6: readable flow - 0.025..0.045 image heights/s
        # (~18-32 px/s at 720p) instead of the old 0.08+0.20*high.
        p.scan_scroll = self._elapsed * (0.025 + snapshot.high * 0.02)
        p.scan_time = self._elapsed
        if active["scanline"]:
            p.scan_opacity = min(
                0.85, (0.26 + snapshot.high * 0.45)
                * context.scaled_strength("scanline"))

        if active["energy_aura"]:
            aura_strength = context.scaled_strength("energy_aura")
            p.aura_opacity = min(
                0.75, (0.14 + snapshot.bass * 0.45) * aura_strength)
            p.aura_scale = 1.0 + snapshot.bass * 0.025 * min(
                2.0, aura_strength)
            # [v2.43.40] 色ゆっくり変化（_AURA_COLOR固定をやめる）
            p.aura_color = _neon_color((self._elapsed * 0.08 + snapshot.bar_index * 0.03) % 1.0)

        # [v2.43.46] V31 #6: smoke - burst follows the kick envelope,
        # drift is the ambient layer; ss_smoke_mode selects either/both.
        if active["smoke"]:
            mode = context.smoke_mode
            p.smoke_amt = _clamp(min(1.5, context.scaled_strength("smoke")) / 1.5)
            p.smoke_burst = self._kick_env if mode in ("burst", "both") else 0.0
            p.smoke_drift = 1.0 if mode in ("drift", "both") else 0.0
            p.smoke_time = self._elapsed

        # [v2.43.46] V32 #2: the fifteen new effects.
        # [v2.43.49] V38 D: kaleidoscope block removed with the effect.
        if active["liquid_metal"]:
            p.metal_amt = self._response("liquid_metal") * guard
            p.metal_phase = self._elapsed
        if active["pixel_sort"]:
            # [v2.43.49] V38 E: stronger amount for the coarse bands.
            p.psort_amt = min(
                1.4, self._response("pixel_sort")
                * (0.5 + 0.9 * self._kick_env))
            p.psort_threshold = 0.45 + 0.15 * math.sin(self._elapsed * 1.7)
        if active["color_liquid"]:
            # [v2.43.49] V38 F: visibly stronger liquid warp/tint.
            p.colorliq_amt = min(
                1.3, self._response("color_liquid") * guard * 1.35)
            p.colorliq_phase = self._elapsed
        if active["beat_shock"]:
            p.dirshock_amt = self._kick_env
            p.dirshock_dir = (math.sin(snapshot.beat_index * 2.1),
                              math.cos(snapshot.beat_index * 1.7))
        if active["moving_light"]:
            p.move_op = min(0.9, self._response("moving_light") * guard * 0.8)
            p.move_phase = self._elapsed
            p.move_count = 2 + int(snapshot.beat_index) % 3 if snapshot.playing else 2
            p.move_color = _neon_color((self._elapsed * 0.11) % 1.0)
        if active["laser_curtain"]:
            p.curtain_op = min(0.7, self._response("laser_curtain") * guard * 0.6)
            p.curtain_phase = self._elapsed + snapshot.beat_index * 0.5
        if active["flare_burst"]:
            if not hasattr(self, "_flares"):
                self._flares = []
            trigger = max(strengths.get(MusicEventKind.DROP, 0.0),
                          strengths.get(MusicEventKind.DOWNBEAT, 0.0) * 0.8,
                          strengths.get(MusicEventKind.KICK, 0.0) * 0.5)
            if trigger > 0.25 and len(self._flares) < 4:
                self._flares.append([self._rng.uniform(0.15, 0.85),
                                     self._rng.uniform(0.15, 0.85),
                                     0.0, 0.10 + 0.10 * trigger])
            self._flares = [[x, y, age + dt, life] for x, y, age, life in self._flares
                            if age + dt < 1.2]
            p.flare_op = min(0.85, self._response("flare_burst") * guard)
            p.flares = tuple((x, y, 0.08 + 0.10 * (1.0 - age / 1.2), (1.0 - age / 1.2))
                             for x, y, age, life in self._flares)
            p.flare_color = _neon_color((self._elapsed * 0.17) % 1.0)
        if active["wireframe_space"]:
            p.wire_op = min(0.85, self._response("wireframe_space") * guard)
            p.wire_phase = self._elapsed * 0.6
        if active["plasma_burst"]:
            p.plasma_op = min(0.85, self._response("plasma_burst") * guard
                              * (0.4 + 0.6 * self._kick_env))
            p.plasma_phase = self._elapsed
            p.plasma_color = _neon_color((self._elapsed * 0.23) % 1.0)
        if active["audio_ring"]:
            p.aring_op = min(0.9, self._response("audio_ring") * guard)
            levels = (list(self._spectrum_levels) + [0.0] * 24)[:24]
            p.aring = tuple(tuple(levels[i * 4:i * 4 + 4]) for i in range(6))
            p.aring_color = _neon_color((self._elapsed * 0.09) % 1.0)
        # [v2.43.49] V38 I: ring contracts fast at the stop instant,
        # holds, then releases; desaturation veil while held.
        if active["time_stop"] and getattr(self, "_tstop_held", None) is not None:
            held = self._tstop_held
            dur = max(0.1, getattr(self, "_tstop_dur", 1.0))
            fade_in = min(1.0, held / 0.15)
            fade_out = max(0.0, min(1.0, (dur - held) / 0.25))
            env = self._response("time_stop") * min(fade_in, fade_out)
            p.tstop_op = min(0.9, env)
            p.tstop_desat = min(1.0, env)
            contract = min(1.0, held / 0.2)
            p.tstop_ring = 0.55 - 0.37 * contract \
                + 0.008 * math.sin(held * 6.0) * contract
        if active["motion_echo"]:
            # [v2.43.58] V48 #4: longer tail (retention ~0.93/frame at
            # 60fps, half-life ~0.16 s), composite coefficient lowered so
            # the longer history does not wash out the frame; the kick
            # envelope drives the history's zoom/offset ghost.
            p.echo_op = min(0.45, self._response("motion_echo") * guard * 0.35)
            # [v2.43.46] G5: do not wipe the trail every beat. The history
            # resets only on a DROP, with a 1.6 s cooldown.
            drop_event = strengths.get(MusicEventKind.DROP, 0.0) > 0.3
            if not hasattr(self, "_echo_last_reset"):
                self._echo_last_reset = -10.0
            reset_now = (drop_event
                         and self._elapsed - self._echo_last_reset > 1.6)
            if reset_now:
                self._echo_last_reset = self._elapsed
            _retention = min(0.97, max(0.80, math.exp(-4.35 * max(dt, 0.0))))
            p.echo_decay = 0.0 if reset_now else _retention
            p.echo_kick = getattr(self, "_kick_env", 0.0)
            p.echo_time = self._elapsed
        return p

    def _update_particles(self, active, guard, dt) -> list:
        """Mirror of _update_particles: analytic ballistic motion,
        opacity (1 - progress) ** 1.3 * strength * response * guard.
        Particles retire when their key deactivates or life ends.
        Output order is spawn order, matching the CPU pool's z-order.
        """
        out = []
        alive = []
        # [v2.43.49] V38 I: while time is stopped particles hang frozen.
        step = 0.0 if getattr(self, "_frozen", False) else dt
        for particle in self._particles:
            key = {"burst": "particle_burst", "ambient": "particles",
                   "confetti": "confetti", "spark": "spark_shower"}.get(
                       particle[0], "particles")
            if not active[key]:
                continue
            particle[1] += step
            progress = particle[1] / particle[2]
            if progress >= 1.0:
                continue
            alive.append(particle)
            age = particle[1]
            x = particle[3] + particle[5] * age
            y = (particle[4] + particle[6] * age
                 + 0.5 * particle[7] * age * age)
            alpha = _clamp((1.0 - progress) ** 1.3 * particle[8]
                           * self._response(key) * guard)
            if particle[0] == "spark":
                # [v2.43.49] V38 J: hard twinkle, unlike the soft drift.
                tw = 0.55 + 0.45 * math.sin(
                    age * 43.0 + particle[3] * 12.9898 + particle[4] * 78.233)
                alpha = _clamp(alpha * max(0.12, tw))
            color = particle[10]
            out.append((x, y, particle[9],
                        color[0], color[1], color[2], alpha))
        self._particles = alive
        return out

    @staticmethod
    def _age_waves(states: list, dt: float, life: float,
                   radius_base: float, radius_span: float,
                   opacity_scale: float) -> list:
        """Age ripple states and convert to (radius, alpha) shader pairs.

        Mirrors _update_ripples: radius grows linearly with progress,
        alpha fades as (1 - progress) ** 1.4.
        """
        waves = []
        for state in states:
            state[0] += dt
            progress = state[0] / life
            if progress >= 1.0:
                continue
            waves.append((
                radius_base + progress * radius_span + state[2],
                (1.0 - progress) ** 1.4 * state[1] * opacity_scale))
        states[:] = [s for s in states if s[0] / life < 1.0]
        return waves

    def _update_spectrum(self, context, active: bool, dt: float) -> None:
        """Mirror of _update_spectrum (level synthesis + smoothing).

        [v2.43.55] V45 #3: ``active`` means "somebody consumes the levels"
        (spectrum OR audio_ring); the spectrum item's own visibility is
        gated separately in the renderer.
        """
        snapshot = context.snapshot
        if active and not self._spectrum_was_active:
            self._spectrum_levels = [0.0] * _SPECTRUM_BIN_COUNT
        measured = len(snapshot.spectrum) == _SPECTRUM_BIN_COUNT
        for index in range(_SPECTRUM_BIN_COUNT):
            if measured:
                target = snapshot.spectrum[index]
            else:
                position = index / (_SPECTRUM_BIN_COUNT - 1)
                if position < 0.45:
                    level = (snapshot.sub_bass * (1.0 - position * 0.35)
                             + snapshot.bass * 0.45)
                elif position < 0.80:
                    level = snapshot.mid * (
                        0.82 + 0.18 * math.sin(position * math.pi))
                else:
                    level = snapshot.high * 0.88 + snapshot.onset * 0.12
                shape = 0.52 + 0.48 * math.sin(position * math.pi) ** 0.7
                modulation = 0.84 + 0.16 * math.sin(
                    self._elapsed * 5.0 + index * 1.71)
                target = _clamp(
                    (level * shape + snapshot.rms * 0.10) * modulation)
            if not active:
                target = 0.0
            tau = 0.055 if target > self._spectrum_levels[index] else 0.16
            blend = (1.0 if dt <= 0.0 and active
                     else 1.0 - math.exp(-dt / tau))
            self._spectrum_levels[index] += (
                (target - self._spectrum_levels[index]) * blend)
        self._spectrum_was_active = active



