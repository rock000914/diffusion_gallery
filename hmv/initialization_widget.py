from __future__ import annotations

from PySide6.QtWidgets import QLabel, QProgressBar, QVBoxLayout, QWidget

from .contracts import ProgressUpdate


class InitializationWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("hmvInitialization")
        self._stage_label = QLabel(self)
        self._stage_label.setObjectName("hmvInitializationStage")
        self._detail_label = QLabel(self)
        self._detail_label.setObjectName("hmvInitializationDetail")
        self._detail_label.setWordWrap(True)
        self._progress = QProgressBar(self)
        self._progress.setObjectName("hmvInitializationProgress")
        self._progress.setRange(0, 100)
        self._progress.setTextVisible(True)
        self._error_label = QLabel(self)
        self._error_label.setObjectName("hmvInitializationError")
        self._error_label.setWordWrap(True)
        self._error_label.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(8)
        layout.addWidget(self._stage_label)
        layout.addWidget(self._progress)
        layout.addWidget(self._detail_label)
        layout.addWidget(self._error_label)
        self.setStyleSheet(
            "QWidget#hmvInitialization { background: rgba(10, 12, 20, 238);"
            " border: 1px solid #28435f; border-radius: 10px; }"
            "QLabel#hmvInitializationStage { color: #e8f7ff; font-size: 15px; font-weight: 600; }"
            "QLabel#hmvInitializationDetail { color: #9fb6c9; font-size: 12px; }"
            "QLabel#hmvInitializationError { color: #ff8fa3; font-size: 12px; }"
            "QProgressBar#hmvInitializationProgress { min-height: 8px; max-height: 8px;"
            " border: none; border-radius: 4px; background: #17202d; }"
            "QProgressBar#hmvInitializationProgress::chunk { border-radius: 4px;"
            " background: qlineargradient(x1:0, y1:0, x2:1, y2:0,"
            " stop:0 #e21d68, stop:0.5 #9b35d4, stop:1 #26c6da); }"
        )

    def show_progress(self, update: ProgressUpdate, overall_fraction: float) -> None:
        self._error_label.hide()
        self._stage_label.setText(update.stage)
        percent = round(max(0.0, min(1.0, overall_fraction)) * 100)
        self._progress.setValue(percent)
        if update.message:
            detail = update.message
        elif update.total > 0:
            detail = f"{update.completed:g} / {update.total:g}"
        else:
            detail = ""
        self._detail_label.setText(detail)
        self._progress.setFormat(f"{percent}%")

    def show_error(self, stage: str, message: str) -> None:
        self._stage_label.setText(stage)
        self._error_label.setText(message)
        self._error_label.show()
        self._detail_label.setText("")

    def reset(self) -> None:
        self._stage_label.setText("")
        self._detail_label.setText("")
        self._error_label.hide()
        self._progress.setValue(0)
        self._progress.setFormat("0%")
