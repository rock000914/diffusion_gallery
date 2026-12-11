import random
from types import SimpleNamespace
import unittest

from hmv.contracts import (
    AudioSnapshot,
    SlideDirection,
    SlideLoadState,
    SlidePlan,
    SlideSource,
)
from hmv.slideshow import (
    CycleRandomQueue,
    PrefetchQueue,
    RequestPurpose,
    SlideLoadCoordinator,
    SlideScheduler,
    SlideshowEngine,
    SyncMode,
    button_direction,
    click_direction,
    fit_rectangle,
    fit_slide,
    key_direction,
    logical_dimensions,
    mouse_button_direction,
    navigation_direction,
    plan_adjacent_slides,
)


def make_sources(count, *, prefix="slide", tag=None, safety="sfw"):
    return tuple(
        SlideSource(
            f"{prefix}-{index}.png",
            metadata={"tag": tag} if tag is not None else {},
            safety=safety,
        )
        for index in range(count)
    )


def beat_snapshot(index, now, *, playing=True, bpm=120.0):
    return AudioSnapshot(
        position_ms=index * 500,
        duration_ms=600_000,
        playing=playing,
        bpm=bpm,
        beat_index=index,
        bar_index=index // 4,
        timestamp_monotonic=now,
    )


def bar_snapshot(index, now, *, playing=True, bpm=120.0):
    return AudioSnapshot(
        position_ms=index * 2000,
        duration_ms=600_000,
        playing=playing,
        bpm=bpm,
        beat_index=index * 4,
        bar_index=index,
        timestamp_monotonic=now,
    )


class CycleRandomQueueTests(unittest.TestCase):
    def test_every_item_appears_once_in_each_cycle(self):
        plan = SlidePlan(make_sources(7), generation=4)
        queue = CycleRandomQueue(plan, rng=random.Random(1234))
        for expected_cycle in range(1, 4):
            indices = []
            for _ in range(len(plan)):
                self.assertIsNotNone(queue.next())
                indices.append(queue.current_index)
            self.assertEqual(set(indices), set(range(len(plan))))
            self.assertEqual(len(indices), len(set(indices)))
            self.assertEqual(queue.cycle_number, expected_cycle)
            self.assertEqual(queue.remaining_in_cycle, 0)
        self.assertEqual(queue.generation, 4)

    def test_duplicate_paths_are_distinct_cycle_slots(self):
        sources = tuple(SlideSource("same.png", metadata={"slot": index})
                        for index in range(3))
        queue = CycleRandomQueue(SlidePlan(sources), rng=random.Random(8))
        indices = []
        for _ in sources:
            queue.next()
            indices.append(queue.current_index)
        self.assertEqual(set(indices), {0, 1, 2})

    def test_previous_replays_history_without_starting_a_cycle_early(self):
        queue = CycleRandomQueue(make_sources(4), rng=random.Random(5))
        shown = []
        for _ in range(4):
            queue.next()
            shown.append(queue.current_index)
        self.assertEqual(queue.cycle_number, 1)
        queue.previous()
        self.assertEqual(queue.current_index, shown[2])
        queue.next()
        self.assertEqual(queue.current_index, shown[3])
        self.assertEqual(queue.cycle_number, 1)
        queue.next()
        self.assertEqual(queue.cycle_number, 2)
        queue.previous()
        self.assertEqual(queue.current_index, shown[3])

    def test_cycle_boundary_reshuffles(self):
        queue = CycleRandomQueue(make_sources(8), rng=random.Random(7))
        first = []
        for _ in range(8):
            queue.next()
            first.append(queue.current_index)
        second = []
        for _ in range(8):
            queue.next()
            second.append(queue.current_index)
        self.assertNotEqual(first, second)
        self.assertEqual(set(second), set(first))

    def test_tag_and_safety_groups_are_contiguous(self):
        specifications = (
            ("a", "sfw"), ("a", "sfw"), ("a", "nsfw"),
            ("b", "sfw"), ("b", "sfw"), ("b", "nsfw"),
            ("c", "sfw"), ("c", "sfw"),
        )
        sources = tuple(SlideSource(f"{tag}-{safety}-{index}.png",
                                    metadata={"tag": tag}, safety=safety)
                        for index, (tag, safety) in enumerate(specifications))
        queue = CycleRandomQueue(SlidePlan(sources), rng=random.Random(11),
                                 group_keys=("tag", "safety"))
        order = []
        for _ in sources:
            queue.next()
            order.append(queue.current_index)
        self.assertEqual(set(order), set(range(len(sources))))
        for tag in ("a", "b", "c"):
            for safety in ("sfw", "nsfw"):
                positions = [position for position, index in enumerate(order)
                             if sources[index].metadata["tag"] == tag
                             and sources[index].safety == safety]
                if positions:
                    self.assertEqual(positions, list(range(positions[0], positions[-1] + 1)))

    def test_empty_plan_and_plan_replacement(self):
        queue = CycleRandomQueue(make_sources(2), rng=random.Random(1))
        self.assertIsNotNone(queue.next())
        queue.set_plan(SlidePlan(make_sources(3, prefix="new"), generation=9))
        self.assertIsNone(queue.current)
        queue.next()
        self.assertTrue(queue.current.path.startswith("new-"))
        self.assertEqual(queue.generation, 9)
        empty = CycleRandomQueue(SlidePlan(), rng=random.Random(1))
        self.assertIsNone(empty.next())
        self.assertIsNone(empty.previous())
        self.assertEqual(empty.remaining_in_cycle, 0)


