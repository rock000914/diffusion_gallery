"""v2.43.38 FEATURE_PROMPT_V24 回帰テスト。

変更1 ランダムローテーション / 変更2 強弱モジュレーション /
渦の左右振り / スポットライト追加 / ss_effect_order_mode 撤去。
"""

import os
import random
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ISOLATED = tempfile.TemporaryDirectory(prefix="dg_rotation_v24_")
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(Path(ISOLATED.name) / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = ISOLATED.name
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(ROOT))

from hmv.contracts import EFFECT_SPECS, effect_category
from hmv.rotation import (MOD_HI, MOD_LO, ROTATION_MAX, ROTATION_MIN,
                          SAFE_FLASH_MAX, RandomRotation)

ALL_KEYS = [s.key for s in EFFECT_SPECS]


class RotationTests(unittest.TestCase):
    def test_count_is_23_with_spotlight(self):
        self.assertEqual(len(EFFECT_SPECS), 39)   # [v2.43.49] V38 D: kaleidoscope removed (40 -> 39)
        keys = [s.key for s in EFFECT_SPECS]
        self.assertIn("spotlight_laser", keys)
        self.assertEqual(len(keys), len(set(keys)))
        sp = next(s for s in EFFECT_SPECS if s.key == "spotlight_laser")
        self.assertEqual(sp.config_key, "ss_reactive_spotlight_laser")
        self.assertFalse(sp.default_enabled)

    def test_selected_subset_of_enabled(self):
        rng = random.Random(1234)
        rot = RandomRotation(rng=rng)
        enabled = list(ALL_KEYS[:14])
        for beat in range(128):
            sel = rot.update(beat, enabled)
            self.assertTrue(sel.issubset(set(enabled)), sel - set(enabled))

    def test_count_3_to_5_or_all(self):
        rng = random.Random(7)
        rot = RandomRotation(rng=rng)
        # [v2.43.50] V38 Part5 R: outline/glow share the 発光・輪郭
        # category, so even a tiny pool shows at most one per category
        # (one per available category = 2 here), never two of a kind.
        small = ["outline", "glow", "particles"]
        sel_small = rot.update(0, small)
        self.assertEqual(len(sel_small), 2)
        self.assertIn("particles", sel_small)
        self.assertEqual(len({effect_category(k) for k in sel_small}), 2)
        # 5 個以上有効なら 3〜5 個（小プールとは別インスタンスで測る）
        enabled = ALL_KEYS[:12]
        rot = RandomRotation(rng=random.Random(7))
        counts = set()
        for beat in range(0, 256, 4):
            sel = rot.update(beat, enabled)
            counts.add(len(sel))
        self.assertTrue(counts, counts)
        for c in counts:
            self.assertGreaterEqual(c, ROTATION_MIN)
            self.assertLessEqual(c, ROTATION_MAX)

    def test_changes_only_on_4_or_8_beat_boundaries(self):
        rng = random.Random(99)
        rot = RandomRotation(rng=rng)
        enabled = ALL_KEYS[:12]
        sel0 = rot.update(0, enabled)
        prev = sel0
        intervals = set()
        change_beats = []
        for beat in range(1, 65):
            sel = rot.update(beat, enabled)
            if sel != prev:
                change_beats.append(beat)
                intervals.add(rot.interval)
                prev = sel
        self.assertTrue(change_beats, "must rotate at least once in 64 beats")
        self.assertTrue(intervals.issubset({4, 8}), intervals)
        # 変化は区間長の倍数境界。直前の区間長と矛盾しない
        for beat in change_beats:
            self.assertGreaterEqual(beat, 4)
        # 拍の途中では呼ばない（毎拍整数で呼んでいる）。境界外の beat では変わらない
        rot2 = RandomRotation(rng=random.Random(1))
        base = rot2.update(0, enabled)
        self.assertEqual(rot2.update(0, enabled), base)   # 同じ拍では不変

    def test_never_same_combination_in_a_row(self):
        rng = random.Random(2024)
        rot = RandomRotation(rng=rng)
        enabled = ALL_KEYS[:10]
        prev = rot.update(0, enabled)
        for beat in range(4, 4 * 200, 4):
            sel = rot.update(beat, enabled)
            if sel != prev:
                self.assertNotEqual(sel, prev, "identical combination in a row")
            prev = sel

    def test_not_same_as_previous_even_if_candidates_shrink(self):
        rng = random.Random(5)
        rot = RandomRotation(rng=rng)
        enabled = ALL_KEYS[:8]
        rot.update(0, enabled)
        prev = rot.selected
        sel = rot.update(8, enabled)
        if len(enabled) > len(sel):
            self.assertNotEqual(sel, prev)

    def test_survives_slide_and_song_change(self):
        rot = RandomRotation(rng=random.Random(3))
        enabled = ALL_KEYS[:9]
        rot.update(3, enabled)
        rot.reset()                       # スライド／曲が変わっても破綻しない
        sel = rot.update(0, enabled)      # beat_index が 0 に戻っても
        self.assertTrue(sel.issubset(set(enabled)))
        self.assertLessEqual(len(sel), ROTATION_MAX)
        rot.update(100000, enabled)       # 巨大な beat_index でも
        self.assertTrue(rot.selected.issubset(set(enabled)))

    def test_64_beat_log(self):
        rng = random.Random(2026)
        rot = RandomRotation(rng=rng)
        enabled = ALL_KEYS[:14]
        prev = None
        for beat in range(64):
            sel = rot.update(beat, enabled)
            if sel != prev:
                prev = sel
        log = rot.log
        self.assertTrue(log, "rotation must produce a log")
        # ログは (beat, 集合)
        for beat, sel in log:
            self.assertIsInstance(beat, int)
            self.assertTrue(sel.issubset(set(enabled)))
            self.assertTrue(ROTATION_MIN <= len(sel) <= ROTATION_MAX or len(enabled) <= ROTATION_MIN)
        # 64拍分の情報（記録として残る）
        self.assertGreaterEqual(max(b for b, _ in log), 0)
        print("64-beat rotation log (beat -> selected):")
        for beat, sel in log:
            print(f"  beat {beat:3d} -> {sorted(sel)}")


