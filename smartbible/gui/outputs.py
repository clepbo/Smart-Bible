"""The four displays (Options → Configure → Display): each has a source
(Bible text in chosen versions, or a mirror of another display), a theme, and
up to three destinations: a window on a screen, an NDI source, and data
files (data.xml + image.png) for vMix/OBS."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Signal

from ..config import MAX_DISPLAYS, OUTPUT_DISPLAY, SOURCE_MIRROR, Settings
from ..dataout import write_text_files
from ..display import DisplayWindow, NdiOutput
from ..engine import user_dir
from ..presenter import Presenter, Slide
from ..render import render_image
from ..themes import Theme, ThemeStore

STATE_OFF, STATE_HIDDEN, STATE_LIVE, STATE_FROZEN = "off", "hidden", "live", "frozen"


def data_folder(settings: Settings, i: int) -> Path:
    cfg = settings.displays[i]
    if cfg.data_folder:
        return Path(cfg.data_folder)
    return user_dir() / ("output" if i == 0 else f"output-{i + 1}")


class OutputManager(QObject):
    message = Signal(str)

    def __init__(self, settings: Settings, themes: ThemeStore, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.themes = themes
        self.windows: list[DisplayWindow | None] = [None] * MAX_DISPLAYS
        self.ndi: list[NdiOutput | None] = [None] * MAX_DISPLAYS
        self.ndi_names: list[str] = [""] * MAX_DISPLAYS
        self.errors: dict[int, str] = {}
        self.content: list[tuple[Slide | None, Theme]] = [(None, Theme())] * MAX_DISPLAYS
        self._written: list[tuple | None] = [None] * MAX_DISPLAYS
        self.frozen = False
        # AutoPlay can override display 1's theme and the transition while it plays.
        self.theme_override: Theme | None = None
        self.transition_override: tuple[str, int] | None = None
        self.progress: float | None = None

    # ------------------------------------------------------------ set-up
    def active(self) -> bool:
        return self.settings.output == OUTPUT_DISPLAY

    def theme_for(self, i: int, main: Theme) -> Theme:
        if i == 0 and self.theme_override is not None:
            return self.theme_override
        name = self.settings.displays[i].theme
        return self.themes.get(name) if name and name in self.themes.themes else main

    def apply(self) -> None:
        """Open, move or close windows and NDI senders to match the settings."""
        s = self.settings
        self.errors.clear()
        for i, cfg in enumerate(s.displays):
            on = self.active() and cfg.enabled
            win = self.windows[i]
            if on and cfg.window:
                if win is None:
                    win = self.windows[i] = DisplayWindow(f"Smart Bible Display {i + 1}")
                custom = (cfg.x, cfg.y, cfg.width, cfg.height) if cfg.coverage == "custom" else None
                if not win.place(cfg.screen, custom):
                    if i == 0:
                        self.errors[i] = "Only one screen found: press F11 to open Display 1 as a window."
                    else:
                        self.errors[i] = f"Display {i + 1}: screen {cfg.screen + 1} not found."
            elif win is not None:
                win.hide()
            name = cfg.ndi_name or f"Smart Bible {i + 1}"
            sender = self.ndi[i]
            if sender is not None and (not (on and cfg.ndi) or self.ndi_names[i] != name):
                sender.close()
                self.ndi[i] = sender = None
            if on and cfg.ndi and sender is None:
                try:
                    self.ndi[i] = NdiOutput(name, self)
                    self.ndi_names[i] = name
                except Exception as exc:
                    self.errors[i] = f"Display {i + 1} NDI: {exc}"
            self._written[i] = None
        for msg in self.errors.values():
            self.message.emit(msg)

    def toggle_windowed(self, i: int = 0) -> None:
        """F11: show Display 1 as an ordinary window (single-screen set-ups), or close it."""
        if not self.active():
            return
        win = self.windows[i]
        if win is None:
            win = self.windows[i] = DisplayWindow(f"Smart Bible Display {i + 1}")
        if win.isVisible():
            win.hide()
            return
        cfg = self.settings.displays[i]
        if not win.place(cfg.screen):
            win.place_windowed()

    # ------------------------------------------------------------ content
    def compute(self, presenter: Presenter | None, main: Theme) -> list[tuple[Slide | None, Theme]]:
        s = self.settings
        out: list[tuple[Slide | None, Theme]] = [(None, main)] * MAX_DISPLAYS
        live = presenter.live if presenter else None
        for i, cfg in enumerate(s.displays):
            if not cfg.enabled or cfg.source == SOURCE_MIRROR:
                continue
            slide = live
            if i > 0 and cfg.versions and presenter is not None and live is not None:
                slide = (presenter.mirror(cfg.versions) if not presenter.frozen else None) or live
            out[i] = (slide, self.theme_for(i, main))
        for i, cfg in enumerate(s.displays):
            if cfg.enabled and cfg.source == SOURCE_MIRROR:
                j = cfg.mirror_of - 1
                if 0 <= j < MAX_DISPLAYS and j != i and s.displays[j].enabled and s.displays[j].source != SOURCE_MIRROR:
                    out[i] = out[j]
        return out

    def update(self, presenter: Presenter | None, main: Theme, animate: bool = True) -> None:
        s = self.settings
        self.frozen = bool(presenter and presenter.frozen)
        new = self.compute(presenter, main)
        # While frozen the projector keeps what it had (except theme edits).
        if self.frozen:
            new = [(old[0], theme) for old, (_, theme) in zip(self.content, new)]
        self.content = new
        if not self.active():
            return
        effect, ms = self.transition_override or (s.transition, s.transition_ms)
        for i, cfg in enumerate(s.displays):
            slide, theme = new[i]
            for target in (self.windows[i], self.ndi[i]):
                if target is None:
                    continue
                target.comp.transition = effect
                target.comp.transition_ms = ms
                target.comp.show_background_when_hidden = s.hidden_shows_background
                target.comp.progress = self.progress if i == 0 else None
                ap = s.autoplay
                target.comp.progress_color = ap.progress_color
                target.comp.progress_thickness = ap.progress_thickness
                target.comp.progress_position = ap.progress_position
                if target is self.windows[i] and not target.isVisible():
                    target.comp.set_content(slide, theme, False, None)
                else:
                    target.set_content(slide, theme, animate=animate)
            if cfg.enabled and cfg.data:
                self._write_data(i, slide, theme)

    def set_progress(self, value: float | None) -> None:
        self.progress = value
        for win in (self.windows[0], self.ndi[0]):
            if win is not None:
                win.comp.set_progress(value)

    def _write_data(self, i: int, slide: Slide | None, theme: Theme) -> None:
        key = (id(slide), id(theme), slide is None)
        if self._written[i] == key:
            return
        self._written[i] = key
        cfg = self.settings.displays[i]
        folder = data_folder(self.settings, i)
        try:
            image = None
            if cfg.data_png:
                folder.mkdir(parents=True, exist_ok=True)
                image = folder / "image.png"
                tmp = folder / "image.tmp.png"
                render_image(slide, theme).save(str(tmp), "PNG")
                tmp.replace(image)
            write_text_files(folder, slide, image)
        except OSError as exc:
            self.message.emit(f"Could not write data output for display {i + 1}: {exc}")

    # ------------------------------------------------------------ state
    def state(self, i: int) -> str:
        cfg = self.settings.displays[i]
        if not cfg.enabled or not self.active():
            return STATE_OFF
        if self.content[i][0] is None:
            return STATE_HIDDEN
        return STATE_FROZEN if self.frozen else STATE_LIVE

    def destinations(self, i: int) -> str:
        cfg = self.settings.displays[i]
        parts = []
        win = self.windows[i]
        if cfg.window:
            if win is not None and win.isVisible():
                where = f"screen {win.screen_index + 1}" if win.screen_index >= 0 else "window"
                parts.append(f"Window ({where})")
            else:
                parts.append("Window (off)")
        if cfg.ndi:
            parts.append("NDI" if self.ndi[i] is not None else "NDI (unavailable)")
        if cfg.data:
            parts.append("Data")
        return ", ".join(parts) or "no destination"

    def close(self) -> None:
        for i in range(MAX_DISPLAYS):
            if self.windows[i] is not None:
                self.windows[i].close()
            if self.ndi[i] is not None:
                self.ndi[i].close()
                self.ndi[i] = None
