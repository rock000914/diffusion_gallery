from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .contracts import InitStageSpec, ProgressUpdate


class HmvInitializationError(RuntimeError):
    def __init__(self, stage: str, message: str, cause: BaseException | None = None) -> None:
        super().__init__(f"{stage}: {message}")
        self.stage = stage
        self.message = message
        self.cause = cause


@dataclass(frozen=True, slots=True)
class StageState:
    spec: InitStageSpec
    completed: float = 0.0
    total: float = 0.0
    status: str = "pending"
    message: str = ""
    error: str = ""

    @property
    def fraction(self) -> float:
        if self.total <= 0.0:
            return 1.0 if self.status == "completed" else 0.0
        return max(0.0, min(1.0, self.completed / self.total))


DEFAULT_INIT_STAGES: tuple[InitStageSpec, ...] = (
    InitStageSpec("audio", "音声の準備", 1.0),
    InitStageSpec("analysis", "音声解析", 3.0),
    InitStageSpec("effects", "演出の準備", 2.0),
    InitStageSpec("metadata", "画像メタデータ", 2.0),
    InitStageSpec("current_image", "現在画像の読込", 2.0),
    InitStageSpec("prefetch", "次画像の先読み", 1.0),
    InitStageSpec("playback", "再生開始", 1.0),
)


class InitializationProgress:
    def __init__(self, stages: Iterable[InitStageSpec] = DEFAULT_INIT_STAGES) -> None:
        self._stages = {stage.key: StageState(stage) for stage in stages}
        if not self._stages:
            raise ValueError("at least one initialization stage is required")
        self._active: str | None = None

    @property
    def active_stage(self) -> str | None:
        return self._active

    @property
    def complete(self) -> bool:
        return all(state.status == "completed" for state in self._stages.values())

    @property
    def fraction(self) -> float:
        total_weight = sum(state.spec.weight for state in self._stages.values())
        if total_weight <= 0.0:
            return 1.0 if self.complete else 0.0
        completed_weight = sum(state.spec.weight * state.fraction for state in self._stages.values())
        return max(0.0, min(1.0, completed_weight / total_weight))

    def state(self, stage: str) -> StageState:
        return self._stages[stage]

    def begin(self, stage: str, total: float, message: str = "") -> ProgressUpdate:
        current = self._stages[stage]
        if current.status == "completed":
            raise HmvInitializationError(stage, "completed stage cannot be restarted")
        self._active = stage
        self._stages[stage] = StageState(
            current.spec, total=max(0.0, float(total)), status="running", message=message)
        return self.update(stage, 0.0, total, message)

    def update(self, stage: str, completed: float, total: float | None = None,
               message: str = "") -> ProgressUpdate:
        current = self._stages[stage]
        if current.status not in {"running", "pending"}:
            raise HmvInitializationError(stage, f"cannot update {current.status} stage")
        resolved_total = current.total if total is None else max(0.0, float(total))
        resolved_completed = max(0.0, float(completed))
        if resolved_total > 0.0:
            resolved_completed = min(resolved_completed, resolved_total)
        self._active = stage
        self._stages[stage] = StageState(
            current.spec,
            completed=resolved_completed,
            total=resolved_total,
            status="running",
            message=message or current.message,
            error=current.error,
        )
        return ProgressUpdate(stage, resolved_completed, resolved_total, message or current.message)

    def complete_stage(self, stage: str, message: str = "") -> ProgressUpdate:
        current = self._stages[stage]
        if current.status == "failed":
            raise HmvInitializationError(stage, current.error or "failed stage cannot complete")
        self._stages[stage] = StageState(
            current.spec,
            completed=current.total,
            total=current.total,
            status="completed",
            message=message or current.message,
        )
        if self._active == stage:
            self._active = None
        return ProgressUpdate(stage, current.total, current.total, message or current.message)

    def fail(self, stage: str, message: str, cause: BaseException | None = None) -> None:
        current = self._stages[stage]
        self._stages[stage] = StageState(
            current.spec,
            completed=current.completed,
            total=current.total,
            status="failed",
            message=message,
            error=message,
        )
        self._active = None
        error = HmvInitializationError(stage, message, cause)
        if cause is not None:
            raise error from cause
        raise error

    def updates(self) -> tuple[ProgressUpdate, ...]:
        return tuple(
            ProgressUpdate(state.spec.key, state.completed, state.total, state.message)
            for state in self._stages.values()
        )
