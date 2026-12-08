"""Neumorphic widgets for PySide6.

Soft UI needs two shadows per element (a light one top-left and a dark one
bottom-right), which Qt's single QGraphicsDropShadowEffect cannot do. The
shadows are rendered once with Pillow's Gaussian blur, cached per size and
painted as images, so they stay cheap while resizing.
"""
from __future__ import annotations

import math
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter
from PySide6.QtCore import (QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation,
                            Signal)
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap)
from ..themes import DEFAULT_THEME, THEMES
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLineEdit, QPlainTextEdit,
                               QSizePolicy, QVBoxLayout, QWidget)

# ----------------------------------------------------------------- theme
class Palette:
    """The active colours. Painting code reads T.* at paint time, so switching
    theme only needs apply_theme() + a repaint."""

    def load(self, colors: dict) -> None:
        for key, value in colors.items():
            setattr(self, key, value)


T = Palette()
T.load(THEMES[DEFAULT_THEME])


def stylesheet() -> str:
    return f"""
QWidget {{ background: transparent; color: {T.text}; }}
QMainWindow, QDialog, #Root {{ background: {T.bg}; }}
QLabel#Title {{ font-size: 22px; font-weight: 700; letter-spacing: 3px; color: {T.text}; }}
QLabel#Section {{ font-size: 12px; font-weight: 600; color: {T.muted}; letter-spacing: 1px; }}
QLabel#Muted {{ color: {T.muted}; }}
QLabel#Error {{ color: {T.danger}; }}
QLineEdit, QPlainTextEdit {{ border: none; background: transparent; color: {T.text};
    selection-background-color: {T.accent}; selection-color: white; font-size: 14px; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 4px; }}
QScrollBar::handle:vertical {{ background: {T.scroll}; border-radius: 3px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QComboBox {{ border: none; padding: 6px 12px; border-radius: 10px; background: {T.field}; color: {T.text}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {T.bg}; color: {T.text}; border: 1px solid {T.scroll};
    selection-background-color: {T.accent}; selection-color: white; outline: none; }}
QComboBox QLineEdit {{ font-size: 13px; }}
QSpinBox {{ border: none; padding: 6px 10px; border-radius: 10px; background: {T.field}; color: {T.text}; }}
QToolTip {{ background: {T.text}; color: {T.bg}; border: none; padding: 6px; }}
"""


def apply_theme(name: str) -> None:
    """Switch the palette, restyle the app and repaint every widget."""
    from PySide6.QtWidgets import QApplication
    T.load(THEMES.get(name, THEMES[DEFAULT_THEME]))
    raised_shadow.cache_clear()
    inset_shadow.cache_clear()
    app = QApplication.instance()
    if app is not None:
        app.setStyleSheet(stylesheet())
        for widget in app.allWidgets():
            widget.update()


def ui_font(size: float = 10.5, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont()
    font.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Inter", "SF Pro Text", "Helvetica Neue", "Arial"])
    font.setPointSizeF(size)
    font.setWeight(weight)
    return font


# ----------------------------------------------------------------- shadows
def _to_qimage(img: Image.Image) -> QImage:
    img = img.convert("RGBA")
    data = img.tobytes("raw", "RGBA")
    return QImage(data, img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888).copy()


def _layer(mask: Image.Image, color: tuple[int, int, int, int]) -> Image.Image:
    layer = Image.new("RGBA", mask.size, color[:3] + (0,))
    layer.putalpha(mask.point(lambda v: v * color[3] // 255))
    return layer


@lru_cache(maxsize=256)
def raised_shadow(w: int, h: int, radius: int, dist: int, blur: int) -> QImage:
    """Shadow image of size (w + 2m, h + 2m) where m = margin(dist, blur)."""
    m = margin(dist, blur)
    size = (w + 2 * m, h + 2 * m)
    out = Image.new("RGBA", size, (0, 0, 0, 0))
    for offset, color in ((dist, tuple(T.dark)), (-dist, tuple(T.light))):
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            [m + offset, m + offset, m + offset + w - 1, m + offset + h - 1], radius=radius, fill=255)
        out = Image.alpha_composite(out, _layer(mask.filter(ImageFilter.GaussianBlur(blur)), color))
    return _to_qimage(out)


@lru_cache(maxsize=256)
def inset_shadow(w: int, h: int, radius: int, dist: int, blur: int) -> QImage:
    """Inner shadow overlay of exactly (w, h)."""
    pad = dist + blur * 3
    size = (w + 2 * pad, h + 2 * pad)
    inside = Image.new("L", (w, h), 0)
    ImageDraw.Draw(inside).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=255)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    for offset, color in ((dist, tuple(T.dark)), (-dist, tuple(T.light))):
        outside = Image.new("L", size, 255)
        ImageDraw.Draw(outside).rounded_rectangle(
            [pad + offset, pad + offset, pad + offset + w - 1, pad + offset + h - 1], radius=radius, fill=0)
        blurred = outside.filter(ImageFilter.GaussianBlur(blur)).crop((pad, pad, pad + w, pad + h))
        out = Image.alpha_composite(out, _layer(ImageChops.multiply(blurred, inside), color))
    return _to_qimage(out)


def margin(dist: int, blur: int) -> int:
    return dist + blur * 2


def rounded(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def paint_raised(p: QPainter, body: QRectF, radius: int, dist: int, blur: int, fill: str | None = None) -> None:
    w, h = int(body.width()), int(body.height())
    if w <= 2 or h <= 2:
        return
    m = margin(dist, blur)
    p.drawImage(QPointF(body.x() - m, body.y() - m), raised_shadow(w, h, radius, dist, blur))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(fill or T.bg))
    p.drawPath(rounded(body, radius))


def paint_inset(p: QPainter, body: QRectF, radius: int, dist: int, blur: int, fill: str | None = None) -> None:
    w, h = int(body.width()), int(body.height())
    if w <= 2 or h <= 2:
        return
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(fill or T.inset))
    p.drawPath(rounded(body, radius))
    p.drawImage(body.topLeft(), inset_shadow(w, h, radius, dist, blur))


