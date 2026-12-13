"""Output surfaces: projector windows, the operator's monitor, NDI senders,
and system-wide hotkeys.

Each output owns a ``Compositor`` that turns (slide, theme) into frames:
the background (static, animated gradient or video) plus a cached text layer,
and plays the transition between the previous and the next slide.
"""

from __future__ import annotations

import math
import random
import sys
import time

from PySide6.QtCore import QAbstractNativeEventFilter, QByteArray, QObject, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from .presenter import Slide
from .render import draw_background, draw_slide, render_image
from .themes import BG_VIDEO, Theme

TRANSITIONS = [
    "Cut", "Fade", "Fade through black", "Slide left", "Slide right", "Slide up", "Slide down",
    "Push left", "Push right", "Push up", "Push down", "Wipe left", "Wipe right", "Wipe up",
    "Wipe down", "Zoom in", "Zoom out", "Iris", "Blinds", "Random",
]
FPS = 30


# ---------------------------------------------------------------- video


class VideoBackground(QObject):
    """A looping video decoded with Qt Multimedia; emits each new frame."""

    frame_ready = Signal()
    _shared: dict[str, "VideoBackground"] = {}

    def __init__(self, path: str):
        super().__init__()
        self.path = path
        self.frame = QImage()
        self.error = ""
        self.users = 0
        try:
            from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
        except ImportError:
            self.error = "Video backgrounds need the PySide6-Addons package."
            return
        self.player = QMediaPlayer(self)
        self.sink = QVideoSink(self)
        self.player.setVideoSink(self.sink)
        self.player.setLoops(QMediaPlayer.Infinite)
        self.sink.videoFrameChanged.connect(self._on_frame)
        self.player.errorOccurred.connect(lambda _e, msg: setattr(self, "error", msg))
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()

    def _on_frame(self, frame) -> None:
        img = frame.toImage()
        if not img.isNull():
            self.frame = img
            self.frame_ready.emit()

    def set_speed(self, speed: float) -> None:
        if hasattr(self, "player"):
            self.player.setPlaybackRate(max(0.25, min(4.0, speed)))

    @classmethod
    def acquire(cls, path: str) -> "VideoBackground":
        vb = cls._shared.get(path)
        if vb is None:
            vb = cls._shared[path] = VideoBackground(path)
        vb.users += 1
        return vb

    def release(self) -> None:
        self.users -= 1
        if self.users <= 0:
            if hasattr(self, "player"):
                self.player.stop()
            VideoBackground._shared.pop(self.path, None)
            self.deleteLater()


# ---------------------------------------------------------------- compositor


