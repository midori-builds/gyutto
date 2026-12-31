"""The waveform: lit up means you'll hear it."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
from PySide6.QtCore import QEvent, QLineF, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPalette, QPen, QPolygonF
from PySide6.QtWidgets import QToolTip, QWidget

from ..core.edits import CUT, KEEP, Session, Trim, adjust, apply
from ..core.playback import Preview
from ..core.ranges import Range, format_time

RULER = 24
LANE = 7  # strip at the bottom showing the user's own changes
GRAB = 5  # pixels either side of an edge that count as touching it
MIN_SPAN = 1.0


class Waveform(QWidget):
    selected = Signal()  # the selection changed
    sought = Signal(float)  # the playhead was moved by the user
    edited = Signal()  # a dragged edge or handle changed the session
    scrolled = Signal()  # the visible part changed

    def __init__(self, session: Session):
        super().__init__()
        self.session = session
        self.preview: Preview | None = None
        self.duration = 1.0
        self.start, self.span = 0.0, 1.0
        self.selection: Range | None = None
        self.playhead = 0.0
        self.message = ""
        self._drag: tuple | None = None
        self._drag_at = 0.0
        self._pressed = QPointF()
        self.setMinimumHeight(200)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Waveform")

    # --- view ---------------------------------------------------------------

    def set_duration(self, duration: float) -> None:
        self.duration = max(duration, 0.1)
        self.fit()

    def fit(self) -> None:
        self.look(0, self.duration)

    def look(self, start: float, span: float) -> None:
        self.span = min(max(span, MIN_SPAN), max(self.duration, 0.1))
        self.start = min(max(0.0, start), self.duration - self.span)
        self.update()
        self.scrolled.emit()

    def zoom(self, factor: float, x: float | None = None) -> None:
        """Zoom around a pixel, or around the playhead if it's visible."""
        if x is None:
            x = self.x_at(self.playhead)
            if not 0 <= x <= self.width():
                x = self.width() / 2
        time = self.time_at(x)
        span = min(max(self.span / factor, MIN_SPAN), self.duration)
        self.look(time - x / self.width() * span, span)

    def reveal(self, start: float, end: float) -> None:
        length = max(end - start, 0.5)
        if start < self.start or end > self.start + self.span or length < self.span / 20:
            self.look(start - length, length * 3)

    def time_at(self, x: float) -> float:
        return min(max(0.0, self.start + x / max(1, self.width()) * self.span), self.duration)

    def x_at(self, time: float) -> float:
        return (time - self.start) / self.span * self.width()

    def set_playhead(self, time: float, follow: bool = False) -> None:
        self.playhead = time
        if follow and not self.start <= time <= self.start + self.span:
            self.look(time, self.span)
        self.update()

    def select(self, selection: Range | None) -> None:
        self.selection = selection
        self.selected.emit()
        self.update()

    # --- painting -----------------------------------------------------------

    def _trim(self) -> Trim:
        if self._drag and self._drag[0] == "trim":
            return self._moved_trim(self._drag[1])
        return self.session.trim

    def _keep(self) -> list[Range]:
        """What's kept, including the effect of a drag still in progress."""
        s = self.session
        if self._drag and self._drag[0] == "edge":
            (a, b), side = self._drag[1], self._drag[2]
            old, new = (a if side == "left" else b), self._edge_target()
            grows = new < old if side == "left" else new > old
            edits = adjust(s.edits, s.base, min(old, new), max(old, new), KEEP if grows else CUT)
            return apply(s.base, edits, s.trim)
        return apply(s.base, s.edits, self._trim())

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        pal = self.palette()
        base, text = pal.color(QPalette.ColorRole.Base), pal.color(QPalette.ColorRole.Text)
        accent = pal.color(QPalette.ColorRole.Highlight)
        w, h = self.width(), self.height()
        body = QRectF(0, RULER, w, h - RULER - LANE)
        quiet = QColor(text)
        quiet.setAlpha(70)
        p.fillRect(self.rect(), base)

        end = self.start + self.span
        keep = [r for r in self._keep() if r[1] > self.start and r[0] < end]
        lit = np.zeros(w, bool)
        glow = QColor(accent)
        glow.setAlpha(55)
        for s, e in keep:
            x0, x1 = max(0.0, self.x_at(s)), min(float(w), self.x_at(e))
            p.fillRect(QRectF(x0, body.top(), max(1.0, x1 - x0), body.height()), glow)
            lit[int(x0): int(x1) + 1] = True

        if self.preview:
            low, high = self.preview.columns(self.start, self.span, w)
            middle, scale = body.center().y(), body.height() / 2 * 0.95
            for mask, color in ((~lit, quiet), (lit, accent)):
                p.setPen(QPen(color, 1))
                p.drawLines([
                    QLineF(x + 0.5, middle - high[x] * scale - 0.5, x + 0.5, middle - low[x] * scale + 0.5)
                    for x in np.flatnonzero(mask)
                ])

        for edit in self.session.edits:
            x0, x1 = self.x_at(edit.start), self.x_at(edit.end)
            if x1 >= 0 and x0 <= w:
                # Striped for cuts, solid for keeps, so it works with any accent color
                fill = QBrush(text, Qt.BrushStyle.BDiagPattern) if edit.kind == CUT else QBrush(accent)
                p.fillRect(QRectF(x0, h - LANE + 1, max(2.0, x1 - x0), LANE - 1), fill)

        if self.selection:
            x0, x1 = self.x_at(self.selection[0]), self.x_at(self.selection[1])
            shade = QColor(text)
            shade.setAlpha(35)
            p.setBrush(shade)
            p.setPen(QPen(text, 1, Qt.PenStyle.DashLine))
            p.drawRect(QRectF(x0, body.top(), x1 - x0, body.height() - 1))

        self._paint_ruler(p, quiet, text)

        x = self.x_at(self.playhead)
        p.setPen(QPen(text, 1.5))
        p.drawLine(QLineF(x, RULER, x, h - LANE))
        if self.message:
            p.setPen(text)
            p.drawText(body, Qt.AlignmentFlag.AlignCenter, self.message)

    def _paint_ruler(self, p: QPainter, line: QColor, text: QColor) -> None:
        steps = (0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200, 3600)
        step = next((s for s in steps if s / self.span * self.width() >= 75), steps[-1])
        font = p.font()
        font.setPointSizeF(font.pointSizeF() * 0.85)
        p.setFont(font)
        for i in range(int(self.start / step), int((self.start + self.span) / step) + 1):
            x = self.x_at(i * step)
            p.setPen(line)
            p.drawLine(QLineF(x, RULER - 6, x, RULER))
            p.setPen(text)
            p.drawText(QPointF(x + 4, RULER - 9), format_time(round(i * step, 1)))
        p.setPen(line)
        p.drawLine(QLineF(0, RULER, self.width(), RULER))
        trim = self._trim()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for time, way in ((trim.start, 1), (self._trim_end(trim), -1)):
            x = self.x_at(time)
            p.setPen(QPen(text, 1))
            p.drawLine(QLineF(x, RULER - 12, x, self.height()))
            p.setBrush(text)
            p.drawPolygon(QPolygonF([QPointF(x, RULER - 12), QPointF(x + 9 * way, RULER - 12),
                                     QPointF(x, RULER - 1)]))

    # --- mouse --------------------------------------------------------------

    def _trim_end(self, trim: Trim) -> float:
        return self.duration if trim.end is None else trim.end

    def _moved_trim(self, side: str) -> Trim:
        trim = self.session.trim
        if side == "start":
            return replace(trim, start=min(self._drag_at, self._trim_end(trim) - 0.1))
        end = max(self._drag_at, trim.start + 0.1)
        return replace(trim, end=None if end >= self.duration else end)

    def _edge_target(self) -> float:
        (a, b), side = self._drag[1], self._drag[2]
        return min(self._drag_at, b - 0.05) if side == "left" else max(self._drag_at, a + 0.05)

    def _hit(self, pos: QPointF) -> tuple | None:
        if pos.y() < RULER:
            trim = self.session.trim
            for side, time, way in (("start", trim.start, 1), ("end", self._trim_end(trim), -1)):
                offset = (pos.x() - self.x_at(time)) * way
                if -GRAB <= offset <= 12:
                    return ("trim", side)
            return None
        best = None
        for region in self.session.keep:
            left, right = self.x_at(region[0]), self.x_at(region[1])
            if right < -GRAB or left > self.width() + GRAB or right - left < GRAB * 3:
                continue  # too small to aim at; zoom in first
            for side, x in (("left", left), ("right", right)):
                distance = abs(pos.x() - x)
                if distance <= GRAB and (best is None or distance < best[0]):
                    best = (distance, ("edge", region, side))
        return best and best[1]

    def region_at(self, time: float) -> Range | None:
        return next((r for r in self.session.keep if r[0] <= time <= r[1]), None)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()
        time = self.time_at(pos.x())
        self._pressed, self._drag_at = pos, time
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and pos.y() >= RULER:
            a, b = self.selection or (self.playhead, self.playhead)
            anchor = b if abs(time - a) < abs(time - b) else a
            self._drag = ("select", anchor)
            self.select((min(anchor, time), max(anchor, time)))
        else:
            self._drag = self._hit(pos) or (("seek",) if pos.y() < RULER else ("press", time))
            if self._drag[0] == "seek":
                self.sought.emit(time)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if not self._drag:
            hit = self._hit(pos)
            self.setCursor(Qt.CursorShape.SizeHorCursor if hit else Qt.CursorShape.ArrowCursor)
            return
        self._drag_at = time = self.time_at(pos.x())
        if self._drag[0] == "press" and abs(pos.x() - self._pressed.x()) > 4:
            self._drag = ("select", self._drag[1])
        if self._drag[0] == "select":
            anchor = self._drag[1]
            self.select((min(anchor, time), max(anchor, time)))
        elif self._drag[0] == "seek":
            self.sought.emit(time)
        elif self._drag[0] in ("trim", "edge"):
            QToolTip.showText(event.globalPosition().toPoint(), format_time(round(time, 2)), self)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        drag, moved = self._drag, abs(event.position().x() - self._pressed.x()) > 1
        if event.button() != Qt.MouseButton.LeftButton or not drag:
            return
        if drag[0] == "press":
            self.sought.emit(drag[1])
            self.select(self.region_at(drag[1]))
        elif drag[0] == "select":
            self.sought.emit(self.selection[0])
        elif drag[0] == "trim" and moved:
            self.session.set_trim(self._moved_trim(drag[1]))
        elif drag[0] == "edge" and moved:
            self.session.move_edge(drag[1], drag[2], self._edge_target())
        self._drag = None
        if drag[0] in ("trim", "edge") and moved:
            self.select(None)
            self.edited.emit()
        self.update()

    def wheelEvent(self, event) -> None:
        pixels, angle = event.pixelDelta(), event.angleDelta()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.0015 ** (angle.y() or angle.x()), event.position().x())
        else:
            delta = (pixels.x() or pixels.y()) if not pixels.isNull() else (angle.x() or angle.y())
            self.look(self.start - delta / self.width() * self.span, self.span)
        event.accept()

    def event(self, event) -> bool:
        if (event.type() == QEvent.Type.NativeGesture
                and event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture):
            self.zoom(max(0.5, 1 + event.value()), event.position().x())
            return True
        return super().event(event)
