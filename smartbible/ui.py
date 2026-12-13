"""The Smart Bible desktop window (PySide6).

Left: find a passage (smart search, exact word search, or browse).
Right: the live monitor, show/freeze/hide controls, and the program,
history, auto-play and theme panels. Output goes to Smart Bible's own
projector window, or to BibleShow, or to the clipboard (Settings).
"""

from __future__ import annotations

import html
import sys
import threading
import traceback
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import (
    QAbstractTextDocumentLayout,
    QAction,
    QFont,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QPalette,
    QPixmap,
    QShortcut,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTabWidget,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .ai import AIResolver, AIUnavailable
from .bibleshow import FORMAT_PRESETS, BibleShowDriver, BibleShowError
from .config import OUTPUT_BIBLESHOW, OUTPUT_CLIPBOARD, OUTPUT_DISPLAY, Settings
from .dataout import write_text_files
from .display import DisplayWindow, GlobalHotkeys, MonitorWidget
from .engine import build_engine, user_bible_dir, user_dir
from .lists import AUTOPLAY_SUFFIX, PROGRAM_SUFFIX, AutoPlayTiming, RefList, expand_verses, key_ref
from .presenter import MAX_PARALLEL, Presenter
from .reference import Reference
from .render import render_image
from .search import SOURCE_LABELS, Result, SearchEngine
from .themes import ThemeStore
from .ui_panels import BrowsePanel, RefListPanel, ThemeDialog, WordSearchPanel, presenter_label

SEARCH_DELAY_MS = 120
AI_DELAY_MS = 650


# ---------------------------------------------------------------- workers


class _Signals(QObject):
    done = Signal(object, object)  # (token, payload)
    failed = Signal(object, str)
    progress = Signal(int, int)


class Task(QRunnable):
    """Run fn in the thread pool and report back on the UI thread."""

    def __init__(self, token, fn, *args):
        super().__init__()
        self.token, self.fn, self.args = token, fn, args
        self.signals = _Signals()

    def run(self) -> None:
        try:
            result = self.fn(*self.args)
        except AIUnavailable as exc:
            self.signals.failed.emit(self.token, str(exc))
        except Exception as exc:  # report, never crash the live app
            traceback.print_exc()
            self.signals.failed.emit(self.token, f"{type(exc).__name__}: {exc}")
        else:
            self.signals.done.emit(self.token, result)


# ---------------------------------------------------------------- result list


class ResultDelegate(QStyledItemDelegate):
    """Draws each result as a bold reference line plus a verse preview."""

    def _doc(self, option, index) -> QTextDocument:
        doc = QTextDocument()
        doc.setDefaultFont(option.font)
        doc.setHtml(index.data(Qt.UserRole + 1) or "")
        doc.setTextWidth(max(100, option.rect.width() - 12))
        return doc

    def paint(self, painter, option, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        doc = self._doc(option, index)
        ctx = QAbstractTextDocumentLayout.PaintContext()
        if option.state & QStyle.State_Selected:
            ctx.palette.setColor(QPalette.Text, option.palette.color(QPalette.HighlightedText))
        painter.save()
        painter.translate(option.rect.left() + 6, option.rect.top() + 4)
        doc.documentLayout().draw(painter, ctx)
        painter.restore()

    def sizeHint(self, option, index) -> QSize:
        doc = self._doc(option, index)
        return QSize(int(doc.idealWidth()), int(doc.size().height()) + 8)


# ---------------------------------------------------------------- settings


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, versions: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Smart Bible settings")
        self.settings = settings
        bs = settings.bibleshow
        host = QWidget()
        layout = QVBoxLayout(host)

        out_box = QGroupBox("Output")
        out = QFormLayout(out_box)
        self.output = QComboBox()
        self.output.addItem("Smart Bible's own projector window", OUTPUT_DISPLAY)
        self.output.addItem("Send to BibleShow", OUTPUT_BIBLESHOW)
        self.output.addItem("Copy reference to clipboard only", OUTPUT_CLIPBOARD)
        self.output.setCurrentIndex(max(0, self.output.findData(settings.output)))
        out.addRow("When I press Enter:", self.output)
        layout.addWidget(out_box)

        # ---- projection
        proj_box = QGroupBox("Projection (Smart Bible's own window)")
        proj = QFormLayout(proj_box)
        screens = QGuiApplication.screens()
        self.screen = QComboBox()
        self.screen.addItem("Automatic (the second screen when connected)", -1)
        for i, sc in enumerate(screens):
            g = sc.geometry()
            self.screen.addItem(f"Screen {i + 1}: {sc.name()} ({g.width()}×{g.height()})", i)
        self.screen.setCurrentIndex(max(0, self.screen.findData(settings.display_screen)))
        proj.addRow("Projector screen:", self.screen)
        self.stage = QCheckBox("Stage display (a second output for the platform)")
        self.stage.setChecked(settings.stage_enabled)
        proj.addRow(self.stage)
        self.stage_screen = QComboBox()
        for i, sc in enumerate(screens):
            self.stage_screen.addItem(f"Screen {i + 1}: {sc.name()}", i)
        self.stage_screen.setCurrentIndex(max(0, self.stage_screen.findData(settings.stage_screen)))
        proj.addRow("Stage display screen:", self.stage_screen)
        self.verses_per_slide = QSpinBox()
        self.verses_per_slide.setRange(1, 6)
        self.verses_per_slide.setValue(settings.verses_per_slide)
        proj.addRow("Verses per slide:", self.verses_per_slide)
        self.transition = QSpinBox()
        self.transition.setRange(0, 2000)
        self.transition.setSingleStep(50)
        self.transition.setSuffix(" ms")
        self.transition.setValue(settings.transition_ms)
        proj.addRow("Fade between slides:", self.transition)
        self.version_label = QCheckBox("Show the version (KJV, BSB…) after the reference")
        self.version_label.setChecked(settings.show_version_label)
        proj.addRow(self.version_label)
        self.hidden_bg = QCheckBox("Keep the theme background on screen when hidden (otherwise black)")
        self.hidden_bg.setChecked(settings.hidden_shows_background)
        proj.addRow(self.hidden_bg)
        self.hotkeys = QCheckBox("System-wide hotkeys: Ctrl+Shift+F10 show, F8 hide, F9 freeze, ↓/↑ verse, →/← program")
        self.hotkeys.setChecked(settings.global_hotkeys)
        proj.addRow(self.hotkeys)
        layout.addWidget(proj_box)

        data_box = QGroupBox("Data output for vMix / OBS")
        data = QFormLayout(data_box)
        self.data_on = QCheckBox("Write the live verse to a folder (data.xml, reference.txt, text.txt)")
        self.data_on.setChecked(settings.data_output)
        data.addRow(self.data_on)
        folder_row = QHBoxLayout()
        self.data_folder = QLineEdit(settings.data_folder or str(user_dir() / "output"))
        pick = QPushButton("…")
        pick.clicked.connect(self._pick_folder)
        folder_row.addWidget(self.data_folder, 1)
        folder_row.addWidget(pick)
        data.addRow("Folder:", folder_row)
        self.data_png = QCheckBox("Also save image.png (1920×1080, transparent where the theme is)")
        self.data_png.setChecked(settings.data_png)
        data.addRow(self.data_png)
        layout.addWidget(data_box)

        # ---- BibleShow
        bs_box = QGroupBox("BibleShow (only when output is BibleShow)")
        bsf = QFormLayout(bs_box)
        self.title = QLineEdit(bs.window_title)
        bsf.addRow("BibleShow window title contains:", self.title)
        self.format = QComboBox()
        self.format.setEditable(True)
        for label, template in FORMAT_PRESETS.items():
            self.format.addItem(label, template)
        idx = self.format.findData(bs.reference_format)
        if idx >= 0:
            self.format.setCurrentIndex(idx)
        else:
            self.format.setEditText(bs.reference_format)
        bsf.addRow("Reference format typed into BibleShow:", self.format)
        self.show_after = QCheckBox("Put the verse on screen straight away (otherwise only load it)")
        self.show_after.setChecked(bs.show_after_view)
        bsf.addRow(self.show_after)
        self.return_focus = QCheckBox("Return keyboard focus to Smart Bible after sending")
        self.return_focus.setChecked(bs.return_focus)
        bsf.addRow(self.return_focus)
        self.delay = QSpinBox()
        self.delay.setRange(10, 1000)
        self.delay.setSuffix(" ms")
        self.delay.setValue(bs.step_delay_ms)
        bsf.addRow("Pause between keystrokes:", self.delay)
        self.key_edits = {}
        for name, label in (
            ("focus_keys", "Focus reference box"),
            ("view_keys", "View typed reference"),
            ("show_keys", "Show on screen"),
            ("hide_keys", "Hide"),
            ("next_keys", "Next verse"),
            ("prev_keys", "Previous verse"),
        ):
            edit = QLineEdit(getattr(bs, name))
            self.key_edits[name] = edit
            bsf.addRow(label + " keys:", edit)
        layout.addWidget(bs_box)

        ai_box = QGroupBox("Online AI search (used when internet is available)")
        ai = QFormLayout(ai_box)
        self.ai_enabled = QCheckBox("Ask Claude for help with fuzzy queries")
        self.ai_enabled.setChecked(settings.ai_enabled)
        ai.addRow(self.ai_enabled)
        self.api_key = QLineEdit(settings.api_key)
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("sk-ant-...  (from console.anthropic.com)")
        ai.addRow("Anthropic API key:", self.api_key)
        self.model = QLineEdit(settings.ai_model)
        ai.addRow("Model:", self.model)
        layout.addWidget(ai_box)

        misc_box = QGroupBox("Operator screen")
        misc = QFormLayout(misc_box)
        self.font_size = QSpinBox()
        self.font_size.setRange(9, 28)
        self.font_size.setValue(settings.font_size)
        misc.addRow("Font size:", self.font_size)
        folder = QLabel(
            "Add your own licensed translations (CSV, Zefania XML or JSON) to:<br>"
            f"<b>{html.escape(str(user_bible_dir()))}</b><br>then restart Smart Bible."
        )
        folder.setTextInteractionFlags(Qt.TextSelectableByMouse)
        folder.setWordWrap(True)
        misc.addRow(folder)
        layout.addWidget(misc_box)

        scroll = QScrollArea()
        scroll.setWidget(host)
        scroll.setWidgetResizable(True)
        outer = QVBoxLayout(self)
        outer.addWidget(scroll)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.test_button = buttons.addButton("Test BibleShow with John 3:16", QDialogButtonBox.ActionRole)
        self.test_button.clicked.connect(self._test)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self.resize(760, 760)

    def _pick_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Data output folder", self.data_folder.text())
        if path:
            self.data_folder.setText(path)

    def _template(self) -> str:
        idx = self.format.currentIndex()
        if idx >= 0 and self.format.currentText() == self.format.itemText(idx):
            return self.format.itemData(idx)
        return self.format.currentText()

    def apply(self) -> Settings:
        s = self.settings
        s.output = self.output.currentData()
        s.display_screen = self.screen.currentData()
        s.stage_enabled = self.stage.isChecked()
        s.stage_screen = self.stage_screen.currentData() if self.stage_screen.count() else -1
        s.verses_per_slide = self.verses_per_slide.value()
        s.transition_ms = self.transition.value()
        s.show_version_label = self.version_label.isChecked()
        s.hidden_shows_background = self.hidden_bg.isChecked()
        s.global_hotkeys = self.hotkeys.isChecked()
        s.data_output = self.data_on.isChecked()
        s.data_folder = self.data_folder.text().strip()
        s.data_png = self.data_png.isChecked()
        s.ai_enabled = self.ai_enabled.isChecked()
        s.api_key = self.api_key.text().strip()
        s.ai_model = self.model.text().strip()
        s.font_size = self.font_size.value()
        bs = s.bibleshow
        bs.window_title = self.title.text().strip() or "BibleShow"
        bs.reference_format = self._template()
        bs.show_after_view = self.show_after.isChecked()
        bs.return_focus = self.return_focus.isChecked()
        bs.step_delay_ms = self.delay.value()
        for name, edit in self.key_edits.items():
            setattr(bs, name, edit.text())
        return s

    def _test(self) -> None:
        settings = self.apply()
        ref = Reference(43, 3, 16, 3, 16)
        try:
            typed = BibleShowDriver(settings.bibleshow).send_reference(ref)
        except BibleShowError as exc:
            QMessageBox.warning(self, "BibleShow", str(exc))
            return
        except Exception as exc:
            QMessageBox.warning(self, "BibleShow", f"Could not send keys: {exc}")
            return
        self.activateWindow()
        QMessageBox.information(
            self,
            "BibleShow",
            f"Typed “{typed}” into BibleShow.\n\nIf BibleShow did not show John 3:16, try another reference format.",
        )


# ---------------------------------------------------------------- main window

TAB_SMART, TAB_WORDS, TAB_BROWSE = 0, 1, 2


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
        self.pool = QThreadPool.globalInstance()
        self._query_token = 0
        self._results: list[Result] = []
        self._ai_status = ""
        self._tasks: set[Task] = set()
        self.program = RefList()
        self.history_list = RefList()
        self.autoplay = RefList()
        self._autoplay_keys: list[int] = []
        self._autoplay_pos = -1
        self._autoplay_running = False
        self._autoplay_remaining = 0.0
        self.preview_mode = False

        self.display = DisplayWindow("Smart Bible Display")
        self.stage = DisplayWindow("Smart Bible Stage")
        self.hotkeys = GlobalHotkeys(self.hotkey_pressed.emit)
        self.hotkey_pressed.connect(self._on_global_hotkey, Qt.QueuedConnection)
        QApplication.instance().installNativeEventFilter(self.hotkeys)

        self.setWindowTitle(f"Smart Bible {__version__}")
        self.resize(1400, 820)
        self._build_ui()
        self._configure_ai()
        self._apply_font()

        self.search_timer = QTimer(self, singleShot=True, interval=SEARCH_DELAY_MS, timeout=self._run_search)
        self.ai_timer = QTimer(self, singleShot=True, interval=AI_DELAY_MS, timeout=self._run_ai)
        self.status_timer = QTimer(self, interval=5000, timeout=self._refresh_status)
        self.status_timer.start()
        self.autoplay_timer = QTimer(self, interval=250, timeout=self._autoplay_tick)

        self._set_status("Loading Bibles…")
        task = Task(0, build_engine)
        task.signals.done.connect(self._engine_ready)
        task.signals.failed.connect(lambda _t, msg: QMessageBox.critical(self, "Smart Bible", msg))
        self._start(task)

    def _start(self, task: Task) -> None:
        """Keep a reference until the task reports back, then let it go."""
        self._tasks.add(task)
        task.setAutoDelete(False)
        task.signals.done.connect(lambda *_: self._tasks.discard(task))
        task.signals.failed.connect(lambda *_: self._tasks.discard(task))
        self.pool.start(task)

    # ------------------------------------------------------------ layout
    def _build_ui(self) -> None:
        root = QWidget()
        layout = QVBoxLayout(root)

        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Type a reference (jn 3 16), a quote, or what the preacher is talking about…")
        self.search.setClearButtonEnabled(True)
        self.search.textEdited.connect(self._on_text)
        self.search.installEventFilter(self)
        top.addWidget(self.search, 1)
        self.translation = QComboBox()
        self.translation.setToolTip("Main version (shown on screen and in the preview)")
        self.translation.currentIndexChanged.connect(self._on_translation)
        top.addWidget(self.translation)
        self.parallel_btn = QToolButton()
        self.parallel_btn.setText("Parallel ▾")
        self.parallel_btn.setToolTip(f"Show up to {MAX_PARALLEL} versions on screen at once")
        self.parallel_btn.setPopupMode(QToolButton.InstantPopup)
        self.parallel_menu = QMenu(self)
        self.parallel_btn.setMenu(self.parallel_menu)
        top.addWidget(self.parallel_btn)
        settings_btn = QPushButton("Settings")
        settings_btn.clicked.connect(self._open_settings)
        top.addWidget(settings_btn)
        layout.addLayout(top)

        main_split = QSplitter(Qt.Horizontal)

        # ---- left: finding a passage
        self.finder = QTabWidget()
        smart = QSplitter(Qt.Vertical)
        self.results = QListWidget()
        self.results.setItemDelegate(ResultDelegate(self.results))
        self.results.setWordWrap(True)
        self.results.setUniformItemSizes(False)
        self.results.currentRowChanged.connect(self._on_select)
        self.results.itemDoubleClicked.connect(lambda _i: self.show_current())
        smart.addWidget(self.results)
        self.preview = QTextBrowser()
        self.preview.setOpenLinks(False)
        smart.addWidget(self.preview)
        smart.setSizes([420, 260])
        self.finder.addTab(smart, "Smart search  (F2)")
        self.word_panel: WordSearchPanel | None = None
        self.browse_panel: BrowsePanel | None = None
        placeholder_w, placeholder_b = QLabel("Loading…"), QLabel("Loading…")
        self.finder.addTab(placeholder_w, "Word search  (F6)")
        self.finder.addTab(placeholder_b, "Browse  (F7)")
        self.finder.currentChanged.connect(lambda _i: self._update_monitor())
        main_split.addWidget(self.finder)

        # ---- right: presenting
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.monitor = MonitorWidget()
        self.monitor.setToolTip("What is on the projector. Turn on Preview to see the selected passage instead.")
        rl.addWidget(self.monitor)
        self.live_label = QLabel("Hidden")
        self.live_label.setStyleSheet("font-weight: bold")
        rl.addWidget(self.live_label)

        controls = QHBoxLayout()

        def button(text, tip, slot, checkable=False):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setCheckable(checkable)
            (b.toggled if checkable else b.clicked).connect(slot)
            controls.addWidget(b)
            return b

        self.preview_btn = button("Preview", "Show the selected passage in the monitor without putting it on screen", self._toggle_preview, True)
        self.show_btn = button("Show  ⏎", "Put the selected passage on screen (Enter)", lambda: self.show_current())
        self.freeze_btn = button("Freeze  F9", "Keep the screen as it is while you look for the next verse", self.toggle_freeze, True)
        button("Hide  F8", "Clear the screen", self.hide_live)
        button("▲  Ctrl+↑", "Previous verse", lambda: self.step(-1))
        button("▼  Ctrl+↓", "Next verse", lambda: self.step(1))
        rl.addLayout(controls)

        self.side = QTabWidget()
        self.program_panel = RefListPanel(
            self.program,
            [
                ("Add  Ctrl+P", "Add the selected passage", self.program_add),
                ("Remove", "Remove the selected item", self.program_remove),
                ("Up", "Move up", lambda: self.program_move(-1)),
                ("Down", "Move down", lambda: self.program_move(1)),
                ("Clear", "Empty the program", self.program_clear),
                ("◀ Back  Ctrl+←", "Previous program item on screen", lambda: self.program_go(-1)),
                ("Forward ▶  Ctrl+→", "Next program item on screen", lambda: self.program_go(1)),
                ("Load…", "Open a saved program (also BibleShow .prg files)", self.program_load),
                ("Save…", "Save this program", self.program_save),
            ],
        )
        self.program_panel.activated_ref.connect(self._show_or_preview)
        self.side.addTab(self.program_panel, "Program")

        self.history_panel = RefListPanel(
            self.history_list,
            [
                ("Add to program", "Copy the selected item into the program", self._history_to_program),
                ("Clear", "Empty the history", self._history_clear),
            ],
        )
        self.history_panel.activated_ref.connect(self._show_or_preview)
        self.side.addTab(self.history_panel, "History")

        self.side.addTab(self._build_autoplay_tab(), "Auto-play")
        self.side.addTab(self._build_themes_tab(), "Themes")
        rl.addWidget(self.side, 1)
        main_split.addWidget(right)
        main_split.setSizes([700, 640])
        layout.addWidget(main_split, 1)

        self.setCentralWidget(root)
        self.ai_label = QLabel()
        self.out_label = QLabel()
        self.statusBar().addPermanentWidget(self.ai_label)
        self.statusBar().addPermanentWidget(self.out_label)

        for keys, slot in (
            ("Ctrl+Down", lambda: self.step(1)),
            ("Ctrl+Up", lambda: self.step(-1)),
            ("F8", self.hide_live),
            ("F9", lambda: self.freeze_btn.toggle()),
            ("F10", lambda: self.show_current()),
            ("Ctrl+L", self._focus_search),
            ("F2", self._focus_search),
            ("F6", lambda: self._focus_tab(TAB_WORDS)),
            ("F7", lambda: self._focus_tab(TAB_BROWSE)),
            ("Ctrl+P", self.program_add),
            ("Ctrl+Right", lambda: self.program_go(1)),
            ("Ctrl+Left", lambda: self.program_go(-1)),
            ("F11", self._toggle_display_window),
            ("Ctrl+Shift+S", self._save_slide_image),
        ):
            QShortcut(QKeySequence(keys), self, activated=slot)

    def _build_autoplay_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        self.autoplay_panel = RefListPanel(
            self.autoplay,
            [
                ("Add passage", "Add the selected passage", self.autoplay_add),
                ("Add chapter", "Add the whole chapter of the selected passage", self.autoplay_add_chapter),
                ("Remove", "Remove the selected item", self.autoplay_remove),
                ("Clear", "Empty the list", self.autoplay_clear),
                ("Load…", "Open a saved list (also BibleShow .vls/.pls files)", self.autoplay_load),
                ("▶ Play / ❚❚", "Start or pause auto-play", self.autoplay_toggle),
                ("■ Stop", "Stop and hide", self.autoplay_stop),
                ("◀ Verse", "Previous verse", lambda: self.autoplay_skip(-1)),
                ("Verse ▶", "Next verse", lambda: self.autoplay_skip(1)),
                ("Save…", "Save this list with its timing", self.autoplay_save),
            ],
        )
        v.addWidget(self.autoplay_panel, 1)
        form = QHBoxLayout()
        s = self.settings
        self.ap_base = QDoubleSpinBox(minimum=0, maximum=60, value=s.autoplay_base, suffix=" s", singleStep=0.5)
        self.ap_word = QDoubleSpinBox(minimum=0, maximum=3, value=s.autoplay_per_word, suffix=" s/word", singleStep=0.05)
        self.ap_loop = QCheckBox("Loop")
        self.ap_loop.setChecked(s.autoplay_loop)
        form.addWidget(QLabel("Each slide:"))
        form.addWidget(self.ap_base)
        form.addWidget(QLabel("+"))
        form.addWidget(self.ap_word)
        form.addWidget(self.ap_loop)
        form.addStretch(1)
        v.addLayout(form)
        self.ap_status = QLabel("Stopped")
        self.ap_status.setStyleSheet("color: gray")
        v.addWidget(self.ap_status)
        return w

    def _build_themes_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.theme_list = QListWidget()
        self.theme_list.currentTextChanged.connect(self._on_theme_selected)
        v.addWidget(self.theme_list, 1)
        row = QHBoxLayout()
        for label, tip, slot in (
            ("Edit…", "Change the selected theme", self.theme_edit),
            ("New from this…", "Copy the selected theme under a new name", self.theme_copy),
            ("Delete", "Delete (or reset a built-in theme)", self.theme_delete),
            ("Save slide as PNG…", "Save what is on screen as a picture (Ctrl+Shift+S)", self._save_slide_image),
        ):
            b = QPushButton(label)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        v.addLayout(row)
        stage_row = QHBoxLayout()
        stage_row.addWidget(QLabel("Stage display theme:"))
        self.stage_theme = QComboBox()
        self.stage_theme.currentTextChanged.connect(self._on_stage_theme)
        stage_row.addWidget(self.stage_theme, 1)
        v.addLayout(stage_row)
        self._fill_themes()
        return w

    def _fill_themes(self) -> None:
        sample = self._sample_slide()
        for widget in (self.theme_list, self.stage_theme):
            widget.blockSignals(True)
            widget.clear()
            for name in self.themes.names():
                widget.addItem(name)
            widget.blockSignals(False)
        if sample is not None:
            self.theme_list.setIconSize(QSize(128, 72))
            for i in range(self.theme_list.count()):
                item = self.theme_list.item(i)
                img = render_image(sample, self.themes.get(item.text()), 256, 144)
                item.setIcon(QIcon(QPixmap.fromImage(img)))
        items = self.theme_list.findItems(self.settings.theme, Qt.MatchExactly)
        self.theme_list.setCurrentItem(items[0] if items else self.theme_list.item(0))
        self.stage_theme.setCurrentText(self.settings.stage_theme)

    def _apply_font(self) -> None:
        font = QApplication.font()
        font.setPointSize(self.settings.font_size)
        for w in (self.results, self.preview, self.finder):
            w.setFont(font)
        big = QFont(font)
        big.setPointSize(self.settings.font_size + 4)
        self.search.setFont(big)
        self.search.setMinimumHeight(int(big.pointSize() * 2.6))

    def _focus_search(self) -> None:
        self.finder.setCurrentIndex(TAB_SMART)
        self.search.setFocus()
        self.search.selectAll()

    def _focus_tab(self, tab: int) -> None:
        self.finder.setCurrentIndex(tab)
        if tab == TAB_WORDS and self.word_panel:
            self.word_panel.query.setFocus()
            self.word_panel.query.selectAll()
        elif tab == TAB_BROWSE and self.browse_panel:
            self.browse_panel.verses.setFocus()

    # ------------------------------------------------------------ status
    def _set_status(self, text: str) -> None:
        self.statusBar().showMessage(text)

    def _refresh_status(self) -> None:
        s = self.settings
        if s.output == OUTPUT_CLIPBOARD:
            self.out_label.setText("Output: clipboard")
        elif s.output == OUTPUT_BIBLESHOW:
            ok = self.driver.is_running()
            self.out_label.setText(
                "BibleShow: " + ("<span style='color:#2a2'>●</span> found" if ok else "<span style='color:#c33'>●</span> not running")
            )
        else:
            where = f"screen {self.display.screen_index + 1}" if self.display.screen_index >= 0 else "window"
            shown = self.display.isVisible()
            extra = ""
            if self.hotkeys.failed:
                extra = f" · hotkeys in use by another program: {', '.join(self.hotkeys.failed)}"
            dot = "<span style='color:#2a2'>●</span>" if shown else "<span style='color:#c33'>●</span>"
            self.out_label.setText(f"Display: {dot} {where if shown else 'off (F11)'}{extra}")
        if not s.ai_enabled:
            self.ai_label.setText("AI: off")
        elif self.ai is None or not self.ai.configured:
            self.ai_label.setText("AI: no API key (offline search only)")
        elif self.ai.online:
            self.ai_label.setText("AI: <span style='color:#2a2'>●</span> ready" + (f" — {self._ai_status}" if self._ai_status else ""))
        else:
            self.ai_label.setText("AI: <span style='color:#c80'>●</span> offline — using offline search")

    def _configure_ai(self) -> None:
        s = self.settings
        self.ai = AIResolver(s.api_key, s.ai_model) if s.ai_enabled and s.api_key else None

    # ------------------------------------------------------------ engine
    def _engine_ready(self, _token, engine: SearchEngine) -> None:
        self.engine = engine
        self.presenter = Presenter(engine.library)
        self.translation.blockSignals(True)
        for bible_id, bible in engine.library.bibles.items():
            self.translation.addItem(f"{bible_id}", bible_id)
            self.translation.setItemData(self.translation.count() - 1, bible.name, Qt.ToolTipRole)
        idx = self.translation.findData(self.settings.translation)
        self.translation.setCurrentIndex(max(0, idx))
        self.translation.blockSignals(False)

        self.word_panel = WordSearchPanel(engine.library)
        self.word_panel.results.setItemDelegate(ResultDelegate(self.word_panel.results))
        self.browse_panel = BrowsePanel(engine.library)
        self.word_panel.set_version(self.translation.currentData())
        self.browse_panel.set_version(self.translation.currentData())
        for i, panel in ((TAB_WORDS, self.word_panel), (TAB_BROWSE, self.browse_panel)):
            panel.activated_ref.connect(self._show_or_preview)
            panel.selection_changed.connect(self._update_monitor)
            label = self.finder.tabText(i)
            self.finder.removeTab(i)
            self.finder.insertTab(i, panel, label)
        self.finder.setCurrentIndex(TAB_SMART)

        self._fill_parallel_menu()
        self._apply_presenter_settings()
        self._fill_themes()
        self._apply_output()

        msg = f"Ready — {len(engine.library.bibles)} translations loaded."
        if engine.library.errors:
            msg += "  Could not load: " + "; ".join(engine.library.errors)
        if self.themes.errors:
            msg += "  Themes not loaded: " + "; ".join(self.themes.errors)
        self._set_status(msg)
        self._refresh_status()
        threading.Thread(target=engine.warm_up, daemon=True).start()
        if engine.semantic is not None and not engine.semantic.ready:
            self._build_semantic_index()
        if self.search.text().strip():
            self._run_search()

    def _build_semantic_index(self) -> None:
        engine = self.engine
        sem = engine.semantic
        bible = engine.library.get("BSB") or engine.library.any()
        if not sem.model_available():
            self._set_status("Ready (meaning-based search unavailable: model files missing; word search still works).")
            return
        self._set_status("Preparing meaning-based search (one-time, a few minutes)…")
        task = Task(0, lambda: sem.build(bible, progress=task.signals.progress.emit))
        task.signals.progress.connect(lambda done, total: self._set_status(f"Preparing meaning-based search… {done * 100 // total}%"))
        task.signals.done.connect(lambda *_: self._set_status("Meaning-based search ready."))
        task.signals.failed.connect(lambda _t, msg: self._set_status(f"Meaning-based search unavailable: {msg}"))
        self._start(task)

    # ------------------------------------------------------------ smart search
    def _on_text(self, _text: str) -> None:
        self._query_token += 1
        self.finder.setCurrentIndex(TAB_SMART)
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
            return  # typed an exact reference; no need to ask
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
            return  # the operator has typed something else since
        selected = self._selected_result()
        self._results = self.engine.merge_ai(self._results, [(s.ref, s.why) for s in suggestions])
        self._fill_results(keep=selected)

    def _ai_failed(self, token, message: str) -> None:
        self._ai_status = "" if token != self._query_token else message
        self._refresh_status()

    def _fill_results(self, keep: Result | None = None) -> None:
        self.results.blockSignals(True)
        self.results.clear()
        bible_id = self.translation.currentData()
        keep_row = 0
        for row, r in enumerate(self._results):
            rows = self.engine.passage_text(r.ref, bible_id)
            snippet = " ".join(t for _, _, t in rows)[:220]
            tags = ", ".join(SOURCE_LABELS[s] for s in sorted(r.sources) if s in SOURCE_LABELS)
            star = " ✨" if "ai" in r.sources else ""
            note = f" <i>“{html.escape(r.note)}”</i>" if r.note and ("famous" in r.sources or "ai" in r.sources) else ""
            item = QListWidgetItem()
            item.setData(
                Qt.UserRole + 1,
                f"<b>{html.escape(r.ref.display())}</b>{star} <span style='color:gray;font-size:small'>{tags}</span>{note}"
                f"<br>{html.escape(snippet)}",
            )
            self.results.addItem(item)
            if keep is not None and r.key == keep.key:
                keep_row = row
        self.results.blockSignals(False)
        if self._results:
            self.results.setCurrentRow(keep_row)
            self._on_select(keep_row)
        else:
            self.preview.clear()
            self._update_monitor()

    def _selected_result(self) -> Result | None:
        row = self.results.currentRow()
        return self._results[row] if 0 <= row < len(self._results) else None

    def _on_select(self, _row: int) -> None:
        r = self._selected_result()
        if r is None or self.engine is None:
            return
        bible_id = self.translation.currentData()
        rows = self.engine.passage_text(r.ref, bible_id)
        body = "".join(
            f"<p><sup style='color:gray'>{(str(c) + ':') if r.ref.end_chapter not in (None, r.ref.chapter) else ''}{v}</sup> {html.escape(t)}</p>"
            for c, v, t in rows
        )
        size = self.settings.font_size + 6
        self.preview.setHtml(
            f"<h2>{html.escape(r.ref.display())} <span style='color:gray;font-size:small'>{html.escape(bible_id or '')}</span></h2>"
            f"<div style='font-size:{size}pt'>{body}</div>"
        )
        self._update_monitor()

    def _on_translation(self, _idx: int) -> None:
        self.settings.translation = self.translation.currentData()
        self.settings.save()
        if self.word_panel:
            self.word_panel.set_version(self.settings.translation)
            self.browse_panel.set_version(self.settings.translation)
        self._fill_parallel_menu()
        self._apply_presenter_settings()
        if self._results:
            self._fill_results(keep=self._selected_result())

    # ------------------------------------------------------------ parallel versions
    def _fill_parallel_menu(self) -> None:
        self.parallel_menu.clear()
        if self.engine is None:
            return
        main = self.translation.currentData()
        for bible_id, bible in self.engine.library.bibles.items():
            if bible_id == main:
                continue
            act = QAction(f"{bible_id} — {bible.name}", self.parallel_menu, checkable=True)
            act.setChecked(bible_id in self.settings.parallel)
            act.toggled.connect(lambda on, b=bible_id: self._toggle_parallel(b, on))
            self.parallel_menu.addAction(act)
        n = len([p for p in self.settings.parallel if p != main])
        self.parallel_btn.setText(f"Parallel ({n}) ▾" if n else "Parallel ▾")

    def _toggle_parallel(self, bible_id: str, on: bool) -> None:
        par = [p for p in self.settings.parallel if p != bible_id]
        if on:
            if len(par) >= MAX_PARALLEL - 1:
                self._set_status(f"At most {MAX_PARALLEL} versions can be shown together.")
                self._fill_parallel_menu()
                return
            par.append(bible_id)
        self.settings.parallel = par
        self.settings.save()
        self._fill_parallel_menu()
        self._apply_presenter_settings()

    def _apply_presenter_settings(self) -> None:
        p = self.presenter
        if p is None:
            return
        main = self.translation.currentData() or self.settings.translation
        p.verses_per_slide = self.settings.verses_per_slide
        p.show_version_label = self.settings.show_version_label
        p.set_versions([main] + [v for v in self.settings.parallel if v != main])
        self._update_outputs(animate=False)

    # ------------------------------------------------------------ current selection
    def current_ref(self) -> Reference | None:
        tab = self.finder.currentIndex()
        if tab == TAB_WORDS and self.word_panel:
            return self.word_panel.current_ref()
        if tab == TAB_BROWSE and self.browse_panel:
            return self.browse_panel.current_ref()
        r = self._selected_result()
        return r.ref if r else None

    # ------------------------------------------------------------ keyboard
    def eventFilter(self, obj, event) -> bool:
        if obj is self.search and event.type() == QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key_Down, Qt.Key_Up) and event.modifiers() & Qt.ControlModifier:
                self.step(1 if key == Qt.Key_Down else -1)
                return True
            if key in (Qt.Key_Down, Qt.Key_Up, Qt.Key_PageDown, Qt.Key_PageUp):
                step = {Qt.Key_Down: 1, Qt.Key_Up: -1, Qt.Key_PageDown: 5, Qt.Key_PageUp: -5}[key]
                if self._results:
                    row = min(max(0, self.results.currentRow() + step), len(self._results) - 1)
                    self.results.setCurrentRow(row)
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                if self.search_timer.isActive():  # typed fast and hit Enter: search first
                    self.search_timer.stop()
                    self._run_search()
                self.finder.setCurrentIndex(TAB_SMART)
                self.show_current(go_live=False if event.modifiers() & Qt.ShiftModifier else None)
                return True
            if key == Qt.Key_Escape:
                self.search.clear()
                self._results = []
                self._fill_results()
                return True
        return super().eventFilter(obj, event)

    def _on_global_hotkey(self, name: str) -> None:
        actions = {
            "show": lambda: self.show_current(),
            "hide": self.hide_live,
            "freeze": lambda: self.freeze_btn.toggle(),
            "next": lambda: self.step(1),
            "prev": lambda: self.step(-1),
            "forward": lambda: self.program_go(1),
            "back": lambda: self.program_go(-1),
            "activate": self._activate,
        }
        actions[name]()

    def _activate(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self._focus_search()

    # ------------------------------------------------------------ presenting
    def _show_or_preview(self, ref: Reference, live: bool) -> None:
        self.show_ref(ref, go_live=None if live else False)

    def show_current(self, go_live: bool | None = None) -> None:
        ref = self.current_ref()
        if ref is None:
            return
        self.show_ref(ref, go_live)

    def show_ref(self, ref: Reference, go_live: bool | None = None) -> None:
        """Main action. go_live=False only loads (preview / BibleShow 'load only')."""
        s = self.settings
        if s.output == OUTPUT_CLIPBOARD:
            QApplication.clipboard().setText(ref.display())
            self._set_status(f"Copied {ref.display()}")
            return
        if s.output == OUTPUT_BIBLESHOW:
            self._send_to_bibleshow(ref, go_live)
            if self.presenter:
                self.presenter.select(ref)
                self._remember(ref)
                self._update_monitor()
            return
        if self.presenter is None:
            return
        if go_live is False:
            self.presenter.select(ref)
            self.preview_btn.setChecked(True)
            self._update_monitor()
            self._set_status(f"Loaded {ref.display()} (press F10 to show)")
            return
        self.presenter.show(ref)
        self.freeze_btn.blockSignals(True)
        self.freeze_btn.setChecked(False)
        self.freeze_btn.blockSignals(False)
        if self.presenter.live is not None:
            self._remember(ref)
        self._update_outputs()
        extra = "  (Ctrl+↓ for the next verse)" if ref.is_range or ref.verse is None else ""
        self._set_status(f"On screen: {ref.display()}{extra}")

    def _remember(self, ref: Reference) -> None:
        items = self.history_list.items
        if not items or items[-1] != ref:
            items.append(ref)
            del items[:-500]
            self.history_panel.refresh()
            self.history_panel.select(len(items) - 1)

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
            self._focus_search()
        extra = "  (range: use Next verse (Ctrl+↓) to step through)" if ref.is_range else ""
        self._set_status(f"Sent to BibleShow: {typed}{extra}")

    def _bibleshow_hotkey(self, which: str) -> None:
        try:
            self.driver.hotkey(which)
            self._set_status({"next": "Next verse", "prev": "Previous verse", "hide": "Hidden", "show": "Shown"}[which])
        except Exception as exc:
            self._set_status(f"Could not control BibleShow: {exc}")

    def step(self, direction: int) -> None:
        if self.settings.output == OUTPUT_BIBLESHOW:
            self._bibleshow_hotkey("next" if direction > 0 else "prev")
        if self.presenter is None or self.settings.output == OUTPUT_CLIPBOARD:
            return
        if not self.presenter.step(direction):
            self._set_status("No more verses in that direction.")
            return
        self._update_outputs()

    def hide_live(self) -> None:
        if self.settings.output == OUTPUT_BIBLESHOW:
            self._bibleshow_hotkey("hide")
        if self.presenter is None:
            return
        self.presenter.hide()
        self.freeze_btn.blockSignals(True)
        self.freeze_btn.setChecked(False)
        self.freeze_btn.blockSignals(False)
        if self._autoplay_running:
            self.autoplay_stop()
        self._update_outputs()

    def toggle_freeze(self, _checked: bool = False) -> None:
        if self.presenter is None:
            return
        frozen = self.presenter.toggle_freeze()
        self.freeze_btn.blockSignals(True)
        self.freeze_btn.setChecked(frozen)
        self.freeze_btn.blockSignals(False)
        self._update_outputs()
        self._set_status("Frozen: the screen stays as it is" if frozen else "Unfrozen")

    def _toggle_preview(self, on: bool) -> None:
        self.preview_mode = on
        self._update_monitor()

    def _theme(self):
        return self.themes.get(self.settings.theme)

    def _update_monitor(self) -> None:
        p = self.presenter
        if p is None:
            return
        if self.preview_mode:
            ref = self.current_ref()
            slide = None
            if ref is not None:
                saved = (p.selected, p.passage)
                if p.select(ref):
                    slide = p.selected_slide()
                p.selected, p.passage = saved
            self.monitor.show_background_when_hidden = True
            self.monitor.set_content(slide, self._theme(), animate=False)
            self.monitor.set_badge("PREVIEW", "#2563eb")
        else:
            self.monitor.show_background_when_hidden = self.settings.hidden_shows_background
            self.monitor.set_content(p.live, self._theme(), animate=False)
            if p.live is None:
                self.monitor.set_badge("HIDDEN", "#6b7280")
            elif p.frozen:
                self.monitor.set_badge("FROZEN", "#d97706")
            else:
                self.monitor.set_badge("LIVE", "#dc2626")
        self.live_label.setText(presenter_label(p))

    def _update_outputs(self, animate: bool = True) -> None:
        p = self.presenter
        if p is None:
            return
        if self.settings.output == OUTPUT_DISPLAY:
            theme = self._theme()
            for win in (self.display, self.stage):
                win.transition_ms = self.settings.transition_ms
                win.show_background_when_hidden = self.settings.hidden_shows_background
            self.display.set_content(p.live, theme, animate=animate)
            if self.stage.isVisible():
                self.stage.set_content(p.live, self.themes.get(self.settings.stage_theme), animate=animate)
            self._write_data(p.live, theme)
        self._update_monitor()

    def _write_data(self, slide, theme) -> None:
        s = self.settings
        if not s.data_output:
            return
        folder = Path(s.data_folder or user_dir() / "output")
        try:
            image = None
            if s.data_png:
                folder.mkdir(parents=True, exist_ok=True)
                image = folder / "image.png"
                tmp = folder / "image.tmp.png"
                render_image(slide, theme).save(str(tmp), "PNG")
                tmp.replace(image)
            write_text_files(folder, slide, image)
        except OSError as exc:
            self._set_status(f"Could not write data output: {exc}")

    def _apply_output(self) -> None:
        """Open/close the projector windows and hotkeys to match the settings."""
        s = self.settings
        self.hotkeys.unregister()
        if s.output == OUTPUT_DISPLAY:
            placed = self.display.place(s.display_screen)
            if not placed:
                self.display.hide()
                self._set_status("Only one screen found: press F11 to open the display as a window.")
            if s.stage_enabled and s.stage_screen != self.display.screen_index:
                if not self.stage.place(s.stage_screen):
                    self.stage.hide()
            else:
                self.stage.hide()
            if s.global_hotkeys:
                self.hotkeys.register()
        else:
            self.display.hide()
            self.stage.hide()
        self._update_outputs(animate=False)
        self._refresh_status()

    def _toggle_display_window(self) -> None:
        if self.settings.output != OUTPUT_DISPLAY:
            return
        if self.display.isVisible():
            self.display.hide()
        elif not self.display.place(self.settings.display_screen):
            self.display.place_windowed()
        self._update_outputs(animate=False)
        self.activateWindow()
        self._refresh_status()

    def _save_slide_image(self) -> None:
        p = self.presenter
        slide = p.live if p and p.live else (p.selected_slide() if p else None)
        if slide is None:
            self._set_status("Nothing to save: show or select a passage first.")
            return
        name = slide.reference_text.replace(":", ".") + ".png"
        path, _ = QFileDialog.getSaveFileName(self, "Save slide", str(Path.home() / name), "PNG image (*.png)")
        if path:
            render_image(slide, self._theme()).save(path, "PNG")
            self._set_status(f"Saved {path}")

    # ------------------------------------------------------------ program
    def program_add(self) -> None:
        ref = self.current_ref()
        if ref is None:
            return
        row = self.program_panel.selected_row()
        at = self.program.add(ref, row + 1 if row >= 0 else None)
        self.program_panel.refresh()
        self.program_panel.select(at)
        self.side.setCurrentWidget(self.program_panel)
        self._set_status(f"Added {ref.display()} to the program")

    def program_remove(self) -> None:
        self.program.remove(self.program_panel.selected_row())
        self.program_panel.refresh()

    def program_move(self, delta: int) -> None:
        row = self.program.move(self.program_panel.selected_row(), delta)
        self.program_panel.refresh()
        self.program_panel.select(row)

    def program_clear(self) -> None:
        if self.program.items and QMessageBox.question(self, "Program", "Empty the program list?") == QMessageBox.Yes:
            self.program.clear()
            self.program_panel.refresh()

    def program_go(self, delta: int) -> None:
        ref = self.program.go(delta)
        self.program_panel.refresh()
        if ref is None:
            self._set_status("End of the program list.")
            return
        self.program_panel.select(self.program.index)
        self.show_ref(ref)

    def _list_folder(self, name: str) -> Path:
        path = user_dir() / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def program_load(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open program", str(self._list_folder("programs")), f"Programs (*{PROGRAM_SUFFIX} *.prg);;All files (*)"
        )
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

    # ------------------------------------------------------------ history
    def _history_to_program(self) -> None:
        row = self.history_panel.selected_row()
        if 0 <= row < len(self.history_list.items):
            self.program.add(self.history_list.items[row])
            self.program_panel.refresh()

    def _history_clear(self) -> None:
        self.history_list.clear()
        self.history_panel.refresh()

    # ------------------------------------------------------------ auto-play
    def _timing(self) -> AutoPlayTiming:
        s = self.settings
        s.autoplay_base, s.autoplay_per_word, s.autoplay_loop = self.ap_base.value(), self.ap_word.value(), self.ap_loop.isChecked()
        return AutoPlayTiming(base_seconds=s.autoplay_base, seconds_per_word=s.autoplay_per_word, loop=s.autoplay_loop)

    def autoplay_add(self) -> None:
        ref = self.current_ref()
        if ref is not None:
            self.autoplay.add(ref)
            self.autoplay_panel.refresh()

    def autoplay_add_chapter(self) -> None:
        ref = self.current_ref()
        if ref is not None:
            self.autoplay.add(Reference(ref.book, ref.chapter))
            self.autoplay_panel.refresh()

    def autoplay_remove(self) -> None:
        self.autoplay.remove(self.autoplay_panel.selected_row())
        self.autoplay_panel.refresh()

    def autoplay_clear(self) -> None:
        self.autoplay_stop()
        self.autoplay.clear()
        self.autoplay_panel.refresh()

    def autoplay_load(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open verse list", str(self._list_folder("autoplay")), f"Verse lists (*{AUTOPLAY_SUFFIX} *.vls *.pls);;All files (*)"
        )
        if not path:
            return
        try:
            loaded, extra = RefList.load(Path(path))
        except Exception as exc:
            QMessageBox.warning(self, "Auto-play", f"Could not open {Path(path).name}: {exc}")
            return
        self.autoplay_stop()
        self.autoplay.items, self.autoplay.index = loaded.items, -1
        timing = extra.get("timing", {})
        self.ap_base.setValue(float(timing.get("base_seconds", self.ap_base.value())))
        self.ap_word.setValue(float(timing.get("seconds_per_word", self.ap_word.value())))
        self.ap_loop.setChecked(bool(timing.get("loop", self.ap_loop.isChecked())))
        self.autoplay_panel.refresh()

    def autoplay_save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save verse list", str(self._list_folder("autoplay") / f"Verses{AUTOPLAY_SUFFIX}"), f"Verse lists (*{AUTOPLAY_SUFFIX})")
        if path:
            if not path.endswith(AUTOPLAY_SUFFIX):
                path += AUTOPLAY_SUFFIX
            t = self._timing()
            self.autoplay.save(Path(path), "autoplay", {"timing": {"base_seconds": t.base_seconds, "seconds_per_word": t.seconds_per_word, "loop": t.loop}})

    def autoplay_toggle(self) -> None:
        if self.presenter is None or self.settings.output != OUTPUT_DISPLAY:
            self._set_status("Auto-play needs Smart Bible's own projector window (Settings → Output).")
            return
        if self._autoplay_running:
            self._autoplay_running = False
            self.autoplay_timer.stop()
            self.ap_status.setText("Paused")
            return
        if not self.autoplay.items:
            self._set_status("Add passages to the auto-play list first.")
            return
        if not self._autoplay_keys:
            self._autoplay_keys = expand_verses(self.autoplay.items, self.presenter.primary)
            self._autoplay_pos = -1
        if not self._autoplay_keys:
            return
        self._autoplay_running = True
        if self._autoplay_pos < 0 or self.presenter.live is None:
            self.autoplay_skip(1 if self._autoplay_pos < 0 else 0)
        self.autoplay_timer.start()

    def autoplay_skip(self, delta: int) -> None:
        if self.presenter is None:
            return
        if not self._autoplay_keys:
            self._autoplay_keys = expand_verses(self.autoplay.items, self.presenter.primary)
        if not self._autoplay_keys:
            return
        pos = self._autoplay_pos + delta
        if pos >= len(self._autoplay_keys):
            if not self._timing().loop:
                self.autoplay_stop()
                return
            pos = 0
        pos = max(0, pos)
        self._autoplay_pos = pos
        ref = key_ref(self._autoplay_keys[pos])
        self.presenter.verses_per_slide = 1
        self.presenter.show(ref)
        self.presenter.verses_per_slide = self.settings.verses_per_slide
        self._update_outputs()
        slide = self.presenter.live
        text = slide.parts[0].text if slide and slide.parts else ""
        self._autoplay_remaining = self._timing().duration(text)
        self.ap_status.setText(f"{ref.display()} · verse {pos + 1} of {len(self._autoplay_keys)}")

    def _autoplay_tick(self) -> None:
        if not self._autoplay_running:
            return
        self._autoplay_remaining -= self.autoplay_timer.interval() / 1000
        if self._autoplay_remaining <= 0:
            self.autoplay_skip(1)
        elif self._autoplay_pos >= 0:
            ref = key_ref(self._autoplay_keys[self._autoplay_pos])
            self.ap_status.setText(
                f"Playing {ref.display()} · verse {self._autoplay_pos + 1} of {len(self._autoplay_keys)} · next in {self._autoplay_remaining:.0f}s"
            )

    def autoplay_stop(self) -> None:
        was_running = self._autoplay_running or self._autoplay_pos >= 0
        self._autoplay_running = False
        self.autoplay_timer.stop()
        self._autoplay_keys = []
        self._autoplay_pos = -1
        self.ap_status.setText("Stopped")
        if was_running and self.presenter and self.presenter.live is not None:
            self.presenter.hide()
            self._update_outputs()

    # ------------------------------------------------------------ themes
    def _on_theme_selected(self, name: str) -> None:
        if not name:
            return
        self.settings.theme = name
        self.settings.save()
        self._update_outputs()

    def _on_stage_theme(self, name: str) -> None:
        if name:
            self.settings.stage_theme = name
            self.settings.save()
            self._update_outputs(animate=False)

    def _sample_slide(self):
        p = self.presenter
        if p is None:
            return None
        if p.live is not None:
            return p.live
        saved = (p.selected, p.passage)
        p.select(Reference(43, 3, 16, 3, 16))
        slide = p.selected_slide()
        p.selected, p.passage = saved
        return slide

    def theme_edit(self) -> None:
        theme = self.themes.get(self.settings.theme)
        dialog = ThemeDialog(theme, self._sample_slide(), self)
        if dialog.exec() == QDialog.Accepted:
            new = dialog.value()
            self.themes.save(new)
            if new.name != theme.name and theme.name not in self.themes.builtin_names:
                self.themes.delete(theme.name)
            self.settings.theme = new.name
            self.settings.save()
            self._fill_themes()
            self._update_outputs()

    def theme_copy(self) -> None:
        theme = self.themes.get(self.settings.theme)
        name, ok = QInputDialog.getText(self, "New theme", "Name:", text=f"{theme.name} copy")
        if ok and name.strip():
            self.themes.save(theme.copy(name=name.strip()))
            self.settings.theme = name.strip()
            self.settings.save()
            self._fill_themes()
            self.theme_edit()

    def theme_delete(self) -> None:
        name = self.settings.theme
        if QMessageBox.question(self, "Themes", f"Delete theme “{name}”? (Built-in themes are reset instead.)") != QMessageBox.Yes:
            return
        if self.themes.delete(name):
            self.settings.theme = self.themes.names()[0]
        self.settings.save()
        self._fill_themes()
        self._update_outputs()

    # ------------------------------------------------------------ settings
    def _open_settings(self) -> None:
        versions = self.engine.library.ids() if self.engine else []
        dialog = SettingsDialog(self.settings, versions, self)
        if dialog.exec() == QDialog.Accepted:
            self.settings = dialog.apply()
            self.settings.save()
            self.driver = BibleShowDriver(self.settings.bibleshow)
            self._configure_ai()
            self._apply_font()
            self._apply_presenter_settings()
            self._apply_output()
            if self._results:
                self._fill_results(keep=self._selected_result())
        else:
            self.settings = Settings.load()  # discard edits made by "Test"
            self.driver = BibleShowDriver(self.settings.bibleshow)

    def closeEvent(self, event) -> None:
        self._timing()  # remember auto-play timing
        self.settings.save()
        self.hotkeys.unregister()
        self.display.close()
        self.stage.close()
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Smart Bible")
    window = MainWindow(Settings.load())
    window.show()
    window.search.setFocus()
    return app.exec()
