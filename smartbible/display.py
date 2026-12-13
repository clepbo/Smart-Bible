"""The projector window, the operator's monitor, and system-wide hotkeys."""

from __future__ import annotations

import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QByteArray, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from .presenter import Slide
from .render import render_image
from .themes import Theme


class SlideCanvas(QWidget):
    """Paints a slide with a cross-fade transition. Base for display and monitor."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.theme = Theme()
        self.slide: Slide | None = None
        self.show_background_when_hidden = True
        self.transition_ms = 300
        self._old: QImage | None = None
        self._new: QImage | None = None
        self._mix = 1.0
        self._anim = QVariantAnimation(self, startValue=0.0, endValue=1.0)
        self._anim.valueChanged.connect(self._on_anim)

    def _on_anim(self, value) -> None:
        self._mix = float(value)
        self.update()

    def _frame(self) -> QImage:
        size = self.size() * self.devicePixelRatioF()
        w, h = max(2, size.width()), max(2, size.height())
        if self.slide is None and not self.show_background_when_hidden:
            img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
            img.fill(Qt.black)
            return img
        return render_image(self.slide, self.theme, w, h)

    def set_content(self, slide: Slide | None, theme: Theme | None = None, animate: bool = True) -> None:
        if theme is not None:
            self.theme = theme
        old = self._new if self._new is not None and self._new.size() == (self.size() * self.devicePixelRatioF()) else None
        self.slide = slide
        self._new = self._frame()
        if animate and old is not None and self.transition_ms > 0 and self.isVisible():
            self._old = old
            self._anim.stop()
            self._anim.setDuration(self.transition_ms)
            self._mix = 0.0
            self._anim.start()
        else:
            self._old = None
            self._mix = 1.0
        self.update()

    def resizeEvent(self, event) -> None:
        self._new = self._frame()
        self._old = None
        super().resizeEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if self._new is None or self._new.size() != self.size() * self.devicePixelRatioF():
            self._new = self._frame()
        r = QRectF(self.rect())
        p.fillRect(r, Qt.black)
        if self._old is not None and self._mix < 1.0:
            p.drawImage(r, self._old)
            p.setOpacity(self._mix)
        p.drawImage(r, self._new)
        p.end()


class DisplayWindow(SlideCanvas):
    """Borderless full-screen window on the projector screen."""

    def __init__(self, title: str = "Smart Bible Display"):
        super().__init__(None)
        self.setWindowTitle(title)
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setCursor(Qt.BlankCursor)
        self.screen_index = -1

    def place(self, screen_index: int) -> bool:
        """Cover the given screen. -1 = the last screen when there are two or more.
        Returns False (and hides) when no separate screen is available."""
        screens = QGuiApplication.screens()
        if screen_index < 0:
            screen_index = len(screens) - 1 if len(screens) > 1 else -1
        if screen_index < 0 or screen_index >= len(screens):
            self.hide()
            self.screen_index = -1
            return False
        self.screen_index = screen_index
        screen = screens[screen_index]
        if self.windowHandle() is None:
            self.create()
        self.windowHandle().setScreen(screen)
        self.setGeometry(screen.geometry())
        self.showFullScreen()
        return True

    def place_windowed(self) -> None:
        """For single-screen setups and testing: an ordinary resizable window."""
        self.screen_index = -1
        self.setWindowFlags(Qt.Window)
        self.setCursor(Qt.ArrowCursor)
        self.resize(960, 540)
        self.show()


class MonitorWidget(SlideCanvas):
    """The operator's 16:9 thumbnail of what is on the projector (or the preview)."""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.transition_ms = 0
        self.aspect = 16 / 9
        self.badge = ""
        self.badge_color = QColor("#888")
        self.setMinimumSize(240, 135)
        sp = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        sp.setHeightForWidth(True)
        self.setSizePolicy(sp)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, w: int) -> int:
        return int(w / self.aspect)

    def set_badge(self, text: str, color: str) -> None:
        self.badge, self.badge_color = text, QColor(color)
        self.update()

    def mousePressEvent(self, _event) -> None:
        self.clicked.emit()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self.badge:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        font = p.font()
        font.setBold(True)
        p.setFont(font)
        fm = p.fontMetrics()
        w = fm.horizontalAdvance(self.badge) + 16
        r = QRectF(6, 6, w, fm.height() + 6)
        p.setPen(Qt.NoPen)
        p.setBrush(self.badge_color)
        p.drawRoundedRect(r, 4, 4)
        p.setPen(QPen(Qt.white))
        p.drawText(r, Qt.AlignCenter, self.badge)
        p.end()


# ---------------------------------------------------------------- hotkeys


class GlobalHotkeys(QAbstractNativeEventFilter):
    """System-wide hotkeys on Windows (RegisterHotKey), so the operator can
    show/hide/step verses from any program. A no-op on other systems."""

    WM_HOTKEY = 0x0312
    MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x0002, 0x0004, 0x4000
    KEYS = {
        "show": 0x79,  # F10
        "hide": 0x77,  # F8
        "freeze": 0x78,  # F9
        "next": 0x28,  # Down
        "prev": 0x26,  # Up
        "forward": 0x27,  # Right: next program item
        "back": 0x25,  # Left: previous program item
        "activate": 0x20,  # Space: bring Smart Bible to the front
    }

    def __init__(self, callback):
        super().__init__()
        self.callback = callback
        self.registered: dict[int, str] = {}
        self.failed: list[str] = []

    def register(self) -> None:
        if sys.platform != "win32" or self.registered:
            return
        import ctypes

        user32 = ctypes.windll.user32
        mods = self.MOD_CONTROL | self.MOD_SHIFT | self.MOD_NOREPEAT
        for i, (name, vk) in enumerate(self.KEYS.items(), start=0xB100):
            if user32.RegisterHotKey(None, i, mods, vk):
                self.registered[i] = name
            else:
                self.failed.append(name)  # another program (e.g. BibleShow) owns it

    def unregister(self) -> None:
        if sys.platform != "win32":
            return
        import ctypes

        for i in self.registered:
            ctypes.windll.user32.UnregisterHotKey(None, i)
        self.registered.clear()
        self.failed.clear()

    def nativeEventFilter(self, event_type: QByteArray, message):
        if sys.platform != "win32" or not self.registered:
            return False, 0
        import ctypes.wintypes

        try:
            msg = ctypes.wintypes.MSG.from_address(int(message))
        except Exception:
            return False, 0
        if msg.message == self.WM_HOTKEY and msg.wParam in self.registered:
            self.callback(self.registered[msg.wParam])
            return True, 0
        return False, 0
