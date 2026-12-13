"""The Smart Bible main window: BibleShow-style panels that can be shown,
hidden, moved and resized (top bar), driving up to four displays.

How presenting works (as in BibleShow):

* choosing a passage (Reference, Browser, Program, History…) *views* it;
* **Show** puts it on screen; while showing, whatever you view goes on
  screen straight away;
* **Freeze** keeps the screen as it is while you look for the next passage;
  unfreezing shows what you have selected since;
* **Hide** clears the screen; **Preview** shows the selection in the Monitor only.
"""

from __future__ import annotations

import html
import json
import random
import sys
import threading
from dataclasses import asdict, replace
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QObject, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QAction, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QTextEdit,
    QToolBar,
    QWidget,
)

from .. import __version__, books, config
from ..ai import AIResolver
from ..bible import plain, split_key, verse_key
from ..bibleshow import BibleShowDriver, BibleShowError
from ..config import OUTPUT_BIBLESHOW, OUTPUT_CLIPBOARD, OUTPUT_DISPLAY, AutoPlayConfig, Settings
from ..display import GlobalHotkeys
from ..engine import app_root, build_engine, user_dir
from ..lists import AUTOPLAY_SUFFIX, PROGRAM_SUFFIX, AutoPlayTiming, RefList, expand_verses, key_ref, ref_from_text
from ..presenter import Presenter, Slide
from ..reference import Reference
from ..render import render_image
from ..search import SOURCE_LABELS, Result, SearchEngine
from ..themes import Theme, ThemeStore
from ..wordsearch import WordSearch, WordSearchOptions
from . import link
from .common import Task, short_label, skin_colors, skin_palette, skin_stylesheet
from .options import OptionsPanel
from .outputs import OutputManager
from .panels import (
    DB_BOOKS, DB_FAVORITES, DB_TOPICS, AutoPlayPanel, BrowserPanel, ControlPanel, HistoryPanel, MonitorPanel,
    ProgramPanel, ReferencePanel, SearchPanel, SmartSearchPanel,
)

SEARCH_DELAY_MS = 120
AI_DELAY_MS = 650
PLAYLIST_SUFFIX = ".sbplaylist"

PANELS = [
    ("reference", "Reference"),
    ("browser", "Browser"),
    ("control", "Control"),
    ("monitor", "Monitor"),
    ("options", "Options"),
    ("program", "Program"),
    ("search", "Search"),
    ("history", "History"),
    ("autoplay", "AutoPlay"),
    ("smart", "Smart search"),
]

KEYS_HELP = """<h3>Keyboard</h3><table>
<tr><td><b>F1</b></td><td>this help</td></tr>
<tr><td><b>F2</b></td><td>add the current passage to the Program</td></tr>
<tr><td><b>F3 / F4</b></td><td>load / save a Program</td></tr>
<tr><td><b>F5</b></td><td>type a reference (Reference box)</td></tr>
<tr><td><b>F6</b></td><td>word search box</td></tr>
<tr><td><b>F7</b></td><td>Preview on / off</td></tr>
<tr><td><b>F8</b></td><td>browse books and versions</td></tr>
<tr><td><b>F9</b></td><td>view the typed reference</td></tr>
<tr><td><b>F10</b></td><td>Show / Freeze / Unfreeze</td></tr>
<tr><td><b>F11</b></td><td>Display 1 as a window (one-screen set-ups)</td></tr>
<tr><td><b>F12</b></td><td>exit</td></tr>
<tr><td><b>Esc</b></td><td>hide, and stop AutoPlay</td></tr>
<tr><td><b>Enter</b></td><td>switch between show and hide</td></tr>
<tr><td><b>PgDn / PgUp</b></td><td>next / previous verse</td></tr>
<tr><td><b>+ / −</b></td><td>next / previous Program item</td></tr>
<tr><td><b>Ctrl+F</b></td><td>Smart search (quotes, topics, "what the preacher said")</td></tr>
</table>
<h3>System-wide (from any program)</h3><table>
<tr><td><b>Ctrl+Shift+F10</b></td><td>show</td></tr>
<tr><td><b>Ctrl+Shift+F8</b></td><td>hide</td></tr>
<tr><td><b>Ctrl+Shift+F9</b></td><td>freeze</td></tr>
<tr><td><b>Ctrl+Shift+↓ / ↑</b></td><td>next / previous verse</td></tr>
<tr><td><b>Ctrl+Shift++ / −</b></td><td>next / previous Program item</td></tr>
<tr><td><b>Ctrl+Shift+Space</b></td><td>bring Smart Bible to the front</td></tr>
</table>"""


def _typing(widget: QWidget | None) -> bool:
    """True when the keyboard focus is in a place where keys mean text."""
    if widget is None:
        return False
    if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)):
        return not (isinstance(widget, QTextEdit) and widget.isReadOnly())
    if isinstance(widget, QComboBox) and widget.isEditable():
        return True
    return False


class _ToolTipFilter(QObject):
    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings

    def eventFilter(self, obj, event) -> bool:
        return event.type() == QEvent.ToolTip and not self.settings.tooltips


