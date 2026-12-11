"""GPU effect rendering: ShaderEffectView.

Phase 0: chromatic aberration proof of concept.
Phase 1A/1B: multi-pass shader pipeline with 11 image-space effects
(kick_pulse, beat_zoom, distortion_ripple, vortex, warp_tunnel,
rgb_glitch, prism_distortion, color_rotation, glow/bloom, flash,
beat_flash).
Phase 2A: 8 graphic effects added (outline, line_ripple, bass_shockwave,
spectrum, laser_sweep, energy_ring, scanline, energy_aura). The graphic
effects are analytic overlays drawn in the composite pass (energy_aura
is a rectangle-SDF halo, an approximation of the CPU silhouette pixmap).
Phase 3A: the last 3 effects (electric_arc in the composite pass as a
y(x) sine curve, particles / particle_burst as a point-sprite pass fed
by the adapter's simulation).
Phase 4: frame-time auto-degrade (QualityGovernor) and the fx_quality
mode; the ladder trades bloom resolution, then bloom itself, then
internal render scale, so weak GPUs hold the frame rate.
v2.43.22: bloom extract threshold raised (0.45-0.85 -> 0.62-1.0) and
bloom / beat_flash are screen-blended in the composite pass, so bright
photos no longer blow out to white. The safety flash stays additive.
v2.43.23: weak-effect pass: wider outline sampling, wider laser / arc
pens, larger and brighter particle sprites, wider line-ripple pen,
bloom extract threshold eased to 0.55-1.0 (with the adapter's lower
base strength, bright photos stay safe under screen blending).
v2.43.27: sampler uniforms are assigned once in initializeGL via
raw glUniform1i. setUniformValue(name, int) silently leaves
sampler uniforms at 0 on PySide6, so u_bloom stayed on unit 0
and the composite screen-blended the scene with itself (the
whole image washed out on the GPU path, any effects or none).
All visual parameters arrive via GpuFxParams; this module contains no
audio/envelope logic of its own.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from PySide6.QtGui import (
    QColor,
    QImage,
    QPalette,
    QSurfaceFormat,
    QVector2D,
    QVector3D,
    QVector4D,
)
from PySide6.QtOpenGL import (
    QOpenGLBuffer,
    QOpenGLFramebufferObject,
    QOpenGLShader,
    QOpenGLShaderProgram,
    QOpenGLTexture,
    QOpenGLVertexArrayObject,
)
from PySide6.QtOpenGLWidgets import QOpenGLWidget

_GL_COLOR_BUFFER_BIT = 0x4000
_GL_TRIANGLE_STRIP = 0x0005
_GL_TEXTURE_2D = 0x0DE1
_GL_TEXTURE0 = 0x84C0
_GL_FRAMEBUFFER = 0x8D40
_GL_RENDERER = 0x1F01
_GL_VERSION = 0x1F02
_GL_FLOAT = 0x1406
_GL_POINTS = 0x0000
_GL_BLEND = 0x0BE2
_GL_SRC_ALPHA = 0x0302
_GL_ONE = 0x0001                 # [v2.43.37] GL_ONE（加算）。未定義だったため Pass6 が NameError で止まっていた
_GL_ONE_MINUS_SRC_ALPHA = 0x0303
# [v2.43.37] パーティクルパスの GL ステート保存/復元用
_GL_BLEND_SRC = 0x0BE1
_GL_BLEND_DST = 0x0BE0
_GL_ARRAY_BUFFER = 0x8892
_GL_ARRAY_BUFFER_BINDING = 0x8894
_GL_VERTEX_ARRAY_BINDING = 0x85B5
_GL_CURRENT_PROGRAM = 0x8B8D
_GL_PROGRAM_POINT_SIZE = 0x8642

_MAX_PARTICLES = 96

VERT_SRC = """#version 330 core
layout(location = 0) in vec2 a_pos;
out vec2 v_uv;
void main() {
    v_uv = a_pos * 0.5 + 0.5;
    gl_Position = vec4(a_pos, 0.0, 1.0);
}
"""

DISPLACE_FRAG = """#version 330 core
in vec2 v_uv;
out vec4 frag_color;
uniform sampler2D u_tex;
uniform vec2 u_resolution;
uniform vec2 u_tex_size;
uniform vec4 u_bg;
uniform float u_scale;
uniform vec2 u_origin;
uniform float u_ripple_str;
uniform float u_ripple_shift;
uniform float u_ripple_phase;
uniform float u_ripple2_str;
uniform float u_ripple2_phase;
uniform float u_vortex_angle;
uniform float u_vortex_str;
uniform float u_tunnel_phase;
uniform float u_tunnel_str;
uniform float u_glitch_amt;
uniform float u_glitch_phase;
uniform float u_prism_amt;
uniform float u_chroma;
uniform vec3 u_tint_color;
uniform float u_tint_mix;
uniform vec3 u_outline_color;
uniform float u_outline_opacity;
uniform float u_outline_echo_scale;
uniform float u_outline_echo_opacity;   // [v2.43.42] GPU輪郭エコー
uniform float u_split_amt;             // [v2.43.46] V31 #5 screen_split
uniform int u_split_mode;
uniform float u_split_off;
// [v2.43.46] V32 procedural image effects
// [v2.43.49] V38 D: kaleidoscope uniforms removed with the effect.
uniform float u_metal_amt;
uniform float u_metal_phase;
uniform float u_psort_amt;
uniform float u_psort_threshold;
uniform float u_colorliq_amt;
uniform float u_colorliq_phase;
uniform float u_dirshock_amt;
uniform vec2 u_dirshock_dir;

vec2 letterbox(vec2 uv) {
    float va = u_resolution.x / u_resolution.y;
    float ta = u_tex_size.x / u_tex_size.y;
    if (va > ta) {
        uv.x = (uv.x - 0.5) * (va / ta) + 0.5;
    } else {
        uv.y = (uv.y - 0.5) * (ta / va) + 0.5;
    }
    return uv;
}

float wave_disp(vec2 p, float phase, float str) {
    if (str <= 0.001 || phase <= 0.0 || phase >= 1.0) return 0.0;
    float d = length(p);
    float radius = 0.08 + 0.84 * phase;
    float influence = exp(-pow((d - radius) / 0.075, 2.0));
    return sin(p.y * 12.56636 + phase * 8.28) * influence * str * (1.0 - phase);
}

float vj_hash(vec2 p) {
    return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}

float vj_noise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    return mix(mix(vj_hash(i), vj_hash(i + vec2(1.0, 0.0)), u.x),
               mix(vj_hash(i + vec2(0.0, 1.0)), vj_hash(i + vec2(1.0, 1.0)), u.x),
               u.y);
}

