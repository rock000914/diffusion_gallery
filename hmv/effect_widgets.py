from __future__ import annotations

from typing import Mapping

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    Property,
    Signal,
)
from PySide6.QtGui import QColor, QFontMetrics, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSlider,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from hmv.contracts import EFFECT_CATEGORIES, EFFECT_SPECS, EffectSpec, effect_category


_SPEC_BY_KEY = {spec.key: spec for spec in EFFECT_SPECS}


class AnimatedToggle(QCheckBox):
    """A real QCheckBox with a custom animated binary indicator.

    Checked-state storage deliberately remains the caller's responsibility;
    normal ``toggled``/``clicked`` signals and keyboard behavior are retained.
    """

    ANIMATION_MS = 180

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._position = 1.0 if self.isChecked() else 0.0
        self._hovered = False
        self._animation = QPropertyAnimation(self, b"position", self)
        self._animation.setDuration(self.ANIMATION_MS)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate_to)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setMinimumHeight(28)
        self.setAccessibleName(text or "Animated effect toggle")
        self.setAccessibleDescription(
            "Toggles this effect. Focus and press Space to operate it."
        )
        self.setStyleSheet(
            "AnimatedToggle { background: transparent; color: #d8f8ff;"
            " font-size: 10pt; }"
            "AnimatedToggle:disabled { color: #60758a; }"
        )

    def _get_position(self) -> float:
        return self._position

    def _set_position(self, value: float) -> None:
        self._position = float(value)
        self.update()

    position = Property(float, _get_position, _set_position)

    def setChecked(self, checked: bool) -> None:
        super().setChecked(checked)
        # Also handles callers that temporarily block the toggled signal.
        self._animate_to(bool(checked))

    def setText(self, text: str) -> None:
        previous = self.text()
        super().setText(text)
        if not self.accessibleName() or self.accessibleName() == previous:
            self.setAccessibleName(text or "Animated effect toggle")
        self.updateGeometry()

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def _animate_to(self, checked: bool) -> None:
        target = 1.0 if checked else 0.0
        if (self._animation.state() == QPropertyAnimation.State.Running
                and self._animation.endValue() == target):
            return
        if not self.isVisible() or abs(self._position - target) < 0.001:
            self._animation.stop()
            self._position = target
            self.update()
            return
        self._animation.stop()
        self._animation.setStartValue(self._position)
        self._animation.setEndValue(target)
        self._animation.start()

    def enterEvent(self, event: QEvent) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def sizeHint(self):
        width = self.fontMetrics().horizontalAdvance(self.text()) + 62
        return super().sizeHint().expandedTo(QSize(width, 28))

    def minimumSizeHint(self):
        return QSize(62, 28)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        enabled = self.isEnabled()
        track = QRectF(1.5, (self.height() - 20.0) * 0.5, 38.0, 20.0)
        radius = track.height() * 0.5

        if self.isChecked() and enabled:
            gradient = QLinearGradient(track.topLeft(), track.bottomRight())
            gradient.setColorAt(0.0, QColor("#32d9ff"))
            gradient.setColorAt(1.0, QColor("#dd63ff"))
            painter.setBrush(gradient)
            border = QColor("#8ef2ff") if self._hovered else QColor("#4bbbd5")
        else:
            painter.setBrush(QColor("#101b2a") if enabled else QColor("#131c26"))
            border = QColor("#4c6982") if self._hovered else QColor("#30465d")
        pen = QPen(border, 1.0)
        painter.setPen(pen)
        painter.drawRoundedRect(track, radius, radius)

        if self.isChecked() and enabled:
            glow = QColor(70, 220, 255, 38)
            painter.setPen(QPen(glow, 5.0))
            painter.drawRoundedRect(track, radius, radius)

        knob_x = track.left() + 10.5 + self._position * 17.0
        knob_y = track.center().y()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#e9fcff") if enabled else QColor("#718294"))
        painter.drawEllipse(QRectF(knob_x - 7.0, knob_y - 7.0, 14.0, 14.0))
        painter.setBrush(QColor(255, 255, 255, 80))
        painter.drawEllipse(QRectF(knob_x - 4.0, knob_y - 5.0, 5.0, 4.0))

        text_rect = QRectF(track.right() + 10.0, 0.0,
                           max(0.0, self.width() - track.right() - 13.0), self.height())
        color = self.palette().text().color()
        if not enabled:
            color = QColor("#60758a")
        painter.setPen(color)
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight,
                                             int(text_rect.width()))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         text)
        if self.hasFocus():
            focus_pen = QPen(QColor("#55e6ff"), 1.0, Qt.PenStyle.DashLine)
            painter.setPen(focus_pen)
            painter.drawRoundedRect(self.rect().adjusted(1.0, 2.0, -1.0, -2.0), 5.0, 5.0)
        painter.end()


