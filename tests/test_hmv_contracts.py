import unittest

from hmv.contracts import (
    EFFECT_SPEC_BY_KEY,
    EFFECT_SPECS,
    AudioSnapshot,
    EffectContext,
    HmvSection,
    MusicEvent,
    MusicEventKind,
    ProgressUpdate,
    SlidePlan,
    SlideSource,
)


class HmvContractTests(unittest.TestCase):
    def test_audio_snapshot_normalizes_audio_and_playback_values(self):
        snapshot = AudioSnapshot(
            position_ms=5000,
            duration_ms=4000,
            speed=0.1,
            rms=2.0,
            sub_bass=-1.0,
            bpm=999.0,
            beat_phase=1.5,
            section=HmvSection.DROP,
        )
        self.assertEqual(snapshot.position_ms, 4000)
        self.assertEqual(snapshot.speed, 0.25)
        self.assertEqual(snapshot.rms, 1.0)
        self.assertEqual(snapshot.sub_bass, 0.0)
        self.assertEqual(snapshot.bpm, 300.0)
        self.assertEqual(snapshot.beat_phase, 1.0)
        self.assertTrue(snapshot.is_drop)
        self.assertGreaterEqual(snapshot.energy, 0.0)
        self.assertLessEqual(snapshot.energy, 1.0)

    def test_music_event_normalizes_strength_and_kind(self):
        event = MusicEvent(MusicEventKind.DROP, position_ms=-10, strength=4.0)
        self.assertEqual(event.position_ms, 0)
        self.assertEqual(event.strength, 1.0)

    def test_effect_specs_have_unique_keys_and_config_keys(self):
        self.assertEqual(len(EFFECT_SPECS), len(EFFECT_SPEC_BY_KEY))
        self.assertEqual(len({spec.config_key for spec in EFFECT_SPECS}), len(EFFECT_SPECS))
        self.assertIn("warp_tunnel", EFFECT_SPEC_BY_KEY)
        self.assertIn("beat_flash", EFFECT_SPEC_BY_KEY)
        self.assertEqual(EFFECT_SPEC_BY_KEY["line_ripple"].legacy_config_keys,
                         ("ss_reactive_ripple",))
        self.assertEqual(EFFECT_SPEC_BY_KEY["distortion_ripple"].legacy_config_keys,
                         ("ss_reactive_ripple",))

    def test_effect_context_supports_independent_strength_up_to_200_percent(self):
        context = EffectContext(
            intensity=2.0,
            enabled={"outline": True, "rgb_glitch": True},
            strengths={"outline": 150, "rgb_glitch": 200},
        )
        self.assertTrue(context.effect_enabled("outline"))
        self.assertTrue(context.effect_enabled("rgb_glitch"))
        self.assertFalse(context.effect_enabled("warp_tunnel"))
        self.assertEqual(context.scaled_strength("outline"), 3.0)
        self.assertEqual(context.scaled_strength("rgb_glitch"), 4.0)

    def test_slide_plan_preserves_sources_and_generation(self):
        plan = SlidePlan((SlideSource("a.png", safety="sfw"),
                          SlideSource("b.png", safety="nsfw")), generation=3)
        self.assertEqual(plan.paths, ("a.png", "b.png"))
        self.assertEqual(plan.generation, 3)
        self.assertEqual(len(plan), 2)

    def test_progress_uses_completed_work_only(self):
        self.assertEqual(ProgressUpdate("audio", 0, 10).fraction, 0.0)
        self.assertEqual(ProgressUpdate("audio", 4, 10).fraction, 0.4)
        self.assertEqual(ProgressUpdate("audio", 10, 10).fraction, 1.0)
        self.assertEqual(ProgressUpdate("audio", 0, 0).fraction, 1.0)


if __name__ == "__main__":
    unittest.main()
