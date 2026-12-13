"""Draw a slide with a theme onto any QPainter (projector, monitor, PNG).

Sizes in a theme are given for 1080p and scaled to the target height, so the
monitor thumbnail looks exactly like the projector.
"""

from __future__ import annotations

import math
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
)

from .presenter import Slide, SlidePart
from .themes import BG_GRADIENT, BG_PICTURE, BG_TRANSPARENT, REF_HIDDEN, Box, Theme

BASE_HEIGHT = 1080.0


def qcolor(value: str) -> QColor:
    """#RRGGBB or #AARRGGBB."""
    c = QColor(value)
    return c if c.isValid() else QColor("#ffffff")


@lru_cache(maxsize=8)
def _picture(path: str) -> QImage:
    return QImage(path)


def box_rect(box: Box, w: float, h: float) -> QRectF:
    return QRectF(box.left * w / 100, box.top * h / 100, box.width * w / 100, box.height * h / 100)


# ---------------------------------------------------------------- background


def draw_background(p: QPainter, rect: QRectF, theme: Theme) -> None:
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
    elif theme.background == BG_PICTURE and theme.bg_picture:
        img = _picture(theme.bg_picture)
        if img.isNull():
            p.fillRect(rect, qcolor(theme.bg_color))
        else:
            # Cover: fill the slide, crop the overflow, keep proportions.
            scale = max(rect.width() / img.width(), rect.height() / img.height())
            sw, sh = rect.width() / scale, rect.height() / scale
            src = QRectF((img.width() - sw) / 2, (img.height() - sh) / 2, sw, sh)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(rect, img, src)
        if theme.bg_dim:
            p.fillRect(rect, QColor(0, 0, 0, int(255 * min(90, theme.bg_dim) / 100)))
    else:
        p.fillRect(rect, qcolor(theme.bg_color))
    if theme.band:
        r = box_rect(theme.band_box, rect.width(), rect.height()).translated(rect.topLeft())
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(theme.band_color))
        radius = theme.band_radius * rect.height() / BASE_HEIGHT
        p.drawRoundedRect(r, radius, radius)


# ---------------------------------------------------------------- text


def wrap(text: str, fm: QFontMetricsF, width: float) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split():
            trial = f"{line} {word}" if line else word
            if fm.horizontalAdvance(trial) <= width or not line:
                line = trial
            else:
                lines.append(line)
                line = word
        lines.append(line)
    return lines


def fit_font(text: str, family: str, bold: bool, italic: bool, rect: QRectF, max_pt: float, min_pt: float, spacing: float):
    """Largest font (<= max) whose wrapped text fits the box. Returns (font, lines, line_height)."""
    size = max_pt
    while True:
        font = QFont(family)
        font.setPixelSize(max(1, int(size)))
        font.setBold(bold)
        font.setItalic(italic)
        fm = QFontMetricsF(font)
        lines = wrap(text, fm, rect.width())
        line_h = fm.height() * spacing
        if (len(lines) * line_h <= rect.height() and all(fm.horizontalAdvance(l) <= rect.width() for l in lines)) or size <= min_pt:
            return font, lines, line_h
        size = max(min_pt, size * 0.94)


def draw_text_block(
    p: QPainter,
    text: str,
    rect: QRectF,
    *,
    family: str,
    color: str,
    max_px: float,
    min_px: float,
    bold: bool,
    italic: bool,
    align: str,
    valign: str,
    spacing: float,
    outline: float,
    outline_color: str,
    shadow: float,
    shadow_color: str,
) -> None:
    if not text.strip() or rect.width() < 4 or rect.height() < 4:
        return
    font, lines, line_h = fit_font(text, family, bold, italic, rect, max_px, min_px, spacing)
    fm = QFontMetricsF(font)
    total = len(lines) * line_h
    if valign == "top":
        y = rect.top()
    elif valign == "bottom":
        y = rect.bottom() - total
    else:
        y = rect.top() + (rect.height() - total) / 2
    y = max(y, rect.top()) if total <= rect.height() else rect.top()
    path = QPainterPath()
    for i, line in enumerate(lines):
        width = fm.horizontalAdvance(line)
        if align == "left" or (align == "justify" and i == len(lines) - 1):
            x = rect.left()
        elif align == "right":
            x = rect.right() - width
        elif align == "justify" and len(line.split()) > 1:
            words = line.split()
            gap = (rect.width() - sum(fm.horizontalAdvance(w) for w in words)) / (len(words) - 1)
            x = rect.left()
            for w in words:
                path.addText(QPointF(x, y + fm.ascent() + (line_h - fm.height()) / 2), font, w)
                x += fm.horizontalAdvance(w) + gap
            y += line_h
            continue
        else:
            x = rect.left() + (rect.width() - width) / 2
        path.addText(QPointF(x, y + fm.ascent() + (line_h - fm.height()) / 2), font, line)
        y += line_h
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setClipRect(rect.adjusted(-max_px, -max_px, max_px, max_px))
    if shadow > 0:
        p.fillPath(path.translated(shadow, shadow), qcolor(shadow_color))
    if outline > 0:
        pen = QPen(qcolor(outline_color), outline * 2)
        pen.setJoinStyle(Qt.RoundJoin)
        p.strokePath(path, pen)
    p.fillPath(path, qcolor(color))
    p.restore()


