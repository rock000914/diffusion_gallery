import unittest

from hmv.config import (
    effect_context_values,
    get_effect_setting,
    normalize_effect_config,
    set_effect_setting,
)


class HmvConfigTests(unittest.TestCase):
    def test_legacy_ripple_enable_migrates_to_both_separate_effects(self):
        config = {"ss_reactive_ripple": False}
        self.assertFalse(get_effect_setting(config, "line_ripple").enabled)
        self.assertFalse(get_effect_setting(config, "distortion_ripple").enabled)
        normalized = normalize_effect_config(config)
        self.assertIn("ss_reactive_line_ripple", normalized)
        self.assertIn("ss_reactive_distortion_ripple", normalized)
        self.assertFalse(normalized["ss_reactive_line_ripple"])
        self.assertFalse(normalized["ss_reactive_distortion_ripple"])

    def test_new_values_override_legacy_values(self):
        config = {"ss_reactive_ripple": False, "ss_reactive_line_ripple": True}
        self.assertTrue(get_effect_setting(config, "line_ripple").enabled)
        self.assertFalse(get_effect_setting(config, "distortion_ripple").enabled)

    def test_strengths_and_master_intensity_are_clamped_to_200(self):
        config = normalize_effect_config({
            "ss_reactive_intensity": 500,
            "ss_reactive_outline_strength": 350,
            "ss_reactive_glow_strength": -10,
        })
        self.assertEqual(config["ss_reactive_intensity"], 200)
        self.assertEqual(get_effect_setting(config, "outline").strength, 200)
        self.assertEqual(get_effect_setting(config, "glow").strength, 0)

    def test_invalid_strength_falls_back_to_effect_default(self):
        config = {"ss_reactive_outline_strength": "invalid"}
        self.assertEqual(get_effect_setting(config, "outline").strength, 100)

    def test_setting_one_effect_does_not_change_another(self):
        config = normalize_effect_config({})
        before = get_effect_setting(config, "glow")
        set_effect_setting(config, "outline", enabled=False, strength=175)
        self.assertFalse(get_effect_setting(config, "outline").enabled)
        self.assertEqual(get_effect_setting(config, "outline").strength, 175)
        self.assertEqual(get_effect_setting(config, "glow"), before)

    def test_context_values_use_effect_keys_and_exact_config_keys(self):
        config = normalize_effect_config({})
        set_effect_setting(config, "rgb_glitch", enabled=True, strength=125)
        enabled, strengths = effect_context_values(config)
        self.assertTrue(enabled["rgb_glitch"])
        self.assertEqual(strengths["rgb_glitch"], 125.0)
        self.assertEqual(config["ss_reactive_rgb_glitch"], True)
        self.assertEqual(config["ss_reactive_rgb_glitch_strength"], 125)


if __name__ == "__main__":
    unittest.main()
