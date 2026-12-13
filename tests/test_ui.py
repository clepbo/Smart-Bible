"""Headless tests of the main window (Qt offscreen platform)."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _make(app, tmp_path, monkeypatch, configure=None):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from smartbible.config import Settings
    from smartbible.ui import MainWindow

    settings = Settings()
    settings.ai_enabled = False
    if configure:
        configure(settings)
    w = MainWindow(settings)
    w.show()
    for _ in range(4000):
        if w.presenter is not None:
            break
        app.processEvents()
        QtWidgets.QApplication.instance().thread().msleep(5)
    assert w.presenter is not None
    return w


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    w = _make(app, tmp_path, monkeypatch)
    yield w
    w.close()


def test_smart_search_show_step_freeze_hide(window):
    window.search.setText("love is patient")
    window._run_search()
    window.show_current()
    assert window.presenter.live.ref.display() == "1 Corinthians 13:4"
    assert window.monitor.badge == "LIVE"
    window.step(1)
    assert window.presenter.live.ref.display() == "1 Corinthians 13:5"
    window.show_freeze()  # F10 while live = freeze
    assert window.monitor.badge == "FROZEN"
    window.hide_live()
    assert window.presenter.live is None and window.monitor.badge == "HIDDEN"
    assert [r.display() for r in window.presenter.history] == ["1 Corinthians 13:4"]


def test_bibleshow_style_live_follows_selection(window):
    from smartbible.reference import parse

    window.reference.ref_edit.setText("mk 16 15")
    window.reference.view_typed()
    assert window.presenter.live is None  # viewing does not show
    window.show_freeze()
    assert window.presenter.live.ref.display() == "Mark 16:15"
    window.view(parse("mark 16 16"))  # while showing, the selection goes on screen
    assert window.presenter.live.ref.display() == "Mark 16:16"
    window.show_freeze()  # freeze
    window.view(parse("john 3 16"))
    assert window.presenter.live.ref.display() == "Mark 16:16"
    window.show_freeze()  # unfreeze shows the new selection
    assert window.presenter.live.ref.display() == "John 3:16"
    window.show_hide()  # Enter switches show/hide
    assert window.presenter.live is None


def test_program_and_preview(window):
    from smartbible.reference import parse

    window.view(parse("jn 3 16"))
    window.program_add()
    window.view(parse("psalm 23"))
    window.program_add()
    window.program_go(1)
    assert window.presenter.live.ref.display() == "John 3:16"
    window.program_go(1)
    assert window.presenter.live.ref.display() == "Psalms 23:1"
    window.show_ref(parse("rom 8 28"), go_live=False)  # load only
    assert window.monitor.badge == "PREVIEW"


def test_word_search_fills_browser(window):
    window.word.query.setText("Jesus wept")
    window.run_word_search()
    assert window.word.found.text().startswith("Found: 1")
    assert window.presenter.selected_ref().display() == "John 11:35"
    assert "Jesus wept" in window.browser.view.toPlainText()


def test_parallel_versions_and_theme_edit(window):
    from PySide6.QtCore import Qt

    from smartbible.reference import parse

    item = window.reference.versions.item(1)
    item.setCheckState(Qt.Checked)
    window.show_ref(parse("john 3 16"))
    assert len(window.presenter.live.parts) == 2
    window.options._theme_edit("verse.color", "#ffff00")
    assert window.options.modified
    assert window.outputs.content[0][1].verse.color == "#ffff00"
    window.options.save_theme()
    assert window.themes.get(window.settings.theme).verse.color == "#ffff00"


def test_autoplay_topic(window):
    from smartbible.gui.panels import DB_TOPICS

    window._autoplay_database(DB_TOPICS, "Peace")
    assert window.verselist.items[0].display() == "John 14:27"
    window.autoplay_toggle()
    assert window.ap_running and window.presenter.live.ref.display() == "John 14:27"
    window.autoplay_skip(1)
    assert window.presenter.live.ref.display() == "Philippians 4:6"
    window.hide_live()
    assert not window.ap_running and window.presenter.live is None


def test_displays_mirror_and_data_output(app, tmp_path, monkeypatch):
    from smartbible.reference import parse

    def configure(s):
        s.displays[0].window = False
        s.displays[0].data = True
        s.displays[0].data_folder = str(tmp_path / "out1")
        d2 = s.displays[1]
        d2.enabled, d2.window, d2.versions = True, False, ["BSB"]
        d2.data, d2.data_folder = True, str(tmp_path / "out2")
        d3 = s.displays[2]
        d3.enabled, d3.window, d3.source, d3.mirror_of = True, False, "mirror", 2

    w = _make(app, tmp_path, monkeypatch, configure)
    try:
        w.show_ref(parse("john 11 35"))
        assert "Jesus wept." in (tmp_path / "out1" / "data.xml").read_text(encoding="utf-8")
        assert (tmp_path / "out1" / "image.png").stat().st_size > 1000
        assert "<Version>BSB</Version>" in (tmp_path / "out2" / "data.xml").read_text(encoding="utf-8")
        assert w.outputs.content[2][0] is w.outputs.content[1][0]
        assert [w.outputs.state(i) for i in range(4)] == ["live", "live", "live", "off"]
    finally:
        w.close()
