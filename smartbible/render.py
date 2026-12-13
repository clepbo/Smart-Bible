"""Draw a slide with a theme onto any QPainter (projector, monitor, PNG, NDI).

Sizes in a theme are given for 1080p and scaled to the target height, so the
monitor thumbnail looks exactly like the projector. Text is laid out word by
word so that words of Christ and highlighted words can have their own style.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)

from .bible import WOC_CLOSE, WOC_OPEN
from .presenter import Slide, SlidePart
from .themes import BG_ANIMATION, BG_GRADIENT, BG_PICTURE, BG_TRANSPARENT, BG_VIDEO, REF_HIDDEN, Box, TextStyle, Theme

BASE_HEIGHT = 1080.0
PT_TO_PX = 1.33


def qcolor(value: str) -> QColor:
    """#RRGGBB or #AARRGGBB."""
    c = QColor(value)
    return c if c.isValid() else QColor("#ffffff")


def box_rect(box: Box, w: float, h: float) -> QRectF:
    return QRectF(box.left * w / 100, box.top * h / 100, box.width * w / 100, box.height * h / 100)


# ---------------------------------------------------------------- background


def _adjust_key(t: Theme) -> tuple:
    return (t.enh_brightness, t.enh_contrast, t.enh_saturation, t.enh_gamma, t.enh_red, t.enh_green, t.enh_blue, t.eff_blur)


def needs_adjust(t: Theme) -> bool:
    return any(_adjust_key(t))


