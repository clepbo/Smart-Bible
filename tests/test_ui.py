"""Headless smoke test of the main window (Qt offscreen platform)."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from smartbible.config import Settings
    from smartbible.ui import MainWindow

    settings = Settings()
    settings.ai_enabled = False
    w = MainWindow(settings)
    w.show()
    for _ in range(2000):
        if w.presenter is not None:
            break
        app.processEvents()
        QtWidgets.QApplication.instance().thread().msleep(5)
    assert w.presenter is not None
    yield w
    w.close()


def test_search_show_step_hide(window, app):
    window.search.setText("love is patient")
    window._run_search()
    window.show_current()
    assert window.presenter.live.ref.display() == "1 Corinthians 13:4"
    assert window.monitor.badge == "LIVE"
    window.step(1)
    assert window.presenter.live.ref.display() == "1 Corinthians 13:5"
    window.freeze_btn.toggle()
    assert window.monitor.badge == "FROZEN"
    window.hide_live()
    assert window.presenter.live is None and window.monitor.badge == "HIDDEN"
    assert [r.display() for r in window.history_list.items] == ["1 Corinthians 13:4-7"]


def test_program_and_preview(window, app):
    from smartbible.reference import parse

    window.search.setText("jn 3 16")
    window._run_search()
    window.program_add()
    window.search.setText("psalm 23")
    window._run_search()
    window.program_add()
    window.program_go(1)
    assert window.presenter.live.ref.display() == "John 3:16"
    window.program_go(1)
    assert window.presenter.live.ref.display() == "Psalms 23:1"
    window.show_ref(parse("rom 8 28"), go_live=False)  # Shift+Enter: load only
    assert window.monitor.badge == "PREVIEW"
    assert window.presenter.live.ref.display() == "Psalms 23:1"


def test_data_output_files(window, app, tmp_path):
    from smartbible.reference import parse

    window.settings.data_output = True
    window.settings.data_folder = str(tmp_path / "out")
    window.show_ref(parse("john 11 35"))
    assert "Jesus wept." in (tmp_path / "out" / "data.xml").read_text(encoding="utf-8")
    assert (tmp_path / "out" / "image.png").stat().st_size > 1000