void main() {
    vec2 uv = letterbox(v_uv);
    if (uv.x < 0.0 || uv.x > 1.0 || uv.y < 0.0 || uv.y > 1.0) {
        frag_color = u_bg;
        return;
    }
    float aspect = u_tex_size.x / u_tex_size.y;
    // [v2.43.46] V31 #5 screen_split: per-beat split/mirror patterns with a
    // strength-scaled beat offset. Seams stay continuous (edges clamp).
    if (u_split_amt > 0.001) {
        vec2 suv = uv;
        float off = u_split_off;
        int mode = u_split_mode;
        if (mode == 0 || mode == 2) {
            suv.x = suv.x <= 0.5 ? suv.x - off : 1.0 - suv.x + off;
        }
        if (mode == 1 || mode == 2) {
            suv.y = suv.y <= 0.5 ? suv.y - off : 1.0 - suv.y + off;
        }
        if (mode == 3) {
            vec2 cell = step(vec2(0.5), suv);
            vec2 local = abs(suv - 0.5);
            vec2 flip = mix(vec2(1.0), vec2(-1.0), cell);
            suv = 0.5 + local * flip + off * (cell * 2.0 - 1.0) * 3.0;
        }
        uv = clamp(suv, 0.0, 1.0);
    }
    // [v2.43.46] V32 #2: liquid_metal - fbm warp of the sampling position.
    if (u_metal_amt > 0.001) {
        float n1 = vj_noise(uv * 6.0 + vec2(u_metal_phase * 0.30, u_metal_phase * 0.17));
        float n2 = vj_noise(uv * 11.0 - vec2(u_metal_phase * 0.21, u_metal_phase * 0.31));
        uv += (vec2(n1, n2) - 0.5) * 0.06 * u_metal_amt;
    }
    // [v2.43.49] V38 F: color_liquid actually warps the sampling
    // position (flowing liquid displacement), not just a tint.
    if (u_colorliq_amt > 0.001) {
        float w1 = vj_noise(uv * 3.5 + vec2(u_colorliq_phase * 0.35,
                                            u_colorliq_phase * 0.22));
        float w2 = vj_noise(uv * 5.0 - vec2(u_colorliq_phase * 0.28,
                                            u_colorliq_phase * 0.40));
        uv += (vec2(w1, w2) - 0.5) * 0.055 * u_colorliq_amt;
        uv = clamp(uv, 0.0, 1.0);
    }
    // [v2.43.49] V38 E pixel_sort (coarser): 28-row bands share one
    // hash; bright runs smear in big blocks with an x-quantised stretch
    // so the sort direction reads at a glance (was a subtle 90-row
    // per-pixel smear).
    if (u_psort_amt > 0.001) {
        float band = floor(uv.y * 28.0);
        float rnd = vj_hash(vec2(band, 3.7));
        float lum = dot(texture(u_tex, uv).rgb, vec3(0.2126, 0.7152, 0.0722));
        if (lum > u_psort_threshold && rnd > 0.30) {
            float stretch = (rnd - 0.5) * 0.20 * u_psort_amt;
            float cell = floor(uv.x * 24.0);
            float cell_hash = vj_hash(vec2(cell * 0.37, band * 1.71));
            uv.x = clamp(uv.x + stretch * (0.6 + 0.8 * cell_hash), 0.0, 1.0);
        }
    }
    // [v2.43.46] V32 #2: beat_shock - directional banded push.
    if (u_dirshock_amt > 0.001) {
        vec2 sd = uv - 0.5;
        float sr = length(sd);
        vec2 sdir = normalize(sd + vec2(0.0001));
        float band = sin(sr * 28.0 - u_dirshock_amt * 7.0);
        uv += (sdir * 0.6 + u_dirshock_dir * 0.4) * band
              * 0.035 * u_dirshock_amt * (1.0 - min(1.0, sr));
    }
    uv = (uv - u_origin) / max(u_scale, 0.05) + u_origin;
    vec2 p = vec2((uv.x - 0.5) * aspect, uv.y - 0.5);
    if (u_vortex_str > 0.001) {
        float r = length(p);
        float ang = u_vortex_angle * u_vortex_str * exp(-2.0 * r);
        float c = cos(ang), s = sin(ang);
        p = mat2(c, -s, s, c) * p;
        uv = vec2(p.x / aspect + 0.5, p.y + 0.5);
    }
    if (u_tunnel_str > 0.001) {
        float r = length(p);
        float disp = sin(r * 16.0 - u_tunnel_phase * 6.28318)
                     * 0.010 * u_tunnel_str * (1.0 - min(r, 1.0));
        if (r > 0.0001) {
            p += (p / r) * disp;
            uv = vec2(p.x / aspect + 0.5, p.y + 0.5);
        }
    }
    p = vec2((uv.x - 0.5) * aspect, uv.y - 0.5);
    float dx = wave_disp(p, u_ripple_phase, u_ripple_str)
             + wave_disp(p, u_ripple2_phase, u_ripple2_str);
    uv.x += clamp(dx, -1.0, 1.0) * u_ripple_shift;
    if (u_glitch_amt > 0.001) {
        float band = floor(uv.y * 15.0);
        float wave = sin(band * 12.9898 + u_glitch_phase * 8.0);
        uv.x += 0.012 * wave * (0.3 + 0.7 * u_glitch_amt)
                * (0.35 + 0.65 * u_glitch_amt);
    }
    vec2 dir = uv - vec2(0.5);
    float r2 = dot(dir, dir);
    vec2 off = dir * (u_prism_amt * 0.022 + u_chroma) * (0.5 + r2);   // [v2.43.38] 1.6〜2倍
    vec2 goff = vec2(0.0);
    if (u_glitch_amt > 0.001) {
        goff.x = 0.012 * 0.42 * u_glitch_amt * sin(u_glitch_phase * 8.0 + 1.7);
    }
    vec3 col;
    col.r = texture(u_tex, uv + off + goff).r;
    col.g = texture(u_tex, uv).g;
    col.b = texture(u_tex, uv - off - goff).b;
    col = mix(col, u_tint_color, u_tint_mix);
    // [v2.43.46] V32 #2: iridescent metal sheen / liquid color mixing.
    if (u_metal_amt > 0.001) {
        float sheen = 0.5 + 0.5 * sin(uv.x * 9.0 + u_metal_phase * 2.0 + uv.y * 7.0);
        vec3 irid = 0.5 + 0.5 * cos(vec3(0.0, 2.1, 4.2) + sheen * 6.0);
        col = mix(col, col * (0.55 + 0.75 * irid), 0.45 * u_metal_amt);
    }
    // [v2.43.49] V38 F color_liquid: stronger two-octave warp mixed
    // into the sampled colour (the post tint alone read as no change),
    // plus a travelling warm/cool split so the liquid motion is visible.
    if (u_colorliq_amt > 0.001) {
        float n = vj_noise(uv * 3.0 + u_colorliq_phase * 0.4) * 0.6
                + vj_noise(uv * 7.0 - u_colorliq_phase * 0.3) * 0.4;
        float sway = sin(uv.x * 9.0 + u_colorliq_phase * 1.7 + n * 6.28);
        col = mix(col, col.gbr * vec3(1.18, 0.82, 1.30),
                  clamp(n * 1.25, 0.0, 1.0) * 0.80 * u_colorliq_amt);
        col *= 1.0 + sway * 0.16 * u_colorliq_amt;
        col = mix(col, col * vec3(1.10, 0.92, 0.80),
                  smoothstep(0.2, 0.9, n) * 0.45 * u_colorliq_amt);
    }
    if (u_outline_opacity > 0.001) {
        vec2 texel = 2.0 / u_tex_size;
        float lum_r = dot(texture(u_tex, uv + vec2(texel.x, 0.0)).rgb,
                          vec3(0.2126, 0.7152, 0.0722));
        float lum_l = dot(texture(u_tex, uv - vec2(texel.x, 0.0)).rgb,
                          vec3(0.2126, 0.7152, 0.0722));
        float lum_u = dot(texture(u_tex, uv + vec2(0.0, texel.y)).rgb,
                          vec3(0.2126, 0.7152, 0.0722));
        float lum_d = dot(texture(u_tex, uv - vec2(0.0, texel.y)).rgb,
                          vec3(0.2126, 0.7152, 0.0722));
        float edge = abs(lum_r - lum_l) + abs(lum_u - lum_d);
        float outline = smoothstep(0.03, 0.26, edge);
        col += u_outline_color * (outline * u_outline_opacity);
        // [v2.43.42] GPU 輪郭エコー：膨張サンプルのエッジ半径を成長させ、フェード。
        if (u_outline_echo_opacity > 0.001) {
            float grow = (u_outline_echo_scale - 1.0);
            vec2 et = texel * (1.0 + grow * 12.0);                       // エコーは外側へ膨張
            vec3 W = vec3(0.2126,0.7152,0.0722);
            float eedge = abs(dot(texture(u_tex,uv+et).rgb,W) - dot(texture(u_tex,uv-et).rgb,W))
                        + abs(dot(texture(u_tex,uv+vec2(0.0,et.y)).rgb,W) - dot(texture(u_tex,uv-vec2(0.0,et.y)).rgb,W))
                        + abs(dot(texture(u_tex,uv+vec2(et.x,0.0)).rgb,W) - dot(texture(u_tex,uv-vec2(et.x,0.0)).rgb,W));
            float echo = smoothstep(0.03, 0.26, eedge);
            col += u_outline_color * (echo * u_outline_echo_opacity);    // 外側へ広がる成分
        }
    }
    frag_color = vec4(col, 1.0);
}
"""

EXTRACT_FRAG = """#version 330 core
in vec2 v_uv;
out vec4 frag_color;
uniform sampler2D u_tex;
uniform float u_bloom_str;
void main() {
    vec3 c = texture(u_tex, v_uv).rgb;
    float l = dot(c, vec3(0.2126, 0.7152, 0.0722));
    // [v2.43.46] FIX_PROMPT_V31 #1: lower the extraction threshold so
    // mid-tone photos contribute to the bloom (the old 0.55 floor made
    // glow nearly invisible in the real-GL measurement).
    float w = smoothstep(0.30, 0.85, l) * u_bloom_str;
    frag_color = vec4(c * w, 1.0);
}
"""

BLUR_FRAG = """#version 330 core
in vec2 v_uv;
out vec4 frag_color;
uniform sampler2D u_tex;
uniform vec2 u_step;
void main() {
    vec3 c = texture(u_tex, v_uv).rgb * 0.227027;
    c += texture(u_tex, v_uv + u_step * 1.0).rgb * 0.1945946;
    c += texture(u_tex, v_uv - u_step * 1.0).rgb * 0.1945946;
    c += texture(u_tex, v_uv + u_step * 2.0).rgb * 0.1216216;
    c += texture(u_tex, v_uv - u_step * 2.0).rgb * 0.1216216;
    c += texture(u_tex, v_uv + u_step * 3.0).rgb * 0.054054;
    c += texture(u_tex, v_uv - u_step * 3.0).rgb * 0.054054;
    c += texture(u_tex, v_uv + u_step * 4.0).rgb * 0.016216;
    c += texture(u_tex, v_uv - u_step * 4.0).rgb * 0.016216;
    frag_color = vec4(c, 1.0);
}
"""

COMPOSITE_FRAG = """#version 330 core
in vec2 v_uv;
out vec4 frag_color;
uniform sampler2D u_scene;
uniform sampler2D u_bloom;
uniform float u_bloom_gain;
uniform float u_flash;
uniform float u_beat_flash;
uniform vec3 u_beat_color;
uniform vec2 u_resolution;
uniform vec2 u_tex_size;
uniform vec4 u_shock_waves[6];
uniform vec3 u_line_flow;      // [v2.43.46] V32 #1 (phase, strength, energy)
uniform vec3 u_shock_color;
uniform vec4 u_spec[6];
uniform float u_spectrum_opacity;
uniform vec4 u_laser_beams[15];   // [v2.43.58] V48 #7: (cx, cy, dirx, diry) radial beams
uniform int u_laser_beam_count;
uniform float u_laser_opacity;
uniform vec3 u_laser_color;
uniform float u_spotlight_opacity;
uniform vec3 u_spotlight_color;
uniform vec4 u_spot_cones[3];
uniform int u_spot_count;
uniform float u_ring_radius;
uniform float u_ring_inner;
uniform float u_ring_opacity;
uniform float u_ring_hue;   // [v2.43.49] V38 K: energy_ring hue rotation
uniform float u_scan_opacity;
uniform float u_scan_scroll;
uniform float u_scan_time;   // [v2.43.58] V48 #6 micro-noise clock
uniform float u_aura_opacity;
uniform vec3 u_aura_color;
uniform float u_aura_scale;
uniform float u_arc_opacity;
uniform float u_arc_energy;
uniform float u_arc_time;
uniform vec4 u_arc_lines[3];   // [v2.43.58] V48 #5: (y, angle, rel_energy, seed) x3
uniform float u_smoke_amt;
uniform float u_smoke_burst;
uniform float u_smoke_drift;
uniform float u_smoke_time;
// [v2.43.46] V32 procedural overlays
uniform float u_move_op;
uniform float u_move_phase;
uniform int u_move_count;
uniform vec3 u_move_color;
uniform float u_curtain_op;
uniform float u_curtain_phase;
uniform float u_flare_op;
uniform vec4 u_flares[4];
uniform vec3 u_flare_color;
uniform float u_wire_op;
uniform float u_wire_phase;
uniform float u_plasma_op;
uniform float u_plasma_phase;
uniform vec3 u_plasma_color;
uniform float u_aring_op;
uniform vec4 u_aring[6];
uniform vec3 u_aring_color;
uniform float u_tstop_op;
uniform float u_tstop_ring;
uniform float u_tstop_desat;   // [v2.43.49] V38 I: freeze desaturation
uniform float u_echo_op;
uniform sampler2D u_echo;

vec2 letterbox(vec2 uv) {
    float va = u_resolution.x / u_resolution.y;
    float ta = u_tex_size.x / u_tex_size.y;
    if (va > ta) {
        uv.x = (uv.x - 0.5) * (va / ta) + 0.5;
    } else {
        uv.y = (uv.y - 0.5) * (ta / va) + 0.5;
    }
    return uv;
}

vec3 neon_color(float t) {
    vec3 stops[4] = vec3[4](
        vec3(0.28235, 0.88235, 1.0),
        vec3(0.49020, 0.45098, 1.0),
        vec3(1.0, 0.32157, 0.83922),
        vec3(0.43922, 1.0, 0.85490));
    float pos = fract(t) * 3.0;
    int idx = min(int(pos), 2);
    return mix(stops[idx], stops[idx + 1], pos - float(idx));
}

float band_at(float dist, float radius, float half_width, float aa) {
    return 1.0 - smoothstep(half_width - aa, half_width + aa,
                            abs(dist - radius));
}

float smoke_hash(vec2 p) {
    return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}

float smoke_noise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    return mix(mix(smoke_hash(i), smoke_hash(i + vec2(1.0, 0.0)), u.x),
               mix(smoke_hash(i + vec2(0.0, 1.0)), smoke_hash(i + vec2(1.0, 1.0)), u.x),
               u.y);
}

// [v2.43.49] V38 Part 1: SAMPLE_spectrum rainbow (x-fixed, no rotation).
vec3 spectrum_color(float t) {
    vec3 col = vec3(1.00, 0.18, 0.80);
    col = mix(col, vec3(1.00, 0.20, 0.22), smoothstep(0.10, 0.20, t));
    col = mix(col, vec3(1.00, 0.53, 0.10), smoothstep(0.23, 0.33, t));
    col = mix(col, vec3(0.98, 0.85, 0.18), smoothstep(0.36, 0.46, t));
    col = mix(col, vec3(0.45, 0.95, 0.25), smoothstep(0.49, 0.57, t));
    col = mix(col, vec3(0.10, 0.85, 1.00), smoothstep(0.62, 0.72, t));
    col = mix(col, vec3(0.18, 0.35, 1.00), smoothstep(0.76, 0.86, t));
    col = mix(col, vec3(0.80, 0.20, 1.00), smoothstep(0.90, 1.00, t));
    return col;
}

