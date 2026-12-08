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

void main() {
    vec2 uv = letterbox(v_uv);
    if (uv.x < 0.0 || uv.x > 1.0 || uv.y < 0.0 || uv.y > 1.0) {
        frag_color = u_bg;
        return;
    }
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
    float aspect = u_tex_size.x / u_tex_size.y;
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
uniform vec4 u_line_waves[8];
uniform vec4 u_shock_waves[6];
uniform vec3 u_line_color;
uniform vec3 u_shock_color;
uniform vec4 u_spec[6];
uniform float u_spectrum_opacity;
uniform float u_laser_phase;
uniform float u_laser_opacity;
uniform vec3 u_laser_color;
uniform float u_spotlight_opacity;
uniform vec3 u_spotlight_color;
uniform vec4 u_spot_cones[3];
uniform int u_spot_count;
uniform float u_ring_radius;
uniform float u_ring_inner;
uniform float u_ring_opacity;
uniform float u_scan_opacity;
uniform float u_scan_scroll;
uniform float u_scan_kick;
uniform float u_scan_seed;
uniform float u_aura_opacity;
uniform vec3 u_aura_color;
uniform float u_aura_scale;
uniform float u_arc_opacity;
uniform float u_arc_energy;
uniform float u_arc_time;
uniform float u_arc_y;
uniform float u_arc_angle;
uniform float u_smoke_amt;
uniform float u_smoke_burst;
uniform float u_smoke_drift;
uniform float u_smoke_time;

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
        // line_ripple (pen 0.0072 of short side) and bass_shockwave
        // (pen 0.0093), colors are neon_color(0.58) / neon_color(0.12)
        // resolved on the CPU side.
        for (int i = 0; i < 8; i++) {
            vec4 w = u_line_waves[i];
            if (w.y > 0.001) {
                c += u_line_color
                     * (band_at(rmin, w.x, 0.0054, aa) * w.y);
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
            c += vec3(0.14902, 0.86275, 1.0)
                 * (band_at(rmin, u_ring_radius, hw_o, aa)
                    * u_ring_opacity);
            c += vec3(0.94510, 0.17647, 0.52941)
                 * (band_at(rmin, u_ring_inner, hw_i, aa)
                    * u_ring_opacity * 0.72);
        }
        // laser_sweep: 上から降りる縦ビーム。x は小節/ダウンビートでランダム。
        if (u_laser_opacity > 0.001) {
            float d = abs(iuv.x - u_laser_phase) * max(1.0, aspect);
            float glow = exp(-pow(d / 0.024, 2.0)) * (115.0 / 255.0);
            float core = exp(-pow(d / 0.0045, 2.0)) * (225.0 / 255.0);
            // [v2.43.43] FIX_PROMPT_V28 #2：上端（出どころ）が最暗でないように。
            // 上端最も明るく、下方向へ緩やかに弱める向き。CPU `_LaserItem`（縦フェード無し）と乖離しない。
            float laser_dy = clamp(1.0 - iuv.y, 0.0, 1.0);          // 上端=1(明るい) → 下端=0
            float fade_down = mix(1.0, 0.75, smoothstep(0.0, 1.0, 1.0 - laser_dy));  // 上1.0→下0.75
            c += (u_laser_color * glow
                  + vec3(0.80392, 0.98824, 1.0) * core) * u_laser_opacity * fade_down;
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
        if (u_arc_opacity > 0.001) {
            float x01 = iuv.x;
            float curve = sin(x01 * 12.56636 + u_arc_time * 19.0)
                          * (9.0 / min_res)
                        + sin(x01 * 79.9 + u_arc_time * 31.0)
                          * (13.0 / min_res) * u_arc_energy;
            // [v2.43.43] FIX_PROMPT_V28 #1：アーク位置を CPU 版の座標定義に合わせる。
            // CPU `_update_arc`: 上から arc_y×高さ。GPU `qmin.y` は中心0±0.5（上下反転）。
            // target: yline = (0.5 - u_arc_y) - (x01 - 0.5) * tan(u_arc_angle); x01=fitted横比率。
            float yline = (0.5 - u_arc_y) - (x01 - 0.5) * tan(u_arc_angle);
            float dist = abs(qmin.y + curve - yline);
            float hw_c = max(2.0 / min_res, 0.0093) * 0.5;
            float hw_g = max(6.0 / min_res, 0.0280) * 0.5;
            vec3 arc_color = vec3(0.35294, 0.92157, 1.0);
            c += arc_color * (band_at(dist, 0.0, hw_g, aa)
                              * (85.0 / 255.0)) * u_arc_opacity;
            c += arc_color * band_at(dist, 0.0, hw_c, aa)
                 * u_arc_opacity;
        }
        // scanline: pitch max(3px, short*0.006), line is the lower 46%
        // of the tile, color (38,220,255) at alpha 80/255 (CPU pattern).
        // [v2.43.46] V31 #3: on a kick, add per-row horizontal jitter,
        // random line dropout and noise grains that decay with u_scan_kick.
        if (u_scan_opacity > 0.001) {
            float pitch = max(3.0, min_res * 0.006);
            float row = (1.0 - v_uv.y) * u_resolution.y;
            float row_id = floor(row / pitch);
            float jitter = 0.0;
            float dropout = 0.0;
            if (u_scan_kick > 0.001) {
                float r = fract(sin(row_id * 12.9898 + u_scan_seed * 7.0) * 43758.5453);
                jitter = (r - 0.5) * pitch * 1.1 * u_scan_kick;
                float r2 = fract(sin(row_id * 78.233 + u_scan_seed * 3.1) * 24634.6345);
                dropout = step(0.80, r2) * u_scan_kick;
                float noise = fract(sin(dot(v_uv * u_resolution, vec2(12.9898, 78.233))
                                        + u_scan_seed * 5.0) * 43758.5453);
                c += vec3(0.10, 0.34, 0.42) * step(0.975, noise) * u_scan_kick;
            }
            float m = mod(row + u_scan_scroll * u_resolution.y + jitter, pitch);
            if (m >= pitch * 0.54 && dropout < 0.5) {
                c = mix(c, vec3(0.14902, 0.86275, 1.0),
                        (80.0 / 255.0) * u_scan_opacity);
            }
        }
        // spectrum: 24 bars, x in [0.05, 0.95], baseline at 0.07 from
        // the bottom, max height 0.20 (CPU _SpectrumItem geometry).
        if (u_spectrum_opacity > 0.001 && iuv.x >= 0.05 && iuv.x <= 0.95) {
            float gap_u = 1.0 / 260.0;
            float bar_w = (0.90 - 23.0 * gap_u) / 24.0;
            float rel = iuv.x - 0.05;
            int idx = int(rel / (bar_w + gap_u));
            float frac = rel - float(idx) * (bar_w + gap_u);
            if (idx < 24 && frac < bar_w) {
                float level = u_spec[idx / 4][idx % 4];
                float bar_h = max(level * 0.20, 1.0 / u_resolution.y);
                float y = iuv.y - 0.07;
                if (y >= 0.0 && y <= bar_h) {
                    c = mix(c, neon_color(float(idx) / 23.0),
                            (185.0 / 255.0) * u_spectrum_opacity);
                } else if (y > bar_h && y <= bar_h + 1.0 / u_resolution.y) {
                    c = mix(c, vec3(0.88235, 0.98824, 1.0),
                            (220.0 / 255.0) * u_spectrum_opacity);
                }
            }
        }
    }

    // [v2.43.46] V31 #6 smoke: procedural fbm in the composite pass (no
    // extra pass). Drift is a slow ambient layer; burst rises from the
    // bottom edge and fades with the kick envelope. Opacity is capped so
    // the photo stays readable.
    if (inside && u_smoke_amt > 0.001) {
        vec2 suv = vec2(iuv.x * aspect * 2.0, iuv.y * 3.0 - u_smoke_time * 0.10);
        float n = smoke_noise(suv) * 0.55
                + smoke_noise(suv * 2.13 + 5.7) * 0.30
                + smoke_noise(suv * 4.31 + 11.3) * 0.15;
        float from_bottom = 1.0 - iuv.y;                    // iuv.y=1 is top
        float drift = smoothstep(0.42, 0.88, n) * 0.22 * u_smoke_drift;
        float burst = smoothstep(0.30, 0.85, n + 0.45 * from_bottom)
                    * (0.20 + 0.80 * from_bottom) * u_smoke_burst;
        float amt = clamp((drift + burst) * u_smoke_amt, 0.0, 0.38);
        vec3 smoke_col = mix(vec3(0.42, 0.48, 0.58), vec3(0.92, 0.96, 1.0), n);
        c = mix(c, smoke_col, amt);
    }

    vec3 bf_add = u_beat_color * clamp(u_beat_flash, 0.0, 0.12);   // [v2.43.39] 安全上限0.12
    c = 1.0 - (1.0 - c) * (1.0 - clamp(bf_add, 0.0, 1.0));
    c += vec3(0.839, 0.965, 1.0) * clamp(u_flash, 0.0, 0.12);
    frag_color = vec4(c, 1.0);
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
    line_color: tuple = (0.0, 0.0, 0.0)
    shock_color: tuple = (0.0, 0.0, 0.0)
    spectrum: tuple = (0.0,) * 24
    spectrum_opacity: float = 0.0
    laser_phase: float = 0.0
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
    scan_opacity: float = 0.0
    scan_scroll: float = 0.0  # in image heights (CPU offset / height)
    scan_kick: float = 0.0       # [v2.43.46] V31 #3 kick noise/zapping
    scan_seed: float = 0.0
    aura_opacity: float = 0.0
    aura_color: tuple = (0.0, 0.0, 0.0)
    aura_scale: float = 1.0
    # Phase 3A: electric_arc + particles
    arc_opacity: float = 0.0
    arc_energy: float = 0.0
    arc_time: float = 0.0
    arc_y: float = 0.5
    arc_angle: float = 0.0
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
            "composite": (("u_scene", 0), ("u_bloom", 1)),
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
        self._texture.bind(0)
        prog.setUniformValue("u_tex", 0)
        self._vao.bind()
        gl.glDrawArrays(_GL_TRIANGLE_STRIP, 0, 4)
        self._vao.release()
        self._texture.release()
        prog.release()
        self._fbo_scene.release()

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
        for i in range(8):
            wave = p.line_waves[i] if i < len(p.line_waves) else (0.0, 0.0)
            prog.setUniformValue(
                f"u_line_waves[{i}]", QVector4D(wave[0], wave[1], 0.0, 0.0))
        for i in range(6):
            wave = p.shock_waves[i] if i < len(p.shock_waves) else (0.0, 0.0)
            prog.setUniformValue(
                f"u_shock_waves[{i}]", QVector4D(wave[0], wave[1], 0.0, 0.0))
        prog.setUniformValue(
            "u_line_color",
            QVector3D(p.line_color[0], p.line_color[1], p.line_color[2]))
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
        prog.setUniformValue1f("u_laser_phase", float(p.laser_phase))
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
        prog.setUniformValue1f("u_scan_opacity", float(p.scan_opacity))
        prog.setUniformValue1f("u_scan_scroll", float(p.scan_scroll))
        prog.setUniformValue1f("u_scan_kick", float(p.scan_kick))
        prog.setUniformValue1f("u_scan_seed", float(p.scan_seed))
        prog.setUniformValue1f("u_aura_opacity", float(p.aura_opacity))
        prog.setUniformValue(
            "u_aura_color",
            QVector3D(p.aura_color[0], p.aura_color[1], p.aura_color[2]))
        prog.setUniformValue1f("u_aura_scale", float(p.aura_scale))
        prog.setUniformValue1f("u_arc_opacity", float(p.arc_opacity))
        prog.setUniformValue1f("u_arc_energy", float(p.arc_energy))
        prog.setUniformValue1f("u_arc_time", float(p.arc_time))
        prog.setUniformValue1f("u_arc_y", float(p.arc_y))
        prog.setUniformValue1f("u_arc_angle", float(p.arc_angle))
        prog.setUniformValue1f("u_smoke_amt", float(p.smoke_amt))
        prog.setUniformValue1f("u_smoke_burst", float(p.smoke_burst))
        prog.setUniformValue1f("u_smoke_drift", float(p.smoke_drift))
        prog.setUniformValue1f("u_smoke_time", float(p.smoke_time))
        gl.glActiveTexture(_GL_TEXTURE0)
        gl.glBindTexture(_GL_TEXTURE_2D, self._fbo_scene.texture())
        prog.setUniformValue("u_scene", 0)
        gl.glActiveTexture(_GL_TEXTURE0 + 1)
        gl.glBindTexture(_GL_TEXTURE_2D, self._fbo_a.texture())
        prog.setUniformValue("u_bloom", 1)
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


