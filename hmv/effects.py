from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Iterable

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
)
from shiboken6 import delete as delete_item

from hmv.contracts import (
    EFFECT_SPECS,
    AudioSnapshot,
    EffectContext,
    HmvSection,
    MusicEvent,
    MusicEventKind,
)


_SPEC_BY_KEY = {spec.key: spec for spec in EFFECT_SPECS}
_IMPLEMENTED_KEYS = frozenset({
    "kick_pulse", "outline", "glow", "beat_zoom", "line_ripple",
    "distortion_ripple", "particles", "flash", "color_rotation",
    "bass_shockwave", "rgb_glitch", "spectrum", "particle_burst",
    "laser_sweep", "warp_tunnel",
})
_P1_KEYS = (
    "bass_shockwave", "rgb_glitch", "spectrum", "particle_burst",
    "laser_sweep", "warp_tunnel",
)
_NEON_STOPS = (
    (72, 225, 255),
    (125, 115, 255),
    (255, 82, 214),
    (112, 255, 218),
)
_MAX_RENDER_EDGE = 896
_MAX_FLASH_OPACITY = 0.12
_MIN_FLASH_INTERVAL_S = 0.50
_MAX_IMAGE_SCALE = 1.05
_MAX_PARTICLES = 64


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def _neon_color(position: float) -> QColor:
    position = (position % 1.0) * (len(_NEON_STOPS) - 1)
    index = min(len(_NEON_STOPS) - 2, int(position))
    blend = position - index
    first, second = _NEON_STOPS[index], _NEON_STOPS[index + 1]
    return QColor(*(round(a + (b - a) * blend) for a, b in zip(first, second)))


def _tinted_pixmap(source: QPixmap, color: QColor) -> QPixmap:
    result = QPixmap(source.size())
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.drawPixmap(0, 0, source)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(result.rect(), color)
    painter.end()
    return result


def _blur_alpha(mask: QImage, radius: int) -> QImage:
    """Small separable box blur; keeps the neon core itself at one pixel."""
    width, height = mask.width(), mask.height()
    stride = mask.bytesPerLine()
    source = mask.bits()
    horizontal = bytearray(stride * height)
    for y in range(height):
        row = y * stride
        total = sum(source[row + x] for x in range(min(radius + 1, width)))
        for x in range(width):
            if x > radius:
                total -= source[row + x - radius - 1]
            if x > 0 and x + radius < width:
                total += source[row + x + radius]
            horizontal[row + x] = total // (2 * radius + 1)

    vertical = bytearray(stride * height)
    for x in range(width):
        total = sum(horizontal[y * stride + x]
                    for y in range(min(radius + 1, height)))
        for y in range(height):
            if y > radius:
                total -= horizontal[(y - radius - 1) * stride + x]
            if y > 0 and y + radius < height:
                total += horizontal[(y + radius) * stride + x]
            vertical[y * stride + x] = total // (2 * radius + 1)
    return QImage(vertical, width, height, stride, QImage.Format.Format_Alpha8).copy()


def _tint_mask(mask: QImage, phase: float, opacity: float) -> QPixmap:
    width, height = mask.width(), mask.height()
    source = mask.bits()
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.transparent)
    target = image.bits()
    stride = image.bytesPerLine()
    for y in range(height):
        source_row = y * mask.bytesPerLine()
        target_row = y * stride
        for x in range(width):
            alpha = source[source_row + x]
            if not alpha:
                continue
            color = _neon_color(phase + x / max(1, width) * 0.72
                                + y / max(1, height) * 0.28)
            offset = target_row + x * 4
            target[offset] = color.red()
            target[offset + 1] = color.green()
            target[offset + 2] = color.blue()
            target[offset + 3] = round(alpha * opacity)
    return QPixmap.fromImage(image)


@dataclass(slots=True)
class _Ripple:
    item: QGraphicsEllipseItem
    age: float
    life: float
    strength: float
    shockwave: bool = False


@dataclass(slots=True)
class _Distortion:
    age: float
    life: float
    strength: float


@dataclass(slots=True)
class _Particle:
    item: QGraphicsEllipseItem
    kind: str
    age: float
    life: float
    x: float
    y: float
    vx: float
    vy: float
    gravity: float
    strength: float