class SlideSchedulerTests(unittest.TestCase):
    def test_beat_timing_and_repeated_snapshot_deduplication(self):
        scheduler = SlideScheduler(SyncMode.BEAT, interval_ms=1000)
        first = beat_snapshot(0, 0.0)
        self.assertIsNone(scheduler.update(first, now=0.0))
        self.assertIsNone(scheduler.update(first, now=0.0))
        self.assertIsNone(scheduler.update(beat_snapshot(0, 0.5), now=0.5))
        event = scheduler.update(beat_snapshot(1, 1.0), now=1.0)
        self.assertEqual(event.reason, SyncMode.BEAT)
        self.assertEqual(event.direction, SlideDirection.NEXT)
        self.assertIsNone(scheduler.update(beat_snapshot(1, 1.0), now=1.0))
        self.assertIsNone(scheduler.update(beat_snapshot(1, 1.1), now=1.1))
        self.assertEqual(scheduler.update(beat_snapshot(2, 2.0), now=2.0).reason,
                         SyncMode.BEAT)

    def test_beat_and_bar_multipliers(self):
        beats = SlideScheduler(SyncMode.BEAT, beat_every=2)
        beats.update(beat_snapshot(0, 0.0), now=0.0)
        self.assertIsNone(beats.update(beat_snapshot(1, 1.0), now=1.0))
        self.assertIsNotNone(beats.update(beat_snapshot(2, 2.0), now=2.0))
        self.assertIsNone(beats.update(beat_snapshot(2, 2.0), now=2.0))
        self.assertIsNotNone(beats.update(beat_snapshot(4, 4.0), now=4.0))

        bars = SlideScheduler(SyncMode.BAR, bar_every=2)
        bars.update(bar_snapshot(0, 0.0), now=0.0)
        self.assertIsNone(bars.update(bar_snapshot(1, 2.0), now=2.0))
        event = bars.update(bar_snapshot(2, 4.0), now=4.0)
        self.assertEqual(event.reason, SyncMode.BAR)
        self.assertIsNone(bars.update(bar_snapshot(2, 4.0), now=4.0))

    def test_timer_fallback_without_audio_or_without_bpm(self):
        for snapshot in (None, beat_snapshot(0, 0.0, bpm=0.0)):
            scheduler = SlideScheduler(SyncMode.BEAT, interval_ms=1000)
            self.assertIsNone(scheduler.update(snapshot, now=0.0))
            self.assertIsNone(scheduler.update(snapshot, now=0.999))
            event = scheduler.update(snapshot, now=1.0)
            self.assertEqual(event.reason, SyncMode.TIMER)
            self.assertIsNone(scheduler.update(snapshot, now=1.0))

    def test_timer_is_frame_rate_independent(self):
        event_times = []
        for step in (0.1, 0.01):
            scheduler = SlideScheduler(SyncMode.TIMER, interval_ms=1000)
            scheduler.update(None, now=0.0)
            times = []
            frames = int(round(5.0 / step))
            for frame in range(1, frames + 1):
                now = round(frame * step, 6)
                if scheduler.update(None, now=now) is not None:
                    times.append(now)
            event_times.append(times)
        self.assertEqual(event_times[0], [1.0, 2.0, 3.0, 4.0, 5.0])
        self.assertEqual(event_times[1], event_times[0])

    def test_delayed_timer_ticks_do_not_accumulate_processing_delay(self):
        scheduler = SlideScheduler(SyncMode.TIMER, interval_ms=1000)
        scheduler.update(None, now=0.0)
        self.assertIsNotNone(scheduler.update(None, now=1.1))
        self.assertIsNotNone(scheduler.update(None, now=2.0))
        self.assertIsNone(scheduler.update(None, now=2.999))
        self.assertIsNotNone(scheduler.update(None, now=3.0))
        self.assertIsNotNone(scheduler.update(None, now=5.2))
        self.assertIsNone(scheduler.update(None, now=6.199))
        self.assertIsNotNone(scheduler.update(None, now=6.2))

    def test_configure_interval_reanchors_timer_without_immediate_event(self):
        scheduler = SlideScheduler(SyncMode.TIMER, interval_ms=1000)
        scheduler.update(None, now=0.0)
        self.assertIsNone(scheduler.update(None, now=0.9))
        scheduler.configure(interval_ms=2000)
        self.assertIsNone(scheduler.update(None, now=0.9))
        self.assertIsNone(scheduler.update(None, now=1.0))
        self.assertIsNone(scheduler.update(None, now=2.899))
        self.assertIsNotNone(scheduler.update(None, now=2.9))
        self.assertIsNone(scheduler.update(None, now=4.899))
        self.assertIsNotNone(scheduler.update(None, now=4.9))

    def test_pause_uses_timer_and_resume_reanchors_without_immediate_event(self):
        scheduler = SlideScheduler(SyncMode.BEAT, interval_ms=1000)
        scheduler.update(beat_snapshot(0, 0.0), now=0.0)
        paused = beat_snapshot(0, 0.1, playing=False)
        self.assertIsNone(scheduler.update(paused, now=0.1))
        self.assertIsNone(scheduler.update(paused, now=1.099))
        self.assertEqual(scheduler.update(paused, now=1.1).reason, SyncMode.TIMER)
        self.assertIsNone(scheduler.update(beat_snapshot(1, 1.2), now=1.2))
        self.assertIsNone(scheduler.update(beat_snapshot(1, 1.3), now=1.3))
        self.assertEqual(scheduler.update(beat_snapshot(2, 2.2), now=2.2).reason,
                         SyncMode.BEAT)

    def test_seek_rebases_beat_anchor_and_does_not_catch_up(self):
        scheduler = SlideScheduler(SyncMode.BEAT, interval_ms=1000)
        scheduler.update(beat_snapshot(0, 0.0), now=0.0)
        sought = beat_snapshot(20, 0.1)
        self.assertIsNone(scheduler.update(sought, now=0.1))
        self.assertIsNone(scheduler.update(sought, now=0.2))
        self.assertIsNone(scheduler.update(beat_snapshot(20, 0.3), now=0.3))
        self.assertEqual(scheduler.update(beat_snapshot(21, 0.6), now=0.6).reason,
                         SyncMode.BEAT)

    def test_seek_rebases_timer_deadline(self):
        scheduler = SlideScheduler(SyncMode.TIMER, interval_ms=1000)
        scheduler.update(beat_snapshot(0, 0.0), now=0.0)
        sought = beat_snapshot(20, 0.1)
        self.assertIsNone(scheduler.update(sought, now=0.1))
        self.assertIsNone(scheduler.update(beat_snapshot(20, 1.09), now=1.09))
        self.assertEqual(scheduler.update(beat_snapshot(20, 1.1), now=1.1).reason,
                         SyncMode.TIMER)

    def test_index_jump_emits_only_one_event(self):
        scheduler = SlideScheduler(SyncMode.BEAT)
        scheduler.update(beat_snapshot(0, 0.0), now=0.0)
        jumped = beat_snapshot(5, 2.5)
        self.assertIsNotNone(scheduler.update(jumped, now=2.5))
        self.assertIsNone(scheduler.update(jumped, now=2.5))
        self.assertIsNone(scheduler.update(jumped, now=2.6))

    def test_invalid_timing_configuration_is_rejected(self):
        with self.assertRaises(ValueError):
            SlideScheduler(interval_ms=0)
        with self.assertRaises(ValueError):
            SlideScheduler(beat_every=0)
        with self.assertRaises(ValueError):
            SlideScheduler(bar_every=-1)


class SlideLoadCoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.plan = SlidePlan(make_sources(3), generation=7)
        self.loads = SlideLoadCoordinator(self.plan)

    def test_load_state_transitions_and_payload(self):
        self.assertEqual(self.loads.state(), SlideLoadState.IDLE)
        request = self.loads.request(self.plan.sources[0])
        self.assertEqual(self.loads.state(request), SlideLoadState.LOADING)
        payload = object()
        status = self.loads.complete(request, payload)
        self.assertEqual(status.state, SlideLoadState.READY)
        self.assertIs(self.loads.current_payload, payload)
        self.assertEqual(self.loads.display(request).state, SlideLoadState.DISPLAYING)
        self.assertIsNone(self.loads.complete(request, object()))

    def test_stale_display_result_cannot_overwrite_current_request(self):
        old = self.loads.request(self.plan.sources[0])
        current = self.loads.request(self.plan.sources[1], direction=SlideDirection.NEXT)
        self.assertIsNone(self.loads.current_payload)
        self.assertIsNone(self.loads.complete(old, "old image"))
        self.assertIsNone(self.loads.fail(old, "old failure"))
        self.assertIsNone(self.loads.display(old))
        new_payload = object()
        self.loads.complete(current, new_payload)
        self.assertIs(self.loads.current_payload, new_payload)
        self.assertEqual(self.loads.current_request.token, current.token)

    def test_old_generation_and_cancelled_results_are_rejected(self):
        old = self.loads.request(self.plan.sources[0])
        self.loads.set_plan(SlidePlan(make_sources(2, prefix="new"), generation=8))
        self.assertEqual(self.loads.generation, 8)
        self.assertIsNone(self.loads.complete(old, "stale"))
        self.assertIsNone(self.loads.status(old))
        current = self.loads.request(self.loads.plan.sources[0])
        self.assertTrue(self.loads.cancel(current))
        self.assertEqual(self.loads.state(), SlideLoadState.IDLE)
        self.assertIsNone(self.loads.complete(current, "cancelled"))

    def test_failure_is_terminal_until_another_request(self):
        request = self.loads.request(self.plan.sources[0])
        status = self.loads.fail(request, "decode failed")
        self.assertEqual(status.state, SlideLoadState.FAILED)
        self.assertEqual(status.error, "decode failed")
        self.assertIsNone(self.loads.fail(request, "again"))
        self.assertIsNone(self.loads.display(request))

    def test_prefetch_completion_does_not_become_the_display(self):
        prefetch = self.loads.request(self.plan.sources[1], purpose=RequestPurpose.PREFETCH)
        self.loads.complete(prefetch, "neighbor")
        self.assertIsNone(self.loads.current_request)
        self.assertEqual(self.loads.state(prefetch), SlideLoadState.READY)
        self.assertIsNone(self.loads.display(prefetch))