class EffectControl(QWidget):
    """One effect row with an animated enable toggle and a 0--200 strength slider."""

    config_changed = Signal(dict)
    strength_changed = Signal(int)
    state_changed = Signal(dict)

    def __init__(
        self,
        spec: EffectSpec | str,
        parent: QWidget | None = None,
        *,
        enabled: bool | None = None,
        strength: int | None = None,
    ) -> None:
        super().__init__(parent)
        if isinstance(spec, str):
            try:
                spec = _SPEC_BY_KEY[spec]
            except KeyError as exc:
                raise ValueError(f"unknown effect key: {spec}") from exc
        if not isinstance(spec, EffectSpec):
            raise TypeError("spec must be an EffectSpec or effect key")
        self.spec = spec
        self.toggle = AnimatedToggle(spec.label)
        self.toggle.setChecked(spec.default_enabled if enabled is None else bool(enabled))
        self.strength_slider = QSlider(Qt.Orientation.Horizontal)
        self.strength_slider.setRange(0, 200)
        self.strength_slider.setSingleStep(5)
        self.strength_slider.setPageStep(10)
        self.strength_slider.setValue(
            spec.default_strength if strength is None else max(0, min(200, int(strength))))
        self.strength_slider.setMinimumWidth(125)
        self.strength_slider.setSizePolicy(QSizePolicy.Policy.Expanding,
                                           QSizePolicy.Policy.Preferred)
        self.strength_slider.setAccessibleName(f"{spec.label} strength")
        self.strength_slider.setAccessibleDescription(
            "Effect strength from 0 to 200 percent. Use arrow keys to adjust."
        )
        self.strength_slider.setToolTip("0–200%")
        self.value_label = QLabel(f"{self.strength_slider.value()}%")
        self.value_label.setMinimumWidth(44)
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.value_label.setAccessibleName(f"{spec.label} strength value")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(6)
        self._control_layout = layout
        self._compact = False
        toggle_row = QHBoxLayout()
        toggle_row.setContentsMargins(0, 0, 0, 0)
        toggle_row.setSpacing(10)
        toggle_row.addWidget(self.toggle, 1)
        toggle_row.addWidget(self.value_label)
        layout.addLayout(toggle_row)
        slider_row = QHBoxLayout()
        slider_row.setContentsMargins(0, 0, 0, 0)
        slider_row.addWidget(self.strength_slider, 1)
        layout.addLayout(slider_row)
        self.setAccessibleName(f"{spec.label} effect control")
        self.setStyleSheet(
            "EffectControl { background: qlineargradient(x1:0, y1:0, x2:1, y2:0,"
            " stop:0 #101b2b, stop:1 #151326);"
            " border: 1px solid #29445d; border-radius: 7px; }"
            "EffectControl:hover { border-color: #3f8ca5; }"
            "EffectControl QLabel { color: #9feeff; font-size: 9pt; }"
            "EffectControl QSlider::groove:horizontal { height: 5px; margin: 0 3px;"
            " background: #24364c; border-radius: 2px; }"
            "EffectControl QSlider::sub-page:horizontal { background: qlineargradient("
            "x1:0, y1:0, x2:1, y2:0, stop:0 #32d9ff, stop:1 #dd63ff);"
            " border-radius: 2px; }"
            "EffectControl QSlider::add-page:horizontal { background: #24364c;"
            " border-radius: 2px; }"
            "EffectControl QSlider::handle:horizontal { width: 13px; margin: -5px 0;"
            " border-radius: 6px; background: #e6fbff; border: 1px solid #55dff7; }"
            "EffectControl QSlider::handle:horizontal:hover { background: #ffffff;"
            " border-color: #dd63ff; }"
            "EffectControl QSlider:disabled { opacity: 0.45; }"
        )
        self.toggle.toggled.connect(self._on_toggle)
        self.strength_slider.valueChanged.connect(self._on_strength)
        self.value_label.setText(f"{self.strength_slider.value()}%")

    @property
    def config(self) -> dict[str, bool]:
        return {self.spec.config_key: self.toggle.isChecked()}

    @property
    def strength(self) -> int:
        return self.strength_slider.value()

    @strength.setter
    def strength(self, value: int) -> None:
        self.strength_slider.setValue(max(0, min(200, int(value))))

    def set_compact(self, compact: bool) -> None:
        self._compact = bool(compact)
        margins = (5, 2, 5, 2) if self._compact else (10, 6, 10, 6)
        self._control_layout.setContentsMargins(*margins)
        self._control_layout.setSpacing(2 if self._compact else 6)
        self.toggle.setMinimumHeight(24 if self._compact else 28)
        self.strength_slider.setMinimumWidth(90 if self._compact else 125)
        self.value_label.setMinimumWidth(40 if self._compact else 44)
        self.updateGeometry()

    def set_enabled(self, enabled: bool, *, emit: bool = True) -> None:
        self.toggle.blockSignals(not emit)
        self.toggle.setChecked(bool(enabled))
        self.toggle.blockSignals(False)
        if not emit:
            self.toggle._animate_to(bool(enabled))

    def effect_state(self) -> dict[str, bool | int]:
        return {"enabled": self.toggle.isChecked(), "strength": self.strength}

    def context_mappings(self) -> tuple[dict[str, bool], dict[str, int]]:
        return ({self.spec.key: self.toggle.isChecked()}, {self.spec.key: self.strength})

    def set_config(self, config: Mapping[str, bool]) -> None:
        if self.spec.config_key not in config:
            return
        checked = bool(config[self.spec.config_key])
        self.toggle.blockSignals(True)
        self.toggle.setChecked(checked)
        self.toggle.blockSignals(False)
        self.toggle._animate_to(checked)

    def _on_toggle(self, _checked: bool) -> None:
        self.config_changed.emit(self.config)
        self.state_changed.emit(self.effect_state())

    def _on_strength(self, value: int) -> None:
        self.value_label.setText(f"{value}%")
        self.strength_changed.emit(value)
        self.state_changed.emit(self.effect_state())


