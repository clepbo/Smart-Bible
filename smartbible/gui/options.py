"""Options panel: Themes, Configure (Display, Aspect, Transitions, Copyright,
Background, Layout, Text), Preferences and Bibles."""

from __future__ import annotations

import copy
import html
import os
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import config, ndi
from ..bible import Library
from ..bibleshow import FORMAT_PRESETS, BibleShowDriver, BibleShowError
from ..config import MAX_DISPLAYS, OUTPUT_BIBLESHOW, OUTPUT_CLIPBOARD, OUTPUT_DISPLAY, SOURCE_BIBLE, SOURCE_MIRROR, Settings
from ..display import TRANSITIONS
from ..engine import user_bible_dir
from ..reference import Reference
from ..render import render_image
from ..themes import (
    BG_ANIMATION, BG_COLOR, BG_GRADIENT, BG_PICTURE, BG_TRANSPARENT, BG_VIDEO, DECORATIONS, H_ALIGN, REF_BOTTOM,
    REF_HIDDEN, REF_TOP, STRETCHES, STYLES, V_ALIGN, WEIGHTS, Theme, ThemeStore,
)
from .common import SKINS, ColorButton, LabeledSlider, combo, hint
from .outputs import data_folder

THUMB = QSize(176, 99)


def _scroll(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidget(widget)
    area.setWidgetResizable(True)
    return area


# ---------------------------------------------------------------- value binding


def _get(obj, path: str):
    for part in path.split("."):
        obj = getattr(obj, part)
    return obj


def _set(obj, path: str, value) -> None:
    parts = path.split(".")
    for part in parts[:-1]:
        obj = getattr(obj, part)
    setattr(obj, parts[-1], value)


def _wget(w):
    if isinstance(w, QCheckBox):
        return w.isChecked()
    if isinstance(w, QFontComboBox):
        return w.currentFont().family()
    if isinstance(w, QComboBox):
        return w.currentData()
    if isinstance(w, (QSpinBox, QDoubleSpinBox, LabeledSlider)):
        return w.value()
    if isinstance(w, ColorButton):
        return w.color()
    if isinstance(w, QLineEdit):
        return w.text()
    raise TypeError(w)


def _wset(w, value) -> None:
    w.blockSignals(True)
    try:
        if isinstance(w, QCheckBox):
            w.setChecked(bool(value))
        elif isinstance(w, QFontComboBox):
            w.setCurrentText(str(value))
        elif isinstance(w, QComboBox):
            w.setCurrentIndex(max(0, w.findData(value)))
        elif isinstance(w, QSpinBox):
            w.setValue(int(value))
        elif isinstance(w, (QDoubleSpinBox, LabeledSlider)):
            w.setValue(float(value))
        elif isinstance(w, ColorButton):
            w.set_color(str(value))
        elif isinstance(w, QLineEdit):
            w.setText(str(value))
    finally:
        w.blockSignals(False)
    if isinstance(w, LabeledSlider):
        w.slider.blockSignals(True)
        w.slider.setValue(round(float(value) / w.step))
        w.slider.blockSignals(False)


def _wsignal(w):
    if isinstance(w, QCheckBox):
        return w.toggled
    if isinstance(w, QFontComboBox):
        return w.currentFontChanged
    if isinstance(w, QComboBox):
        return w.currentIndexChanged
    if isinstance(w, (QSpinBox, QDoubleSpinBox, LabeledSlider)):
        return w.valueChanged
    if isinstance(w, ColorButton):
        return w.changed
    if isinstance(w, QLineEdit):
        return w.editingFinished
    raise TypeError(w)


def _spin(lo, hi, step=1, suffix="", decimals=None):
    if isinstance(step, float) or decimals:
        w = QDoubleSpinBox()
        w.setDecimals(decimals if decimals is not None else 1)
    else:
        w = QSpinBox()
    w.setRange(lo, hi)
    w.setSingleStep(step)
    w.setSuffix(suffix)
    return w


class Binder:
    """Keeps widgets and dotted attribute paths of an object in step."""

    def __init__(self, on_change):
        self.items: list[tuple[str, QWidget]] = []
        self.on_change = on_change
        self.loading = False

    def bind(self, path: str, widget: QWidget) -> QWidget:
        self.items.append((path, widget))
        _wsignal(widget).connect(lambda *_a, p=path, w=widget: None if self.loading else self.on_change(p, _wget(w)))
        return widget

    def load(self, obj, resolve=lambda p: p) -> None:
        self.loading = True
        try:
            for path, w in self.items:
                try:
                    _wset(w, _get(obj, resolve(path)))
                except AttributeError:
                    pass
        finally:
            self.loading = False


# ---------------------------------------------------------------- BibleShow bridge


class BibleShowDialog(QDialog):
    """Settings for sending references to a running BibleShow (optional bridge)."""

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Send to BibleShow")
        bs = settings.bibleshow
        self.settings = settings
        form = QFormLayout(self)
        form.addRow(hint("Smart Bible can type the chosen reference into a running BibleShow instead of using its own displays "
                         "(Options → Configure → Display → Output)."))
        self.title = QLineEdit(bs.window_title)
        form.addRow("BibleShow window title contains:", self.title)
        self.format = QComboBox()
        self.format.setEditable(True)
        for label, template in FORMAT_PRESETS.items():
            self.format.addItem(label, template)
        idx = self.format.findData(bs.reference_format)
        if idx >= 0:
            self.format.setCurrentIndex(idx)
        else:
            self.format.setEditText(bs.reference_format)
        form.addRow("Reference format:", self.format)
        self.show_after = QCheckBox("Put the verse on screen straight away (otherwise only load it)")
        self.show_after.setChecked(bs.show_after_view)
        form.addRow(self.show_after)
        self.return_focus = QCheckBox("Return keyboard focus to Smart Bible after sending")
        self.return_focus.setChecked(bs.return_focus)
        form.addRow(self.return_focus)
        self.delay = _spin(10, 1000, 10, " ms")
        self.delay.setValue(bs.step_delay_ms)
        form.addRow("Pause between keystrokes:", self.delay)
        self.keys = {}
        for name, label in (("focus_keys", "Focus reference box"), ("view_keys", "View typed reference"), ("show_keys", "Show"),
                            ("hide_keys", "Hide"), ("next_keys", "Next verse"), ("prev_keys", "Previous verse")):
            self.keys[name] = QLineEdit(getattr(bs, name))
            form.addRow(label + " keys:", self.keys[name])
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        test = buttons.addButton("Test with John 3:16", QDialogButtonBox.ActionRole)
        test.clicked.connect(self._test)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _template(self) -> str:
        idx = self.format.currentIndex()
        if idx >= 0 and self.format.currentText() == self.format.itemText(idx):
            return self.format.itemData(idx)
        return self.format.currentText()

    def apply(self) -> None:
        bs = self.settings.bibleshow
        bs.window_title = self.title.text().strip() or "BibleShow"
        bs.reference_format = self._template()
        bs.show_after_view = self.show_after.isChecked()
        bs.return_focus = self.return_focus.isChecked()
        bs.step_delay_ms = self.delay.value()
        for name, edit in self.keys.items():
            setattr(bs, name, edit.text())

    def _test(self) -> None:
        self.apply()
        try:
            typed = BibleShowDriver(self.settings.bibleshow).send_reference(Reference(43, 3, 16, 3, 16))
        except BibleShowError as exc:
            QMessageBox.warning(self, "BibleShow", str(exc))
            return
        except Exception as exc:
            QMessageBox.warning(self, "BibleShow", f"Could not send keys: {exc}")
            return
        self.activateWindow()
        QMessageBox.information(self, "BibleShow", f"Typed “{typed}”. If BibleShow did not show John 3:16, try another reference format.")


# ---------------------------------------------------------------- Options


class OptionsPanel(QTabWidget):
    theme_changed = Signal()  # another theme chosen, or the current one edited
    themes_listed = Signal()  # the list of theme names changed
    settings_changed = Signal(str)  # what changed: displays, aspect, transition, copyright, prefs, skin, browser, books, versions, ai, output
    transition_test = Signal()
    reload_bibles = Signal()
    open_instance = Signal()
    make_shortcut = Signal()
    reset_layout = Signal()

    def __init__(self, settings: Settings, themes: ThemeStore, library: Library, sample_slide, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.themes = themes
        self.library = library
        self.sample_slide = sample_slide
        self.theme: Theme = copy.deepcopy(themes.get(settings.theme))
        self.modified = False
        self._thumbs: dict[str, tuple[int, QIcon]] = {}
        self.addTab(self._themes_tab(), "Themes")
        self.configure = self._configure_tab()
        self.addTab(self.configure, "Configure")
        self.addTab(_scroll(self._preferences_tab()), "Preferences")
        self.addTab(self._bibles_tab(), "Bibles")
        self.fill_themes()
        self.load_display(0)
        self._load_theme_widgets()

    def set_library(self, library: Library) -> None:
        self.library = library
        self.fill_bibles()
        self._fill_display_versions()
        self.fill_copyright()

    # ============================================================ Themes
    def _themes_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)
        row = QHBoxLayout()
        row.addWidget(QLabel("Theme:"))
        self.theme_combo = QComboBox()
        self.theme_combo.activated.connect(lambda _i: self.choose_theme(self.theme_combo.currentText()))
        row.addWidget(self.theme_combo, 2)
        row.addWidget(QLabel("Filter:"))
        self.filter = QLineEdit()
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(lambda _t: self.fill_themes())
        row.addWidget(self.filter, 1)
        v.addLayout(row)
        buttons = QHBoxLayout()
        for text, tip, slot in (
            ("Configure", "Change this theme's background, layout and text", lambda: self.open_configure(4)),
            ("Save", "Save changes to this theme", self.save_theme),
            ("Save as…", "Save this theme under a new name", self.save_theme_as),
            ("Rename", "Rename this theme", self.rename_theme),
            ("Delete", "Delete this theme (built-in themes are reset)", self.delete_theme),
            ("Import…", "Import themes (Smart Bible .json or BibleShow .thm)", self.import_themes),
            ("Export…", "Save this theme to a file to share it", self.export_theme),
        ):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            buttons.addWidget(b)
        buttons.addStretch(1)
        v.addLayout(buttons)
        self.theme_grid = QListWidget()
        self.theme_grid.setViewMode(QListWidget.IconMode)
        self.theme_grid.setResizeMode(QListWidget.Adjust)
        self.theme_grid.setMovement(QListWidget.Static)
        self.theme_grid.setIconSize(THUMB)
        self.theme_grid.setSpacing(6)
        self.theme_grid.setWordWrap(True)
        self.theme_grid.itemClicked.connect(lambda item: self.choose_theme(item.text()))
        v.addWidget(self.theme_grid, 1)
        bottom = QHBoxLayout()
        arrange = QPushButton("Arrange")
        arrange.setToolTip("Line the theme pictures up across or down")
        arrange.clicked.connect(self._arrange)
        bottom.addWidget(arrange)
        self.current_label = QLabel("")
        bottom.addWidget(self.current_label, 1)
        size = QSlider(Qt.Horizontal)
        size.setRange(80, 320)
        size.setValue(THUMB.width())
        size.setMaximumWidth(140)
        size.setToolTip("Picture size")
        size.valueChanged.connect(lambda v: self.theme_grid.setIconSize(QSize(v, v * 9 // 16)))
        bottom.addWidget(size)
        v.addLayout(bottom)
        return w

    def _arrange(self) -> None:
        flow = self.theme_grid.flow()
        self.theme_grid.setFlow(QListWidget.TopToBottom if flow == QListWidget.LeftToRight else QListWidget.LeftToRight)
        self.theme_grid.setWrapping(True)

    def _thumb(self, name: str) -> QIcon:
        theme = self.theme if name == self.theme.name else self.themes.get(name)
        cached = self._thumbs.get(name)
        if cached and cached[0] == id(theme):
            return cached[1]
        sample = self.sample_slide()
        img = render_image(sample, theme, 384, 216)
        icon = QIcon(QPixmap.fromImage(img))
        self._thumbs[name] = (id(theme), icon)
        return icon

    def fill_themes(self) -> None:
        names = self.themes.names()
        if self.theme.name not in names:
            names.append(self.theme.name)
        self.theme_combo.blockSignals(True)
        self.theme_combo.clear()
        self.theme_combo.addItems(names)
        self.theme_combo.setCurrentText(self.theme.name)
        self.theme_combo.blockSignals(False)
        text = self.filter.text().strip().lower()
        self.theme_grid.clear()
        for name in names:
            if text and text not in name.lower():
                continue
            item = QListWidgetItem(self._thumb(name), name)
            self.theme_grid.addItem(item)
            if name == self.theme.name:
                self.theme_grid.setCurrentItem(item)
        self.current_label.setText(f"Current theme: <b>{html.escape(self.theme.name)}</b>" + (" (changed)" if self.modified else ""))
        for box in (getattr(self, "d_theme", None),):
            if box is not None:
                self._fill_theme_box(box, self.settings.displays[self.display_index].theme)
        self.themes_listed.emit()

    def current_theme(self) -> Theme:
        return self.theme

    def _ask_save(self) -> bool:
        """Before leaving a changed theme. Returns False to stay."""
        if not self.modified:
            return True
        answer = QMessageBox.question(
            self, "Themes", f"Save the changes to “{self.theme.name}”?", QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel
        )
        if answer == QMessageBox.Cancel:
            return False
        if answer == QMessageBox.Save:
            self.themes.save(self.theme)
        self.modified = False
        return True

    def choose_theme(self, name: str) -> None:
        if not name or name == self.theme.name:
            return
        if not self._ask_save():
            self.fill_themes()
            return
        self.theme = copy.deepcopy(self.themes.get(name))
        self.settings.theme = name
        self.modified = False
        self._load_theme_widgets()
        self.fill_themes()
        self.theme_changed.emit()

    def select_theme_quiet(self, name: str) -> None:
        """Switch without asking (used by profiles and the self-test)."""
        self.modified = False
        self.theme = copy.deepcopy(self.themes.get(name))
        self.settings.theme = self.theme.name
        self._load_theme_widgets()
        self.fill_themes()
        self.theme_changed.emit()

    def save_theme(self) -> None:
        self.themes.save(self.theme)
        self.modified = False
        self.fill_themes()

    def save_theme_as(self) -> None:
        name, ok = QInputDialog.getText(self, "Save theme as", "Name:", text=f"{self.theme.name} copy")
        name = name.strip()
        if not ok or not name:
            return
        if name in self.themes.themes and QMessageBox.question(self, "Themes", f"Replace the theme “{name}”?") != QMessageBox.Yes:
            return
        self.theme = self.theme.copy(name=name)
        self.themes.save(self.theme)
        self.settings.theme = name
        self.modified = False
        self.fill_themes()
        self.theme_changed.emit()

    def rename_theme(self) -> None:
        old = self.theme.name
        name, ok = QInputDialog.getText(self, "Rename theme", "New name:", text=old)
        name = name.strip()
        if not ok or not name or name == old:
            return
        if name in self.themes.themes:
            QMessageBox.warning(self, "Themes", f"There is already a theme called “{name}”.")
            return
        self.themes.save(self.theme)
        self.themes.rename(old, name)
        self.theme = copy.deepcopy(self.themes.get(name))
        self.settings.theme = name
        for d in self.settings.displays:
            if d.theme == old:
                d.theme = name
        self.modified = False
        self.fill_themes()
        self.theme_changed.emit()

    def delete_theme(self) -> None:
        name = self.theme.name
        builtin = name in self.themes.builtin_names
        q = f"Reset the built-in theme “{name}” to how it came?" if builtin else f"Delete the theme “{name}”?"
        if QMessageBox.question(self, "Themes", q) != QMessageBox.Yes:
            return
        gone = self.themes.delete(name)
        self.modified = False
        self.theme = copy.deepcopy(self.themes.get(self.themes.names()[0] if gone else name))
        self.settings.theme = self.theme.name
        self._thumbs.pop(name, None)
        self._load_theme_widgets()
        self.fill_themes()
        self.theme_changed.emit()

    def import_themes(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Import themes", str(Path.home()), "Themes (*.json *.thm);;All files (*)")
        done, failed = [], []
        for p in paths:
            try:
                done.append(self.themes.import_file(Path(p)).name)
            except Exception as exc:
                failed.append(f"{Path(p).name}: {exc}")
        if failed:
            QMessageBox.warning(self, "Import themes", "Could not import:\n" + "\n".join(failed))
        if done:
            self.fill_themes()
            self.choose_theme(done[-1])

    def export_theme(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export theme", str(Path.home() / f"{self.theme.name}.json"), "Smart Bible theme (*.json)")
        if path:
            import json

            Path(path).write_text(json.dumps(self.theme.to_dict(), indent=2), encoding="utf-8")

    def _theme_edit(self, path: str, value) -> None:
        theme = copy.deepcopy(self.theme)
        _set(theme, self._resolve(path), value)
        self.theme = theme
        if not self.modified:
            self.modified = True
            self.current_label.setText(f"Current theme: <b>{html.escape(theme.name)}</b> (changed)")
        self._refresh_thumb_later()
        self.theme_changed.emit()

    def _refresh_thumb_later(self) -> None:
        if not hasattr(self, "_thumb_timer"):
            self._thumb_timer = QTimer(self, singleShot=True, interval=600, timeout=self._refresh_current_thumb)
        self._thumb_timer.start()

    def _refresh_current_thumb(self) -> None:
        for i in range(self.theme_grid.count()):
            item = self.theme_grid.item(i)
            if item.text() == self.theme.name:
                item.setIcon(self._thumb(self.theme.name))

    # ============================================================ Configure
    def open_configure(self, sub: int = 0) -> None:
        self.setCurrentWidget(self.configure)
        self.configure.setCurrentIndex(sub)

    def _configure_tab(self) -> QTabWidget:
        tabs = QTabWidget()
        tabs.setTabPosition(QTabWidget.West)
        self.theme_binder = Binder(self._theme_edit)
        self.text_target = "verse"
        tabs.addTab(_scroll(self._display_page()), "Display")
        tabs.addTab(_scroll(self._aspect_page()), "Aspect")
        tabs.addTab(_scroll(self._transitions_page()), "Transitions")
        tabs.addTab(self._copyright_page(), "Copyright")
        tabs.addTab(_scroll(self._background_page()), "Background")
        tabs.addTab(_scroll(self._layout_page()), "Layout")
        tabs.addTab(_scroll(self._text_page()), "Text")
        return tabs

    # ---- Display
    def _display_page(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        out = QFormLayout()
        self.output = combo(["Smart Bible displays (below)", "Send to BibleShow", "Copy the reference to the clipboard"],
                            self.settings.output, [OUTPUT_DISPLAY, OUTPUT_BIBLESHOW, OUTPUT_CLIPBOARD])
        self.output.currentIndexChanged.connect(self._output_changed)
        bs = QPushButton("BibleShow settings…")
        bs.clicked.connect(self._bibleshow_settings)
        row = QHBoxLayout()
        row.addWidget(self.output, 1)
        row.addWidget(bs)
        out.addRow("Output:", row)
        v.addLayout(out)

        top = QHBoxLayout()
        top.addWidget(QLabel("Display:"))
        self.display_pick = combo([f"Display {i + 1}" for i in range(MAX_DISPLAYS)], data=list(range(MAX_DISPLAYS)))
        self.display_pick.currentIndexChanged.connect(lambda i: self.load_display(i))
        top.addWidget(self.display_pick)
        self.d_enabled = QCheckBox("Enabled")
        top.addWidget(self.d_enabled)
        top.addStretch(1)
        v.addLayout(top)

        src = QGroupBox("Source")
        sf = QFormLayout(src)
        self.d_source = combo(["Bible text", "Mirror of another display"], data=[SOURCE_BIBLE, SOURCE_MIRROR])
        sf.addRow("Show:", self.d_source)
        self.d_mirror = combo([f"Display {i + 1}" for i in range(MAX_DISPLAYS)], data=list(range(1, MAX_DISPLAYS + 1)))
        sf.addRow("Mirror of:", self.d_mirror)
        self.d_versions = [QComboBox() for _ in range(3)]
        vrow = QHBoxLayout()
        for c in self.d_versions:
            vrow.addWidget(c)
        sf.addRow("Versions:", vrow)
        sf.addRow(hint("Display 1 shows the versions ticked in Reference. Other displays can show up to 3 versions of their own "
                       "(leave empty for the same as Display 1)."))
        self.d_theme = QComboBox()
        sf.addRow("Theme:", self.d_theme)
        v.addWidget(src)

        win = QGroupBox("Window")
        wf = QFormLayout(win)
        self.d_window = QCheckBox("Show in a window on a screen")
        wf.addRow(self.d_window)
        self.d_screen = QComboBox()
        wf.addRow("Screen:", self.d_screen)
        self.d_coverage = combo(["Full screen", "Custom area"], data=["full", "custom"])
        wf.addRow("Coverage:", self.d_coverage)
        area = QHBoxLayout()
        self.d_x, self.d_y = _spin(-20000, 20000), _spin(-20000, 20000)
        self.d_w, self.d_h = _spin(64, 20000), _spin(64, 20000)
        for label, sp in (("X", self.d_x), ("Y", self.d_y), ("W", self.d_w), ("H", self.d_h)):
            area.addWidget(QLabel(label))
            area.addWidget(sp)
        wf.addRow("Area (pixels):", area)
        v.addWidget(win)

        nd = QGroupBox("NDI")
        nf = QFormLayout(nd)
        self.d_ndi = QCheckBox("Send as an NDI source on the network")
        nf.addRow(self.d_ndi)
        self.d_ndi_name = QLineEdit()
        self.d_ndi_name.setPlaceholderText("Smart Bible 1")
        nf.addRow("Source name:", self.d_ndi_name)
        reason = ndi.unavailable_reason()
        nf.addRow(hint("NDI runtime found." if not reason else reason))
        v.addWidget(nd)

        data = QGroupBox("Data")
        df = QFormLayout(data)
        self.d_data = QCheckBox("Write data.xml, reference.txt and text.txt for vMix / OBS")
        df.addRow(self.d_data)
        frow = QHBoxLayout()
        self.d_folder = QLineEdit()
        pick = QToolButton()
        pick.setText("…")
        pick.clicked.connect(self._pick_data_folder)
        openf = QToolButton()
        openf.setText("Open")
        openf.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(data_folder(self.settings, self.display_index)))))
        frow.addWidget(self.d_folder, 1)
        frow.addWidget(pick)
        frow.addWidget(openf)
        df.addRow("Folder:", frow)
        self.d_png = QCheckBox("Also save image.png (1920×1080, transparent where the theme is)")
        df.addRow(self.d_png)
        v.addWidget(data)

        gen = QGroupBox("All displays")
        gf = QFormLayout(gen)
        self.hidden_bg = QCheckBox("Keep the theme background on screen when hidden (otherwise black)")
        self.hidden_bg.setChecked(self.settings.hidden_shows_background)
        self.hidden_bg.toggled.connect(lambda on: self._setting("hidden_shows_background", on, "displays"))
        gf.addRow(self.hidden_bg)
        self.hotkeys = QCheckBox("System-wide hotkeys: Ctrl+Shift + F10 show, F8 hide, ↓/↑ verse, +/− program, Space activate")
        self.hotkeys.setChecked(self.settings.global_hotkeys)
        self.hotkeys.toggled.connect(lambda on: self._setting("global_hotkeys", on, "displays"))
        gf.addRow(self.hotkeys)
        v.addWidget(gen)
        v.addStretch(1)

        self.display_index = 0
        for wdg in (self.d_enabled, self.d_source, self.d_mirror, self.d_theme, self.d_window, self.d_screen, self.d_coverage,
                    self.d_x, self.d_y, self.d_w, self.d_h, self.d_ndi, self.d_ndi_name, self.d_data, self.d_folder, self.d_png, *self.d_versions):
            _wsignal(wdg).connect(lambda *_: self._store_display())
        return w

    def _fill_theme_box(self, box: QComboBox, current: str) -> None:
        box.blockSignals(True)
        box.clear()
        box.addItem("(current theme)", "")
        for n in self.themes.names():
            box.addItem(n, n)
        box.setCurrentIndex(max(0, box.findData(current)))
        box.blockSignals(False)

    def _fill_display_versions(self) -> None:
        cfg = self.settings.displays[self.display_index]
        for i, box in enumerate(self.d_versions):
            box.blockSignals(True)
            box.clear()
            box.addItem("—", "")
            for vid in self.library.ids():
                box.addItem(vid, vid)
            box.setCurrentIndex(max(0, box.findData(cfg.versions[i] if i < len(cfg.versions) else "")))
            box.blockSignals(False)

    def load_display(self, i: int) -> None:
        self.display_index = i
        cfg = self.settings.displays[i]
        screens = QGuiApplication.screens()
        self.d_screen.blockSignals(True)
        self.d_screen.clear()
        self.d_screen.addItem("Automatic (the last screen when there are two or more)", -1)
        for n, sc in enumerate(screens):
            g = sc.geometry()
            self.d_screen.addItem(f"Screen {n + 1}: {sc.name()} ({g.width()}×{g.height()})", n)
        self.d_screen.blockSignals(False)
        self._fill_theme_box(self.d_theme, cfg.theme)
        self._fill_display_versions()
        for w, value in ((self.d_enabled, cfg.enabled), (self.d_source, cfg.source), (self.d_mirror, cfg.mirror_of),
                         (self.d_window, cfg.window), (self.d_screen, cfg.screen), (self.d_coverage, cfg.coverage),
                         (self.d_x, cfg.x), (self.d_y, cfg.y), (self.d_w, cfg.width), (self.d_h, cfg.height),
                         (self.d_ndi, cfg.ndi), (self.d_ndi_name, cfg.ndi_name), (self.d_data, cfg.data),
                         (self.d_folder, cfg.data_folder), (self.d_png, cfg.data_png)):
            _wset(w, value)
        self.d_folder.setPlaceholderText(str(data_folder(self.settings, i)))
        self.d_enabled.setEnabled(i > 0)
        self.d_source.setEnabled(i > 0)
        self._display_enables()

    def _display_enables(self) -> None:
        i = self.display_index
        mirror = self.d_source.currentData() == SOURCE_MIRROR
        self.d_mirror.setEnabled(i > 0 and mirror)
        for box in self.d_versions:
            box.setEnabled(i > 0 and not mirror)
        self.d_theme.setEnabled(not mirror)
        custom = self.d_coverage.currentData() == "custom"
        for sp in (self.d_x, self.d_y, self.d_w, self.d_h):
            sp.setEnabled(custom)

    def _store_display(self) -> None:
        cfg = self.settings.displays[self.display_index]
        cfg.enabled = self.d_enabled.isChecked() or self.display_index == 0
        cfg.source = self.d_source.currentData() if self.display_index else SOURCE_BIBLE
        cfg.mirror_of = self.d_mirror.currentData()
        cfg.versions = [b.currentData() for b in self.d_versions if b.currentData()]
        cfg.theme = self.d_theme.currentData() or ""
        cfg.window = self.d_window.isChecked()
        cfg.screen = self.d_screen.currentData()
        cfg.coverage = self.d_coverage.currentData()
        cfg.x, cfg.y, cfg.width, cfg.height = self.d_x.value(), self.d_y.value(), self.d_w.value(), self.d_h.value()
        cfg.ndi = self.d_ndi.isChecked()
        cfg.ndi_name = self.d_ndi_name.text().strip()
        cfg.data = self.d_data.isChecked()
        cfg.data_folder = self.d_folder.text().strip()
        cfg.data_png = self.d_png.isChecked()
        self._display_enables()
        self.settings_changed.emit("displays")

    def _pick_data_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Data output folder", str(data_folder(self.settings, self.display_index)))
        if path:
            self.d_folder.setText(path)
            self._store_display()

    def _output_changed(self) -> None:
        self.settings.output = self.output.currentData()
        self.settings_changed.emit("output")

    def _bibleshow_settings(self) -> None:
        dialog = BibleShowDialog(self.settings, self)
        if dialog.exec() == QDialog.Accepted:
            dialog.apply()
            self.settings_changed.emit("output")

    def _setting(self, name: str, value, kind: str) -> None:
        setattr(self.settings, name, value)
        self.settings_changed.emit(kind)

    # ---- Aspect
    def _aspect_page(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.aspect_binder = Binder(self._aspect_edit)
        a = self.aspect_binder
        f.addRow(a.bind("merge_reference", QCheckBox("Merge the reference with the verse text")))
        f.addRow(a.bind("append_version", QCheckBox("Append the version (KJV, BSB…) to the reference")))
        f.addRow(a.bind("book_per_version", QCheckBox("Show the reference for each parallel version")))
        f.addRow(a.bind("abbreviate_books", QCheckBox("Abbreviate book names (Jn. 3:16)")))
        f.addRow(a.bind("words_of_christ", QCheckBox("Emphasise the words of Christ (when the Bible marks them)")))
        f.addRow("Verses per slide:", a.bind("verses_per_slide", _spin(1, 10)))
        join = QHBoxLayout()
        join.addWidget(a.bind("join_short", QCheckBox("Join short verses up to")))
        join.addWidget(a.bind("join_length", _spin(40, 1000, 10, " characters")))
        join.addStretch(1)
        f.addRow(join)
        split = QHBoxLayout()
        split.addWidget(a.bind("split_long", QCheckBox("Split long verses into pages of")))
        split.addWidget(a.bind("split_length", _spin(60, 2000, 10, " characters")))
        split.addStretch(1)
        f.addRow(split)
        f.addRow("Highlight colour:", a.bind("highlight_color", ColorButton("#8890ee90")))
        f.addRow(hint("Select words in the Browser to highlight them on screen."))
        a.load(self.settings.aspect)
        return w

    def _aspect_edit(self, path: str, value) -> None:
        setattr(self.settings.aspect, path, value)
        self.settings_changed.emit("aspect")

    # ---- Transitions
    def _transitions_page(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.transition = combo(TRANSITIONS, self.settings.transition)
        self.transition.currentIndexChanged.connect(lambda _i: self._setting("transition", self.transition.currentData(), "transition"))
        f.addRow("Effect:", self.transition)
        self.transition_ms = _spin(0, 5000, 50, " ms")
        self.transition_ms.setValue(self.settings.transition_ms)
        self.transition_ms.valueChanged.connect(lambda v: self._setting("transition_ms", v, "transition"))
        f.addRow("Duration:", self.transition_ms)
        test = QPushButton("Try it on Display 1")
        test.clicked.connect(self.transition_test)
        f.addRow(test)
        f.addRow(hint("AutoPlay has its own transition settings."))
        return w

    # ---- Copyright
    def _copyright_page(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.copyright_on = QCheckBox("Show the version's copyright notice at the bottom of each slide")
        self.copyright_on.setChecked(self.settings.aspect.copyright_notice)
        self.copyright_on.toggled.connect(lambda on: (setattr(self.settings.aspect, "copyright_notice", on), self.settings_changed.emit("aspect")))
        v.addWidget(self.copyright_on)
        v.addWidget(hint("Leave a notice empty to use the Bible's name and licence."))
        self.copyright_table = QTableWidget(0, 2)
        self.copyright_table.setHorizontalHeaderLabels(["Version", "Notice"])
        self.copyright_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.copyright_table.itemChanged.connect(self._copyright_edit)
        v.addWidget(self.copyright_table, 1)
        self.fill_copyright()
        return w

    def fill_copyright(self) -> None:
        t = self.copyright_table
        t.blockSignals(True)
        t.setRowCount(0)
        for vid in self.library.ids():
            bible = self.library.get(vid)
            r = t.rowCount()
            t.insertRow(r)
            item = QTableWidgetItem(vid)
            item.setFlags(Qt.ItemIsEnabled)
            t.setItem(r, 0, item)
            notice = QTableWidgetItem(self.settings.copyright_notices.get(vid, ""))
            notice.setToolTip(f"Default: {bible.name}" + (f" — {bible.license}" if bible.license else ""))
            t.setItem(r, 1, notice)
        t.blockSignals(False)

    def _copyright_edit(self, item: QTableWidgetItem) -> None:
        if item.column() != 1:
            return
        vid = self.copyright_table.item(item.row(), 0).text()
        text = item.text().strip()
        if text:
            self.settings.copyright_notices[vid] = text
        else:
            self.settings.copyright_notices.pop(vid, None)
        self.settings_changed.emit("copyright")

    # ---- Background
    def _background_page(self) -> QWidget:
        b = self.theme_binder
        w = QWidget()
        v = QVBoxLayout(w)
        g = QGroupBox("Background")
        f = QFormLayout(g)
        f.addRow("Type:", b.bind("background", combo(
            ["Solid colour", "Gradient", "Moving gradient (animation)", "Picture", "Video loop", "Transparent (for keying / NDI)"],
            data=[BG_COLOR, BG_GRADIENT, BG_ANIMATION, BG_PICTURE, BG_VIDEO, BG_TRANSPARENT])))
        f.addRow("Colour:", b.bind("bg_color", ColorButton()))
        grad = QHBoxLayout()
        grad.addWidget(b.bind("bg_color2", ColorButton()))
        grad.addWidget(QLabel("angle"))
        grad.addWidget(b.bind("gradient_angle", _spin(0, 359, 5, "°")))
        grad.addStretch(1)
        f.addRow("Gradient end:", grad)
        anim = QHBoxLayout()
        self.anim_buttons = []
        for i in range(4):
            cb = ColorButton()
            cb.changed.connect(lambda _c, n=i: self._anim_color(n))
            self.anim_buttons.append(cb)
            anim.addWidget(cb)
        anim.addStretch(1)
        f.addRow("Animation colours:", anim)
        f.addRow("Animation speed:", b.bind("animation_speed", LabeledSlider(1, 10, 0.5)))
        f.addRow("Picture:", self._file_row("bg_picture", "Pictures (*.png *.jpg *.jpeg *.bmp *.gif *.webp)"))
        f.addRow("Video loop:", self._file_row("bg_video", "Videos (*.mp4 *.mov *.wmv *.avi *.mkv *.webm)"))
        f.addRow("Video speed:", b.bind("video_speed", LabeledSlider(0.25, 4, 0.25)))
        f.addRow("Darken:", b.bind("bg_dim", _spin(0, 90, 5, " %")))
        v.addWidget(g)
        e = QGroupBox("Picture / video enhancements")
        ef = QFormLayout(e)
        for path, label in (("enh_brightness", "Brightness"), ("enh_contrast", "Contrast"), ("enh_saturation", "Saturation"),
                            ("enh_gamma", "Gamma"), ("enh_red", "Red"), ("enh_green", "Green"), ("enh_blue", "Blue")):
            ef.addRow(label + ":", b.bind(path, LabeledSlider(-10, 10, 0.5)))
        v.addWidget(e)
        fx = QGroupBox("Effects")
        ff = QFormLayout(fx)
        ff.addRow("Blur:", b.bind("eff_blur", LabeledSlider(0, 10, 0.5)))
        ff.addRow("Vignette:", b.bind("eff_vignette", LabeledSlider(0, 10, 0.5)))
        ff.addRow("Transparency:", b.bind("eff_transparency", LabeledSlider(0, 10, 0.5)))
        v.addWidget(fx)
        bd = QGroupBox("Border")
        bf = QFormLayout(bd)
        bf.addRow("Thickness:", b.bind("border_thickness", _spin(0, 100, 1.0, " px")))
        bf.addRow("Corner radius:", b.bind("border_radius", _spin(0, 300, 1.0, " px")))
        bf.addRow("Colour:", b.bind("border_color", ColorButton()))
        v.addWidget(bd)
        bn = QGroupBox("Band behind the text (lower thirds)")
        nf = QFormLayout(bn)
        nf.addRow(b.bind("band", QCheckBox("Show a band")))
        nf.addRow("Colour:", b.bind("band_color", ColorButton()))
        nf.addRow("Corner radius:", b.bind("band_radius", _spin(0, 200)))
        nf.addRow("Area (% of the screen):", self._box_row("band_box"))
        v.addWidget(bn)
        v.addStretch(1)
        return w

    def _anim_color(self, _n: int) -> None:
        if not self.theme_binder.loading:
            self._theme_edit("animation_colors", [b.color() for b in self.anim_buttons])

    def _file_row(self, path: str, filt: str) -> QWidget:
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 0, 0, 0)
        edit = self.theme_binder.bind(path, QLineEdit())
        browse = QToolButton()
        browse.setText("…")

        def pick():
            start = edit.text() or str(Path.home())
            p, _ = QFileDialog.getOpenFileName(self, "Choose a file", start, f"{filt};;All files (*)")
            if p:
                edit.setText(p)
                self._theme_edit(path, p)

        browse.clicked.connect(pick)
        row.addWidget(edit, 1)
        row.addWidget(browse)
        return w

    def _box_row(self, path: str) -> QWidget:
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 0, 0, 0)
        for part, label in (("left", "Left"), ("top", "Top"), ("width", "Width"), ("height", "Height")):
            row.addWidget(QLabel(label))
            row.addWidget(self.theme_binder.bind(f"{path}.{part}", _spin(0, 100, 0.5, " %", decimals=1)))
        return w

    # ---- Layout
    def _layout_page(self) -> QWidget:
        b = self.theme_binder
        w = QWidget()
        f = QFormLayout(w)
        f.addRow("Reference:", b.bind("reference_position", combo(["Above the verse", "Below the verse", "Hidden"], data=[REF_TOP, REF_BOTTOM, REF_HIDDEN])))
        f.addRow("Reference area:", self._box_row("reference_box"))
        f.addRow("Verse area:", self._box_row("verse_box"))
        f.addRow(hint("Areas are percentages of the screen, so a theme works at any resolution."))
        f.addRow(b.bind("parallel_columns", QCheckBox("Parallel versions side by side (otherwise one above the other)")))
        f.addRow(b.bind("verse_numbers", QCheckBox("Small verse numbers when a slide has several verses")))
        f.addRow("Line spacing:", b.bind("line_spacing", _spin(0.7, 2.5, 0.05, "", decimals=2)))
        f.addRow("Smallest verse size:", b.bind("verse_min_size", _spin(8, 120, 1, " pt")))
        return w

    # ---- Text
    def _text_page(self) -> QWidget:
        b = self.theme_binder
        w = QWidget()
        v = QVBoxLayout(w)
        top = QHBoxLayout()
        top.addWidget(QLabel("Text:"))
        self.target = combo(["Verse", "Reference"], data=["verse", "reference"])
        self.target.currentIndexChanged.connect(self._target_changed)
        top.addWidget(self.target)
        top.addStretch(1)
        v.addLayout(top)
        font = QGroupBox("Font")
        f = QFormLayout(font)
        f.addRow("Name:", b.bind("@.family", QFontComboBox()))
        f.addRow("Weight:", b.bind("@.weight", combo(WEIGHTS)))
        f.addRow("Style:", b.bind("@.style", combo(STYLES)))
        f.addRow("Stretch:", b.bind("@.stretch", combo(STRETCHES)))
        f.addRow("Decoration:", b.bind("@.decoration", combo(DECORATIONS)))
        f.addRow("Largest size:", b.bind("@.max_size", _spin(8, 300, 1, " pt")))
        f.addRow("Colour:", b.bind("@.color", ColorButton()))
        align = QHBoxLayout()
        align.addWidget(b.bind("@.align", combo(["Left", "Centre", "Right", "Justify"], data=H_ALIGN)))
        align.addWidget(b.bind("@.valign", combo(["Top", "Middle", "Bottom"], data=V_ALIGN)))
        f.addRow("Alignment:", align)
        v.addWidget(font)
        fx = QGroupBox("Outline, shadow and glow")
        xf = QFormLayout(fx)
        ol = QHBoxLayout()
        ol.addWidget(b.bind("@.outline", _spin(0, 30, 0.5, " px", decimals=1)))
        ol.addWidget(b.bind("@.outline_color", ColorButton()))
        ol.addStretch(1)
        xf.addRow("Outline:", ol)
        sh = QHBoxLayout()
        sh.addWidget(b.bind("@.shadow_depth", _spin(0, 40, 0.5, " px", decimals=1)))
        sh.addWidget(QLabel("angle"))
        sh.addWidget(b.bind("@.shadow_angle", _spin(0, 359, 15, "°", decimals=0)))
        sh.addWidget(b.bind("@.shadow_color", ColorButton()))
        sh.addStretch(1)
        xf.addRow("Shadow:", sh)
        gl = QHBoxLayout()
        gl.addWidget(b.bind("@.glow_radius", _spin(0, 60, 0.5, " px", decimals=1)))
        gl.addWidget(b.bind("@.glow_color", ColorButton()))
        gl.addStretch(1)
        xf.addRow("Glow:", gl)
        v.addWidget(fx)
        woc = QGroupBox("Words of Christ")
        wf = QFormLayout(woc)
        wf.addRow("Colour:", b.bind("woc_color", ColorButton()))
        wf.addRow("Weight:", b.bind("woc_weight", combo(["(same as verse)"] + WEIGHTS, data=[""] + WEIGHTS)))
        wf.addRow("Style:", b.bind("woc_style", combo(["(same as verse)"] + STYLES, data=[""] + STYLES)))
        wf.addRow("Decoration:", b.bind("woc_decoration", combo(DECORATIONS)))
        v.addWidget(woc)
        v.addStretch(1)
        return w

    def _resolve(self, path: str) -> str:
        return path.replace("@", self.text_target)

    def _target_changed(self) -> None:
        self.text_target = self.target.currentData()
        self._load_theme_widgets()

    def _load_theme_widgets(self) -> None:
        self.theme_binder.load(self.theme, self._resolve)
        self.theme_binder.loading = True
        for b, c in zip(self.anim_buttons, (self.theme.animation_colors + ["#000000"] * 4)[:4]):
            b.set_color(c)
        self.theme_binder.loading = False

    # ============================================================ Preferences
    def _preferences_tab(self) -> QWidget:
        s = self.settings
        w = QWidget()
        v = QVBoxLayout(w)

        ui = QGroupBox("Interface")
        f = QFormLayout(ui)
        lang = combo(["English"])
        lang.setToolTip("More interface languages can be added later.")
        f.addRow("Language:", lang)
        self.p_on_top = QCheckBox("Always on top")
        self.p_tooltips = QCheckBox("Show tooltips")
        self.p_startup = QCheckBox("Start with Windows")
        self.p_startup.setEnabled(sys.platform == "win32")
        for box, name in ((self.p_on_top, "always_on_top"), (self.p_tooltips, "tooltips"), (self.p_startup, "start_with_windows")):
            box.setChecked(getattr(s, name))
            box.toggled.connect(lambda on, n=name: self._setting(n, on, "prefs"))
            f.addRow(box)
        self.p_skin = combo(list(SKINS), s.skin)
        self.p_skin.currentIndexChanged.connect(lambda _i: self._setting("skin", self.p_skin.currentData(), "skin"))
        f.addRow("Skin:", self.p_skin)
        custom = QHBoxLayout()
        self.p_custom = []
        base = s.custom_skin if len(s.custom_skin) == 5 else list(SKINS["Custom"])
        for i, (label, c) in enumerate(zip(("Window", "Panel", "Titles", "Accent", "Text"), base)):
            cb = ColorButton(c, alpha=False)
            cb.setToolTip(label)
            cb.setFixedWidth(40)
            cb.changed.connect(lambda _c: self._custom_skin())
            self.p_custom.append(cb)
            custom.addWidget(cb)
        custom.addStretch(1)
        f.addRow("Custom colours:", custom)
        self.p_night = QCheckBox("Night mode (dark interface)")
        self.p_night.setChecked(s.night_mode)
        self.p_night.toggled.connect(lambda on: self._setting("night_mode", on, "skin"))
        f.addRow(self.p_night)
        self.p_font = _spin(8, 28)
        self.p_font.setValue(s.font_size)
        self.p_font.valueChanged.connect(lambda n: self._setting("font_size", n, "skin"))
        f.addRow("Interface text size:", self.p_font)
        layout_btn = QPushButton("Reset the panel layout")
        layout_btn.clicked.connect(self.reset_layout)
        f.addRow(layout_btn)
        v.addWidget(ui)

        br = QGroupBox("Browser")
        bf = QFormLayout(br)
        self.p_full = QCheckBox("Show the whole chapter (otherwise the verse and its neighbours)")
        self.p_full.setChecked(s.browser_full_chapter)
        self.p_full.toggled.connect(lambda on: self._setting("browser_full_chapter", on, "browser"))
        bf.addRow(self.p_full)
        self.p_alpha = QCheckBox("Sort books alphabetically in Reference")
        self.p_alpha.setChecked(s.alphabetical_books)
        self.p_alpha.toggled.connect(lambda on: self._setting("alphabetical_books", on, "books"))
        bf.addRow(self.p_alpha)
        self.p_bfont = QFontComboBox()
        if s.browser_font:
            self.p_bfont.setCurrentText(s.browser_font)
        self.p_bfont.currentFontChanged.connect(lambda f_: self._setting("browser_font", f_.family(), "browser"))
        bf.addRow("Font:", self.p_bfont)
        v.addWidget(br)

        ai = QGroupBox("Smart search (online help from Claude)")
        af = QFormLayout(ai)
        self.p_ai = QCheckBox("Ask Claude for help with fuzzy queries when online")
        self.p_ai.setChecked(s.ai_enabled)
        self.p_ai.toggled.connect(lambda on: self._setting("ai_enabled", on, "ai"))
        af.addRow(self.p_ai)
        self.p_key = QLineEdit(s.api_key)
        self.p_key.setEchoMode(QLineEdit.Password)
        self.p_key.setPlaceholderText("sk-ant-…  (from console.anthropic.com)")
        self.p_key.editingFinished.connect(lambda: self._setting("api_key", self.p_key.text().strip(), "ai"))
        af.addRow("Anthropic API key:", self.p_key)
        self.p_model = QLineEdit(s.ai_model)
        self.p_model.editingFinished.connect(lambda: self._setting("ai_model", self.p_model.text().strip(), "ai"))
        af.addRow("Model:", self.p_model)
        v.addWidget(ai)

        inst = QGroupBox("Instances")
        inf = QFormLayout(inst)
        inf.addRow(QLabel(f"This is instance {config.PROFILE} of 4. Each instance keeps its own settings, themes and displays."))
        self.p_connected = QCheckBox("Connected: follow what instance 1 shows")
        self.p_connected.setEnabled(config.PROFILE > 1)
        self.p_connected.setChecked(s.connected)
        self.p_connected.toggled.connect(lambda on: self._setting("connected", on, "connected"))
        inf.addRow(self.p_connected)
        row = QHBoxLayout()
        another = QPushButton("Open another instance")
        another.clicked.connect(self.open_instance)
        shortcut = QPushButton("Desktop shortcut to this instance")
        shortcut.clicked.connect(self.make_shortcut)
        row.addWidget(another)
        row.addWidget(shortcut)
        inf.addRow(row)
        v.addWidget(inst)
        v.addStretch(1)
        return w

    def _custom_skin(self) -> None:
        self.settings.custom_skin = [b.color() for b in self.p_custom]
        if self.settings.skin != "Custom":
            self.p_skin.setCurrentIndex(self.p_skin.findData("Custom"))
        else:
            self.settings_changed.emit("skin")

    # ============================================================ Bibles
    def _bibles_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        row = QHBoxLayout()
        row.addWidget(QLabel("Filter:"))
        self.b_filter = QLineEdit()
        self.b_filter.setClearButtonEnabled(True)
        self.b_filter.textChanged.connect(lambda _t: self.fill_bibles())
        row.addWidget(self.b_filter, 1)
        v.addLayout(row)
        self.b_tree = QTreeWidget()
        self.b_tree.setHeaderLabels(["Short", "Full name", "Verses", "Licence", "Where"])
        self.b_tree.setRootIsDecorated(False)
        self.b_tree.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.b_tree.itemDoubleClicked.connect(lambda *_: self.bible_info())
        v.addWidget(self.b_tree, 1)
        buttons = QHBoxLayout()
        for text, tip, slot in (
            ("Install from file…", "Add a translation you are licensed to use (CSV, Zefania XML or JSON)", self.install_bible),
            ("Remove", "Remove an installed translation", self.remove_bible),
            ("Rename…", "Change the short and full name shown in the app", self.rename_bible),
            ("Information", "About this translation", self.bible_info),
            ("Open folder", "Open the folder for your own Bible files", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(user_bible_dir())))),
        ):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            buttons.addWidget(b)
        buttons.addStretch(1)
        v.addLayout(buttons)
        v.addWidget(hint("Smart Bible reads Bibles from CSV (book,chapter,verse,text), Zefania XML and JSON files. "
                         "Only install translations you have the right to use."))
        self.fill_bibles()
        return w

    def _installed(self, bible) -> bool:
        try:
            return Path(bible.source).resolve().parent == user_bible_dir().resolve()
        except (OSError, ValueError):
            return False

    def fill_bibles(self) -> None:
        text = self.b_filter.text().strip().lower()
        self.b_tree.clear()
        for vid in self.library.ids():
            bible = self.library.get(vid)
            short, full = (self.settings.version_names.get(vid) or ["", ""])[:2]
            full = full or bible.name
            if text and text not in f"{vid} {short} {full}".lower():
                continue
            item = QTreeWidgetItem([short or vid, full, f"{len(bible.texts):,}", bible.license or "—", "Installed" if self._installed(bible) else "Built-in"])
            item.setData(0, Qt.UserRole, vid)
            self.b_tree.addTopLevelItem(item)
        self.b_tree.resizeColumnToContents(0)

    def _selected_bible(self):
        item = self.b_tree.currentItem()
        return self.library.get(item.data(0, Qt.UserRole)) if item else None

    def install_bible(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Install Bible", str(Path.home()), "Bibles (*.csv *.xml *.json *.json.gz);;All files (*)")
        if not paths:
            return
        from ..bible import load_file

        added, failed = [], []
        for p in paths:
            try:
                bible = load_file(Path(p))
                if len(bible.texts) < 100:
                    raise ValueError("too few verses found")
                shutil.copy2(p, user_bible_dir() / Path(p).name)
                added.append(bible.id)
            except Exception as exc:
                failed.append(f"{Path(p).name}: {exc}")
        if failed:
            QMessageBox.warning(self, "Install Bible", "Could not install:\n" + "\n".join(failed))
        if added:
            self.reload_bibles.emit()

    def remove_bible(self) -> None:
        bible = self._selected_bible()
        if bible is None:
            return
        if not self._installed(bible):
            QMessageBox.information(self, "Bibles", "Built-in translations cannot be removed.")
            return
        if QMessageBox.question(self, "Bibles", f"Remove {bible.id} — {bible.name}?") != QMessageBox.Yes:
            return
        try:
            os.remove(bible.source)
        except OSError as exc:
            QMessageBox.warning(self, "Bibles", f"Could not remove the file: {exc}")
            return
        self.reload_bibles.emit()

    def rename_bible(self) -> None:
        bible = self._selected_bible()
        if bible is None:
            return
        short, full = (self.settings.version_names.get(bible.id) or ["", ""])[:2]
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Rename {bible.id}")
        form = QFormLayout(dialog)
        e_short = QLineEdit(short or bible.id)
        e_full = QLineEdit(full or bible.name)
        form.addRow("Short name:", e_short)
        form.addRow("Full name:", e_full)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.RestoreDefaults)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        buttons.button(QDialogButtonBox.RestoreDefaults).clicked.connect(lambda: (e_short.setText(bible.id), e_full.setText(bible.name)))
        form.addRow(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        s, f = e_short.text().strip(), e_full.text().strip()
        if (s in ("", bible.id)) and (f in ("", bible.name)):
            self.settings.version_names.pop(bible.id, None)
        else:
            self.settings.version_names[bible.id] = [s if s != bible.id else "", f if f != bible.name else ""]
        self.fill_bibles()
        self.settings_changed.emit("versions")

    def bible_info(self, bible_id: str = "") -> None:
        bible = self.library.get(bible_id) if bible_id else self._selected_bible()
        if bible is None:
            return
        books_n = len({k // 1_000_000 for k in bible.keys})
        short, full = (self.settings.version_names.get(bible.id) or ["", ""])[:2]
        QMessageBox.information(
            self,
            f"{short or bible.id}",
            f"<b>{html.escape(full or bible.name)}</b> ({html.escape(bible.id)})<br><br>"
            f"Licence: {html.escape(bible.license or 'not stated — check you may use it')}<br>"
            f"Books: {books_n} · Verses: {len(bible.texts):,}<br>"
            f"Words of Christ marked: {'yes' if any(chr(0xE000) in t for t in list(bible.texts.values())[23000:24500]) else 'no'}<br>"
            f"File: {html.escape(bible.source or '—')}",
        )
