"""Panels for the presenter side of the main window: word search, browse,
program/history/auto-play lists, and the theme editor."""

from __future__ import annotations

import html

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from . import books
from .bible import Library, split_key
from .lists import RefList, key_ref
from .presenter import Presenter
from .reference import Reference
from .themes import BG_COLOR, BG_GRADIENT, BG_PICTURE, BG_TRANSPARENT, REF_BOTTOM, REF_HIDDEN, REF_TOP, Box, Theme
from .wordsearch import NEW_TESTAMENT, OLD_TESTAMENT, WordSearch, WordSearchOptions

REF_ROLE = Qt.UserRole + 2


def _book_combo() -> QComboBox:
    c = QComboBox()
    for n, name in books.NAMES.items():
        c.addItem(name, n)
    return c


class _EnterList(QListWidget):
    """List that emits ``activated_ref`` on Enter/double-click and ``preview_ref`` on Shift+Enter."""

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


# ---------------------------------------------------------------- word search


class WordSearchPanel(QWidget):
    activated_ref = Signal(object, bool)
    selection_changed = Signal()

    def __init__(self, library: Library, parent=None):
        super().__init__(parent)
        self.library = library
        self._searchers: dict[str, WordSearch] = {}
        self.version = library.any().id
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Exact words, e.g.  Paul * Barnabas   m?thus?la   <Mara   rim>")
        self.query.returnPressed.connect(self.run)
        self.query.installEventFilter(self)
        row.addWidget(self.query, 1)
        go = QPushButton("Search")
        go.clicked.connect(self.run)
        row.addWidget(go)
        layout.addLayout(row)

        opts = QHBoxLayout()
        self.scope = QComboBox()
        self.scope.addItem("Whole Bible", (1, 66))
        self.scope.addItem("Old Testament", OLD_TESTAMENT)
        self.scope.addItem("New Testament", NEW_TESTAMENT)
        self.scope.addItem("From book … to book", None)
        self.scope.currentIndexChanged.connect(self._scope_changed)
        opts.addWidget(self.scope)
        self.book_from, self.book_to = _book_combo(), _book_combo()
        self.book_to.setCurrentIndex(65)
        for c in (self.book_from, self.book_to):
            c.setVisible(False)
            opts.addWidget(c)
        self.whole = QCheckBox("Whole words")
        self.case = QCheckBox("Match case")
        self.accents = QCheckBox("Ignore accents")
        self.accents.setChecked(True)
        for c in (self.whole, self.case, self.accents):
            opts.addWidget(c)
        opts.addStretch(1)
        layout.addLayout(opts)

        self.count = QLabel("Wildcards: ? one letter · * any words · <abc starts with · abc> ends with")
        self.count.setStyleSheet("color: gray")
        layout.addWidget(self.count)
        self.results = _EnterList()
        self.results.setWordWrap(True)
        self.results.activated_ref.connect(self.activated_ref)
        self.results.currentRowChanged.connect(lambda _r: self.selection_changed.emit())
        layout.addWidget(self.results, 1)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.query and event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Down, Qt.Key_Up):
            if self.results.count():
                self.results.setFocus()
                row = self.results.currentRow() + (1 if event.key() == Qt.Key_Down else -1)
                self.results.setCurrentRow(min(max(0, row), self.results.count() - 1))
            return True
        return super().eventFilter(obj, event)

    def _scope_changed(self) -> None:
        custom = self.scope.currentData() is None
        self.book_from.setVisible(custom)
        self.book_to.setVisible(custom)

    def set_version(self, version: str) -> None:
        self.version = version
        if self.query.text().strip():
            self.run()

    def options(self) -> WordSearchOptions:
        span = self.scope.currentData() or (self.book_from.currentData(), self.book_to.currentData())
        return WordSearchOptions(
            whole_words=self.whole.isChecked(),
            match_case=self.case.isChecked(),
            ignore_accents=self.accents.isChecked(),
            book_from=span[0],
            book_to=span[1],
        )

    def run(self) -> None:
        bible = self.library.get(self.version) or self.library.any()
        ws = self._searchers.setdefault(bible.id, WordSearch(bible))
        query, opts = self.query.text(), self.options()
        hits, total = ws.search(query, opts, limit=1000)
        self.results.clear()
        for key in hits:
            ref = key_ref(key)
            text = bible.texts[key]
            item = QListWidgetItem()
            item.setData(REF_ROLE, ref)
            # Shown by the rich-text delegate the main window installs.
            item.setData(Qt.UserRole + 1, _bold(ref.display(), text, ws.highlight_spans(query, key, opts)))
            self.results.addItem(item)
        shown = f" (showing first {len(hits)})" if total > len(hits) else ""
        self.count.setText(f"{total} verse{'s' if total != 1 else ''} in {bible.id}{shown}" if query.strip() else "")
        if hits:
            self.results.setCurrentRow(0)

    def current_ref(self) -> Reference | None:
        return self.results.current_ref()


