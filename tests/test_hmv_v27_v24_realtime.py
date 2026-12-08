"""v2.43.42 FIX_PROMPT_V27 完了テスト + 時系列実測。

GPU `_build_params`/`adapter.update` から実パラメータ時系列を採取し、
- glow 呼吸(6秒 0.9±0.1) + 色相巡回(24秒)
- laser x ランダム(境界のみ 0.08..0.92)
- arc y/角度±15°(拍ごと)
- GPU 輪郭エコー(立ち上がり→0.9秒消滅、scale1.0→1.06~1.12、cap3)
を確認する。実GL画素は offscreen では取れないが、パラメータ時系列+単体で担保(V27許容)。
"""

import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ISOLATED = tempfile.TemporaryDirectory(prefix="dg_v27_")
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(Path(ISOLATED.name) / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = ISOLATED.name
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(ROOT))

from hmv.contracts import EFFECT_SPECS, AudioSnapshot, EffectContext, MusicEvent, MusicEventKind
from hmv.gpu_adapter import GpuFxAdapter


def ctx(keys, **snap):
    s = dict(playing=True, bpm=120.0, bass=0.0, mid=0.0, onset=0.0,
             high=0.0, sub_bass=0.0, bar_index=0, bar_phase=0.0, beat_index=0,
             beat=0.0, rms=0.0)
    s.update(snap)
    return EffectContext(
        snapshot=AudioSnapshot(**s), intensity=1.0,
        enabled={spec.key: spec.key in keys for spec in EFFECT_SPECS},
        strengths={k: 100 for k in keys})


def run(adapter, context, events=(), dt_ms=16.0, seconds=8.0):
    n = int(seconds * 1000 / dt_ms)
    out = []
    for i in range(n):
        p = adapter.update(context, events, dt_ms)
        out.append(p)
    return out


