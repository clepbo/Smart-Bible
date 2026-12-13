"""Small shared pieces of the interface: background tasks, the rich-text list
delegate, colour buttons, short reference labels, and the skins."""

from __future__ import annotations

import traceback

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, Signal
from PySide6.QtGui import QAbstractTextDocumentLayout, QColor, QPalette, QTextDocument
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from .. import books
from ..ai import AIUnavailable
from ..reference import Reference

REF_ROLE = Qt.UserRole + 2
HTML_ROLE = Qt.UserRole + 1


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


# ---------------------------------------------------------------- lists


class ResultDelegate(QStyledItemDelegate):
    """Draws list items from HTML (bold reference line plus verse text)."""

    def _doc(self, option, index) -> QTextDocument:
        doc = QTextDocument()
        doc.setDefaultFont(option.font)
        doc.setHtml(index.data(HTML_ROLE) or "")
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
        color = option.palette.color(QPalette.HighlightedText if option.state & QStyle.State_Selected else QPalette.Text)
        ctx.palette.setColor(QPalette.Text, color)
        painter.save()
        painter.translate(option.rect.left() + 6, option.rect.top() + 4)
        doc.documentLayout().draw(painter, ctx)
        painter.restore()

    def sizeHint(self, option, index) -> QSize:
        doc = self._doc(option, index)
        return QSize(int(doc.idealWidth()), int(doc.size().height()) + 8)


def book_abbr(book: int) -> str:
    """"Gen.", "1Cor." but "Mark", "John" (no dot when nothing is cut)."""
    abbr = books.ABBREVIATIONS[book]
    return abbr if abbr == books.NAMES[book] else abbr + "."


def short_label(ref: Reference, version: str = "") -> str:
    """BibleShow-style short label: "Mk. 16:15 (NIV)"."""
    text = ref.display().replace(books.NAMES[ref.book], book_abbr(ref.book), 1)
    return text + (f" ({version})" if version else "")


# ---------------------------------------------------------------- editors


class ColorButton(QPushButton):
    """A button showing a colour; click to pick another. Emits ``changed``."""

    changed = Signal(str)

    def __init__(self, color: str = "#ffffff", alpha: bool = True):
        super().__init__()
        self.alpha = alpha
        self.setFixedWidth(64)
        self.clicked.connect(self._pick)
        self.set_color(color)

    def color(self) -> str:
        return self._color

    def set_color(self, color: str) -> None:
        self._color = color or "#000000"
        c = QColor(self._color)
        self.setStyleSheet(f"background:{c.name()}; border:1px solid #777; min-height:18px")
        self.setToolTip(self._color)

    def _pick(self) -> None:
        opts = QColorDialog.ShowAlphaChannel if self.alpha else QColorDialog.ColorDialogOption(0)
        c = QColorDialog.getColor(QColor(self._color), self, "Colour", opts)
        if c.isValid():
            self.set_color(c.name(QColor.HexArgb if self.alpha and c.alpha() < 255 else QColor.HexRgb))
            self.changed.emit(self._color)


class LabeledSlider(QWidget):
    """Slider with its value shown alongside (for the -10…10 enhancement settings)."""

    valueChanged = Signal(float)

    def __init__(self, lo: float, hi: float, step: float = 1.0, suffix: str = ""):
        super().__init__()
        self.step = step
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(int(lo / step), int(hi / step))
        self.spin = QDoubleSpinBox()
        self.spin.setRange(lo, hi)
        self.spin.setSingleStep(step)
        self.spin.setDecimals(0 if step >= 1 else 1)
        self.spin.setSuffix(suffix)
        self.spin.setFixedWidth(72)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.spin)
        self.slider.valueChanged.connect(lambda v: self.spin.setValue(v * step))
        self.spin.valueChanged.connect(self._spin_changed)

    def _spin_changed(self, v: float) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(round(v / self.step))
        self.slider.blockSignals(False)
        self.valueChanged.emit(v)

    def value(self) -> float:
        return self.spin.value()

    def setValue(self, v: float) -> None:
        self.spin.setValue(float(v))


def combo(items, current=None, data=None) -> QComboBox:
    c = QComboBox()
    for i, text in enumerate(items):
        c.addItem(str(text), data[i] if data else text)
    if current is not None:
        idx = c.findData(current)
        c.setCurrentIndex(max(0, idx))
    return c


def hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("color: gray")
    return label


# ---------------------------------------------------------------- skins