# ----------------------------------------------------------------- containers
class NeuCard(QFrame):
    """A raised (or inset) surface. Children go in .body (a QVBoxLayout)."""

    def __init__(self, parent=None, radius=22, dist=7, blur=9, inset=False, padding=18):
        super().__init__(parent)
        self.radius, self.dist, self.blur, self.inset = radius, dist, blur, inset
        self.m = 0 if inset else margin(dist, blur)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(self.m + padding, self.m + padding, self.m + padding, self.m + padding)
        self.body.setSpacing(10)

    def body_rect(self) -> QRectF:
        return QRectF(self.rect()).adjusted(self.m, self.m, -self.m, -self.m)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.inset:
            paint_inset(p, self.body_rect(), self.radius, self.dist, self.blur)
        else:
            paint_raised(p, self.body_rect(), self.radius, self.dist, self.blur)


class NeuLineEdit(NeuCard):
    returnPressed = Signal()
    textChanged = Signal(str)

    def __init__(self, placeholder: str = "", parent=None):
        super().__init__(parent, radius=14, dist=3, blur=5, inset=True, padding=0)
        self.body.setContentsMargins(16, 10, 16, 10)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.setFont(ui_font(11))
        self.edit.returnPressed.connect(self.returnPressed)
        self.edit.textChanged.connect(self.textChanged)
        self.body.addWidget(self.edit)
        self.setMinimumHeight(46)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def text(self) -> str:
        return self.edit.text()

    def setText(self, text: str) -> None:
        self.edit.setText(text)


class NeuTextEdit(NeuCard):
    def __init__(self, placeholder: str = "", parent=None):
        super().__init__(parent, radius=18, dist=4, blur=6, inset=True, padding=0)
        self.body.setContentsMargins(14, 12, 14, 12)
        self.edit = QPlainTextEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.setFont(ui_font(11))
        self.edit.setTabChangesFocus(True)
        self.body.addWidget(self.edit)

    def text(self) -> str:
        return self.edit.toPlainText()

    def setText(self, text: str) -> None:
        self.edit.setPlainText(text)