class Compositor(QObject):
    """Produces frames for one output and plays transitions between slides."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.theme = Theme()
        self.slide: Slide | None = None
        self.show_background_when_hidden = True
        self.transition = "Fade"
        self.transition_ms = 400
        self._effect = "Fade"
        self._old: QImage | None = None
        self._start = 0.0
        self._mix = 1.0
        self._text_cache: tuple | None = None
        self._video: VideoBackground | None = None
        self._t0 = time.monotonic()
        self.timer = QTimer(self, interval=int(1000 / FPS), timeout=self._tick)
        # AutoPlay progress line: fraction 0-1 (None = off) and its look.
        self.progress: float | None = None
        self.progress_color = "#ccffffff"
        self.progress_thickness = 4
        self.progress_position = "bottom"

    def set_progress(self, value: float | None) -> None:
        if value != self.progress:
            self.progress = value
            self.changed.emit()

    # ------------------------------------------------------------ state
    def set_content(self, slide: Slide | None, theme: Theme, animate: bool, last_frame: QImage | None) -> None:
        theme_changed = theme is not self.theme
        if animate and self.transition != "Cut" and self.transition_ms > 0 and last_frame is not None:
            self._old = last_frame
            self._effect = random.choice(TRANSITIONS[1:-1]) if self.transition == "Random" else self.transition
            self._start = time.monotonic()
            self._mix = 0.0
        else:
            self._old = None
            self._mix = 1.0
        self.slide = slide
        self.theme = theme
        if theme_changed:
            self._sync_video()
        self._text_cache = None
        self._update_timer()
        self.changed.emit()

    def _sync_video(self) -> None:
        want = self.theme.bg_video if self.theme.background == BG_VIDEO and self.theme.bg_video else ""
        if self._video is not None and self._video.path != want:
            self._video.frame_ready.disconnect(self.changed)
            self._video.release()
            self._video = None
        if want and self._video is None:
            self._video = VideoBackground.acquire(want)
            self._video.set_speed(self.theme.video_speed)
            self._video.frame_ready.connect(self.changed)

    def _update_timer(self) -> None:
        moving = self.theme.is_moving and (self.slide is not None or self.show_background_when_hidden)
        if (moving or self._mix < 1.0) and not self.timer.isActive():
            self.timer.start()
        elif not moving and self._mix >= 1.0:
            self.timer.stop()

    def _tick(self) -> None:
        if self._mix < 1.0:
            self._mix = min(1.0, (time.monotonic() - self._start) * 1000 / max(1, self.transition_ms))
            if self._mix >= 1.0:
                self._old = None
        self._update_timer()
        self.changed.emit()

    def stop(self) -> None:
        self.timer.stop()
        if self._video is not None:
            self._video.release()
            self._video = None

    @property
    def video_error(self) -> str:
        return self._video.error if self._video else ""

    # ------------------------------------------------------------ frames
    def _text_layer(self, w: int, h: int) -> QImage:
        key = (w, h, id(self.slide), id(self.theme))
        if self._text_cache is None or self._text_cache[0] != key:
            img = render_image(self.slide, self.theme, w, h, background=False)
            self._text_cache = (key, img)
        return self._text_cache[1]

    def current(self, w: int, h: int) -> QImage:
        """The settled frame (no transition) at the given size."""
        img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0, 0, w, h)
        if self.slide is None and not self.show_background_when_hidden:
            p.fillRect(rect, Qt.black)
        else:
            t = time.monotonic() - self._t0
            frame = self._video.frame if self._video else None
            draw_background(p, rect, self.theme, t, frame)
            if self.slide is not None:
                if self.theme.is_moving:
                    p.drawImage(0, 0, self._text_layer(w, h))
                else:
                    draw_slide(p, rect, self.slide, self.theme, background=False)
        p.end()
        return img

    def frame(self, w: int, h: int) -> QImage:
        """The frame to show now, including any transition in progress."""
        new = self.current(w, h)
        if self._old is not None and self._mix < 1.0:
            old = self._old if self._old.size() == new.size() else self._old.scaled(w, h)
            new = blend(old, new, ease(self._mix), self._effect)
        if self.progress is not None and self.slide is not None:
            self._draw_progress(new, w, h)
        return new

    def _draw_progress(self, img: QImage, w: int, h: int) -> None:
        from .render import qcolor

        thick = max(1.0, self.progress_thickness * h / 1080)
        y = 0 if self.progress_position == "top" else h - thick
        p = QPainter(img)
        p.fillRect(QRectF(0, y, w * max(0.0, min(1.0, self.progress)), thick), qcolor(self.progress_color))
        p.end()


def ease(x: float) -> float:
    return 0.5 - math.cos(math.pi * max(0.0, min(1.0, x))) / 2


def blend(old: QImage, new: QImage, m: float, effect: str) -> QImage:
    """Mix two frames for transition progress m (0 = old, 1 = new)."""
    w, h = new.width(), new.height()
    out = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.black)
    p = QPainter(out)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    if effect == "Fade":
        p.drawImage(0, 0, old)
        p.setOpacity(m)
        p.drawImage(0, 0, new)
    elif effect == "Fade through black":
        if m < 0.5:
            p.setOpacity(1 - m * 2)
            p.drawImage(0, 0, old)
        else:
            p.setOpacity((m - 0.5) * 2)
            p.drawImage(0, 0, new)
    elif effect.startswith(("Slide", "Push")):
        dx, dy = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}[effect.split()[-1]]
        if effect.startswith("Push"):
            p.drawImage(QPointF(dx * w * m, dy * h * m), old)
        else:
            p.drawImage(0, 0, old)
        p.drawImage(QPointF(-dx * w * (1 - m), -dy * h * (1 - m)), new)
    elif effect.startswith("Wipe"):
        p.drawImage(0, 0, old)
        side = effect.split()[-1]
        clip = {
            "left": QRectF(w * (1 - m), 0, w * m, h),
            "right": QRectF(0, 0, w * m, h),
            "up": QRectF(0, h * (1 - m), w, h * m),
            "down": QRectF(0, 0, w, h * m),
        }[side]
        p.setClipRect(clip)
        p.drawImage(0, 0, new)
    elif effect in ("Zoom in", "Zoom out"):
        p.drawImage(0, 0, old)
        s = (0.6 + 0.4 * m) if effect == "Zoom in" else (1.4 - 0.4 * m)
        p.setOpacity(m)
        p.translate(w / 2, h / 2)
        p.scale(s, s)
        p.drawImage(QPointF(-w / 2, -h / 2), new)
    elif effect == "Iris":
        p.drawImage(0, 0, old)
        from PySide6.QtGui import QPainterPath

        r = math.hypot(w, h) / 2 * m
        path = QPainterPath()
        path.addEllipse(QPointF(w / 2, h / 2), r, r)
        p.setClipPath(path)
        p.drawImage(0, 0, new)
    elif effect == "Blinds":
        p.drawImage(0, 0, old)
        n = 10
        bh = h / n
        for i in range(n):
            p.setClipRect(QRectF(0, i * bh, w, bh * m))
            p.drawImage(0, 0, new)
    else:
        p.drawImage(0, 0, new)
    p.end()
    return out


# ---------------------------------------------------------------- widgets


class SlideCanvas(QWidget):
    """A widget that shows a Compositor's frames."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.comp = Compositor(self)
        self.comp.changed.connect(self.update)
        self._last: QImage | None = None

    # Convenience pass-throughs used by the main window.
    @property
    def theme(self) -> Theme:
        return self.comp.theme

    @property
    def slide(self) -> Slide | None:
        return self.comp.slide

    @property
    def transition_ms(self) -> int:
        return self.comp.transition_ms

    @transition_ms.setter
    def transition_ms(self, ms: int) -> None:
        self.comp.transition_ms = ms

    @property
    def show_background_when_hidden(self) -> bool:
        return self.comp.show_background_when_hidden

    @show_background_when_hidden.setter
    def show_background_when_hidden(self, on: bool) -> None:
        self.comp.show_background_when_hidden = on

    def _px(self) -> tuple[int, int]:
        r = self.devicePixelRatioF()
        return max(2, int(self.width() * r)), max(2, int(self.height() * r))

    def set_content(self, slide: Slide | None, theme: Theme | None = None, animate: bool = True) -> None:
        w, h = self._px()
        last = self.comp.current(w, h) if (animate and self.isVisible() and self._last is not None) else None
        self.comp.set_content(slide, theme or self.comp.theme, animate and self.isVisible(), last)
        self.update()

    def paintEvent(self, _event) -> None:
        w, h = self._px()
        img = self.comp.frame(w, h)
        img.setDevicePixelRatio(self.devicePixelRatioF())
        self._last = img
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.black)
        p.drawImage(0, 0, img)
        p.end()

    def closeEvent(self, event) -> None:
        self.comp.stop()
        super().closeEvent(event)


