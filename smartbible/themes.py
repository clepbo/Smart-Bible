"""Slide themes: background, layout and text styles. Saved as JSON.

Positions are percentages of the output size, so one theme works at any
resolution. Font sizes are the largest size at 1080p; text shrinks to fit.

The built-in themes are plain colours and gradients designed for Smart Bible.
Operators can use their own pictures and looping videos as backgrounds, and
can import the settings from BibleShow ``.thm`` theme files (the pictures or
videos those refer to must be in the same folder).
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

BG_COLOR = "color"
BG_GRADIENT = "gradient"
BG_ANIMATION = "animation"  # slowly moving four-colour gradient
BG_PICTURE = "picture"
BG_VIDEO = "video"
BG_TRANSPARENT = "transparent"
BACKGROUNDS = [BG_COLOR, BG_GRADIENT, BG_ANIMATION, BG_PICTURE, BG_VIDEO, BG_TRANSPARENT]

REF_TOP = "top"
REF_BOTTOM = "bottom"
REF_HIDDEN = "hidden"

WEIGHTS = ["Thin", "Light", "Normal", "Medium", "SemiBold", "Bold", "ExtraBold", "Black"]
STYLES = ["Normal", "Italic", "Oblique"]
STRETCHES = ["UltraCondensed", "ExtraCondensed", "Condensed", "SemiCondensed", "Normal", "SemiExpanded", "Expanded", "ExtraExpanded", "UltraExpanded"]
DECORATIONS = ["None", "Underline", "Overline", "Strikethrough"]
H_ALIGN = ["left", "center", "right", "justify"]
V_ALIGN = ["top", "middle", "bottom"]


@dataclass
class Box:
    left: float
    top: float
    width: float
    height: float


@dataclass
class TextStyle:
    family: str = "Segoe UI"
    weight: str = "Normal"
    style: str = "Normal"
    stretch: str = "Normal"
    decoration: str = "None"
    max_size: int = 72  # points at 1080p; the text shrinks to fit its box
    color: str = "#ffffff"  # #RRGGBB or #AARRGGBB
    align: str = "center"
    valign: str = "middle"
    outline: float = 0.0  # px at 1080p
    outline_color: str = "#000000"
    shadow_depth: float = 3.0  # px at 1080p, 0 = none
    shadow_angle: float = 315.0  # degrees; 315 = down and to the right
    shadow_color: str = "#aa000000"
    glow_radius: float = 0.0
    glow_color: str = "#000000"

    @classmethod
    def from_dict(cls, data: dict) -> "TextStyle":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def _ref_style() -> TextStyle:
    return TextStyle(weight="Bold", max_size=48, color="#ffd166")


@dataclass
class Theme:
    name: str = "Classic Black"
    # ---- background
    background: str = BG_COLOR
    bg_color: str = "#000000"
    bg_color2: str = "#1b2a49"  # gradient end
    gradient_angle: int = 90  # degrees, 90 = top to bottom
    animation_colors: list[str] = field(default_factory=lambda: ["#6495ed", "#483d8b", "#00008b", "#6262de"])
    animation_speed: float = 3.0  # 1 slow … 10 fast
    bg_picture: str = ""
    bg_video: str = ""
    video_speed: float = 1.0
    bg_dim: int = 0  # 0-90 % darkening, keeps text readable
    # Picture/video adjustments, each -10 … 10 (0 = unchanged)
    enh_brightness: float = 0.0
    enh_contrast: float = 0.0
    enh_saturation: float = 0.0
    enh_gamma: float = 0.0
    enh_red: float = 0.0
    enh_green: float = 0.0
    enh_blue: float = 0.0
    eff_blur: float = 0.0  # 0 … 10
    eff_vignette: float = 0.0  # 0 … 10
    eff_transparency: float = 0.0  # 0 … 10, see-through background (for NDI/keying)
    border_thickness: float = 0.0  # px at 1080p, around the whole slide
    border_radius: float = 0.0
    border_color: str = "#ffffffff"
    # Optional band behind the text (lower thirds)
    band: bool = False
    band_color: str = "#cc0b1a33"
    band_radius: int = 0
    band_box: Box = field(default_factory=lambda: Box(0, 70, 100, 30))
    # ---- layout
    reference_position: str = REF_TOP
    reference_box: Box = field(default_factory=lambda: Box(5, 4, 90, 10))
    verse_box: Box = field(default_factory=lambda: Box(5, 16, 90, 78))
    parallel_columns: bool = False  # side by side instead of stacked
    # ---- text
    reference: TextStyle = field(default_factory=_ref_style)
    verse: TextStyle = field(default_factory=TextStyle)
    verse_min_size: int = 18
    line_spacing: float = 1.1
    verse_numbers: bool = True  # small numbers when a slide has several verses
    # Words of Christ (red-letter Bibles)
    woc_color: str = "#ff6b6b"
    woc_weight: str = ""  # empty = same as verse
    woc_style: str = ""
    woc_decoration: str = "None"

    # ------------------------------------------------------------ JSON
    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Theme":
        data = _upgrade(dict(data))
        known = {f.name for f in fields(cls)}
        values = {}
        for k, v in data.items():
            if k not in known:
                continue
            if k.endswith("_box") and isinstance(v, dict):
                v = Box(**{n: float(v.get(n, 0)) for n in ("left", "top", "width", "height")})
            elif k in ("reference", "verse") and isinstance(v, dict):
                base = _ref_style() if k == "reference" else TextStyle()
                merged = asdict(base)
                merged.update(v)
                v = TextStyle.from_dict(merged)
            values[k] = v
        return cls(**values)

    def copy(self, **changes) -> "Theme":
        data = self.to_dict()
        for k, v in changes.items():
            data[k] = asdict(v) if isinstance(v, (TextStyle, Box)) else v
        return Theme.from_dict(data)

    @property
    def is_moving(self) -> bool:
        """Needs continuous repainting (animation or video)."""
        return self.background in (BG_ANIMATION, BG_VIDEO)


def _upgrade(data: dict) -> dict:
    """Read themes saved by Smart Bible 0.2 (flat text fields)."""
    flat_verse = {
        "font_family": "family", "verse_color": "color", "verse_max_size": "max_size",
        "verse_align": "align", "verse_valign": "valign", "outline": "outline",
        "outline_color": "outline_color", "shadow": "shadow_depth", "shadow_color": "shadow_color",
    }
    flat_ref = {"ref_color": "color", "ref_max_size": "max_size", "ref_align": "align", "ref_font_family": "family"}
    if any(k in data for k in flat_verse) and "verse" not in data:
        verse = {new: data.pop(old) for old, new in flat_verse.items() if old in data}
        if data.pop("verse_bold", False):
            verse["weight"] = "Bold"
        if data.pop("verse_italic", False):
            verse["style"] = "Italic"
        data["verse"] = verse
        ref = {new: data.pop(old) for old, new in flat_ref.items() if old in data and data[old] != ""}
        ref["weight"] = "Bold" if data.pop("ref_bold", True) else "Normal"
        if data.pop("ref_italic", False):
            ref["style"] = "Italic"
        for k in ("outline", "outline_color", "shadow_depth", "shadow_color"):
            if k in verse:
                ref[k] = verse[k]
        ref.setdefault("family", verse.get("family", "Segoe UI"))
        data["reference"] = ref
    return data


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9 _-]+", "", name).strip() or "Theme"


def builtin_themes() -> list[Theme]:
    base = Theme()

    def styled(theme: Theme, **text) -> Theme:
        verse = asdict(theme.verse)
        ref = asdict(theme.reference)
        for k, v in text.items():
            target, _, attr = k.partition("_")
            (verse if target == "v" else ref)[attr] = v
        return theme.copy(verse=verse, reference=ref)

    lower = dict(
        reference_position=REF_BOTTOM,
        band=True,
        band_box=Box(0, 68, 100, 32),
        reference_box=Box(4, 70, 92, 6),
        verse_box=Box(4, 76.5, 92, 21),
    )
    lower_text = dict(v_max_size=54, r_max_size=34, v_align="left", r_align="left", v_valign="top", v_shadow_depth=0, r_shadow_depth=0)
    return [
        base,
        base.copy(name="Midnight Gradient", background=BG_GRADIENT, bg_color="#0b1a33", bg_color2="#24467a"),
        styled(base.copy(name="Royal Purple", background=BG_GRADIENT, bg_color="#1d0b33", bg_color2="#5a2a82"), r_color="#f4d58d"),
        styled(base.copy(name="Deep Forest", background=BG_GRADIENT, bg_color="#06210f", bg_color2="#1f5a34"), r_color="#e9f5db"),
        styled(base.copy(name="Sunrise", background=BG_GRADIENT, bg_color="#3a0c1e", bg_color2="#c2562b", gradient_angle=120), r_color="#ffe8a3"),
        styled(base.copy(name="Ocean Motion", background=BG_ANIMATION, animation_colors=["#0b3d91", "#1b6ca8", "#0a2342", "#2c7da0"], animation_speed=2), r_color="#bde0fe", v_glow_radius=6, v_glow_color="#66000000"),
        styled(base.copy(name="Ember Motion", background=BG_ANIMATION, animation_colors=["#3d0c02", "#9a3412", "#1c0a00", "#c2410c"], animation_speed=2), r_color="#fde68a"),
        styled(base.copy(name="Warm Paper", bg_color="#f4ecd8", border_thickness=6, border_color="#ff7a2e12"), v_color="#2b2118", r_color="#7a2e12", v_shadow_depth=0, r_shadow_depth=0, v_family="Georgia", r_family="Georgia"),
        styled(base.copy(name="Clean White", bg_color="#ffffff"), v_color="#111111", r_color="#1d4ed8", v_shadow_depth=0, r_shadow_depth=0),
        styled(base.copy(name="Bold Outline", background=BG_GRADIENT, bg_color="#111827", bg_color2="#374151"), v_weight="Bold", v_outline=2.5, r_outline=2, v_shadow_depth=0, r_color="#facc15"),
        styled(base.copy(name="Lower Third", background=BG_TRANSPARENT, **lower), **lower_text),
        styled(base.copy(name="Lower Third on Green", background=BG_COLOR, bg_color="#00b140", **lower), **lower_text),
        styled(
            base.copy(name="Stage Monitor", reference_box=Box(3, 2, 94, 9), verse_box=Box(3, 12, 94, 86)),
            r_color="#ffd400", v_align="left", v_max_size=90, v_shadow_depth=0, r_shadow_depth=0,
        ),
    ]


# ---------------------------------------------------------------- BibleShow .thm import

_THM_BG = {"Color": BG_COLOR, "Picture": BG_PICTURE, "Video": BG_VIDEO, "Animation": BG_ANIMATION, "Transparent": BG_TRANSPARENT, "Gradient": BG_GRADIENT}


def _argb(value: str) -> str:
    """#AARRGGBB -> #RRGGBB when opaque, else keep alpha."""
    v = value.strip()
    if re.fullmatch(r"#[0-9A-Fa-f]{8}", v):
        return "#" + v[3:] if v[1:3].upper() == "FF" else v
    return v