def _bold(ref: str, text: str, spans) -> str:
    out, last = [], 0
    for a, b in spans:
        out.append(html.escape(text[last:a]))
        out.append(f"<b><u>{html.escape(text[a:b])}</u></b>")
        last = b
    out.append(html.escape(text[last:]))
    return f"<b>{html.escape(ref)}</b><br>{''.join(out)}"


# ---------------------------------------------------------------- browse


class BrowsePanel(QWidget):
    """Pick book → chapter → verse, and read the whole chapter."""

    activated_ref = Signal(object, bool)
    selection_changed = Signal()

    def __init__(self, library: Library, parent=None):
        super().__init__(parent)
        self.library = library
        self.version = library.any().id
        split = QSplitter(Qt.Horizontal)
        self.books = QListWidget()
        for n, name in books.NAMES.items():
            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, n)
            self.books.addItem(item)
        self.books.currentRowChanged.connect(self._fill_chapters)
        self.chapters = QListWidget()
        self.chapters.setViewMode(QListWidget.IconMode)
        self.chapters.setFlow(QListWidget.LeftToRight)
        self.chapters.setWrapping(True)
        self.chapters.setResizeMode(QListWidget.Adjust)
        self.chapters.setGridSize(self.chapters.fontMetrics().boundingRect("1500").size() * 1.9)
        self.chapters.currentRowChanged.connect(self._fill_verses)
        self.verses = _EnterList()
        self.verses.setWordWrap(True)
        self.verses.activated_ref.connect(self.activated_ref)
        self.verses.currentRowChanged.connect(lambda _r: self.selection_changed.emit())
        split.addWidget(self.books)
        split.addWidget(self.chapters)
        split.addWidget(self.verses)
        split.setSizes([150, 140, 520])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(split)
        self.books.setCurrentRow(42)  # John

    def set_version(self, version: str) -> None:
        self.version = version
        self._fill_verses(self.chapters.currentRow(), keep=self.verses.currentRow())

    def _bible(self):
        return self.library.get(self.version) or self.library.any()

    def _fill_chapters(self, row: int) -> None:
        if row < 0:
            return
        book = self.books.item(row).data(Qt.UserRole)
        self.chapters.blockSignals(True)
        self.chapters.clear()
        for c in range(1, self._bible().last_chapter(book) + 1):
            item = QListWidgetItem(str(c))
            item.setTextAlignment(Qt.AlignCenter)
            self.chapters.addItem(item)
        self.chapters.blockSignals(False)
        self.chapters.setCurrentRow(0)

    def _fill_verses(self, row: int, keep: int = 0) -> None:
        if row < 0 or self.books.currentItem() is None:
            return
        book = self.books.currentItem().data(Qt.UserRole)
        chapter = row + 1
        bible = self._bible()
        self.verses.blockSignals(True)
        self.verses.clear()
        for v in range(1, bible.last_verse(book, chapter) + 1):
            text = bible.text(book, chapter, v)
            if not text:
                continue
            item = QListWidgetItem(f"{v}  {text}")
            item.setData(REF_ROLE, Reference(book, chapter, v, chapter, v))
            self.verses.addItem(item)
        self.verses.blockSignals(False)
        self.verses.setCurrentRow(min(max(0, keep), self.verses.count() - 1))
        self.selection_changed.emit()

    def go_to(self, ref: Reference) -> None:
        self.books.setCurrentRow(ref.book - 1)
        self.chapters.setCurrentRow(ref.chapter - 1)
        self.verses.setCurrentRow(max(0, (ref.verse or 1) - 1))
        for i in range(self.verses.count()):
            if self.verses.item(i).data(REF_ROLE).verse == (ref.verse or 1):
                self.verses.setCurrentRow(i)
                break

    def current_ref(self) -> Reference | None:
        return self.verses.current_ref()