# ---------------------------------------------------------------- slide


def _part_text(part: SlidePart, theme: Theme) -> str:
    if len(part.verses) > 1 and theme.verse_numbers:
        return " ".join(f"{_superscript(v)}{t}" for _, v, t in part.verses)
    if len(part.verses) > 1:
        return " ".join(t for _, _, t in part.verses)
    return part.text


_SUP = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")


def _superscript(n: int) -> str:
    return str(n).translate(_SUP) + " "


def draw_slide(p: QPainter, rect: QRectF, slide: Slide | None, theme: Theme, background: bool = True) -> None:
    """Draw the slide. With ``slide=None`` only the background is drawn (hidden)."""
    p.save()
    p.translate(rect.topLeft())
    full = QRectF(0, 0, rect.width(), rect.height())
    if background:
        draw_background(p, full, theme)
    if slide is None or not slide.parts:
        p.restore()
        return
    scale = rect.height() / BASE_HEIGHT
    w, h = rect.width(), rect.height()
    ref_rect = box_rect(theme.reference_box, w, h)
    verse_rect = box_rect(theme.verse_box, w, h)
    ref_family = theme.ref_font_family or theme.font_family
    common = dict(
        outline=theme.outline * scale,
        outline_color=theme.outline_color,
        shadow=theme.shadow * scale,
        shadow_color=theme.shadow_color,
    )
    parts = slide.parts
    n = len(parts)
    if n == 1:
        if theme.reference_position != REF_HIDDEN:
            draw_text_block(
                p, parts[0].label, ref_rect, family=ref_family, color=theme.ref_color,
                max_px=theme.ref_max_size * scale * 1.33, min_px=10 * scale, bold=theme.ref_bold,
                italic=theme.ref_italic, align=theme.ref_align, valign="middle", spacing=1.0, **common,
            )
        draw_text_block(
            p, _part_text(parts[0], theme), verse_rect, family=theme.font_family, color=theme.verse_color,
            max_px=theme.verse_max_size * scale * 1.33, min_px=theme.verse_min_size * scale,
            bold=theme.verse_bold, italic=theme.verse_italic, align=theme.verse_align,
            valign=theme.verse_valign, spacing=theme.line_spacing, **common,
        )
        p.restore()
        return

    # Parallel versions: each gets its own label + text cell, sharing one font size
    # cap so they look balanced. The reference box shows the passage once.
    if theme.reference_position != REF_HIDDEN:
        draw_text_block(
            p, slide.reference_text, ref_rect, family=ref_family, color=theme.ref_color,
            max_px=theme.ref_max_size * scale * 1.33, min_px=10 * scale, bold=theme.ref_bold,
            italic=theme.ref_italic, align=theme.ref_align, valign="middle", spacing=1.0, **common,
        )
    gap = 0.02 * (w if theme.parallel_columns else h)
    for i, part in enumerate(parts):
        if theme.parallel_columns:
            cw = (verse_rect.width() - gap * (n - 1)) / n
            cell = QRectF(verse_rect.left() + i * (cw + gap), verse_rect.top(), cw, verse_rect.height())
        else:
            ch = (verse_rect.height() - gap * (n - 1)) / n
            cell = QRectF(verse_rect.left(), verse_rect.top() + i * (ch + gap), verse_rect.width(), ch)
        label_h = min(cell.height() * 0.22, 50 * scale)
        draw_text_block(
            p, part.version, QRectF(cell.left(), cell.top(), cell.width(), label_h), family=ref_family,
            color=theme.ref_color, max_px=label_h * 0.8, min_px=8 * scale, bold=True, italic=False,
            align=theme.verse_align if theme.verse_align != "justify" else "left", valign="middle", spacing=1.0, **common,
        )
        draw_text_block(
            p, _part_text(part, theme), QRectF(cell.left(), cell.top() + label_h, cell.width(), cell.height() - label_h),
            family=theme.font_family, color=theme.verse_color,
            max_px=theme.verse_max_size * scale * 1.33 / max(1.0, n * 0.75), min_px=theme.verse_min_size * scale * 0.7,
            bold=theme.verse_bold, italic=theme.verse_italic, align=theme.verse_align, valign="top",
            spacing=theme.line_spacing, **common,
        )
    p.restore()


def render_image(slide: Slide | None, theme: Theme, width: int = 1920, height: int = 1080) -> QImage:
    img = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    draw_slide(p, QRectF(0, 0, width, height), slide, theme)
    p.end()
    return img
