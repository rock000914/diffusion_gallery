from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .contracts import EFFECT_SPEC_BY_KEY, EFFECT_SPECS, EffectSpec


@dataclass(frozen=True, slots=True)
class EffectSetting:
    enabled: bool
    strength: int


def _strength_key(spec: EffectSpec) -> str:
    return f"{spec.config_key}_strength"


def get_effect_setting(config: Mapping[str, object], key: str) -> EffectSetting:
    spec = EFFECT_SPEC_BY_KEY[key]
    if spec.config_key in config:
        enabled = bool(config[spec.config_key])
    else:
        legacy = next((config[name] for name in spec.legacy_config_keys if name in config), None)
        enabled = spec.default_enabled if legacy is None else bool(legacy)
    strength_key = _strength_key(spec)
    raw_strength = config.get(strength_key)
    if raw_strength is None:
        raw_strength = next(
            (config[f"{name}_strength"] for name in spec.legacy_config_keys
             if f"{name}_strength" in config),
            spec.default_strength,
        )
    try:
        strength = int(raw_strength)
    except (TypeError, ValueError):
        strength = spec.default_strength
    return EffectSetting(enabled, max(0, min(200, strength)))


def set_effect_setting(config: dict[str, object], key: str, enabled: bool | None = None,
                       strength: int | None = None) -> EffectSetting:
    spec = EFFECT_SPEC_BY_KEY[key]
    current = get_effect_setting(config, key)
    resolved = EffectSetting(
        current.enabled if enabled is None else bool(enabled),
        current.strength if strength is None else max(0, min(200, int(strength))),
    )
    config[spec.config_key] = resolved.enabled
    config[_strength_key(spec)] = resolved.strength
    return resolved


def normalize_effect_config(config: Mapping[str, object]) -> dict[str, object]:
    clean = dict(config)
    for spec in EFFECT_SPECS:
        set_effect_setting(clean, spec.key)
    raw_master = clean.get("ss_reactive_intensity", 100)
    try:
        master = int(raw_master)
    except (TypeError, ValueError):
        master = 100
    clean["ss_reactive_intensity"] = max(0, min(200, master))
    return clean


def effect_context_values(config: Mapping[str, object]) -> tuple[dict[str, bool], dict[str, float]]:
    enabled: dict[str, bool] = {}
    strengths: dict[str, float] = {}
    for spec in EFFECT_SPECS:
        setting = get_effect_setting(config, spec.key)
        enabled[spec.key] = setting.enabled
        strengths[spec.key] = float(setting.strength)
    return enabled, strengths
