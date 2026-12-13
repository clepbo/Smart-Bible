"""User settings, saved as JSON in %APPDATA%\\SmartBible\\settings.json
(``settings-2.json`` … for the 2nd-4th profile/instance)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields

from .ai import DEFAULT_MODEL
from .bibleshow import BibleShowSettings
from .engine import user_dir
from .presenter import Aspect

OUTPUT_DISPLAY = "display"  # Smart Bible's own displays (windows, NDI, data files)
OUTPUT_BIBLESHOW = "bibleshow"
OUTPUT_CLIPBOARD = "clipboard"

MAX_DISPLAYS = 4
SOURCE_BIBLE = "bible"
SOURCE_MIRROR = "mirror"

PROFILE = 1  # set from --profile at start-up


@dataclass
class DisplayConfig:
    """One of up to four outputs (Options → Configure → Display)."""

    enabled: bool = False
    source: str = SOURCE_BIBLE  # Bible text, or a mirror of another display
    mirror_of: int = 1
    versions: list[str] = field(default_factory=list)  # empty = the versions chosen in Reference
    theme: str = ""  # empty = the current theme
    window: bool = True
    screen: int = -1  # -1 = automatic (the last screen when there are two or more)
    coverage: str = "full"  # full / custom
    x: int = 0
    y: int = 0
    width: int = 1280
    height: int = 720
    ndi: bool = False
    ndi_name: str = ""
    data: bool = False
    data_folder: str = ""
    data_png: bool = True

    @classmethod
    def from_dict(cls, data: dict) -> "DisplayConfig":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def default_displays() -> list[DisplayConfig]:
    first = DisplayConfig(enabled=True)
    stage = DisplayConfig(theme="Stage Monitor")
    return [first, stage, DisplayConfig(), DisplayConfig()]


@dataclass
class AutoPlayConfig:
    duration: float = 6.0  # base seconds per slide; longer verses stay up longer
    per_word: float = 0.35
    loop: bool = True
    shuffle: bool = False
    transition: str = "Fade"
    transition_ms: int = 900
    theme: str = ""  # empty = current; "RANDOM" = a different theme each slide
    progress: bool = True  # thin progress line on screen
    progress_color: str = "#ccffffff"
    progress_thickness: int = 4  # px at 1080p
    progress_position: str = "bottom"  # top / bottom
    start_playlist: str = ""  # play this playlist when the app starts


@dataclass
class Settings:
    translation: str = "KJV"
    output: str = OUTPUT_DISPLAY
    theme: str = "Midnight Gradient"
    parallel: list[str] = field(default_factory=list)  # extra versions on display 1
    displays: list[DisplayConfig] = field(default_factory=default_displays)
    aspect: Aspect = field(default_factory=Aspect)
    transition: str = "Fade"
    transition_ms: int = 400
    hidden_shows_background: bool = True
    global_hotkeys: bool = True
    autoplay: AutoPlayConfig = field(default_factory=AutoPlayConfig)
    # Preferences
    language: str = "English"
    always_on_top: bool = False
    tooltips: bool = True
    start_with_windows: bool = False
    skin: str = "Blue & Silver"
    night_mode: bool = False
    custom_skin: list[str] = field(default_factory=list)
    browser_full_chapter: bool = True
    browser_font: str = ""
    browser_font_size: int = 13
    alphabetical_books: bool = False
    panels: dict[str, bool] = field(default_factory=dict)  # visible panels
    window_state: str = ""  # saved panel layout (base64)
    window_geometry: str = ""
    connected: bool = False  # profiles 2-4: follow what instance 1 shows
    version_names: dict[str, list[str]] = field(default_factory=dict)  # id -> [short, full] renames
    favorites: list[str] = field(default_factory=list)  # AutoPlay "Favorites" database
    copyright_notices: dict[str, str] = field(default_factory=dict)  # version -> notice (empty = name + licence)
    # Smart search / AI
    ai_enabled: bool = True
    api_key: str = ""
    ai_model: str = DEFAULT_MODEL
    font_size: int = 10  # interface text size (points)
    bibleshow: BibleShowSettings = field(default_factory=BibleShowSettings)

    @staticmethod
    def path():
        suffix = "" if PROFILE <= 1 else f"-{PROFILE}"
        return user_dir() / f"settings{suffix}.json"

    @classmethod
    def from_dict(cls, data: dict) -> "Settings":
        data = _upgrade(dict(data))
        known = {f.name for f in fields(cls)}
        nested = {"bibleshow", "displays", "aspect", "autoplay"}
        values = {k: v for k, v in data.items() if k in known and k not in nested}
        s = cls(**values)
        s.bibleshow = _sub(BibleShowSettings, data.get("bibleshow", {}))
        s.aspect = _sub(Aspect, data.get("aspect", {}))
        s.autoplay = _sub(AutoPlayConfig, data.get("autoplay", {}))
        displays = [DisplayConfig.from_dict(d) for d in data.get("displays", []) if isinstance(d, dict)]
        s.displays = (displays + default_displays()[len(displays):])[:MAX_DISPLAYS]
        s.displays[0].enabled = True
        return s

    @classmethod
    def load(cls) -> "Settings":
        try:
            data = json.loads(cls.path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        try:
            return cls.from_dict(data)
        except (TypeError, ValueError):
            return cls()

    def save(self) -> None:
        tmp = self.path().with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        tmp.replace(self.path())


def _sub(cls, data):
    known = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in (data or {}).items() if k in known})


def _upgrade(data: dict) -> dict:
    """Carry over settings from Smart Bible 0.2."""
    if "displays" not in data and any(k in data for k in ("display_screen", "stage_enabled", "data_output")):
        displays = default_displays()
        d1 = displays[0]
        d1.screen = data.get("display_screen", -1)
        d1.data = data.get("data_output", False)
        d1.data_folder = data.get("data_folder", "")
        d1.data_png = data.get("data_png", True)
        d2 = displays[1]
        d2.enabled = data.get("stage_enabled", False)
        d2.screen = data.get("stage_screen", -1)
        d2.theme = data.get("stage_theme", "Stage Monitor")
        data["displays"] = [asdict(d) for d in displays]
    if "aspect" not in data and ("verses_per_slide" in data or "show_version_label" in data):
        data["aspect"] = {
            "verses_per_slide": data.get("verses_per_slide", 1),
            "append_version": data.get("show_version_label", True),
        }
    if "autoplay" not in data and "autoplay_base" in data:
        data["autoplay"] = {"per_word": data.get("autoplay_per_word", 0.35), "loop": data.get("autoplay_loop", False)}
    return data
