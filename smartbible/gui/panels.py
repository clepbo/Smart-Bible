"""The dockable panels of the main window, laid out like BibleShow:
Reference, Browser, Control, Monitor, Program, Search, History and AutoPlay,
plus Smart Bible's own Smart search. (Options is in ``options.py``.)

Panels only hold widgets and emit signals; the main window decides what
happens (it owns the presenter and the outputs)."""

from __future__ import annotations

import html

from PySide6.QtCore import QEvent, Qt, QUrl, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import books, reference
from ..bible import WOC_CLOSE, WOC_OPEN, Library, split_key, verse_key
from ..config import AutoPlayConfig, Settings
from ..display import TRANSITIONS, MonitorWidget
from ..lists import RefList
from ..presenter import MAX_PARALLEL
from ..reference import Reference
from .common import HTML_ROLE, book_abbr, REF_ROLE, ColorButton, ResultDelegate, combo, short_label

ARROWS = {"left": "◀", "right": "▶", "up": "▲", "down": "▼"}


def _button(text: str, tip: str, slot=None, checkable: bool = False, big: bool = False) -> QPushButton:
    b = QPushButton(text)
    b.setToolTip(tip)
    b.setCheckable(checkable)
    if big:
        b.setMinimumHeight(44)
        b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        f = b.font()
        f.setBold(True)
        b.setFont(f)
    if slot is not None:
        (b.toggled if checkable else b.clicked).connect(slot)
    return b


class RefListView(QListWidget):
    """List of references: Enter / double-click emits ``activated_ref``."""

    activated_ref = Signal(object, bool)  # (Reference, go_live)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.itemDoubleClicked.connect(lambda item: self._emit(item, True))

    def _emit(self, item, live: bool) -> None:
        ref = item.data(REF_ROLE) if item else None
        if ref is not None:
            self.activated_ref.emit(ref, live)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._emit(self.currentItem(), not (event.modifiers() & Qt.ShiftModifier))
            return
        super().keyPressEvent(event)

    def current_ref(self) -> Reference | None:
        item = self.currentItem()
        return item.data(REF_ROLE) if item else None

    def fill(self, refs: list[Reference], label, marker: int = -1, keep_row: bool = True) -> None:
        row = self.currentRow()
        self.clear()
        for i, ref in enumerate(refs):
            item = QListWidgetItem(("▶ " if i == marker else "") + label(ref))
            item.setData(REF_ROLE, ref)
            self.addItem(item)
        if refs and keep_row:
            self.setCurrentRow(min(max(row, 0), len(refs) - 1))


# ---------------------------------------------------------------- Reference


