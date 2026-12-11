from __future__ import annotations

import math
import random
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Iterable

import numpy as np

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QThread, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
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
    SPECTRUM_BIN_COUNT,
    hue_rgb,
    laser_radial_beams,
    outline_hue,
    pulse_origin_xy,
)


_SPEC_BY_KEY = {spec.key: spec for spec in EFFECT_SPECS}
_IMPLEMENTED_KEYS = frozenset({
    "kick_pulse", "outline", "glow", "beat_zoom", "line_ripple",
    "distortion_ripple", "particles", "flash", "color_rotation",
    "bass_shockwave", "rgb_glitch", "spectrum", "particle_burst",
    "laser_sweep", "warp_tunnel",
    # [v2.43.46] V32 additions
    "moving_light", "laser_curtain", "flare_burst",  # [v2.43.49] V38 D: kaleidoscope removed
    "liquid_metal", "pixel_sort", "color_liquid", "motion_echo",
    "confetti", "spark_shower", "wireframe_space", "plasma_burst",
    "audio_ring", "time_stop", "beat_shock",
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
_NEON_PALETTE_LUT_SIZE = 4096
_neon_palette_positions = np.linspace(
    0.0, len(_NEON_STOPS) - 1, _NEON_PALETTE_LUT_SIZE)
_neon_palette_indices = np.minimum(
    _neon_palette_positions.astype(np.int32), len(_NEON_STOPS) - 2)
_neon_palette_blend = (_neon_palette_positions
                       - _neon_palette_indices)[..., None]
_neon_palette_starts = np.asarray(_NEON_STOPS[:-1], dtype=np.float64)
_neon_palette_ends = np.asarray(_NEON_STOPS[1:], dtype=np.float64)
_NEON_PALETTE_LUT = np.rint(
    _neon_palette_starts[_neon_palette_indices]
    + (_neon_palette_ends[_neon_palette_indices]
       - _neon_palette_starts[_neon_palette_indices]) * _neon_palette_blend
).astype(np.uint8)
_MAX_RENDER_EDGE = 896
_MAX_FLASH_OPACITY = 0.12
_MIN_FLASH_INTERVAL_S = 0.50
_KICK_ONSET_REFRACTORY_S = 0.20
_MAX_IMAGE_SCALE = 1.12
_MAX_PARTICLES = 96
_NEON_CACHE_MAX = 6
_neon_cache: OrderedDict[str, tuple[tuple[QImage, ...], tuple[QImage, ...]]] = OrderedDict()
_neon_cache_lock = threading.Lock()
_pending_neon_loaders: set[_NeonAssetLoader] = set()
_pending_neon_lock = threading.Lock()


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
    if width <= 0 or height <= 0:
        return mask.copy()
    radius = max(0, int(radius))
    stride = mask.bytesPerLine()
    source = np.frombuffer(mask.bits(), dtype=np.uint8).reshape(
        height, stride)[:, :width].astype(np.int32)
    window = radius * 2 + 1
    horizontal_pad = np.pad(source, ((0, 0), (radius, radius)))
    horizontal_sum = np.pad(horizontal_pad, ((0, 0), (1, 0))).cumsum(axis=1)
    horizontal = (horizontal_sum[:, window:] - horizontal_sum[:, :-window]) // window
    vertical_pad = np.pad(horizontal, ((radius, radius), (0, 0)))
    vertical_sum = np.pad(vertical_pad, ((1, 0), (0, 0))).cumsum(axis=0)
    vertical = (vertical_sum[window:, :] - vertical_sum[:-window, :]) // window
    output = np.zeros((height, stride), dtype=np.uint8)
    output[:, :width] = vertical.astype(np.uint8)
    return QImage(output.data, width, height, stride,
                  QImage.Format.Format_Alpha8).copy()


def _amplify_alpha(mask: QImage, gain: float) -> QImage:
    """[v2.43.46] V31 #1: a wide blur spreads a thin edge mask very thin;
    multiply the alpha back up so the halo is actually visible."""
    width, height = mask.width(), mask.height()
    if width <= 0 or height <= 0:
        return mask.copy()
    stride = mask.bytesPerLine()
    source = np.frombuffer(mask.bits(), dtype=np.uint8).reshape(
        height, stride)[:, :width].astype(np.float32)
    values = np.clip(source * max(1.0, float(gain)), 0.0, 255.0).astype(np.uint8)
    output = np.zeros((height, stride), dtype=np.uint8)
    output[:, :width] = values
    return QImage(output.data, width, height, stride,
                  QImage.Format.Format_Alpha8).copy()


def _tint_mask(mask: QImage, phase: float, opacity: float) -> QPixmap:
    width, height = mask.width(), mask.height()
    if width <= 0 or height <= 0:
        return QPixmap()
    alpha = np.frombuffer(mask.bits(), dtype=np.uint8).reshape(
        height, mask.bytesPerLine())[:, :width]
    x = np.arange(width, dtype=np.float64) / max(1, width) * 0.72
    y = np.arange(height, dtype=np.float64) / max(1, height) * 0.28
    position = phase + x[None, :] + y[:, None]
    position %= 1.0
    scaled = position * (len(_NEON_STOPS) - 1)
    index = np.minimum(scaled.astype(np.int32), len(_NEON_STOPS) - 2)
    blend = scaled - index
    starts = np.asarray(_NEON_STOPS[:-1], dtype=np.float64)
    ends = np.asarray(_NEON_STOPS[1:], dtype=np.float64)
    colors = starts[index] + (ends[index] - starts[index]) * blend[..., None]
    pixels = np.empty((height, width, 4), dtype=np.uint8)
    pixels[..., :3] = np.rint(colors).astype(np.uint8)
    pixels[..., 3] = np.rint(alpha.astype(np.float64) * _clamp(opacity)).astype(np.uint8)
    image = QImage(pixels.data, width, height, pixels.strides[0],
                   QImage.Format.Format_RGBA8888).copy()
    return QPixmap.fromImage(image)


def _tint_mask_images(mask: QImage, opacity: float) -> tuple[QImage, ...]:
    width, height = mask.width(), mask.height()
    if width <= 0 or height <= 0:
        return ()
    alpha = np.frombuffer(mask.bits(), dtype=np.uint8).reshape(
        height, mask.bytesPerLine())[:, :width]
    x = np.arange(width, dtype=np.float32) / max(1, width) * np.float32(0.72)
    y = np.arange(height, dtype=np.float32) / max(1, height) * np.float32(0.28)
    base = x[None, :] + y[:, None]
    phases = np.arange(4, dtype=np.float32) / np.float32(4.0)
    positions = (base[None, :, :] + phases[:, None, None]) % np.float32(1.0)
    indices = np.rint(
        positions * np.float32(_NEON_PALETTE_LUT_SIZE - 1)).astype(np.int32)
    pixels = np.empty((4, height, width, 4), dtype=np.uint8)
    pixels[..., :3] = _NEON_PALETTE_LUT[indices]
    pixels[..., 3] = np.rint(
        alpha.astype(np.float32)[None, :, :] * np.float32(_clamp(opacity))
    ).astype(np.uint8)
    return tuple(
        QImage(pixels[index].data, width, height, pixels[index].strides[0],
               QImage.Format.Format_RGBA8888).copy()
        for index in range(4)
    )


def _tint_mask_series(mask: QImage, opacity: float) -> tuple[QPixmap, ...]:
    return tuple(QPixmap.fromImage(image) for image in _tint_mask_images(mask, opacity))


# [v2.43.55] V45 #4: continuous full-circle outline hue.
_HUE_LUT_SIZE = 4096
_HUE_LUT = np.rint(np.asarray(
    [hue_rgb(index / (_HUE_LUT_SIZE - 1)) for index in range(_HUE_LUT_SIZE)],
    dtype=np.float64) * 255.0).astype(np.uint8)


def _mask_hue_indices(mask: QImage) -> np.ndarray:
    """Per-pixel palette index for a mask (same diagonal sweep as before)."""
    width, height = mask.width(), mask.height()
    x = np.arange(width, dtype=np.float32) / max(1, width) * np.float32(0.72)
    y = np.arange(height, dtype=np.float32) / max(1, height) * np.float32(0.28)
    base = (x[None, :] + y[:, None]) % np.float32(1.0)
    return np.rint(base * np.float32(_HUE_LUT_SIZE - 1)).astype(np.int32)


def _neon_mask(image: QImage) -> QImage:
    width, height = image.width(), image.height()
    if width <= 0 or height <= 0:
        return QImage()
    stride = image.bytesPerLine()
    rgba = np.frombuffer(image.bits(), dtype=np.uint8).reshape(
        height, stride)[:, :width * 4].reshape(height, width, 4)
    alpha = rgba[..., 3].astype(np.int16)
    luminance = ((rgba[..., 0].astype(np.int32) * 54
                  + rgba[..., 1].astype(np.int32) * 183
                  + rgba[..., 2].astype(np.int32) * 19) >> 8)
    padded_luminance = np.pad(luminance, 1)
    padded_alpha = np.pad(alpha, 1)
    gradient = np.zeros((height, width), dtype=np.int16)
    for shifted_luminance, shifted_alpha in (
        (padded_luminance[:-2, 1:-1], padded_alpha[:-2, 1:-1]),
        (padded_luminance[2:, 1:-1], padded_alpha[2:, 1:-1]),
        (padded_luminance[1:-1, :-2], padded_alpha[1:-1, :-2]),
        (padded_luminance[1:-1, 2:], padded_alpha[1:-1, 2:]),
    ):
        np.maximum(
            gradient,
            np.abs(luminance - shifted_luminance)
            + np.abs(alpha - shifted_alpha) // 3,
            out=gradient,
        )
    values = np.where(
        (gradient >= 26) & (alpha > 0),
        np.minimum(255, 110 + gradient * 2),
        0,
    ).astype(np.uint8)
    return QImage(values.tobytes(), width, height, width,
                  QImage.Format.Format_Alpha8).copy()


def _neon_render_size(source_size: QSize, presentation: QRectF) -> QSize:
    if source_size.isEmpty() or presentation.isEmpty():
        return QSize()
    fit_scale = min(presentation.width() / source_size.width(),
                    presentation.height() / source_size.height())
    fitted_size = QSize(max(1, round(source_size.width() * fit_scale)),
                        max(1, round(source_size.height() * fit_scale)))
    render_scale = min(1.0, _MAX_RENDER_EDGE / max(fitted_size.width(),
                                                   fitted_size.height(), 1))
    return fitted_size.scaled(
        QSize(max(1, round(fitted_size.width() * render_scale)),
              max(1, round(fitted_size.height() * render_scale))),
        Qt.AspectRatioMode.KeepAspectRatio,
    )


def neon_asset_key(identity: str, source_size: QSize, presentation: QRectF,
                   outline: bool, glow: bool) -> str:
    size = _neon_render_size(source_size, presentation)
    return f"{identity}|{size.width()}x{size.height()}|{int(outline)}|{int(glow)}"


def _neon_cache_get(key: str):
    with _neon_cache_lock:
        value = _neon_cache.get(key)
        if value is not None:
            _neon_cache.move_to_end(key)
        return value


def _neon_cache_put(key: str, outlines: tuple[QImage, ...],
                    glows: tuple[QImage, ...]) -> None:
    if not outlines and not glows:
        return
    with _neon_cache_lock:
        _neon_cache[key] = (outlines, glows)
        _neon_cache.move_to_end(key)
        while len(_neon_cache) > _NEON_CACHE_MAX:
            _neon_cache.popitem(last=False)


class _NeonAssetLoader(QThread):
    ready = Signal(str, object, object)

    def __init__(self, key: str, image: QImage, render_size: QSize,
                 outline: bool, glow: bool) -> None:
        super().__init__()
        self.key = key
        self._image = image
        self._render_size = render_size
        self._outline = bool(outline)
        self._glow = bool(glow)
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        if self._cancelled or self._image.isNull():
            return
        image = self._image.scaled(
            self._render_size, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ).convertToFormat(QImage.Format.Format_RGBA8888)
        if self._cancelled:
            return
        mask = _neon_mask(image)
        outlines = _tint_mask_images(mask, 0.96) if self._outline else ()
        if self._cancelled:
            return
        glows = ()
        if self._glow:
            radius = max(2, min(8, round(min(image.width(), image.height()) * 0.012)))
            glow = _blur_alpha(mask, radius)
            glows = _tint_mask_images(glow, 0.72)
        if self._cancelled:
            return
        _neon_cache_put(self.key, outlines, glows)
        self.ready.emit(self.key, outlines, glows)


def _discard_neon_loader(loader) -> None:
    with _pending_neon_lock:
        _pending_neon_loaders.discard(loader)


def shutdown_neon_assets() -> None:
    with _pending_neon_lock:
        loaders = tuple(_pending_neon_loaders)
    for loader in loaders:
        loader.cancel()
    for loader in loaders:
        loader.wait()


def _start_neon_loader(image: QImage, identity: str, presentation: QRectF,
                       outline: bool, glow: bool, receiver=None):
    key = neon_asset_key(identity, image.size(), presentation, outline, glow)
    if _neon_cache_get(key) is not None:
        return None
    with _pending_neon_lock:
        for existing in tuple(_pending_neon_loaders):
            if existing.key != key:
                continue
            if existing.isFinished():
                _pending_neon_loaders.discard(existing)
                continue
            if receiver is not None:
                existing.ready.connect(receiver)
            return existing
        loader = _NeonAssetLoader(
            key, image, _neon_render_size(image.size(), presentation), outline, glow)
        _pending_neon_loaders.add(loader)
    loader.finished.connect(lambda finished=loader: _discard_neon_loader(finished))
    loader.finished.connect(loader.deleteLater)
    if receiver is not None:
        loader.ready.connect(receiver)
    loader.start()
    return loader


def prefetch_neon_assets(image: QImage, identity: str, presentation: QRectF,
                         outline: bool, glow: bool) -> None:
    if image.isNull() or not (outline or glow):
        return
    _start_neon_loader(image, identity, presentation, outline, glow)


@dataclass(slots=True)
class _Ripple:
    item: QGraphicsEllipseItem
    age: float
    life: float
    strength: float
    shockwave: bool = False
    radius_offset: float = 0.0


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
    spin: float = 0.0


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


# [v2.43.49] V38 Part 1: SAMPLE_spectrum rainbow (x-fixed, no rotation).
_SPECTRUM_STOPS = (
    (0.00, (255, 46, 204)), (0.15, (255, 51, 56)), (0.30, (255, 135, 26)),
    (0.45, (250, 217, 46)), (0.55, (115, 242, 64)), (0.68, (26, 217, 255)),
    (0.83, (46, 89, 255)), (1.00, (204, 51, 255)),
)


def _spectrum_color(t: float) -> QColor:
    t = _clamp(t)
    for index in range(len(_SPECTRUM_STOPS) - 1):
        t0, c0 = _SPECTRUM_STOPS[index]
        t1, c1 = _SPECTRUM_STOPS[index + 1]
        if t <= t1 or index == len(_SPECTRUM_STOPS) - 2:
            f = 0.0 if t1 <= t0 else _clamp((t - t0) / (t1 - t0))
            return QColor(int(c0[0] + (c1[0] - c0[0]) * f),
                          int(c0[1] + (c1[1] - c0[1]) * f),
                          int(c0[2] + (c1[2] - c0[2]) * f))
    return QColor(*_SPECTRUM_STOPS[-1][1])


def _spec_level_at(levels, t: float) -> float:
    """Interpolate the 24 measured levels at visual position t in [0, 1]."""
    count = len(levels)
    if count == 0:
        return 0.0
    if count == 1:
        return float(levels[0])
    pos = _clamp(t) * (count - 1)
    index = int(math.floor(pos))
    if index >= count - 1:
        return float(levels[-1])
    frac = pos - index
    return float(levels[index]) * (1.0 - frac) + float(levels[index + 1]) * frac


class _SpectrumItem(QGraphicsItem):
    """[v2.43.49] V38 Part 1: SAMPLE_spectrum redesign (CPU path).

    64 thin neon bars span the fitted width; heights interpolate the 24
    measured levels (no dummy waveform). Colour is fixed by x position
    (magenta -> red -> orange -> yellow -> green -> cyan -> blue ->
    violet). Each bar has a bright core, a soft halo and a faint upward
    streak; below the baseline a dim, fading floor reflection is drawn,
    clipped to the fitted rect so it never reaches the letterbox.
    Silence (levels ~0) draws nothing.
    """

    BAR_COUNT = 64
    _BASELINE_FROM_BOTTOM = 0.0   # [v2.43.55] V45 #1: rests on the fitted bottom edge
    _MAX_HEIGHT_FRAC = 0.44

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
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        baseline = height * (1.0 - self._BASELINE_FROM_BOTTOM)
        max_height = height * self._MAX_HEIGHT_FRAC
        pitch = width / self.BAR_COUNT
        bar_width = pitch * 0.58
        bars = []
        for index in range(self.BAR_COUNT):
            level = _clamp(_spec_level_at(self.levels, (index + 0.5) / self.BAR_COUNT))
            if level < 0.015:
                continue
            bar_height = max_height * level
            x = index * pitch + (pitch - bar_width) * 0.5
            bars.append((x, bar_height, level, index))
        # Upward streak above each peak.
        for x, bar_height, level, index in bars:
            color = _spectrum_color((index + 0.5) / self.BAR_COUNT)
            top = baseline - bar_height
            streak_h = height * 0.22 * level   # [v2.43.55] V45 #1 longer
            grad = QLinearGradient(0.0, top - streak_h, 0.0, top)
            grad.setColorAt(0.0, QColor(color.red(), color.green(),
                                        color.blue(), 0))
            grad.setColorAt(1.0, QColor(color.red(), color.green(),
                                        color.blue(), int(125 * level)))
            painter.fillRect(QRectF(x + bar_width * 0.1, top - streak_h,
                                    bar_width * 0.8, streak_h), QBrush(grad))
        # Bars: halo, gradient body, hot cap.
        for x, bar_height, level, index in bars:
            color = _spectrum_color((index + 0.5) / self.BAR_COUNT)
            top = baseline - bar_height
            halo = QColor(color.red(), color.green(), color.blue(),
                          int(46 + 58 * level))
            painter.fillRect(QRectF(x - pitch * 0.21, top - 1.0,
                                    bar_width + pitch * 0.42, bar_height),
                             halo)
            grad = QLinearGradient(0.0, top, 0.0, baseline)
            grad.setColorAt(0.0, QColor(min(255, int(color.red()
                        + (255 - color.red()) * 0.45)),
                                        min(255, int(color.green()
                        + (255 - color.green()) * 0.45)),
                                        min(255, int(color.blue()
                        + (255 - color.blue()) * 0.30)), 165))
            grad.setColorAt(0.22, QColor(color.red(), color.green(),
                                         color.blue(), 160))
            grad.setColorAt(1.0, QColor(int(color.red() * 0.55),
                                        int(color.green() * 0.55),
                                        int(color.blue() * 0.55), 225))
            radius = min(bar_width * 0.45, bar_height)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(grad))
            painter.drawRoundedRect(QRectF(x, top, bar_width, bar_height),
                                    radius, radius)
            cap_h = max(1.5, min(3.0, bar_height * 0.08))
            painter.fillRect(QRectF(x, top, bar_width, cap_h),
                             QColor(235, 252, 255, int(175 * level)))
        # [v2.43.55] V45 #1: contact glow on the bottom edge (the old
        # baseline sheen sat 30% above it; the floor reflection is gone
        # because the bars now rest on the edge itself).
        contact = QLinearGradient(0.0, baseline - 4.0, 0.0, baseline)
        contact.setColorAt(0.0, QColor(190, 240, 255, 0))
        contact.setColorAt(0.6, QColor(210, 246, 255, 70))
        contact.setColorAt(1.0, QColor(235, 252, 255, 120))
        painter.fillRect(QRectF(0.0, max(0.0, baseline - 4.0), width, min(4.0, baseline)),
                         QBrush(contact))
        painter.restore()


class _LaserItem(QGraphicsItem):
    def __init__(self) -> None:
        super().__init__()
        self._size = QSize(1, 1)
        self.phase = 0.0
        self.angle = 0.0
        # [v2.43.58] V48 #7: radial beams (cx, cy, angle) in display
        # fractions (y down), from contracts.laser_radial_beams.
        self.beams: tuple = ()
        self.beam_color: QColor | None = None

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
        short = max(1.0, min(width, height))
        if self.beams:
            color = self.beam_color or _neon_color(0.53)
            glow = QPen(color, max(9.0, short * 0.028))
            glow.setColor(QColor(color.red(), color.green(), color.blue(), 80))
            core = QPen(QColor(205, 252, 255, 225), max(1.4, short * 0.0050))
            core.setCosmetic(True)
            for (cx, cy, ang) in self.beams:
                start = QPointF(cx * width, cy * height)
                end = QPointF(start.x() + math.cos(ang) * width * 1.6,
                              start.y() + math.sin(ang) * height * 1.6)
                painter.setPen(glow)
                painter.drawLine(start, end)
                painter.setPen(core)
                painter.drawLine(start, end)
            painter.restore()
            return
        # Legacy single-beam fallback (no radial beams supplied).
        x = width * self.phase
        angle = self.angle
        color = _neon_color(self.phase * 0.8)
        glow = QPen(color, max(9.0, short * 0.028))
        glow.setColor(QColor(color.red(), color.green(), color.blue(), 80))
        painter.setPen(glow)
        painter.drawLine(QPointF(x, 0), QPointF(x + math.tan(angle) * height, height))
        core = QPen(QColor(205, 252, 255, 225), max(1.4, short * 0.0050))
        core.setCosmetic(True)
        painter.setPen(core)
        painter.drawLine(QPointF(x, 0), QPointF(x + math.tan(angle) * height, height))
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
            color.setAlpha(round(235 * (1.0 - progress) * self.strength))
            pen = QPen(color, max(1.15, min(width, height) * 0.0030))
            pen.setCosmetic(True)
            painter.setPen(pen)
            angle = math.sin(progress * math.pi) * 5.0 * self.strength
            painter.save()
            painter.rotate(angle)
            painter.drawRect(rect)
            painter.restore()
        painter.restore()


class _LineRippleItem(QGraphicsItem):
    """[v2.43.46] V32 #1: flowing neon lines (SAMPLE_line_ripple).

    Many thin glowing sine ribbons fill the frame, each with its own
    frequency/phase and a blue→cyan→magenta color, drifting sideways.
    """

    LINE_COUNT = 20

    def __init__(self) -> None:
        super().__init__()
        self._size = QSize(1, 1)
        self.phase = 0.0
        self.strength = 0.0
        self.energy = 0.0

    def set_size(self, size: QSize) -> None:
        if size != self._size:
            self.prepareGeometryChange()
            self._size = size

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self._size.width(), self._size.height())

    @staticmethod
    def line_color(t: float) -> QColor:
        if t < 0.5:
            k = t * 2.0
            return QColor.fromRgbF(0.06 + 0.02 * k, 0.50 + 0.46 * k, 1.0)
        k = (t - 0.5) * 2.0
        return QColor.fromRgbF(0.08 + 0.90 * k, 0.96 - 0.80 * k, 1.0 - 0.22 * k)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        width, height = self._size.width(), self._size.height()
        if width <= 0 or height <= 0 or self.strength <= 0.001:
            return
        painter.save()
        painter.setClipRect(self.boundingRect())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        short = max(1.0, min(width, height))
        energy = max(0.0, min(1.0, self.energy))
        amplitude = height * (0.055 + 0.085 * energy)
        steps = 72
        for index in range(self.LINE_COUNT):
            t = index / (self.LINE_COUNT - 1)
            base = height * (0.05 + 0.90 * t)
            freq = 0.85 + 0.55 * math.sin(index * 1.37 + 0.6)
            phase = self.phase + index * 0.55
            amp = amplitude * (0.55 + 0.45 * math.sin(index * 0.91 + self.phase * 0.17))
            path = QPainterPath()
            for step in range(steps + 1):
                u = step / steps
                x = width * u
                y = (base
                     + amp * math.sin(u * math.tau * freq + phase)
                     + amp * 0.45 * math.sin(
                         u * math.tau * freq * 2.2 - phase * 1.2 + index * 0.8))
                if step == 0:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)
            color = self.line_color(t)
            depth = 0.55 + 0.45 * math.sin(index * 1.71 + 0.4)
            strength = self.strength
            glow = QColor(color)
            glow.setAlphaF(0.20 * depth * strength)
            pen = QPen(glow, max(3.5, short * 0.012))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawPath(path)
            body = QColor(color)
            body.setAlphaF(0.55 * depth * strength)
            pen = QPen(body, max(1.2, short * 0.0032))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawPath(path)
            core = QColor(220, 250, 255)
            core.setAlphaF(0.55 * depth * strength)
            pen = QPen(core, max(0.6, short * 0.0012))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawPath(path)
        painter.restore()