class DisplayWindow(SlideCanvas):
    """Borderless window covering a screen (or part of one)."""

    def __init__(self, title: str = "Smart Bible Display"):
        super().__init__(None)
        self.setWindowTitle(title)
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setCursor(Qt.BlankCursor)
        self.screen_index = -1

    def place(self, screen_index: int, custom: tuple[int, int, int, int] | None = None) -> bool:
        """Cover the given screen (-1 = the last screen when there are two or more),
        or a custom area (x, y, width, height in desktop pixels).
        Returns False (and hides) when no separate screen is available."""
        screens = QGuiApplication.screens()
        if custom and custom[2] > 0 and custom[3] > 0:
            self.screen_index = screen_index
            self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
            self.setGeometry(*custom)
            self.show()
            return True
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
    """The operator's 16:9 view of a display (or the preview)."""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.comp.transition = "Cut"
        self.aspect = 16 / 9
        self.badge = ""
        self.badge_color = QColor("#888")
        self.setMinimumSize(200, 112)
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


class NdiOutput(QObject):
    """Sends a Compositor's frames to NDI at 1920×1080 (on change, and at a
    low rate otherwise so receivers keep the picture)."""

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        from .ndi import NdiSender

        self.sender = NdiSender(name)
        self.comp = Compositor(self)
        self.comp.transition = "Fade"
        self.comp.changed.connect(self._send)
        self.keepalive = QTimer(self, interval=500, timeout=self._send)
        self.keepalive.start()
        self.size = (1920, 1080)

    def set_content(self, slide, theme, animate: bool = True) -> None:
        last = self.comp.current(*self.size) if animate else None
        self.comp.set_content(slide, theme, animate, last)
        self._send()

    def _send(self) -> None:
        try:
            self.sender.send(self.comp.frame(*self.size))
        except Exception:
            pass

    def close(self) -> None:
        self.keepalive.stop()
        self.comp.stop()
        self.sender.close()


# ---------------------------------------------------------------- hotkeys


class GlobalHotkeys(QAbstractNativeEventFilter):
    """System-wide hotkeys on Windows (RegisterHotKey), so the operator can
    show/hide/step verses from any program. A no-op on other systems."""

    WM_HOTKEY = 0x0312
    MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x0002, 0x0004, 0x4000
    KEYS = [
        ("show", 0x79),  # F10
        ("hide", 0x77),  # F8
        ("freeze", 0x78),  # F9
        ("next", 0x28),  # Down
        ("prev", 0x26),  # Up
        ("forward", 0x6B),  # numpad +
        ("forward", 0xBB),  # = / + key
        ("back", 0x6D),  # numpad -
        ("back", 0xBD),  # - key
        ("activate", 0x20),  # Space
    ]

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
        for i, (name, vk) in enumerate(self.KEYS, start=0xB100):
            if user32.RegisterHotKey(None, i, mods, vk):
                self.registered[i] = name
            elif name not in self.failed:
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
