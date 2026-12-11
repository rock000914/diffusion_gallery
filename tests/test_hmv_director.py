import unittest

from hmv.contracts import AudioSnapshot, HmvSection, MusicEvent, MusicEventKind
from hmv.director import PerformanceDirector


class PerformanceDirectorTests(unittest.TestCase):
    def test_normal_playback_uses_readable_base_preset(self):
        director = PerformanceDirector()
        directive = director.update(AudioSnapshot(playing=True, timestamp_monotonic=1.0), now_ms=1000)
        self.assertIs(directive.section, HmvSection.NORMAL)
        self.assertEqual(directive.master_intensity, 1.0)
        self.assertEqual(directive.transition_sync, "beat")

    def test_drop_requires_strength_and_stability(self):
        director = PerformanceDirector(min_section_ms=200)
        weak = AudioSnapshot(playing=True, section=HmvSection.DROP,
                             drop_intensity=0.2, timestamp_monotonic=1.0)
        self.assertIs(director.update(weak, now_ms=1000).section, HmvSection.NORMAL)
        strong = AudioSnapshot(playing=True, section=HmvSection.DROP,
                               drop_intensity=0.9, timestamp_monotonic=1.1)
        self.assertIs(director.update(strong, now_ms=1100).section, HmvSection.NORMAL)
        directive = director.update(strong, now_ms=1350)
        self.assertIs(directive.section, HmvSection.DROP)
        self.assertEqual(directive.master_intensity, 2.0)
        self.assertGreater(directive.effect_multipliers["bass_shockwave"], 1.0)

    def test_drop_event_respects_cooldown(self):
        director = PerformanceDirector(drop_cooldown_ms=4000, min_section_ms=0)
        first = AudioSnapshot(playing=True, section=HmvSection.DROP,
                              drop_intensity=0.9, timestamp_monotonic=1.0)
        event = MusicEvent(MusicEventKind.DROP, strength=1.0)
        self.assertIs(director.update(first, (event,), now_ms=1000).section, HmvSection.DROP)
        breakdown = AudioSnapshot(playing=True, section=HmvSection.BREAKDOWN,
                                  rms=0.05, bass=0.02, timestamp_monotonic=1.05)
        self.assertIs(director.update(breakdown, now_ms=1200).section, HmvSection.BREAKDOWN)
        build = AudioSnapshot(playing=True, section=HmvSection.BUILD_UP,
                              section_strength=0.8, drop_intensity=0.9,
                              timestamp_monotonic=1.1)
        self.assertIs(director.update(build, (event,), now_ms=1500).section, HmvSection.BUILD_UP)
        self.assertIs(director.update(build, (event,), now_ms=5000).section, HmvSection.DROP)

    def test_pause_resets_section_and_multipliers(self):
        # [v2.43.54] V44 M21: 停止中は古い section/倍率を返さず、停止向けの値へ戻す。
        director = PerformanceDirector(min_section_ms=0)
        drop = AudioSnapshot(playing=True, section=HmvSection.DROP, drop_intensity=0.9)
        director.update(drop, now_ms=1000)
        paused = AudioSnapshot(playing=False, section=HmvSection.DROP, drop_intensity=0.0)
        directive = director.update(paused, now_ms=1100)
        self.assertIs(directive.section, HmvSection.NORMAL)
        self.assertEqual(dict(directive.effect_multipliers), {})
        self.assertLessEqual(directive.master_intensity, 0.65)
        self.assertEqual(directive.reason, "paused")

    def test_reset_clears_drop_cooldown(self):
        director = PerformanceDirector(min_section_ms=0)
        drop = AudioSnapshot(playing=True, section=HmvSection.DROP, drop_intensity=0.9)
        director.update(drop, now_ms=1000)
        director.reset()
        directive = director.update(drop, now_ms=1100)
        self.assertIs(directive.section, HmvSection.DROP)
        self.assertEqual(directive.reason, "drop")


if __name__ == "__main__":
    unittest.main()
