"""v2.43.32: 渦（vortex）の累積で画像が崩れる問題の回帰テスト。

旧実装は `_vortex_angle += dt * 1.7` と角度を加算し続けたため、スライドを
流すほどねじれが強くなり、最終的に画像が崩れて見えた。位相を 0..2π で
循環させ、中心のねじれ角を上限内に収める仕様を固定する。
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ISOLATED = tempfile.TemporaryDirectory(prefix="dg_vortex_16_")
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(Path(ISOLATED.name) / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = ISOLATED.name
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(ROOT))

from hmv import gpu_adapter as ga
from hmv.contracts import EFFECT_SPECS, AudioSnapshot, EffectContext


def _context(mid=0.8, strength=100):
    return EffectContext(
        snapshot=AudioSnapshot(playing=True, mid=mid, bpm=120.0),
        intensity=1.0,
        enabled={spec.key: spec.key == "vortex" for spec in EFFECT_SPECS},
        strengths={"vortex": strength},
    )


class VortexBoundTests(unittest.TestCase):
    def test_twist_stays_bounded_over_long_run(self):
        adapter = ga.GpuFxAdapter()
        context = _context(mid=1.0, strength=200)
        peak = 0.0
        for _ in range(2250):          # 16ms × 2250 = 36 秒
            params = adapter.update(context, (), 16)
            peak = max(peak, params.vortex_angle * params.vortex_str)
        # 中心での実効ねじれ角（angle × str）が上限を超えないこと
        self.assertLessEqual(peak, ga._VORTEX_MAX_TWIST + 1e-6)
        self.assertGreater(peak, 0.0)

    def test_twist_keeps_moving(self):
        adapter = ga.GpuFxAdapter()
        context = _context()
        angles = [adapter.update(context, (), 16).vortex_angle
                  for _ in range(90)]
        self.assertGreater(max(angles) - min(angles), 0.2)

    def test_reset_vortex_restarts_from_zero(self):
        adapter = ga.GpuFxAdapter()
        context = _context()
        for _ in range(60):
            adapter.update(context, (), 16)
        adapter.reset_vortex()
        params = adapter.update(context, (), 16)
        self.assertLess(params.vortex_angle, 0.02)

    def test_disabled_then_enabled_starts_from_zero(self):
        adapter = ga.GpuFxAdapter()
        on = _context()
        off = EffectContext(
            snapshot=AudioSnapshot(playing=True, mid=0.8, bpm=120.0),
            intensity=1.0,
            enabled={spec.key: False for spec in EFFECT_SPECS},
            strengths={},
        )
        for _ in range(60):
            adapter.update(on, (), 16)
        adapter.update(off, (), 16)
        params = adapter.update(on, (), 16)
        self.assertLess(params.vortex_angle, 0.02)

    def test_strength_is_reduced_versus_old_cap(self):
        adapter = ga.GpuFxAdapter()
        params = adapter.update(_context(mid=1.0, strength=200), (), 16)
        self.assertLessEqual(params.vortex_str, ga._VORTEX_STRENGTH_SCALE)


if __name__ == "__main__":
    unittest.main()
