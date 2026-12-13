"""Entry point for the packaged Windows app (PyInstaller) and `python smartbible_app.py`.

`SmartBible.exe --self-test report.json` runs a few offline searches without
opening a window and writes the results to report.json (used by CI).
"""

import importlib
import json
import sys


def self_test(report_path: str) -> int:
    from smartbible.engine import build_engine

    engine = build_engine()
    engine.warm_up()
    checks = {
        "john 3 16": "John 3:16",
        "the prodigal son": "Luke 15:11-32",
        "love is patient": "1 Corinthians 13:4-7",
        "God has good plans for my future": "Jeremiah 29:11",
    }
    report = {"semantic_ready": bool(engine.semantic and engine.semantic.ready), "queries": {}}
    ok = report["semantic_ready"]
    for query, expected in checks.items():
        top = [r.ref.display() for r in engine.search(query)[:5]]
        report["queries"][query] = top
        ok = ok and expected in top
    # Built-in presenter: put a verse up, step, and render it to an image.
    try:
        from PySide6.QtGui import QGuiApplication

        from smartbible.presenter import Presenter
        from smartbible.reference import parse
        from smartbible.render import render_image
        from smartbible.themes import builtin_themes

        app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
        presenter = Presenter(engine.library, ["KJV"])
        presenter.show(parse("1 cor 13:4-7"))
        presenter.step(1)
        image = render_image(presenter.live, builtin_themes()[1], 640, 360)
        report["presenter"] = presenter.live.ref.display()
        presenter_ok = report["presenter"] == "1 Corinthians 13:5" and not image.isNull()
        # The interface and AutoPlay's topical list are bundled.
        importlib.import_module("smartbible.gui.window")
        from smartbible.engine import app_root

        topics = json.loads((app_root() / "data" / "topics.json").read_text(encoding="utf-8"))["topics"]
        report["topics"] = len(topics)
        presenter_ok = presenter_ok and len(topics) > 20
        del app
    except Exception as exc:  # report, don't crash
        report["presenter"] = f"error: {exc}"
        presenter_ok = False
    ok = ok and presenter_ok
    report["ok"] = ok
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
        sys.exit(self_test(sys.argv[2]))
    from smartbible.ui import main

    sys.exit(main())