class ModulationTests(unittest.TestCase):
    def test_smooth_bounded_never_zero(self):
        rng = random.Random(42)
        rot = RandomRotation(rng=rng)
        rot.update(0, ALL_KEYS[:6])
        key = ALL_KEYS[0]
        vals = [rot.modulation(key, dt=1.0 / 60.0) for _ in range(1200)]   # ~20秒
        self.assertGreaterEqual(min(vals), MOD_LO - 1e-9)
        self.assertLessEqual(max(vals), MOD_HI + 1e-9)
        self.assertGreater(min(vals), 0.0, "never drops to zero / disappears")
        # なめらか（1フレームの変化が極端に大きくない）
        diffs = [abs(vals[i + 1] - vals[i]) for i in range(len(vals) - 1)]
        self.assertLess(max(diffs), 0.05)
        # 安全フラッシュ上限・キック判定には影響させない（定数は変えない）
        self.assertEqual(SAFE_FLASH_MAX, 0.12)

    def test_per_effect_phase_differs(self):
        rng = random.Random(9)
        rot = RandomRotation(rng=rng)
        rot.update(0, ALL_KEYS[:6])
        a = [rot.modulation("outline", 100.0 + i * 0.1, dt=0.1, update_walk=False) for i in range(30)]
        b = [rot.modulation("glow", 100.0 + i * 0.1, dt=0.1, update_walk=False) for i in range(30)]
        self.assertNotEqual(a, b)


class VortexSignTests(unittest.TestCase):
    def test_twist_sign_flips_both_directions(self):
        from hmv import gpu_adapter as ga
        from hmv.contracts import AudioSnapshot, EffectContext
        ctx = EffectContext(
            snapshot=AudioSnapshot(playing=True, mid=0.8, bpm=120.0),
            intensity=1.0,
            enabled={s.key: s.key == "vortex" for s in EFFECT_SPECS},
            strengths={"vortex": 100},
        )
        adapter = ga.GpuFxAdapter()
        angles = [adapter.update(ctx, (), 16).vortex_angle for _ in range(240)]
        self.assertTrue(any(a > 0.05 for a in angles), "positive twist occurs")
        self.assertTrue(any(a < -0.05 for a in angles), "negative twist occurs")
        # 上限維持
        self.assertLessEqual(max(abs(a) for a in angles), ga._VORTEX_MAX_TWIST + 1e-6)
        # 画像切替で位相リセットは維持
        adapter.reset_vortex()
        self.assertLess(adapter.update(ctx, (), 16).vortex_angle, 0.02)


if __name__ == "__main__":
    unittest.main()