# ---------------------------------------------------------------- lists


class RefListPanel(QWidget):
    """A list of references with buttons; used for Program, History and AutoPlay."""

    activated_ref = Signal(object, bool)

    def __init__(self, reflist: RefList, buttons: list[tuple[str, str, object]], parent=None):
        super().__init__(parent)
        self.reflist = reflist
        self.text_for = lambda ref: ref.display()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.view = _EnterList()
        self.view.activated_ref.connect(self._activated)
        layout.addWidget(self.view, 1)
        grid = QGridLayout()
        for i, (label, tip, slot) in enumerate(buttons):
            b = QPushButton(label)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            grid.addWidget(b, i // 5, i % 5)
        layout.addLayout(grid)

    def _activated(self, ref, live) -> None:
        self.reflist.index = self.view.currentRow()
        self.refresh()
        self.activated_ref.emit(ref, live)

    def refresh(self) -> None:
        row = self.view.currentRow()
        self.view.clear()
        for i, ref in enumerate(self.reflist.items):
            item = QListWidgetItem(("▶ " if i == self.reflist.index else "    ") + self.text_for(ref))
            item.setData(REF_ROLE, ref)
            self.view.addItem(item)
        if self.reflist.items:
            self.view.setCurrentRow(min(max(row, 0), len(self.reflist.items) - 1))

    def selected_row(self) -> int:
        return self.view.currentRow()

    def select(self, row: int) -> None:
        self.view.setCurrentRow(row)


# ---------------------------------------------------------------- theme editor


class ColorButton(QPushButton):
    def __init__(self, color: str, alpha: bool = False):
        super().__init__()
        self.alpha = alpha
        self.set_color(color)
        self.clicked.connect(self._pick)

    def set_color(self, color: str) -> None:
        self.color = color
        c = QColor(color)
        self.setText(color.upper())
        fg = "#000" if c.lightness() > 140 else "#fff"
        self.setStyleSheet(f"background:{c.name()}; color:{fg}")

    def _pick(self) -> None:
        opts = QColorDialog.ShowAlphaChannel if self.alpha else QColorDialog.ColorDialogOption(0)
        c = QColorDialog.getColor(QColor(self.color), self, "Colour", opts)
        if c.isValid():
            self.set_color(c.name(QColor.HexArgb if self.alpha else QColor.HexRgb))


class BoxEdit(QWidget):
    def __init__(self, box: Box):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.spins = []
        for label, value in (("left", box.left), ("top", box.top), ("width", box.width), ("height", box.height)):
            s = QDoubleSpinBox()
            s.setRange(0, 100)
            s.setDecimals(1)
            s.setSuffix("%")
            s.setValue(value)
            s.setToolTip(label)
            row.addWidget(QLabel(label[0].upper()))
            row.addWidget(s)
            self.spins.append(s)

    def value(self) -> Box:
        return Box(*(s.value() for s in self.spins))


class ThemeDialog(QDialog):
    """Edit a theme with a live preview."""

    def __init__(self, theme: Theme, sample_slide, parent=None):
        super().__init__(parent)
        from .display import MonitorWidget

        self.setWindowTitle(f"Theme — {theme.name}")
        self.theme = theme
        outer = QHBoxLayout(self)
        form_host = QWidget()
        form = QFormLayout(form_host)
        t = theme

        self.name = QLineEdit(t.name)
        form.addRow("Name:", self.name)

        bg = QGroupBox("Background")
        bgf = QFormLayout(bg)
        self.background = QComboBox()
        for label, value in (("Solid colour", BG_COLOR), ("Gradient", BG_GRADIENT), ("Picture", BG_PICTURE), ("Transparent (for keying)", BG_TRANSPARENT)):
            self.background.addItem(label, value)
        self.background.setCurrentIndex(max(0, self.background.findData(t.background)))
        bgf.addRow("Type:", self.background)
        self.bg_color, self.bg_color2 = ColorButton(t.bg_color), ColorButton(t.bg_color2)
        bgf.addRow("Colour:", self.bg_color)
        bgf.addRow("Gradient end:", self.bg_color2)
        self.angle = QSpinBox()
        self.angle.setRange(0, 359)
        self.angle.setValue(t.gradient_angle)
        bgf.addRow("Gradient angle:", self.angle)
        pic_row = QHBoxLayout()
        self.picture = QLineEdit(t.bg_picture)
        browse = QPushButton("…")
        browse.clicked.connect(self._pick_picture)
        pic_row.addWidget(self.picture, 1)
        pic_row.addWidget(browse)
        bgf.addRow("Picture:", pic_row)
        self.dim = QSpinBox()
        self.dim.setRange(0, 90)
        self.dim.setSuffix(" %")
        self.dim.setValue(t.bg_dim)
        bgf.addRow("Darken picture:", self.dim)
        self.band = QCheckBox("Band behind the text (lower third)")
        self.band.setChecked(t.band)
        bgf.addRow(self.band)
        self.band_color = ColorButton(t.band_color, alpha=True)
        bgf.addRow("Band colour:", self.band_color)
        self.band_box = BoxEdit(t.band_box)
        bgf.addRow("Band area:", self.band_box)
        form.addRow(bg)

        lay = QGroupBox("Layout")
        layf = QFormLayout(lay)
        self.ref_pos = QComboBox()
        for label, value in (("Above the verse", REF_TOP), ("Below the verse", REF_BOTTOM), ("Hidden", REF_HIDDEN)):
            self.ref_pos.addItem(label, value)
        self.ref_pos.setCurrentIndex(max(0, self.ref_pos.findData(t.reference_position)))
        layf.addRow("Reference:", self.ref_pos)
        self.ref_box = BoxEdit(t.reference_box)
        layf.addRow("Reference area:", self.ref_box)
        self.verse_box = BoxEdit(t.verse_box)
        layf.addRow("Verse area:", self.verse_box)
        self.columns = QCheckBox("Parallel versions side by side")
        self.columns.setChecked(t.parallel_columns)
        layf.addRow(self.columns)
        form.addRow(lay)

        txt = QGroupBox("Text")
        txtf = QFormLayout(txt)
        self.font = QFontComboBox()
        self.font.setCurrentText(t.font_family)
        txtf.addRow("Font:", self.font)
        self.verse_color = ColorButton(t.verse_color)
        txtf.addRow("Verse colour:", self.verse_color)
        self.verse_size = QSpinBox()
        self.verse_size.setRange(12, 200)
        self.verse_size.setValue(t.verse_max_size)
        txtf.addRow("Largest verse size:", self.verse_size)
        style = QHBoxLayout()
        self.bold, self.italic = QCheckBox("Bold"), QCheckBox("Italic")
        self.bold.setChecked(t.verse_bold)
        self.italic.setChecked(t.verse_italic)
        style.addWidget(self.bold)
        style.addWidget(self.italic)
        txtf.addRow("Verse style:", style)
        self.align = QComboBox()
        for a in ("left", "center", "right", "justify"):
            self.align.addItem(a.capitalize(), a)
        self.align.setCurrentIndex(max(0, self.align.findData(t.verse_align)))
        txtf.addRow("Verse alignment:", self.align)
        self.valign = QComboBox()
        for a in ("top", "middle", "bottom"):
            self.valign.addItem(a.capitalize(), a)
        self.valign.setCurrentIndex(max(0, self.valign.findData(t.verse_valign)))
        txtf.addRow("Vertical:", self.valign)
        self.ref_color = ColorButton(t.ref_color)
        txtf.addRow("Reference colour:", self.ref_color)
        self.ref_size = QSpinBox()
        self.ref_size.setRange(10, 150)
        self.ref_size.setValue(t.ref_max_size)
        txtf.addRow("Reference size:", self.ref_size)
        self.ref_align = QComboBox()
        for a in ("left", "center", "right"):
            self.ref_align.addItem(a.capitalize(), a)
        self.ref_align.setCurrentIndex(max(0, self.ref_align.findData(t.ref_align)))
        txtf.addRow("Reference alignment:", self.ref_align)
        self.outline = QDoubleSpinBox()
        self.outline.setRange(0, 10)
        self.outline.setValue(t.outline)
        txtf.addRow("Outline:", self.outline)
        self.outline_color = ColorButton(t.outline_color)
        txtf.addRow("Outline colour:", self.outline_color)
        self.shadow = QDoubleSpinBox()
        self.shadow.setRange(0, 20)
        self.shadow.setValue(t.shadow)
        txtf.addRow("Shadow:", self.shadow)
        form.addRow(txt)

        from PySide6.QtWidgets import QScrollArea

        scroll = QScrollArea()
        scroll.setWidget(form_host)
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(460)
        outer.addWidget(scroll)

        right = QVBoxLayout()
        self.preview = MonitorWidget()
        self.preview.setMinimumSize(480, 270)
        self.sample = sample_slide
        right.addWidget(self.preview)
        right.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        right.addWidget(buttons)
        outer.addLayout(right, 1)

        for w in self.findChildren(QWidget):
            for sig in ("currentIndexChanged", "valueChanged", "toggled", "textChanged", "currentFontChanged", "clicked"):
                if hasattr(w, sig) and not isinstance(w, (QDialogButtonBox, QScrollArea)):
                    try:
                        getattr(w, sig).connect(self._update_preview)
                    except (TypeError, RuntimeError):
                        pass
        self.resize(1100, 720)
        self._update_preview()

    def _pick_picture(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Background picture", "", "Images (*.png *.jpg *.jpeg *.bmp *.webp)")
        if path:
            self.picture.setText(path)
            self.background.setCurrentIndex(self.background.findData(BG_PICTURE))

    def value(self) -> Theme:
        return Theme(
            name=self.name.text().strip() or "My theme",
            background=self.background.currentData(),
            bg_color=self.bg_color.color,
            bg_color2=self.bg_color2.color,
            gradient_angle=self.angle.value(),
            bg_picture=self.picture.text().strip(),
            bg_dim=self.dim.value(),
            band=self.band.isChecked(),
            band_color=self.band_color.color,
            band_radius=self.theme.band_radius,
            band_box=self.band_box.value(),
            reference_position=self.ref_pos.currentData(),
            reference_box=self.ref_box.value(),
            verse_box=self.verse_box.value(),
            parallel_columns=self.columns.isChecked(),
            font_family=self.font.currentFont().family(),
            verse_color=self.verse_color.color,
            verse_max_size=self.verse_size.value(),
            verse_min_size=self.theme.verse_min_size,
            verse_bold=self.bold.isChecked(),
            verse_italic=self.italic.isChecked(),
            verse_align=self.align.currentData(),
            verse_valign=self.valign.currentData(),
            line_spacing=self.theme.line_spacing,
            ref_font_family=self.theme.ref_font_family,
            ref_color=self.ref_color.color,
            ref_max_size=self.ref_size.value(),
            ref_bold=self.theme.ref_bold,
            ref_italic=self.theme.ref_italic,
            ref_align=self.ref_align.currentData(),
            outline=self.outline.value(),
            outline_color=self.outline_color.color,
            shadow=self.shadow.value(),
            shadow_color=self.theme.shadow_color,
            verse_numbers=self.theme.verse_numbers,
        )

    def _update_preview(self, *_args) -> None:
        self.preview.set_content(self.sample, self.value(), animate=False)


def presenter_label(presenter: Presenter) -> str:
    """Short status: what's live and whether it is frozen."""
    if presenter.live is None:
        return "Hidden"
    state = "FROZEN" if presenter.frozen else "LIVE"
    return f"{state}: {presenter.live.ref.display()}"


__all__ = [
    "BrowsePanel",
    "RefListPanel",
    "ThemeDialog",
    "WordSearchPanel",
    "presenter_label",
    "split_key",
]