class ReferencePanel(QWidget):
    """Bible version checklist, book / chapter / verse pickers and the
    reference box (type "mt6.9" or "gen 2 18", Enter or View)."""

    viewed = Signal(object)  # Reference
    versions_changed = Signal(list)
    smart_query = Signal(str)
    info_requested = Signal(str)
    bibles_requested = Signal()

    def __init__(self, library: Library, settings: Settings, parent=None):
        super().__init__(parent)
        self.library = library
        self.settings = settings
        self._quiet = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)

        lay.addWidget(QLabel("Bible Version"))
        self.versions = QListWidget()
        self.versions.setDragDropMode(QAbstractItemView.InternalMove)
        self.versions.setToolTip(f"Tick up to {MAX_PARALLEL} versions to show them in parallel. Drag to change the order.")
        self.versions.setMaximumHeight(110)
        self.versions.itemChanged.connect(self._versions_changed)
        self.versions.model().rowsMoved.connect(lambda *_: self._versions_changed())
        lay.addWidget(self.versions)
        row = QHBoxLayout()
        info = _button("Information", "About the selected version", lambda: self.info_requested.emit(self.current_version()))
        more = QToolButton()
        more.setText("⭳")
        more.setToolTip("Install or manage Bibles (Options → Bibles)")
        more.clicked.connect(self.bibles_requested)
        row.addWidget(info, 1)
        row.addWidget(more)
        lay.addLayout(row)

        lay.addWidget(QLabel("Book"))
        self.books = QListWidget()
        self.books.currentRowChanged.connect(self._book_changed)
        lay.addWidget(self.books, 1)

        grid = QGridLayout()
        grid.addWidget(QLabel("Chapter"), 0, 0)
        grid.addWidget(QLabel("Verse"), 0, 1)
        self.chapter = QComboBox()
        self.verse = QComboBox()
        self.chapter.currentIndexChanged.connect(self._chapter_changed)
        self.verse.currentIndexChanged.connect(lambda _i: self._emit())
        grid.addWidget(self.chapter, 1, 0)
        grid.addWidget(self.verse, 1, 1)
        lay.addLayout(grid)

        arrows = QHBoxLayout()
        for key, tip, slot in (
            ("left", "Previous chapter", lambda: self.move_chapter(-1)),
            ("right", "Next chapter", lambda: self.move_chapter(1)),
            ("up", "Previous verse", lambda: self.move_verse(-1)),
            ("down", "Next verse", lambda: self.move_verse(1)),
        ):
            b = _button(ARROWS[key], tip, slot)
            b.setFocusPolicy(Qt.NoFocus)
            arrows.addWidget(b)
        lay.addLayout(arrows)

        lay.addWidget(QLabel("Reference"))
        self.ref_edit = QLineEdit()
        self.ref_edit.setPlaceholderText("e.g. mt6.9 or gen 2 18 (F5)")
        self.ref_edit.setToolTip("Type a reference and press Enter. Anything else is looked up with Smart search.")
        self.ref_edit.returnPressed.connect(self.view_typed)
        lay.addWidget(self.ref_edit)
        lay.addWidget(_button("View", "View the typed reference (F9)", self.view_typed))
        self.status = QLabel("")
        self.status.setStyleSheet("color: gray")
        lay.addWidget(self.status)

        self.fill_versions()
        self.fill_books()

    # ------------------------------------------------------------ versions
    def version_name(self, bible_id: str) -> str:
        names = self.settings.version_names.get(bible_id)
        return names[0] if names and names[0] else bible_id

    def fill_versions(self) -> None:
        s = self.settings
        checked = [s.translation] + [p for p in s.parallel if p != s.translation]
        order = [v for v in checked if self.library.get(v)] + [v for v in self.library.ids() if v not in checked]
        self.versions.blockSignals(True)
        self.versions.clear()
        for vid in order:
            bible = self.library.get(vid)
            full = (s.version_names.get(vid) or ["", ""])[1] or bible.name
            item = QListWidgetItem(self.version_name(vid))
            item.setData(Qt.UserRole, vid)
            item.setToolTip(full)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if vid in checked else Qt.Unchecked)
            self.versions.addItem(item)
        self.versions.blockSignals(False)
        self.versions.setCurrentRow(0)

    def checked_versions(self) -> list[str]:
        out = []
        for i in range(self.versions.count()):
            item = self.versions.item(i)
            if item.checkState() == Qt.Checked:
                out.append(item.data(Qt.UserRole))
        return out

    def current_version(self) -> str:
        item = self.versions.currentItem()
        return item.data(Qt.UserRole) if item else self.settings.translation

    def _versions_changed(self, item: QListWidgetItem | None = None) -> None:
        checked = self.checked_versions()
        if len(checked) > MAX_PARALLEL and item is not None:
            self.versions.blockSignals(True)
            item.setCheckState(Qt.Unchecked)
            self.versions.blockSignals(False)
            checked = self.checked_versions()
        if not checked:
            self.versions.blockSignals(True)
            (item or self.versions.item(0)).setCheckState(Qt.Checked)
            self.versions.blockSignals(False)
            checked = self.checked_versions()
        self.versions_changed.emit(checked)

    # ------------------------------------------------------------ books
    def fill_books(self) -> None:
        current = self.current_book()
        order = sorted(books.NAMES, key=lambda n: books.NAMES[n]) if self.settings.alphabetical_books else list(books.NAMES)
        self.books.blockSignals(True)
        self.books.clear()
        for n in order:
            item = QListWidgetItem(books.NAMES[n])
            item.setData(Qt.UserRole, n)
            self.books.addItem(item)
        self.books.blockSignals(False)
        self._select_book(current or 43)

    def _select_book(self, book: int) -> None:
        for i in range(self.books.count()):
            if self.books.item(i).data(Qt.UserRole) == book:
                self.books.setCurrentRow(i)
                return

    def current_book(self) -> int | None:
        item = self.books.currentItem() if hasattr(self, "books") else None
        return item.data(Qt.UserRole) if item else None

    def _bible(self):
        vid = (self.checked_versions() or [self.settings.translation])[0]
        return self.library.get(vid) or self.library.any()

    def _book_changed(self, _row: int) -> None:
        book = self.current_book()
        if book is None:
            return
        self._quiet_fill(self.chapter, range(1, self._bible().last_chapter(book) + 1), 1)
        self._chapter_changed()

    def _chapter_changed(self, *_args) -> None:
        book = self.current_book()
        chapter = self.chapter.currentData()
        if book is None or chapter is None:
            return
        self._quiet_fill(self.verse, range(1, self._bible().last_verse(book, chapter) + 1), 1)
        self._emit()

    @staticmethod
    def _quiet_fill(box: QComboBox, values, current: int) -> None:
        box.blockSignals(True)
        box.clear()
        for v in values:
            box.addItem(str(v), v)
        box.setCurrentIndex(max(0, box.findData(current)))
        box.blockSignals(False)

    def current_ref(self) -> Reference | None:
        book, chapter, verse = self.current_book(), self.chapter.currentData(), self.verse.currentData()
        if book is None or chapter is None or verse is None:
            return None
        return Reference(book, chapter, verse, chapter, verse)

    def _emit(self) -> None:
        if self._quiet:
            return
        ref = self.current_ref()
        if ref is not None:
            self.viewed.emit(ref)

    def set_ref(self, ref: Reference, label: str = "") -> None:
        """Show a reference in the pickers without emitting ``viewed``."""
        self._quiet = True
        try:
            if self.current_book() != ref.book:
                self._select_book(ref.book)
            bible = self._bible()
            if self.chapter.currentData() != ref.chapter or self.chapter.count() != bible.last_chapter(ref.book):
                self._quiet_fill(self.chapter, range(1, bible.last_chapter(ref.book) + 1), ref.chapter)
                self._quiet_fill(self.verse, range(1, bible.last_verse(ref.book, ref.chapter) + 1), ref.verse or 1)
            else:
                self.verse.blockSignals(True)
                self.verse.setCurrentIndex(max(0, self.verse.findData(ref.verse or 1)))
                self.verse.blockSignals(False)
        finally:
            self._quiet = False
        self.status.setText(label)

    def move_chapter(self, delta: int) -> None:
        i = self.chapter.currentIndex() + delta
        if 0 <= i < self.chapter.count():
            self.chapter.setCurrentIndex(i)
        else:
            row = self.books.currentRow() + delta
            if 0 <= row < self.books.count():
                self.books.setCurrentRow(row)
                if delta < 0:
                    self.chapter.setCurrentIndex(self.chapter.count() - 1)

    def move_verse(self, delta: int) -> None:
        i = self.verse.currentIndex() + delta
        if 0 <= i < self.verse.count():
            self.verse.setCurrentIndex(i)
        else:
            self.move_chapter(delta)
            if delta < 0:
                self.verse.setCurrentIndex(self.verse.count() - 1)

    def view_typed(self) -> None:
        text = self.ref_edit.text().strip()
        if not text:
            self._emit()
            return
        ref = reference.parse(text)
        bible = self._bible()
        if ref is not None and bible.last_chapter(ref.book) >= ref.chapter:
            self.ref_edit.selectAll()
            self.viewed.emit(ref)
        else:
            self.smart_query.emit(text)