class MainWindow(QMainWindow):
    hotkey_pressed = Signal(str)

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.engine: SearchEngine | None = None
        self.presenter: Presenter | None = None
        self.ai: AIResolver | None = None
        self.driver = BibleShowDriver(settings.bibleshow)
        self.themes = ThemeStore(user_dir() / "themes")
        self.outputs = OutputManager(settings, self.themes, self)
        self.outputs.message.connect(self._set_status)
        self.pool = QThreadPool.globalInstance()
        self._tasks: set[Task] = set()
        self._query_token = 0
        self._results: list[Result] = []
        self._ai_status = ""
        self._searchers: dict[str, WordSearch] = {}
        self.program = RefList()
        self.verselist = RefList()
        self.preview_mode = False
        self.monitor_display = 0
        self.options: OptionsPanel | None = None
        self.topics: dict[str, list[str]] = {}
        # AutoPlay state
        self.ap_keys: list[int] = []
        self.ap_pos = -1
        self.ap_running = False
        self.ap_preview = False
        self.ap_remaining = 0.0
        self.ap_total = 1.0
        self.ap_slide: Slide | None = None
        self.ap_theme: Theme | None = None
        self._last_broadcast = None

        self.hotkeys = GlobalHotkeys(self.hotkey_pressed.emit)
        self.hotkey_pressed.connect(self._on_global_hotkey, Qt.QueuedConnection)
        QApplication.instance().installNativeEventFilter(self.hotkeys)
        self.tooltip_filter = _ToolTipFilter(settings)
        QApplication.instance().installEventFilter(self.tooltip_filter)
        QApplication.instance().installEventFilter(self)

        self.instance = link.InstanceServer(config.PROFILE, self)
        self.instance.activate.connect(self._activate)
        self.follower = link.FollowClient(self)
        self.follower.state.connect(self._follow)
        self.follower.connected_changed.connect(lambda on: self._set_status("Connected to instance 1" if on else "Not connected to instance 1"))

        profile = "" if config.PROFILE <= 1 else f" [{config.PROFILE}]"
        self.base_title = f"Smart Bible {__version__}{profile}"
        self.setWindowTitle(self.base_title)
        self.resize(1500, 900)
        self.setDockNestingEnabled(True)
        self.setDockOptions(QMainWindow.AnimatedDocks | QMainWindow.AllowNestedDocks | QMainWindow.AllowTabbedDocks)
        self.apply_skin()
        self._build_docks()
        self._build_shortcuts()
        self._configure_ai()

        self.search_timer = QTimer(self, singleShot=True, interval=SEARCH_DELAY_MS, timeout=self._run_search)
        self.ai_timer = QTimer(self, singleShot=True, interval=AI_DELAY_MS, timeout=self._run_ai)
        self.status_timer = QTimer(self, interval=4000, timeout=self._refresh_status)
        self.status_timer.start()
        self.ap_timer = QTimer(self, interval=100, timeout=self._ap_tick)

        self._set_status("Loading Bibles…")
        task = Task(0, build_engine)
        task.signals.done.connect(self._engine_ready)
        task.signals.failed.connect(lambda _t, msg: QMessageBox.critical(self, "Smart Bible", msg))
        self._start(task)

    def _start(self, task: Task) -> None:
        self._tasks.add(task)
        task.setAutoDelete(False)
        task.signals.done.connect(lambda *_: self._tasks.discard(task))
        task.signals.failed.connect(lambda *_: self._tasks.discard(task))
        self.pool.start(task)

    # ============================================================ layout
    def _build_docks(self) -> None:
        self.docks: dict[str, QDockWidget] = {}
        bar = QToolBar("Panels")
        bar.setObjectName("panels")
        bar.setMovable(False)
        bar.setFloatable(False)
        self.addToolBar(Qt.TopToolBarArea, bar)
        for key, title in PANELS:
            dock = QDockWidget(title, self)
            dock.setObjectName(f"dock_{key}")
            dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable | QDockWidget.DockWidgetClosable)
            dock.setWidget(QLabel("Loading…", alignment=Qt.AlignCenter))
            self.docks[key] = dock
            act = dock.toggleViewAction()
            act.setText(title)
            act.setToolTip(f"Show or hide the {title} panel")
            bar.addAction(act)
        bar.addSeparator()
        bar.addAction(QAction("Help", self, toolTip="Keys and help (F1)", triggered=self.show_help))
        bar.addAction(QAction("Exit", self, toolTip="Close Smart Bible (F12)", triggered=self.close))
        self.monitor_panel = MonitorPanel()
        self.monitor = self.monitor_panel.monitor
        self.monitor_panel.display_chosen.connect(self._choose_monitor_display)
        self.monitor_panel.save_requested.connect(self.save_slide_image)
        self.docks["monitor"].setWidget(self.monitor_panel)
        self.control = ControlPanel()
        self.control.preview_toggled.connect(self.set_preview)
        self.control.show_freeze.connect(self.show_freeze)
        self.control.hide.connect(self.hide_live)
        self.control.step.connect(self.step)
        self.docks["control"].setWidget(self.control)
        self.freeze_btn = self.control.show_btn
        self.smart = SmartSearchPanel()
        self.search = self.smart.query
        self.smart.text_changed.connect(self._on_text)
        self.smart.key_pressed.connect(self._smart_key)
        self.smart.row_changed.connect(self._on_select)
        self.smart.activated.connect(lambda: self.show_current(go_live=True))
        self.docks["smart"].setWidget(self.smart)
        self.word = SearchPanel()
        self.word.search.connect(self.run_word_search)
        self.docks["search"].setWidget(self.word)
        self.history = HistoryPanel()
        self.history.activated_ref.connect(self._activated)
        self.history.to_program.connect(self._add_to_program)
        self.history.to_favorites.connect(self._add_favorite)
        self.history.cleared.connect(self._clear_history)
        self.docks["history"].setWidget(self.history)
        self.program_panel = ProgramPanel(self.program)
        self.program_panel.label = lambda ref: short_label(ref, self._primary_name())
        self.program_panel.activated_ref.connect(self._activated)
        self.program_panel.go.connect(self.program_go)
        self.program_panel.add.connect(self.program_add)
        self.program_panel.new.connect(self.program_new)
        self.program_panel.load.connect(self.program_load)
        self.program_panel.save.connect(self.program_save)
        self.docks["program"].setWidget(self.program_panel)
        self._default_layout()
        s = self.settings
        if s.window_geometry:
            self.restoreGeometry(QByteArray.fromBase64(s.window_geometry.encode()))
        if s.window_state:
            self.restoreState(QByteArray.fromBase64(s.window_state.encode()))
        if s.always_on_top:
            self.setWindowFlag(Qt.WindowStaysOnTopHint, True)

    def _default_layout(self) -> None:
        d = self.docks
        for dock in d.values():
            dock.setFloating(False)
            dock.show()
        self.addDockWidget(Qt.LeftDockWidgetArea, d["reference"])
        self.splitDockWidget(d["reference"], d["browser"], Qt.Horizontal)
        self.splitDockWidget(d["browser"], d["monitor"], Qt.Horizontal)
        self.splitDockWidget(d["monitor"], d["program"], Qt.Horizontal)
        self.splitDockWidget(d["program"], d["autoplay"], Qt.Horizontal)
        self.splitDockWidget(d["browser"], d["control"], Qt.Vertical)
        self.splitDockWidget(d["monitor"], d["options"], Qt.Vertical)
        self.splitDockWidget(d["program"], d["search"], Qt.Vertical)
        self.splitDockWidget(d["search"], d["history"], Qt.Vertical)
        self.tabifyDockWidget(d["search"], d["smart"])
        d["search"].raise_()
        self.resizeDocks([d["reference"], d["browser"], d["monitor"], d["program"], d["autoplay"]], [150, 300, 470, 160, 200], Qt.Horizontal)
        self.resizeDocks([d["browser"], d["control"]], [600, 130], Qt.Vertical)
        self.resizeDocks([d["monitor"], d["options"]], [330, 400], Qt.Vertical)
        self.resizeDocks([d["program"], d["search"], d["history"]], [270, 230, 200], Qt.Vertical)

    def reset_layout(self) -> None:
        self.settings.window_state = ""
        self._default_layout()

    def _build_shortcuts(self) -> None:
        for keys, slot in (
            ("F1", self.show_help),
            ("F2", self.program_add),
            ("F3", self.program_load),
            ("F4", self.program_save),
            ("F5", self._focus_reference),
            ("F6", self._focus_word_search),
            ("F7", lambda: self.control.preview.toggle()),
            ("F8", self._focus_books),
            ("F9", self._view_typed),
            ("F10", self.show_freeze),
            ("F11", self._toggle_display_window),
            ("F12", self.close),
            ("Ctrl+F", self._focus_smart),
            ("Ctrl+L", self._focus_smart),
            ("Ctrl+Shift+S", self.save_slide_image),
        ):
            QShortcut(QKeySequence(keys), self, activated=slot, context=Qt.ApplicationShortcut)

    def eventFilter(self, obj, event) -> bool:
        """BibleShow keys that must work anywhere in the window (but not while typing)."""
        if event.type() != QEvent.KeyPress or not isinstance(obj, QWidget) or obj.window() is not self:
            return False
        key, mods = event.key(), event.modifiers()
        if mods & (Qt.ControlModifier | Qt.AltModifier):
            return False
        focus = QApplication.focusWidget()
        if key == Qt.Key_Escape:
            self.hide_live()
            return True
        if key in (Qt.Key_PageDown, Qt.Key_PageUp) and not isinstance(focus, QAbstractItemView):
            self.step(1 if key == Qt.Key_PageDown else -1)
            return True
        if _typing(focus):
            return False
        if key in (Qt.Key_Plus, Qt.Key_Equal):
            self.program_go(1)
            return True
        if key in (Qt.Key_Minus, Qt.Key_Underscore):
            self.program_go(-1)
            return True
        if key in (Qt.Key_Return, Qt.Key_Enter) and not isinstance(focus, QAbstractItemView) and focus is not self.browser_view():
            self.show_hide()
            return True
        return False

    def browser_view(self):
        return self.browser.view if hasattr(self, "browser") else None

    # ============================================================ skin / prefs
    def apply_skin(self) -> None:
        s = self.settings
        app = QApplication.instance()
        font = QFont(app.font())
        font.setPointSize(max(8, s.font_size or 10))
        app.setFont(font)
        for w in app.allWidgets():
            w.setFont(font)
        colors = skin_colors(s.skin, s.custom_skin, s.night_mode)
        app.setPalette(skin_palette(colors))
        app.setStyleSheet(skin_stylesheet(colors))
        if hasattr(self, "browser"):
            self.browser.render(scroll=False)

    def _apply_prefs(self) -> None:
        s = self.settings
        on_top = bool(self.windowFlags() & Qt.WindowStaysOnTopHint)
        if on_top != s.always_on_top:
            self.setWindowFlag(Qt.WindowStaysOnTopHint, s.always_on_top)
            self.show()
        try:
            link.set_start_with_windows(s.start_with_windows, config.PROFILE)
        except Exception as exc:
            self._set_status(f"Could not change start-up setting: {exc}")

    # ============================================================ status
    def _set_status(self, text: str) -> None:
        self.statusBar().showMessage(text, 8000)

    def _refresh_status(self) -> None:
        s = self.settings
        if not hasattr(self, "ai_label"):
            self.ai_label = QLabel()
            self.out_label = QLabel()
            self.statusBar().addPermanentWidget(self.out_label)
            self.statusBar().addPermanentWidget(self.ai_label)
        if s.output == OUTPUT_CLIPBOARD:
            self.out_label.setText("Output: clipboard")
        elif s.output == OUTPUT_BIBLESHOW:
            ok = self.driver.is_running()
            self.out_label.setText("BibleShow: " + ("<span style='color:#2a2'>●</span> found" if ok else "<span style='color:#c33'>●</span> not running"))
        else:
            parts = []
            for i, cfg in enumerate(s.displays):
                if cfg.enabled:
                    parts.append(f"{i + 1}: {self.outputs.destinations(i)}")
            extra = f" · hotkeys used by another program: {', '.join(self.hotkeys.failed)}" if self.hotkeys.failed else ""
            self.out_label.setText(" · ".join(parts) + extra)
        if not s.ai_enabled:
            self.ai_label.setText("AI: off")
        elif self.ai is None or not self.ai.configured:
            self.ai_label.setText("AI: no API key (offline search)")
        elif self.ai.online:
            self.ai_label.setText("AI: <span style='color:#2a2'>●</span> ready" + (f" — {self._ai_status}" if self._ai_status else ""))
        else:
            self.ai_label.setText("AI: <span style='color:#c80'>●</span> offline")

    def _configure_ai(self) -> None:
        s = self.settings
        self.ai = AIResolver(s.api_key, s.ai_model) if s.ai_enabled and s.api_key else None

    # ============================================================ engine
    def _engine_ready(self, _token, engine: SearchEngine) -> None:
        first = self.engine is None
        self.engine = engine
        self._searchers.clear()
        lib = engine.library
        s = self.settings
        if lib.get(s.translation) is None:
            s.translation = lib.ids()[0]
        if first:
            self.presenter = Presenter(lib, aspect=s.aspect)
            self._build_library_panels()
        else:
            self.presenter.library = lib
            self.reference.library = lib
            self.browser.library = lib
            self.reference.fill_versions()
            self.options.set_library(lib)
        self._apply_versions(self.reference.checked_versions())
        self.presenter.copyright = dict(s.copyright_notices)
        self._load_topics()
        self.outputs.apply()
        self._register_hotkeys()
        if config.PROFILE > 1 and s.connected:
            self.follower.start()
        msg = f"Ready — {len(lib.bibles)} translations."
        if lib.errors:
            msg += "  Could not load: " + "; ".join(lib.errors)
        if self.themes.errors:
            msg += "  Themes not loaded: " + "; ".join(self.themes.errors)
        self._set_status(msg)
        self._refresh_status()
        if first:
            self.view(Reference(43, 1, 1, 1, 1) if not self.history_refs() else self.history_refs()[-1])
            threading.Thread(target=engine.warm_up, daemon=True).start()
            if engine.semantic is not None and not engine.semantic.ready:
                self._build_semantic_index()
            if s.autoplay.start_playlist:
                self._open_playlist(Path(s.autoplay.start_playlist), play=True)
        self.refresh(animate=False)

    def _build_library_panels(self) -> None:
        lib = self.engine.library
        s = self.settings
        self.reference = ReferencePanel(lib, s)
        self.reference.viewed.connect(self.view)
        self.reference.versions_changed.connect(self._on_versions)
        self.reference.smart_query.connect(self._smart_from_reference)
        self.reference.info_requested.connect(lambda vid: self.options.bible_info(vid))
        self.reference.bibles_requested.connect(lambda: (self.docks["options"].show(), self.options.setCurrentIndex(3)))
        self.docks["reference"].setWidget(self.reference)

        self.browser = BrowserPanel(lib, s)
        self.browser.select_key.connect(lambda k: self.view(key_ref(k)))
        self.browser.show_key.connect(lambda k: self.show_ref(key_ref(k), go_live=True))
        self.browser.add_key.connect(lambda k: self._add_to_program(key_ref(k)))
        self.browser.freeze.connect(self.toggle_freeze)
        self.browser.hide.connect(self.hide_live)
        self.browser.navigate.connect(self.view)
        self.browser.highlight.connect(self._highlight)
        self.docks["browser"].setWidget(self.browser)

        self.options = OptionsPanel(s, self.themes, lib, self._sample_slide)
        self.options.theme_changed.connect(lambda: self.refresh(animate=False))
        self.options.themes_listed.connect(lambda: self.autoplay_panel.set_theme_names(self.themes.names()) if hasattr(self, "autoplay_panel") else None)
        self.options.settings_changed.connect(self._settings_changed)
        self.options.transition_test.connect(self._test_transition)
        self.options.reload_bibles.connect(self._reload_bibles)
        self.options.open_instance.connect(self._open_instance)
        self.options.make_shortcut.connect(self._make_shortcut)
        self.options.reset_layout.connect(self.reset_layout)
        self.docks["options"].setWidget(self.options)

        self.autoplay_panel = AutoPlayPanel(self.verselist, s.autoplay, self.themes.names())
        ap = self.autoplay_panel
        ap.label = lambda ref: short_label(ref, self._primary_name())
        ap.add_passage.connect(self.autoplay_add)
        ap.add_favorite.connect(lambda: self._add_favorite(self.current_ref()))
        ap.new.connect(self.autoplay_new)
        ap.load.connect(self.autoplay_load)
        ap.save.connect(self.autoplay_save)
        ap.database.connect(self._autoplay_database)
        ap.preview_toggled.connect(self._autoplay_preview)
        ap.play.connect(self.autoplay_toggle)
        ap.hide.connect(self.autoplay_stop)
        ap.skip.connect(self.autoplay_skip)
        ap.playlist_open.connect(self.playlist_open)
        ap.playlist_save.connect(self.playlist_save)
        ap.config_changed.connect(self._autoplay_config)
        ap.activated_ref.connect(self._activated)
        ap.autostart.toggled.connect(self._autoplay_autostart)
        self.docks["autoplay"].setWidget(ap)

    def _build_semantic_index(self) -> None:
        engine = self.engine
        sem = engine.semantic
        bible = engine.library.get("BSB") or engine.library.any()
        if not sem.model_available():
            self._set_status("Ready (meaning-based search unavailable: model files missing; other searches work).")
            return
        self._set_status("Preparing meaning-based search (one-time, a few minutes)…")
        task = Task(0, lambda: sem.build(bible, progress=task.signals.progress.emit))
        task.signals.progress.connect(lambda done, total: self._set_status(f"Preparing meaning-based search… {done * 100 // total}%"))
        task.signals.done.connect(lambda *_: self._set_status("Meaning-based search ready."))
        task.signals.failed.connect(lambda _t, msg: self._set_status(f"Meaning-based search unavailable: {msg}"))
        self._start(task)

    def _reload_bibles(self) -> None:
        self._set_status("Reloading Bibles…")
        task = Task(0, lambda: build_engine(use_semantic=False))
        old_semantic = self.engine.semantic if self.engine else None

        def done(token, engine):
            engine.semantic = old_semantic
            self._engine_ready(token, engine)

        task.signals.done.connect(done)
        task.signals.failed.connect(lambda _t, msg: QMessageBox.warning(self, "Bibles", msg))
        self._start(task)

    # ============================================================ versions
    def _primary_name(self) -> str:
        vid = self.presenter.versions[0] if self.presenter else self.settings.translation
        return self.reference.version_name(vid) if hasattr(self, "reference") else vid

    def _on_versions(self, versions: list[str]) -> None:
        self._apply_versions(versions)
        self.refresh(animate=False)

    def _apply_versions(self, versions: list[str]) -> None:
        s = self.settings
        self.presenter.set_versions(versions)
        s.translation = self.presenter.versions[0]
        s.parallel = self.presenter.versions[1:]
        self.presenter.refresh()
        self.program_panel.refresh()
        self.autoplay_panel.refresh()

    # ============================================================ selection
    def current_ref(self) -> Reference | None:
        p = self.presenter
        if p is None:
            return None
        return p.selected_ref()

    def history_refs(self) -> list[Reference]:
        return self.presenter.history if self.presenter else []

    def view(self, ref: Reference) -> None:
        """Select a passage. While showing (and not frozen) it goes on screen."""
        p = self.presenter
        if p is None:
            return
        if p.live is not None and not p.frozen and self.settings.output == OUTPUT_DISPLAY:
            self._stop_autoplay_quietly()
            p.show(ref)
        else:
            p.select(ref)
        self.refresh()

    def _activated(self, ref: Reference, live: bool) -> None:
        """Double-click / Enter in a list: show it (Shift+Enter: view only)."""
        if live:
            self.show_ref(ref, go_live=True)
        else:
            self.view(ref)

    def show_ref(self, ref: Reference, go_live: bool | None = True) -> None:
        """Put a passage on screen. go_live=False only selects it (with Preview on)."""
        s = self.settings
        p = self.presenter
        if p is None:
            return
        if s.output == OUTPUT_CLIPBOARD and go_live is not False:
            QApplication.clipboard().setText(ref.display())
            p.select(ref)
            self._set_status(f"Copied {ref.display()}")
            self.refresh()
            return
        if s.output == OUTPUT_BIBLESHOW and go_live is not False:
            self._send_to_bibleshow(ref, go_live)
            p.select(ref)
            self.refresh()
            return
        if go_live is False:
            p.select(ref)
            self.control.preview.setChecked(True)
            self.refresh()
            self._set_status(f"Loaded {ref.display()} (F10 to show)")
            return
        self._stop_autoplay_quietly()
        p.show(ref)
        self.refresh()
        if p.live is not None:
            extra = "  (PgDn for the next verse)" if ref.is_range or ref.verse is None else ""
            self._set_status(f"On screen: {ref.display()}{extra}")

    def show_current(self, go_live: bool | None = True) -> None:
        """Show the Smart search selection, or else the current passage."""
        r = self._selected_result()
        ref = r.ref if r is not None else self.current_ref()
        if ref is not None:
            self.show_ref(ref, go_live)

    # ============================================================ live control
    def show_freeze(self) -> None:
        """F10 / the big Show button: show, then freeze, then unfreeze."""
        p = self.presenter
        if p is None:
            return
        if self.settings.output == OUTPUT_BIBLESHOW:
            self._bibleshow_hotkey("show")
            return
        if p.live is None:
            ref = p.selected_ref()
            if ref is not None:
                self.show_ref(ref, go_live=True)
        else:
            self.toggle_freeze()

    def show_hide(self) -> None:
        """Enter: switch between show and hide."""
        if self.presenter and self.presenter.live is not None:
            self.hide_live()
        else:
            self.show_freeze()

    def toggle_freeze(self, *_args) -> None:
        p = self.presenter
        if p is None:
            return
        frozen = p.toggle_freeze()
        self.refresh()
        self._set_status("Frozen: the screen stays as it is" if frozen else "Unfrozen")

    def hide_live(self) -> None:
        if self.settings.output == OUTPUT_BIBLESHOW:
            self._bibleshow_hotkey("hide")
        if self.ap_running or self.ap_pos >= 0:
            self.autoplay_stop()
        p = self.presenter
        if p is None:
            return
        p.hide()
        p.set_highlight("")
        self.refresh()

    def step(self, direction: int) -> None:
        if self.settings.output == OUTPUT_BIBLESHOW:
            self._bibleshow_hotkey("next" if direction > 0 else "prev")
        p = self.presenter
        if p is None:
            return
        if self.ap_running:
            self.autoplay_skip(direction)
            return
        if not p.step(direction):
            self._set_status("No more verses in that direction.")
            return
        self.refresh()

    def set_preview(self, on: bool) -> None:
        self.preview_mode = on
        self.refresh_monitor()

    def _highlight(self, text: str) -> None:
        p = self.presenter
        if p is None or p.live is None or p.frozen:
            return
        live_text = " ".join(plain(part.page_text or part.text) for part in p.live.parts)
        words = text if text and text.lower() in live_text.lower() else ""
        if words != p.highlight:
            p.set_highlight(words)
            self.refresh(animate=False)

    # ============================================================ refresh
    def _theme(self) -> Theme:
        return self.options.current_theme() if self.options else self.themes.get(self.settings.theme)

    def refresh(self, animate: bool = True) -> None:
        p = self.presenter
        if p is None:
            return
        self.outputs.update(p, self._theme(), animate=animate)
        self.refresh_monitor()
        live = p.live is not None
        self.control.set_state(live, p.frozen, p.selected is not None)
        sel = p._slide_span(p.selected) if p.selected is not None else None
        live_span = None
        if p.live is not None:
            r = p.live.ref
            live_span = (verse_key(r.book, r.chapter, r.verse or 1), verse_key(r.book, r.end_chapter or r.chapter, r.end_verse or r.verse or 1))
        self.browser.set_state(p.versions[0], sel, live_span, p.frozen)
        ref = p.selected_ref()
        label = short_label(ref, self._primary_name()) if ref else ""
        if ref is not None:
            self.reference.set_ref(ref, label)
            bible = p.primary
            self.autoplay_panel.set_current(ref, bible.last_verse(ref.book, ref.chapter), self._primary_name())
        shown = p.live.ref if p.live is not None else None
        self.setWindowTitle(f"{short_label(shown, self._primary_name())} — {self.base_title}" if shown else self.base_title)
        self.history.fill(p.history, lambda r: short_label(r, self._primary_name()))
        self.history.status.setText(label)
        self._broadcast()

    def refresh_monitor(self) -> None:
        p = self.presenter
        if p is None:
            return
        mon = self.monitor
        theme = self._theme()
        if self.ap_preview and self.ap_slide is not None:
            mon.show_background_when_hidden = True
            mon.set_content(self.ap_slide, self.ap_theme or theme, animate=False)
            mon.set_badge("AUTOPLAY PREVIEW", "#7c3aed")
        elif self.preview_mode:
            mon.show_background_when_hidden = True
            mon.set_content(p.selected_slide(), theme, animate=False)
            mon.set_badge("PREVIEW", "#2563eb")
        else:
            slide, dtheme = self.outputs.content[self.monitor_display]
            if self.monitor_display == 0 and not self.outputs.active():
                slide = p.live
            mon.show_background_when_hidden = self.settings.hidden_shows_background
            mon.set_content(slide, dtheme, animate=False)
            if slide is None:
                mon.set_badge("HIDDEN", "#6b7280")
            elif p.frozen:
                mon.set_badge("FROZEN", "#d97706")
            else:
                mon.set_badge("LIVE", "#dc2626")
        states = [self.outputs.state(i) for i in range(4)]
        tips = [f"Display {i + 1}: {states[i]} — {self.outputs.destinations(i) if states[i] != 'off' else 'disabled'}" for i in range(4)]
        self.monitor_panel.set_states(states, tips)
        state = {"PREVIEW": "Preview", "AUTOPLAY PREVIEW": "AutoPlay preview", "LIVE": "Show", "FROZEN": "Frozen", "HIDDEN": "Hidden"}[mon.badge]
        self.monitor_panel.state.setText(f"{state}")

    def _choose_monitor_display(self, i: int) -> None:
        self.monitor_display = i
        self.refresh_monitor()

    def _sample_slide(self) -> Slide | None:
        p = self.presenter
        if p is None:
            return None
        saved = (p.selected, p.page, p.passage, list(p._trail))
        p.select(Reference(43, 3, 16, 3, 16))
        slide = p.selected_slide()
        p.selected, p.page, p.passage, p._trail = saved[0], saved[1], saved[2], saved[3]
        return slide

    # ============================================================ settings
    def _settings_changed(self, kind: str) -> None:
        s = self.settings
        p = self.presenter
        if kind in ("displays", "output"):
            self.outputs.apply()
            self._register_hotkeys()
            self.driver = BibleShowDriver(s.bibleshow)
            self.refresh(animate=False)
        elif kind in ("aspect", "copyright"):
            p.copyright = dict(s.copyright_notices)
            p.refresh()
            self.refresh(animate=False)
        elif kind == "transition":
            pass
        elif kind == "skin":
            self.apply_skin()
        elif kind == "prefs":
            self._apply_prefs()
        elif kind == "browser":
            self.browser.render(scroll=False)
        elif kind == "books":
            self.reference.fill_books()
        elif kind == "versions":
            self.reference.fill_versions()
            self.refresh(animate=False)
        elif kind == "ai":
            self._configure_ai()
            self._refresh_status()
        elif kind == "connected":
            if s.connected and config.PROFILE > 1:
                self.follower.start()
            else:
                self.follower.stop()
        self._refresh_status()

    def _register_hotkeys(self) -> None:
        self.hotkeys.unregister()
        if self.settings.global_hotkeys and config.PROFILE <= 1 and self.settings.output == OUTPUT_DISPLAY:
            self.hotkeys.register()

    def _test_transition(self) -> None:
        p = self.presenter
        if p is None:
            return
        if p.live is None:
            self.show_freeze()
        else:
            self.outputs.content = [(None, t) for _, t in self.outputs.content]
            self.outputs.update(p, self._theme(), animate=True)

    def _toggle_display_window(self) -> None:
        self.outputs.toggle_windowed(0)
        self.refresh(animate=False)
        self.activateWindow()

    def _open_instance(self) -> None:
        running = [n for n in range(1, 5) if n == config.PROFILE or link.ping_running(n)]
        free = [n for n in range(1, 5) if n not in running]
        if not free:
            QMessageBox.information(self, "Instances", "All four instances are already open.")
            return
        link.open_instance(free[0])
        self._set_status(f"Opening instance {free[0]}…")

    def _make_shortcut(self) -> None:
        try:
            path = link.create_desktop_shortcut(config.PROFILE)
        except Exception as exc:
            QMessageBox.warning(self, "Shortcut", f"Could not create the shortcut: {exc}")
            return
        self._set_status(f"Created {path}")

    # ============================================================ connected instances
    def _broadcast(self) -> None:
        if config.PROFILE > 1 or self.presenter is None:
            return
        p = self.presenter
        live = p.live
        state = {
            "live_key": verse_key(live.ref.book, live.ref.chapter, live.ref.verse or 1) if live else None,
            "live_page": live.page if live else 0,
            "highlight": live.highlight if live else "",
        }
        if state != self._last_broadcast:
            self._last_broadcast = state
            self.instance.broadcast(state)

    def _follow(self, state: dict) -> None:
        p = self.presenter
        if p is None or not self.settings.connected:
            return
        key = state.get("live_key")
        if key is None:
            p.hide()
        else:
            ref = key_ref(int(key))
            if p.select(ref):
                p.page = int(state.get("live_page", 0))
                p.frozen = False
                p._go_live()
                p.set_highlight(state.get("highlight", ""))
        self.refresh()

    # ============================================================ BibleShow bridge
    def _send_to_bibleshow(self, ref: Reference, go_live: bool | None) -> None:
        try:
            typed = self.driver.send_reference(ref, go_live=go_live)
        except BibleShowError as exc:
            self._set_status(str(exc))
            QApplication.clipboard().setText(ref.display())
            return
        except Exception as exc:
            self._set_status(f"Could not control BibleShow: {exc}")
            return
        finally:
            try:
                self.driver.refocus(int(self.winId()))
            except Exception:
                self.activateWindow()
        self._set_status(f"Sent to BibleShow: {typed}")

    def _bibleshow_hotkey(self, which: str) -> None:
        try:
            self.driver.hotkey(which)
        except Exception as exc:
            self._set_status(f"Could not control BibleShow: {exc}")

    # ============================================================ smart search
    def _focus_smart(self) -> None:
        self.docks["smart"].show()
        self.docks["smart"].raise_()
        self.search.setFocus()
        self.search.selectAll()

    def _smart_from_reference(self, text: str) -> None:
        self.search.setText(text)
        self._on_text(text)
        self._run_search()
        self._focus_smart()

    def _on_text(self, _text: str) -> None:
        self._query_token += 1
        self.search_timer.start()
        self.ai_timer.stop()
        if self.ai is not None:
            self.ai_timer.start()

    def _run_search(self) -> None:
        if self.engine is None:
            return
        self._results = self.engine.search(self.search.text())
        self._fill_results()

    def _run_ai(self) -> None:
        query = self.search.text().strip()
        if self.engine is None or self.ai is None or len(query) < 4:
            return
        if self._results and "reference" in self._results[0].sources:
            return
        token = self._query_token
        self._ai_status = "thinking…"
        self._refresh_status()
        task = Task(token, self.ai.resolve, query)
        task.signals.done.connect(self._ai_done)
        task.signals.failed.connect(self._ai_failed)
        self._start(task)

    def _ai_done(self, token, suggestions) -> None:
        self._ai_status = ""
        self._refresh_status()
        if token != self._query_token or self.engine is None:
            return
        selected = self._selected_result()
        self._results = self.engine.merge_ai(self._results, [(s.ref, s.why) for s in suggestions])
        self._fill_results(keep=selected)

    def _ai_failed(self, token, message: str) -> None:
        self._ai_status = "" if token != self._query_token else message
        self._refresh_status()

    def _fill_results(self, keep: Result | None = None) -> None:
        res = self.smart.results
        res.blockSignals(True)
        res.clear()
        bible_id = self.presenter.versions[0]
        keep_row = 0
        for row, r in enumerate(self._results):
            rows = self.engine.passage_text(r.ref, bible_id)
            snippet = plain(" ".join(t for _, _, t in rows))[:220]
            tags = ", ".join(SOURCE_LABELS[s] for s in sorted(r.sources) if s in SOURCE_LABELS)
            star = " ✨" if "ai" in r.sources else ""
            note = f" <i>“{html.escape(r.note)}”</i>" if r.note and ("famous" in r.sources or "ai" in r.sources) else ""
            self.smart.add_result(
                f"<b>{html.escape(r.ref.display())}</b>{star} <span style='color:gray;font-size:small'>{tags}</span>{note}<br>{html.escape(snippet)}"
            )
            if keep is not None and r.key == keep.key:
                keep_row = row
        res.blockSignals(False)
        if self._results:
            res.setCurrentRow(keep_row)
            self._on_select(keep_row)
        else:
            self.smart.preview.clear()

    def _selected_result(self) -> Result | None:
        row = self.smart.results.currentRow()
        return self._results[row] if 0 <= row < len(self._results) else None

    def _on_select(self, _row: int) -> None:
        r = self._selected_result()
        if r is None or self.engine is None:
            return
        bible_id = self.presenter.versions[0]
        rows = self.engine.passage_text(r.ref, bible_id)
        body = "".join(
            f"<p><sup style='color:gray'>{(str(c) + ':') if r.ref.end_chapter not in (None, r.ref.chapter) else ''}{v}</sup> {html.escape(plain(t))}</p>"
            for c, v, t in rows
        )
        self.smart.preview.setHtml(f"<h3>{html.escape(r.ref.display())} <span style='color:gray'>{html.escape(bible_id)}</span></h3>{body}")

    def _smart_key(self, event) -> None:
        key = event.key()
        if key in (Qt.Key_Down, Qt.Key_Up, Qt.Key_PageDown, Qt.Key_PageUp):
            step = {Qt.Key_Down: 1, Qt.Key_Up: -1, Qt.Key_PageDown: 5, Qt.Key_PageUp: -5}[key]
            if self._results:
                row = min(max(0, self.smart.results.currentRow() + step), len(self._results) - 1)
                self.smart.results.setCurrentRow(row)
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            if self.search_timer.isActive():
                self.search_timer.stop()
                self._run_search()
            r = self._selected_result()
            if r is not None:
                if event.modifiers() & Qt.ShiftModifier:
                    self.show_ref(r.ref, go_live=False)
                else:
                    self.show_ref(r.ref, go_live=True)
        elif key == Qt.Key_Escape:
            if self.search.text():
                self.search.clear()
                self._results = []
                self._fill_results()
            else:
                self.hide_live()

    # ============================================================ word search
    def _focus_word_search(self) -> None:
        self.docks["search"].show()
        self.docks["search"].raise_()
        self.word.query.setFocus()
        self.word.query.selectAll()

    def run_word_search(self) -> None:
        p = self.presenter
        if p is None:
            return
        bible = p.primary
        span = self.word.range.currentData()
        if span is None:
            book = split_key(p.selected)[0] if p.selected else 1
            span = (book, book)
        opts = WordSearchOptions(
            whole_words=self.word.whole.isChecked(),
            ignore_accents=not self.word.accents.isChecked(),
            wildcards=self.word.wildcards.isChecked(),
            book_from=span[0],
            book_to=span[1],
        )
        ws = self._searchers.setdefault(bible.id, WordSearch(bible))
        query = self.word.query.text()
        hits, total = ws.search(query, opts, limit=1000)
        spans = {k: ws.highlight_spans(query, k, opts) for k in hits}
        shown = f" (first {len(hits)} shown)" if total > len(hits) else ""
        self.word.found.setText(f"Found: {total}{shown}" if query.strip() else "")
        self.browser.show_results(hits, spans, f"“{query.strip()}” in {bible.id}: {total} verse{'s' if total != 1 else ''}")
        self.docks["browser"].show()
        if hits:
            p.select(key_ref(hits[0]))
            self.refresh()
            self.browser.view.setFocus()

    # ============================================================ focus helpers
    def _focus_reference(self) -> None:
        self.docks["reference"].show()
        self.reference.ref_edit.setFocus()
        self.reference.ref_edit.selectAll()

    def _focus_books(self) -> None:
        self.docks["reference"].show()
        self.reference.books.setFocus()

    def _view_typed(self) -> None:
        self.reference.view_typed()

    def show_help(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("Smart Bible help")
        box.setTextFormat(Qt.RichText)
        box.setText(
            f"<h2>Smart Bible {__version__}</h2>"
            "<p>Choose a passage in <b>Reference</b> (or type it, F5), read it in the <b>Browser</b>, and press "
            "<b>Show</b>. While showing, every passage you pick goes straight on screen: <b>Freeze</b> keeps the "
            "screen while you look for the next one. <b>Smart search</b> (Ctrl+F) finds a passage from a quote, "
            "a topic or what the preacher just said.</p>" + KEYS_HELP
        )
        box.exec()

    def _activate(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self._focus_reference()

    def _on_global_hotkey(self, name: str) -> None:
        actions = {
            "show": self.show_freeze if not (self.presenter and self.presenter.live) else lambda: None,
            "hide": self.hide_live,
            "freeze": self.toggle_freeze,
            "next": lambda: self.step(1),
            "prev": lambda: self.step(-1),
            "forward": lambda: self.program_go(1),
            "back": lambda: self.program_go(-1),
            "activate": self._activate,
        }
        actions[name]()

    # ============================================================ program
    def _list_folder(self, name: str) -> Path:
        path = user_dir() / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _add_to_program(self, ref: Reference | None) -> None:
        if ref is None:
            return
        row = self.program_panel.selected_row()
        at = self.program.add(ref, row + 1 if row >= 0 else None)
        self.program_panel.refresh()
        self.program_panel.select(at)
        self._set_status(f"Added {ref.display()} to the program")

    def program_add(self) -> None:
        self._add_to_program(self.current_ref())

    def program_new(self) -> None:
        if self.program.items and QMessageBox.question(self, "Program", "Empty the program list?") != QMessageBox.Yes:
            return
        self.program.clear()
        self.program_panel.refresh()

    def program_go(self, delta: int) -> None:
        ref = self.program.go(delta)
        self.program_panel.refresh()
        if ref is None:
            self._set_status("End of the program list.")
            return
        self.program_panel.select(self.program.index)
        self.show_ref(ref, go_live=True)

    def program_load(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open program", str(self._list_folder("programs")), f"Programs (*{PROGRAM_SUFFIX} *.prg);;All files (*)")
        if not path:
            return
        try:
            loaded, _ = RefList.load(Path(path))
        except Exception as exc:
            QMessageBox.warning(self, "Program", f"Could not open {Path(path).name}: {exc}")
            return
        self.program.items, self.program.index = loaded.items, -1
        self.program_panel.refresh()
        self._set_status(f"Loaded {len(loaded.items)} references from {Path(path).name}")

    def program_save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save program", str(self._list_folder("programs") / f"Service{PROGRAM_SUFFIX}"), f"Programs (*{PROGRAM_SUFFIX})")
        if path:
            if not path.endswith(PROGRAM_SUFFIX):
                path += PROGRAM_SUFFIX
            self.program.save(Path(path), "program")
            self._set_status(f"Saved {path}")

    # ============================================================ history / favorites
    def _clear_history(self) -> None:
        if self.presenter:
            self.presenter.history.clear()
            self.refresh(animate=False)

    def _add_favorite(self, ref: Reference | None) -> None:
        if ref is None:
            return
        text = ref.display()
        if text not in self.settings.favorites:
            self.settings.favorites.append(text)
            self.settings.save()
        self._set_status(f"Added {text} to Favorites")
        if self.autoplay_panel.db.currentData() == DB_FAVORITES:
            self._autoplay_database(DB_FAVORITES, "")

    # ============================================================ save slide
    def save_slide_image(self) -> None:
        p = self.presenter
        slide = self.monitor.slide or (p.live if p else None) or (p.selected_slide() if p else None)
        if slide is None:
            self._set_status("Nothing to save: show or select a passage first.")
            return
        name = slide.reference_text.replace(":", ".") + ".png"
        path, _ = QFileDialog.getSaveFileName(self, "Save slide", str(Path.home() / name), "PNG image (*.png);;JPEG image (*.jpg)")
        if path:
            render_image(slide, self.monitor.theme).save(path)
            self._set_status(f"Saved {path}")

    # ============================================================ AutoPlay
    def _load_topics(self) -> None:
        try:
            data = json.loads((app_root() / "data" / "topics.json").read_text(encoding="utf-8"))
            self.topics = data.get("topics", {})
        except (OSError, ValueError):
            self.topics = {}

    def autoplay_add(self, last_verse: int) -> None:
        ref = self.current_ref()
        if ref is None:
            return
        v = ref.verse or 1
        end = max(v, last_verse or v)
        self.verselist.add(Reference(ref.book, ref.chapter, v, ref.chapter, end))
        self._autoplay_reset()

    def autoplay_new(self) -> None:
        self.autoplay_stop()
        self.verselist.clear()
        self._autoplay_reset()

    def autoplay_load(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open verse list", str(self._list_folder("autoplay")),
                                              f"Verse lists (*{AUTOPLAY_SUFFIX} *.vls *.pls);;All files (*)")
        if path:
            self._open_playlist(Path(path), play=False, settings=False)

    def autoplay_save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save verse list", str(self._list_folder("autoplay") / f"Verses{AUTOPLAY_SUFFIX}"), f"Verse lists (*{AUTOPLAY_SUFFIX})")
        if path:
            if not path.endswith(AUTOPLAY_SUFFIX):
                path += AUTOPLAY_SUFFIX
            self.verselist.save(Path(path), "autoplay")

    def playlist_open(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open playlist", str(self._list_folder("autoplay")),
                                              f"Playlists (*{PLAYLIST_SUFFIX} *{AUTOPLAY_SUFFIX} *.pls *.vls);;All files (*)")
        if path:
            self._open_playlist(Path(path), play=False)

    def playlist_save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save playlist", str(self._list_folder("autoplay") / f"Playlist{PLAYLIST_SUFFIX}"), f"Playlists (*{PLAYLIST_SUFFIX})")
        if not path:
            return
        if not path.endswith(PLAYLIST_SUFFIX):
            path += PLAYLIST_SUFFIX
        self._autoplay_config()
        cfg = asdict(self.settings.autoplay)
        cfg.pop("start_playlist", None)
        self.verselist.save(Path(path), "playlist", {"autoplay": cfg})
        self.settings.autoplay.start_playlist = path if self.autoplay_panel.autostart.isChecked() else ""
        self._set_status(f"Saved {path}")

    def _open_playlist(self, path: Path, play: bool, settings: bool = True) -> None:
        try:
            loaded, extra = RefList.load(path)
        except Exception as exc:
            QMessageBox.warning(self, "AutoPlay", f"Could not open {path.name}: {exc}")
            return
        self.autoplay_stop()
        self.verselist.items, self.verselist.index = loaded.items, -1
        if settings and isinstance(extra.get("autoplay"), dict):
            keep = self.settings.autoplay.start_playlist
            known = AutoPlayConfig.__dataclass_fields__
            self.settings.autoplay = AutoPlayConfig(**{k: v for k, v in extra["autoplay"].items() if k in known})
            self.settings.autoplay.start_playlist = keep
            self.autoplay_panel.load_config(self.settings.autoplay)
        self._autoplay_reset()
        self._set_status(f"Loaded {len(loaded.items)} references from {path.name}")
        if play and loaded.items:
            self.autoplay_toggle()

    def _autoplay_autostart(self, on: bool) -> None:
        if not on:
            self.settings.autoplay.start_playlist = ""
        else:
            self._set_status("Save the playlist (PlayList → Save as…) to play it when Smart Bible starts.")

    def _autoplay_database(self, db: str, topic: str) -> None:
        ap = self.autoplay_panel
        if not topic:
            if db == DB_TOPICS:
                ap.set_topics(sorted(self.topics))
            elif db == DB_FAVORITES:
                ap.set_topics(["All favorites"])
            elif db == DB_BOOKS:
                ap.set_topics(list(books.NAMES.values()))
            else:
                ap.set_topics([])
            return
        refs: list[Reference] = []
        if db == DB_TOPICS:
            refs = [r for r in (ref_from_text(t) for t in self.topics.get(topic, [])) if r]
        elif db == DB_FAVORITES:
            refs = [r for r in (ref_from_text(t) for t in self.settings.favorites) if r]
        elif db == DB_BOOKS:
            book = next((n for n, name in books.NAMES.items() if name == topic), None)
            if book:
                refs = [Reference(book, c) for c in range(1, self.presenter.primary.last_chapter(book) + 1)]
        self.autoplay_stop()
        self.verselist.items, self.verselist.index = refs, -1
        self._autoplay_reset()
        self._set_status(f"{topic}: {len(refs)} passages")

    def _autoplay_config(self) -> None:
        self.autoplay_panel.store_config(self.settings.autoplay)
        if self.ap_running:
            c = self.settings.autoplay
            self.outputs.transition_override = (c.transition, c.transition_ms)

    def _autoplay_reset(self) -> None:
        self.ap_keys = []
        self.ap_pos = -1
        self.autoplay_panel.refresh()

    def _autoplay_preview(self, on: bool) -> None:
        self.ap_preview = on
        if not on:
            self.ap_slide = None
        self.refresh_monitor()

    def _ap_build(self) -> None:
        if not self.ap_keys and self.presenter:
            keys = expand_verses(self.verselist.items, self.presenter.primary)
            if self.settings.autoplay.shuffle:
                random.shuffle(keys)
            self.ap_keys = keys

    def autoplay_toggle(self) -> None:
        if self.presenter is None:
            return
        if self.ap_running:
            self.ap_running = False
            self.ap_timer.stop()
            self.autoplay_panel.play_btn.setText("Play")
            self.autoplay_panel.status.setText("Paused")
            return
        if not self.verselist.items:
            self._set_status("Add passages to the AutoPlay verse list first.")
            return
        self._autoplay_config()
        self._ap_build()
        if not self.ap_keys:
            return
        self.ap_running = True
        self.autoplay_panel.play_btn.setText("Pause")
        c = self.settings.autoplay
        self.outputs.transition_override = (c.transition, c.transition_ms)
        if self.ap_pos < 0 or (self.presenter.live is None and not self.ap_preview):
            self.autoplay_skip(1 if self.ap_pos < 0 else 0)
        self.ap_timer.start()

    def _ap_theme(self) -> Theme | None:
        name = self.settings.autoplay.theme
        if name == "RANDOM":
            return self.themes.get(random.choice(self.themes.names()))
        if name and name in self.themes.themes:
            return self.themes.get(name)
        return None

    def autoplay_skip(self, delta: int) -> None:
        p = self.presenter
        if p is None:
            return
        self._ap_build()
        if not self.ap_keys:
            return
        pos = self.ap_pos + delta
        if pos >= len(self.ap_keys):
            if not self.settings.autoplay.loop:
                self.autoplay_stop()
                return
            if self.settings.autoplay.shuffle:
                random.shuffle(self.ap_keys)
            pos = 0
        pos = max(0, pos)
        self.ap_pos = pos
        ref = key_ref(self.ap_keys[pos])
        theme = self._ap_theme()
        self.ap_theme = theme
        single = replace(p.aspect, verses_per_slide=1, join_short=False, split_long=False)
        saved_aspect = p.aspect
        p.aspect = single
        try:
            if self.ap_preview:
                saved = (p.selected, p.page, p.passage, list(p._trail))
                p.select(ref)
                self.ap_slide = p.selected_slide()
                p.selected, p.page, p.passage, p._trail = saved
            else:
                self.outputs.theme_override = theme
                p.show(ref)
                self.ap_slide = p.live
        finally:
            p.aspect = saved_aspect
        c = self.settings.autoplay
        timing = AutoPlayTiming(base_seconds=c.duration, seconds_per_word=c.per_word, min_seconds=c.duration, max_seconds=max(60.0, c.duration), loop=c.loop)
        text = plain(self.ap_slide.parts[0].text) if self.ap_slide and self.ap_slide.parts else ""
        self.ap_total = self.ap_remaining = timing.duration(text)
        self.autoplay_panel.refresh(marker=-1)
        self.autoplay_panel.status.setText(f"{ref.display()} · verse {pos + 1} of {len(self.ap_keys)}")
        if self.ap_preview:
            self.refresh_monitor()
        else:
            self.refresh()

    def _ap_tick(self) -> None:
        if not self.ap_running:
            return
        self.ap_remaining -= self.ap_timer.interval() / 1000
        c = self.settings.autoplay
        progress = 1.0 - max(0.0, self.ap_remaining) / max(0.1, self.ap_total) if c.progress else None
        if not self.ap_preview:
            self.outputs.set_progress(progress)
        self.monitor.comp.progress_color = c.progress_color
        self.monitor.comp.progress_thickness = c.progress_thickness
        self.monitor.comp.progress_position = c.progress_position
        self.monitor.comp.set_progress(progress)
        if self.ap_remaining <= 0:
            self.autoplay_skip(1)
        elif self.ap_pos >= 0 and self.ap_pos < len(self.ap_keys):
            ref = key_ref(self.ap_keys[self.ap_pos])
            self.autoplay_panel.status.setText(
                f"Playing {ref.display()} · verse {self.ap_pos + 1} of {len(self.ap_keys)} · next in {max(0, self.ap_remaining):.0f}s"
            )

    def _stop_autoplay_quietly(self) -> None:
        """The operator took over (showed something else): stop without hiding."""
        if self.ap_running or self.ap_pos >= 0:
            self._ap_reset_state()

    def _ap_reset_state(self) -> None:
        self.ap_running = False
        self.ap_timer.stop()
        self.ap_keys = []
        self.ap_pos = -1
        self.ap_slide = None
        self.outputs.theme_override = None
        self.outputs.transition_override = None
        self.outputs.set_progress(None)
        self.monitor.comp.set_progress(None)
        self.autoplay_panel.play_btn.setText("Play")
        self.autoplay_panel.status.setText("Stopped")

    def autoplay_stop(self) -> None:
        was = self.ap_running or self.ap_pos >= 0
        preview = self.ap_preview
        self._ap_reset_state()
        if was and not preview and self.presenter and self.presenter.live is not None:
            self.presenter.hide()
        self.refresh()

    # ============================================================ closing
    def closeEvent(self, event) -> None:
        s = self.settings
        if self.options is not None and self.options.modified:
            answer = QMessageBox.question(self, "Themes", f"Save the changes to the theme “{self.options.theme.name}”?",
                                          QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
            if answer == QMessageBox.Cancel:
                event.ignore()
                return
            if answer == QMessageBox.Save:
                self.options.save_theme()
        if hasattr(self, "autoplay_panel"):
            self.autoplay_panel.store_config(s.autoplay)
        s.window_state = bytes(self.saveState().toBase64()).decode()
        s.window_geometry = bytes(self.saveGeometry().toBase64()).decode()
        # Holding Ctrl while closing skips saving (as in BibleShow), to undo experiments.
        if not (QApplication.keyboardModifiers() & Qt.ControlModifier):
            s.save()
        self.hotkeys.unregister()
        self.ap_timer.stop()
        self.follower.stop()
        self.outputs.close()
        super().closeEvent(event)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    profile = 1
    if "--profile" in argv:
        i = argv.index("--profile")
        try:
            profile = max(1, min(4, int(argv[i + 1])))
        except (IndexError, ValueError):
            profile = 1
        del argv[i : i + 2]
    config.PROFILE = profile
    app = QApplication(argv)
    app.setApplicationName("Smart Bible")
    if link.ping_running(profile):
        return 0  # that instance comes to the front instead
    window = MainWindow(Settings.load())
    window.show()
    return app.exec()