# ----------------------------------------------------------------- buttons
class NeuButton(QAbstractButton):
    def __init__(self, text: str = "", parent=None, primary=False, radius=16, icon_text: str = "",
                 min_width: int = 0, compact: bool = False):
        super().__init__(parent)
        self.setText(text)
        self.primary = primary
        self.radius = radius
        self.icon_text = icon_text
        self.dist, self.blur = (3, 4) if compact else (5, 7)
        self.body_h = 36 if compact else 44
        self.m = margin(self.dist, self.blur)
        self.min_width = min_width
        self._hover = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(ui_font(10.5 if text else 14, QFont.Weight.DemiBold))

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        label = (self.icon_text + "  " if self.icon_text and self.text() else self.icon_text) + self.text()
        w = max(fm.horizontalAdvance(label) + (44 if self.text() else 24), self.min_width, self.body_h)
        return QSize(w + 2 * self.m, self.body_h + 2 * self.m)

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        body = QRectF(self.rect()).adjusted(self.m, self.m, -self.m, -self.m)
        pressed = self.isDown() or self.isChecked()
        if not self.isEnabled():
            paint_raised(p, body, self.radius, 2, 4)
        elif pressed:
            paint_inset(p, body, self.radius, 3, 5, fill=T.bg)
        else:
            paint_raised(p, body, self.radius, self.dist if not self._hover else self.dist + 1, self.blur)
        if self.primary and self.isEnabled():
            grad = QLinearGradient(body.topLeft(), body.bottomRight())
            grad.setColorAt(0, QColor(T.accent))
            grad.setColorAt(1, QColor(T.accent2))
            p.setPen(QPen(QBrush(grad), 1))
        else:
            p.setPen(QColor(T.muted if not self.isEnabled() else (T.accent if self._hover else T.text)))
        self.paint_label(p, body.translated(0, 1 if pressed else 0))

    def paint_label(self, p: QPainter, body: QRectF) -> None:
        label = (self.icon_text + "  " if self.icon_text and self.text() else self.icon_text) + self.text()
        p.setFont(self.font())
        p.drawText(body, Qt.AlignmentFlag.AlignCenter, label)