class _DistortionItem(QGraphicsPixmapItem):
    """Image-space radial displacement, deliberately separate from line rings."""

    def __init__(self) -> None:
        super().__init__()
        self.waves: tuple[_Distortion, ...] = ()
        self.max_shift = 0.0
        self.setTransformationMode(Qt.TransformationMode.SmoothTransformation)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        source = self.pixmap()
        if source.isNull() or not self.waves or self.max_shift <= 0.0:
            return
        width, height = source.width(), source.height()
        bands = max(32, min(72, height // 8))
        band_height = height / bands
        aspect = width / max(1.0, float(height))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        for index in range(bands):
            y = index * band_height
            normalized_y = (y + band_height * 0.5) / height
            distance = math.hypot(aspect * 0.5, normalized_y - 0.5)
            shift = 0.0
            for wave in self.waves:
                progress = _clamp(wave.age / wave.life)
                radius = 0.08 + progress * 0.84
                influence = math.exp(-((distance - radius) / 0.075) ** 2)
                shift += (math.sin(normalized_y * math.tau * 2.0
                                   + wave.age * 9.0)
                          * influence * wave.strength * (1.0 - progress))
            dx = _clamp(shift, -1.0, 1.0) * self.max_shift
            painter.drawPixmap(
                QRectF(dx, y, width, band_height + 0.6), source,
                QRectF(0, y, width, band_height),
            )


class _GlitchItem(QGraphicsPixmapItem):
    def __init__(self) -> None:
        super().__init__()
        self.red_channel = QPixmap()
        self.cyan_channel = QPixmap()
        self.amount = 0.0
        self.phase = 0.0
        self.max_shift = 0.0
        self.setTransformationMode(Qt.TransformationMode.SmoothTransformation)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        source = self.pixmap()
        if source.isNull() or self.amount <= 0.001:
            return
        width, height = source.width(), source.height()
        bands = 15
        band_height = height / bands
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        for index in range(bands):
            y = index * band_height
            wave = math.sin(index * 12.9898 + self.phase * 8.0)
            shift = self.max_shift * wave * (0.3 + self.amount * 0.7)
            painter.drawPixmap(
                QRectF(shift, y, width, band_height + 0.6), source,
                QRectF(0, y, width, band_height),
            )
            if wave > 0.42 and not self.red_channel.isNull():
                painter.save()
                painter.setOpacity(0.24 * self.amount)
                channel_shift = self.max_shift * 0.42
                painter.drawPixmap(
                    QRectF(shift - channel_shift, y, width, band_height + 0.6),
                    self.red_channel, QRectF(0, y, width, band_height),
                )
                painter.drawPixmap(
                    QRectF(shift + channel_shift, y, width, band_height + 0.6),
                    self.cyan_channel, QRectF(0, y, width, band_height),
                )
                painter.restore()


class _SpectrumItem(QGraphicsItem):
    def __init__(self) -> None:
        super().__init__()
        self._size = QSize(1, 1)
        self.levels: tuple[float, ...] = (0.0,) * 24

    def set_size(self, size: QSize) -> None:
        if size != self._size:
            self._size = size
            self.prepareGeometryChange()

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self._size.width(), self._size.height())

    def paint(self, painter: QPainter, option, widget=None) -> None:
        width, height = self._size.width(), self._size.height()
        if width <= 0 or height <= 0:
            return
        painter.save()
        painter.setClipRect(self.boundingRect())
        gap = max(1.0, width / 260.0)
        bar_width = max(1.0, (width * 0.90 - gap * 23) / 24)
        baseline = height * 0.93
        max_height = height * 0.20
        start = width * 0.05
        for index, level in enumerate(self.levels):
            bar_height = max(1.0, max_height * _clamp(level))
            x = start + index * (bar_width + gap)
            color = _neon_color(index / 23.0)
            color.setAlpha(185)
            painter.fillRect(QRectF(x, baseline - bar_height, bar_width, bar_height),
                             color)
            painter.fillRect(QRectF(x, baseline - bar_height - 2.0,
                                    bar_width, 1.0), QColor(225, 252, 255, 220))
        painter.restore()


class _LaserItem(QGraphicsItem):
    def __init__(self) -> None:
        super().__init__()
        self._size = QSize(1, 1)
        self.phase = 0.0

    def set_size(self, size: QSize) -> None:
        if size != self._size:
            self._size = size
            self.prepareGeometryChange()

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self._size.width(), self._size.height())

    def paint(self, painter: QPainter, option, widget=None) -> None:
        width, height = self._size.width(), self._size.height()
        if width <= 0 or height <= 0:
            return
        x = width * (0.07 + 0.86 * self.phase)
        slant = width * (-0.10 + 0.20 * self.phase)
        painter.save()
        painter.setClipRect(self.boundingRect())
        color = _neon_color(self.phase * 0.8)
        glow = QPen(color, 9.0)
        glow.setColor(QColor(color.red(), color.green(), color.blue(), 32))
        painter.setPen(glow)
        painter.drawLine(QPointF(x, 0), QPointF(x + slant, height))
        core = QPen(QColor(205, 252, 255, 225), 1.4)
        core.setCosmetic(True)
        painter.setPen(core)
        painter.drawLine(QPointF(x, 0), QPointF(x + slant, height))
        painter.restore()


class _TunnelItem(QGraphicsItem):
    def __init__(self) -> None:
        super().__init__()
        self._size = QSize(1, 1)
        self.phase = 0.0
        self.strength = 0.0

    def set_size(self, size: QSize) -> None:
        if size != self._size:
            self._size = size
            self.prepareGeometryChange()

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self._size.width(), self._size.height())

    def paint(self, painter: QPainter, option, widget=None) -> None:
        width, height = self._size.width(), self._size.height()
        if width <= 0 or height <= 0 or self.strength <= 0.001:
            return
        center = QPointF(width * 0.5, height * 0.5)
        painter.save()
        painter.setClipRect(self.boundingRect())
        painter.translate(center)
        for index in range(16):
            progress = (index / 16.0 + self.phase) % 1.0
            scale = 0.07 + 1.18 * progress * progress
            rect = QRectF(-width * scale * 0.5, -height * scale * 0.5,
                          width * scale, height * scale)
            color = _neon_color(progress * 0.7 + index * 0.03)
            color.setAlpha(round(190 * (1.0 - progress) * self.strength))
            pen = QPen(color, 1.15)
            pen.setCosmetic(True)
            painter.setPen(pen)
            angle = math.sin(progress * math.pi) * 5.0 * self.strength
            painter.save()
            painter.rotate(angle)
            painter.drawRect(rect)
            painter.restore()
        painter.restore()


