from __future__ import annotations

import math

from PIL import Image, ImageFilter
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QGraphicsEllipseItem, QGraphicsPathItem, QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsScene

from .contracts import EffectContext, MusicEvent, MusicEventKind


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
        self._arc = QGraphicsPathItem()
        self._arc_glow = QGraphicsPathItem()
        self._prism_items = tuple(QGraphicsPixmapItem() for _ in range(3))
        self._vortex = QGraphicsPathItem()
        self._scanline_item = QGraphicsRectItem()
        self._scanline_pitch = 0.0
        self._scanline_kick = 0.0
        self._scan_kick_energy = 0.0
        self._aura = QGraphicsPixmapItem()
        self._flash = QGraphicsRectItem()
        self._spotlight_item = QGraphicsPathItem()   # [v2.43.38] spotlight_laser
        self._items = (
            self._ring, self._ring_inner, self._arc, *self._prism_items,
            self._vortex, self._scanline_item, self._aura, self._flash, self._spotlight_item,
            self._arc_glow,
        )
        for index, item in enumerate(self._items):
            item.setZValue(40.0 + index * 0.1)
            item.hide()
            scene.addItem(item)
        self._ring.setPen(QPen(QColor(38, 220, 255), 2.0))
        self._ring_inner.setPen(QPen(QColor(241, 45, 135), 1.2))
        self._arc.setPen(QPen(QColor(90, 235, 255), 1.6))
        self._vortex.setPen(QPen(QColor(177, 74, 255), 1.3))
        self._scanline_item.setPen(Qt.PenStyle.NoPen)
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
        self._arc.setPen(QPen(QColor(90, 235, 255), max(1.6, short * 0.0074)))
        self._arc_glow.setPen(QPen(QColor(90, 235, 255, 60), max(4.8, short * 0.0222)))
        self._vortex.setPen(QPen(QColor(177, 74, 255), max(1.3, short * 0.0056)))

    def _ensure_scanline_pattern(self, pitch: float, kick: float = 0.0, seed: float = 0.0) -> None:
        # [v2.43.46] V31 #3: while a kick is decaying, rebuild a jittered
        # tile (per-row horizontal offset, random dropout, noise grains);
        # otherwise use the static tile.
        if (abs(pitch - self._scanline_pitch) < 0.01
                and abs(kick - self._scanline_kick) < 0.02):
            return
        self._scanline_pitch = pitch
        self._scanline_kick = kick
        tile_h = max(2, int(round(pitch)))
        line_h = max(1, int(round(pitch * 0.46)))
        rows = 64 if kick <= 0.02 else 6
        tile = QPixmap(64, tile_h * rows)
        tile.fill(Qt.GlobalColor.transparent)
        painter = QPainter(tile)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        import random as _random
        rng = _random.Random(int(seed * 1000.0) ^ 0x53CA)
        for index in range(rows):
            y = index * tile_h
            if kick > 0.02 and rng.random() < 0.30 * kick:
                continue                     # random missing scanline
            offset = 0
            width = 64
            if kick > 0.02:
                offset = int((rng.random() - 0.5) * 14.0 * kick)
                width = max(8, int(64 * (1.0 - 0.45 * kick * rng.random())))
            painter.fillRect(offset, y + tile_h - line_h, width, line_h,
                             QColor(38, 220, 255, 80))
        if kick > 0.02:
            for _ in range(int(36 * kick)):
                painter.fillRect(rng.randrange(64), rng.randrange(tile_h * rows),
                                 rng.choice((1, 1, 2)), 1,
                                 QColor(120, 240, 255, int(90 * kick)))
        painter.end()
        self._scanline_item.setBrush(QBrush(tile))

    def _update_scanlines(self, context: EffectContext, strength: float) -> None:
        active = context.effect_enabled("scanline") and strength > 0.0 and not self._rect.isEmpty()
        if not active:
            self._scanline_item.hide()
            return
        short = max(1.0, min(self._rect.width(), self._rect.height()))
        pitch = max(3.0, short * 0.006)
        kick = min(1.0, self._scan_kick_energy)
        self._ensure_scanline_pattern(pitch, kick, self._elapsed)
        speed = self._rect.height() * (0.08 + context.snapshot.high * 0.20)
        offset = (self._elapsed * speed) % pitch
        brush = self._scanline_item.brush()
        brush.setTransform(QTransform().translate(0.0, offset))
        self._scanline_item.setBrush(brush)
        self._scanline_item.setRect(self._rect)
        self._scanline_item.setOpacity(min(0.85, (0.26 + context.snapshot.high * 0.45) * strength))
        self._scanline_item.show()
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

    def _apply_aura_color(self, context) -> None:
        # [v2.43.40] オーラ色がゆっくり変化（固定色 `_AURA_COLOR` をやめる）。
        if self._display.isNull():
            return
        color = QColor.fromHsv(int((self._elapsed * 30.0) % 360.0), 200, 255)
        self._aura.setPixmap(_aura_pixmap(self._display, color))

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
        # [v2.43.46] V31 #3: scanline zapping envelope (kick driven).
        if kick_event:
            self._scan_kick_energy = 1.0
        self._scan_kick_energy *= math.exp(-dt * 8.0)
        if onset_event:
            self._arc_energy = 1.0
        self._arc_energy *= math.exp(-dt * 7.0)
        # [v2.43.41] V26 #4 拍ごと y/角度±15°（瞬断 _arc_energy は既存）
        if beat_event or onset_event or not hasattr(self, '_arc_y'):
            import random as _r
            self._arc_y = _r.random() * 0.6 + 0.2
            self._arc_angle = _r.uniform(-0.2618, 0.2618)
        self._flash_energy *= math.exp(-dt * 10.0)
        snapshot = context.snapshot
        strength = {key: context.scaled_strength(key) for key in (
            "energy_ring", "electric_arc", "prism_distortion", "vortex",
            "scanline", "energy_aura", "beat_flash")}
        self._update_ring(context, strength["energy_ring"], beat_event)
        self._update_arc(context, strength["electric_arc"])
        self._update_prism(context, strength["prism_distortion"], onset_event)
        self._update_vortex(context, strength["vortex"], dt)
        self._update_scanlines(context, strength["scanline"])
        self._update_aura(context, strength["energy_aura"])
        self._update_flash(context, strength["beat_flash"])
        self._update_spotlight(context, context.scaled_strength("spotlight_laser"), dt)   # [v2.43.38]
        if not snapshot.playing and context.intensity > 0.0:
            for item in (self._arc, self._arc_glow, *self._prism_items, self._vortex):
                item.setOpacity(item.opacity() * 0.85)

    def _update_ring(self, context: EffectContext, strength: float, beat_event: bool) -> None:
        visible = context.effect_enabled("energy_ring") and strength > 0.0 and not self._rect.isEmpty()
        self._ring.setVisible(visible)
        self._ring_inner.setVisible(visible)
        if not visible:
            return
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
        visible = context.effect_enabled("electric_arc") and strength > 0.0 and not self._rect.isEmpty()
        self._arc.setVisible(visible)
        self._arc_glow.setVisible(visible)
        if not visible:
            return
        if self._arc_energy > 0.02:
            path = QPainterPath()
            points = 18
            # [v2.43.41] V26 #4：横方向レーザー風 + 拍ごと y/角度±15° ランダム + ギザギザ瞬断
            arc_y = getattr(self, "_arc_y", 0.5)
            arc_angle = getattr(self, "_arc_angle", 0.0)
            base_y = self._rect.top() + self._rect.height() * arc_y
            for index in range(points):
                ratio = index / (points - 1)
                x = self._rect.left() + self._rect.width() * ratio
                # [v2.43.43] FIX_PROMPT_V28 #1：角度符号を GPU 版に合わせる（-tan）
                y = base_y - math.tan(arc_angle) * (ratio - 0.5) * self._rect.width()
                y += math.sin(ratio * math.tau * 2.0 + self._elapsed * 19.0) * 9.0
                y += math.sin(index * 4.7 + self._elapsed * 31.0) * 13.0 * self._arc_energy
                if index == 0:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)
            self._arc.setPath(path)
            self._arc_glow.setPath(path)
        self._arc.setOpacity(min(0.90, self._arc_energy * strength))
        self._arc_glow.setOpacity(min(0.90, self._arc_energy * strength))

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

    def _update_scanlines(self, context: EffectContext, strength: float) -> None:
        active = context.effect_enabled("scanline") and strength > 0.0 and not self._rect.isEmpty()
        if not active:
            self._scanline_item.hide()
            return
        short = max(1.0, min(self._rect.width(), self._rect.height()))
        pitch = max(3.0, short * 0.006)
        self._ensure_scanline_pattern(pitch)
        speed = self._rect.height() * (0.08 + context.snapshot.high * 0.20)
        offset = (self._elapsed * speed) % pitch
        brush = self._scanline_item.brush()
        brush.setTransform(QTransform().translate(0.0, offset))
        self._scanline_item.setBrush(brush)
        self._scanline_item.setRect(self._rect)
        self._scanline_item.setOpacity(min(0.85, (0.26 + context.snapshot.high * 0.45) * strength))
        self._scanline_item.show()

    def _update_aura(self, context: EffectContext, strength: float) -> None:
        # [v2.43.40] energy_aura: 色ゆっくり変化 + 常時表示（V25 #6）。
        on = context.effect_enabled("energy_aura")
        visible = on and strength > 0.0 and not self._aura.pixmap().isNull()
        self._ensure_aura()
        # 常時表示は _hmv_render_snapshot で enabled+strength を底上げ済み。
        if visible:
            pulse = 1.0 + context.snapshot.bass * 0.025 * min(2.0, strength)
            self._aura.setScale(self._display_scale * pulse)
            opacity = min(0.75, (0.14 + context.snapshot.bass * 0.45) * strength)
            self._aura.setOpacity(opacity)
        self._aura.setVisible(visible)
        self._apply_aura_color(context)

    def _update_spotlight(self, context: EffectContext, strength: float, dt: float) -> None:
        # [v2.43.38] spotlight_laser: 画面上部のランダム x から下へ広がる扇形（コーン）
        # の光。ゆっくり首を振る／拍で位置が変わる。CPU/GPU 同じ見え方に近似。
        visible = context.effect_enabled("spotlight_laser") and strength > 0.0 and not self._rect.isEmpty()
        self._spotlight_item.setVisible(visible)
        if not visible:
            return
        w = max(1.0, self._rect.width()); h = max(1.0, self._rect.height())
        left = self._rect.left(); top = self._rect.top(); bottom = self._rect.bottom()
        snap = context.snapshot
        beat = snap.beat_index if snap.playing else 0
        x0 = left + w * (0.5 + 0.40 * math.sin((beat * 0.61803398875) % math.tau))
        swing = 0.16 * math.sin(self._elapsed * 1.3 + beat * 0.9)
        half = 0.28 * w
        path = QPainterPath()
        path.moveTo(QPointF(x0, top))
        path.lineTo(QPointF(x0 - half * (1.0 + swing) , bottom))
        path.lineTo(QPointF(x0 + half * (1.0 - swing) , bottom))
        path.closeSubpath()
        # [v2.43.38] ネオン色（effects._neon_color は循環 import を避けて HSV 近似）
        color = QColor.fromHsv(int(((self._elapsed * 0.15 + beat * 0.1) % 1.0) * 360.0), 200, 255)
        rgb = QColor(color.red(), color.green(), color.blue(), 0)
        self._spotlight_item.setPen(Qt.PenStyle.NoPen)
        brush = QBrush(QColor(color.red(), color.green(), color.blue(), min(150, int(150 * min(0.85, 0.55 * strength)))))
        self._spotlight_item.setBrush(brush)
        self._spotlight_item.setPath(path)
        self._spotlight_item.setOpacity(min(0.85, 0.55 * strength))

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
        self._flash_energy = 0.0
        for item in self._items:
            item.hide()
            item.setOpacity(0.0)

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        for item in self._items:
            self._scene.removeItem(item)
        for name in ("_ring", "_ring_inner", "_arc", "_arc_glow", "_vortex", "_aura", "_flash"):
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