class PrefetchPlanningTests(unittest.TestCase):
    def setUp(self):
        self.plan = SlidePlan(make_sources(5), generation=3)
        self.loads = SlideLoadCoordinator(self.plan)

    def test_previous_current_next_plan_and_capacity_priority(self):
        adjacent = plan_adjacent_slides(self.plan, 2)
        self.assertEqual([item.offset for item in adjacent], [-1, 0, 1])
        self.assertEqual([item.index for item in adjacent], [1, 2, 3])
        bounded = plan_adjacent_slides(self.plan, 2, capacity=2)
        self.assertEqual([item.offset for item in bounded], [0, 1])
        self.assertEqual([item.index for item in bounded], [2, 3])

    def test_adjacent_plan_wraps_and_deduplicates_short_playlists(self):
        wrapped = plan_adjacent_slides(self.plan, 0)
        self.assertEqual([item.index for item in wrapped], [4, 0, 1])
        short = SlidePlan(make_sources(2))
        self.assertEqual([item.index for item in plan_adjacent_slides(short, 0)], [0, 1])
        single = SlidePlan(make_sources(1))
        self.assertEqual([item.index for item in plan_adjacent_slides(single, 0)], [0])
        self.assertEqual(plan_adjacent_slides(SlidePlan(), 0), ())

    def test_queue_is_bounded_and_cancels_non_adjacent_requests(self):
        queue = PrefetchQueue(self.loads, capacity=2)
        first = queue.reconcile(self.plan, 2)
        self.assertEqual(len(queue), 2)
        self.assertEqual(queue.pending_count, 2)
        old_requests = [entry.request for entry in first]
        queue.reconcile(self.plan, 4)
        self.assertEqual(len(queue), 2)
        for request in old_requests:
            self.assertEqual(self.loads.state(request), SlideLoadState.IDLE)
            self.assertIsNone(self.loads.complete(request, "stale"))
        self.assertEqual({entry.index for entry in queue.entries}, {0, 4})

    def test_ready_adjacent_request_is_retained(self):
        queue = PrefetchQueue(self.loads, capacity=3)
        queue.reconcile(self.plan, 1)
        retained = {entry.index: entry.request for entry in queue.entries}
        ready = retained[0]
        self.loads.complete(ready, "decoded")
        queue.reconcile(self.plan, 2)
        current = {entry.index: entry.request for entry in queue.entries}
        self.assertEqual(current[1], retained[1])
        self.assertEqual(current[2], retained[2])
        self.assertNotIn(0, current)
        self.assertEqual(self.loads.state(ready), SlideLoadState.IDLE)

    def test_clear_cancels_owned_prefetch_but_not_reused_display_request(self):
        display = self.loads.request(self.plan.sources[2])
        queue = PrefetchQueue(self.loads, capacity=3)
        entries = queue.reconcile(self.plan, 2, current_request=display)
        self.assertEqual(len(entries), 3)
        self.assertEqual(queue.pending_count, 2)
        cancelled = queue.clear()
        self.assertEqual(len(cancelled), 2)
        self.assertEqual(len(queue), 0)
        self.assertEqual(self.loads.current_request, display)

    def test_generation_mismatch_and_invalid_capacity_are_rejected(self):
        queue = PrefetchQueue(self.loads)
        with self.assertRaises(ValueError):
            queue.reconcile(SlidePlan(self.plan.sources, generation=99), 0)
        with self.assertRaises(ValueError):
            PrefetchQueue(self.loads, capacity=0)
        with self.assertRaises(IndexError):
            plan_adjacent_slides(self.plan, 5)