class HmvEffectLayer:
    """Own and animate a small set of Qt items in an existing graphics scene.

    The presentation rectangle is the available area, not a crop. The source is
    fitted with its original aspect ratio and all image-space effects share that
    transform. ``update`` applies configuration synchronously, including dt=0.
    """

    def __init__(self, scene: QGraphicsScene) -> None:
        if not isinstance(scene, QGraphicsScene):
            raise TypeError("scene must be a QGraphicsScene")
        self._scene = scene
        self._source = QPixmap()
        self._display = QPixmap()
        self._presentation = QRectF()
        self._fitted = QRectF()
        self._image_scale = 1.0
        self._view_scale = 1.0
        self._context = EffectContext(snapshot=AudioSnapshot())
        self._disposed = False
        self._items: list[QGraphicsItem] = []
        self._elapsed = 0.0
        self._rng = random.Random(0x484D56)
        self._kick_env = 0.0
        self._beat_env = 0.0
        self._bar_env = 0.0
        self._laser_pulse = 0.0
        self._glitch_burst = 0.0
        self._glitch_level = 0.0
        self._glitch_phase = 0.0
        self._flash_env = 0.0
        self._last_flash_time = -1.0
        self._tunnel_phase = 0.0
        self._laser_phase = 0.12
        self._palette_index = 0
        self._last_beat_index = -1
        self._last_bar_index = -1
        self._last_section = HmvSection.NORMAL
        self._previous_onset = 0.0
        self._previous_low = 0.0
        self._last_fallback_kick = -1.0
        self._line_ripples: list[_Ripple] = []
        self._line_pool: list[QGraphicsEllipseItem] = []
        self._shockwaves: list[_Ripple] = []
        self._shock_pool: list[QGraphicsEllipseItem] = []
        self._distortions: list[_Distortion] = []
        self._particles: list[_Particle] = []
        self._particle_pool: list[QGraphicsEllipseItem] = []
        self._spectrum_levels = [0.0] * 24
        self._spectrum_was_active = False
        self._outline_pixmaps: tuple[QPixmap, ...] = ()
        self._glow_pixmaps: tuple[QPixmap, ...] = ()
        self._readability_guard = 1.0
        self._create_items()

    def _track(self, item: QGraphicsItem, name: str, z: float) -> QGraphicsItem:
        item.setData(0, name)
        item.setZValue(z)
        item.hide()
        self._scene.addItem(item)
        self._items.append(item)
        return item

    def _create_items(self) -> None:
        self._source_item = self._track(
            QGraphicsPixmapItem(), "hmv.source", 0.0)
        self._source_item.setTransformationMode(
            Qt.TransformationMode.SmoothTransformation)
        self._distortion_item = self._track(
            _DistortionItem(), "hmv.distortion_ripple", 1.0)
        self._glitch_item = self._track(_GlitchItem(), "hmv.rgb_glitch", 2.0)
        self._tint_item = self._track(
            QGraphicsRectItem(), "hmv.color_rotation", 3.0)
        self._tint_item.setPen(Qt.PenStyle.NoPen)
        self._spectrum_item = self._track(_SpectrumItem(), "hmv.spectrum", 4.0)
        self._tunnel_item = self._track(_TunnelItem(), "hmv.warp_tunnel", 5.0)
        self._laser_item = self._track(_LaserItem(), "hmv.laser_sweep", 6.0)
        self._outline_item = self._track(
            QGraphicsPixmapItem(), "hmv.outline", 9.0)
        self._outline_item.setTransformationMode(
            Qt.TransformationMode.SmoothTransformation)
        self._glow_item = self._track(
            QGraphicsPixmapItem(), "hmv.glow", 10.0)
        self._glow_item.setTransformationMode(
            Qt.TransformationMode.SmoothTransformation)
        self._flash_item = self._track(
            QGraphicsRectItem(), "hmv.flash", 12.0)
        self._flash_item.setPen(Qt.PenStyle.NoPen)
        self._flash_item.setBrush(QColor(214, 246, 255))

    def set_source_pixmap(self, pixmap: QPixmap | None) -> None:
        if self._disposed:
            return
        self.reset()
        self._source = QPixmap(pixmap) if pixmap is not None and not pixmap.isNull() else QPixmap()
        self._rebuild_source()

    def set_presentation_rect(self, rect: QRectF | QRect) -> None:
        if self._disposed:
            return
        value = QRectF(rect)
        self._presentation = value.normalized()
        self._recycle_transients()
        self._rebuild_source()

    def view_scale(self, scale: float | None = None) -> float:
        """Record QGraphicsView scale; omit the argument to query it."""
        if scale is not None and not self._disposed:
            self._view_scale = max(0.01, float(scale))
        return self._view_scale

    def update(
        self,
        context: EffectContext,
        events: Iterable[MusicEvent] = (),
        dt_ms: float = 16.0,
    ) -> None:
        if self._disposed:
            return
        self._context = context
        dt = max(0.0, float(dt_ms)) / 1000.0
        self._elapsed += dt
        event_list = tuple(events or ())
        active = {
            key: bool(context.effect_enabled(key)
                      and key in _IMPLEMENTED_KEYS
                      and context.scaled_strength(key) > 0.0)
            for key in _IMPLEMENTED_KEYS
        }
        visual_count = sum(active.values())
        drop = context.snapshot.drop_intensity
        guard = 1.0 / (1.0 + 0.10 * max(0, visual_count - 4))
        if visual_count >= 8:
            guard *= 1.0 - 0.18 * drop
        self._readability_guard = _clamp(guard, 0.42, 1.0)
        self._process_events(context, event_list, dt, active)
        if self._source.isNull() or self._fitted.isEmpty():
            self._hide_all_effects()
            return
        self._update_image_transform(active)
        self._update_neon(context, active)
        self._update_ripples(active, dt)
        self._update_distortion(active, dt)
        self._update_glitch(context, active, dt)
        self._update_spectrum(context, active, dt)
        self._update_particles(context, active, dt)
        self._update_laser(context, active, dt)
        self._update_tunnel(context, active, dt)
        self._update_flash(active)

    def _response(self, key: str) -> float:
        if not self._context.effect_enabled(key):
            return 0.0
        return 1.0 - math.exp(-0.8 * self._context.scaled_strength(key))

    def _process_events(
        self,
        context: EffectContext,
        events: tuple[MusicEvent, ...],
        dt: float,
        active: dict[str, bool],
    ) -> None:
        snapshot = context.snapshot
        strengths = {kind: 0.0 for kind in MusicEventKind}
        for event in events:
            strengths[event.kind] = max(strengths[event.kind], event.strength)

        beat_index = snapshot.beat_index
        bar_index = snapshot.bar_index
        beat_changed = beat_index >= 0 and beat_index != self._last_beat_index
        bar_changed = bar_index >= 0 and bar_index != self._last_bar_index
        if snapshot.playing and beat_changed and not (
                strengths[MusicEventKind.BEAT] or strengths[MusicEventKind.DOWNBEAT]):
            strengths[MusicEventKind.BEAT] = max(0.55, snapshot.beat)
            if bar_changed or beat_index % 4 == 0:
                strengths[MusicEventKind.DOWNBEAT] = max(0.7, snapshot.beat)
        if snapshot.playing and bar_changed and not strengths[MusicEventKind.DOWNBEAT]:
            strengths[MusicEventKind.DOWNBEAT] = max(0.65, snapshot.beat)
        if snapshot.is_drop and self._last_section is not HmvSection.DROP:
            strengths[MusicEventKind.DROP] = max(
                strengths[MusicEventKind.DROP], 0.75 + snapshot.drop_intensity * 0.25)

        low = max(snapshot.sub_bass, snapshot.bass)
        if snapshot.playing and not strengths[MusicEventKind.KICK]:
            onset_kick = (snapshot.onset > max(0.42, self._previous_onset + 0.10)
                          and low > 0.32)
            bass_kick = low > max(0.52, self._previous_low + 0.16)
            if ((onset_kick or bass_kick)
                    and self._elapsed - self._last_fallback_kick > 0.18):
                strengths[MusicEventKind.KICK] = _clamp(low * 0.65 + snapshot.onset * 0.35)
                self._last_fallback_kick = self._elapsed

        kick = strengths[MusicEventKind.KICK]
        beat = strengths[MusicEventKind.BEAT]
        downbeat = strengths[MusicEventKind.DOWNBEAT]
        onset = strengths[MusicEventKind.ONSET]
        drop_event = strengths[MusicEventKind.DROP]
        bar = max(downbeat, drop_event)
        self._kick_env = max(self._kick_env * math.exp(-dt / 0.12), kick)
        beat_phase = (snapshot.beat * math.exp(-snapshot.beat_phase * 5.0)
                      if snapshot.playing else 0.0)
        bar_phase = (snapshot.beat * math.exp(-snapshot.bar_phase * 5.0)
                     if snapshot.playing else 0.0)
        self._beat_env = max(
            self._beat_env * math.exp(-dt / 0.16), beat, beat_phase * 0.75)
        self._bar_env = max(
            self._bar_env * math.exp(-dt / 0.26), bar, bar_phase * 0.55)
        self._laser_pulse = max(self._laser_pulse * math.exp(-dt / 0.20), beat, downbeat)
        self._glitch_burst = max(
            self._glitch_burst * math.exp(-dt / 0.11), onset, drop_event)
        flash_trigger = max(kick, downbeat, drop_event)
        if (flash_trigger > 0.35
                and self._elapsed - self._last_flash_time >= _MIN_FLASH_INTERVAL_S):
            self._last_flash_time = self._elapsed
        else:
            flash_trigger = 0.0
        self._flash_env = max(
            self._flash_env * math.exp(-dt / 0.09), flash_trigger)

        if active["line_ripple"] and beat > 0.0:
            self._spawn_ripple(beat, shockwave=False)
        if active["distortion_ripple"] and bar > 0.0:
            self._spawn_distortion(bar)
        if active["bass_shockwave"] and max(kick, downbeat, drop_event) > 0.0:
            self._spawn_ripple(max(kick, downbeat, drop_event), shockwave=True)
        if active["particles"] and beat > 0.0:
            self._spawn_particles(beat, burst=False)
        burst_trigger = max(drop_event, downbeat, kick if not drop_event else 0.0, onset)
        if active["particle_burst"] and burst_trigger > 0.0:
            self._spawn_particles(burst_trigger, burst=True)
        if active["color_rotation"] and bar > 0.0:
            self._palette_index = (self._palette_index + 1) % 4
        if active["warp_tunnel"] and downbeat > 0.0:
            self._tunnel_phase = 0.0
        if active["laser_sweep"] and downbeat > 0.0:
            self._laser_phase = 0.0

        self._last_beat_index = beat_index
        self._last_bar_index = bar_index
        self._last_section = snapshot.section
        self._previous_onset = snapshot.onset
        self._previous_low = low

    def _rebuild_source(self) -> None:
        self._display = QPixmap()
        self._outline_pixmaps = ()
        self._glow_pixmaps = ()
        self._source_item.setPixmap(QPixmap())
        for item in (self._distortion_item, self._glitch_item,
                     self._outline_item, self._glow_item):
            item.setPixmap(QPixmap())
        if self._source.isNull() or self._presentation.isEmpty():
            self._fitted = QRectF()
            self._hide_all_effects()
            return
        source_size = self._source.size()
        fit_scale = min(self._presentation.width() / source_size.width(),
                        self._presentation.height() / source_size.height())
        fitted_size = QSize(max(1, round(source_size.width() * fit_scale)),
                            max(1, round(source_size.height() * fit_scale)))
        self._fitted = QRectF(
            self._presentation.center().x() - fitted_size.width() * 0.5,
            self._presentation.center().y() - fitted_size.height() * 0.5,
            fitted_size.width(), fitted_size.height(),
        )
        render_scale = min(1.0, _MAX_RENDER_EDGE / max(fitted_size.width(),
                                                       fitted_size.height(), 1))
        render_size = fitted_size.scaled(
            QSize(max(1, round(fitted_size.width() * render_scale)),
                  max(1, round(fitted_size.height() * render_scale))),
            Qt.AspectRatioMode.KeepAspectRatio,
        )
        self._display = self._source.scaled(
            render_size, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._image_scale = min(self._fitted.width() / self._display.width(),
                                self._fitted.height() / self._display.height())
        self._source_item.setPixmap(self._display)
        self._distortion_item.setPixmap(self._display)
        self._glitch_item.setPixmap(self._display)
        self._glitch_item.red_channel = _tinted_pixmap(self._display, QColor(255, 45, 90))
        self._glitch_item.cyan_channel = _tinted_pixmap(self._display, QColor(40, 235, 255))
        self._outline_pixmaps, self._glow_pixmaps = self._build_neon_pixmaps()
        self._outline_item.setPixmap(self._outline_pixmaps[0])
        self._glow_item.setPixmap(self._glow_pixmaps[0])
        self._layout_items()
        self._source_item.show()

    def _build_neon_pixmaps(self) -> tuple[tuple[QPixmap, ...], tuple[QPixmap, ...]]:
        image = self._display.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        width, height = image.width(), image.height()
        stride = image.bytesPerLine()
        pixels = image.bits()
        mask = QImage(width, height, QImage.Format.Format_Alpha8)
        mask_bits = mask.bits()
        mask_stride = mask.bytesPerLine()
        for y in range(height):
            row = y * stride
            mask_row = y * mask_stride
            for x in range(width):
                offset = row + x * 4
                alpha = pixels[offset + 3]
                luminance = (pixels[offset] * 54 + pixels[offset + 1] * 183
                             + pixels[offset + 2] * 19) >> 8
                gradient = 0
                for nx, ny in ((x - 1, y), (x + 1, y),
                               (x, y - 1), (x, y + 1)):
                    if 0 <= nx < width and 0 <= ny < height:
                        other = ny * stride + nx * 4
                        other_alpha = pixels[other + 3]
                        other_luminance = (pixels[other] * 54
                                           + pixels[other + 1] * 183
                                           + pixels[other + 2] * 19) >> 8
                    else:
                        other_alpha = 0
                        other_luminance = 0
                    gradient = max(gradient,
                                   abs(luminance - other_luminance)
                                   + abs(alpha - other_alpha) // 3)
                if gradient >= 26 and alpha:
                    mask_bits[mask_row + x] = min(255, 110 + gradient * 2)
        radius = max(2, min(8, round(min(width, height) * 0.012)))
        glow = _blur_alpha(mask, radius)
        outlines = tuple(_tint_mask(mask, index / 4.0, 0.96) for index in range(4))
        glows = tuple(_tint_mask(glow, index / 4.0, 0.72) for index in range(4))
        return outlines, glows

    def _layout_items(self) -> None:
        if self._display.isNull():
            return
        center = self._fitted.center()
        origin = QPointF(self._display.width() * 0.5, self._display.height() * 0.5)
        for item in (self._source_item, self._distortion_item, self._glitch_item,
                     self._outline_item, self._glow_item):
            item.setTransformOriginPoint(origin)
            item.setPos(center.x() - origin.x(), center.y() - origin.y())
            item.setScale(self._image_scale)
        size = QSize(max(1, round(self._fitted.width())),
                     max(1, round(self._fitted.height())))
        top_left = self._fitted.topLeft()
        self._spectrum_item.set_size(size)
        self._spectrum_item.setPos(top_left)
        self._laser_item.set_size(size)
        self._laser_item.setPos(top_left)
        self._tunnel_item.set_size(size)
        self._tunnel_item.setPos(top_left)
        self._tint_item.setRect(self._fitted)
        self._flash_item.setRect(self._fitted)

    def _update_image_transform(self, active: dict[str, bool]) -> None:
        kick_scale = (min(0.035, 0.014 * self._response("kick_pulse") * self._kick_env)
                      if active["kick_pulse"] else 0.0)
        beat_envelope = max(self._beat_env, self._bar_env * 0.6)
        beat_scale = (min(0.025, 0.010 * self._response("beat_zoom") * beat_envelope)
                      if active["beat_zoom"] else 0.0)
        factor = min(_MAX_IMAGE_SCALE, 1.0 + (kick_scale + beat_scale) * self._readability_guard)
        for item in (self._source_item, self._distortion_item, self._glitch_item,
                     self._outline_item, self._glow_item):
            item.setScale(self._image_scale * factor)

    def _update_neon(self, context: EffectContext, active: dict[str, bool]) -> None:
        snapshot = context.snapshot
        palette = self._palette_index if active["color_rotation"] else 0
        if self._outline_item.pixmap().cacheKey() != self._outline_pixmaps[palette].cacheKey():
            self._outline_item.setPixmap(self._outline_pixmaps[palette])
            self._glow_item.setPixmap(self._glow_pixmaps[palette])
        if active["outline"]:
            opacity = min(0.88, (0.42 + 0.36 * snapshot.energy
                                 + 0.12 * self._beat_env)
                          * (0.65 + 0.35 * self._response("outline"))
                          * self._readability_guard)
            self._outline_item.setOpacity(opacity)
            self._outline_item.show()
        else:
            self._outline_item.hide()
        if active["glow"]:
            opacity = min(0.55, (0.12 + 0.30 * snapshot.bass + 0.12 * snapshot.mid)
                          * self._response("glow") * self._readability_guard)
            self._glow_item.setOpacity(opacity)
            self._glow_item.show()
        else:
            self._glow_item.hide()
        if active["color_rotation"]:
            opacity = min(0.14, 0.10 * self._response("color_rotation")
                          * (snapshot.energy + self._bar_env * 0.5)
                          * self._readability_guard)
            self._tint_item.setBrush(_neon_color(self._palette_index / 4.0))
            self._tint_item.setOpacity(opacity)
            self._tint_item.setVisible(opacity > 0.002)
        else:
            self._tint_item.hide()

    def _take_ellipse(
        self,
        name: str,
        z: float,
        pool: list[QGraphicsEllipseItem],
    ) -> QGraphicsEllipseItem:
        if pool:
            item = pool.pop()
        else:
            item = self._track(QGraphicsEllipseItem(), name, z)
            item.setBrush(Qt.BrushStyle.NoBrush)
        item.show()
        return item

    def _spawn_ripple(self, strength: float, shockwave: bool) -> None:
        states = self._shockwaves if shockwave else self._line_ripples
        if len(states) >= (4 if shockwave else 6):
            return
        pool = self._shock_pool if shockwave else self._line_pool
        item = self._take_ellipse(
            "hmv.bass_shockwave" if shockwave else "hmv.line_ripple",
            8.0 if shockwave else 7.0, pool,
        )
        color = _neon_color(0.12 if shockwave else 0.58)
        pen = QPen(color, 3.2 if shockwave else 1.25)
        pen.setCosmetic(True)
        item.setPen(pen)
        item.setPos(self._fitted.center())
        states.append(_Ripple(item, 0.0, 0.72 if shockwave else 0.88,
                              strength, shockwave))

    def _update_ripples(self, active: dict[str, bool], dt: float) -> None:
        minimum = min(self._fitted.width(), self._fitted.height())
        for shockwave, states, pool, key in (
                (False, self._line_ripples, self._line_pool, "line_ripple"),
                (True, self._shockwaves, self._shock_pool, "bass_shockwave")):
            if not active[key]:
                for state in states:
                    state.item.hide()
                    pool.append(state.item)
                states.clear()
            for state in list(states):
                state.age += dt
                progress = _clamp(state.age / state.life)
                if progress >= 1.0:
                    state.item.hide()
                    pool.append(state.item)
                    states.remove(state)
                    continue
                radius = minimum * ((0.05 if shockwave else 0.07)
                                    + progress * (0.62 if shockwave else 0.82))
                state.item.setRect(QRectF(-radius, -radius, radius * 2, radius * 2))
                opacity = ((1.0 - progress) ** 1.4 * state.strength
                           * self._response(key) * self._readability_guard
                           * (0.64 if shockwave else 0.76))
                state.item.setOpacity(_clamp(opacity))

    def _spawn_distortion(self, strength: float) -> None:
        if len(self._distortions) >= 3:
            self._distortions.pop(0)
        self._distortions.append(_Distortion(0.0, 0.92, strength))

    def _update_distortion(self, active: dict[str, bool], dt: float) -> None:
        if not active["distortion_ripple"]:
            self._distortions.clear()
        for wave in self._distortions:
            wave.age += dt
        self._distortions = [wave for wave in self._distortions if wave.age < wave.life]
        self._distortion_item.waves = tuple(self._distortions)
        self._distortion_item.max_shift = min(
            self._display.width() * 0.020,
            self._display.width() * 0.011 * self._response("distortion_ripple")
            * self._readability_guard,
        )
        self._distortion_item.setVisible(bool(self._distortions))

    def _update_glitch(self, context: EffectContext, active: dict[str, bool], dt: float) -> None:
        snapshot = context.snapshot
        target = 0.0
        if active["rgb_glitch"]:
            target = _clamp(max(snapshot.high * 0.78, snapshot.onset * 0.92,
                                snapshot.drop_intensity * 0.72, self._glitch_burst)
                            * self._response("rgb_glitch"))
            self._glitch_phase += dt * (2.0 + snapshot.high * 4.0)
        tau = 0.045 if target > self._glitch_level else 0.13
        blend = 1.0 if dt <= 0.0 and not self._glitch_item.isVisible() else 1.0 - math.exp(-dt / tau)
        self._glitch_level += (target - self._glitch_level) * blend
        self._glitch_item.amount = self._glitch_level
        self._glitch_item.phase = self._glitch_phase
        self._glitch_item.max_shift = min(
            self._display.width() * 0.020,
            self._display.width() * 0.012 * self._response("rgb_glitch")
            * self._readability_guard,
        )
        opacity = min(0.88, (0.34 + self._glitch_level * 0.54) * self._readability_guard)
        self._glitch_item.setOpacity(opacity)
        self._glitch_item.setVisible(active["rgb_glitch"] and self._glitch_level > 0.015)

    def _update_spectrum(
        self, context: EffectContext, active: dict[str, bool], dt: float,
    ) -> None:
        snapshot = context.snapshot
        if active["spectrum"] and (dt <= 0.0 or not self._spectrum_was_active):
            self._spectrum_levels = [0.0] * 24
        for index in range(24):
            position = index / 23.0
            if position < 0.45:
                level = snapshot.sub_bass * (1.0 - position * 0.35) + snapshot.bass * 0.45
            elif position < 0.80:
                level = snapshot.mid * (0.82 + 0.18 * math.sin(position * math.pi))
            else:
                level = snapshot.high * 0.88 + snapshot.onset * 0.12
            shape = 0.52 + 0.48 * math.sin(position * math.pi) ** 0.7
            modulation = 0.84 + 0.16 * math.sin(self._elapsed * 5.0 + index * 1.71)
            target = _clamp((level * shape + snapshot.rms * 0.10) * modulation)
            if not active["spectrum"]:
                target = 0.0
            tau = 0.055 if target > self._spectrum_levels[index] else 0.16
            blend = 1.0 if dt <= 0.0 and active["spectrum"] else 1.0 - math.exp(-dt / tau)
            self._spectrum_levels[index] += (target - self._spectrum_levels[index]) * blend
        self._spectrum_was_active = active["spectrum"]
        self._spectrum_item.levels = tuple(self._spectrum_levels)
        self._spectrum_item.setOpacity(min(0.82, self._response("spectrum")
                                           * self._readability_guard))
        self._spectrum_item.setVisible(active["spectrum"]
                                       and max(self._spectrum_levels) > 0.01)

    def _spawn_particles(self, strength: float, burst: bool) -> None:
        if len(self._particles) >= _MAX_PARTICLES:
            return
        response = self._response("particle_burst" if burst else "particles")
        count = min(_MAX_PARTICLES - len(self._particles),
                    max(2, round((13 if burst else 4) * (0.55 + response)
                                 * self._readability_guard)))
        minimum = min(self._fitted.width(), self._fitted.height())
        center = self._fitted.center()
        for _ in range(count):
            if self._particle_pool:
                item = self._particle_pool.pop()
            else:
                item = self._track(
                    QGraphicsEllipseItem(),
                    "hmv.particle_burst" if burst else "hmv.particles", 11.0)
                item.setPen(Qt.PenStyle.NoPen)
            angle = self._rng.uniform(0.0, math.tau)
            radius = minimum * self._rng.uniform(0.08, 0.24)
            speed = minimum * self._rng.uniform(0.32, 0.72) * (1.25 if burst else 0.65)
            size = max(1.2, minimum * self._rng.uniform(0.004, 0.010)
                       * (1.15 if burst else 0.85) / self._view_scale)
            color = _neon_color(self._rng.random())
            item.setData(0, "hmv.particle_burst" if burst else "hmv.particles")
            item.setBrush(color)
            item.setRect(QRectF(-size * 0.5, -size * 0.5, size, size))
            item.setPos(center.x() + math.cos(angle) * radius,
                        center.y() + math.sin(angle) * radius)
            item.show()
            self._particles.append(_Particle(
                item, "burst" if burst else "ambient", 0.0,
                self._rng.uniform(0.55, 1.05 if burst else 0.75),
                center.x() + math.cos(angle) * radius,
                center.y() + math.sin(angle) * radius,
                math.cos(angle) * speed, math.sin(angle) * speed,
                minimum * (0.05 if burst else 0.015), strength,
            ))

    def _update_particles(
        self, context: EffectContext, active: dict[str, bool], dt: float,
    ) -> None:
        for particle in list(self._particles):
            key = "particle_burst" if particle.kind == "burst" else "particles"
            if not active[key]:
                self._retire_particle(particle)
                continue
            particle.age += dt
            progress = _clamp(particle.age / particle.life)
            if progress >= 1.0:
                self._retire_particle(particle)
                continue
            # Analytic ballistic motion gives the same path at 30, 60 or 144 Hz.
            particle.item.setPos(
                particle.x + particle.vx * particle.age,
                particle.y + particle.vy * particle.age
                + 0.5 * particle.gravity * particle.age * particle.age,
            )
            particle.item.setOpacity(_clamp(
                (1.0 - progress) ** 1.3 * particle.strength
                * self._response(key) * self._readability_guard * 0.86))

    def _retire_particle(self, particle: _Particle) -> None:
        particle.item.hide()
        self._particle_pool.append(particle.item)
        self._particles.remove(particle)

    def _update_laser(self, context: EffectContext, active: dict[str, bool], dt: float) -> None:
        snapshot = context.snapshot
        if active["laser_sweep"]:
            if snapshot.playing and snapshot.bpm > 0.0:
                self._laser_phase = snapshot.bar_phase
            else:
                self._laser_phase = (self._laser_phase
                                     + dt * (0.32 + snapshot.high * 0.65)) % 1.0
        self._laser_item.phase = self._laser_phase
        opacity = (self._response("laser_sweep")
                   * (0.20 + snapshot.energy * 0.34 + self._laser_pulse * 0.30)
                   * self._readability_guard)
        self._laser_item.setOpacity(_clamp(opacity, 0.0, 0.72))
        self._laser_item.setVisible(active["laser_sweep"]
                                    and (snapshot.playing or snapshot.energy > 0.02))

    def _update_tunnel(self, context: EffectContext, active: dict[str, bool], dt: float) -> None:
        snapshot = context.snapshot
        if active["warp_tunnel"]:
            if snapshot.playing and snapshot.bpm > 0.0:
                self._tunnel_phase = snapshot.bar_phase
            else:
                self._tunnel_phase = (self._tunnel_phase
                                      + dt * (0.10 + snapshot.bass * 0.28
                                              + snapshot.drop_intensity * 0.20)) % 1.0
        self._tunnel_item.phase = self._tunnel_phase
        self._tunnel_item.strength = self._response("warp_tunnel") * self._readability_guard
        opacity = (0.16 + snapshot.bass * 0.20 + self._bar_env * 0.14)
        self._tunnel_item.setOpacity(_clamp(opacity, 0.0, 0.50))
        self._tunnel_item.setVisible(active["warp_tunnel"]
                                     and (snapshot.playing or snapshot.energy > 0.02))

    def _update_flash(self, active: dict[str, bool]) -> None:
        opacity = (min(_MAX_FLASH_OPACITY,
                       _MAX_FLASH_OPACITY * self._response("flash") * self._flash_env
                       * self._readability_guard)
                   if active["flash"] else 0.0)
        self._flash_item.setOpacity(opacity)
        self._flash_item.setVisible(active["flash"] and opacity > 0.002)

    def _recycle_transients(self) -> None:
        for state in self._line_ripples:
            state.item.hide()
            self._line_pool.append(state.item)
        self._line_ripples.clear()
        for state in self._shockwaves:
            state.item.hide()
            self._shock_pool.append(state.item)
        self._shockwaves.clear()
        for particle in list(self._particles):
            self._retire_particle(particle)
        self._distortions.clear()
        self._distortion_item.waves = ()
        self._distortion_item.hide()

    def _hide_all_effects(self) -> None:
        for item in (self._distortion_item, self._glitch_item, self._tint_item,
                     self._spectrum_item, self._tunnel_item, self._laser_item,
                     self._outline_item, self._glow_item, self._flash_item):
            item.hide()

    def reset(self) -> None:
        if self._disposed:
            return
        self._elapsed = 0.0
        self._rng.seed(0x484D56)
        self._kick_env = self._beat_env = self._bar_env = 0.0
        self._laser_pulse = self._glitch_burst = self._glitch_level = 0.0
        self._flash_env = 0.0
        self._last_flash_time = -1.0
        self._glitch_phase = 0.0
        self._tunnel_phase = 0.0
        self._laser_phase = 0.12
        self._palette_index = 0
        self._last_beat_index = self._last_bar_index = -1
        self._last_section = HmvSection.NORMAL
        self._previous_onset = self._previous_low = 0.0
        self._last_fallback_kick = -1.0
        self._spectrum_levels = [0.0] * 24
        self._spectrum_was_active = False
        self._readability_guard = 1.0
        self._recycle_transients()
        self._hide_all_effects()
        self._glitch_item.hide()
        self._source_item.setScale(self._image_scale)
        self._distortion_item.setScale(self._image_scale)
        self._outline_item.setScale(self._image_scale)
        self._glow_item.setScale(self._image_scale)

    def dispose(self) -> None:
        if self._disposed:
            return
        self.reset()
        self._disposed = True
        for item in self._items:
            try:
                self._scene.removeItem(item)
                delete_item(item)
            except RuntimeError:
                pass
        self._items.clear()
        self._line_pool.clear()
        self._shock_pool.clear()
        self._particle_pool.clear()
        self._source = QPixmap()
        self._display = QPixmap()


__all__ = ["HmvEffectLayer"]
