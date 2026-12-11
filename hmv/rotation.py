"""v2.43.38 エフェクト出現のランダムローテーション（FEATURE_PROMPT_V24 変更1）。

旧「全部同時(all)」/「順番に切り替え(sequence)」を廃止し、有効化された
エフェクトのうち 3〜5 個（有効数が上限なら全部）をランダムに同時表示。
4 拍 / 8 拍のどちらかをその都度ランダムに選び、**拍の境界でのみ**入れ替える。
直前とまったく同じ組み合わせは、他に候補がある限り選ばない。

拍の数えは解析結果の beat_index を使う（V22 の same_beat と同じ情報源）。
キックパルス等の拍そのものへの反応（エンベロープ）はこの対象に含めない。

変更2（演出中の強弱・モジュレーション）: 表示中の各エフェクトの強さに
0.75〜1.15 倍のなめらかな変動（エフェクトごとに位相の違う LFO + 緩やかな
ランダムウォーク）を乗せる。拍同期の点滅にはしない。0 に落ちて消えない。
安全フラッシュ上限（0.12）・キック発火判定には影響させない（見た目の強さのみ）。
"""

from __future__ import annotations

import math
import random
import time
import zlib

from hmv.contracts import EFFECT_CATEGORY_BY_KEY

ROTATION_MIN = 3
ROTATION_MAX = 5

# モジュレーション範囲
MOD_LO = 0.75
MOD_HI = 1.15

# 安全フラッシュ上限（v2.43.27+/V23 維持。色を変えても輝度寄与の上限は変えない）
SAFE_FLASH_MAX = 0.12


