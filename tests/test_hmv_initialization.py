import unittest

from hmv.contracts import InitStageSpec
from hmv.initialization import HmvInitializationError, InitializationProgress


class InitializationProgressTests(unittest.TestCase):
    def setUp(self):
        self.progress = InitializationProgress((
            InitStageSpec("audio", "Audio", 1.0),
            InitStageSpec("analysis", "Analysis", 3.0),
        ))

    def test_progress_is_zero_until_real_work_is_reported(self):
        self.assertEqual(self.progress.fraction, 0.0)
        self.progress.begin("audio", 10)
        self.assertEqual(self.progress.fraction, 0.0)
        update = self.progress.update("audio", 5)
        self.assertEqual(update.fraction, 0.5)
        self.assertEqual(self.progress.fraction, 0.125)
        self.progress.complete_stage("audio")
        self.assertEqual(self.progress.fraction, 0.25)

    def test_weighted_stage_completion_reaches_one(self):
        self.progress.begin("audio", 2)
        self.progress.complete_stage("audio")
        self.progress.begin("analysis", 4)
        self.progress.update("analysis", 2)
        self.assertEqual(self.progress.fraction, 0.625)
        self.progress.complete_stage("analysis")
        self.assertTrue(self.progress.complete)
        self.assertEqual(self.progress.fraction, 1.0)

    def test_completed_units_are_clamped_to_total(self):
        self.progress.begin("analysis", 4)
        update = self.progress.update("analysis", 99)
        self.assertEqual(update.completed, 4)
        self.assertEqual(update.fraction, 1.0)

    def test_stage_failure_has_stage_specific_error(self):
        self.progress.begin("analysis", 4)
        cause = ValueError("bad audio")
        with self.assertRaises(HmvInitializationError) as caught:
            self.progress.fail("analysis", "解析失敗", cause)
        self.assertEqual(caught.exception.stage, "analysis")
        self.assertIs(caught.exception.cause, cause)
        self.assertEqual(self.progress.state("analysis").status, "failed")

    def test_updates_expose_only_reported_counts(self):
        self.progress.begin("audio", 7)
        self.progress.update("audio", 3, message="3/7")
        updates = {update.stage: update for update in self.progress.updates()}
        self.assertEqual(updates["audio"].completed, 3)
        self.assertEqual(updates["audio"].total, 7)
        self.assertEqual(updates["analysis"].completed, 0)
        self.assertEqual(updates["analysis"].total, 0)


if __name__ == "__main__":
    unittest.main()