class _VjOverlayItem(QGraphicsItem):
    """[v2.43.46] V32 #2: procedural neon overlays (CPU).

    One item covers the overlay-style effects; ``mode`` selects the
    drawing routine and ``extras`` carries mode-specific data.
    """

    def __init__(self) -> None:
        super().__init__()
        self._size = QSize(1, 1)
        self.mode = ""
        self.phase = 0.0
        self.energy = 0.0
        self.strength = 0.0
        self.beat = 0
        self.extras: tuple = ()

    def set_size(self, size: QSize) -> None:
        if size != self._size:
            self.prepareGeometryChange()
            self._size = size

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self._size.width(), self._size.height())

    def paint(self, painter: QPainter, option, widget=None) -> None:
        width, height = self._size.width(), self._size.height()
        if width <= 0 or height <= 0 or not self.mode or self.strength <= 0.001:
            return
        painter.save()
        painter.setClipRect(self.boundingRect())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        short = max(1.0, min(width, height))
        aspect = width / max(1.0, float(height))
        strength = self.strength
        phase = self.phase
        if self.mode == "moving_light":
            # [v2.43.49] V38 B: fixtures are FIXED at the frame edges
            # (drawn as lamp heads); only the beam direction sweeps.
            fixtures = ((0.16, 0.08, 1.20), (0.84, 0.08, 1.94),
                        (0.50, 0.05, 1.57), (0.50, 0.94, -1.57))
            for index in range(int(self.extras[0]) if self.extras else 3):
                fi = float(index)
                fx, fy, base_ang = fixtures[index % len(fixtures)]
                px, py = fx * width, fy * height
                # [v2.43.49] V38 K: each fixture cycles its own hue.
                fcol = _neon_color((phase * 0.03 + fi * 0.37) % 1.0)
                radius = short * (0.03 + 0.01 * (index % 2))
                glow = QRadialGradient(QPointF(px, py), radius * 4.0)
                glow.setColorAt(0.0, QColor(240, 252, 255, 220))
                glow.setColorAt(0.25, QColor(fcol.red(), fcol.green(),
                                             fcol.blue(), 150))
                glow.setColorAt(1.0, QColor(fcol.red() // 2, fcol.green() // 2,
                                             fcol.blue() // 2, 0))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(glow))
                painter.drawEllipse(QPointF(px, py), radius * 4.0, radius * 4.0)
                # the fixed lamp head itself
                painter.setBrush(QColor(245, 252, 255, 235))
                painter.drawEllipse(QPointF(px, py), radius * 0.55, radius * 0.55)
                angle = base_ang + 0.65 * math.sin(
                    phase * (0.5 + 0.1 * fi) + fi * 1.7)
                dx, dy = math.cos(angle), math.sin(angle)
                beam = QLinearGradient(px, py, px + dx * short * 0.75, py + dy * short * 0.75)
                beam.setColorAt(0.0, QColor(fcol.red(), fcol.green(),
                                            fcol.blue(), 95))
                beam.setColorAt(1.0, QColor(fcol.red(), fcol.green(),
                                            fcol.blue(), 0))
                painter.setBrush(QBrush(beam))
                half = short * 0.02
                path = QPainterPath()
                path.moveTo(px + dx * short * 0.75 + -dy * half,
                            py + dy * short * 0.75 + dx * half)
                path.lineTo(px + dx * short * 0.75 - -dy * half,
                            py + dy * short * 0.75 - dx * half)
                path.lineTo(px, py)
                path.closeSubpath()
                painter.drawPath(path)
        elif self.mode == "curtain":
            # [v2.43.49] V38 C+K: 10 -> 7 beams each way; per-beam hues.
            for index in range(7):
                fi = float(index)
                x = width * ((fi + 0.5) / 7.0 + 0.03 * math.sin(phase * 1.3 + fi))
                vcol = _neon_color((fi * 0.16 + phase * 0.05) % 1.0)
                pen = QPen(QColor(vcol.red(), vcol.green(), vcol.blue(),
                                  round(165 * strength)), max(1.0, short * 0.0022))
                painter.setPen(pen)
                painter.drawLine(QPointF(x, 0), QPointF(x + short * 0.03 * math.sin(phase + fi), height))
                y = height * ((fi + 0.5) / 7.0 + 0.03 * math.cos(phase * 1.1 + fi * 1.7))
                hcol = _neon_color((fi * 0.16 + 0.5 + phase * 0.05) % 1.0)
                pen = QPen(QColor(hcol.red(), hcol.green(), hcol.blue(),
                                  round(155 * strength)), max(1.0, short * 0.0022))
                painter.setPen(pen)
                painter.drawLine(QPointF(0, y), QPointF(width, y + short * 0.03 * math.cos(phase + fi)))
        elif self.mode == "flare":
            for (fx, fy, size, intensity) in self.extras:
                cx, cy = fx * width, fy * height
                length = short * size * 4.0
                for index in range(8):
                    angle = index * math.pi / 4.0 + phase * 0.2
                    dx, dy = math.cos(angle), math.sin(angle)
                    ray = QLinearGradient(cx, cy, cx + dx * length, cy + dy * length)
                    ray.setColorAt(0.0, QColor(255, 250, 235, round(220 * intensity * strength)))
                    ray.setColorAt(1.0, QColor(180, 220, 255, 0))
                    pen = QPen(QBrush(ray), max(1.0, short * 0.004))
                    painter.setPen(pen)
                    painter.drawLine(QPointF(cx, cy), QPointF(cx + dx * length, cy + dy * length))
                glow = QRadialGradient(QPointF(cx, cy), length * 0.35)
                glow.setColorAt(0.0, QColor(255, 255, 255, round(230 * intensity * strength)))
                glow.setColorAt(1.0, QColor(160, 220, 255, 0))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(glow))
                painter.drawEllipse(QPointF(cx, cy), length * 0.35, length * 0.35)
        elif self.mode == "wireframe":
            horizon = height * 0.5
            for index in range(12):
                depth = 0.12 + index * 0.14
                z = 1.0 / depth
                y = horizon + (height * 0.45) / z
                fade = max(0.0, 1.0 - depth)
                # [v2.43.49] V38 K: hue drifts cyan -> violet with depth.
                wcol = _neon_color((0.02 + index * 0.045 + phase * 0.03) % 1.0)
                painter.setPen(QPen(QColor(wcol.red(), wcol.green(), wcol.blue(),
                                           round(180 * fade * strength)), 1.0))
                painter.drawLine(QPointF(0, y), QPointF(width, y))
            for index in range(-8, 9):
                wcol = _neon_color((0.02 + abs(index) * 0.03 + phase * 0.03) % 1.0)
                painter.setPen(QPen(QColor(wcol.red(), wcol.green(), wcol.blue(),
                                           round(120 * strength)), 1.0))
                painter.drawLine(QPointF(width * 0.5, horizon),
                                 QPointF(width * 0.5 + index * width * 0.09, height))
        elif self.mode == "plasma":
            center = QPointF(width * 0.5, height * 0.5)
            for index in range(3):
                radius = short * (((phase * 0.6 + index / 3.0) % 1.0) * 0.9)
                hue = (index * 0.33 + phase * 0.2) % 1.0
                color = _neon_color(hue)
                pen = QPen(QColor(color.red(), color.green(), color.blue(),
                                  round(170 * (1.0 - radius / (short * 0.9)) * strength)),
                           max(2.0, short * 0.012))
                painter.setPen(pen)
                painter.drawEllipse(center, radius, radius * 0.8)
        elif self.mode == "audio_ring":
            # [v2.43.49] V38 H: smaller base radius (max 0.41*short) so
            # the full circle stays inside the fitted rect; thicker bars
            # make the audio response readable.
            levels = self.extras or (0.0,) * 24
            center = QPointF(width * 0.5, height * 0.5)
            for index in range(24):
                level = float(levels[index])
                angle = index / 24.0 * math.tau - math.pi * 0.5
                radius = short * (0.20 + (1.0 - index / 23.0) * 0.08 + level * 0.13)
                color = _neon_color(index / 23.0)
                pen = QPen(QColor(color.red(), color.green(), color.blue(),
                                  round(215 * strength)), max(2.0, short * 0.006))
                painter.setPen(pen)
                inner = short * 0.165
                painter.drawLine(
                    QPointF(center.x() + math.cos(angle) * inner,
                            center.y() + math.sin(angle) * inner),
                    QPointF(center.x() + math.cos(angle) * radius,
                            center.y() + math.sin(angle) * radius))
        elif self.mode == "time_stop":
            # [v2.43.49] V38 I: slate veil + fast-contracting ring while
            # the layer clock is held (see HmvEffectLayer.update).
            painter.setCompositionMode(
                QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.fillRect(self.boundingRect(),
                             QColor(80, 95, 120, int(58 * strength)))
            painter.setCompositionMode(
                QPainter.CompositionMode.CompositionMode_Plus)
            contract = min(1.0, phase / 0.2)
            radius = short * (0.55 - 0.37 * contract
                              + 0.008 * math.sin(phase * 6.0) * contract)
            pen = QPen(QColor(230, 248, 255, round(215 * strength)),
                       max(2.0, short * 0.012))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            center = QPointF(width * 0.5, height * 0.5)
            painter.drawEllipse(center, radius, radius)
            painter.setPen(QPen(QColor(160, 220, 255, round(140 * strength)),
                                max(1.2, short * 0.006)))
            painter.drawEllipse(center, radius * 0.82, radius * 0.82)
        painter.restore()


class _VjTransformItem(QGraphicsPixmapItem):
    """[v2.43.46] V32 #2: image-transform effects on the display pixmap."""

    def __init__(self) -> None:
        super().__init__()
        self.mode = ""
        self.phase = 0.0
        self.strength = 0.0
        self.segments = 6
        # [v2.43.54] V44 M28: psort 結果キャッシュ（source＋量子化strength）。
        self._psort_cache_key = None
        self._psort_cache_image = None
        self.setTransformationMode(Qt.TransformationMode.SmoothTransformation)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        source = self.pixmap()
        if source.isNull() or not self.mode or self.strength <= 0.001:
            return
        width, height = source.width(), source.height()
        if width <= 0 or height <= 0:
            return
        target = QRectF(0, 0, width, height)
        painter.save()
        painter.setClipRect(target)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if self.mode == "shock":
            bands = 36
            band_h = height / bands
            for index in range(bands):
                shift = (math.sin(index * 0.8 - self.phase * 14.0)
                         * width * 0.03 * self.strength
                         * (1.0 - index / bands))
                painter.drawPixmap(
                    QRectF(shift, index * band_h, width, band_h + 0.6),
                    source, QRectF(0, index * band_h, width, band_h))
        elif self.mode == "metal":
            bands = 28
            band_h = height / bands
            for index in range(bands):
                shift = math.sin(self.phase * 1.6 + index * 0.55) * width * 0.02 * self.strength
                painter.drawPixmap(QRectF(shift, index * band_h, width, band_h + 0.6),
                                   source, QRectF(0, index * band_h, width, band_h))
            sheen = QLinearGradient(0, 0, width, height)
            sheen.setColorAt(0.0, QColor(60, 220, 255, round(70 * self.strength)))
            sheen.setColorAt(0.5, QColor(255, 120, 220, round(50 * self.strength)))
            sheen.setColorAt(1.0, QColor(120, 255, 220, round(70 * self.strength)))
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            painter.fillRect(target, QBrush(sheen))
        elif self.mode == "psort":
            # [v2.43.49] V38 E: coarser blocks - rows are processed in
            # 4-row bands sharing one sorted row, bright runs are longer
            # (cap 170) and shifted further (x1.7), so the sort direction
            # reads at a glance instead of fine grain.
            # [v2.43.54] V44 M28: 結果は (source, strength) のみに依存する。
            # strength を 1/50 刻みに量子化してキャッシュし、入力が同じ間は
            # 再計算しない（毎フレームのPython全画素処理をやめる）。
            q_strength = int(round(self.strength * 50))
            cache_key = (source.cacheKey(), q_strength, width, height)
            if cache_key == self._psort_cache_key and self._psort_cache_image is not None:
                painter.drawImage(target, self._psort_cache_image)
                painter.restore()
                return
            eff_strength = q_strength / 50.0
            image = source.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
            stride = image.bytesPerLine()
            buffer = bytearray(image.bits())
            row_bytes = width * 4
            threshold = 95
            band = 4
            for by in range(0, height, band):
                base = by * stride
                row = bytearray(buffer[base:base + row_bytes])
                x = 0
                while x < width:
                    lum = row[x * 4] * 0.0722 + row[x * 4 + 1] * 0.7152 + row[x * 4 + 2] * 0.2126
                    if lum > threshold:
                        run = 1
                        while (x + run < width and run < 170):
                            l2 = (row[(x + run) * 4] * 0.0722 + row[(x + run) * 4 + 1] * 0.7152
                                  + row[(x + run) * 4 + 2] * 0.2126)
                            if l2 <= threshold:
                                break
                            run += 1
                        shift = int(run * 1.7 * eff_strength)
                        if shift:
                            segment = bytes(row[x * 4:(x + run) * 4])
                            end = min(width, x + run + shift)
                            row[(x + shift) * 4:end * 4] = segment[:max(0, (end - x - shift)) * 4]
                        x += run
                    else:
                        x += 1
                for yy in range(by, min(height, by + band)):
                    buffer[yy * stride:yy * stride + row_bytes] = row
            result_image = QImage(bytes(buffer), width, height, stride,
                                  QImage.Format.Format_RGBA8888).copy()
            self._psort_cache_key = cache_key
            self._psort_cache_image = result_image
            painter.drawImage(target, result_image)
        elif self.mode == "colorliq":
            # [v2.43.49] V38 F: the tint alone read as "no change". Now
            # horizontal bands actually warp sideways (liquid flow) and
            # three travelling colour blobs mix over the image.
            bands = 20
            band_h = height / bands
            for index in range(bands):
                shift = (math.sin(index * 0.9 + self.phase * 2.2)
                         * width * 0.016
                         + math.sin(index * 2.3 - self.phase * 1.3)
                         * width * 0.008) * self.strength
                painter.drawPixmap(
                    QRectF(shift, index * band_h, width, band_h + 0.6),
                    source, QRectF(0, index * band_h, width, band_h))
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            short = max(1.0, min(width, height))
            blobs = (
                (0.5 + 0.35 * math.sin(self.phase * 0.9),
                 0.5 + 0.30 * math.cos(self.phase * 0.7), (255, 140, 40)),
                (0.5 + 0.35 * math.sin(self.phase * 0.7 + 2.1),
                 0.5 + 0.30 * math.cos(self.phase * 1.1 + 1.0), (60, 255, 170)),
                (0.5 + 0.35 * math.sin(self.phase * 1.3 + 4.0),
                 0.5 + 0.30 * math.cos(self.phase * 0.6 + 3.0), (255, 60, 200)),
            )
            for bx, by, (r, g, b) in blobs:
                cx, cy = bx * width, by * height
                grad = QRadialGradient(QPointF(cx, cy), short * 0.5)
                grad.setColorAt(0.0, QColor(r, g, b,
                                            int(125 * self.strength)))
                grad.setColorAt(1.0, QColor(r, g, b, 0))
                painter.fillRect(QRectF(cx - short * 0.5, cy - short * 0.5,
                                        short, short), QBrush(grad))
        painter.restore()


class _EchoItem(QGraphicsPixmapItem):
    """[v2.43.49] V38 G: motion_echo - the PREVIOUS image fading in at
    full size/position with normal alpha, so its shape stays readable
    right after a slide change and cannot be confused with glow.
    Ghosts are captured on source switches (HmvEffectLayer sets
    ``_echo_pending``) and decay over GHOST_LIFE_S seconds."""

    GHOST_LIFE_S = 0.9

    def __init__(self) -> None:
        super().__init__()
        self.ghosts: list[list] = []      # [pixmap, age_seconds]
        self.strength = 0.0
        # [v2.43.58] V48 #4: kick-driven self-ghost so a still image in
        # FX viewing also reads as echoing (same 0.9 rad/s rotation and
        # zoom feel as the GPU history pass).
        self.kick_env = 0.0
        self.ghost_angle = 0.0
        self.setTransformationMode(Qt.TransformationMode.SmoothTransformation)

    def push(self, pixmap: QPixmap, cap: int = 3) -> None:
        if pixmap.isNull():
            return
        self.ghosts.append([QPixmap(pixmap), 0.0])
        del self.ghosts[:-cap]

    def clear_history(self) -> None:
        self.ghosts.clear()

    def paint(self, painter: QPainter, option, widget=None) -> None:
        source = self.pixmap()
        # [v2.43.58] V48 #4: do not require switch ghosts - the kick
        # self-ghost below must also paint on a still image.
        if source.isNull() or self.strength <= 0.001:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        target = QRectF(0, 0, source.width(), source.height())
        for ghost, age in self.ghosts:
            if ghost.isNull():
                continue
            alpha = self.strength * max(
                0.0, 1.0 - age / self.GHOST_LIFE_S) * 0.62
            if alpha <= 0.01:
                continue
            painter.setOpacity(alpha)
            painter.drawPixmap(target, ghost, QRectF(ghost.rect()))
        # [v2.43.58] V48 #4: the current frame itself, slightly zoomed
        # and offset by the kick envelope - visible on a still image.
        kick = max(0.0, min(1.0, float(getattr(self, "kick_env", 0.0))))
        if kick > 0.01:
            alpha = self.strength * kick * 0.45
            if alpha > 0.01:
                short = max(1.0, min(source.width(), source.height()))
                dx = math.cos(self.ghost_angle) * short * 0.012 * kick
                dy = math.sin(self.ghost_angle) * short * 0.012 * kick
                painter.save()
                painter.translate(target.center())
                painter.scale(1.0 + 0.012 * kick, 1.0 + 0.012 * kick)
                painter.translate(-target.center().x() + dx,
                                  -target.center().y() + dy)
                painter.setOpacity(alpha)
                painter.drawPixmap(target, source, QRectF(source.rect()))
                painter.restore()
        painter.restore()


class _GlowParticleItem(QGraphicsItem):
    """[v2.43.36] レーザースイープ風の光る粒子。
    外側は色のソフトグロー + 中心は白く芯、加算合成。CPU フォールバック用。
    """

    _GLOW_PAD = 0.9

    def __init__(self) -> None:
        super().__init__()
        self._size = 1.0
        self._color = QColor(255, 255, 255)
        self._shape = "dot"
        self.setOpacity(1.0)

    def set_size(self, size: float) -> None:
        size = max(0.5, float(size))
        if size != self._size:
            self._size = size
            self.prepareGeometryChange()

    def set_color(self, color: QColor) -> None:
        self._color = QColor(color)

    def set_shape(self, shape: str) -> None:
        self._shape = shape if shape in ("dot", "confetti", "spark") else "dot"

    def boundingRect(self) -> QRectF:
        r = self._size * 0.5 + self._size * self._GLOW_PAD
        return QRectF(-r, -r, r * 2.0, r * 2.0)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        r = max(0.5, self._size * 0.5)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        if self._shape == "confetti":
            # [v2.43.46] V32: a small rotating paper rectangle.
            painter.setBrush(self._color)
            painter.drawRect(QRectF(-r * 1.1, -r * 0.55, r * 2.2, r * 1.1))
            painter.restore()
            return
        if self._shape == "spark":
            # [v2.43.49] V38 J: thin streak along +x (item rotation aligns
            # it with the velocity) with a white-hot head.
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            length = r * 3.2
            grad = QLinearGradient(-length, 0.0, r, 0.0)
            grad.setColorAt(0.0, QColor(self._color.red(), self._color.green(),
                                        self._color.blue(), 0))
            grad.setColorAt(0.7, QColor(self._color.red(), self._color.green(),
                                        self._color.blue(), 200))
            grad.setColorAt(1.0, QColor(255, 252, 240, 255))
            pen = QPen(QBrush(grad), max(1.0, r * 0.35))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawLine(QPointF(-length, 0.0), QPointF(r, 0.0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 252, 240, 255))
            painter.drawEllipse(QPointF(r * 0.6, 0.0), r * 0.45, r * 0.45)
            painter.restore()
            return
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        color = QColor(self._color)
        # 外側グロー（色）
        for steps, scale, alpha in ((2, 2.2, 45), (1, 1.5, 70)):
            glow = QColor(color)
            glow.setAlpha(alpha)
            painter.setBrush(glow)
            painter.drawEllipse(QPointF(0.0, 0.0), r * scale, r * scale)
        # 白芯（レーザーコアと同じ 205,252,255）
        painter.setBrush(QColor(205, 252, 255, 225))
        painter.drawEllipse(QPointF(0.0, 0.0), max(0.6, r * 0.55), max(0.6, r * 0.55))
        # 芯の色（元色を少し足す）
        tint = QColor(color); tint.setAlpha(150)
        painter.setBrush(tint)
        painter.drawEllipse(QPointF(0.0, 0.0), max(0.5, r * 0.3), max(0.5, r * 0.3))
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
        self._source_identity = ""
        self._neon_key = ""
        self._neon_loader = None
        self._presentation = QRectF()
        self._fitted = QRectF()
        self._image_scale = 1.0
        self._view_scale = 1.0
        self._context = EffectContext(snapshot=AudioSnapshot())
        self._disposed = False
        self._visuals_suspended = False
        self._items: list[QGraphicsItem] = []
        self._elapsed = 0.0
        self._rng = random.Random(0x484D56)
        self._particle_spawn_seq = 0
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
        self._laser_angle = 0.0
        self._palette_index = 0
        self._last_beat_index = -1
        self._last_bar_index = -1
        self._last_section = HmvSection.NORMAL
        self._previous_onset = 0.0
        self._previous_low = 0.0
        self._last_fallback_kick = -1.0
        self._last_onset_kick = -1.0
        self._last_kick_trigger_s = -1.0
        self._last_kick_beat_index = -2
        self._fallback_kick_armed = True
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
        self._outline_alpha = QImage()
        self._outline_indices = None
        self._outline_hue_shift = -1
        self._neon_outline_enabled = True
        self._neon_glow_enabled = True
        self._readability_guard = 1.0
        self._beat_pulse_scale = 1.0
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
        self._source_visible = True
        self._distortion_item = self._track(
            _DistortionItem(), "hmv.distortion_ripple", 1.0)
        self._glitch_item = self._track(_GlitchItem(), "hmv.rgb_glitch", 2.0)
        self._tint_item = self._track(
            QGraphicsRectItem(), "hmv.color_rotation", 3.0)
        self._tint_item.setPen(Qt.PenStyle.NoPen)
        self._spectrum_item = self._track(_SpectrumItem(), "hmv.spectrum", 4.0)
        self._tunnel_item = self._track(_TunnelItem(), "hmv.warp_tunnel", 5.0)
        self._laser_item = self._track(_LaserItem(), "hmv.laser_sweep", 6.0)
        self._line_ripple_item = self._track(
            _LineRippleItem(), "hmv.line_ripple", 7.0)
        # [v2.43.46] V32: shared procedural items.
        self._vj_overlay = self._track(_VjOverlayItem(), "hmv.vj_overlay", 8.0)
        self._vj_transform = self._track(_VjTransformItem(), "hmv.vj_transform", 8.5)
        self._echo_item = self._track(_EchoItem(), "hmv.motion_echo", 8.7)
        self._flare_states: list = []
        self._outline_item = self._track(
            QGraphicsPixmapItem(), "hmv.outline", 9.0)
        self._outline_item.setTransformationMode(
            Qt.TransformationMode.SmoothTransformation)
        self._glow_item = self._track(
            QGraphicsPixmapItem(), "hmv.glow", 10.0)
        self._glow_item.setTransformationMode(
            Qt.TransformationMode.SmoothTransformation)
        # [v2.43.42] V26 #1：広がって消える輪郭エコー（プール、最大2〜3重）
        self._outline_echoes: list = []   # [start_time, item]
        self._outline_echo_pool: list = []
        self._flash_item = self._track(
            QGraphicsRectItem(), "hmv.flash", 12.0)
        self._flash_item.setPen(Qt.PenStyle.NoPen)
        self._flash_item.setBrush(QColor(214, 246, 255))

    def set_source_pixmap(self, pixmap: QPixmap | None,
                          presentation_rect: QRectF | QRect | None = None,
                          cache_key: str | None = None) -> None:
        if self._disposed:
            return
        # [v2.43.49] V38 G: remember the outgoing image so motion_echo
        # can show it as a fading full-size ghost after the switch.
        _prev_display = (QPixmap(self._display)
                         if not self._display.isNull() else None)
        _prev_key = self._display.cacheKey() if _prev_display is not None else None
        self.reset()
        self._source = QPixmap(pixmap) if pixmap is not None and not pixmap.isNull() else QPixmap()
        self._source_identity = str(cache_key or "")
        if presentation_rect is not None:
            self._presentation = QRectF(presentation_rect).normalized()
            self._recycle_transients()
        self._rebuild_source()
        if (_prev_display is not None and not self._display.isNull()
                and self._display.cacheKey() != _prev_key):
            self._echo_pending = _prev_display

    def set_presentation_rect(self, rect: QRectF | QRect) -> None:
        if self._disposed:
            return
        value = QRectF(rect)
        self._presentation = value.normalized()
        self._recycle_transients()
        self._rebuild_source()

    def set_neon_enabled(self, outline: bool, glow: bool) -> None:
        outline = bool(outline)
        glow = bool(glow)
        if self._disposed or (outline == self._neon_outline_enabled
                              and glow == self._neon_glow_enabled):
            return
        self._neon_outline_enabled = outline
        self._neon_glow_enabled = glow
        if not self._source.isNull() and not self._presentation.isEmpty():
            self._rebuild_source()

    def set_source_visible(self, visible: bool) -> None:
        if self._disposed:
            return
        self._source_visible = bool(visible)
        if self._source_visible:
            self._source_item.show()
        else:
            self._source_item.hide()

    def set_visuals_suspended(self, suspended: bool) -> None:
        if self._disposed:
            return
        value = bool(suspended)
        if value == self._visuals_suspended:
            return
        self._visuals_suspended = value
        if value:
            self._recycle_transients()
            self._hide_all_effects()
        else:
            self.reset()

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
        if self._disposed or self._visuals_suspended:
            return
        origin_changed = context.pulse_origin != self._context.pulse_origin
        self._context = context
        dt = max(0.0, float(dt_ms)) / 1000.0
        event_list = tuple(events or ())
        active = {
            key: bool(context.effect_enabled(key)
                      and key in _IMPLEMENTED_KEYS
                      and context.scaled_strength(key) > 0.0)
            for key in _IMPLEMENTED_KEYS
        }
        # [v2.43.49] V38 I: time_stop freeze. The hold runs on a real
        # clock (always advancing); while held, _elapsed and every
        # effect dt stand still, so the whole frame visibly stops and
        # then resumes. Cooldown 6 s from the trigger, as before.
        self._tstop_clock = getattr(self, "_tstop_clock", 0.0) + dt
        self._tstop_held = None
        if active.get("time_stop"):
            snap0 = context.snapshot
            if (snap0.is_drop
                    and self._tstop_clock
                    - getattr(self, "_tstop_last_start", -10.0) > 6.0):
                self._tstop_last_start = self._tstop_clock
                self._tstop_start = self._tstop_clock
                self._tstop_dur = max(
                    0.7, min(2.0, 120.0 / max(60.0, snap0.bpm or 120.0)))
            held0 = self._tstop_clock - getattr(self, "_tstop_start", -10.0)
            if held0 < getattr(self, "_tstop_dur", 0.0):
                self._tstop_held = held0
        dt_eff = 0.0 if self._tstop_held is not None else dt
        if dt_eff > 0.0:
            self._elapsed += dt
        visual_count = sum(active.values())
        drop = context.snapshot.drop_intensity
        guard = 1.0 / (1.0 + 0.10 * max(0, visual_count - 4))
        if visual_count >= 8:
            guard *= 1.0 - 0.18 * drop
        self._readability_guard = _clamp(guard, 0.80, 1.0)
        self._process_events(context, event_list, dt_eff, active)
        if self._source.isNull() or self._fitted.isEmpty():
            self._hide_all_effects()
            return
        if origin_changed:
            self._layout_items()
        self._update_image_transform(active)
        self._update_neon(context, active)
        self._update_ripples(active, dt_eff)
        self._update_distortion(active, dt_eff)
        self._update_glitch(context, active, dt_eff)
        self._update_spectrum(context, active, dt_eff)
        self._update_particles(context, active, dt_eff)
        self._update_laser(context, active, dt_eff)
        self._update_line_ripple(context, active, dt_eff)
        self._update_tunnel(context, active, dt_eff)
        self._update_flash(active)
        self._update_v32(context, active, dt_eff)

    def _response(self, key: str) -> float:
        if not self._context.effect_enabled(key):
            return 0.0
        return 1.0 - math.exp(-3.0 * self._context.scaled_strength(key))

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

        if context.suppress_beat_events:
            strengths[MusicEventKind.BEAT] = 0.0
            strengths[MusicEventKind.DOWNBEAT] = 0.0
        beat_index = snapshot.beat_index
        bar_index = snapshot.bar_index
        beat_changed = beat_index >= 0 and beat_index != self._last_beat_index
        bar_changed = bar_index >= 0 and bar_index != self._last_bar_index
        if (snapshot.playing and beat_changed and not context.suppress_beat_events
                and not (strengths[MusicEventKind.BEAT]
                         or strengths[MusicEventKind.DOWNBEAT])):
            strengths[MusicEventKind.BEAT] = max(0.55, snapshot.beat)
            if bar_changed or beat_index % 4 == 0:
                strengths[MusicEventKind.DOWNBEAT] = max(0.7, snapshot.beat)
        if (snapshot.playing and bar_changed and not context.suppress_beat_events
                and not strengths[MusicEventKind.DOWNBEAT]):
            strengths[MusicEventKind.DOWNBEAT] = max(0.65, snapshot.beat)
        if snapshot.is_drop and self._last_section is not HmvSection.DROP:
            strengths[MusicEventKind.DROP] = max(
                strengths[MusicEventKind.DROP], 0.75 + snapshot.drop_intensity * 0.25)

        low = max(snapshot.sub_bass, snapshot.bass)
        same_beat = (snapshot.beat_index >= 0
                     and snapshot.beat_index == self._last_kick_beat_index)
        if low < 0.20:
            self._fallback_kick_armed = True
        if strengths[MusicEventKind.KICK] > 0:
            self._fallback_kick_armed = False
        elif strengths[MusicEventKind.ONSET] >= 0.30:
            self._last_onset_kick = self._elapsed
            self._fallback_kick_armed = False
        elif (snapshot.playing and self._fallback_kick_armed
              and not context.beat_pulse_active and not same_beat):
            onset_kick = (snapshot.onset > max(0.30, self._previous_onset + 0.08)
                          and low > 0.26)
            bass_kick = low > max(0.42, self._previous_low + 0.12)
            if ((onset_kick or bass_kick)
                    and self._elapsed - self._last_fallback_kick > 0.18
                    and self._elapsed - self._last_onset_kick > 0.18):
                strengths[MusicEventKind.KICK] = _clamp(low * 0.65 + snapshot.onset * 0.35)
                self._last_fallback_kick = self._elapsed
                self._fallback_kick_armed = False

        kick = strengths[MusicEventKind.KICK]
        onset = strengths[MusicEventKind.ONSET]
        # Mirror of GpuFxAdapter: KICK is never delayed or suppressed; the
        # ONSET-as-kick merge is limited to one pulse per beat.
        if (onset >= 0.30
                and not same_beat
                and self._elapsed - self._last_kick_trigger_s
                >= _KICK_ONSET_REFRACTORY_S):
            kick = max(kick, onset)
        if kick > 0.0:
            self._last_kick_trigger_s = self._elapsed
            if beat_index >= 0:
                self._last_kick_beat_index = beat_index
        beat = strengths[MusicEventKind.BEAT]
        downbeat = strengths[MusicEventKind.DOWNBEAT]
        drop_event = strengths[MusicEventKind.DROP]
        bar = max(downbeat, drop_event)
        self._kick_env = max(self._kick_env * math.exp(-dt / 0.12), kick)
        beat_phase = (snapshot.beat * math.exp(-snapshot.beat_phase * 5.0)
                      if snapshot.playing and not context.suppress_beat_events else 0.0)
        bar_phase = (snapshot.beat * math.exp(-snapshot.bar_phase * 5.0)
                     if snapshot.playing and not context.suppress_beat_events else 0.0)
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
        # [v2.43.46] V32: confetti on kicks/downbeats, sparks on transients.
        if active.get("confetti", False) and max(kick, downbeat) > 0.0:
            self._spawn_particles(max(kick, downbeat), burst=True, kind="confetti")
        if active.get("spark_shower", False) and max(onset, kick, drop_event) > 0.0:
            self._spawn_particles(max(onset, kick, drop_event), burst=True, kind="spark")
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
        # [v2.43.37] fitted サイズは整数だが原点が float のままだと、通常表示と比べて
        # 半ピクセルずれ、パリティによっては右下へ約1ドット見えていた。原点 x/y を
        # デバイスピクセル整数へスナップし、通常表示の配置と一致させる。
        _origin_x = self._presentation.center().x() - fitted_size.width() * 0.5
        _origin_y = self._presentation.center().y() - fitted_size.height() * 0.5
        self._fitted = QRectF(
            round(_origin_x), round(_origin_y),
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
        self._prepare_neon_assets()
        self._layout_items()
        if self._source_visible:
            self._source_item.show()
        else:
            self._source_item.hide()

    def _prepare_neon_assets(self) -> None:
        self._neon_key = ""
        self._disconnect_neon_loader()
        self._outline_pixmaps = ()
        self._glow_pixmaps = ()
        self._outline_item.setPixmap(QPixmap())
        self._glow_item.setPixmap(QPixmap())
        if self._display.isNull() or not (self._neon_outline_enabled or self._neon_glow_enabled):
            return
        if not self._source_identity:
            self._outline_pixmaps, self._glow_pixmaps = self._build_neon_pixmaps()
            self._apply_neon_assets(self._outline_pixmaps, self._glow_pixmaps)
            return
        key = neon_asset_key(
            self._source_identity, self._source.size(), self._presentation,
            self._neon_outline_enabled, self._neon_glow_enabled,
        )
        self._neon_key = key
        cached = _neon_cache_get(key)
        if cached is not None:
            self._apply_neon_images(*cached)
            return
        self._neon_loader = _start_neon_loader(
            self._display.toImage(), self._source_identity, self._presentation,
            self._neon_outline_enabled, self._neon_glow_enabled,
            self._on_neon_assets_ready,
        )

    def _disconnect_neon_loader(self) -> None:
        loader = self._neon_loader
        self._neon_loader = None
        if loader is not None:
            try:
                loader.ready.disconnect(self._on_neon_assets_ready)
            except (RuntimeError, TypeError):
                pass

    def _on_neon_assets_ready(self, key: str, outlines, glows) -> None:
        self._neon_loader = None
        if self._disposed or key != self._neon_key:
            return
        self._apply_neon_images(outlines, glows)

    def _apply_neon_images(self, outlines, glows) -> None:
        self._apply_neon_assets(
            tuple(QPixmap.fromImage(image) for image in outlines),
            tuple(QPixmap.fromImage(image) for image in glows),
        )

    def _apply_neon_assets(self, outlines, glows) -> None:
        self._outline_pixmaps = tuple(outlines)
        self._glow_pixmaps = tuple(glows)
        # [v2.43.55] V45 #4: the outline alpha is the source for the
        # continuous hue tint (the loader output stays untouched).
        self._outline_alpha = QImage()
        self._outline_indices = None
        self._outline_hue_shift = -1
        if self._outline_pixmaps:
            self._outline_alpha = self._outline_pixmaps[0].toImage().convertToFormat(
                QImage.Format.Format_Alpha8)
            self._outline_indices = _mask_hue_indices(self._outline_alpha)
            self._outline_item.setPixmap(self._outline_pixmaps[0])
        if self._glow_pixmaps:
            self._glow_item.setPixmap(self._glow_pixmaps[0])

    def _outline_pixmap_at(self, shift: int) -> QPixmap:
        mask = self._outline_alpha
        indices = self._outline_indices
        if mask is None or indices is None or mask.isNull():
            return QPixmap()
        height, width = mask.height(), mask.width()
        colors = _HUE_LUT[(indices + shift) % _HUE_LUT_SIZE]
        alpha = np.frombuffer(mask.bits(), dtype=np.uint8).reshape(
            height, mask.bytesPerLine())[:, :width]
        pixels = np.empty((height, width, 4), dtype=np.uint8)
        pixels[..., :3] = colors
        pixels[..., 3] = alpha
        image = QImage(pixels.data, width, height, pixels.strides[0],
                       QImage.Format.Format_RGBA8888).copy()
        return QPixmap.fromImage(image)

    def _build_neon_pixmaps(self) -> tuple[tuple[QPixmap, ...], tuple[QPixmap, ...]]:
        image = self._display.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        mask = _neon_mask(image)
        width, height = mask.width(), mask.height()
        outlines = (_tint_mask_series(mask, 0.96)
                    if self._neon_outline_enabled else ())
        glows = ()
        if self._neon_glow_enabled:
            radius = max(4, min(14, round(min(width, height) * 0.030)))
            glow = _amplify_alpha(_blur_alpha(mask, radius), 12.0)
            glows = _tint_mask_series(glow, 0.90)
        return outlines, glows

    def _layout_items(self) -> None:
        if self._display.isNull():
            return
        top_left = self._fitted.topLeft()
        origin = QPointF(*pulse_origin_xy(
            self._display.width(), self._display.height(), self._context.pulse_origin))
        pos = top_left + QPointF(
            origin.x() * (self._image_scale - 1.0),
            origin.y() * (self._image_scale - 1.0),
        )
        for item in (self._source_item, self._distortion_item, self._glitch_item,
                     self._outline_item, self._glow_item):
            item.setTransformOriginPoint(origin)
            item.setPos(pos)
            item.setScale(self._image_scale)
        size = QSize(max(1, round(self._fitted.width())),
                     max(1, round(self._fitted.height())))
        self._spectrum_item.set_size(size)
        self._spectrum_item.setPos(top_left)
        self._laser_item.set_size(size)
        self._laser_item.setPos(top_left)
        self._line_ripple_item.set_size(size)
        self._line_ripple_item.setPos(top_left)
        self._vj_overlay.set_size(size)
        self._vj_overlay.setPos(top_left)
        for item in (self._vj_transform, self._echo_item):
            item.setPos(top_left)
            item.setScale(self._image_scale)
        self._tunnel_item.set_size(size)
        self._tunnel_item.setPos(top_left)
        self._tint_item.setRect(self._fitted)
        self._flash_item.setRect(self._fitted)

    def set_beat_pulse_scale(self, scale: float) -> None:
        self._beat_pulse_scale = max(1.0, min(1.10, float(scale)))
        if not self._visuals_suspended and not self._display.isNull():
            self._update_image_transform({
                key: bool(self._context.effect_enabled(key)) for key in _IMPLEMENTED_KEYS
            })

    def beat_pulse_scale(self) -> float:
        return self._beat_pulse_scale

    def _update_image_transform(self, active: dict[str, bool]) -> None:
        kick_scale = (min(0.10, 0.080 * self._response("kick_pulse") * self._kick_env)
                      if active["kick_pulse"] else 0.0)
        beat_envelope = max(self._beat_env, self._bar_env * 0.6)
        beat_scale = (min(0.08, 0.060 * self._response("beat_zoom") * beat_envelope)
                      if active["beat_zoom"] else 0.0)
        if self._context.suppress_beat_zoom and active["kick_pulse"]:
            beat_scale = 0.0
        factor = min(
            _MAX_IMAGE_SCALE,
            (1.0 + kick_scale + beat_scale) * self._beat_pulse_scale,
        )
        for item in (self._source_item, self._distortion_item, self._glitch_item,
                     self._outline_item, self._glow_item):
            item.setScale(self._image_scale * factor)

    def _update_outline_echoes(self, active: dict[str, bool]) -> None:
        # [v2.43.42] V26 #1：強い拍で輪郭コピー 1.0→1.06〜1.12 拡大 + 0.5〜0.9秒フェード（最大3重）
        now = self._elapsed   # エフェクト内部時計（time未import）
        if not active.get("outline") or not self._outline_item.isVisible():
            for _s, _it in self._outline_echoes:
                _it.hide()
                self._outline_echo_pool.append(_it)
            self._outline_echoes = []
            return
        if active.get("outline") and self._outline_pixmaps and self._outline_item.isVisible() and (
                self._bar_env > 0.5 or self._beat_env > 0.8):
            if not self._outline_echoes or (now - self._outline_echoes[-1][0]) > 0.25:
                if len(self._outline_echoes) < 3:
                    if self._outline_echo_pool:
                        item = self._outline_echo_pool.pop()
                    else:
                        item = QGraphicsPixmapItem()
                        item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
                        item.setZValue(9.5)
                        self._scene.addItem(item)
                        # [v2.43.54] V44 M23: 生成物を管理下に置き、dispose で
                        # シーンから確実に取り除く（reset では隠してプールへ戻す）。
                        self._items.append(item)
                    item.setPixmap(self._outline_item.pixmap())
                    item.setPos(self._outline_item.pos())
                    item.setScale(self._outline_item.scale())
                    item.setTransformOriginPoint(self._outline_item.transformOriginPoint())
                    item.show()
                    self._outline_echoes.append([now, item])
        alive = []
        for start, item in self._outline_echoes:
            progress = (now - start) / 0.7
            if progress >= 1.0:
                item.hide(); self._outline_echo_pool.append(item)
                continue
            grow = 1.0 + 0.09 * progress
            item.setScale(self._outline_item.scale() * grow)
            item.setOpacity(max(0.0, 1.0 - progress) * 0.8)
            alive.append([start, item])
        self._outline_echoes = alive

    def _update_neon(self, context: EffectContext, active: dict[str, bool]) -> None:
        snapshot = context.snapshot
        # [v2.43.55] V45 #4: continuous outline hue, full circle in 10 s
        # (shared phase/speed with the GPU path via contracts.outline_hue).
        if self._outline_indices is not None:
            shift = int(outline_hue(self._elapsed) * (_HUE_LUT_SIZE - 1))
            if shift != self._outline_hue_shift:
                self._outline_hue_shift = shift
                self._outline_item.setPixmap(self._outline_pixmap_at(shift))
        if self._glow_pixmaps:
            _gpalette = int(self._elapsed / 24.0 * len(self._glow_pixmaps)) % len(self._glow_pixmaps)
            if self._glow_item.pixmap().cacheKey() != self._glow_pixmaps[_gpalette].cacheKey():
                self._glow_item.setPixmap(self._glow_pixmaps[_gpalette])
        if active["outline"] and self._outline_pixmaps:
            # [v2.43.46] V31 #2: no floor. Silent frames fade to 0; the
            # peak (<=0.88), beat rise and echo are unchanged.
            opacity = min(0.88, (0.36 * snapshot.energy
                                 + 0.12 * self._beat_env)
                          * self._response("outline")
                          * self._readability_guard)
            self._outline_item.setOpacity(opacity)
            self._outline_item.setVisible(opacity > 0.002)
        else:
            self._outline_item.hide()
        if active["glow"] and self._glow_pixmaps:
            # [v2.43.41] V26 #2：4〜8秒呼吸 + 色相ドリフト + 拍併用
            # [v2.43.46] V31 #1: the base was too low to be visible on
            # mid-tone photos; weight the music terms much higher while
            # keeping a small always-on base (the glow settles in silence).
            _breath = 0.9 + 0.1 * math.sin(math.tau * self._elapsed / 6.0)
            opacity = min(0.95, (0.03 + 0.62 * snapshot.bass + 0.33 * snapshot.mid)
                          * self._response("glow") * self._readability_guard * _breath)
            self._glow_item.setOpacity(opacity)
            self._glow_item.setScale(self._image_scale * _breath)
            _gpalette = int(self._elapsed / 24.0 * len(self._glow_pixmaps)) % len(self._glow_pixmaps)
            self._glow_item.setPixmap(self._glow_pixmaps[_gpalette])
            self._glow_item.show()
        else:
            self._glow_item.hide()
        if active["color_rotation"]:
            opacity = min(0.45, 0.30 * self._response("color_rotation")
                          * (snapshot.energy + self._bar_env * 0.5)
                          * self._readability_guard)
            self._tint_item.setBrush(_neon_color(self._palette_index / 4.0))
            self._tint_item.setOpacity(opacity)
            self._tint_item.setVisible(opacity > 0.002)
        else:
            self._tint_item.hide()
        # [v2.43.42] V26 #1：広がって消える輪郭エコー（outline 表示後に更新）
        self._update_outline_echoes(active)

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
        if len(states) >= (6 if shockwave else 8):
            return
        pool = self._shock_pool if shockwave else self._line_pool
        item = self._take_ellipse(
            "hmv.bass_shockwave" if shockwave else "hmv.line_ripple",
            8.0 if shockwave else 7.0, pool,
        )
        # [v2.43.49] V38 K: shockwave hue rotates per beat (was 0.12).
        _beat0 = int(getattr(self._context.snapshot, "beat_index", 0)) \
            if self._context is not None else 0
        color = _neon_color((0.12 + _beat0 * 0.137) % 1.0) if shockwave \
            else _neon_color(0.58)
        short = max(1.0, min(self._fitted.width(), self._fitted.height()))
        pen = QPen(color, short * (0.0093 if shockwave else 0.0072))
        pen.setCosmetic(True)
        item.setPen(pen)
        item.setPos(self._fitted.center())
        states.append(_Ripple(item, 0.0, 0.72 if shockwave else 0.88,
                              strength, shockwave))
        if len(states) < (6 if shockwave else 8):
            companion = self._take_ellipse(
                "hmv.bass_shockwave" if shockwave else "hmv.line_ripple",
                8.0 if shockwave else 7.0, pool)
            companion.setPen(pen)
            companion.setPos(self._fitted.center())
            states.append(_Ripple(companion, 0.0, 0.72 if shockwave else 0.88,
                                  strength * 0.45, shockwave, 0.035))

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
                                    + progress * (0.62 if shockwave else 0.82)
                                    + state.radius_offset)
                state.item.setRect(QRectF(-radius, -radius, radius * 2, radius * 2))
                opacity = ((1.0 - progress) ** 1.4 * state.strength
                           * self._response(key) * self._readability_guard
                           * (0.95 if shockwave else 1.0))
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
            self._display.width() * 0.030,
            self._display.width() * 0.022 * self._response("distortion_ripple")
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
        # [v2.43.55] V45 #3: the level supply must not depend on spectrum being
        # enabled - audio_ring consumes the same levels and the two effects are
        # never selected together. spectrum's own visuals stay gated below.
        supply = active["spectrum"] or active["audio_ring"]
        if supply and (dt <= 0.0 or not self._spectrum_was_active):
            self._spectrum_levels = [0.0] * SPECTRUM_BIN_COUNT
        measured = len(snapshot.spectrum) == SPECTRUM_BIN_COUNT
        for index in range(SPECTRUM_BIN_COUNT):
            if measured:
                target = snapshot.spectrum[index]
            else:
                position = index / (SPECTRUM_BIN_COUNT - 1)
                if position < 0.45:
                    level = snapshot.sub_bass * (1.0 - position * 0.35) + snapshot.bass * 0.45
                elif position < 0.80:
                    level = snapshot.mid * (0.82 + 0.18 * math.sin(position * math.pi))
                else:
                    level = snapshot.high * 0.88 + snapshot.onset * 0.12
                shape = 0.52 + 0.48 * math.sin(position * math.pi) ** 0.7
                modulation = 0.84 + 0.16 * math.sin(self._elapsed * 5.0 + index * 1.71)
                target = _clamp((level * shape + snapshot.rms * 0.10) * modulation)
            if not supply:
                target = 0.0
            tau = 0.055 if target > self._spectrum_levels[index] else 0.16
            blend = 1.0 if dt <= 0.0 and supply else 1.0 - math.exp(-dt / tau)
            self._spectrum_levels[index] += (target - self._spectrum_levels[index]) * blend
        self._spectrum_was_active = supply
        self._spectrum_item.levels = tuple(self._spectrum_levels)
        self._spectrum_item.setOpacity(min(0.68, self._response("spectrum")   # [v2.43.55] V45 #1
                                           * self._readability_guard))
        self._spectrum_item.setVisible(active["spectrum"]
                                       and max(self._spectrum_levels) > 0.01)

    def _spawn_particles(self, strength: float, burst: bool,
                         kind: str | None = None) -> None:
        if len(self._particles) >= _MAX_PARTICLES:
            return
        spawn_kind = kind or ("burst" if burst else "ambient")
        key = {"burst": "particle_burst", "ambient": "particles",
               "confetti": "confetti", "spark": "spark_shower"}[spawn_kind]
        response = self._response(key)
        count = min(_MAX_PARTICLES - len(self._particles),
                    max(2, round((28 if burst else 16) * (0.55 + response)
                                 * self._readability_guard)))
        minimum = min(self._fitted.width(), self._fitted.height())
        # [v2.43.38] 出現ごとに中心点を変える。端を避け、中央 70%×70% からランダム。
        fw = max(1.0, self._fitted.width())
        fh = max(1.0, self._fitted.height())
        ox = self._fitted.left() + fw * (0.15 + self._rng.random() * 0.70)
        oy = self._fitted.top() + fh * (0.15 + self._rng.random() * 0.70)
        for _ in range(count):
            if self._particle_pool:
                item = self._particle_pool.pop()
            else:
                item = self._track(
                    _GlowParticleItem(),
                    "hmv.particle_burst" if burst else "hmv.particles", 11.0)
            self._particle_spawn_seq += 1
            item.setZValue(11.0 + (self._particle_spawn_seq % 512) * 0.0001)
            if spawn_kind == "confetti":
                # [v2.43.58] V48 #3: spawn just above the top edge. The
                # GPU adapter's center-relative y=-0.52..-0.55 is only
                # 0.02-0.05 short-side units above the edge; in these
                # top-relative scene coordinates that is the offset to
                # use. Life 2.2-3.4 s gives ~90% median fall distance.
                x = self._fitted.left() + self._rng.random() * fw
                y = self._fitted.top() - minimum * self._rng.uniform(0.02, 0.05)
                vx = (self._rng.random() - 0.5) * minimum * 0.25
                vy = minimum * self._rng.uniform(0.07, 0.21)
                gravity = minimum * 0.135
                size = max(2.0, minimum * self._rng.uniform(0.010, 0.020) / self._view_scale)
                life = self._rng.uniform(2.2, 3.4)
                color = _neon_color(self._rng.random())
                item.set_shape("confetti")
                spin = self._rng.uniform(-6.0, 6.0)
            elif spawn_kind == "spark":
                # [v2.43.49] V38 J: warm sparks shower DOWN from the top
                # band as thin streaks - fast, gravity-pulled, twinkling.
                # Ambient particles drift radially in neon hues; sparks
                # must read completely differently.
                x = self._fitted.left() + self._rng.random() * fw
                y = self._fitted.top() + self._rng.random() * fh * 0.28
                vx = (self._rng.random() - 0.5) * minimum * 0.12
                vy = minimum * self._rng.uniform(0.45, 0.95)
                gravity = minimum * 0.55
                size = max(1.2, minimum * self._rng.uniform(0.004, 0.009) / self._view_scale)
                life = self._rng.uniform(0.5, 1.1)
                roll = self._rng.random()
                color = (QColor(255, 238, 199) if roll < 0.4
                         else QColor(255, 204, 128) if roll < 0.75
                         else QColor(255, 158, 71))
                item.set_shape("spark")
                spin = 0.0
            else:
                angle = self._rng.uniform(0.0, math.tau)
                radius = minimum * self._rng.uniform(0.08, 0.24)
                speed = minimum * self._rng.uniform(0.32, 0.72) * (1.25 if burst else 0.65)
                size = max(1.2, minimum * self._rng.uniform(0.012, 0.026)
                           * (1.15 if burst else 0.85) / self._view_scale)
                color = _neon_color(self._rng.random())
                x = ox + math.cos(angle) * radius
                y = oy + math.sin(angle) * radius
                vx = math.cos(angle) * speed
                vy = math.sin(angle) * speed
                gravity = minimum * (0.05 if burst else 0.015)
                life = self._rng.uniform(0.55, 1.05 if burst else 0.75)
                item.set_shape("dot")
                spin = 0.0
            item.setData(0, f"hmv.{key}")
            item.set_color(color)          # [v2.43.36] レーザー風グロー+白芯
            item.set_size(size)
            item.setPos(x, y)
            item.show()
            self._particles.append(_Particle(
                item, spawn_kind, 0.0, life, x, y, vx, vy, gravity, strength,
                spin,
            ))

    def _update_particles(
        self, context: EffectContext, active: dict[str, bool], dt: float,
    ) -> None:
        for particle in list(self._particles):
            key = {"burst": "particle_burst", "ambient": "particles",
                   "confetti": "confetti", "spark": "spark_shower"}.get(
                       particle.kind, "particles")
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
            if particle.spin:
                particle.item.setRotation(particle.spin * particle.age * 57.2958)
            opacity = _clamp(
                (1.0 - progress) ** 1.3 * particle.strength
                * self._response(key) * self._readability_guard)
            if particle.kind == "spark":
                # [v2.43.49] V38 J: align the streak with the falling
                # velocity and twinkle hard (unlike the soft drift).
                vy_now = particle.vy + particle.gravity * particle.age
                particle.item.setRotation(
                    math.degrees(math.atan2(vy_now, particle.vx)))
                twinkle = 0.5 + 0.5 * abs(math.sin(
                    particle.age * 27.0 + particle.x * 0.013))
                opacity *= 0.35 + 0.65 * twinkle
            particle.item.setOpacity(opacity)

    def _retire_particle(self, particle: _Particle) -> None:
        particle.item.hide()
        self._particle_pool.append(particle.item)
        self._particles.remove(particle)

    def _update_laser(self, context: EffectContext, active: dict[str, bool], dt: float) -> None:
        snapshot = context.snapshot
        # [v2.43.58] V48 #7: radial beams from contracts (same geometry
        # as the GPU path); centers re-placed per bar, rotation is
        # continuous in elapsed time.
        _bar = snapshot.bar_index if snapshot.playing else 0
        self._laser_item.beams = laser_radial_beams(self._elapsed, _bar)
        self._laser_item.beam_color = _neon_color((self._elapsed * 0.05) % 1.0)
        self._laser_item.phase = self._laser_phase
        self._laser_item.angle = getattr(self, "_laser_angle", 0.0)
        opacity = (self._response("laser_sweep")
                   * (0.35 + snapshot.energy * 0.45 + self._laser_pulse * 0.35)
                   * self._readability_guard)
        self._laser_item.setOpacity(_clamp(opacity, 0.0, 0.90))
        self._laser_item.setVisible(active["laser_sweep"]
                                    and (snapshot.playing or snapshot.energy > 0.02))

    def _update_line_ripple(self, context: EffectContext,
                            active: dict[str, bool], dt: float) -> None:
        # [v2.43.46] V32 #1: flowing neon lines (SAMPLE_line_ripple).
        item = self._line_ripple_item
        visible = active["line_ripple"] and not self._fitted.isEmpty()
        item.setVisible(visible)
        if not visible:
            item.strength = 0.0
            self._line_env = 0.0
            return
        snapshot = context.snapshot
        item.phase = self._elapsed * 0.85
        item.energy = min(1.0, 0.25 + snapshot.mid * 0.42 + snapshot.high * 0.33)
        # [v2.43.48] V37 #3: audio envelope with a 0.30 s release. In silence
        # the lines fade out completely instead of leaving a ghost at the
        # 0.06 floor (the residual measured 23% of the loud frame).
        audio = min(1.0, snapshot.mid * 0.6 + snapshot.high * 0.4)
        self._line_env = max(audio, getattr(self, "_line_env", 0.0)
                             * math.exp(-max(0.0, float(dt)) / 0.30))
        item.strength = min(
            1.0, self._response("line_ripple") * self._readability_guard
            * self._line_env)
        item.update()

    def _update_v32(self, context: EffectContext, active: dict[str, bool],
                    dt: float) -> None:
        """[v2.43.46] V32 #2: the fifteen new effects (CPU side)."""
        snapshot = context.snapshot
        beat = int(snapshot.beat_index) if snapshot.playing else 0
        guard = self._readability_guard
        # ---- image-transform item (one at a time; transient shock first)
        transform = self._vj_transform
        transform.setPixmap(self._display)
        transform.phase = self._elapsed
        transform.segments = (4.0, 6.0, 8.0)[beat % 3]
        transform_key = None
        for key, name in (("beat_shock", "shock"),
                          ("liquid_metal", "metal"),
                          ("pixel_sort", "psort"),
                          ("color_liquid", "colorliq")):
            if active[key]:
                transform.mode = name
                transform_key = key
                break
        else:
            transform.mode = ""
        transform.strength = (self._response(transform_key) * guard
                              if transform_key else 0.0)
        if transform_key == "beat_shock":
            transform.strength *= self._kick_env
        transform.setVisible(bool(transform_key) and transform.strength > 0.001)
        transform.update()

        # ---- procedural overlay
        overlay = self._vj_overlay
        overlay.phase = self._elapsed
        overlay.beat = beat
        overlay.energy = min(1.0, 0.25 + snapshot.mid * 0.42 + snapshot.high * 0.33)
        overlay_key = None
        for key, name in (("moving_light", "moving_light"),
                          ("laser_curtain", "curtain"),
                          ("flare_burst", "flare"),
                          ("wireframe_space", "wireframe"),
                          ("plasma_burst", "plasma"),
                          ("audio_ring", "audio_ring"),
                          ("time_stop", "time_stop")):
            if active[key]:
                overlay.mode = name
                overlay_key = key
                break
        else:
            overlay.mode = ""
        overlay.strength = (self._response(overlay_key) * guard
                            if overlay_key else 0.0)
        overlay.extras = ()
        if overlay.mode == "moving_light":
            overlay.extras = (2 + beat % 3,)
        elif overlay.mode == "flare":
            if not hasattr(self, "_flare_last"):
                self._flare_last = -10.0
            if ((snapshot.drop_intensity > 0.5 or self._bar_env > 0.8)
                    and self._elapsed - self._flare_last > 0.4):
                self._flare_last = self._elapsed
                self._flare_states.append(
                    [self._rng.uniform(0.15, 0.85), self._rng.uniform(0.15, 0.85), 0.0])
            self._flare_states = [s for s in self._flare_states if s[2] + dt < 1.2]
            for state in self._flare_states:
                state[2] += dt
            overlay.extras = tuple(
                (x, y, 0.10 + 0.10 * (1.0 - age / 1.2), 1.0 - age / 1.2)
                for x, y, age in self._flare_states)
            overlay.strength *= min(1.0, 0.3 + len(self._flare_states) * 0.3)
        elif overlay.mode == "audio_ring":
            overlay.extras = tuple(self._spectrum_levels)
        elif overlay.mode == "plasma":
            overlay.strength *= 0.4 + 0.6 * self._kick_env
        elif overlay.mode == "time_stop":
            # [v2.43.49] V38 I: trigger/hold live in update() (real
            # clock); here we only shape the envelope from _tstop_held.
            held = getattr(self, "_tstop_held", None)
            if held is None:
                overlay.strength = 0.0
            else:
                dur0 = max(0.1, getattr(self, "_tstop_dur", 1.0))
                env0 = min(1.0, held / 0.15) * max(
                    0.0, min(1.0, (dur0 - held) / 0.25))
                overlay.phase = held
                overlay.strength *= env0
        overlay.setVisible(bool(overlay.mode) and overlay.strength > 0.001)
        overlay.update()

        # ---- motion_echo: previous-image ghosts (V38 G). G5: the trail
        # is not wiped per beat; only a DROP resets it, 1.6 s cooldown.
        echo = self._echo_item
        echo.setPixmap(self._display)
        # [v2.43.58] V48 #4: composite coefficient lowered together with
        # the longer GPU tail; kick ghost keeps stills visible.
        echo.kick_env = getattr(self, "_kick_env", 0.0)
        echo.ghost_angle = self._elapsed * 0.9
        if active["motion_echo"]:
            echo.strength = self._response("motion_echo") * guard * 0.55
            drop_now = (snapshot.is_drop
                        and self._elapsed - getattr(self, "_echo_last_reset", -10.0) > 1.6)
            if drop_now:
                echo.clear_history()
                self._echo_last_reset = self._elapsed
            else:
                pending = getattr(self, "_echo_pending", None)
                if pending is not None:
                    echo.ghosts.append([pending, 0.0])
                    del echo.ghosts[:-2]
                    self._echo_pending = None
                for ghost in echo.ghosts:
                    ghost[1] += dt
                echo.ghosts = [g for g in echo.ghosts
                               if g[1] < _EchoItem.GHOST_LIFE_S]
            echo.setVisible(True)
            echo.update()
        else:
            echo.strength = 0.0
            echo.setVisible(False)
            echo.clear_history()
            self._echo_pending = None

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
        opacity = (0.28 + snapshot.bass * 0.30 + self._bar_env * 0.20)
        self._tunnel_item.setOpacity(_clamp(opacity, 0.0, 0.80))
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
        # [v2.43.54] V44 M22/M23: 生成される全エフェクトアイテムを隠す。
        # （_source_item は _source_visible で別管理のため除外する）
        for item in self._items:
            if item is not self._source_item:
                item.hide()
        for _s, _it in self._outline_echoes:
            _it.hide()
            if _it not in self._outline_echo_pool:
                self._outline_echo_pool.append(_it)
        self._outline_echoes = []

    def reset(self) -> None:
        if self._disposed:
            return
        self._elapsed = 0.0
        self._rng.seed(0x484D56)
        self._particle_spawn_seq = 0
        self._kick_env = self._beat_env = self._bar_env = 0.0
        self._laser_pulse = self._glitch_burst = self._glitch_level = 0.0
        self._flash_env = 0.0
        self._last_flash_time = -1.0
        self._glitch_phase = 0.0
        self._tunnel_phase = 0.0
        self._laser_phase = 0.12
        self._laser_angle = 0.0
        self._palette_index = 0
        self._last_beat_index = self._last_bar_index = -1
        self._last_section = HmvSection.NORMAL
        self._previous_onset = self._previous_low = 0.0
        self._last_fallback_kick = -1.0
        self._last_onset_kick = -1.0
        self._last_kick_trigger_s = -1.0
        self._last_kick_beat_index = -2
        self._fallback_kick_armed = True
        # [v2.43.49] V38 I/G: freeze + echo-ghost state reset.
        self._tstop_clock = 0.0
        self._tstop_start = -10.0
        self._tstop_last_start = -10.0
        self._tstop_dur = 0.0
        self._tstop_held = None
        self._echo_pending = None
        self._spectrum_levels = [0.0] * 24
        self._spectrum_was_active = False
        self._readability_guard = 1.0
        self._beat_pulse_scale = 1.0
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
        self._neon_key = ""
        self._disconnect_neon_loader()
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

