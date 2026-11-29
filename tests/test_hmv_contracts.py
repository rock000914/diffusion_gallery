import unittest

from hmv.config import get_effect_setting, normalize_effect_config, set_effect_setting
from hmv.contracts import (
    EFFECT_SPEC_BY_KEY,
    EFFECT_SPECS,
    AudioSnapshot,
    EffectContext,
    HmvSection,
    MusicEvent,
    MusicEventKind,
    ProgressUpdate,
    SPECTRUM_BIN_COUNT,
    SlidePlan,
    SlideSource,
    normalize_pulse_origin,
    pulse_origin_xy,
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
            spectrum=(2.0, -1.0),
            section=HmvSection.DROP,
        )
        self.assertEqual(snapshot.position_ms, 4000)
        self.assertEqual(snapshot.speed, 0.25)
        self.assertEqual(snapshot.rms, 1.0)
        self.assertEqual(snapshot.sub_bass, 0.0)
        self.assertEqual(snapshot.bpm, 300.0)
        self.assertEqual(snapshot.beat_phase, 1.0)
        self.assertEqual(snapshot.spectrum, (1.0, 0.0))
        self.assertEqual(SPECTRUM_BIN_COUNT, 24)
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

    def test_color_rotation_migrates_legacy_edm_without_sharing_its_toggle(self):
        config = {"ss_reactive_edm": True, "ss_reactive_edm_strength": 170}
        migrated = get_effect_setting(config, "color_rotation")
        self.assertTrue(migrated.enabled)
        self.assertEqual(migrated.strength, 170)
        set_effect_setting(config, "color_rotation", enabled=False, strength=90)
        self.assertFalse(get_effect_setting(config, "color_rotation").enabled)
        self.assertTrue(config["ss_reactive_edm"])
        self.assertEqual(config["ss_reactive_edm_strength"], 170)
        self.assertEqual(get_effect_setting(config, "color_rotation").strength, 90)
        self.assertIn("ss_reactive_color_rotation", normalize_effect_config(config))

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

    def test_pulse_origins_cover_all_edges_and_normalize_invalid_values(self):
        expected = {
            "center": (80.0, 50.0), "top": (80.0, 0.0),
            "bottom": (80.0, 100.0), "left": (0.0, 50.0), "right": (160.0, 50.0),
        }
        for origin, point in expected.items():
            self.assertEqual(pulse_origin_xy(160, 100, origin), point)
            self.assertEqual(EffectContext(pulse_origin=origin).pulse_origin, origin)
        self.assertEqual(normalize_pulse_origin("invalid"), "center")
        self.assertEqual(EffectContext(pulse_origin=None).pulse_origin, "center")

    def test_sequence_mode_selects_one_checked_effect_per_slide(self):
        enabled = {spec.key: spec.key in {"kick_pulse", "glow", "beat_zoom"}
                   for spec in EFFECT_SPECS}
        for index, expected in enumerate(("kick_pulse", "glow", "beat_zoom", "kick_pulse")):
            context = EffectContext(enabled=enabled, sequence_mode=True, sequence_index=index)
            self.assertEqual([key for key in enabled if context.effect_enabled(key)], [expected])
        simultaneous = EffectContext(enabled=enabled)
        self.assertTrue(all(simultaneous.effect_enabled(key) for key in enabled
                            if enabled[key]))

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