def adjust_image(img: QImage, t: Theme) -> QImage:
    """Brightness/contrast/saturation/gamma/RGB and blur, each -10…10 (0 = unchanged)."""
    if not needs_adjust(t) or img.isNull():
        return img
    import numpy as np

    img = img.convertToFormat(QImage.Format_RGBA8888)
    w, h = img.width(), img.height()
    arr = np.frombuffer(img.constBits(), dtype=np.uint8).reshape(h, img.bytesPerLine())[:, : w * 4].reshape(h, w, 4)
    rgb = arr[..., :3].astype(np.float32) / 255.0
    if t.enh_gamma:
        rgb = np.power(rgb, 1.0 / (1.0 + t.enh_gamma / 10.0 * (0.9 if t.enh_gamma < 0 else 1.5)))
    if t.enh_contrast:
        rgb = (rgb - 0.5) * (1.0 + t.enh_contrast / 10.0) + 0.5
    if t.enh_brightness:
        rgb = rgb + t.enh_brightness / 20.0
    if t.enh_saturation:
        grey = rgb.mean(axis=2, keepdims=True)
        rgb = grey + (rgb - grey) * (1.0 + t.enh_saturation / 10.0)
    for i, v in enumerate((t.enh_red, t.enh_green, t.enh_blue)):
        if v:
            rgb[..., i] = rgb[..., i] + v / 20.0
    out = np.empty((h, w, 4), dtype=np.uint8)
    out[..., :3] = np.clip(rgb * 255.0, 0, 255).astype(np.uint8)
    out[..., 3] = arr[..., 3]
    result = QImage(out.data, w, h, w * 4, QImage.Format_RGBA8888).copy()
    if t.eff_blur > 0:
        factor = 1 + t.eff_blur * 2.5
        small = result.scaled(max(1, int(w / factor)), max(1, int(h / factor)), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        result = small.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return result


_ADJUST_FIELDS = ("enh_brightness", "enh_contrast", "enh_saturation", "enh_gamma", "enh_red", "enh_green", "enh_blue", "eff_blur")


@lru_cache(maxsize=8)
def _picture(path: str, adjust: tuple) -> QImage:
    img = QImage(path)
    if img.isNull() or not any(adjust):
        return img
    return adjust_image(img, Theme(**dict(zip(_ADJUST_FIELDS, adjust))))


def picture_for(theme: Theme) -> QImage:
    return _picture(theme.bg_picture, _adjust_key(theme))


def draw_cover(p: QPainter, rect: QRectF, img: QImage) -> None:
    """Fill the rect with the image, cropping the overflow, keeping proportions."""
    scale = max(rect.width() / img.width(), rect.height() / img.height())
    sw, sh = rect.width() / scale, rect.height() / scale
    src = QRectF((img.width() - sw) / 2, (img.height() - sh) / 2, sw, sh)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    p.drawImage(rect, img, src)


def animation_gradient(rect: QRectF, colors: list[str], t: float, speed: float) -> QLinearGradient:
    """Slowly rotating, drifting gradient; ``t`` in seconds."""
    a = t * 0.05 * max(0.1, speed)
    cx, cy = rect.center().x(), rect.center().y()
    r = math.hypot(rect.width(), rect.height()) / 2
    g = QLinearGradient(QPointF(cx - math.cos(a) * r, cy - math.sin(a) * r), QPointF(cx + math.cos(a) * r, cy + math.sin(a) * r))
    cols = colors or ["#000000"]
    n = len(cols)
    shift = (t * 0.02 * speed) % 1.0
    for i, c in enumerate(cols + cols[:1]):
        g.setColorAt(min(1.0, max(0.0, (i / n + shift) % 1.0001)), qcolor(c))
    return g


def draw_background(p: QPainter, rect: QRectF, theme: Theme, t: float = 0.0, video_frame: QImage | None = None) -> None:
    scale = rect.height() / BASE_HEIGHT
    p.save()
    if theme.eff_transparency > 0:
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(rect, Qt.transparent)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.setOpacity(max(0.0, 1.0 - theme.eff_transparency / 10.0))
    if theme.background == BG_TRANSPARENT:
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(rect, Qt.transparent)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
    elif theme.background == BG_GRADIENT:
        a = math.radians(theme.gradient_angle)
        cx, cy = rect.center().x(), rect.center().y()
        dx, dy = math.cos(a) * rect.width() / 2, math.sin(a) * rect.height() / 2
        g = QLinearGradient(QPointF(cx - dx, cy - dy), QPointF(cx + dx, cy + dy))
        g.setColorAt(0, qcolor(theme.bg_color))
        g.setColorAt(1, qcolor(theme.bg_color2))
        p.fillRect(rect, QBrush(g))
    elif theme.background == BG_ANIMATION:
        p.fillRect(rect, QBrush(animation_gradient(rect, theme.animation_colors, t, theme.animation_speed)))
    elif theme.background == BG_PICTURE and theme.bg_picture:
        img = picture_for(theme)
        if img.isNull():
            p.fillRect(rect, qcolor(theme.bg_color))
        else:
            draw_cover(p, rect, img)
    elif theme.background == BG_VIDEO:
        if video_frame is not None and not video_frame.isNull():
            draw_cover(p, rect, adjust_image(video_frame, theme) if needs_adjust(theme) else video_frame)
        else:
            p.fillRect(rect, qcolor(theme.bg_color))
    else:
        p.fillRect(rect, qcolor(theme.bg_color))
    if theme.bg_dim and theme.background in (BG_PICTURE, BG_VIDEO, BG_ANIMATION):
        p.fillRect(rect, QColor(0, 0, 0, int(255 * min(90, theme.bg_dim) / 100)))
    if theme.eff_vignette > 0:
        g = QRadialGradient(rect.center(), math.hypot(rect.width(), rect.height()) / 2)
        g.setColorAt(0.45, QColor(0, 0, 0, 0))
        g.setColorAt(1.0, QColor(0, 0, 0, int(min(255, theme.eff_vignette * 25))))
        p.fillRect(rect, QBrush(g))
    p.setOpacity(1.0)
    if theme.band:
        r = box_rect(theme.band_box, rect.width(), rect.height()).translated(rect.topLeft())
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(theme.band_color))
        radius = theme.band_radius * scale
        p.drawRoundedRect(r, radius, radius)
    if theme.border_thickness > 0:
        bw = theme.border_thickness * scale
        pen = QPen(qcolor(theme.border_color), bw)
        pen.setJoinStyle(Qt.MiterJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        radius = theme.border_radius * scale
        p.setRenderHint(QPainter.Antialiasing)
        p.drawRoundedRect(rect.adjusted(bw / 2, bw / 2, -bw / 2, -bw / 2), radius, radius)
    p.restore()


# ---------------------------------------------------------------- fonts

_WEIGHTS = {
    "Thin": QFont.Thin, "ExtraLight": QFont.ExtraLight, "Light": QFont.Light, "Normal": QFont.Normal,
    "Medium": QFont.Medium, "SemiBold": QFont.DemiBold, "DemiBold": QFont.DemiBold, "Bold": QFont.Bold,
    "ExtraBold": QFont.ExtraBold, "Black": QFont.Black, "Heavy": QFont.Black,
}
_STRETCH = {
    "UltraCondensed": QFont.UltraCondensed, "ExtraCondensed": QFont.ExtraCondensed, "Condensed": QFont.Condensed,
    "SemiCondensed": QFont.SemiCondensed, "Normal": QFont.Unstretched, "SemiExpanded": QFont.SemiExpanded,
    "Expanded": QFont.Expanded, "ExtraExpanded": QFont.ExtraExpanded, "UltraExpanded": QFont.UltraExpanded,
}


def make_font(style: TextStyle, px: float, weight: str = "", italic: str = "") -> QFont:
    font = QFont(style.family)
    font.setPixelSize(max(1, int(px)))
    font.setWeight(_WEIGHTS.get(weight or style.weight, QFont.Normal))
    st = italic or style.style
    if st == "Italic":
        font.setStyle(QFont.StyleItalic)
    elif st == "Oblique":
        font.setStyle(QFont.StyleOblique)
    font.setStretch(_STRETCH.get(style.stretch, QFont.Unstretched))
    return font


# ---------------------------------------------------------------- text layout


@dataclass
class Word:
    text: str
    woc: bool = False
    highlight: bool = False
    small: bool = False  # verse number


_NUM = re.compile(r"^\x02(\d+)\x03$")


def tokenize(text: str, highlight: str = "") -> list[Word]:
    """Split text into words, tracking words-of-Christ markers and the highlighted phrase."""
    plain_chars: list[str] = []
    woc_flags: list[bool] = []
    woc = False
    for ch in text:
        if ch == WOC_OPEN:
            woc = True
            continue
        if ch == WOC_CLOSE:
            woc = False
            continue
        plain_chars.append(ch)
        woc_flags.append(woc)
    plain = "".join(plain_chars)
    hl = [False] * len(plain)
    phrase = highlight.strip().lower()
    if phrase:
        low = plain.lower()
        start = low.find(phrase)
        while start >= 0:
            for i in range(start, start + len(phrase)):
                hl[i] = True
            start = low.find(phrase, start + len(phrase))
    words = []
    for m in re.finditer(r"\S+", plain):
        a, b = m.span()
        token = m.group()
        num = _NUM.match(token)
        if num:
            words.append(Word(num.group(1), small=True))
            continue
        words.append(Word(token, woc=any(woc_flags[a:b]), highlight=any(hl[a:b])))
    return words


def number_token(n: int) -> str:
    """Marker for a small verse number inside slide text."""
    return f"\x02{n}\x03"


@dataclass
class Line:
    words: list[tuple[Word, QFont, float]]  # word, font, width
    width: float


class Layout:
    def __init__(self, words: list[Word], style: TextStyle, theme: Theme, px: float):
        self.base = make_font(style, px)
        self.woc_font = make_font(style, px, theme.woc_weight, theme.woc_style)
        self.small = make_font(style, px * 0.55)
        self.fm = QFontMetricsF(self.base)
        self.space = self.fm.horizontalAdvance(" ")
        self.words = words
        self.px = px

    def font_for(self, w: Word) -> QFont:
        if w.small:
            return self.small
        return self.woc_font if w.woc else self.base

    def wrap(self, width: float) -> list[Line]:
        lines: list[Line] = []
        cur: list[tuple[Word, QFont, float]] = []
        cur_w = 0.0
        for w in self.words:
            font = self.font_for(w)
            ww = QFontMetricsF(font).horizontalAdvance(w.text)
            add = ww + (self.space if cur else 0)
            if cur and cur_w + add > width:
                lines.append(Line(cur, cur_w))
                cur, cur_w = [], 0.0
                add = ww
            cur.append((w, font, ww))
            cur_w += add
        if cur:
            lines.append(Line(cur, cur_w))
        return lines


def fit_layout(words: list[Word], style: TextStyle, theme: Theme, rect: QRectF, max_px: float, min_px: float, spacing: float):
    size = max_px
    while True:
        layout = Layout(words, style, theme, size)
        lines = layout.wrap(rect.width())
        line_h = layout.fm.height() * spacing
        fits = len(lines) * line_h <= rect.height() and all(l.width <= rect.width() + 0.5 for l in lines)
        if fits or size <= min_px:
            return layout, lines, line_h
        size = max(min_px, size * 0.94)


def _decorate(path: QPainterPath, decoration: str, x: float, baseline: float, width: float, fm: QFontMetricsF) -> None:
    if decoration == "Underline":
        path.addRect(QRectF(x, baseline + fm.underlinePos(), width, max(1.0, fm.lineWidth())))
    elif decoration == "Strikethrough":
        path.addRect(QRectF(x, baseline - fm.strikeOutPos(), width, max(1.0, fm.lineWidth())))
    elif decoration == "Overline":
        path.addRect(QRectF(x, baseline - fm.overlinePos(), width, max(1.0, fm.lineWidth())))


def draw_text_block(
    p: QPainter,
    text: str,
    rect: QRectF,
    style: TextStyle,
    theme: Theme,
    scale: float,
    *,
    max_px: float | None = None,
    min_px: float | None = None,
    align: str | None = None,
    valign: str | None = None,
    spacing: float = 1.0,
    highlight: str = "",
    highlight_color: str = "",
    color: str | None = None,
) -> None:
    if not text.strip() or rect.width() < 4 or rect.height() < 4:
        return
    words = tokenize(text, highlight)
    if not words:
        return
    max_px = max_px if max_px is not None else style.max_size * PT_TO_PX * scale
    min_px = min_px if min_px is not None else max(6.0, theme.verse_min_size * scale)
    layout, lines, line_h = fit_layout(words, style, theme, rect, max_px, min(min_px, max_px), spacing)
    fm = layout.fm
    align = align or style.align
    valign = valign or style.valign
    total = len(lines) * line_h
    if valign == "top" or total > rect.height():
        y = rect.top()
    elif valign == "bottom":
        y = rect.bottom() - total
    else:
        y = rect.top() + (rect.height() - total) / 2

    normal, woc_path, small_path = QPainterPath(), QPainterPath(), QPainterPath()
    marks: list[QRectF] = []
    for i, line in enumerate(lines):
        gap = layout.space
        if align == "right":
            x = rect.right() - line.width
        elif align == "center":
            x = rect.left() + (rect.width() - line.width) / 2
        else:
            x = rect.left()
            if align == "justify" and i < len(lines) - 1 and len(line.words) > 1:
                gap = layout.space + (rect.width() - line.width) / (len(line.words) - 1)
        baseline = y + fm.ascent() + (line_h - fm.height()) / 2
        for j, (w, font, ww) in enumerate(line.words):
            target = small_path if w.small else (woc_path if w.woc else normal)
            by = baseline - (fm.ascent() * 0.35 if w.small else 0)
            target.addText(QPointF(x, by), font, w.text)
            deco = theme.woc_decoration if w.woc and theme.woc_decoration != "None" else style.decoration
            if deco != "None" and not w.small:
                span = ww + (gap if j < len(line.words) - 1 else 0)
                _decorate(target, deco, x, baseline, span, QFontMetricsF(font))
            if w.highlight:
                marks.append(QRectF(x - gap * 0.15, y + (line_h - fm.height()) / 2, ww + gap * 0.3, fm.height()))
            x += ww + gap
        y += line_h

    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    if marks and highlight_color:
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(highlight_color))
        for r in marks:
            p.drawRoundedRect(r, r.height() * 0.12, r.height() * 0.12)
    paths = [(normal, color or style.color), (woc_path, theme.woc_color), (small_path, color or style.color)]
    everything = QPainterPath()
    for path, _ in paths:
        everything.addPath(path)
    if style.glow_radius > 0:
        glow = qcolor(style.glow_color)
        radius = style.glow_radius * scale
        steps = 4
        for k in range(steps, 0, -1):
            c = QColor(glow)
            c.setAlphaF(glow.alphaF() * 0.22)
            pen = QPen(c, radius * 2 * k / steps)
            pen.setJoinStyle(Qt.RoundJoin)
            p.strokePath(everything, pen)
    if style.shadow_depth > 0:
        a = math.radians(style.shadow_angle)
        d = style.shadow_depth * scale
        p.fillPath(everything.translated(math.cos(a) * d, -math.sin(a) * d), qcolor(style.shadow_color))
    if style.outline > 0:
        pen = QPen(qcolor(style.outline_color), style.outline * scale * 2)
        pen.setJoinStyle(Qt.RoundJoin)
        p.strokePath(everything, pen)
    for path, c in paths:
        if not path.isEmpty():
            p.fillPath(path, qcolor(c))
    p.restore()