def _thm_style(get, prefix: str, base: TextStyle) -> TextStyle:
    s = asdict(base)
    pairs = {
        "FntFamily": ("family", str), "FntWeight": ("weight", str), "FntStyle": ("style", str),
        "FntStretch": ("stretch", str), "Decoration": ("decoration", str), "FntMaxSize": ("max_size", lambda x: int(float(x))),
        "FntColor": ("color", _argb), "AlignHoriz": ("align", lambda x: x.lower()), "AlignVert": ("valign", lambda x: x.lower()),
        "OutlineThick": ("outline", float), "OutlineColor": ("outline_color", _argb), "ShadowDepth": ("shadow_depth", float),
        "ShadowAngle": ("shadow_angle", float), "ShadowColor": ("shadow_color", _argb), "GlowRadius": ("glow_radius", float),
        "GlowColor": ("glow_color", _argb),
    }
    for key, (attr, conv) in pairs.items():
        raw = get(prefix + key)
        if raw not in (None, ""):
            try:
                s[attr] = conv(raw)
            except ValueError:
                pass
    if s["align"] not in H_ALIGN:
        s["align"] = "center"
    if s["valign"] not in V_ALIGN:
        s["valign"] = "middle"
    return TextStyle.from_dict(s)


def import_thm(path: Path) -> Theme:
    raw = path.read_bytes()
    text = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8-sig", errors="replace")
    values: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line and not line.strip().startswith("["):
            k, _, v = line.partition("=")
            values[k.strip()] = v.strip()
    get = values.get

    def num(key: str, default: float = 0.0) -> float:
        try:
            return float(get(key, default))
        except ValueError:
            return default

    folder = path.parent
    background = _THM_BG.get(get("Background", "Color"), BG_COLOR)
    theme = Theme(
        name=path.stem,
        background=background,
        bg_color=_argb(get("BgColor", "#000000")),
        bg_picture=str(folder / get("BgPicPath")) if get("BgPicPath") else "",
        bg_video=str(folder / get("BgVidPath")) if get("BgVidPath") else "",
        video_speed=max(0.25, num("BgVidSpeed", 1)),
        border_thickness=num("BgBorderThick"),
        border_radius=num("BgBorderRadius") * 10,
        border_color=_argb(get("BgBorderColor", "#ffffffff")),
        enh_brightness=num("BgEnhBrightness"), enh_contrast=num("BgEnhContrast"), enh_saturation=num("BgEnhSaturation"),
        enh_gamma=num("BgEnhGamma"), enh_red=num("BgEnhRed"), enh_green=num("BgEnhGreen"), enh_blue=num("BgEnhBlue"),
        eff_blur=num("BgEffBlur"), eff_vignette=num("BgEffVignette"), eff_transparency=num("BgEffTransparency"),
        reference_box=Box(num("ReferenceLeft", 5), num("ReferenceTop", 4), num("ReferenceWidth", 90), num("ReferenceHeight", 10)),
        verse_box=Box(num("VerseLeft", 5), num("VerseTop", 16), num("VerseWidth", 90), num("VerseHeight", 78)),
        reference=_thm_style(get, "Ref", _ref_style()),
        verse=_thm_style(get, "Ver", TextStyle()),
        woc_weight=get("WocFntWeight", ""),
        woc_style=get("WocFntStyle", ""),
        woc_decoration=get("WocDecoration", "None"),
    )
    colors = [_argb(get(f"BgAniColor{i}")) for i in range(1, 5) if get(f"BgAniColor{i}")]
    if colors:
        theme.animation_colors = colors
        theme.animation_speed = num("BgAniSpeed", 3)
    if theme.reference_box.top > theme.verse_box.top:
        theme.reference_position = REF_BOTTOM
    return theme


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

    def path_for(self, name: str) -> Path:
        return self.folder / f"{_slug(name)}.json"

    def save(self, theme: Theme) -> Path:
        path = self.path_for(theme.name)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(theme.to_dict(), indent=2), encoding="utf-8")
        tmp.replace(path)
        self.themes[theme.name] = theme
        return path

    def rename(self, old: str, new: str) -> bool:
        if old not in self.themes or new in self.themes or not new.strip():
            return False
        theme = self.themes[old].copy(name=new)
        self.save(theme)
        if old not in self.builtin_names:
            self.delete(old)
        return True

    def delete(self, name: str) -> bool:
        """Delete a saved theme. Built-in themes are reset instead. Returns True if it is gone."""
        path = self.path_for(name)
        if path.exists():
            path.unlink()
        if name in self.builtin_names:
            self.themes[name] = next(t for t in builtin_themes() if t.name == name)
            return False
        self.themes.pop(name, None)
        return True

    def import_file(self, path: Path) -> Theme:
        if path.suffix.lower() == ".thm":
            theme = import_thm(path)
        else:
            theme = Theme.from_dict(json.loads(path.read_text(encoding="utf-8")))
        self.save(theme)
        return theme