class RandomRotation:
    """有効エフェクトのサブセットを 4/8 拍境界でランダム入れ替え。"""

    mode = "rotation"

    def __init__(self, rng: random.Random | None = None) -> None:
        self._rng = rng or random.Random()
        self._selected: frozenset[str] = frozenset()
        self._last: frozenset[str] = frozenset()
        self._remaining = 0                 # 残り拍数（この間隔内は切替なし）
        self._next_interval = 4
        self._anchor_beat = 0               # 区間開始時の beat_index
        self._last_seen_beat = -1
        self._started_at = time.monotonic()  # LFO/ランダムウォークの時刻原点
        self._walk: dict[str, float] = {}    # 緩やかなランダムウォーク（per-key）
        self._walk_vel: dict[str, float] = {}
        self._log: list[tuple[int, frozenset[str]]] = []

    # ---------------- rotation state (slide/song safe) ----------------
    def reset(self) -> None:
        """スライド／曲が変わっても破綻しないよう初期化。次の拍で選び直す。"""
        self._selected = frozenset()
        self._last = frozenset()
        self._remaining = 0
        self._next_interval = 4
        self._anchor_beat = 0
        self._last_seen_beat = -1
        self._started_at = time.monotonic()
        self._walk.clear()
        self._walk_vel.clear()
        # ログは保持（監査用）。reset で消さない。

    # ---------------- selection ----------------
    # [v2.43.50] V38 Part5 R: at most one effect per category at a time.
    # The category of an unknown key falls back to the key itself, so
    # uncategorised candidates never block each other.
    @staticmethod
    def _category_of(key: str) -> str:
        return EFFECT_CATEGORY_BY_KEY.get(key) or key

    def _sample_capped(self, pool: list[str], k: int) -> frozenset[str]:
        by_cat: dict[str, list[str]] = {}
        for key in pool:
            by_cat.setdefault(self._category_of(key), []).append(key)
        cats = list(by_cat)
        k = max(0, min(int(k), len(cats), len(pool)))
        if k == 0:
            return frozenset()
        picked = self._rng.sample(cats, k)
        return frozenset(self._rng.choice(by_cat[c]) for c in picked)

    def _choose(self, candidates: list[str]) -> frozenset[str]:
        pool = sorted(set(candidates))
        n = len(pool)
        if n == 0:
            return frozenset()
        n_cats = len({self._category_of(p) for p in pool})
        k_max = min(ROTATION_MAX, n, n_cats)
        k_min = min(ROTATION_MIN, k_max)
        k = self._rng.randint(k_min, k_max) if k_max > k_min else k_max
        chosen = self._sample_capped(pool, k)
        # 直前とまったく同じ組み合わせは、他に候補がある限り選ばない
        if chosen == self._last and n > k:
            for _ in range(8):
                alt = self._sample_capped(pool, k)
                if alt != chosen:
                    chosen = alt
                    break
            else:
                # 1 要素入れ替えて必ず変える（カテゴリー上限は維持）
                lst = list(chosen)
                used = {self._category_of(p) for p in lst}
                replaced = lst[self._rng.randrange(len(lst))]
                outside = [p for p in pool if p not in chosen
                           and (self._category_of(p) == self._category_of(replaced)
                                or self._category_of(p) not in used)]
                if outside:
                    lst[lst.index(replaced)] = self._rng.choice(outside)
                    chosen = frozenset(lst)
        return chosen

    def update(self, beat_index: int, candidates: list[str],
               section: object = None, drop_intensity: float = 0.0) -> frozenset[str]:
        """毎フレーム呼ぶ。beat_index が区間長を越えた拍境界でのみ切替。

        [v2.43.46] V32 #3: ``section``/``drop_intensity`` are accepted for
        the DJ mode; the plain rotation ignores them.
        """
        beat_index = max(0, int(beat_index))
        # [v2.43.54] V44 M19: 入れ替えは拍境界でのみ行う。候補から全て
        # 外れた場合も即時選び直さず、区間終わり（拍境界）まで現在の
        # 選択を保つ（仕様 docstring どおり）。
        if not self._selected:
            # 初回のみ即時選択する
            return self._advance(beat_index, candidates)
        # 拍の数えは beat_index。境界を越えて残り拍を減らす
        if beat_index != self._last_seen_beat:
            advanced = max(1, beat_index - self._last_seen_beat) if self._last_seen_beat >= 0 else 1
            self._last_seen_beat = beat_index
            self._remaining -= advanced
            if self._remaining <= 0:
                return self._advance(beat_index, candidates)
        return self._selected

    def _advance(self, beat_index: int, candidates: list[str]) -> frozenset[str]:
        chosen = self._choose(candidates)
        self._last = self._selected
        self._selected = chosen
        self._anchor_beat = beat_index
        self._last_seen_beat = beat_index
        self._next_interval = self._rng.choice((4, 8))   # その都度 4 か 8
        self._remaining = self._next_interval
        self._log.append((beat_index, chosen))
        # 候補から消えた key の walk は捨てる
        for key in list(self._walk):
            if key not in candidates:
                self._walk.pop(key, None)
                self._walk_vel.pop(key, None)
        return chosen

    @property
    def selected(self) -> frozenset[str]:
        return self._selected

    @property
    def interval(self) -> int:
        return self._next_interval

    @property
    def remaining(self) -> int:
        return self._remaining

    @property
    def log(self) -> list[tuple[int, frozenset[str]]]:
        return list(self._log)

    # ---------------- modulation (change 2) ----------------
    def _advance_walk(self, key: str, dt: float) -> float:
        """緩やかなランダムウォーク（OU過程近似）。0.75〜1.15 にクランプ。"""
        pos = self._walk.get(key, 1.0)
        vel = self._walk_vel.get(key, 0.0)
        # 時定数 ~3s の緩やかな揺れ
        theta = 0.6
        noise = self._rng.gauss(0.0, 0.08)
        vel += (-theta * vel + noise) * dt
        pos += vel * dt
        pos = max(0.55, min(1.45, pos))   # 生やしすぎを抑え、最終は LFO と合成後に clamp
        self._walk[key] = pos
        self._walk_vel[key] = vel
        return pos

    def modulation(self, key: str, now_monotonic: float | None = None,
                   *, dt: float = 1.0 / 60.0, update_walk: bool = True) -> float:
        """表示中の各エフェクトの強さに掛ける係数（MOD_LO〜MOD_HI, 0 に落ちない）。"""
        now = time.monotonic() if now_monotonic is None else now_monotonic
        t = now - self._started_at
        # エフェクトごとに位相の違う LFO（数秒スケール。拍同期の点滅ではない）
        phase = (zlib.crc32(key.encode()) % 1000) / 1000.0 * math.tau
        period = 4.0 + (zlib.crc32((key + ':period').encode()) % 400) / 100.0   # 4〜8秒
        lfo = 0.5 + 0.5 * math.sin(math.tau * (t / period) + phase)   # 0..1
        walk = self._advance_walk(key, dt) if update_walk else self._walk.get(key, 1.0)
        # LFO(0.75〜1.0) × ランダムウォーク(≒1±0.2) → 合成し MOD_LO〜MOD_HI にクランプ
        lfo_factor = 0.80 + 0.20 * lfo                      # 0.80..1.00
        walk_factor = 0.90 + 0.10 * (walk - 1.0)            # ≒0.9..1.1
        value = lfo_factor * walk_factor
        return max(MOD_LO, min(MOD_HI, value))