class EffectGrid(QWidget):
    """縦長を抑えた2列の効果一覧。個別操作は EffectControl のまま利用する。

    [v2.43.50] V38 Part5 S: controls are grouped under category
    headings (the shared contracts.EFFECT_CATEGORIES definition), in
    category order regardless of insertion order.
    """

    def __init__(self, parent: QWidget | None = None, *, columns: int = 2) -> None:
        super().__init__(parent)
        self._columns = max(1, int(columns))
        self._controls: dict[str, EffectControl] = {}
        self._headings: dict[str, QLabel] = {}
        self._layout = QGridLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setHorizontalSpacing(6)
        self._layout.setVerticalSpacing(3)
        for column in range(self._columns):
            self._layout.setColumnStretch(column, 1)

    @property
    def controls(self) -> Mapping[str, EffectControl]:
        return self._controls

    @property
    def headings(self) -> Mapping[str, QLabel]:
        """Category label -> heading widget (only categories present)."""
        return self._headings

    def add_control(self, control: EffectControl) -> None:
        control.set_compact(True)
        self._controls[control.spec.key] = control
        self._rebuild_layout()

    def _heading_for(self, category: str) -> QLabel:
        label = self._headings.get(category)
        if label is None:
            label = QLabel(category, self)
            label.setStyleSheet(
                "color:#7ddcff; font-size:9pt; font-weight:bold;"
                " padding: 4px 2px 1px 2px;")
            self._headings[category] = label
        return label

    def _rebuild_layout(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(self)
        by_category: dict[str, list[EffectControl]] = {}
        for control in self._controls.values():
            by_category.setdefault(effect_category(control.spec.key),
                                   []).append(control)
        ordered = [label for label, _keys in EFFECT_CATEGORIES
                   if label in by_category]
        ordered += [c for c in by_category if c not in ordered]
        row = 0
        for category in ordered:
            if category:
                self._layout.addWidget(self._heading_for(category),
                                       row, 0, 1, self._columns)
                row += 1
            for index, control in enumerate(by_category[category]):
                self._layout.addWidget(
                    control, row + index // self._columns,
                    index % self._columns)
            row += (len(by_category[category]) + self._columns - 1) // self._columns
        # drop headings for categories that are no longer present
        for category in list(self._headings):
            if category not in by_category:
                self._headings.pop(category).deleteLater()

    def set_all_enabled(self, enabled: bool, *, emit: bool = False) -> None:
        for control in self._controls.values():
            control.set_enabled(enabled, emit=emit)


__all__ = ["AnimatedToggle", "EffectControl", "EffectGrid"]