// Interpolate the 24 measured levels at visual position t in [0, 1].
float spec_level(float t) {
    float pos = clamp(t, 0.0, 1.0) * 23.0;
    int i0 = int(floor(pos));
    int i1 = min(i0 + 1, 23);
    float f = pos - float(i0);
    float a = u_spec[i0 / 4][i0 % 4];
    float b = u_spec[i1 / 4][i1 % 4];
    return mix(a, b, f);
}

// HSV-box hue (0 = red); 0.53 is cyan. Used by ring/scanline (K).
vec3 hue_color(float h) {
    vec3 p = abs(fract(h + vec3(0.0, 2.0 / 3.0, 1.0 / 3.0)) * 6.0 - 3.0);
    return mix(vec3(1.0), clamp(p - 1.0, 0.0, 1.0), 0.85);
}

// [v2.43.58] V48 #6: deterministic 0..1 hash for scanline micro-noise.
float scan_hash(vec2 p) {
    return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}

void main() {
    vec3 c = texture(u_scene, v_uv).rgb;
    // [v2.43.46] V31 #1: stronger soft halo so mid-tone photos visibly glow;
    // still a screen-blend, so highlights are not clipped.
    vec3 bloom_add = texture(u_bloom, v_uv).rgb * u_bloom_gain * 1.6;
    c = 1.0 - (1.0 - c) * (1.0 - clamp(bloom_add, 0.0, 1.0));
    vec2 iuv = letterbox(v_uv);
    bool inside = iuv.x >= 0.0 && iuv.x <= 1.0
                  && iuv.y >= 0.0 && iuv.y <= 1.0;
    float aspect = u_tex_size.x / u_tex_size.y;
    float min_res = min(u_resolution.x, u_resolution.y);
    vec2 p = vec2((iuv.x - 0.5) * aspect, iuv.y - 0.5);
    // min-side units for rings/ripples: correct for portrait as well as
    // landscape (length(p) * min(1, aspect) shrinks rings by aspect^2
    // when the image is portrait).
    vec2 qmin = (iuv - 0.5)
                * vec2(max(aspect, 1.0), max(1.0 / aspect, 1.0));
    float rmin = length(qmin);
    float aa = max(fwidth(rmin) * 1.2, 0.0008);

    // energy_aura: halo outside the fitted rect (rect SDF approximation
    // of the CPU silhouette pixmap; tint is the fixed CPU color).
    if (u_aura_opacity > 0.001) {
        vec2 q = abs(p) - vec2(aspect * 0.5, 0.5);
        if (q.x > 0.0 || q.y > 0.0) {
            float d_out = length(max(q, vec2(0.0))) * min(1.0, aspect);
            float halo = exp(-d_out / max(0.012, 0.05 * u_aura_scale));
            c += u_aura_color * (halo * u_aura_opacity);
        }
    }

    if (inside) {
        // [v2.43.46] V32 #1 line_ripple: 20 flowing neon lines matching the
        // CPU _LineRippleItem (SAMPLE_line_ripple: thin glowing ribbons,
        // blue→cyan→magenta, drifting sideways).
        if (u_line_flow.y > 0.001) {
            float phase = u_line_flow.x;
            float strength = u_line_flow.y;
            float energy = clamp(u_line_flow.z, 0.0, 1.0);
            float amplitude = 0.055 + 0.085 * energy;
            float v = 1.0 - iuv.y;      // top-down, same as the CPU painter
            for (int i = 0; i < 20; i++) {
                float fi = float(i);
                float t = fi / 19.0;
                float base = 0.05 + 0.90 * t;
                float freq = 0.85 + 0.55 * sin(fi * 1.37 + 0.6);
                float ph = phase + fi * 0.55;
                float amp = amplitude
                          * (0.55 + 0.45 * sin(fi * 0.91 + phase * 0.17));
                float y = base + amp * sin(iuv.x * 6.2831853 * freq + ph)
                        + amp * 0.45 * sin(iuv.x * 6.2831853 * freq * 2.2
                                           - ph * 1.2 + fi * 0.8);
                float dist = abs(v - y);
                float core = exp(-pow(dist / 0.0016, 2.0));
                float body = exp(-pow(dist / 0.0045, 2.0));
                float halo = exp(-pow(dist / 0.018, 2.0));
                vec3 blue = vec3(0.06, 0.50, 1.00);
                vec3 cyan = vec3(0.08, 0.96, 1.00);
                vec3 magenta = vec3(0.98, 0.16, 0.78);
                vec3 ink = t < 0.5 ? mix(blue, cyan, t * 2.0)
                                  : mix(cyan, magenta, (t - 0.5) * 2.0);
                float depth = 0.55 + 0.45 * sin(fi * 1.71 + 0.4);
                c += (ink * halo * 0.20 + ink * body * 0.55
                      + vec3(1.0) * core * 0.55) * depth * strength;
            }
        }
        for (int i = 0; i < 6; i++) {
            vec4 w = u_shock_waves[i];
            if (w.y > 0.001) {
                c += u_shock_color
                     * (band_at(rmin, w.x, 0.00465, aa) * w.y);
            }
        }
        // energy_ring: outer (38,220,255) pen max(2px, short*0.0083),
        // inner (241,45,135) pen max(1.2px, short*0.0050), inner alpha
        // is the outer alpha * 0.72 (CPU _update_ring).
        if (u_ring_opacity > 0.001) {
            float hw_o = max(2.0 / min_res, 0.0083) * 0.5;
            float hw_i = max(1.2 / min_res, 0.0050) * 0.5;
            // [v2.43.49] V38 K: hues rotate slowly per beat (base cyan).
            c += hue_color(u_ring_hue)
                 * (band_at(rmin, u_ring_radius, hw_o, aa)
                    * u_ring_opacity);
            c += hue_color(u_ring_hue + 0.5)
                 * (band_at(rmin, u_ring_inner, hw_i, aa)
                    * u_ring_opacity * 0.72);
        }
        // [v2.43.58] V48 #7: laser_sweep is now RADIAL - 2-3 centers x 4-5
        // beams rotating slowly and continuously (contracts.laser_radial_beams;
        // centers re-placed per bar, angles never jump). The old top-down
        // slanted beam (V45 #2) is replaced. Beam texture (glow/core widths
        // and coefficients) is unchanged; the along-beam fade keeps the
        // source brightest and eases outward.
        if (u_laser_opacity > 0.001) {
            vec2 here = vec2(iuv.x * aspect, iuv.y);
            for (int i = 0; i < 15; i++) {
                if (i >= u_laser_beam_count) break;
                vec4 bm = u_laser_beams[i];
                vec2 cen = vec2(bm.x * aspect, bm.y);
                vec2 dir = normalize(vec2(bm.z * aspect, bm.w) + vec2(1e-5));
                vec2 dvec = here - cen;
                float along_t = clamp(dot(dvec, dir), 0.0, 1.8);
                float perp = length(dvec - dir * along_t);
                float glow = exp(-pow(perp / 0.024, 2.0)) * (115.0 / 255.0);
                float core = exp(-pow(perp / 0.0045, 2.0)) * (225.0 / 255.0);
                float fade = mix(1.0, 0.55, clamp(along_t / 1.4, 0.0, 1.0));
                c += (u_laser_color * glow
                      + vec3(0.80392, 0.98824, 1.0) * core) * u_laser_opacity * fade;
            }
        }
        // spotlight_laser: [v2.43.46] V31 #4: 2-3 cones aiming from an edge
        // source at a drifting focus point (direction: top/bottom/both).
        // Geometry comes from contracts.spotlight_cones via the adapter;
        // here we draw a soft wedge per cone in aspect-corrected space.
        if (u_spotlight_opacity > 0.001) {
            for (int i = 0; i < 3; i++) {
                if (i >= u_spot_count) break;
                vec4 cone = u_spot_cones[i];
                vec2 src = vec2(cone.x * aspect, cone.y);
                vec2 foc = vec2(cone.z * aspect, cone.w);
                vec2 here = vec2(iuv.x * aspect, iuv.y);
                vec2 axis = foc - src;
                float len = max(0.001, length(axis));
                vec2 dir = axis / len;
                vec2 d = here - src;
                float t = dot(d, dir);
                float perp = abs(d.x * dir.y - d.y * dir.x);
                float hw = max(0.012, t * 0.16);
                float along = smoothstep(0.0, 0.06, t)
                            * (1.0 - smoothstep(len * 0.85, len * 1.25, t));
                float beam = (1.0 - smoothstep(hw * 0.25, hw, perp)) * along;
                c += u_spotlight_color * beam * u_spotlight_opacity;
            }
        }
        // electric_arc: lightning across the fitted width. The CPU
        // path is an 18-point polyline with monotonic x, so the curve
        // is a function y(x) of two sine terms (CPU _update_arc);
        // distance is the vertical distance in short-side units (the
        // curve slope makes this an approximation of the true
        // polyline distance). Core pen max(1.6px, short*0.0074),
        // glow pen max(4.8px, short*0.0222) at alpha 60/255.
        // [v2.43.58] V48 #5: 3 arcs in one shader loop (no extra pass).
        // Per line: own y / angle / seed phase, and a relative energy
        // (0 until its staggered ignition delay has passed).
        if (u_arc_opacity > 0.001) {
            float x01 = iuv.x;
            float hw_c = max(2.0 / min_res, 0.0093) * 0.5;
            float hw_g = max(6.0 / min_res, 0.0280) * 0.5;
            for (int i = 0; i < 3; i++) {
                vec4 al = u_arc_lines[i];
                float rel = al.z;
                if (rel <= 0.001) continue;
                float seed = al.w;
                float curve = sin(x01 * 12.56636 + u_arc_time * 19.0 + seed * 17.0)
                              * (9.0 / min_res)
                            + sin(x01 * 79.9 + u_arc_time * 31.0 + seed * 29.0)
                              * (13.0 / min_res) * u_arc_energy;
                // [v2.43.43] FIX_PROMPT_V28 #1：座標定義は CPU 版に合わせる。
                float yline = (0.5 - al.x) - (x01 - 0.5) * tan(al.y);
                float dist = abs(qmin.y + curve - yline);
                // [v2.43.49] V38 K: arc drifts between blue-white and violet.
                vec3 arc_color = mix(vec3(0.35, 0.92, 1.00),
                                     vec3(0.78, 0.58, 1.00),
                                     0.5 + 0.5 * sin(u_arc_time * 0.8
                                                     + u_arc_energy * 3.0
                                                     + seed * 2.1));
                c += arc_color * (band_at(dist, 0.0, hw_g, aa)
                                  * (85.0 / 255.0)) * u_arc_opacity * rel;
                c += arc_color * band_at(dist, 0.0, hw_c, aa)
                     * u_arc_opacity * rel;
            }
        }
        // scanline: [v2.43.58] V48 #6 - pitch max(4px, short*0.012) so the
        // slow scroll reads as flow; color stays fixed cyan (38,220,255)
        // at alpha 80/255 and there is still NO kick reaction (the noise
        // below is a function of time only, identical with/without kicks).
        // Constant micro-noise: per-line flicker (10 Hz hash) plus a faint
        // per-block grain, both small enough not to shimmer on a still.
        if (u_scan_opacity > 0.001) {
            float pitch = max(4.0, min_res * 0.012);
            float row = (1.0 - v_uv.y) * u_resolution.y;
            float shifted = row + u_scan_scroll * u_resolution.y;
            float m = mod(shifted, pitch);
            if (m >= pitch * 0.54) {
                float line_id = floor(shifted / pitch);
                float t_q = floor(u_scan_time * 10.0);
                float flick = 0.82 + 0.36 * scan_hash(vec2(line_id * 0.37, t_q * 0.91));
                float grain = scan_hash(vec2(floor(iuv.x * 160.0) * 0.61,
                                             line_id * 3.1 + t_q * 7.7));
                float amt = (80.0 / 255.0) * u_scan_opacity * flick
                          + (grain - 0.5) * 0.05 * u_scan_opacity;
                c = mix(c, vec3(0.14902, 0.86275, 1.0), clamp(amt, 0.0, 1.0));
            }
        }
        // [v2.43.55] V45 #1: spectrum bars rest on the fitted bottom edge
        // (base_y = 0), are translucent (~0.62 body), carry a stronger
        // white-hot core and a longer upward streak. The old floor
        // reflection had no room left below the bars, so it became a
        // contact glow on the bottom edge instead.
        if (u_spectrum_opacity > 0.001) {
            float bars = 64.0;
            float pitch = 1.0 / bars;
            float bidx = floor(iuv.x / pitch);
            if (bidx >= 0.0 && bidx < bars) {
                float bt = (bidx + 0.5) / bars;
                float level = spec_level(bt);
                float on = smoothstep(0.012, 0.05, level);
                if (on > 0.001) {
                    vec3 scol = spectrum_color(bt);
                    float bar_w = pitch * 0.58;
                    float cx = (bidx + 0.5) * pitch;
                    float base_y = 0.0;             // iuv.y: 0 = fitted bottom
                    float bar_h = level * 0.46;
                    float top = base_y + bar_h;
                    float dx = abs(iuv.x - cx);
                    float op = u_spectrum_opacity * on;
                    vec2 half_sz = vec2(bar_w * 0.5, bar_h * 0.5);
                    vec2 ctr = vec2(cx, base_y + bar_h * 0.5);
                    float rad = min(bar_w * 0.42, bar_h * 0.5);
                    vec2 q = abs(vec2(iuv.x, iuv.y) - ctr) - (half_sz - rad);
                    float sdf = length(max(q, vec2(0.0)))
                              + min(max(q.x, q.y), 0.0) - rad;
                    float aaw = max(fwidth(sdf) * 1.2, 0.0006);
                    float mask = 1.0 - smoothstep(-aaw, aaw, sdf);
                    float vgrad = clamp((iuv.y - base_y) / max(bar_h, 1e-4),
                                        0.0, 1.0);
                    vec3 body = scol * (0.55 + 0.55 * vgrad);
                    body = mix(body, vec3(1.0),
                               smoothstep(0.55, 0.95, vgrad) * 0.55);
                    c = mix(c, body, mask * op * 0.62);
                    float glow = exp(-pow(dx / (bar_w * 1.6), 2.0))
                               * (0.12 + 0.22 * level);
                    float streak = exp(-max(iuv.y - top, 0.0) / 0.06)
                                 * step(top, iuv.y) * 0.36 * level
                                 * exp(-pow(dx / (bar_w * 0.8), 2.0));
                    c += scol * (glow + streak) * op;
                    float contact = exp(-iuv.y / 0.006) * mask;
                    c += vec3(0.85, 0.95, 1.0) * contact * 0.12 * op;
                }
            }
        }
        // [v2.43.46] V32 #2 procedural overlays -------------------------
        // [v2.43.49] V38 B: moving_light fixtures are FIXED at the frame
        // edges; only the beam direction sweeps. (iuv.y = 1 is the top.)
        if (u_move_op > 0.001) {
            vec3 acc = vec3(0.0);
            for (int i = 0; i < 4; i++) {
                if (i >= u_move_count) break;
                float fi = float(i);
                vec2 pos = vec2(0.16, 0.94);
                float base_ang = -2.2;                    // down-right
                if (i == 1) { pos = vec2(0.84, 0.94); base_ang = -0.94; }
                if (i == 2) { pos = vec2(0.50, 0.97); base_ang = -1.57; }
                if (i == 3) { pos = vec2(0.50, 0.05); base_ang = 1.57; }
                vec2 d = (iuv - pos) * vec2(aspect, 1.0);
                float r = length(d);
                // visible fixed lamp head + halo at the fixture
                float core = exp(-r * r / 0.0007) * 1.25;
                float glow = exp(-r * r / 0.012) * 0.4;
                float ang = base_ang
                          + 0.65 * sin(u_move_phase * (0.5 + 0.1 * fi)
                                       + fi * 1.7);
                vec2 bdir = vec2(cos(ang), sin(ang));
                float proj = dot(d, bdir);
                float perp = abs(d.x * bdir.y - d.y * bdir.x);
                // [v2.43.52] V42 #4: no hard half-plane cut at proj=0.
                // The old `proj > 0 ? ... : 0` produced a visible straight
                // step along the line through the fixture perpendicular to
                // the beam. Mirror spotlight_laser and fade in smoothly.
                float beam = exp(-perp * perp / 0.0006)
                           * exp(-max(proj, 0.0) * 1.8)
                           * smoothstep(0.0, 0.16, proj) * 0.5;
                // [v2.43.49] V38 K: each fixture cycles its own hue.
                vec3 fcol = mix(u_move_color,
                                hue_color(fract(fi * 0.37
                                                + u_move_phase * 0.03)),
                                0.65);
                acc += fcol * ((core + glow + beam)
                               * (0.6 + 0.4 * sin(fi * 2.3)));
            }
            c += acc * u_move_op;
        }
        // [v2.43.49] V38 C+K: laser_curtain 10 -> 7 beams each way, each
        // beam cycling its own hue (was fixed cyan / magenta).
        if (u_curtain_op > 0.001) {
            for (int i = 0; i < 7; i++) {
                float fi = float(i);
                float x = (fi + 0.5) / 7.0 + 0.03 * sin(u_curtain_phase * 1.3 + fi);
                float dx = abs(iuv.x - x);
                c += hue_color(fract(fi * 0.16 + u_curtain_phase * 0.05))
                   * exp(-dx * dx / 0.00002);
                float y = (fi + 0.5) / 7.0
                        + 0.03 * cos(u_curtain_phase * 1.1 + fi * 1.7);
                float dy = abs(iuv.y - y);
                c += hue_color(fract(fi * 0.16 + 0.5 + u_curtain_phase * 0.05))
                   * exp(-dy * dy / 0.00002);
            }
            c *= (1.0 + 0.6 * u_curtain_op);
        }
        // flare_burst: star flares at up to four points.
        if (u_flare_op > 0.001) {
            for (int i = 0; i < 4; i++) {
                vec4 flare = u_flares[i];
                if (flare.w <= 0.001) continue;
                vec2 d = (iuv - flare.xy) * vec2(aspect, 1.0);
                float r = length(d);
                float size = max(0.05, flare.z);
                float core = exp(-r * r / max(0.0002, size * size * 0.02));
                float ang = atan(d.y, d.x);
                float rays = pow(abs(cos(ang * 4.0)), 18.0)
                           + 0.7 * pow(abs(cos(ang * 3.0 + 0.5)), 26.0);
                float streak = rays * exp(-r / size);
                c += u_flare_color * (core + streak * 0.6) * flare.w;
            }
        }
        // wireframe_space: perspective neon grid.
        if (u_wire_op > 0.001) {
            vec2 gp = (iuv - 0.5) * vec2(aspect, 1.0);
            float z = 1.0 / max(0.08, abs(gp.y) + 0.12);
            vec2 grid = vec2(gp.x * z, z * 2.0 + u_wire_phase * 3.0);
            vec2 g = abs(fract(grid) - 0.5);
            float line = 1.0 - smoothstep(0.0, 0.06, min(g.x, g.y));
            float fade = exp(-abs(gp.y) * 3.0);
            // [v2.43.49] V38 K: grid hue drifts cyan -> violet with depth.
            vec3 wcol = hue_color(fract(0.53 + abs(gp.y) * 0.55
                                        + u_wire_phase * 0.05));
            c += wcol * line * fade * u_wire_op * 0.8;
        }
        // plasma_burst: expanding noisy rings from the center.
        if (u_plasma_op > 0.001) {
            vec2 d = (iuv - 0.5) * vec2(aspect, 1.0);
            float r = length(d);
            float ring = 0.0;
            for (int i = 0; i < 3; i++) {
                float rad = fract(u_plasma_phase * 0.6 + float(i) / 3.0) * 0.9;
                ring += exp(-pow((r - rad) / 0.035, 2.0)) * (1.0 - rad);
            }
            float n = smoke_noise(d * 12.0 + u_plasma_phase * 3.0);
            // [v2.43.49] V38 K: plasma rings sweep the full hue range.
            c += hue_color(fract(n * 0.9 + u_plasma_phase * 0.08))
                 * ring * (0.5 + 0.5 * n) * u_plasma_op;
        }
        // [v2.43.49] V38 H+K: audio_ring - smaller base radius so the
        // full circle stays inside the fitted rect (was clipped at the
        // top/bottom edges), per-bin rainbow colour, stronger response.
        if (u_aring_op > 0.001) {
            vec2 d = (iuv - 0.5) * vec2(aspect, 1.0);
            float r = length(d);
            // [v2.43.52] V42 #3: the bin number jumped 23 -> 0 at the atan
            // wrap (9 o'clock), so the radius term (1 - bin/23) * 0.08
            // stepped by 0.08 there (and a little at every bin edge).
            // Interpolate the 24 levels around the circle and use a
            // periodic radius term: continuous everywhere, incl. the wrap.
            float a01 = atan(d.y, d.x) / 6.2831853 + 0.5;   // 0..1
            float fb = a01 * 24.0;
            int b0 = int(floor(fb)) % 24;
            int b1 = (b0 + 1) % 24;
            float bt = fb - floor(fb);
            float l0 = u_aring[b0 / 4][b0 % 4];
            float l1 = u_aring[b1 / 4][b1 % 4];
            float level = mix(l0, l1, bt);
            float radius = 0.20 + 0.04 * (1.0 + cos(a01 * 6.2831853))
                         + level * 0.13;
            float ring = exp(-pow((r - radius) / 0.02, 2.0));
            float inner = exp(-pow((r - 0.165) / 0.006, 2.0)) * 0.4;
            vec3 bcol = hue_color(a01);      // continuous; 0/1 both red
            c += (bcol * ring + hue_color(0.53) * inner) * u_aring_op;
        }
        // [v2.43.49] V38 I: time_stop - contracting freeze ring plus a
        // desaturation veil while the layer clock is held (adapter).
        if (u_tstop_op > 0.001) {
            vec2 d = (iuv - 0.5) * vec2(aspect, 1.0);
            float r = length(d);
            float ring = exp(-pow((r - u_tstop_ring) / 0.03, 2.0));
            c += vec3(0.90, 0.97, 1.00) * ring * u_tstop_op;
        }
        if (u_tstop_desat > 0.001) {
            float luma = dot(c, vec3(0.2126, 0.7152, 0.0722));
            c = mix(c, vec3(luma), clamp(u_tstop_desat * 0.55, 0.0, 1.0));
        }
        // [v2.43.49] V38 G: motion_echo - normal-alpha mix toward the
        // smeared history frame so the PAST image's shape stays readable
        // (was a screen blend, indistinguishable from glow).
        if (u_echo_op > 0.001) {
            vec3 echo = texture(u_echo, v_uv).rgb;
            c = mix(c, echo, clamp(u_echo_op, 0.0, 1.0));
        }
    }

    // [v2.43.49] V38 A smoke (full rework): domain-warped billow fbm so
    // the layer reads as soft volumetric mist with internal density
    // variation - not a flat flash. Burst puffs rise from the bottom
    // edge on kicks; drift is a slow ambient haze. Opacity is capped
    // (0.42) so the photo stays readable.
    if (inside && u_smoke_amt > 0.001) {
        float t = u_smoke_time;
        // [v2.43.55] V45 #5: much slower drift (0.02 instead of 0.10) so the
        // pattern flows instead of shimmering in place.
        vec2 suv = vec2(iuv.x * aspect * 2.0, iuv.y * 3.0 - t * 0.02);
        vec2 warp = vec2(
            smoke_noise(suv * 1.7 + vec2(0.0, -t * 0.012)),
            smoke_noise(suv * 1.7 + vec2(7.3, t * 0.010)));
        vec2 wuv = suv + (warp - 0.5) * 1.1;
        float base = smoke_noise(wuv) * 0.55
                   + smoke_noise(wuv * 2.13 + 5.7) * 0.30
                   + smoke_noise(wuv * 4.31 + 11.3) * 0.15;
        float billow = 1.0 - abs(2.0 * base - 1.0);
        float density = clamp(billow * 0.65 + base * 0.45, 0.0, 1.0);
        float from_bottom = 1.0 - iuv.y;                    // iuv.y=1 is top
        // Coverage stays in the 30-50% band: thin drift + a bottom-local puff.
        float drift = smoothstep(0.78, 0.92, density) * 0.55 * u_smoke_drift;
        float burst = smoothstep(0.35, 0.88, density + 0.30 * from_bottom)
                    * pow(from_bottom, 2.5) * 0.22 * u_smoke_burst;
        float amt = clamp((drift + burst) * u_smoke_amt, 0.0, 0.30);
        vec3 smoke_col = mix(vec3(0.32, 0.35, 0.42), vec3(0.88, 0.90, 0.94),
                             clamp(density * 0.75 + base * 0.25, 0.0, 1.0));
        c = mix(c, smoke_col, amt);
    }

    vec3 bf_add = u_beat_color * clamp(u_beat_flash, 0.0, 0.12);   // [v2.43.39] 安全上限0.12
    c = 1.0 - (1.0 - c) * (1.0 - clamp(bf_add, 0.0, 1.0));
    c += vec3(0.839, 0.965, 1.0) * clamp(u_flash, 0.0, 0.12);
    frag_color = vec4(c, 1.0);
}
"""


ECHO_FRAG = """#version 330 core
in vec2 v_uv;
out vec4 frag_color;
uniform sampler2D u_tex;
uniform sampler2D u_prev;
uniform float u_decay;
uniform float u_kick;    // [v2.43.58] V48 #4 kick envelope 0..1
uniform float u_time;    // [v2.43.58] V48 #4 ghost-offset rotation clock
// [v2.43.49] V38 G: motion_echo history - temporal blend toward the
// previous echo (was max(), a glow-like brightening). u_decay is the
// retained-history weight; DROP resets it to 0 in the adapter.
// [v2.43.58] V48 #4: retention is now the decay value itself (adapter
// supplies ~0.90-0.95 per 60fps frame, half-life 0.12-0.23 s), and the
// history is sampled with a slight kick-driven zoom/offset so a still
// image also shows a moving ghost edge on beats.
void main() {
    vec3 cur = texture(u_tex, v_uv).rgb;
    vec2 euv = v_uv;
    float ang = u_time * 0.9;
    vec2 off = vec2(cos(ang), sin(ang)) * 0.005 * clamp(u_kick, 0.0, 1.0);
    euv = 0.5 + (euv - 0.5) * (1.0 - 0.012 * clamp(u_kick, 0.0, 1.0)) + off;
    vec3 prev = texture(u_prev, clamp(euv, 0.0, 1.0)).rgb;
    // [v2.43.59] V49: epsilon pull toward cur so the RGBA8 history
    // reaches cur in finite frames instead of sticking at a rounding
    // fixed point (e.g. delta 7/255 at decay 0.9328). eps is at least
    // 0.5/255 per frame and scales with (1-decay) so the pull stays
    // time-proportional at low frame rates; retention, echo_op and
    // the kick zoom/offset are unchanged.
    float decay = clamp(u_decay, 0.0, 1.0);
    float eps = max(0.5, 0.5 * (1.0 - decay) / 0.0672) / 255.0;
    vec3 diff = prev - cur;
    diff = sign(diff) * max(abs(diff) - eps, 0.0);
    frag_color = vec4(cur + diff * decay, 1.0);
}
"""


PARTICLE_VERT = """#version 330 core
layout(location = 0) in vec2 a_pos;
layout(location = 1) in vec4 a_color;
layout(location = 2) in float a_size;
uniform vec2 u_resolution;
uniform vec2 u_tex_size;
out vec4 v_color;
void main() {
    float va = u_resolution.x / u_resolution.y;
    float ta = u_tex_size.x / u_tex_size.y;
    // a_pos: short-side units from the fitted center, y down (the
    // adapter's simulation space, mirroring CPU scene coordinates).
    vec2 ruv = vec2(0.5 + a_pos.x * min(1.0, 1.0 / ta),
                    0.5 + a_pos.y * min(1.0, ta));
    vec2 iuv = vec2(ruv.x, 1.0 - ruv.y);
    vec2 wuv = iuv;
    if (va > ta) {
        wuv.x = (iuv.x - 0.5) * (ta / va) + 0.5;
    } else {
        wuv.y = (iuv.y - 0.5) * (va / ta) + 0.5;
    }
    float fw = va > ta ? u_resolution.y * ta : u_resolution.x;
    float fh = va > ta ? u_resolution.y : u_resolution.x / ta;
    gl_PointSize = max(1.5, a_size * min(fw, fh) * 1.7);
    v_color = a_color;
    gl_Position = vec4(wuv * 2.0 - 1.0, 0.0, 1.0);
}
"""

PARTICLE_FRAG = """#version 330 core
in vec4 v_color;
out vec4 frag_color;
void main() {
    // [v2.43.36] レーザースイープと同じ「外側は色のグロー + 中心は白く芯」の光。
    // d: 0=中心, 1=縁。広めのグロー + 細い白コア、加算ブレンド前提。
    float d = length(gl_PointCoord - 0.5) * 2.0;
    float base = min(1.0, v_color.a * 1.5);
    float glow = exp(-pow(d / 0.62, 2.0)) * (115.0 / 255.0);      // 外側のソフトグロー
    float core = exp(-pow(d / 0.22, 2.0)) * (225.0 / 255.0);      // 中心の芯
    float a = base * clamp(glow + core, 0.0, 1.0);
    if (a <= 0.003) discard;
    vec3 rgb = v_color.rgb * (0.85 + 0.15 * clamp(glow + core, 0.0, 1.0))
               + vec3(0.80392, 0.98824, 1.0) * core;             // 白芯 (laser core)
    frag_color = vec4(rgb, a);
}
"""


@dataclass
class GpuFxParams:
    """All visual parameters for one frame (post-envelope values)."""

    scale: float = 1.0
    origin: tuple = (0.5, 0.5)
    ripple_str: float = 0.0
    ripple_shift: float = 0.022
    ripple_phase: float = 0.0
    ripple2_str: float = 0.0
    ripple2_phase: float = 0.0
    vortex_angle: float = 0.0
    vortex_str: float = 0.0
    tunnel_phase: float = 0.0
    tunnel_str: float = 0.0
    glitch_amt: float = 0.0
    glitch_phase: float = 0.0
    prism_amt: float = 0.0
    tint_color: tuple = (0.0, 0.0, 0.0)
    tint_mix: float = 0.0
    split_amt: float = 0.0        # [v2.43.46] V31 #5 screen_split
    split_mode: int = 0
    split_off: float = 0.0
    smoke_amt: float = 0.0        # [v2.43.46] V31 #6 smoke
    smoke_burst: float = 0.0
    smoke_drift: float = 0.0
    smoke_time: float = 0.0
    # [v2.43.46] V32 procedural effects
    metal_amt: float = 0.0
    metal_phase: float = 0.0
    psort_amt: float = 0.0
    psort_threshold: float = 0.5
    colorliq_amt: float = 0.0
    colorliq_phase: float = 0.0
    dirshock_amt: float = 0.0
    dirshock_dir: tuple = (0.0, 0.0)
    move_op: float = 0.0
    move_phase: float = 0.0
    move_count: int = 0
    move_color: tuple = (1.0, 1.0, 1.0)
    curtain_op: float = 0.0
    curtain_phase: float = 0.0
    flare_op: float = 0.0
    flares: tuple = ()
    flare_color: tuple = (1.0, 1.0, 1.0)
    wire_op: float = 0.0
    wire_phase: float = 0.0
    plasma_op: float = 0.0
    plasma_phase: float = 0.0
    plasma_color: tuple = (1.0, 1.0, 1.0)
    aring_op: float = 0.0
    aring: tuple = ()
    aring_color: tuple = (1.0, 1.0, 1.0)
    tstop_op: float = 0.0
    tstop_ring: float = 0.0
    tstop_desat: float = 0.0      # [v2.43.49] V38 I freeze veil
    echo_op: float = 0.0
    echo_decay: float = 0.8
    echo_kick: float = 0.0    # [v2.43.58] V48 #4
    echo_time: float = 0.0    # [v2.43.58] V48 #4
    bloom_str: float = 0.0
    flash: float = 0.0
    beat_flash: float = 0.0
    beat_color: tuple = (1.0, 1.0, 1.0)
    # Phase 2A graphic effects
    outline_color: tuple = (0.0, 0.0, 0.0)
    outline_opacity: float = 0.0
    outline_echo_scale: float = 1.0       # [v2.43.42] GPU輪郭エコー
    outline_echo_opacity: float = 0.0
    line_waves: tuple = ()    # up to 8 x (radius, alpha), radius in
    shock_waves: tuple = ()   # up to 6 x (radius, alpha), short-side units
    line_flow: tuple = (0.0, 0.0, 0.0)   # [v2.43.46] V32 #1 (phase, strength, energy)
    line_color: tuple = (0.0, 0.0, 0.0)
    shock_color: tuple = (0.0, 0.0, 0.0)
    spectrum: tuple = (0.0,) * 24
    spectrum_opacity: float = 0.0
    laser_beams: tuple = ()    # [v2.43.58] V48 #7: up to 15 x (cx, cy, dirx, diry), cy/dir in iuv space (y up)
    laser_opacity: float = 0.0
    laser_color: tuple = (0.0, 0.0, 0.0)
    spotlight_x: float = 0.5
    spotlight_swing: float = 0.0
    spotlight_opacity: float = 0.0
    spotlight_color: tuple = (0.0, 0.0, 0.0)
    spotlight_cones: tuple = ()   # [v2.43.46] up to 3 x (sx, sy, fx, fy) in iuv space
    ring_radius: float = 0.0
    ring_inner: float = 0.0
    ring_opacity: float = 0.0
    ring_hue: float = 0.53        # [v2.43.49] V38 K (0.53 = cyan)
    scan_opacity: float = 0.0
    scan_scroll: float = 0.0  # in image heights (CPU offset / height)
    scan_time: float = 0.0    # [v2.43.58] V48 #6 micro-noise clock
    aura_opacity: float = 0.0
    aura_color: tuple = (0.0, 0.0, 0.0)
    aura_scale: float = 1.0
    # Phase 3A: electric_arc + particles
    arc_opacity: float = 0.0
    arc_energy: float = 0.0
    arc_time: float = 0.0
    arc_lines: tuple = ()     # [v2.43.58] V48 #5: up to 3 x (y, angle, rel_energy, seed)
    particles: tuple = ()     # up to 96 x (x, y, diameter, r, g, b, a);
                              # x/y/diameter in short-side units from
                              # the fitted center, y down


class QualityGovernor:
    """Frame-time driven quality ladder (auto-degrade).

    Levels (render cost decreases as the level rises):
      0: full (scene 1.0x, bloom at 1/4)
      1: bloom at 1/8
      2: scene 0.75x, bloom off
      3: scene 0.55x, bloom off
    In "auto" the level is evaluated every 30 observed frames from the
    mean paint time: it rises when the mean exceeds the budget and
    falls after 4 consecutive evaluations well under budget, with a
    minimum dwell of 1.5 s between changes (hysteresis, no flapping).
    The fixed modes pin the level: high=0, medium=1, low=2.
    """

    MAX_LEVEL = 3
    _FIXED = {"high": 0, "medium": 1, "low": 2}
    _EVAL_FRAMES = 30
    _DWELL_S = 1.5

    def __init__(self, budget_ms: float = 5.0) -> None:
        self.budget_ms = float(budget_ms)
        self.mode = "auto"
        self.level = 0
        self._frames = 0
        self._total_ms = 0.0
        self._good_streak = 0
        self._last_change_s = -10.0

    def set_mode(self, mode: object) -> None:
        value = str(mode or "auto").lower()
        self.mode = value if value in ("auto", "high", "medium", "low") \
            else "auto"
        fixed = self._FIXED.get(self.mode)
        if fixed is not None:
            self.level = fixed

    def set_budget_ms(self, budget_ms: float) -> None:
        self.budget_ms = max(0.1, float(budget_ms))

    def observe(self, paint_ms: float, now_s: float) -> int:
        """Feed one frame's paint time; returns the current level."""
        if self.mode != "auto":
            return self.level
        self._frames += 1
        self._total_ms += paint_ms
        if self._frames < self._EVAL_FRAMES:
            return self.level
        avg = self._total_ms / self._frames
        self._frames = 0
        self._total_ms = 0.0
        dwell_ok = now_s - self._last_change_s >= self._DWELL_S
        if avg > self.budget_ms:
            self._good_streak = 0
            if dwell_ok and self.level < self.MAX_LEVEL:
                self.level += 1
                self._last_change_s = now_s
        elif avg < self.budget_ms * 0.4:
            self._good_streak += 1
            if self._good_streak >= 4 and dwell_ok and self.level > 0:
                self.level -= 1
                self._good_streak = 0
                self._last_change_s = now_s
        else:
            self._good_streak = 0
        return self.level

    def render_plan(self) -> tuple:
        """(scene_scale, bloom_divisor, bloom_gain) for the level."""
        if self.level <= 0:
            return 1.0, 4, 1.0
        if self.level == 1:
            return 1.0, 8, 1.0
        if self.level == 2:
            return 0.75, 4, 0.0
        return 0.55, 4, 0.0