# [v2.43.46] V32 #3: DJ mode - the pool itself follows the song section.
SECTION_POOLS = {
    "breakdown": ("smoke", "motion_echo", "glow", "energy_aura",
                  "moving_light", "audio_ring", "color_liquid"),
    "build_up": ("laser_curtain", "moving_light", "beat_zoom", "scanline",
                 "warp_tunnel", "laser_sweep", "plasma_burst"),
    "pre_drop": ("laser_curtain", "moving_light", "beat_zoom", "scanline",
                 "flare_burst", "plasma_burst"),
    "drop": ("plasma_burst", "liquid_metal", "moving_light", "beat_shock",
             "confetti", "flare_burst", "wireframe_space", "audio_ring"),
    "normal": ("glow", "outline", "line_ripple", "energy_aura", "spectrum",
               "moving_light", "liquid_metal", "particles"),
}


class DjRotation(RandomRotation):
    """[v2.43.46] V32 #3: section-aware effect pools.

    Break → smoke/echo/soft light, Buildup → lasers/scanline/zoom,
    Drop → plasma/liquid-metal/shock/confetti, Peak (drop with high
    intensity) → several at once. The pool changes at section boundaries;
    within a section the usual 4/8-beat rotation still applies.
    """

    mode = "dj"

    def __init__(self, rng: random.Random | None = None) -> None:
        super().__init__(rng)
        self._section = None
        self._drop_intensity = 0.0
        self._section_log: list[tuple[int, object, frozenset[str]]] = []

    def reset(self) -> None:
        super().reset()
        self._section = None

    @property
    def section_log(self) -> list[tuple[int, object, frozenset[str]]]:
        return list(self._section_log)

    def update(self, beat_index: int, candidates: list[str],
               section: object = None, drop_intensity: float = 0.0) -> frozenset[str]:
        name = getattr(section, "value", section)
        pool = SECTION_POOLS.get(str(name or "normal"))
        allowed = [key for key in (pool or ()) if key in candidates]
        if not allowed:
            allowed = list(candidates)
        if section is not self._section:
            self._section = section
            self._remaining = 0
            self._selected = frozenset()
        self._drop_intensity = max(0.0, min(1.0, float(drop_intensity)))
        return super().update(beat_index, allowed)

    def _choose(self, candidates: list[str]) -> frozenset[str]:
        pool = sorted(set(candidates))
        if (str(getattr(self._section, "value", self._section)) == "drop"
                and self._drop_intensity >= 0.7 and pool):
            # [v2.43.50] V38 Part5 R: the peak burst also honours the
            # one-per-category cap (count clamps to the category count).
            count = min(len(pool), max(5, min(7, len(pool))))
            return self._sample_capped(pool, count)
        return super()._choose(candidates)

    def _advance(self, beat_index: int, candidates: list[str]) -> frozenset[str]:
        chosen = super()._advance(beat_index, candidates)
        self._section_log.append((beat_index, self._section, chosen))
        return chosen