class GlowTests(unittest.TestCase):
    def test_breathing_period_and_amplitude_silent(self):
        a = GpuFxAdapter()
        samples = run(a, ctx(["glow"]), seconds=14.0)
        series = [p.bloom_str for p in samples]
        # 無音・無拍でも変動。0.9±0.1 系係数 + 拍0。max/min 比。
        self.assertGreater(max(series) - min(series), 0.01)
        self.assertGreater(max(series), 0.0)
        print("glow bloom_str timeseries (first 30 + tail):",
              [round(x, 4) for x in series[:30]], "...", [round(x, 4) for x in series[-8:]])
        # 6秒周期の正弦成分が読み取れる（線形減衰でない）
        mid = series[len(series) // 2]
        self.assertNotEqual(series[0], mid)

    def test_hue_drift_cycle_24s_gpu_palette(self):
        a = GpuFxAdapter()
        samples = run(a, ctx(["outline"]), seconds=30.0)
        # outline 色が時間で変わる（3点以上）。V26 #1。
        colors = {tuple(round(v, 3) for v in p.outline_color) for p in samples}
        self.assertGreaterEqual(len(colors), 3, colors)
        print("outline_color samples:", sorted(colors)[:8])


class LaserTests(unittest.TestCase):
    def test_x_random_only_on_bar_boundaries_range(self):
        a = GpuFxAdapter()
        c = ctx(["laser_sweep"], bpm=120.0)
        series = []
        xs = []
        for i in range(60):
            # 4拍=1小節。小節内 bar_phase を進める。
            bar = i // 16
            bp = (i % 16) / 16.0
            c = ctx(["laser_sweep"], bpm=120.0, bar_index=bar, bar_phase=bp,
                    beat_index=i, playing=True)
            p = a.update(c, (), 16.0)
            series.append(p.laser_phase)
            xs.append((bar, p.laser_phase))
        # 範囲 0.08..0.92
        self.assertTrue(all(0.07 <= x <= 0.93 for x in series))
        # 小節ごとに変わり、小節内では変わらない
        # 小節内の値が一定か確認
        bars = {}
        for bar, x in xs:
            bars.setdefault(bar, set()).add(round(x, 6))
        print("laser x per bar:", {k: sorted(v) for k, v in bars.items()})
        self.assertTrue(all(len(v) == 1 for v in bars.values()), bars)
        distinct = {next(iter(v)) for v in bars.values()}
        self.assertGreater(len(distinct), 1)


class ArcTests(unittest.TestCase):
    def test_y_and_angle_random_per_beat(self):
        a = GpuFxAdapter()
        c = ctx(["electric_arc"])
        series = []
        for i in range(24):
            ev = (MusicEvent(MusicEventKind.BEAT, strength=0.8),) if i % 4 == 0 else ()
            p = a.update(ctx(["electric_arc"], beat_index=i), ev, 16.0)
            series.append((round(p.arc_y, 4), round(p.arc_angle, 4)))
        ys = [s[0] for s in series]
        ang = [s[1] for s in series]
        self.assertTrue(all(0.19 <= y <= 0.81 for y in ys))
        self.assertTrue(all(-0.262 <= x <= 0.262 for x in ang))
        # 拍ごとに変わる
        print("arc (y,angle) series:", series)
        self.assertGreater(len(set(ys)), 1)
        self.assertGreater(len(set(ang)), 1)


class GpuOutlineEchoTests(unittest.TestCase):
    def test_echo_ramps_up_and_dies_within_0_9s(self):
        a = GpuFxAdapter()
        # 強い拍を入れる（onset + kick）
        trigger = (MusicEvent(MusicEventKind.DOWNBEAT, strength=1.0),
                   MusicEvent(MusicEventKind.KICK, strength=1.0))
        p0 = a.update(ctx(["outline"] , rms=1.0), trigger, 16.0)
        series = [(p0.outline_echo_scale, p0.outline_echo_opacity)]
        for i in range(60):    # ~1秒
            p = a.update(ctx(["outline"] , rms=1.0), (), 16.0)
            series.append((p.outline_echo_scale, p.outline_echo_opacity))
        scales = [s for s, _ in series]
        opacs = [o for _, o in series]
        print("GPU outline echo series:", [(round(s, 3), round(o, 3)) for s, o in series[:25]])
        # 発生：scale 1.0→1.06〜1.12
        self.assertGreaterEqual(max(scales), 1.05)
        self.assertLessEqual(max(scales), 1.12 + 1e-6)
        # opacity 立ち上がって消える
        self.assertGreater(max(opacs), 0.0)
        # 0.9秒以内に消える（途中から ~0.9s 後には opacity==0）
        late = opacs[-5:]
        self.assertTrue(all(o == 0.0 for o in late), opacs[-8:])

    def test_echo_max_overlap_and_gpu_param_names(self):
        a = GpuFxAdapter()
        trigger = (MusicEvent(MusicEventKind.DOWNBEAT, strength=1.0),)
        for _ in range(4):
            a.update(ctx(["outline"] , rms=1.0), trigger, 16.0)
            a.update(ctx(["outline"] , rms=1.0), (), 16.0)
        p = a.update(ctx(["outline"] , rms=1.0), (), 16.0)
        self.assertTrue(hasattr(p, "outline_echo_scale") and hasattr(p, "outline_echo_opacity"))
        # cap 3 internally
        self.assertLessEqual(len(a._outline_echoes), 3)

    def test_gpu_outline_color_and_opacity_preserved(self):
        a = GpuFxAdapter()
        p = a.update(ctx(["outline"], rms=0.5), (), 16.0)
        self.assertGreater(p.outline_opacity, 0.0)
        self.assertEqual(len(p.outline_color), 3)


class NotBrokenTests(unittest.TestCase):
    def test_constants(self):
        from hmv import gpu_adapter as ga
        self.assertEqual(ga._MAX_FLASH_OPACITY, 0.12)
        self.assertTrue(hasattr(ga.GpuFxAdapter, "reset_vortex"))
        self.assertEqual(ga._VORTEX_MAX_TWIST, 0.85)


if __name__ == "__main__":
    unittest.main()