class GeometryTests(unittest.TestCase):
    def test_landscape_portrait_and_ultrawide_aspect_preserving_fit(self):
        landscape = fit_rectangle(1920, 1080, 1000, 1000)
        self.assertAlmostEqual(landscape.actual_width, 1000.0)
        self.assertAlmostEqual(landscape.actual_height, 562.5)
        self.assertAlmostEqual(landscape.logical_rect.y, 218.75)

        portrait = fit_rectangle(1080, 1920, 1000, 1000)
        self.assertAlmostEqual(portrait.actual_width, 562.5)
        self.assertAlmostEqual(portrait.actual_height, 1000.0)
        self.assertAlmostEqual(portrait.logical_rect.x, 218.75)

        ultrawide = fit_rectangle(3440, 1440, 1920, 1080)
        self.assertAlmostEqual(ultrawide.actual_width, 1920.0)
        self.assertAlmostEqual(ultrawide.actual_height, 1920.0 * 1440.0 / 3440.0)
        self.assertAlmostEqual(ultrawide.logical_rect.x, 0.0)
        self.assertGreater(ultrawide.logical_rect.y, 0.0)
        for geometry in (landscape, portrait, ultrawide):
            self.assertAlmostEqual(geometry.actual_width / geometry.actual_height,
                                   geometry.image_width / geometry.image_height)

    def test_dpr_keeps_logical_geometry_stable_and_scales_physical_geometry(self):
        baseline = fit_rectangle(1600, 900, 1000, 800)
        for ratio in (1.0, 1.25, 1.5, 2.0, 3.0):
            geometry = fit_rectangle(1600, 900, 1000, 800, device_pixel_ratio=ratio)
            self.assertEqual(geometry.logical_rect, baseline.logical_rect)
            self.assertAlmostEqual(geometry.physical_rect.width,
                                   baseline.actual_width * ratio)
            self.assertAlmostEqual(geometry.physical_rect.height,
                                   baseline.actual_height * ratio)
            logical = logical_dimensions(1000 * ratio, 800 * ratio, ratio)
            self.assertEqual(logical, (1000.0, 800.0))
            converted = fit_rectangle(1600, 900, *logical, device_pixel_ratio=ratio)
            self.assertEqual(converted.logical_rect, baseline.logical_rect)

    def test_slide_source_dimensions_and_unknown_dimensions(self):
        source = SlideSource("portrait.png", width=900, height=1600)
        geometry = fit_slide(source, 800, 600)
        self.assertAlmostEqual(geometry.actual_width, 337.5)
        self.assertAlmostEqual(geometry.actual_height, 600.0)
        unknown = fit_slide(SlideSource("unknown.png"), 800, 600)
        self.assertEqual(unknown.actual_logical_size, (0.0, 0.0))
        self.assertEqual(unknown.logical_rect.x, 400.0)
        self.assertEqual(unknown.logical_rect.y, 300.0)

    def test_invalid_geometry_values_are_rejected(self):
        with self.assertRaises(ValueError):
            fit_rectangle(100, 100, 100, 100, device_pixel_ratio=0)
        with self.assertRaises(ValueError):
            fit_rectangle(-1, 100, 100, 100)
        with self.assertRaises(ValueError):
            logical_dimensions(100, 100, float("nan"))


