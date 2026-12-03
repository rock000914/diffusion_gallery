import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATED_ROOT = tempfile.TemporaryDirectory(prefix="dg_gpu_quality_")
for _key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_key] = str(Path(_ISOLATED_ROOT.name) / _key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _ISOLATED_ROOT.name

from hmv.gpu_effects import QualityGovernor


def _feed(governor, paint_ms, frames, start_s, step_s=0.016):
    """Feed frames at a fixed paint time; returns the final level."""
    level = governor.level
    for index in range(frames):
        level = governor.observe(paint_ms, start_s + index * step_s)
    return level


class QualityGovernorTests(unittest.TestCase):
    def setUp(self):
        self.gov = QualityGovernor(budget_ms=5.0)

    def test_starts_at_full_quality(self):
        self.assertEqual(self.gov.level, 0)
        self.assertEqual(self.gov.render_plan(), (1.0, 4, 1.0))

    def test_fixed_modes_pin_levels(self):
        for mode, expected in (("high", 0), ("medium", 1), ("low", 2)):
            self.gov.set_mode(mode)
            self.assertEqual(self.gov.level, expected)
            # Frame times are ignored while pinned.
            self.assertEqual(_feed(self.gov, 50.0, 90, 0.0), expected)

    def test_invalid_mode_falls_back_to_auto(self):
        self.gov.set_mode("ultra")
        self.assertEqual(self.gov.mode, "auto")
        self.gov.set_mode(None)
        self.assertEqual(self.gov.mode, "auto")

    def test_auto_degrades_one_level_per_evaluation(self):
        # 30 frames over budget -> exactly one step up (dwell applies
        # to further steps, and evaluations are 30 frames apart).
        level = _feed(self.gov, 10.0, 30, 0.0)
        self.assertEqual(level, 1)
        self.assertEqual(self.gov.render_plan(), (1.0, 8, 1.0))

    def test_auto_degrades_to_max_and_stops(self):
        now = 0.0
        for _ in range(12):
            _feed(self.gov, 10.0, 30, now)
            now += 2.0  # let the dwell expire between evaluations
        self.assertEqual(self.gov.level, QualityGovernor.MAX_LEVEL)
        self.assertEqual(self.gov.render_plan(), (0.55, 4, 0.0))

    def test_no_degrade_under_budget(self):
        self.assertEqual(_feed(self.gov, 4.9, 300, 0.0), 0)
        self.assertEqual(_feed(self.gov, 2.5, 300, 0.0), 0)

    def test_dwell_prevents_flapping(self):
        # One evaluation over budget steps up; an immediate second
        # evaluation (within the 1.5 s dwell) must not step again,
        # even though its frames are also over budget.
        _feed(self.gov, 10.0, 30, 0.0)
        self.assertEqual(self.gov.level, 1)
        _feed(self.gov, 10.0, 30, 0.5)
        self.assertEqual(self.gov.level, 1)

    def test_recovery_needs_four_good_evaluations(self):
        self.gov.level = 2
        now = 10.0
        for _ in range(3):
            _feed(self.gov, 1.0, 30, now)
            now += 2.0
        self.assertEqual(self.gov.level, 2)  # only 3 good evaluations
        _feed(self.gov, 1.0, 30, now)
        self.assertEqual(self.gov.level, 1)  # 4th good evaluation

    def test_render_plan_per_level(self):
        plans = {0: (1.0, 4, 1.0), 1: (1.0, 8, 1.0),
                 2: (0.75, 4, 0.0), 3: (0.55, 4, 0.0)}
        for level, plan in plans.items():
            self.gov.level = level
            self.assertEqual(self.gov.render_plan(), plan)

    def test_budget_hook(self):
        self.gov.set_budget_ms(0.5)
        # Normal 1.3 ms frames now exceed the budget -> degrade.
        self.assertEqual(_feed(self.gov, 1.3, 30, 0.0), 1)


if __name__ == "__main__":
    unittest.main()