# ---------------------------------------------------------------- Browser


class VerseBrowser(QTextBrowser):
    """Chapter text with per-verse command links. Up/Down select verses, Enter shows."""

    key_step = Signal(int)
    key_enter = Signal()
    text_selected = Signal(str)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key in (Qt.Key_Up, Qt.Key_Down) and not event.modifiers():
            self.key_step.emit(-1 if key == Qt.Key_Up else 1)
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self.key_enter.emit()
            return
        super().keyPressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        text = self.textCursor().selectedText().strip()
        self.text_selected.emit(text if len(text) <= 120 else "")


MODE_CHAPTER, MODE_SEARCH, MODE_BOOKS, MODE_CHAPTERS, MODE_VERSES = "chapter", "search", "books", "chapters", "verses"


class BrowserPanel(QWidget):
    """Reads the chapter around the selected verse (or search results), with
    ▶ show, + add to program, ❄ freeze and ⊘ hide links beside each verse."""

    select_key = Signal(int)  # view this verse
    show_key = Signal(int)
    add_key = Signal(int)
    freeze = Signal()
    hide = Signal()
    navigate = Signal(object)  # Reference (from the Books / Chapters / Verses grids)
    highlight = Signal(str)
    title_changed = Signal(str)

    def __init__(self, library: Library, settings: Settings, parent=None):
        super().__init__(parent)
        self.library = library
        self.settings = settings
        self.mode = MODE_CHAPTER
        self.version = settings.translation
        self.selected: tuple[int, int] | None = None  # (first, last) keys of the selected slide
        self.live: tuple[int, int] | None = None
        self.frozen = False
        self.results: list[int] = []
        self.result_spans: dict[int, list[tuple[int, int]]] = {}
        self.search_label = ""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.title = QLabel("")
        self.title.setStyleSheet("font-weight: bold")
        lay.addWidget(self.title)
        self.view = VerseBrowser()
        self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(self._anchor)
        self.view.key_step.connect(self._key_step)
        self.view.key_enter.connect(lambda: self.selected and self.show_key.emit(self.selected[0]))
        self.view.text_selected.connect(self.highlight)
        lay.addWidget(self.view, 1)
        bottom = QHBoxLayout()
        for label, mode in (("Books", MODE_BOOKS), ("Chapters", MODE_CHAPTERS), ("Verses", MODE_VERSES)):
            b = _button(label, f"Choose from the {label.lower()}", lambda _c=False, m=mode: self.set_mode(m))
            b.setFocusPolicy(Qt.NoFocus)
            bottom.addWidget(b)
        bottom.addStretch(1)
        self.font_slider = QSlider(Qt.Horizontal)
        self.font_slider.setRange(8, 36)
        self.font_slider.setValue(settings.browser_font_size)
        self.font_slider.setMaximumWidth(120)
        self.font_slider.setToolTip("Text size")
        self.font_slider.valueChanged.connect(self._font_changed)
        bottom.addWidget(self.font_slider)
        lay.addLayout(bottom)

    # ------------------------------------------------------------ state
    def bible(self):
        return self.library.get(self.version) or self.library.any()

    def set_state(self, version: str, selected: tuple[int, int] | None, live: tuple[int, int] | None, frozen: bool) -> None:
        changed_sel = selected != self.selected
        self.version, self.selected, self.live, self.frozen = version, selected, live, frozen
        if changed_sel and self.mode in (MODE_BOOKS, MODE_CHAPTERS, MODE_VERSES):
            self.mode = MODE_CHAPTER
        self.render(scroll=changed_sel)

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.render(scroll=True)

    def show_results(self, keys: list[int], spans: dict[int, list[tuple[int, int]]], label: str) -> None:
        self.results, self.result_spans, self.search_label = keys, spans, label
        self.mode = MODE_SEARCH
        self.render(scroll=True)

    def _font_changed(self, size: int) -> None:
        self.settings.browser_font_size = size
        self.render(scroll=False)

    # ------------------------------------------------------------ html
    def _verse_html(self, text: str, spans: list[tuple[int, int]] | None = None) -> str:
        out, red = [], False
        marks = {}
        for a, b in spans or []:
            marks[a] = "<b><u>"
            marks[b] = "</u></b>" + marks.get(b, "")
        for i, ch in enumerate(text):
            if i in marks:
                out.append(marks[i])
            if ch == WOC_OPEN:
                out.append("<span style='color:#c0262d'>")
                red = True
            elif ch == WOC_CLOSE:
                if red:
                    out.append("</span>")
                red = False
            else:
                out.append(html.escape(ch))
        if len(text) in marks:
            out.append(marks[len(text)])
        if red:
            out.append("</span>")
        return "".join(out)

    def _text_color(self) -> str:
        return self.view.palette().color(self.view.foregroundRole()).name()

    def _row(self, key: int, text: str, label: str, spans=None) -> str:
        in_sel = self.selected is not None and self.selected[0] <= key <= self.selected[1]
        in_live = self.live is not None and self.live[0] <= key <= self.live[1]
        dark = self.view.palette().base().color().lightness() < 100
        if in_live:
            bg = "#5a4410" if dark else "#ffd78a"
        elif in_sel:
            bg = "#203a66" if dark else "#cfe0ff"
        else:
            bg = "transparent"
        link = "text-decoration:none; font-size:large"
        if in_live:
            first = f"<a style='{link}' href='unfreeze'>☀</a>" if self.frozen else f"<a style='{link}' href='freeze'>❄</a>"
            cmds = f"{first} <a style='{link}' href='add:{key}'>+</a> <a style='{link}' href='hide'>⊘</a>"
        else:
            cmds = f"<a style='{link};color:#c0262d' href='show:{key}'>▶</a> <a style='{link}' href='add:{key}'>+</a>"
        return (
            f"<tr><td width='70' align='center' style='background:{bg}; padding:4px'><a name='v{key}'></a>"
            f"<a href='sel:{key}' style='text-decoration:none; color:#2f7d4a'><b>{label}</b></a><br>{cmds}</td>"
            f"<td style='background:{bg}; padding:4px'><a href='sel:{key}' style='text-decoration:none; color:{self._text_color()}'>"
            f"{self._verse_html(text, spans)}</a></td></tr>"
        )

    def render(self, scroll: bool = True) -> None:
        s = self.settings
        font = f"font-family:'{s.browser_font}';" if s.browser_font else ""
        style = f"<body style=\"{font} font-size:{s.browser_font_size}pt\">"
        bible = self.bible()
        anchor = ""
        if self.mode == MODE_SEARCH:
            rows = []
            for key in self.results:
                b, c, v = split_key(key)
                label = f"{book_abbr(b)}<br>{c}:{v}"
                rows.append(self._row(key, bible.texts.get(key, ""), label, self.result_spans.get(key)))
            body = "<table width='100%' cellspacing='0'>" + "".join(rows) + "</table>"
            title = self.search_label
            if self.selected and self.selected[0] in self.results:
                anchor = f"v{self.selected[0]}"
        elif self.mode in (MODE_BOOKS, MODE_CHAPTERS, MODE_VERSES):
            body, title = self._grid_html(bible), {"books": "Books", "chapters": "Chapters", "verses": "Verses"}[self.mode]
        else:
            if self.selected is None:
                self.view.setHtml(style + "<p style='color:gray'>Choose a passage in Reference, or type one (F5).</p>")
                self.title.setText("")
                self.title_changed.emit("")
                return
            b, c, v = split_key(self.selected[0])
            last = bible.last_verse(b, c)
            lo, hi = 1, last
            if not s.browser_full_chapter:
                _, _, v2 = split_key(self.selected[1])
                lo, hi = max(1, v - 1), min(last, v2 + 1)
            rows = []
            for n in range(lo, hi + 1):
                key = verse_key(b, c, n)
                text = bible.texts.get(key)
                if text:
                    rows.append(self._row(key, text, f"{c} : {n}"))
            body = "<table width='100%' cellspacing='0'>" + "".join(rows) + "</table>"
            first, lastk = self.selected
            ref = Reference(b, c, v, split_key(lastk)[1], split_key(lastk)[2])
            title = f"{ref.display()} ({bible.id})"
            anchor = f"v{first}"
        bar = self.view.verticalScrollBar()
        pos = bar.value()
        self.view.setHtml(style + body + "</body>")
        self.title.setText(title)
        self.title_changed.emit(title)
        if scroll and anchor:
            self.view.scrollToAnchor(anchor)
            bar.setValue(max(0, bar.value() - self.view.viewport().height() // 4))
        else:
            bar.setValue(pos)

    def _grid_html(self, bible) -> str:
        b, c, _ = split_key(self.selected[0]) if self.selected else (43, 1, 1)
        cells = []
        if self.mode == MODE_BOOKS:
            for n, name in books.NAMES.items():
                cells.append(f"<a href='book:{n}'>{'<b>' + name + '</b>' if n == b else name}</a>")
            per = 4
        elif self.mode == MODE_CHAPTERS:
            for n in range(1, bible.last_chapter(b) + 1):
                cells.append(f"<a href='chap:{b}:{n}'>{'<b>%d</b>' % n if n == c else n}</a>")
            per = 10
        else:
            for n in range(1, bible.last_verse(b, c) + 1):
                cells.append(f"<a href='verse:{b}:{c}:{n}'>{n}</a>")
            per = 10
        rows = ["<tr>" + "".join(f"<td style='padding:6px'>{x}</td>" for x in cells[i : i + per]) + "</tr>" for i in range(0, len(cells), per)]
        head = f"<p><b>{books.NAMES[b]}</b>" + (f" {c}" if self.mode == MODE_VERSES else "") + "</p>"
        return head + "<table>" + "".join(rows) + "</table>"

    # ------------------------------------------------------------ actions
    def _anchor(self, url: QUrl) -> None:
        cmd, _, arg = url.toString().partition(":")
        if cmd == "sel":
            self.select_key.emit(int(arg))
        elif cmd == "show":
            self.show_key.emit(int(arg))
        elif cmd == "add":
            self.add_key.emit(int(arg))
        elif cmd in ("freeze", "unfreeze"):
            self.freeze.emit()
        elif cmd == "hide":
            self.hide.emit()
        elif cmd == "book":
            self.mode = MODE_CHAPTERS
            self.navigate.emit(Reference(int(arg), 1, 1, 1, 1))
            self.render()
        elif cmd == "chap":
            b, c = map(int, arg.split(":"))
            self.mode = MODE_VERSES
            self.navigate.emit(Reference(b, c, 1, c, 1))
            self.render()
        elif cmd == "verse":
            b, c, v = map(int, arg.split(":"))
            self.mode = MODE_CHAPTER
            self.navigate.emit(Reference(b, c, v, c, v))

    def _key_step(self, delta: int) -> None:
        bible = self.bible()
        if self.selected is None:
            return
        if self.mode == MODE_SEARCH and self.results:
            try:
                i = self.results.index(self.selected[0]) + delta
            except ValueError:
                i = 0
            if 0 <= i < len(self.results):
                self.select_key.emit(self.results[i])
            return
        import bisect

        keys = bible.keys
        i = bisect.bisect_left(keys, self.selected[0]) if delta < 0 else bisect.bisect_right(keys, self.selected[1])
        i = i - 1 if delta < 0 else i
        if 0 <= i < len(keys):
            self.select_key.emit(keys[i])


# ---------------------------------------------------------------- Control


class ControlPanel(QWidget):
    preview_toggled = Signal(bool)
    show_freeze = Signal()
    hide = Signal()
    step = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(4, 4, 4, 4)
        self.preview = _button("Preview", "Show the selected passage in the Monitor without putting it on screen (F7)", self.preview_toggled.emit, checkable=True)
        self.up = _button("▲", "Previous verse (PgUp)", lambda: self.step.emit(-1))
        self.show_btn = _button("Show", "Put the selected passage on screen / freeze it (F10)", self.show_freeze.emit, big=True)
        self.hide_btn = _button("Hide", "Clear the screen (Esc)", self.hide.emit, big=True)
        self.down = _button("▼", "Next verse (PgDn)", lambda: self.step.emit(1), big=True)
        for b in (self.preview, self.up, self.show_btn, self.hide_btn, self.down):
            b.setFocusPolicy(Qt.NoFocus)
        grid.addWidget(self.preview, 0, 0, 1, 2)
        grid.addWidget(self.up, 0, 2)
        grid.addWidget(self.show_btn, 1, 0)
        grid.addWidget(self.hide_btn, 1, 1)
        grid.addWidget(self.down, 1, 2)
        self.status = QLabel("Hidden")
        self.status.setStyleSheet("color: gray")
        grid.addWidget(self.status, 2, 0, 1, 3)

    def set_state(self, live: bool, frozen: bool, can_show: bool) -> None:
        if frozen:
            self.show_btn.setText("Unfreeze")
            self.status.setText("Frozen: the screen stays as it is")
        elif live:
            self.show_btn.setText("Freeze")
            self.status.setText("Live")
        else:
            self.show_btn.setText("Show")
            self.status.setText("Hidden")
        self.show_btn.setEnabled(can_show or live)


# ---------------------------------------------------------------- Monitor


class MonitorPanel(QWidget):
    display_chosen = Signal(int)
    save_requested = Signal()

    STATE_COLORS = {"off": "#9ca3af", "hidden": "#6b7280", "live": "#dc2626", "frozen": "#d97706"}

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.monitor = MonitorWidget()
        self.monitor.setToolTip("What a display shows, or the preview of the selected passage")
        holder = QHBoxLayout()
        holder.addWidget(self.monitor, 1)
        lay.addLayout(holder, 1)
        bottom = QHBoxLayout()
        self.display_buttons: list[QToolButton] = []
        for i in range(4):
            b = QToolButton()
            b.setText(str(i + 1))
            b.setCheckable(True)
            b.setAutoExclusive(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _c=False, n=i: self.display_chosen.emit(n))
            self.display_buttons.append(b)
            bottom.addWidget(b)
        self.display_buttons[0].setChecked(True)
        self.state = QLabel("Hidden")
        self.state.setStyleSheet("font-weight: bold")
        bottom.addWidget(self.state)
        bottom.addStretch(1)
        save = _button("Save as…", "Save the slide as a picture", self.save_requested.emit)
        save.setFocusPolicy(Qt.NoFocus)
        bottom.addWidget(save)
        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setRange(30, 100)
        self.zoom.setValue(100)
        self.zoom.setMaximumWidth(100)
        self.zoom.setToolTip("Monitor size")
        self.zoom.valueChanged.connect(self._zoom)
        bottom.addWidget(self.zoom)
        lay.addLayout(bottom)

    def _zoom(self, value: int) -> None:
        self.monitor.setMaximumWidth(16777215 if value >= 100 else max(200, int(self.width() * value / 100)))

    def set_states(self, states: list[str], tips: list[str]) -> None:
        for b, state, tip in zip(self.display_buttons, states, tips):
            color = self.STATE_COLORS.get(state, "#9ca3af")
            b.setStyleSheet(f"QToolButton {{ background:{color}; color:white; font-weight:bold; border-radius:3px; padding:1px 6px }}"
                            "QToolButton:checked { border: 2px solid black }")
            b.setToolTip(tip)


# ---------------------------------------------------------------- Program


class ProgramPanel(QWidget):
    """The service plan: prepared references, with back/forward on screen."""

    activated_ref = Signal(object, bool)
    go = Signal(int)  # back (-1) / forward (+1)
    add = Signal()
    new = Signal()
    load = Signal()
    save = Signal()

    def __init__(self, reflist: RefList, parent=None):
        super().__init__(parent)
        self.reflist = reflist
        self.label = short_label
        grid = QGridLayout(self)
        grid.setContentsMargins(4, 4, 4, 4)
        self.view = RefListView()
        self.view.activated_ref.connect(self._activated)
        grid.addWidget(self.view, 0, 0, 5, 2)
        side = [
            ("▲", "Previous program item on screen (−)", lambda: self.go.emit(-1)),
            ("⤴", "Move up", lambda: self.move(-1)),
            ("✕", "Remove", self.remove),
            ("⤵", "Move down", lambda: self.move(1)),
            ("▼", "Next program item on screen (+)", lambda: self.go.emit(1)),
        ]
        for i, (text, tip, slot) in enumerate(side):
            b = _button(text, tip, slot)
            b.setFixedWidth(30)
            b.setFocusPolicy(Qt.NoFocus)
            grid.addWidget(b, i, 2)
        for i, (text, tip, sig) in enumerate((
            ("Add", "Add the selected passage (F2)", self.add),
            ("New", "Empty the program", self.new),
            ("Load", "Open a program (F3); BibleShow .prg files too", self.load),
            ("Save as…", "Save the program (F4)", self.save),
        )):
            b = _button(text, tip, sig.emit)
            grid.addWidget(b, 5 + i // 2, i % 2)

    def _activated(self, ref, live) -> None:
        self.reflist.index = self.view.currentRow()
        self.refresh()
        self.activated_ref.emit(ref, live)

    def refresh(self) -> None:
        self.view.fill(self.reflist.items, self.label, self.reflist.index)

    def selected_row(self) -> int:
        return self.view.currentRow()

    def select(self, row: int) -> None:
        self.view.setCurrentRow(row)

    def move(self, delta: int) -> None:
        row = self.reflist.move(self.selected_row(), delta)
        self.refresh()
        self.select(row)

    def remove(self) -> None:
        self.reflist.remove(self.selected_row())
        self.refresh()


# ---------------------------------------------------------------- Search


SEARCH_RANGES: list[tuple[str, tuple[int, int] | None]] = [
    ("Bible", (1, 66)),
    ("Old Testament", (1, 39)),
    ("New Testament", (40, 66)),
    ("Law (Genesis–Deuteronomy)", (1, 5)),
    ("History (Joshua–Esther)", (6, 17)),
    ("Poetry (Job–Song of Solomon)", (18, 22)),
    ("Major Prophets", (23, 27)),
    ("Minor Prophets", (28, 39)),
    ("Gospels", (40, 43)),
    ("Gospels and Acts", (40, 44)),
    ("Paul's letters", (45, 57)),
    ("Other letters", (58, 65)),
    ("Revelation", (66, 66)),
    ("Current book", None),
]


class SearchPanel(QWidget):
    """Exact word search in the main version. Results open in the Browser."""

    search = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addWidget(QLabel("Text"))
        self.query = QLineEdit()
        self.query.setPlaceholderText("words to find (F6)")
        self.query.setToolTip("Wildcards: ? one letter · * any words (Paul * Barnabas) · <Mara starts with · rim> ends with")
        self.query.returnPressed.connect(self.search.emit)
        lay.addWidget(self.query)
        form = QFormLayout()
        self.range = QComboBox()
        for label, span in SEARCH_RANGES:
            self.range.addItem(label, span)
        form.addRow("Range:", self.range)
        lay.addLayout(form)
        self.accents = QCheckBox("Accent sensitive")
        self.whole = QCheckBox("Find whole words only")
        self.wildcards = QCheckBox("Use wildcards")
        self.wildcards.setChecked(True)
        for c in (self.accents, self.whole, self.wildcards):
            lay.addWidget(c)
        lay.addWidget(_button("Search", "Search (Enter)", self.search.emit))
        self.found = QLabel("")
        self.found.setStyleSheet("color: gray")
        lay.addWidget(self.found)
        lay.addStretch(1)


# ---------------------------------------------------------------- History


class HistoryPanel(QWidget):
    activated_ref = Signal(object, bool)
    to_program = Signal(object)
    to_favorites = Signal(object)
    cleared = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.view = RefListView()
        self.view.activated_ref.connect(self.activated_ref)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.view, 1)
        self.status = QLabel("")
        self.status.setStyleSheet("color: gray")
        lay.addWidget(self.status)

    def _menu(self, pos) -> None:
        ref = self.view.current_ref()
        menu = QMenu(self)
        if ref is not None:
            menu.addAction("Show", lambda: self.activated_ref.emit(ref, True))
            menu.addAction("Add to program", lambda: self.to_program.emit(ref))
            menu.addAction("Add to favorites", lambda: self.to_favorites.emit(ref))
            menu.addSeparator()
        menu.addAction("Clear history", self.cleared.emit)
        menu.exec(self.view.mapToGlobal(pos))

    def fill(self, refs: list[Reference], label) -> None:
        self.view.fill(list(reversed(refs)), label, keep_row=False)
        if refs:
            self.view.setCurrentRow(0)


# ---------------------------------------------------------------- AutoPlay


DB_NONE, DB_TOPICS, DB_FAVORITES, DB_BOOKS = "", "topics", "favorites", "books"


class AutoPlayPanel(QWidget):
    """Verse list, database (topics, favorites, whole books), controls,
    timing / transition / aspect / progress-line settings and playlists."""

    add_passage = Signal(int)  # last verse of the passage starting at the selected verse
    add_favorite = Signal()
    new = Signal()
    load = Signal()
    save = Signal()
    database = Signal(str, str)  # (database, topic)
    preview_toggled = Signal(bool)
    play = Signal()
    hide = Signal()
    skip = Signal(int)
    playlist_open = Signal()
    playlist_save = Signal()
    config_changed = Signal()
    activated_ref = Signal(object, bool)

    def __init__(self, reflist: RefList, config: AutoPlayConfig, theme_names: list[str], parent=None):
        super().__init__(parent)
        self.reflist = reflist
        self.label = short_label
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)

        # ---- VerseList
        vl = QGroupBox("VerseList")
        g = QGridLayout(vl)
        self.start_label = QLabel("")
        self.end = QComboBox()
        self.end.setToolTip("Last verse of the passage to add")
        self.version_label = QLabel("")
        plus = _button("+", "Add the passage to the verse list", lambda: self.add_passage.emit(self.end.currentData() or 0))
        plus.setFixedWidth(30)
        head = QHBoxLayout()
        head.addWidget(self.start_label)
        head.addWidget(QLabel("–"))
        head.addWidget(self.end)
        head.addWidget(self.version_label)
        head.addStretch(1)
        head.addWidget(plus)
        g.addLayout(head, 0, 0, 1, 3)
        self.view = RefListView()
        self.view.activated_ref.connect(self.activated_ref)
        g.addWidget(self.view, 1, 0, 3, 2)
        for i, (text, tip, slot) in enumerate((
            ("⤴", "Move up", lambda: self._move(-1)),
            ("✕", "Remove", self._remove),
            ("⤵", "Move down", lambda: self._move(1)),
        )):
            b = _button(text, tip, slot)
            b.setFixedWidth(30)
            g.addWidget(b, 1 + i, 2)
        row = QHBoxLayout()
        for text, tip, sig in (("New", "Empty the verse list", self.new), ("Load", "Open a verse list (.vls too)", self.load), ("Save as…", "Save the verse list", self.save)):
            row.addWidget(_button(text, tip, sig.emit))
        g.addLayout(row, 4, 0, 1, 3)
        form = QFormLayout()
        self.db = combo(["(none)", "Topical Bible", "Favorites", "All Books"], data=[DB_NONE, DB_TOPICS, DB_FAVORITES, DB_BOOKS])
        self.db.currentIndexChanged.connect(self._db_changed)
        form.addRow("Database:", self.db)
        topic_row = QHBoxLayout()
        self.topic = QComboBox()
        self.topic.activated.connect(lambda _i: self.database.emit(self.db.currentData(), self.topic.currentText()))
        clear = QToolButton()
        clear.setText("⌫")
        clear.setToolTip("Clear the topic")
        clear.clicked.connect(lambda: self.topic.setCurrentIndex(-1))
        fav = QToolButton()
        fav.setText("★")
        fav.setToolTip("Add the selected passage to Favorites")
        fav.clicked.connect(self.add_favorite)
        topic_row.addWidget(self.topic, 1)
        topic_row.addWidget(clear)
        topic_row.addWidget(fav)
        form.addRow("Topic:", topic_row)
        g.addLayout(form, 5, 0, 1, 3)
        outer.addWidget(vl, 3)

        # ---- Control
        ctl = QGroupBox("Control")
        cg = QGridLayout(ctl)
        self.preview = _button("Preview", "Play in the Monitor only, to check the look and timing", self.preview_toggled.emit, checkable=True)
        self.play_btn = _button("Play", "Start / pause auto-play", self.play.emit)
        self.hide_btn = _button("Hide", "Stop auto-play and clear the screen", self.hide.emit)
        cg.addWidget(self.preview, 0, 0)
        cg.addWidget(_button("▲", "Previous verse", lambda: self.skip.emit(-1)), 0, 1)
        cg.addWidget(self.play_btn, 1, 0)
        cg.addWidget(self.hide_btn, 1, 1)
        cg.addWidget(_button("▼", "Next verse", lambda: self.skip.emit(1)), 1, 2)
        self.status = QLabel("Stopped")
        self.status.setStyleSheet("color: gray")
        self.status.setWordWrap(True)
        cg.addWidget(self.status, 2, 0, 1, 3)
        outer.addWidget(ctl)

        # ---- Configure
        conf = QWidget()
        cl = QVBoxLayout(conf)
        cl.setContentsMargins(0, 0, 0, 0)
        timing = QGroupBox("Timing")
        tf = QFormLayout(timing)
        self.duration = QDoubleSpinBox(minimum=1, maximum=120, singleStep=0.5, suffix=" s")
        self.duration.setToolTip("Average time a short verse stays on screen")
        self.per_word = QDoubleSpinBox(minimum=0, maximum=3, singleStep=0.05, suffix=" s/word")
        self.per_word.setToolTip("Extra time for each word, so long verses stay up longer")
        self.loop = QCheckBox("Loop continuously")
        self.shuffle = QCheckBox("Shuffle verselist")
        tf.addRow("Duration:", self.duration)
        tf.addRow("Reading time:", self.per_word)
        tf.addRow(self.loop)
        tf.addRow(self.shuffle)
        cl.addWidget(timing)
        trans = QGroupBox("Transition")
        trf = QFormLayout(trans)
        self.trans_ms = QSpinBox(minimum=0, maximum=5000, singleStep=100, suffix=" ms")
        self.effect = combo([t if t != "Random" else "RANDOM" for t in TRANSITIONS], data=TRANSITIONS)
        trf.addRow("Duration:", self.trans_ms)
        trf.addRow("Effect:", self.effect)
        cl.addWidget(trans)
        aspect = QGroupBox("Aspect")
        af = QFormLayout(aspect)
        self.theme = QComboBox()
        af.addRow("Theme:", self.theme)
        cl.addWidget(aspect)
        prog = QGroupBox("Progress lines")
        pf = QFormLayout(prog)
        self.progress = QCheckBox("Show a line counting down each slide")
        self.progress_color = ColorButton("#ccffffff")
        self.progress_thick = QSpinBox(minimum=1, maximum=40, suffix=" px")
        self.progress_pos = combo(["Bottom", "Top"], data=["bottom", "top"])
        pf.addRow(self.progress)
        pf.addRow("Colour:", self.progress_color)
        pf.addRow("Thickness:", self.progress_thick)
        pf.addRow("Position:", self.progress_pos)
        cl.addWidget(prog)
        pl = QGroupBox("PlayList")
        plg = QGridLayout(pl)
        plg.addWidget(_button("Open", "Open a playlist (verses and settings)", self.playlist_open.emit), 0, 0)
        plg.addWidget(_button("Save as…", "Save the verses and these settings as a playlist", self.playlist_save.emit), 0, 1)
        self.autostart = QCheckBox("Play this playlist when Smart Bible starts")
        plg.addWidget(self.autostart, 1, 0, 1, 2)
        cl.addWidget(pl)
        cl.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(conf)
        scroll.setWidgetResizable(True)
        box = QGroupBox("Configure")
        QVBoxLayout(box).addWidget(scroll)
        outer.addWidget(box, 4)

        self.set_theme_names(theme_names)
        self.load_config(config)
        for w in (self.duration, self.per_word, self.trans_ms):
            w.valueChanged.connect(lambda *_: self.config_changed.emit())
        for w in (self.loop, self.shuffle, self.progress, self.autostart):
            w.toggled.connect(lambda *_: self.config_changed.emit())
        for w in (self.effect, self.theme, self.progress_pos):
            w.currentIndexChanged.connect(lambda *_: self.config_changed.emit())
        self.progress_thick.valueChanged.connect(lambda *_: self.config_changed.emit())
        self.progress_color.changed.connect(lambda *_: self.config_changed.emit())

    # ------------------------------------------------------------ config
    def set_theme_names(self, names: list[str]) -> None:
        current = self.theme.currentData()
        self.theme.blockSignals(True)
        self.theme.clear()
        self.theme.addItem("(current theme)", "")
        self.theme.addItem("RANDOM", "RANDOM")
        for n in names:
            self.theme.addItem(n, n)
        self.theme.setCurrentIndex(max(0, self.theme.findData(current)))
        self.theme.blockSignals(False)

    def load_config(self, c: AutoPlayConfig) -> None:
        widgets = (self.duration, self.per_word, self.loop, self.shuffle, self.trans_ms, self.effect, self.theme,
                   self.progress, self.progress_thick, self.progress_pos, self.autostart)
        for w in widgets:
            w.blockSignals(True)
        self.duration.setValue(c.duration)
        self.per_word.setValue(c.per_word)
        self.loop.setChecked(c.loop)
        self.shuffle.setChecked(c.shuffle)
        self.trans_ms.setValue(c.transition_ms)
        self.effect.setCurrentIndex(max(0, self.effect.findData(c.transition)))
        self.theme.setCurrentIndex(max(0, self.theme.findData(c.theme)))
        self.progress.setChecked(c.progress)
        self.progress_color.set_color(c.progress_color)
        self.progress_thick.setValue(c.progress_thickness)
        self.progress_pos.setCurrentIndex(max(0, self.progress_pos.findData(c.progress_position)))
        self.autostart.setChecked(bool(c.start_playlist))
        for w in widgets:
            w.blockSignals(False)

    def store_config(self, c: AutoPlayConfig) -> None:
        c.duration = self.duration.value()
        c.per_word = self.per_word.value()
        c.loop = self.loop.isChecked()
        c.shuffle = self.shuffle.isChecked()
        c.transition_ms = self.trans_ms.value()
        c.transition = self.effect.currentData()
        c.theme = self.theme.currentData() or ""
        c.progress = self.progress.isChecked()
        c.progress_color = self.progress_color.color()
        c.progress_thickness = self.progress_thick.value()
        c.progress_position = self.progress_pos.currentData()

    # ------------------------------------------------------------ verse list
    def set_current(self, ref: Reference | None, last_verse: int, version: str) -> None:
        self.end.clear()
        if ref is None:
            self.start_label.setText("")
            return
        self.start_label.setText(short_label(Reference(ref.book, ref.chapter, ref.verse or 1, ref.chapter, ref.verse or 1)))
        first = ref.verse or 1
        for v in range(first, max(first, last_verse) + 1):
            self.end.addItem(str(v), v)
        self.end.setCurrentIndex(max(0, self.end.findData(ref.end_verse or first)))
        self.version_label.setText(f"({version})")

    def refresh(self, marker: int = -1) -> None:
        self.view.fill(self.reflist.items, self.label, marker)

    def _move(self, delta: int) -> None:
        row = self.reflist.move(self.view.currentRow(), delta)
        self.refresh()
        self.view.setCurrentRow(row)

    def _remove(self) -> None:
        self.reflist.remove(self.view.currentRow())
        self.refresh()

    def _db_changed(self, _i: int) -> None:
        self.topic.clear()
        self.database.emit(self.db.currentData(), "")

    def set_topics(self, topics: list[str]) -> None:
        self.topic.blockSignals(True)
        self.topic.clear()
        self.topic.addItems(topics)
        self.topic.setCurrentIndex(-1)
        self.topic.blockSignals(False)


# ---------------------------------------------------------------- Smart search


class SmartSearchPanel(QWidget):
    """Smart Bible's search by meaning, famous phrases and fuzzy quotes."""

    text_changed = Signal(str)
    key_pressed = Signal(object)  # QKeyEvent from the query box
    row_changed = Signal(int)
    activated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.query = QLineEdit()
        self.query.setPlaceholderText("A reference, a quote, or what the preacher is talking about… (Ctrl+F)")
        self.query.setClearButtonEnabled(True)
        self.query.textEdited.connect(self.text_changed)
        self.query.installEventFilter(self)
        lay.addWidget(self.query)
        split = QSplitter(Qt.Vertical)
        self.results = QListWidget()
        self.results.setItemDelegate(ResultDelegate(self.results))
        self.results.setWordWrap(True)
        self.results.currentRowChanged.connect(self.row_changed)
        self.results.itemDoubleClicked.connect(lambda _i: self.activated.emit())
        split.addWidget(self.results)
        self.preview = QTextBrowser()
        self.preview.setOpenLinks(False)
        split.addWidget(self.preview)
        split.setSizes([300, 160])
        lay.addWidget(split, 1)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.query and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Down, Qt.Key_Up, Qt.Key_PageDown, Qt.Key_PageUp, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
                self.key_pressed.emit(event)
                return True
        return super().eventFilter(obj, event)

    def add_result(self, html_text: str) -> None:
        item = QListWidgetItem()
        item.setData(HTML_ROLE, html_text)
        self.results.addItem(item)