class MicButton(NeuButton):
    """Dictation button: idle / recording (with live level ring) / busy."""

    def __init__(self, parent=None):
        super().__init__("Dictate", parent, compact=True, min_width=150)
        self.mode = "idle"          # idle | recording | busy
        self.level = 0.0
        self.setToolTip("Dictate the prompt (click again to stop)")

    def set_mode(self, mode: str, text: str) -> None:
        self.mode = mode
        self.setText(text)
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(hint.width() + 22, hint.height())

    def paint_label(self, p: QPainter, body: QRectF) -> None:
        fm = QFontMetrics(self.font())
        total = 16 + 10 + fm.horizontalAdvance(self.text())
        x0 = body.center().x() - total / 2
        cy = body.center().y()
        color = QColor(T.danger) if self.mode == "recording" else p.pen().color()
        if self.mode == "recording":           # level ring
            r = 9 + 7 * min(1.0, self.level * 4)
            ring = QColor(T.danger)
            ring.setAlpha(70)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ring)
            p.drawEllipse(QPointF(x0 + 8, cy), r, r)
        p.setPen(QPen(color, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(color if self.mode == "recording" else Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(x0 + 4.5, cy - 9, 7, 11), 3.5, 3.5)      # capsule
        p.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath()
        path.moveTo(x0 + 1.5, cy - 1)
        path.cubicTo(x0 + 1.5, cy + 6, x0 + 14.5, cy + 6, x0 + 14.5, cy - 1)
        p.drawPath(path)
        p.drawLine(QPointF(x0 + 8, cy + 4.5), QPointF(x0 + 8, cy + 8.5))
        p.setPen(color)
        p.setFont(self.font())
        p.drawText(QRectF(x0 + 26, body.top(), total, body.height()),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.text())


class NeuSlider(QWidget):
    """Integer slider: inset track, gradient fill, raised knob."""

    valueChanged = Signal(int)

    def __init__(self, minimum: int, maximum: int, value: int, parent=None):
        super().__init__(parent)
        self.minimum, self.maximum = minimum, maximum
        self._value = max(minimum, min(maximum, value))
        self.setFixedHeight(36)
        self.setMinimumWidth(180)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def value(self) -> int:
        return self._value

    def setValue(self, value: int) -> None:
        value = max(self.minimum, min(self.maximum, int(value)))
        if value != self._value:
            self._value = value
            self.valueChanged.emit(value)
            self.update()

    def _track(self) -> QRectF:
        return QRectF(13, self.height() / 2 - 5, self.width() - 26, 10)

    def _value_at(self, x: float) -> int:
        t = self._track()
        frac = max(0.0, min(1.0, (x - t.left()) / max(1.0, t.width())))
        return round(self.minimum + frac * (self.maximum - self.minimum))

    def mousePressEvent(self, e):
        self.setValue(self._value_at(e.position().x()))

    def mouseMoveEvent(self, e):
        self.setValue(self._value_at(e.position().x()))

    def wheelEvent(self, e):
        e.ignore()          # the mouse wheel scrolls the page, it never changes the value

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Right, Qt.Key.Key_Up):
            self.setValue(self._value + 1)
        elif e.key() in (Qt.Key.Key_Left, Qt.Key.Key_Down):
            self.setValue(self._value - 1)
        else:
            super().keyPressEvent(e)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self._track()
        paint_inset(p, t, 5, 2, 3)
        frac = (self._value - self.minimum) / max(1, self.maximum - self.minimum)
        x = t.left() + frac * t.width()
        grad = QLinearGradient(t.topLeft(), t.topRight())
        grad.setColorAt(0, QColor(T.accent))
        grad.setColorAt(1, QColor(T.accent2))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawPath(rounded(QRectF(t.left() + 2, t.top() + 2, max(6, x - t.left()), t.height() - 4), 3))
        # ticks
        p.setBrush(QColor(T.muted))
        steps = self.maximum - self.minimum
        if steps <= 20:
            for i in range(steps + 1):
                tx = t.left() + i / max(1, steps) * t.width()
                p.drawEllipse(QPointF(tx, t.bottom() + 6), 1.2, 1.2)
        knob = QRectF(x - 11, self.height() / 2 - 11, 22, 22)
        paint_raised(p, knob, 11, 2, 3)
        p.setBrush(QColor(T.accent))
        p.drawEllipse(knob.center(), 3.5, 3.5)


class Segmented(QWidget):
    """Inset track with a raised knob sliding behind the selected option."""

    changed = Signal(int)

    def __init__(self, options: list[str], parent=None, current: int = 0, width_per: int = 110):
        super().__init__(parent)
        self.options = options
        self._index = current
        self._pos = float(current)
        self.width_per = width_per
        self.setFont(ui_font(10.5, QFont.Weight.DemiBold))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(width_per * len(options) + 12, 48)
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(220)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.anim.valueChanged.connect(self._on_anim)

    def _on_anim(self, value):
        self._pos = float(value)
        self.update()

    def index(self) -> int:
        return self._index

    def setIndex(self, index: int, animate: bool = True) -> None:
        if index == self._index:
            return
        self._index = index
        if animate:
            self.anim.stop()
            self.anim.setStartValue(self._pos)
            self.anim.setEndValue(float(index))
            self.anim.start()
        else:
            self._pos = float(index)
            self.update()
        self.changed.emit(index)

    def mousePressEvent(self, e):
        if not self.isEnabled():
            return
        idx = int((e.position().x() - 6) // self.width_per)
        self.setIndex(max(0, min(len(self.options) - 1, idx)))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(self.rect())
        paint_inset(p, track, 16, 3, 5)
        knob = QRectF(6 + self._pos * self.width_per, 6, self.width_per, track.height() - 12)
        p.save()
        p.setClipPath(rounded(track, 16))
        paint_raised(p, knob, 12, 2, 3)
        p.restore()
        p.setFont(self.font())
        for i, label in enumerate(self.options):
            r = QRectF(6 + i * self.width_per, 6, self.width_per, track.height() - 12)
            active = i == self._index
            p.setPen(QColor(T.accent if active and self.isEnabled() else T.muted))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, label)


class NeuSwitch(QAbstractButton):
    """A small on/off switch for boolean settings."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(64, 34)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(self.rect()).adjusted(1, 4, -1, -4)
        paint_inset(p, track, 13, 2, 4)
        x = track.right() - 24 if self.isChecked() else track.left() + 4
        knob = QRectF(x, track.top() + 3, 20, track.height() - 6)
        p.setPen(Qt.PenStyle.NoPen)
        if self.isChecked():
            grad = QLinearGradient(knob.topLeft(), knob.bottomRight())
            grad.setColorAt(0, QColor(T.accent))
            grad.setColorAt(1, QColor(T.accent2))
            p.setBrush(grad)
        else:
            p.setBrush(QColor(T.knob))
        p.drawEllipse(knob)


# ----------------------------------------------------------------- progress
class NeuProgress(QWidget):
    """Label row + inset track with a gradient fill and an ETA."""

    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        self.label = label
        self.fraction = 0.0
        self.status = ""
        self.eta_text = "--:--"
        self.busy = False
        self._phase = 0.0
        self.setFont(ui_font(9.5))
        self.setMinimumHeight(46)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(30)

    def _tick(self):
        if self.busy:
            self._phase = (self._phase + 0.012) % 1.0
            self.update()

    def set_state(self, fraction: float, status: str, eta_text: str, busy: bool) -> None:
        self.fraction, self.status, self.eta_text, self.busy = fraction, status, eta_text, busy
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        p.setFont(ui_font(9.5, QFont.Weight.DemiBold))
        p.setPen(QColor(T.text))
        p.drawText(QRectF(4, 0, w / 2, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.label)
        p.setFont(ui_font(9))
        p.setPen(QColor(T.muted))
        right = f"{self.status}   {int(self.fraction * 100)}%   {self.eta_text}"
        elided = QFontMetrics(p.font()).elidedText(right, Qt.TextElideMode.ElideLeft, int(w * 0.75))
        p.drawText(QRectF(w * 0.25, 0, w * 0.75 - 4, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, elided)
        track = QRectF(0, 24, w, 18)
        paint_inset(p, track, 9, 2, 3)
        inner = track.adjusted(3, 3, -3, -3)
        grad = QLinearGradient(inner.topLeft(), inner.topRight())
        grad.setColorAt(0, QColor(T.accent))
        grad.setColorAt(1, QColor(T.accent2))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        if self.busy and self.fraction <= 0:
            seg = inner.width() * 0.22
            x = inner.left() + (inner.width() - seg) * (0.5 - 0.5 * math.cos(self._phase * 6.283))
            p.drawPath(rounded(QRectF(x, inner.top(), seg, inner.height()), 6))
        elif self.fraction > 0:
            p.drawPath(rounded(QRectF(inner.left(), inner.top(), max(12, inner.width() * self.fraction),
                                      inner.height()), 6))


# ----------------------------------------------------------------- thumbnails
class ThumbCard(QWidget):
    """Raised card showing a thumbnail. Click selects, double-click previews."""

    clicked = Signal(object)
    doubleClicked = Signal(object)

    def __init__(self, thumb, parent=None):
        super().__init__(parent)
        self.thumb = thumb
        self.pixmap = QPixmap(thumb.path)
        self.selected = False
        self._hover = False
        self.dist, self.blur = 5, 7
        self.m = margin(self.dist, self.blur)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to select · double-click to preview")
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.timeout.connect(lambda: self.clicked.emit(self))
        self._scaled: QPixmap | None = None

    def set_body_size(self, w: int, h: int) -> None:
        self.setFixedSize(w + 2 * self.m, h + 2 * self.m)
        self._scaled = None

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            from PySide6.QtWidgets import QApplication
            self._click_timer.start(QApplication.doubleClickInterval())

    def mouseDoubleClickEvent(self, e):
        self._click_timer.stop()
        self.doubleClicked.emit(self)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        body = QRectF(self.rect()).adjusted(self.m, self.m, -self.m, -self.m)
        paint_raised(p, body, 14, self.dist + (1 if self._hover else 0), self.blur)
        inner = body.adjusted(5, 5, -5, -5)
        if self._scaled is None or self._scaled.size() != inner.size().toSize():
            self._scaled = self.pixmap.scaled(inner.size().toSize(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                              Qt.TransformationMode.SmoothTransformation)
        p.save()
        p.setClipPath(rounded(inner, 10))
        p.drawPixmap(inner.topLeft(), self._scaled)
        if not self.selected and self._hover:
            p.fillRect(inner, QColor(255, 255, 255, 25))
        p.restore()
        if self.selected:
            pen = QPen(QColor(T.accent), 3)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(rounded(inner.adjusted(1.5, 1.5, -1.5, -1.5), 9))
            badge = QRectF(inner.right() - 30, inner.top() + 8, 22, 22)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(T.accent))
            p.drawEllipse(badge)
            p.setPen(QPen(QColor("white"), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawPolyline([QPointF(badge.left() + 6, badge.center().y()),
                            QPointF(badge.left() + 10, badge.bottom() - 7),
                            QPointF(badge.right() - 5, badge.top() + 7)])


def hbox(*widgets, spacing=12, margins=(0, 0, 0, 0)) -> QHBoxLayout:
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for w in widgets:
        if w is None:
            lay.addStretch(1)
        elif isinstance(w, int):
            lay.addSpacing(w)
        else:
            lay.addWidget(w)
    return lay


def app_icon_pixmap(size: int = 128) -> QPixmap:
    """A small iris glyph drawn in code (no image files needed)."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r = QRectF(4, 4, size - 8, size - 8)
    p.setPen(QPen(QColor("#C3CBDA"), max(1.0, size / 64)))
    p.setBrush(QColor("#EEF1F7"))
    p.drawEllipse(r)
    p.setPen(Qt.PenStyle.NoPen)
    grad = QLinearGradient(r.topLeft(), r.bottomRight())
    grad.setColorAt(0, QColor(T.accent))
    grad.setColorAt(1, QColor(T.accent2))
    p.setBrush(grad)
    p.drawEllipse(r.adjusted(size * 0.18, size * 0.18, -size * 0.18, -size * 0.18))
    p.setBrush(QColor("#1B1F2B"))
    p.drawEllipse(r.adjusted(size * 0.34, size * 0.34, -size * 0.34, -size * 0.34))
    p.setBrush(QColor(255, 255, 255, 220))
    p.drawEllipse(QRectF(size * 0.52, size * 0.34, size * 0.09, size * 0.09))
    p.end()
    return pm
