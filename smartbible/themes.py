"""Slide themes: background, text boxes and fonts. Saved as JSON.

Positions are percentages of the output size, so one theme works at any
resolution. The built-in themes are plain colours and gradients designed for
Smart Bible; operators can add their own pictures as backgrounds.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

BG_COLOR = "color"
BG_GRADIENT = "gradient"
BG_PICTURE = "picture"
BG_TRANSPARENT = "transparent"

REF_TOP = "top"
REF_BOTTOM = "bottom"
REF_HIDDEN = "hidden"


@dataclass
class Box:
    left: float
    top: float
    width: float
    height: float


@dataclass
class Theme:
    name: str = "Classic Black"
    # Background
    background: str = BG_COLOR
    bg_color: str = "#000000"
    bg_color2: str = "#1b2a49"  # gradient end
    gradient_angle: int = 90  # degrees, 90 = top to bottom
    bg_picture: str = ""
    bg_dim: int = 0  # 0-90 % darkening over a picture, keeps text readable
    # Optional band behind the text (lower thirds)
    band: bool = False
    band_color: str = "#cc0b1a33"  # #AARRGGBB
    band_radius: int = 0
    band_box: Box = field(default_factory=lambda: Box(0, 70, 100, 30))
    # Layout
    reference_position: str = REF_TOP
    reference_box: Box = field(default_factory=lambda: Box(5, 4, 90, 10))
    verse_box: Box = field(default_factory=lambda: Box(5, 16, 90, 78))
    parallel_columns: bool = False  # side by side instead of stacked
    # Verse text
    font_family: str = "Segoe UI"
    verse_color: str = "#ffffff"
    verse_max_size: int = 72  # points at 1080p; shrinks to fit
    verse_min_size: int = 18
    verse_bold: bool = False
    verse_italic: bool = False
    verse_align: str = "center"  # left / center / right / justify
    verse_valign: str = "middle"  # top / middle / bottom
    line_spacing: float = 1.1
    # Reference text
    ref_font_family: str = ""  # empty = same as verse
    ref_color: str = "#ffd166"
    ref_max_size: int = 48
    ref_bold: bool = True
    ref_italic: bool = False
    ref_align: str = "center"
    # Effects
    outline: float = 0.0  # px at 1080p
    outline_color: str = "#000000"
    shadow: float = 3.0  # px offset at 1080p, 0 = none
    shadow_color: str = "#aa000000"
    verse_numbers: bool = True  # superscript numbers when a slide has several verses

    # ------------------------------------------------------------ JSON
    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Theme":
        known = {f.name: f for f in fields(cls)}
        values = {}
        for k, v in data.items():
            if k not in known:
                continue
            if k.endswith("_box") and isinstance(v, dict):
                v = Box(**{n: float(v.get(n, 0)) for n in ("left", "top", "width", "height")})
            values[k] = v
        return cls(**values)

    def copy(self, **changes) -> "Theme":
        data = self.to_dict()
        data.update(changes)
        return Theme.from_dict(data)


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9 _-]+", "", name).strip() or "Theme"


def builtin_themes() -> list[Theme]:
    base = Theme()
    lower = dict(
        reference_position=REF_BOTTOM,
        band=True,
        band_box=Box(0, 68, 100, 32),
        reference_box=Box(4, 70, 92, 6),
        verse_box=Box(4, 76.5, 92, 21),
        verse_max_size=54,
        ref_max_size=34,
        verse_align="left",
        ref_align="left",
        verse_valign="top",
        shadow=0,
    )
    return [
        base,
        base.copy(name="Midnight Gradient", background=BG_GRADIENT, bg_color="#0b1a33", bg_color2="#24467a"),
        base.copy(name="Royal Purple", background=BG_GRADIENT, bg_color="#1d0b33", bg_color2="#5a2a82", ref_color="#f4d58d"),
        base.copy(name="Deep Forest", background=BG_GRADIENT, bg_color="#06210f", bg_color2="#1f5a34", ref_color="#e9f5db"),
        base.copy(name="Sunrise", background=BG_GRADIENT, bg_color="#3a0c1e", bg_color2="#c2562b", gradient_angle=120, ref_color="#ffe8a3"),
        base.copy(name="Warm Paper", bg_color="#f4ecd8", verse_color="#2b2118", ref_color="#7a2e12", shadow=0, font_family="Georgia"),
        base.copy(name="Clean White", bg_color="#ffffff", verse_color="#111111", ref_color="#1d4ed8", shadow=0),
        base.copy(name="Lower Third", background=BG_TRANSPARENT, **lower),
        base.copy(name="Lower Third on Green", background=BG_COLOR, bg_color="#00b140", **lower),
        base.copy(
            name="Stage Monitor",
            reference_position=REF_TOP,
            ref_color="#ffd400",
            verse_color="#ffffff",
            verse_align="left",
            verse_max_size=90,
            shadow=0,
            reference_box=Box(3, 2, 94, 9),
            verse_box=Box(3, 12, 94, 86),
        ),
    ]


class ThemeStore:
    """Built-in themes plus the operator's saved ones (user folder)."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self.errors: list[str] = []
        self.themes: dict[str, Theme] = {}
        self.builtin_names = set()
        for t in builtin_themes():
            self.themes[t.name] = t
            self.builtin_names.add(t.name)
        for path in sorted(self.folder.glob("*.json")):
            try:
                theme = Theme.from_dict(json.loads(path.read_text(encoding="utf-8")))
            except Exception as exc:  # a broken file must not stop the app
                self.errors.append(f"{path.name}: {exc}")
                continue
            self.themes[theme.name] = theme

    def names(self) -> list[str]:
        return list(self.themes)

    def get(self, name: str) -> Theme:
        return self.themes.get(name) or next(iter(self.themes.values()))

    def is_builtin(self, name: str) -> bool:
        return name in self.builtin_names and not (self.folder / f"{_slug(name)}.json").exists()

    def save(self, theme: Theme) -> Path:
        path = self.folder / f"{_slug(theme.name)}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(theme.to_dict(), indent=2), encoding="utf-8")
        tmp.replace(path)
        self.themes[theme.name] = theme
        return path

    def delete(self, name: str) -> bool:
        path = self.folder / f"{_slug(name)}.json"
        if path.exists():
            path.unlink()
        if name in self.builtin_names:
            self.themes[name] = next(t for t in builtin_themes() if t.name == name)
            return False
        self.themes.pop(name, None)
        return True
