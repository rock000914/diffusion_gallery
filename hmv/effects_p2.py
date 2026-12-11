from __future__ import annotations

import math

from PIL import Image, ImageFilter
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath,
                           QPen, QPixmap, QRadialGradient, QTransform)
from PySide6.QtWidgets import (QGraphicsEllipseItem, QGraphicsItem, QGraphicsPathItem,
                               QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsScene)

from .contracts import EffectContext, MusicEvent, MusicEventKind, spotlight_cones


_MAX_RENDER_EDGE = 896


def _channel_pixmap(source: QPixmap, color: QColor) -> QPixmap:
    result = QPixmap(source.size())
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.drawPixmap(0, 0, source)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(result.rect(), color)
    painter.end()
    return result


def _aura_pixmap(source: QPixmap, color: QColor) -> QPixmap:
    image = source.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = image.width(), image.height()
    if width <= 0 or height <= 0:
        return QPixmap()
    pixels = image.bits()
    row_bytes = image.bytesPerLine()
    rgba = Image.frombytes(
        "RGBA", (width, height),
        b"".join(bytes(pixels[y * row_bytes:(y + 1) * row_bytes])[:width * 4]
                 for y in range(height)),
    )
    alpha = rgba.getchannel("A").filter(ImageFilter.GaussianBlur(max(3.0, min(width, height) * 0.035)))
    alpha = alpha.point(lambda value: min(255, int(value * 1.8)))
    layer = Image.new("RGBA", (width, height), color.getRgb()[:3] + (0,))
    layer.putalpha(alpha)
    buffer = bytearray(layer.tobytes())
    aura = QImage(buffer, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()
    return QPixmap.fromImage(aura)


def _hash01(a: float, b: float) -> float:
    x = math.sin(a * 127.1 + b * 311.7) * 43758.5453
    return x - math.floor(x)


class _ScanlineItem(QGraphicsItem):
    """[v2.43.58] V48 #6: scanline bands painted per line so the
    constant micro-noise (per-line flicker + faint block grain) matches
    the GPU shader. The noise is a function of (line, time-quantum)
    only - identical with or without kick events; color stays fixed
    cyan (38,220,255) at base alpha 80."""

    def __init__(self) -> None:
        super().__init__()
        self._rect = QRectF()
        self.pitch = 0.0
        self.offset = 0.0
        self.time_q = 0

    def set_pattern(self, rect: QRectF, pitch: float, offset: float,
                    time_q: int) -> None:
        changed = (rect != self._rect or abs(pitch - self.pitch) > 1e-9
                   or abs(offset - self.offset) > 1e-9 or time_q != self.time_q)
        self._rect = QRectF(rect)
        self.pitch = float(pitch)
        self.offset = float(offset)
        self.time_q = int(time_q)
        if changed:
            self.prepareGeometryChange()
            self.update()

    def boundingRect(self) -> QRectF:
        return QRectF(self._rect)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        rect = self._rect
        pitch = self.pitch
        if pitch <= 0.0 or rect.isEmpty():
            return
        painter.save()
        painter.setClipRect(rect)
        painter.setPen(Qt.PenStyle.NoPen)
        line_h = pitch * 0.46
        y = rect.top() - pitch + self.offset
        line_seq = -1
        block_w = 24.0
        while y < rect.bottom():
            line_seq += 1
            band_top = y + pitch * 0.54
            clipped_top = max(band_top, rect.top())
            clipped_bottom = min(band_top + line_h, rect.bottom())
            if clipped_bottom > clipped_top:
                flick = 0.82 + 0.36 * _hash01(line_seq * 3.7, self.time_q * 9.1)
                base_alpha = 80.0 * flick
                bx = rect.left()
                block = 0
                while bx < rect.right():
                    bw = min(block_w, rect.right() - bx)
                    grain = _hash01(block * 1.3 + line_seq * 7.7,
                                    self.time_q * 3.3)
                    alpha = int(max(0, min(255, base_alpha * (0.85 + 0.30 * grain))))
                    painter.fillRect(QRectF(bx, clipped_top, bw,
                                            clipped_bottom - clipped_top),
                                     QColor(38, 220, 255, alpha))
                    bx += block_w
                    block += 1
            y += pitch
        painter.restore()


def _smoke_sprite(size: int = 112, seed: int = 0x5A17E) -> QPixmap:
    """[v2.43.49] V38 A: lobed smoke puff for the CPU path.

    The V31 sprite was one smooth radial gradient - it read as a soft
    flash, not smoke. This sprite sums ~18 offset gaussian lobes with a
    radial falloff, so the alpha has internal density variation and an
    irregular, billowing silhouette. Rotated/scaled instances vary it.
    """
    import random as _random

    rng = _random.Random(seed)
    lobes = []
    for _ in range(18):
        ang = rng.uniform(0.0, math.tau)
        dist = rng.uniform(0.0, 0.30) * size
        lobes.append((size * 0.5 + math.cos(ang) * dist,
                      size * 0.5 + math.sin(ang) * dist,
                      rng.uniform(0.16, 0.34) * size,
                      rng.uniform(0.5, 1.0)))
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    centre = size * 0.5
    for y in range(size):
        vy = (y - centre) / centre
        for x in range(size):
            vx = (x - centre) / centre
            fall = max(0.0, 1.0 - (vx * vx + vy * vy))
            if fall <= 0.0:
                continue
            dens = 0.0
            for lx, ly, lr, lw in lobes:
                dx = (x - lx) / lr
                dy = (y - ly) / lr
                dens += lw * math.exp(-(dx * dx + dy * dy))
            dens /= 4.5
            alpha = int(215 * (min(1.0, dens) ** 1.35) * (fall ** 0.55))
            if alpha <= 2:
                continue
            shade = 0.86 + 0.14 * (1.0 - y / max(1.0, size))
            image.setPixelColor(x, y, QColor(int(208 * shade),
                                             int(214 * shade),
                                             int(228 * shade), alpha))
    return QPixmap.fromImage(image)


class _SplitItem(QGraphicsItem):
    """[v2.43.46] V31 #5 screen_split (CPU): the fitted frame re-tiled as
    mirrored halves/quadrants with a beat-scaled offset - the painter
    counterpart of the DISPLACE_FRAG split remap."""

    def __init__(self) -> None:
        super().__init__()
        self._pixmap = QPixmap()
        self.mode = 0
        self.offset = 0.0
        self.strength = 0.0

    def set_frame(self, pixmap: QPixmap) -> None:
        if pixmap.cacheKey() != self._pixmap.cacheKey():
            self.prepareGeometryChange()
            self._pixmap = QPixmap(pixmap)

    def boundingRect(self) -> QRectF:
        return QRectF(0.0, 0.0, max(1, self._pixmap.width()),
                      max(1, self._pixmap.height()))

    def paint(self, painter: QPainter, option, widget=None) -> None:
        if self._pixmap.isNull() or self.strength <= 0.001:
            return
        w = float(self._pixmap.width())
        h = float(self._pixmap.height())
        target = QRectF(0.0, 0.0, w, h)
        source = QRectF(self._pixmap.rect())
        off = self.offset * min(w, h)
        painter.save()
        painter.setClipRect(self.boundingRect())
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if self.mode == 0:
            pieces = ((QRectF(0, 0, w / 2, h), False, False),
                      (QRectF(w / 2, 0, w / 2, h), True, False))
        elif self.mode == 1:
            pieces = ((QRectF(0, 0, w, h / 2), False, False),
                      (QRectF(0, h / 2, w, h / 2), False, True))
        elif self.mode == 2:
            pieces = ((QRectF(0, 0, w / 2, h / 2), False, False),
                      (QRectF(w / 2, 0, w / 2, h / 2), True, False),
                      (QRectF(0, h / 2, w / 2, h / 2), False, True),
                      (QRectF(w / 2, h / 2, w / 2, h / 2), True, True))
        else:
            pieces = ((QRectF(0, 0, w / 2, h / 2), False, False),
                      (QRectF(w / 2, 0, w / 2, h / 2), True, True),
                      (QRectF(0, h / 2, w / 2, h / 2), True, True),
                      (QRectF(w / 2, h / 2, w / 2, h / 2), False, False))
        for index, (piece, flip_x, flip_y) in enumerate(pieces):
            painter.save()
            painter.setClipRect(piece, Qt.ClipOperation.IntersectClip)
            dx = off if index % 2 == 0 else -off
            dy = off if index < 2 else -off
            center = piece.center()
            painter.translate(center.x() + dx, center.y() + dy)
            painter.scale(-1.0 if flip_x else 1.0, -1.0 if flip_y else 1.0)
            painter.translate(-center.x(), -center.y())
            painter.drawPixmap(target, self._pixmap, source)
            painter.restore()
        painter.restore()


class P2EffectRenderer:
    def __init__(self, scene: QGraphicsScene) -> None:
        self._scene = scene
        self._disposed = False
        self._visuals_suspended = False
        self._source = QPixmap()
        self._display = QPixmap()
        self._display_pos = QPointF()
        self._display_scale = 1.0
        self._rect = QRectF()
        self._channels_ready = False
        self._aura_ready = False
        self._view_scale = 1.0
        self._elapsed = 0.0
        self._arc_energy = 0.0
        self._flash_energy = 0.0
        self._ring = QGraphicsEllipseItem()
        self._ring_inner = QGraphicsEllipseItem()
        # [v2.43.58] V48 #5: up to 3 arcs (core + glow item each).
        self._arc_items = tuple(QGraphicsPathItem() for _ in range(3))
        self._arc_glow_items = tuple(QGraphicsPathItem() for _ in range(3))
        self._arc = self._arc_items[0]
        self._arc_glow = self._arc_glow_items[0]
        self._arc_lines_cpu: list = []     # (y, angle, delay, seed) x3
        self._arc_age_cpu = 99.0
        self._prism_items = tuple(QGraphicsPixmapItem() for _ in range(3))
        self._vortex = QGraphicsPathItem()
        self._scanline_item = _ScanlineItem()
        self._scanline_pitch = 0.0
        self._aura = QGraphicsPixmapItem()
        self._flash = QGraphicsRectItem()
        # [v2.43.46] V31 #4: up to 3 spotlight cones, each with its own path.
        self._spotlight_items = tuple(QGraphicsPathItem() for _ in range(3))
        # [v2.43.46] V31 #5/#6: screen split + smoke sprites.
        self._split_item = _SplitItem()
        # [v2.43.53] V43 #1: スプライトは遅延生成（_ensure_smoke_sprite）。
        self._smoke_sprite = QPixmap()
        self._smoke_items = tuple(QGraphicsPixmapItem() for _ in range(16))
        self._smoke_particles: list[dict] = []
        self._items = (
            self._split_item, self._ring, self._ring_inner, *self._arc_items,
            *self._prism_items, self._vortex, self._scanline_item,
            *self._smoke_items, self._aura, self._flash,
            *self._spotlight_items,
            *self._arc_glow_items,
        )
        for index, item in enumerate(self._items):
            item.setZValue(40.0 + index * 0.1)
            item.hide()
            scene.addItem(item)
        self._split_item.setZValue(39.2)   # above the photo, below the overlays
        self._ring.setPen(QPen(QColor(38, 220, 255), 2.0))
        self._ring_inner.setPen(QPen(QColor(241, 45, 135), 1.2))
        for _arc_item in self._arc_items:
            _arc_item.setPen(QPen(QColor(90, 235, 255), 1.6))
        self._vortex.setPen(QPen(QColor(177, 74, 255), 1.3))
        self._aura.setZValue(39.0)
        self._flash.setZValue(70.0)
        self._flash.setPen(Qt.PenStyle.NoPen)
        self._flash.setBrush(QColor(225, 245, 255))
        self._flash.setRect(QRectF(0, 0, 1, 1))

    @property
    def view_scale(self) -> float:
        return self._view_scale

    def set_source_pixmap(self, pixmap: QPixmap, presentation_rect: QRectF) -> None:
        if self._disposed:
            return
        self.reset()
        self._source = QPixmap(pixmap)
        self._rect = QRectF(presentation_rect)
        self._channels_ready = False
        self._aura_ready = False
        for item in (*self._prism_items, self._aura):
            item.setPixmap(QPixmap())
        if self._source.isNull() or self._rect.isEmpty():
            self._source = QPixmap()
            self._display = QPixmap()
            self._display_pos = QPointF()
            self._display_scale = 1.0
            for item in (*self._prism_items, self._aura):
                item.setScale(1.0)
            return
        presentation_size = self._source.size().scaled(
            QSize(max(1, round(self._rect.width())), max(1, round(self._rect.height()))),
            Qt.AspectRatioMode.KeepAspectRatio,
        )
        render_scale = min(1.0, _MAX_RENDER_EDGE / max(presentation_size.width(),
                                                       presentation_size.height(), 1))
        size = QSize(max(1, round(presentation_size.width() * render_scale)),
                     max(1, round(presentation_size.height() * render_scale)))
        self._display = self._source.scaled(
            size, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._source = QPixmap()
        self._display_scale = presentation_size.width() / max(1, self._display.width())
        self._display_pos = self._rect.center() - QPointF(presentation_size.width() / 2.0,
                                                          presentation_size.height() / 2.0)
        for item in self._prism_items:
            item.setPos(self._display_pos)
            item.setScale(self._display_scale)
            item.setZValue(52.0)
        self._aura.setTransformOriginPoint(QPointF(self._display.width() / 2.0,
                                                   self._display.height() / 2.0))
        self._aura.setPos(self._rect.center() - QPointF(self._display.width() / 2.0,
                                                        self._display.height() / 2.0))
        self._aura.setScale(self._display_scale)
        self._flash.setRect(self._rect)
        self._apply_pen_widths()

    def _apply_pen_widths(self) -> None:
        short = max(1.0, min(self._rect.width(), self._rect.height()))
        self._ring.setPen(QPen(QColor(38, 220, 255), max(2.0, short * 0.0083)))
        self._ring_inner.setPen(QPen(QColor(241, 45, 135), max(1.2, short * 0.0050)))
        for _arc_item in self._arc_items:
            _arc_item.setPen(QPen(QColor(90, 235, 255), max(1.6, short * 0.0074)))
        for _arc_glow_item in self._arc_glow_items:
            _arc_glow_item.setPen(QPen(QColor(90, 235, 255, 60), max(4.8, short * 0.0222)))
        self._vortex.setPen(QPen(QColor(177, 74, 255), max(1.3, short * 0.0056)))

    def _update_scanlines(self, context: EffectContext, strength: float) -> None:
        # [v2.43.58] V48 #6: pitch short*0.012, readable scroll speed
        # (0.025+0.02*high heights/s, same formula as the GPU adapter),
        # fixed cyan, no kick reaction - the micro-noise lives in the
        # item's paint and depends on elapsed time only.
        active = context.effect_enabled("scanline") and strength > 0.0 and not self._rect.isEmpty()
        if not active:
            self._scanline_item.hide()
            return
        short = max(1.0, min(self._rect.width(), self._rect.height()))
        pitch = max(4.0, short * 0.012)
        self._scanline_pitch = pitch
        speed = self._rect.height() * (0.025 + context.snapshot.high * 0.02)
        offset = (self._elapsed * speed) % pitch
        self._scanline_item.set_pattern(
            self._rect, pitch, offset, int(self._elapsed * 10.0))
        self._scanline_item.setOpacity(min(0.85, (0.26 + context.snapshot.high * 0.45) * strength))
        self._scanline_item.show()

    def _ensure_channels(self) -> None:
        if self._channels_ready or self._display.isNull():
            return
        colors = (QColor(255, 45, 105), QColor(35, 245, 255), QColor(185, 85, 255))
        for item, color in zip(self._prism_items, colors):
            item.setPixmap(_channel_pixmap(self._display, color))
        self._channels_ready = True

    def _ensure_aura(self) -> None:
        if self._aura_ready or self._display.isNull():
            return
        self._aura.setPixmap(_aura_pixmap(self._display, QColor(255, 255, 255)))
        self._aura_ready = True
        # [v2.43.54] V44 M27: 色の量子化キャッシュも無効化する。
        self._aura_color_hue = -1

    def _apply_aura_color(self, context) -> None:
        # [v2.43.40] オーラ色がゆっくり変化（固定色 `_AURA_COLOR` をやめる）。
        # [v2.43.54] V44 M27: 全画像の再生成（ぼかし含む）を毎フレーム行わず、
        # 白ベースのα形状をキャッシュして色相を6°刻みに量子化し、変化した
        # ときだけ安い SourceIn ティントで付け替える。
        if self._display.isNull() or not self._aura_ready:
            return
        hue = int((self._elapsed * 30.0) % 360.0)
        qhue = (hue // 6) * 6
        if qhue == getattr(self, "_aura_color_hue", -1):
            return
        self._aura_color_hue = qhue
        color = QColor.fromHsv(qhue, 200, 255)
        self._aura.setPixmap(_channel_pixmap(self._aura.pixmap(), color))

    def set_visuals_suspended(self, suspended: bool) -> None:
        if self._disposed:
            return
        value = bool(suspended)
        if value == self._visuals_suspended:
            return
        self._visuals_suspended = value
        self.reset()

    def update(self, context: EffectContext, events: tuple[MusicEvent, ...] = (),
               dt_ms: float = 16.0) -> None:
        if self._disposed or self._visuals_suspended:
            return
        dt = max(0.0, min(100.0, float(dt_ms))) / 1000.0
        self._elapsed += dt
        beat_event = any(event.kind in {MusicEventKind.BEAT, MusicEventKind.DOWNBEAT,
                                        MusicEventKind.KICK} for event in events)
        kick_event = any(event.kind == MusicEventKind.KICK for event in events)
        onset_event = any(event.kind in {MusicEventKind.ONSET, MusicEventKind.DROP} for event in events)
        if beat_event:
            self._flash_energy = 1.0
        if onset_event:
            self._arc_energy = 1.0
        self._arc_energy *= math.exp(-dt * 7.0)
        # [v2.43.58] V48 #5: three arcs per ignition with staggered
        # delays (0 / 0.06 / 0.12 s), regenerated on beats/onsets like
        # the single arc before.
        self._arc_age_cpu = getattr(self, "_arc_age_cpu", 99.0) + dt
        if beat_event or onset_event or not getattr(self, "_arc_lines_cpu", None):
            import random as _r
            _base_y = _r.uniform(0.30, 0.70)
            self._arc_lines_cpu = []
            for _off, _delay in ((-0.16, 0.0), (0.0, 0.06), (0.16, 0.12)):
                _y = min(0.88, max(0.12, _base_y + _off + _r.uniform(-0.05, 0.05)))
                self._arc_lines_cpu.append(
                    (_y, _r.uniform(-0.2618, 0.2618), _delay, _r.random()))
            self._arc_age_cpu = 0.0
            self._arc_y = self._arc_lines_cpu[1][0]
            self._arc_angle = self._arc_lines_cpu[1][1]
        self._flash_energy *= math.exp(-dt * 10.0)
        snapshot = context.snapshot
        strength = {key: context.scaled_strength(key) for key in (
            "energy_ring", "electric_arc", "prism_distortion", "vortex",
            "scanline", "energy_aura", "beat_flash", "screen_split", "smoke")}
        self._update_ring(context, strength["energy_ring"], beat_event)
        self._update_arc(context, strength["electric_arc"])
        self._update_prism(context, strength["prism_distortion"], onset_event)
        self._update_vortex(context, strength["vortex"], dt)
        self._update_scanlines(context, strength["scanline"])
        self._update_aura(context, strength["energy_aura"])
        self._update_flash(context, strength["beat_flash"])
        self._update_spotlight(context, context.scaled_strength("spotlight_laser"), dt)   # [v2.43.38]
        self._update_split(context, strength["screen_split"])
        self._update_smoke(context, strength["smoke"], kick_event, dt)
        if not snapshot.playing and context.intensity > 0.0:
            for item in (*self._arc_items, *self._arc_glow_items, *self._prism_items, self._vortex):
                item.setOpacity(item.opacity() * 0.85)

    def _update_ring(self, context: EffectContext, strength: float, beat_event: bool) -> None:
        visible = context.effect_enabled("energy_ring") and strength > 0.0 and not self._rect.isEmpty()
        self._ring.setVisible(visible)
        self._ring_inner.setVisible(visible)
        if not visible:
            return
        # [v2.43.49] V38 K: ring hues rotate slowly per beat (0.53 = cyan).
        _hue = (0.53 + int(context.snapshot.beat_index) * 0.021) % 1.0
        _short = max(1.0, min(self._rect.width(), self._rect.height()))
        self._ring.setPen(QPen(QColor.fromHsvF(_hue, 0.85, 1.0),
                               max(1.6, _short * 0.006)))
        self._ring_inner.setPen(QPen(QColor.fromHsvF((_hue + 0.5) % 1.0, 0.85, 1.0),
                                     max(1.2, _short * 0.004)))
        pulse = max(context.snapshot.beat, context.snapshot.drop_intensity)
        radius = min(self._rect.width(), self._rect.height()) * (0.20 + pulse * 0.16)
        self._ring.setRect(QRectF(self._rect.center().x() - radius,
                                  self._rect.center().y() - radius, radius * 2, radius * 2))
        inner = radius * (0.72 + context.snapshot.high * 0.12)
        self._ring_inner.setRect(QRectF(self._rect.center().x() - inner,
                                        self._rect.center().y() - inner,
                                        inner * 2, inner * 2))
        opacity = min(0.95, (0.30 + pulse * 0.60) * strength)
        self._ring.setOpacity(opacity)
        self._ring_inner.setOpacity(opacity * 0.72)
        if beat_event:
            self._ring.setRotation((self._ring.rotation() + 8.0) % 360.0)

    def _update_arc(self, context: EffectContext, strength: float) -> None:
        # [v2.43.58] V48 #5: draw up to 3 arcs, each with its own y /
        # angle / seed and staggered ignition energy (mirrors the GPU
        # adapter's arc_lines relative energies).
        visible = context.effect_enabled("electric_arc") and strength > 0.0 and not self._rect.isEmpty()
        for _item in (*self._arc_items, *self._arc_glow_items):
            _item.setVisible(False)
        if not visible:
            return
        _short2 = max(1.0, min(self._rect.width(), self._rect.height()))
        age = getattr(self, "_arc_age_cpu", 99.0)
        lines = getattr(self, "_arc_lines_cpu", [])
        for idx, (arc_y, arc_angle, delay, seed) in enumerate(lines[:3]):
            if age < delay:
                continue
            energy_i = math.exp(-7.0 * max(0.0, age - delay))
            if energy_i <= 0.02:
                continue
            # [v2.43.49] V38 K: arc drifts between blue-white and violet.
            _ahue = (0.53 + 0.10 * math.sin(self._elapsed * 0.8 + seed * 2.1)
                     + energy_i * 0.05) % 1.0
            _acol = QColor.fromHsvF(_ahue, 0.72, 1.0)
            core_item = self._arc_items[idx]
            glow_item = self._arc_glow_items[idx]
            core_item.setPen(QPen(_acol, max(1.4, _short2 * 0.0074)))
            _gcol = QColor(_acol.red(), _acol.green(), _acol.blue(), 90)
            glow_item.setPen(QPen(_gcol, max(3.0, _short2 * 0.0222)))
            path = QPainterPath()
            points = 18
            base_y = self._rect.top() + self._rect.height() * arc_y
            for index in range(points):
                ratio = index / (points - 1)
                x = self._rect.left() + self._rect.width() * ratio
                # [v2.43.43] FIX_PROMPT_V28 #1：角度符号を GPU 版に合わせる（-tan）
                y = base_y - math.tan(arc_angle) * (ratio - 0.5) * self._rect.width()
                y += math.sin(ratio * math.tau * 2.0 + self._elapsed * 19.0 + seed * 17.0) * 9.0
                y += math.sin(index * 4.7 + self._elapsed * 31.0 + seed * 29.0) * 13.0 * energy_i
                if index == 0:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)
            core_item.setPath(path)
            glow_item.setPath(path)
            opacity = min(0.90, energy_i * strength)
            core_item.setOpacity(opacity)
            glow_item.setOpacity(opacity)
            core_item.setVisible(True)
            glow_item.setVisible(True)

    def _update_prism(self, context: EffectContext, strength: float, triggered: bool) -> None:
        active = context.effect_enabled("prism_distortion") and strength > 0.0 and not self._rect.isEmpty()
        if active:
            self._ensure_channels()
        amount = max(context.snapshot.onset, context.snapshot.high * 0.55,
                     1.0 if triggered else 0.0)
        for index, item in enumerate(self._prism_items):
            item.setVisible(active and amount > 0.08)
            if not item.isVisible():
                continue
            direction = -1.0 if index == 0 else 1.0
            offset = direction * (2.0 + 18.0 * amount) * (index + 1) * min(3.6, strength)   # [v2.43.38] 1.6〜2倍
            item.setPos(self._display_pos + QPointF(offset, 0))
            item.setOpacity(min(0.55, amount * 0.68 * strength))

    def _update_vortex(self, context: EffectContext, strength: float, dt: float) -> None:
        visible = context.effect_enabled("vortex") and strength > 0.0 and not self._rect.isEmpty()
        self._vortex.setVisible(visible)
        if not visible:
            return
        center = self._rect.center()
        radius = min(self._rect.width(), self._rect.height()) * 0.46
        path = QPainterPath()
        for arm in range(7):
            for step in range(25):
                ratio = step / 24.0
                angle = ratio * math.pi * 2.2 + arm * math.tau / 7.0 + self._elapsed * 1.7
                r = radius * (0.18 + ratio * 0.82)
                point = center + QPointF(math.cos(angle) * r, math.sin(angle) * r)
                if step == 0:
                    path.moveTo(point)
                else:
                    path.lineTo(point)
        self._vortex.setPath(path)
        self._vortex.setOpacity(min(0.80, (0.22 + context.snapshot.mid * 0.45) * strength))

    def _update_aura(self, context: EffectContext, strength: float) -> None:
        # [v2.43.40] energy_aura: 色ゆっくり変化 + 常時表示（V25 #6）。
        # [v2.43.54] V44 M27: 無効・強度0のフレームでは生成も tint もしない。
        on = context.effect_enabled("energy_aura")
        if not on or strength <= 0.0:
            self._aura.setVisible(False)
            return
        self._ensure_aura()
        if self._aura.pixmap().isNull():
            self._aura.setVisible(False)
            return
        self._apply_aura_color(context)
        # 常時表示は _hmv_render_snapshot で enabled+strength を底上げ済み。
        pulse = 1.0 + context.snapshot.bass * 0.025 * min(2.0, strength)
        self._aura.setScale(self._display_scale * pulse)
        opacity = min(0.75, (0.14 + context.snapshot.bass * 0.45) * strength)
        self._aura.setOpacity(opacity)
        self._aura.setVisible(True)

    def _update_spotlight(self, context: EffectContext, strength: float, dt: float) -> None:
        # [v2.43.46] V31 #4: 2-3 cones aiming from an edge source at a drifting
        # focus point on the image (direction: top/bottom/both). The geometry
        # comes from contracts.spotlight_cones so CPU and GPU match exactly.
        visible = (context.effect_enabled("spotlight_laser") and strength > 0.0
                   and not self._rect.isEmpty())
        for item in self._spotlight_items:
            item.setVisible(visible)
        if not visible:
            return
        w = max(1.0, self._rect.width()); h = max(1.0, self._rect.height())
        left = self._rect.left(); top = self._rect.top()
        snap = context.snapshot
        beat = snap.beat_index if snap.playing else 0
        cones = spotlight_cones(self._elapsed, beat, context.spotlight_direction)
        color = QColor.fromHsv(int(((self._elapsed * 0.15 + beat * 0.1) % 1.0) * 360.0), 200, 255)
        opacity = min(0.85, 0.55 * strength)
        for item, (sx, sy, fx, fy) in zip(self._spotlight_items, cones):
            src = QPointF(left + sx * w, top + sy * h)
            foc = QPointF(left + fx * w, top + fy * h)
            axis = foc - src
            length = max(1.0, math.hypot(axis.x(), axis.y()))
            ux, uy = axis.x() / length, axis.y() / length
            base = src + QPointF(ux * length * 1.10, uy * length * 1.10)
            half = max(6.0, length * 0.16)
            px, py = -uy, ux
            path = QPainterPath()
            path.moveTo(src)
            path.lineTo(base + QPointF(px * half, py * half))
            path.lineTo(base - QPointF(px * half, py * half))
            path.closeSubpath()
            gradient = QLinearGradient(src, base)
            head = QColor(color.red(), color.green(), color.blue(), 165)
            tail = QColor(color.red(), color.green(), color.blue(), 0)
            gradient.setColorAt(0.0, head)
            gradient.setColorAt(0.35, QColor(color.red(), color.green(), color.blue(), 110))
            gradient.setColorAt(1.0, tail)
            item.setPen(Qt.PenStyle.NoPen)
            item.setBrush(QBrush(gradient))
            item.setPath(path)
            item.setOpacity(opacity)

    def _update_split(self, context: EffectContext, strength: float) -> None:
        # [v2.43.46] V31 #5: per-beat split pattern + beat-phase offset.
        visible = (context.effect_enabled("screen_split") and strength > 0.0
                   and not self._rect.isEmpty() and not self._display.isNull())
        self._split_item.setVisible(visible)
        if not visible:
            self._split_item.strength = 0.0
            return
        snapshot = context.snapshot
        beat = int(snapshot.beat_index) if snapshot.playing else int(self._elapsed)
        amount = min(1.0, 0.35 + 0.65 * min(1.0, strength))
        self._split_item.set_frame(self._display)
        self._split_item.setPos(self._display_pos)
        self._split_item.setScale(self._display_scale)
        self._split_item.mode = beat % 4
        self._split_item.offset = (0.030 * math.sin(math.pi * snapshot.beat_phase)
                                   * amount)
        self._split_item.strength = amount
        self._split_item.setOpacity(1.0)   # reset() zeroes item opacity
        self._split_item.update()

    def _ensure_smoke_sprite(self) -> None:
        """スモーク用スプライトを必要になった時点で1回だけ生成する。"""
        if not self._smoke_sprite.isNull():
            return
        # [v2.43.55] V45 #5: three lobe variants instead of one duplicated puff.
        self._smoke_sprites = tuple(_smoke_sprite(seed=0x5A17E + index * 977)
                                    for index in range(3))
        self._smoke_sprite = self._smoke_sprites[0]
        for item in self._smoke_items:
            item.setPixmap(self._smoke_sprite)

    def _update_smoke(self, context: EffectContext, strength: float,
                      kick_event: bool, dt: float) -> None:
        # [v2.43.46] V31 #6: burst puffs rise from the bottom edge on kicks;
        # drift puffs float around and persist in silence. Opacity is capped
        # per puff so the photo stays readable.
        visible = (context.effect_enabled("smoke") and strength > 0.0
                   and not self._rect.isEmpty())
        if not visible:
            for item in self._smoke_items:
                item.hide()
            self._smoke_particles.clear()
            return
        # [v2.43.53] V43 #1: スプライト生成（112px 全画素ループで約120ms）は
        # 実際にスモークを使う瞬間まで遅延する。FullViewer を開くだけでは走らない。
        self._ensure_smoke_sprite()
        mode = context.smoke_mode
        amount = min(1.5, strength)
        w = max(1.0, self._rect.width()); h = max(1.0, self._rect.height())
        import random as _random
        # [v2.43.49] V38 A: denser, larger, longer-lived puffs with sway
        # and rotation; peak opacity raised so the smoke body is visible
        # (was a faint 0.10 flash-like veil).
        if kick_event and mode in ("burst", "both"):
            count = int(5 + 7 * min(1.0, amount))
            for _ in range(count):
                if len(self._smoke_particles) >= len(self._smoke_items):
                    break
                self._smoke_particles.append({
                    "x": _random.random() * w,
                    "y": h * (0.94 + 0.06 * _random.random()),
                    "vx": (_random.random() - 0.5) * 0.04 * w,
                    # [v2.43.55] V45 #5: slow drift (4-10% of the height/s)
                    "vy": (0.04 + 0.06 * _random.random()) * h,
                    "age": 0.0,
                    "life": 4.0 + 4.0 * _random.random(),
                    "size": 0.16 + 0.14 * _random.random(),
                    "grow": 0.35 + 0.25 * _random.random(),
                    "peak": 0.18 * min(1.0, amount),
                    "seed": _random.random() * 20.0,
                    "rot": _random.uniform(0.0, 360.0),
                    "rot_speed": _random.uniform(-2.5, 2.5),
                    "sprite": _random.randrange(3),
                    "drift": False,
                })
        for particle in self._smoke_particles:
            particle["age"] += dt
            if not particle["drift"]:
                particle["x"] += particle["vx"] * dt \
                    + math.sin(particle["age"] * 2.0 + particle["seed"]) * w * 0.018 * dt
                particle["y"] -= particle["vy"] * dt
        self._smoke_particles = [p for p in self._smoke_particles
                                 if p["age"] < p["life"]]
        drift = [p for p in self._smoke_particles if p["drift"]]
        while mode in ("drift", "both") and len(drift) < 6:
            index = len(drift)
            drift.append({
                "x": w * (0.15 + 0.7 * ((index * 0.37 + self._elapsed * 0.03) % 1.0)),
                "y": h * (0.15 + 0.7 * ((index * 0.53 + self._elapsed * 0.02) % 1.0)),
                "vx": 0.0, "vy": 0.0, "age": 0.0, "life": 1e9,
                "size": 0.40 + 0.10 * index, "grow": 0.0,
                "peak": 0.10 * min(1.0, amount),
                "sprite": index % 3,
                "seed": index * 2.7, "rot": index * 47.0,
                "rot_speed": 3.0 if index % 2 else -2.5,
                "drift": True,
            })
        self._smoke_particles = [p for p in self._smoke_particles if not p["drift"]]
        if mode in ("drift", "both"):
            self._smoke_particles += drift
        for item, particle in zip(self._smoke_items, self._smoke_particles):
            progress = min(1.0, particle["age"] / max(0.001, particle["life"]))
            if particle["drift"]:
                fade = 1.0
            else:
                # [v2.43.49] quick 30ms fade-in (a full-life sine made
                # the spawn frame nearly invisible), quadratic fade-out.
                fade_in = min(1.0, particle["age"] / 0.75)   # [v2.43.55] V45 #5
                fade = fade_in * (1.0 - progress * progress)
            size = (particle["size"] + particle["grow"] * progress) * min(w, h)
            if particle["drift"]:
                x = particle["x"] + math.sin(self._elapsed * 0.10 + particle["seed"]) * w * 0.06
                y = particle["y"] + math.cos(self._elapsed * 0.08 + particle["seed"]) * h * 0.05
            else:
                x, y = particle["x"], particle["y"]
            item.setPos(self._rect.left() + x - size / 2.0,
                        self._rect.top() + y - size / 2.0)
            sprite = self._smoke_sprites[particle.get("sprite", 0) % len(self._smoke_sprites)]
            item.setPixmap(sprite)
            item.setScale(size / max(1.0, float(sprite.width())))
            item.setRotation(particle.get("rot", 0.0)
                             + self._elapsed * particle.get("rot_speed", 0.0))
            item.setOpacity(max(0.0, particle["peak"] * fade))
            item.show()
        for item in self._smoke_items[len(self._smoke_particles):]:
            item.hide()

    def _update_flash(self, context: EffectContext, strength: float) -> None:
        visible = context.effect_enabled("beat_flash") and strength > 0.0 and self._flash_energy > 0.005
        self._flash.setVisible(visible)
        if visible:
            # [v2.43.39] 安全上限0.12 + 拍ごとにパレットから色を変える（CPU）
            self._flash.setOpacity(min(0.12, self._flash_energy * 0.12 * strength))
            snap = context.snapshot
            beat = snap.beat_index if snap.playing else 0
            color = QColor.fromHsv(int(((beat % 8) / 8.0) * 360.0), 200, 255)
            self._flash.setBrush(QBrush(color))

    def reset(self) -> None:
        if self._disposed:
            return
        self._elapsed = 0.0
        self._arc_energy = 0.0
        self._arc_age_cpu = 99.0
        self._arc_lines_cpu = []
        self._flash_energy = 0.0
        if hasattr(self, "_smoke_particles"):
            self._smoke_particles.clear()
        for item in self._items:
            item.hide()
            item.setOpacity(0.0)

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        for item in self._items:
            self._scene.removeItem(item)
        for name in ("_ring", "_ring_inner", "_arc", "_arc_glow", "_arc_items",
                     "_arc_glow_items", "_vortex", "_aura", "_flash"):
            setattr(self, name, None)
        self._prism_items = ()
        self._scanline_item = None
        self._items = ()
        self._source = QPixmap()
        self._display = QPixmap()
        self._display_pos = QPointF()
        self._display_scale = 1.0
        self._channels_ready = False
        self._aura_ready = False