class NavigationTests(unittest.TestCase):
    def test_spatial_left_and_right_clicks(self):
        self.assertEqual(click_direction(0, 1000), SlideDirection.PREVIOUS)
        self.assertEqual(click_direction(499, 1000), SlideDirection.PREVIOUS)
        self.assertEqual(click_direction(500, 1000), SlideDirection.NEXT)
        self.assertEqual(click_direction(999, 1000), SlideDirection.NEXT)
        self.assertIsNone(click_direction(10, 0))

    def test_mouse_buttons_arrow_buttons_and_keyboard_arrows(self):
        self.assertEqual(mouse_button_direction("left"), SlideDirection.PREVIOUS)
        self.assertEqual(mouse_button_direction("RightButton"), SlideDirection.NEXT)
        self.assertIsNone(mouse_button_direction("middle"))
        self.assertEqual(button_direction("previous"), SlideDirection.PREVIOUS)
        self.assertEqual(button_direction("arrow_right"), SlideDirection.NEXT)
        self.assertEqual(key_direction("Left"), SlideDirection.PREVIOUS)
        self.assertEqual(key_direction("ArrowRight"), SlideDirection.NEXT)
        self.assertEqual(key_direction("Up"), SlideDirection.PREVIOUS)
        self.assertEqual(key_direction("Down"), SlideDirection.NEXT)
        self.assertEqual(key_direction(SimpleNamespace(name="Key_Left")),
                         SlideDirection.PREVIOUS)
        self.assertIsNone(key_direction("Escape"))

    def test_small_navigation_adapter_api(self):
        self.assertEqual(navigation_direction("click", 100, viewport_width=1000),
                         SlideDirection.PREVIOUS)
        self.assertEqual(navigation_direction("button", "next"), SlideDirection.NEXT)
        self.assertEqual(navigation_direction("key", "ArrowLeft"),
                         SlideDirection.PREVIOUS)
        with self.assertRaises(ValueError):
            navigation_direction("click", 100)
        with self.assertRaises(ValueError):
            navigation_direction("unknown", "next")