class ShaderEffectView(QOpenGLWidget):
    """OpenGL view that renders one image through the shader pipeline."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        fmt = QSurfaceFormat()
        fmt.setVersion(3, 3)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        fmt.setSwapInterval(1)
        self.setFormat(fmt)
        # 初回描画前のフラッシュ防止: GL コンテキストが準備できるまで
        # ウィジェットが白く見えないよう、背景をアプリと同じ黒にする。
        try:
            self.setAutoFillBackground(True)
            palette = self.palette()
            palette.setColor(QPalette.ColorRole.Window, QColor(0, 0, 0))
            self.setPalette(palette)
        except Exception:
            pass
        self.gl_ready = False
        self.gl_error = ""
        self.renderer_info = ""
        self._gl = None
        self._programs: dict = {}
        self._vao: QOpenGLVertexArrayObject | None = None
        self._vbo: QOpenGLBuffer | None = None
        self._particle_vao: QOpenGLVertexArrayObject | None = None
        self._particle_vbo: QOpenGLBuffer | None = None
        self._texture: QOpenGLTexture | None = None
        self._pending_image: QImage | None = None
        self._texture_dirty = False
        self._tex_size = (1, 1)
        self._chroma = 0.0
        self._params = GpuFxParams()
        self._governor = QualityGovernor()
        self._scene_size = (0, 0)
        self._bloom_size = (0, 0)
        self._fbo_scene: QOpenGLFramebufferObject | None = None
        self._fbo_a: QOpenGLFramebufferObject | None = None
        self._fbo_b: QOpenGLFramebufferObject | None = None
        self._target_size = (0, 0)
        # statistics (Phase 0 compatible + frame-time distribution)
        self.stat_frames = 0
        self.stat_paint_ms_total = 0.0
        self.stat_paint_ms_max = 0.0
        self.stat_frame_times: list = []

    # ------------------------------------------------------------- public
    def set_image(self, image: QImage) -> None:
        if image is None or image.isNull():
            return
        self._pending_image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        self._texture_dirty = True
        self.update()

    def set_frame_params(self, params: GpuFxParams) -> None:
        self._params = params
        self.update()

    def frame_params(self) -> GpuFxParams:
        return self._params

    def set_quality_mode(self, mode: object) -> None:
        """fx_quality setting: auto / high / medium / low."""
        self._governor.set_mode(mode)

    def set_frame_budget_ms(self, budget_ms: float) -> None:
        """Test hook: shrink the auto-degrade budget to force levels."""
        self._governor.set_budget_ms(budget_ms)

    @property
    def quality_level(self) -> int:
        return self._governor.level

    def set_chroma_amount(self, amount: float) -> None:
        """Phase 0 compatibility: direct chromatic offset (0.0..0.05)."""
        self._chroma = max(0.0, min(0.05, float(amount)))
        self.update()

    def chroma_amount(self) -> float:
        return self._chroma

    def reset_stats(self) -> None:
        self.stat_frames = 0
        self.stat_paint_ms_total = 0.0
        self.stat_paint_ms_max = 0.0
        self.stat_frame_times = []

    @property
    def stat_paint_p95_ms(self) -> float:
        if not self.stat_frame_times:
            return 0.0
        ordered = sorted(self.stat_frame_times)
        idx = min(len(ordered) - 1, int(len(ordered) * 0.95))
        return ordered[idx]

    # ------------------------------------------------------------- GL setup
    def initializeGL(self) -> None:
        try:
            from PySide6.QtOpenGL import QOpenGLFunctions_3_3_Core

            core = QOpenGLFunctions_3_3_Core()
            core.initializeOpenGLFunctions()
            self._gl = core
            renderer = core.glGetString(_GL_RENDERER)
            version = core.glGetString(_GL_VERSION)
            self.renderer_info = f"{renderer} / {version}"
        except Exception:
            self.renderer_info = "(renderer string unavailable)"
            self.gl_error = "QOpenGLFunctions_3_3_Core unavailable"
            return

        sources = {
            "displace": DISPLACE_FRAG,
            "extract": EXTRACT_FRAG,
            "blur": BLUR_FRAG,
            "composite": COMPOSITE_FRAG,
            "echo": ECHO_FRAG,
        }
        for name, frag_src in sources.items():
            program = QOpenGLShaderProgram(self)
            if not program.addShaderFromSourceCode(
                    QOpenGLShader.ShaderTypeBit.Vertex, VERT_SRC):
                self.gl_error = f"{name} vertex shader: " + program.log()
                return
            if not program.addShaderFromSourceCode(
                    QOpenGLShader.ShaderTypeBit.Fragment, frag_src):
                self.gl_error = f"{name} fragment shader: " + program.log()
                return
            if not program.link():
                self.gl_error = f"{name} link: " + program.log()
                return
            self._programs[name] = program

        # Sampler units are constant across all passes; assign them
        # once here with raw glUniform1i. setUniformValue(name, int)
        # silently leaves sampler uniforms at 0 (verified on PySide6:
        # u_bloom stayed 0, so the composite sampled the scene texture
        # as "bloom" and screen-blended the image with itself at gain
        # 1.0 -- the whole picture washed out on the GPU path no
        # matter which effects were enabled).
        sampler_units = {
            "displace": (("u_tex", 0),),
            "extract": (("u_tex", 0),),
            "blur": (("u_tex", 0),),
            "composite": (("u_scene", 0), ("u_bloom", 1), ("u_echo", 2)),
            "echo": (("u_tex", 0), ("u_prev", 1)),
        }
        for prog_name, samplers in sampler_units.items():
            sampler_prog = self._programs[prog_name]
            sampler_prog.bind()
            for uniform_name, unit in samplers:
                location = sampler_prog.uniformLocation(uniform_name)
                if location >= 0:
                    core.glUniform1i(location, unit)
            sampler_prog.release()

        import struct

        vertices = (-1.0, -1.0, 1.0, -1.0, -1.0, 1.0, 1.0, 1.0)
        self._vao = QOpenGLVertexArrayObject(self)
        self._vao.create()
        self._vao.bind()
        self._vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self._vbo.create()
        self._vbo.bind()
        self._vbo.allocate(struct.pack("8f", *vertices), 8 * 4)
        for program in self._programs.values():
            program.bind()
            program.enableAttributeArray(0)
            program.setAttributeBuffer(0, _GL_FLOAT, 0, 2)
            program.release()
        self._vbo.release()
        self._vao.release()

        program = QOpenGLShaderProgram(self)
        if not program.addShaderFromSourceCode(
                QOpenGLShader.ShaderTypeBit.Vertex, PARTICLE_VERT):
            self.gl_error = "particles vertex shader: " + program.log()
            return
        if not program.addShaderFromSourceCode(
                QOpenGLShader.ShaderTypeBit.Fragment, PARTICLE_FRAG):
            self.gl_error = "particles fragment shader: " + program.log()
            return
        if not program.link():
            self.gl_error = "particles link: " + program.log()
            return
        self._programs["particles"] = program
        self._particle_vao = QOpenGLVertexArrayObject(self)
        self._particle_vao.create()
        self._particle_vao.bind()
        self._particle_vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self._particle_vbo.create()
        self._particle_vbo.setUsagePattern(
            QOpenGLBuffer.UsagePattern.DynamicDraw)
        self._particle_vbo.bind()
        self._particle_vbo.allocate(_MAX_PARTICLES * 7 * 4)
        program.bind()
        program.enableAttributeArray(0)
        program.enableAttributeArray(1)
        program.enableAttributeArray(2)
        program.setAttributeBuffer(0, _GL_FLOAT, 0, 2, 28)
        program.setAttributeBuffer(1, _GL_FLOAT, 12, 4, 28)
        program.setAttributeBuffer(2, _GL_FLOAT, 8, 1, 28)
        program.release()
        self._particle_vbo.release()
        self._particle_vao.release()

        self._gl.glClearColor(0.0, 0.0, 0.0, 1.0)
        self.gl_ready = True
        if self._pending_image is not None:
            self._upload_texture()
            self._texture_dirty = False

    def _upload_texture(self) -> None:
        img = self._pending_image.mirrored()
        if self._texture is not None:
            self._texture.destroy()
            self._texture = None
        texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
        texture.setData(img)
        texture.setMinificationFilter(QOpenGLTexture.Filter.Linear)
        texture.setMagnificationFilter(QOpenGLTexture.Filter.Linear)
        texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
        self._texture = texture
        self._tex_size = (img.width(), img.height())

    def _ensure_targets(self, width: int, height: int,
                        scene_scale: float, bloom_div: int) -> None:
        sw = max(1, round(width * scene_scale))
        sh = max(1, round(height * scene_scale))
        bw = max(1, sw // bloom_div)
        bh = max(1, sh // bloom_div)
        key = (sw, sh, bw, bh)
        if self._target_size == key and self._fbo_scene is not None:
            return
        self._fbo_scene = QOpenGLFramebufferObject(sw, sh)
        self._fbo_a = QOpenGLFramebufferObject(bw, bh)
        self._fbo_b = QOpenGLFramebufferObject(bw, bh)
        # [v2.43.46] V32 #2: motion_echo history (ping-pong at scene size).
        self._fbo_echo = QOpenGLFramebufferObject(sw, sh)
        self._fbo_echo_prev = QOpenGLFramebufferObject(sw, sh)
        self._echo_dirty = True
        self._target_size = key
        self._scene_size = (sw, sh)
        self._bloom_size = (bw, bh)

    def _bloom_passes(self, gl, p, bw: int, bh: int) -> None:
        # Pass 2: bloom extract -> bloom A
        self._fbo_a.bind()
        gl.glViewport(0, 0, bw, bh)
        prog = self._programs["extract"]
        prog.bind()
        prog.setUniformValue1f("u_bloom_str", float(p.bloom_str))
        gl.glActiveTexture(_GL_TEXTURE0)
        gl.glBindTexture(_GL_TEXTURE_2D, self._fbo_scene.texture())
        prog.setUniformValue("u_tex", 0)
        self._vao.bind()
        gl.glDrawArrays(_GL_TRIANGLE_STRIP, 0, 4)
        self._vao.release()
        prog.release()
        self._fbo_a.release()

        # Pass 3: blur H (A -> B)
        self._fbo_b.bind()
        gl.glViewport(0, 0, bw, bh)
        prog = self._programs["blur"]
        prog.bind()
        prog.setUniformValue("u_step", QVector2D(1.0 / bw, 0.0))
        gl.glActiveTexture(_GL_TEXTURE0)
        gl.glBindTexture(_GL_TEXTURE_2D, self._fbo_a.texture())
        prog.setUniformValue("u_tex", 0)
        self._vao.bind()
        gl.glDrawArrays(_GL_TRIANGLE_STRIP, 0, 4)
        self._vao.release()
        prog.release()
        self._fbo_b.release()

        # Pass 4: blur V (B -> A)
        self._fbo_a.bind()
        gl.glViewport(0, 0, bw, bh)
        prog = self._programs["blur"]
        prog.bind()
        prog.setUniformValue("u_step", QVector2D(0.0, 1.0 / bh))
        gl.glActiveTexture(_GL_TEXTURE0)
        gl.glBindTexture(_GL_TEXTURE_2D, self._fbo_b.texture())
        prog.setUniformValue("u_tex", 0)
        self._vao.bind()
        gl.glDrawArrays(_GL_TRIANGLE_STRIP, 0, 4)
        self._vao.release()
        prog.release()
        self._fbo_a.release()


    # ------------------------------------------------------------- paint
    def paintGL(self) -> None:
        t0 = time.perf_counter()
        gl = self._gl
        if gl is None:
            return
        gl.glBindFramebuffer(_GL_FRAMEBUFFER, self.defaultFramebufferObject())
        gl.glClear(_GL_COLOR_BUFFER_BIT)
        if not self.gl_ready or not self._programs:
            return
        if self._texture_dirty and self._pending_image is not None:
            self._upload_texture()
            self._texture_dirty = False
        if self._texture is None:
            return
        dpr = self.devicePixelRatioF()
        width = max(1, int(self.width() * dpr))
        height = max(1, int(self.height() * dpr))
        scene_scale, bloom_div, bloom_gain = self._governor.render_plan()
        self._ensure_targets(width, height, scene_scale, bloom_div)
        sw, sh = self._scene_size
        bw, bh = self._bloom_size
        p = self._params

        # Pass 1: displacement + color -> scene FBO (possibly at a
        # reduced internal scale; the shader math is aspect-based, so
        # only the target size and viewport change)
        self._fbo_scene.bind()
        gl.glViewport(0, 0, sw, sh)
        # [v2.43.37] 防御的に2重に：Pass1 開始時はブレンド無効＋バッファクリア。
        # パーティクルパス等の状態漏れで fbo_scene への加算蓄積（全面白化）を防ぐ。
        gl.glDisable(_GL_BLEND)
        try:
            gl.glClearColor(0.0, 0.0, 0.0, 1.0)
            gl.glClear(_GL_COLOR_BUFFER_BIT)
        except Exception:
            pass
        prog = self._programs["displace"]
        prog.bind()
        prog.setUniformValue("u_resolution", QVector2D(width, height))
        prog.setUniformValue(
            "u_tex_size", QVector2D(self._tex_size[0], self._tex_size[1]))
        prog.setUniformValue("u_bg", QVector4D(0.0, 0.0, 0.0, 1.0))
        prog.setUniformValue1f("u_scale", float(p.scale))
        prog.setUniformValue("u_origin", QVector2D(p.origin[0], p.origin[1]))
        prog.setUniformValue1f("u_ripple_str", float(p.ripple_str))
        prog.setUniformValue1f("u_ripple_shift", float(p.ripple_shift))
        prog.setUniformValue1f("u_ripple_phase", float(p.ripple_phase))
        prog.setUniformValue1f("u_ripple2_str", float(p.ripple2_str))
        prog.setUniformValue1f("u_ripple2_phase", float(p.ripple2_phase))
        prog.setUniformValue1f("u_vortex_angle", float(p.vortex_angle))
        prog.setUniformValue1f("u_vortex_str", float(p.vortex_str))
        prog.setUniformValue1f("u_tunnel_phase", float(p.tunnel_phase))
        prog.setUniformValue1f("u_tunnel_str", float(p.tunnel_str))
        prog.setUniformValue1f("u_glitch_amt", float(p.glitch_amt))
        prog.setUniformValue1f("u_glitch_phase", float(p.glitch_phase))
        prog.setUniformValue1f("u_prism_amt", float(p.prism_amt))
        prog.setUniformValue1f("u_chroma", float(self._chroma))
        prog.setUniformValue(
            "u_tint_color",
            QVector3D(p.tint_color[0], p.tint_color[1], p.tint_color[2]))
        prog.setUniformValue1f("u_tint_mix", float(p.tint_mix))
        prog.setUniformValue(
            "u_outline_color",
            QVector3D(p.outline_color[0], p.outline_color[1],
                      p.outline_color[2]))
        prog.setUniformValue1f("u_outline_opacity", float(p.outline_opacity))
        prog.setUniformValue1f("u_outline_echo_scale", float(getattr(p, "outline_echo_scale", 1.0)))
        prog.setUniformValue1f("u_outline_echo_opacity", float(getattr(p, "outline_echo_opacity", 0.0)))
        prog.setUniformValue1f("u_split_amt", float(p.split_amt))
        prog.setUniformValue1i("u_split_mode", int(p.split_mode))
        prog.setUniformValue1f("u_split_off", float(p.split_off))
        prog.setUniformValue1f("u_metal_amt", float(p.metal_amt))
        prog.setUniformValue1f("u_metal_phase", float(p.metal_phase))
        prog.setUniformValue1f("u_psort_amt", float(p.psort_amt))
        prog.setUniformValue1f("u_psort_threshold", float(p.psort_threshold))
        prog.setUniformValue1f("u_colorliq_amt", float(p.colorliq_amt))
        prog.setUniformValue1f("u_colorliq_phase", float(p.colorliq_phase))
        prog.setUniformValue1f("u_dirshock_amt", float(p.dirshock_amt))
        prog.setUniformValue("u_dirshock_dir",
                             QVector2D(p.dirshock_dir[0], p.dirshock_dir[1]))
        self._texture.bind(0)
        prog.setUniformValue("u_tex", 0)
        self._vao.bind()
        gl.glDrawArrays(_GL_TRIANGLE_STRIP, 0, 4)
        self._vao.release()
        self._texture.release()
        prog.release()
        self._fbo_scene.release()

        # Pass 1b: motion_echo history (V32 #2). Ping-pong at scene size;
        # decay 0 on the beat wipes the trail.
        if p.echo_op > 0.001:
            self._fbo_echo_prev.bind()
            gl.glViewport(0, 0, sw, sh)
            prog = self._programs["echo"]
            prog.bind()
            # [v2.43.58] V48 #4: seed a dirty (black-cleared) history with
            # the current frame instead of fading in from black over the
            # long 0.93-retention tail.
            prog.setUniformValue1f(
                "u_decay", 0.0 if self._echo_dirty else float(p.echo_decay))
            prog.setUniformValue1f("u_kick", float(getattr(p, "echo_kick", 0.0)))
            prog.setUniformValue1f("u_time", float(getattr(p, "echo_time", 0.0)))
            gl.glActiveTexture(_GL_TEXTURE0)
            gl.glBindTexture(_GL_TEXTURE_2D, self._fbo_scene.texture())
            gl.glActiveTexture(_GL_TEXTURE0 + 1)
            gl.glBindTexture(_GL_TEXTURE_2D, self._fbo_echo.texture())
            self._vao.bind()
            gl.glDrawArrays(_GL_TRIANGLE_STRIP, 0, 4)
            self._vao.release()
            prog.release()
            self._fbo_echo_prev.release()
            self._fbo_echo, self._fbo_echo_prev = self._fbo_echo_prev, self._fbo_echo
            self._echo_dirty = False
        elif not self._echo_dirty:
            for target in (self._fbo_echo, self._fbo_echo_prev):
                target.bind()
                gl.glViewport(0, 0, sw, sh)
                gl.glClearColor(0.0, 0.0, 0.0, 1.0)
                gl.glClear(_GL_COLOR_BUFFER_BIT)
                target.release()
            self._echo_dirty = True

        # Passes 2-4: bloom chain (skipped when the quality ladder
        # turns bloom off; the composite then applies u_bloom_gain=0)
        if bloom_gain > 0.0:
            self._bloom_passes(gl, p, bw, bh)

        # Pass 5: composite -> screen
        gl.glBindFramebuffer(_GL_FRAMEBUFFER, self.defaultFramebufferObject())
        gl.glViewport(0, 0, width, height)
        prog = self._programs["composite"]
        prog.bind()
        prog.setUniformValue1f("u_flash", float(p.flash))
        prog.setUniformValue1f("u_bloom_gain", float(bloom_gain))
        prog.setUniformValue1f("u_beat_flash", float(p.beat_flash))
        prog.setUniformValue(
            "u_beat_color",
            QVector3D(p.beat_color[0], p.beat_color[1], p.beat_color[2]))
        prog.setUniformValue("u_resolution", QVector2D(width, height))
        prog.setUniformValue(
            "u_tex_size", QVector2D(self._tex_size[0], self._tex_size[1]))
        for i in range(6):
            wave = p.shock_waves[i] if i < len(p.shock_waves) else (0.0, 0.0)
            prog.setUniformValue(
                f"u_shock_waves[{i}]", QVector4D(wave[0], wave[1], 0.0, 0.0))
        prog.setUniformValue(
            "u_line_flow",
            QVector3D(p.line_flow[0], p.line_flow[1], p.line_flow[2]))
        prog.setUniformValue(
            "u_shock_color",
            QVector3D(p.shock_color[0], p.shock_color[1], p.shock_color[2]))
        spec = (list(p.spectrum) + [0.0] * 24)[:24]
        for i in range(6):
            prog.setUniformValue(
                f"u_spec[{i}]",
                QVector4D(spec[i * 4], spec[i * 4 + 1],
                          spec[i * 4 + 2], spec[i * 4 + 3]))
        prog.setUniformValue1f("u_spectrum_opacity",
                               float(p.spectrum_opacity))
        _beams = tuple(getattr(p, "laser_beams", ()))[:15]
        for i in range(15):
            _bm = _beams[i] if i < len(_beams) else (0.0, 0.0, 1.0, 0.0)
            prog.setUniformValue(f"u_laser_beams[{i}]", QVector4D(*_bm))
        prog.setUniformValue1i("u_laser_beam_count", len(_beams))
        prog.setUniformValue1f("u_laser_opacity", float(p.laser_opacity))
        prog.setUniformValue(
            "u_laser_color",
            QVector3D(p.laser_color[0], p.laser_color[1], p.laser_color[2]))
        prog.setUniformValue1f("u_spotlight_opacity", float(p.spotlight_opacity))
        prog.setUniformValue("u_spotlight_color",
                             QVector3D(p.spotlight_color[0], p.spotlight_color[1], p.spotlight_color[2]))
        cones = tuple(p.spotlight_cones)[:3]
        for i in range(3):
            cone = cones[i] if i < len(cones) else (0.0, 0.0, 0.5, 0.5)
            prog.setUniformValue(f"u_spot_cones[{i}]",
                                 QVector4D(cone[0], cone[1], cone[2], cone[3]))
        prog.setUniformValue1i("u_spot_count", len(cones))
        prog.setUniformValue1f("u_ring_radius", float(p.ring_radius))
        prog.setUniformValue1f("u_ring_inner", float(p.ring_inner))
        prog.setUniformValue1f("u_ring_opacity", float(p.ring_opacity))
        prog.setUniformValue1f("u_ring_hue", float(getattr(p, "ring_hue", 0.53)))
        prog.setUniformValue1f("u_scan_opacity", float(p.scan_opacity))
        prog.setUniformValue1f("u_scan_scroll", float(p.scan_scroll))
        prog.setUniformValue1f("u_scan_time", float(getattr(p, "scan_time", 0.0)))
        prog.setUniformValue1f("u_aura_opacity", float(p.aura_opacity))
        prog.setUniformValue(
            "u_aura_color",
            QVector3D(p.aura_color[0], p.aura_color[1], p.aura_color[2]))
        prog.setUniformValue1f("u_aura_scale", float(p.aura_scale))
        prog.setUniformValue1f("u_arc_opacity", float(p.arc_opacity))
        prog.setUniformValue1f("u_arc_energy", float(p.arc_energy))
        prog.setUniformValue1f("u_arc_time", float(p.arc_time))
        _arcs = tuple(getattr(p, "arc_lines", ()))[:3]
        for i in range(3):
            _al = _arcs[i] if i < len(_arcs) else (0.5, 0.0, 0.0, 0.0)
            prog.setUniformValue(f"u_arc_lines[{i}]", QVector4D(*_al))
        prog.setUniformValue1f("u_smoke_amt", float(p.smoke_amt))
        prog.setUniformValue1f("u_smoke_burst", float(p.smoke_burst))
        prog.setUniformValue1f("u_smoke_drift", float(p.smoke_drift))
        prog.setUniformValue1f("u_smoke_time", float(p.smoke_time))
        # [v2.43.46] V32 procedural overlays
        prog.setUniformValue1f("u_move_op", float(p.move_op))
        prog.setUniformValue1f("u_move_phase", float(p.move_phase))
        prog.setUniformValue1i("u_move_count", int(p.move_count))
        prog.setUniformValue("u_move_color", QVector3D(*p.move_color))
        prog.setUniformValue1f("u_curtain_op", float(p.curtain_op))
        prog.setUniformValue1f("u_curtain_phase", float(p.curtain_phase))
        prog.setUniformValue1f("u_flare_op", float(p.flare_op))
        for i in range(4):
            flare = p.flares[i] if i < len(p.flares) else (0.0, 0.0, 0.0, 0.0)
            prog.setUniformValue(f"u_flares[{i}]", QVector4D(*flare))
        prog.setUniformValue("u_flare_color", QVector3D(*p.flare_color))
        prog.setUniformValue1f("u_wire_op", float(p.wire_op))
        prog.setUniformValue1f("u_wire_phase", float(p.wire_phase))
        prog.setUniformValue1f("u_plasma_op", float(p.plasma_op))
        prog.setUniformValue1f("u_plasma_phase", float(p.plasma_phase))
        prog.setUniformValue("u_plasma_color", QVector3D(*p.plasma_color))
        prog.setUniformValue1f("u_aring_op", float(p.aring_op))
        for i in range(6):
            values = p.aring[i] if i < len(p.aring) else (0.0, 0.0, 0.0, 0.0)
            prog.setUniformValue(f"u_aring[{i}]", QVector4D(*values))
        prog.setUniformValue("u_aring_color", QVector3D(*p.aring_color))
        prog.setUniformValue1f("u_tstop_op", float(p.tstop_op))
        prog.setUniformValue1f("u_tstop_ring", float(p.tstop_ring))
        prog.setUniformValue1f("u_tstop_desat", float(getattr(p, "tstop_desat", 0.0)))
        prog.setUniformValue1f("u_echo_op", float(p.echo_op))
        gl.glActiveTexture(_GL_TEXTURE0)
        gl.glBindTexture(_GL_TEXTURE_2D, self._fbo_scene.texture())
        prog.setUniformValue("u_scene", 0)
        gl.glActiveTexture(_GL_TEXTURE0 + 1)
        gl.glBindTexture(_GL_TEXTURE_2D, self._fbo_a.texture())
        prog.setUniformValue("u_bloom", 1)
        gl.glActiveTexture(_GL_TEXTURE0 + 2)
        gl.glBindTexture(_GL_TEXTURE_2D,
                         self._fbo_echo.texture() if self._fbo_echo is not None
                         else self._fbo_a.texture())
        prog.setUniformValue("u_echo", 2)
        gl.glActiveTexture(_GL_TEXTURE0)
        self._vao.bind()
        gl.glDrawArrays(_GL_TRIANGLE_STRIP, 0, 4)
        self._vao.release()
        prog.release()

        # Pass 6: particles (point sprites in spawn order, matching
        # the CPU pool's z-order; drawn over the composite).
        if p.particles and self._particle_vbo is not None:
            from array import array

            flat = array("f", (
                value for particle in p.particles for value in particle))
            prog = self._programs["particles"]
            prog.bind()
            prog.setUniformValue(
                "u_resolution", QVector2D(width, height))
            prog.setUniformValue(
                "u_tex_size",
                QVector2D(self._tex_size[0], self._tex_size[1]))
            self._particle_vao.bind()
            self._particle_vbo.bind()
            self._particle_vbo.write(0, flat.tobytes(), len(flat) * 4)
            # [v2.43.37] 触った GL ステート（ブレンド有効/関数・プログラム・VAO・VBO・
            # PROGRAM_POINT_SIZE）を保存→復元。後続パス／次フレームの Pass1 への
            # 漏れ（特にクリアされない fbo_scene への加算蓄積＝全面白化）を防ぐ。
            _prev_blend = self._gl_is_enabled(gl, _GL_BLEND)
            _prev_psize = self._gl_is_enabled(gl, _GL_PROGRAM_POINT_SIZE)
            _prev_src = self._gl_get_int(gl, _GL_BLEND_SRC, _GL_SRC_ALPHA)
            _prev_dst = self._gl_get_int(gl, _GL_BLEND_DST, _GL_ONE_MINUS_SRC_ALPHA)
            _prev_vao = self._gl_get_int(gl, _GL_VERTEX_ARRAY_BINDING, 0)
            _prev_vbo = self._gl_get_int(gl, _GL_ARRAY_BUFFER_BINDING, 0)
            _prev_prog = self._gl_get_int(gl, _GL_CURRENT_PROGRAM, 0)
            try:
                gl.glEnable(_GL_BLEND)
                gl.glBlendFunc(_GL_SRC_ALPHA, _GL_ONE)   # 加算発光（レーザースイープ風）
                gl.glEnable(_GL_PROGRAM_POINT_SIZE)
                gl.glDrawArrays(_GL_POINTS, 0, len(p.particles))
            finally:
                # 復元（読み取り済みの元値へ。構造的に漏れない）
                if _prev_blend:
                    gl.glEnable(_GL_BLEND)
                else:
                    gl.glDisable(_GL_BLEND)
                gl.glBlendFunc(_prev_src, _prev_dst)
                if _prev_psize:
                    gl.glEnable(_GL_PROGRAM_POINT_SIZE)
                else:
                    gl.glDisable(_GL_PROGRAM_POINT_SIZE)
                self._particle_vbo.release()
                self._particle_vao.release()
                prog.release()
                self._gl_restore(gl, "glBindVertexArray", (_prev_vao,))
                self._gl_restore(gl, "glBindBuffer", (_GL_ARRAY_BUFFER, _prev_vbo))
                self._gl_restore(gl, "glUseProgram", (_prev_prog,))

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self._governor.observe(elapsed_ms, t0)
        self.stat_frames += 1
        self.stat_paint_ms_total += elapsed_ms
        self.stat_paint_ms_max = max(self.stat_paint_ms_max, elapsed_ms)
        self.stat_frame_times.append(elapsed_ms)
        if len(self.stat_frame_times) > 1200:
            self.stat_frame_times = self.stat_frame_times[-600:]

    @staticmethod
    def _gl_is_enabled(gl, cap: int) -> bool:
        try:
            return bool(gl.glIsEnabled(cap))
        except Exception:
            return False

    @staticmethod
    def _gl_get_int(gl, name: int, default: int) -> int:
        try:
            value = gl.glGetIntegerv(name)
            return int(value) if value is not None else int(default)
        except Exception:
            return int(default)

    @staticmethod
    def _gl_restore(gl, func_name: str, args: tuple) -> None:
        try:
            getattr(gl, func_name)(*args)
        except Exception:
            pass

    def resizeGL(self, width: int, height: int) -> None:
        self.update()


