"""Kick-sync verification on VOL27 through the real playback path
(FIX_PROMPT_V35 絶対条件2-3).

Instead of counting analysis events, this drives the same pipeline the
viewer uses every tick:

    snapshot -> events_between(cursor, position) -> EffectContext
    -> GpuFxAdapter.update -> GpuFxParams.scale (the drawn pulse)

and the same per-beat fallback-pulse decision (the real FullViewer
method ``_beat_has_kick_pulse`` + ``_transition_pulse_scale``).

It also runs the v2.43.45 adapter (loaded from git at runtime, not
copied into the repo) on the identical input and compares the pulse
series, so "same as v2.43.45" is measured, not assumed.

Run:  python -m unittest tests.test_kick_sync_v35 -v
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATED_ROOT = tempfile.TemporaryDirectory(prefix="dg_kick_v35_")
for _key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[_key] = str(Path(_ISOLATED_ROOT.name) / _key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _ISOLATED_ROOT.name

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hmv.audio import AudioFeatureAnalyzer          # noqa: E402
from hmv.contracts import EFFECT_SPECS, EffectContext, MusicEventKind  # noqa: E402
from hmv.gpu_adapter import GpuFxAdapter             # noqa: E402

VOL27 = ROOT / "bgm" / "EDM MIX MEGA BASS BOOSTED VOL27.mp3"
ROLLBACK_COMMIT = "a7fde954"

# The set the app has enabled by default (existing effects) plus the V22
# pulse keys; enough to exercise every kick merge path.
ENABLED = ("kick_pulse", "beat_zoom", "line_ripple", "distortion_ripple",
           "bass_shockwave", "particles", "particle_burst", "outline", "glow")


def _load_rollback_adapter():
    """Load hmv/gpu_adapter.py from the v2.43.45 rollback commit (test-only)."""
    try:
        source = subprocess.run(
            ["git", "show", f"{ROLLBACK_COMMIT}:hmv/gpu_adapter.py"],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        )
    except OSError:
        return None
    if source.returncode != 0 or not source.stdout:
        return None
    import importlib.util
    target = Path(_ISOLATED_ROOT.name) / "gpu_adapter_v24345.py"
    target.write_text(source.stdout, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("gpu_adapter_v24345", target)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.GpuFxAdapter


def _context(snapshot):
    return EffectContext(
        snapshot=snapshot,
        intensity=1.2,
        enabled={spec.key: spec.key in ENABLED for spec in EFFECT_SPECS},
        strengths={key: 140.0 for key in ENABLED},
    )


class KickSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not VOL27.is_file():
            raise unittest.SkipTest(f"VOL27 not found: {VOL27}")
        cls.result = AudioFeatureAnalyzer().analyze(str(VOL27))

    def _run(self, adapter, viewer_harness, limit_ms=None):
        """Walk the track at 60 fps like the viewer tick loop."""
        from hmv.rotation import RandomRotation
        from png_viewer import FullViewer, _transition_pulse_scale  # noqa: F401

        duration = int(self.result.duration_ms)
        end = duration if limit_ms is None else min(duration, int(limit_ms))
        adapter.reset()
        cursor = 0
        position = 0.0
        dt_ms = 1000.0 / 60.0
        pulse_started = None
        last_beat = -1
        pulse_starts: dict[int, int] = {}
        scales = []
        beat_of_scale = []
        while position < end:
            snapshot = self.result.snapshot(position, playing=True)
            events = self.result.events_between(cursor, position + 1)
            cursor = position + 1
            beat = int(snapshot.beat_index)
            if beat != last_beat:
                last_beat = beat
                if not viewer_harness._beat_has_kick_pulse(snapshot):
                    pulse_started = 0.0
                    pulse_starts[beat] = pulse_starts.get(beat, 0) + 1
                else:
                    pulse_started = None
            pulse_scale = 1.0
            if pulse_started is not None:
                pulse_started += dt_ms
                pulse_scale = _transition_pulse_scale(pulse_started, 350)
                if pulse_started >= 350:
                    pulse_started = None
            adapter.set_beat_pulse_scale(pulse_scale)
            params = adapter.update(_context(snapshot), events, dt_ms)
            scales.append(round(float(params.scale), 5))
            beat_of_scale.append(beat)
            position += dt_ms
        return scales, beat_of_scale, pulse_starts

    def test_vol27_no_beat_fires_twice(self):
        from png_viewer import FullViewer

        harness = FullViewer.__new__(FullViewer)
        harness._hmv_analysis_result = self.result
        adapter = GpuFxAdapter()
        scales, beats, pulse_starts = self._run(adapter, harness)
        multi = {beat: count for beat, count in pulse_starts.items() if count > 1}
        # Count rising edges of the drawn scale per beat as a second check.
        edges: dict[int, int] = {}
        previous = 1.0
        for scale, beat in zip(scales, beats):
            if scale > previous + 1e-4 and scale > 1.0005:
                edges[beat] = edges.get(beat, 0) + 1
            previous = scale
        # A beat may legitimately carry several KICK drums; what must never
        # happen is a second pulse manufactured on top of them. Within one
        # beat the adapter may add: the beat_zoom rise (+1), the bar rise
        # on bar boundaries (+1) and at most one ONSET merge / fallback
        # (+1), hence the kicks+3 bound.
        beat_times = [float(t) * 1000.0 for t in self.result.beat_times]
        kicks_per_beat: dict[int, int] = {}
        for index, start in enumerate(beat_times):
            end = beat_times[index + 1] if index + 1 < len(beat_times) else start + 500.0
            # ±50 ms tolerance: an event sitting 0.1 ms past the boundary is
            # still delivered to the previous beat by the tick loop.
            kicks_per_beat[index] = sum(
                1 for event in self.result.events_between(start - 50.0, end + 50.0)
                if event.kind is MusicEventKind.KICK)
        over = {beat: (count, kicks_per_beat.get(beat, 0))
                for beat, count in edges.items()
                if count > kicks_per_beat.get(beat, 0) + 3}
        print(f"\n[V22 kick] BPM={self.result.bpm:.2f} beats={len(self.result.beat_times)} "
              f"frames={len(scales)} scale range={min(scales):.4f}..{max(scales):.4f}")
        print(f"[V22 kick] beats with 2+ fallback pulses={len(multi)} "
              f"beats over (kicks+3) edges={len(over)}")
        self.assertEqual(multi, {})
        self.assertEqual(over, {})

    def test_drawn_pulse_matches_v24345_adapter(self):
        from png_viewer import FullViewer

        old_cls = _load_rollback_adapter()
        if old_cls is None:
            self.skipTest("git rollback commit unavailable")
        harness = FullViewer.__new__(FullViewer)
        harness._hmv_analysis_result = self.result
        new_scales, _, _ = self._run(GpuFxAdapter(), harness)
        harness = FullViewer.__new__(FullViewer)
        harness._hmv_analysis_result = self.result
        old_scales, _, _ = self._run(old_cls(), harness)
        count = min(len(new_scales), len(old_scales))
        differences = [index for index in range(count)
                       if abs(new_scales[index] - old_scales[index]) > 0.02]
        print(f"\n[V22 kick] adapter A/B frames={count} "
              f"scale differences>0.02: {len(differences)}")
        # The pulse/zoom logic is shared; differences may only come from the
        # effects that changed on purpose (glow etc. do not touch p.scale).
        self.assertLess(len(differences), count * 0.01)


if __name__ == "__main__":
    unittest.main()