# name -> (window, panel, title bar, accent, text). Original colour sets.
SKINS: dict[str, tuple[str, str, str, str, str]] = {
    "Blue & Silver": ("#cfd8e6", "#f4f6fa", "#4a6fa5", "#2f5f9e", "#1a1a1a"),
    "Slate": ("#c9ced6", "#eef0f3", "#4b5563", "#2563eb", "#111827"),
    "Forest": ("#cfdccf", "#f3f7f2", "#3f6b4a", "#2f7d4a", "#16201a"),
    "Burgundy": ("#e0cfd3", "#faf4f5", "#7a2e3f", "#a3324c", "#1f1215"),
    "Sand": ("#e3dccb", "#faf7f0", "#8a6d3b", "#b7791f", "#22190c"),
    "Graphite": ("#b9bcc2", "#e8e9ec", "#2f3237", "#5b8def", "#111111"),
    "Custom": ("#cfd8e6", "#f4f6fa", "#4a6fa5", "#2f5f9e", "#1a1a1a"),
}
NIGHT = ("#15171c", "#1f232a", "#2b3240", "#4f8cff", "#e6e6e6")


def skin_colors(name: str, custom: list[str], night: bool) -> tuple[str, str, str, str, str]:
    if night:
        return NIGHT
    if name == "Custom" and len(custom) == 5:
        return tuple(custom)  # type: ignore[return-value]
    return SKINS.get(name, SKINS["Blue & Silver"])


def skin_stylesheet(colors: tuple[str, str, str, str, str]) -> str:
    window, panel, title, accent, text = colors
    dark = QColor(window).lightness() < 100
    border = "#3a4150" if dark else "#9aa7bd"
    field = "#262b33" if dark else "#ffffff"
    button = "#2c323c" if dark else "#e9edf3"
    return f"""
QMainWindow, QDialog {{ background: {window}; color: {text}; }}
QWidget {{ color: {text}; }}
QDockWidget {{ titlebar-close-icon: none; font-weight: bold; }}
QDockWidget::title {{ background: {title}; color: white; text-align: center; padding: 3px; border-top-left-radius: 6px; border-top-right-radius: 6px; }}
QDockWidget > QWidget {{ background: {panel}; border: 1px solid {border}; border-top: none; }}
QToolBar#panels {{ background: {window}; border: none; spacing: 2px; padding: 2px; }}
QToolBar#panels QToolButton {{ background: {button}; border: 1px solid {border}; border-radius: 4px; padding: 3px 8px; font-weight: bold; }}
QToolBar#panels QToolButton:checked {{ background: {panel}; border: 2px solid {accent}; }}
QPushButton, QToolButton {{ background: {button}; border: 1px solid {border}; border-radius: 4px; padding: 3px 8px; }}
QPushButton:hover, QToolButton:hover {{ border-color: {accent}; }}
QPushButton:checked {{ background: {accent}; color: white; }}
QPushButton:disabled {{ color: gray; }}
QLineEdit, QTextEdit, QPlainTextEdit, QTextBrowser, QListWidget, QTreeWidget, QTableWidget, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {field}; border: 1px solid {border}; border-radius: 3px; selection-background-color: {accent}; selection-color: white; }}
QTabWidget::pane {{ border: 1px solid {border}; background: {panel}; }}
QTabBar::tab {{ background: {button}; border: 1px solid {border}; padding: 3px 9px; }}
QTabBar::tab:selected {{ background: {panel}; border-bottom-color: {panel}; font-weight: bold; }}
QGroupBox {{ border: 1px solid {border}; border-radius: 5px; margin-top: 10px; padding-top: 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; color: {accent}; font-weight: bold; }}
QStatusBar {{ background: {window}; }}
"""


def skin_palette(colors: tuple[str, str, str, str, str]) -> QPalette:
    """A palette to match the stylesheet, so every widget gets readable text."""
    window, panel, _title, accent, text = colors
    dark = QColor(window).lightness() < 100
    pal = QPalette()
    field = QColor("#262b33" if dark else "#ffffff")
    for role, color in (
        (QPalette.Window, QColor(panel)), (QPalette.WindowText, QColor(text)), (QPalette.Base, field),
        (QPalette.AlternateBase, QColor(window)), (QPalette.Text, QColor(text)), (QPalette.Button, QColor(panel)),
        (QPalette.ButtonText, QColor(text)), (QPalette.Highlight, QColor(accent)), (QPalette.HighlightedText, QColor("white")),
        (QPalette.ToolTipBase, field), (QPalette.ToolTipText, QColor(text)), (QPalette.PlaceholderText, QColor("#8a8f98")),
        (QPalette.Link, QColor("#7fb2ff" if dark else "#1d4ed8")),
    ):
        pal.setColor(role, color)
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor("#6b7280"))
    pal.setColor(QPalette.Disabled, QPalette.WindowText, QColor("#6b7280"))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor("#6b7280"))
    return pal