class SlideshowEngineTests(unittest.TestCase):
    def test_engine_composes_navigation_audio_and_stale_load_protection(self):
        plan = SlidePlan(make_sources(4), generation=12)
        engine = SlideshowEngine(plan, mode=SyncMode.BEAT, interval_ms=1000,
                                 rng=random.Random(42))
        first = engine.navigate(SlideDirection.NEXT)
        self.assertEqual(first.generation, 12)
        self.assertEqual(engine.loads.state(first), SlideLoadState.LOADING)
        self.assertEqual(len(engine.prefetch), 3)
        payload = object()
        self.assertEqual(engine.complete(first, payload).state, SlideLoadState.READY)
        self.assertEqual(engine.display(first).state, SlideLoadState.DISPLAYING)

        initial = beat_snapshot(0, 0.0)
        self.assertIsNone(engine.update_audio(initial, now=0.0))
        self.assertIsNone(engine.update_audio(initial, now=0.0))
        second = engine.update_audio(beat_snapshot(1, 1.0), now=1.0)
        self.assertIsNotNone(second)
        self.assertEqual(second.direction, SlideDirection.NEXT)
        self.assertIsNone(engine.complete(first, "stale image"))
        self.assertIsNone(engine.loads.current_payload)
        previous = engine.navigate(SlideDirection.PREVIOUS)
        self.assertEqual(previous.direction, SlideDirection.PREVIOUS)
        self.assertEqual(engine.queue.current, previous.source)

    def test_engine_plan_replacement_cancels_prefetch_and_resets_scheduler(self):
        engine = SlideshowEngine(SlidePlan(make_sources(3), generation=1),
                                 rng=random.Random(3))
        engine.navigate(SlideDirection.NEXT)
        cancelled = engine.set_plan(SlidePlan(make_sources(2, prefix="new"), generation=2))
        self.assertEqual(len(cancelled), 2)
        self.assertEqual(engine.plan.generation, 2)
        self.assertEqual(engine.loads.state(), SlideLoadState.IDLE)
        self.assertIsNone(engine.update_audio(None, now=0.0))
        self.assertIsNotNone(engine.update_audio(None, now=5.0))


if __name__ == "__main__":
    unittest.main()