# ---------------------------------------------------------------- slide


def part_text(part: SlidePart, numbers: bool) -> str:
    if part.page_text is not None:
        return part.page_text
    if len(part.verses) > 1:
        return " ".join((number_token(v) + " " if numbers else "") + t for _, v, t in part.verses)
    return part.text


def draw_slide(
    p: QPainter,
    rect: QRectF,
    slide: Slide | None,
    theme: Theme,
    background: bool = True,
    t: float = 0.0,
    video_frame: QImage | None = None,
) -> None:
    """Draw the slide. With ``slide=None`` only the background is drawn (hidden).
    ``background=False`` draws text only (over a video or for keying)."""
    p.save()
    p.translate(rect.topLeft())
    full = QRectF(0, 0, rect.width(), rect.height())
    if background:
        draw_background(p, full, theme, t, video_frame)
    if slide is None or not slide.parts:
        p.restore()
        return
    scale = rect.height() / BASE_HEIGHT
    w, h = rect.width(), rect.height()
    ref_rect = box_rect(theme.reference_box, w, h)
    verse_rect = box_rect(theme.verse_box, w, h)
    hl = slide.highlight
    hl_color = slide.highlight_color
    parts = slide.parts
    n = len(parts)
    show_ref = theme.reference_position != REF_HIDDEN and not slide.merge_reference

    if n == 1:
        part = parts[0]
        if show_ref:
            draw_text_block(p, part.label, ref_rect, theme.reference, theme, scale, min_px=10 * scale)
        body = part_text(part, theme.verse_numbers)
        target = verse_rect
        if slide.merge_reference:
            body = f"{part.label}  {body}"
            target = verse_rect.united(ref_rect) if theme.reference_position != REF_HIDDEN else verse_rect
        draw_text_block(
            p, body, target, theme.verse, theme, scale, spacing=theme.line_spacing,
            highlight=hl, highlight_color=hl_color,
        )
        _draw_footer(p, slide, theme, scale, w, h)
        p.restore()
        return

    # Parallel versions: each gets a version label and its own text cell.
    if show_ref:
        draw_text_block(p, slide.reference_text, ref_rect, theme.reference, theme, scale, min_px=10 * scale)
    gap = 0.02 * (w if theme.parallel_columns else h)
    for i, part in enumerate(parts):
        if theme.parallel_columns:
            cw = (verse_rect.width() - gap * (n - 1)) / n
            cell = QRectF(verse_rect.left() + i * (cw + gap), verse_rect.top(), cw, verse_rect.height())
        else:
            ch = (verse_rect.height() - gap * (n - 1)) / n
            cell = QRectF(verse_rect.left(), verse_rect.top() + i * (ch + gap), verse_rect.width(), ch)
        label_h = min(cell.height() * 0.22, 50 * scale)
        label_align = theme.verse.align if theme.verse.align != "justify" else "left"
        label = part.label if slide.book_per_version else part.version
        draw_text_block(
            p, label, QRectF(cell.left(), cell.top(), cell.width(), label_h), theme.reference, theme, scale,
            max_px=label_h * 0.8, min_px=8 * scale, align=label_align, valign="middle",
        )
        draw_text_block(
            p, part_text(part, theme.verse_numbers), QRectF(cell.left(), cell.top() + label_h, cell.width(), cell.height() - label_h),
            theme.verse, theme, scale, max_px=theme.verse.max_size * PT_TO_PX * scale / max(1.0, n * 0.75),
            min_px=theme.verse_min_size * scale * 0.7, valign="top" if theme.parallel_columns else None,
            spacing=theme.line_spacing, highlight=hl, highlight_color=hl_color,
        )
    _draw_footer(p, slide, theme, scale, w, h)
    p.restore()


def _draw_footer(p: QPainter, slide: Slide, theme: Theme, scale: float, w: float, h: float) -> None:
    """Copyright notice / page indicator along the bottom edge."""
    if not slide.footer:
        return
    rect = QRectF(w * 0.03, h * 0.955, w * 0.94, h * 0.04)
    style = TextStyle(
        family=theme.verse.family, max_size=16, color=theme.verse.color, align="center", valign="middle",
        shadow_depth=1.5, shadow_color="#99000000",
    )
    draw_text_block(p, slide.footer, rect, style, theme, scale, min_px=6 * scale)


def render_image(
    slide: Slide | None, theme: Theme, width: int = 1920, height: int = 1080,
    background: bool = True, t: float = 0.0, video_frame: QImage | None = None,
) -> QImage:
    img = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    draw_slide(p, QRectF(0, 0, width, height), slide, theme, background, t, video_frame)
    p.end()
    return img


__all__ = ["BG_VIDEO", "draw_background", "draw_slide", "render_image", "tokenize", "number_token", "qcolor", "BG_TRANSPARENT"]
