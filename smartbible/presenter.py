"""What is on screen: the live slide, verse stepping, freeze, and history.

This module has no Qt dependency so it can be tested headless. The display
windows, the monitor, NDI and the data output all render whatever
``Presenter`` says is live.

Terms used here (the same as the buttons in the app):

* **selected**: the passage the operator is working on (shown in the monitor
  when Preview is on).
* **live**: the slide on the projector, or ``None`` when hidden.
* **frozen**: the projector keeps the current slide while the operator moves
  on; unfreezing puts the selected passage on screen.

A slide shows one verse, or several (``verses_per_slide`` or "join short
verses"), or one page of a long verse ("split long verses").
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field, replace

from . import books
from .bible import Library, plain, split_key, verse_key
from .reference import Reference

MAX_PARALLEL = 4
HISTORY_LIMIT = 500


@dataclass(frozen=True)
class SlidePart:
    """One translation's text on a slide."""

    version: str
    label: str  # e.g. "John 3:16 (KJV)"
    text: str
    verses: tuple[tuple[int, int, str], ...] = ()  # (chapter, verse, text) rows
    page_text: str | None = None  # set when a long verse is split into pages


@dataclass(frozen=True)
class Slide:
    ref: Reference
    parts: tuple[SlidePart, ...]
    page: int = 0
    pages: int = 1
    highlight: str = ""
    highlight_color: str = ""
    merge_reference: bool = False
    book_per_version: bool = False
    footer: str = ""  # copyright notice / page indicator

    @property
    def reference_text(self) -> str:
        return self.ref.display()


@dataclass
class Aspect:
    """How passages are cut into slides and labelled (Options → Configure → Aspect)."""

    verses_per_slide: int = 1
    join_short: bool = False
    join_length: int = 160  # characters: keep adding verses while the slide stays this short
    split_long: bool = False
    split_length: int = 280  # characters per page for long verses
    merge_reference: bool = False  # reference in front of the verse text
    append_version: bool = True  # "John 3:16 (KJV)"
    book_per_version: bool = False  # full reference for every parallel version
    highlight_color: str = "#8890ee90"
    words_of_christ: bool = True  # red letters when the Bible marks them
    copyright_notice: bool = False  # show the version's name/copyright at the bottom
    abbreviate_books: bool = False  # "Jn. 3:16" style references


def ref_for_keys(start: int, stop: int) -> Reference:
    b, c, v = split_key(start)
    _, c2, v2 = split_key(stop)
    return Reference(b, c, v, c2, v2)


_BREAKS = [re.compile(r"(?<=[.!?;:])\s+"), re.compile(r"(?<=[,])\s+"), re.compile(r"\s+")]


def split_pages(text: str, limit: int) -> list[str]:
    """Cut a long verse into pages of at most ~limit characters, at the
    strongest break available (sentence, then clause, then word)."""
    text = text.strip()
    if limit <= 0 or len(plain(text)) <= limit:
        return [text]
    pages: list[str] = []
    rest = text
    while len(plain(rest)) > limit:
        cut = -1
        for rx in _BREAKS:
            candidates = [m.end() for m in rx.finditer(rest) if limit * 0.4 <= len(plain(rest[: m.start()])) <= limit]
            if candidates:
                cut = candidates[-1]
                break
        if cut <= 0:
            cut = limit
        pages.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        pages.append(rest)
    return pages


@dataclass
class Presenter:
    library: Library
    versions: list[str] = field(default_factory=lambda: ["KJV"])
    aspect: Aspect = field(default_factory=Aspect)

    selected: int | None = None  # verse key of the first verse on the slide
    page: int = 0  # page within a long verse
    passage: tuple[int, int] | None = None  # (start, stop) keys of the chosen passage
    live: Slide | None = None
    frozen: bool = False
    highlight: str = ""
    history: list[Reference] = field(default_factory=list)
    copyright: dict[str, str] = field(default_factory=dict)  # version -> notice
    _trail: list[tuple[int, int, tuple[int, int] | None]] = field(default_factory=list, repr=False)

    # Back-compatible shortcuts used by older callers and tests.
    @property
    def verses_per_slide(self) -> int:
        return self.aspect.verses_per_slide

    @verses_per_slide.setter
    def verses_per_slide(self, n: int) -> None:
        self.aspect.verses_per_slide = max(1, int(n))

    @property
    def show_version_label(self) -> bool:
        return self.aspect.append_version

    @show_version_label.setter
    def show_version_label(self, on: bool) -> None:
        self.aspect.append_version = bool(on)

    # ------------------------------------------------------------ versions
    def set_versions(self, versions: list[str]) -> None:
        valid = [v for v in dict.fromkeys(versions) if self.library.get(v)]
        if not valid:
            valid = [self.library.any().id]
        self.versions = valid[:MAX_PARALLEL]
        self._refresh_live()

    @property
    def primary(self):
        return self.library.get(self.versions[0]) or self.library.any()

    # ------------------------------------------------------------ selecting
    def select(self, ref: Reference) -> bool:
        """Point at a passage (first verse; whole chapter refs start at verse 1)."""
        bible = self.primary
        start = verse_key(ref.book, ref.chapter, ref.verse or 1)
        if ref.verse is None:
            stop = verse_key(ref.book, ref.chapter, bible.last_verse(ref.book, ref.chapter))
        else:
            stop = verse_key(ref.book, ref.end_chapter or ref.chapter, ref.end_verse or ref.verse)
        i = bisect.bisect_left(bible.keys, start)
        if i >= len(bible.keys):
            return False
        start = bible.keys[i]
        b, c, _ = split_key(start)
        if b != ref.book or c != ref.chapter:
            return False
        self.selected = start
        self.page = 0
        self.passage = (start, max(start, stop))
        self.highlight = ""
        self._trail.clear()
        return True

    def selected_ref(self) -> Reference | None:
        if self.selected is None:
            return None
        return ref_for_keys(*self._slide_span(self.selected))

    def _limit(self, start: int) -> int | None:
        if self.passage and self.passage[0] <= start <= self.passage[1]:
            return self.passage[1]
        return None

    def _len(self, key: int) -> int:
        return len(plain(self.primary.texts.get(key, "")))

    def _slide_span(self, start: int) -> tuple[int, int]:
        """First and last verse key shown on a slide starting at ``start``."""
        keys = self.primary.keys
        i = bisect.bisect_left(keys, start)
        i = min(i, len(keys) - 1)
        book, chapter, _ = split_key(keys[i])
        limit = self._limit(keys[i])
        a = self.aspect
        if a.split_long and self._len(keys[i]) > a.split_length:
            return keys[i], keys[i]
        j = i
        total = self._len(keys[i])
        while j + 1 < len(keys):
            nxt = keys[j + 1]
            b, c, _ = split_key(nxt)
            if (b, c) != (book, chapter) or (limit is not None and nxt > limit):
                break
            if a.join_short:
                if total + self._len(nxt) > a.join_length:
                    break
            elif j + 1 - i >= max(1, a.verses_per_slide):
                break
            if a.split_long and self._len(nxt) > a.split_length:
                break
            total += self._len(nxt)
            j += 1
        return keys[i], keys[j]

    def _prev_start(self, first: int) -> int | None:
        """Start key of the slide before the one starting at ``first``."""
        keys = self.primary.keys
        i = bisect.bisect_left(keys, first) - 1
        if i < 0:
            return None
        book, chapter, _ = split_key(keys[i])
        a = self.aspect
        boundary = self.passage[0] if self.passage and self.passage[0] < first else None
        if a.split_long and self._len(keys[i]) > a.split_length:
            return keys[i]
        total = self._len(keys[i])
        count = 1
        while i - 1 >= 0:
            prev = keys[i - 1]
            b, c, _ = split_key(prev)
            if (b, c) != (book, chapter) or (boundary is not None and prev < boundary <= keys[i]):
                break
            if a.join_short:
                if total + self._len(prev) > a.join_length:
                    break
            elif count >= max(1, a.verses_per_slide):
                break
            if a.split_long and self._len(prev) > a.split_length:
                break
            total += self._len(prev)
            count += 1
            i -= 1
        return keys[i]

    def _pages(self, start: int) -> int:
        first, last = self._slide_span(start)
        if first != last or not self.aspect.split_long:
            return 1
        return len(split_pages(self.primary.texts[first], self.aspect.split_length))

    # ------------------------------------------------------------ slides
    def _label(self, ref: Reference, version: str) -> str:
        text = ref.display()
        if self.aspect.abbreviate_books:
            name, abbr = books.NAMES[ref.book], books.ABBREVIATIONS[ref.book]
            text = text.replace(name, abbr if abbr == name else abbr + ".", 1)
        return text + (f" ({version})" if self.aspect.append_version else "")

    def slide_for(self, start: int, page: int = 0) -> Slide:
        first, last = self._slide_span(start)
        ref = ref_for_keys(first, last)
        pages = self._pages(first)
        page = min(max(0, page), pages - 1)
        parts = []
        for version in self.versions:
            bible = self.library.get(version)
            if bible is None:
                continue
            rows = []
            i = bisect.bisect_left(bible.keys, first)
            while i < len(bible.keys) and bible.keys[i] <= last:
                _, c, v = split_key(bible.keys[i])
                t = bible.texts[bible.keys[i]]
                rows.append((c, v, t if self.aspect.words_of_christ else plain(t)))
                i += 1
            if not rows:
                continue  # verse missing in this translation (e.g. textual variants)
            text = rows[0][2] if len(rows) == 1 else " ".join(f"{v} {t}" for _, v, t in rows)
            page_text = None
            if pages > 1:
                own = split_pages(rows[0][2], self.aspect.split_length)
                # Keep parallel versions in step: same page count, proportional cut.
                if len(own) != pages:
                    own = _even_pages(rows[0][2], pages)
                page_text = own[page]
            parts.append(SlidePart(bible.id, self._label(ref, bible.id), text, tuple(rows), page_text))
        footer = ""
        if self.aspect.copyright_notice:
            notices = [self.copyright.get(p.version) or self._notice(p.version) for p in parts]
            footer = " · ".join(n for n in notices if n)
        if pages > 1:
            footer = (footer + "   " if footer else "") + f"{page + 1}/{pages}"
        return Slide(
            ref,
            tuple(parts),
            page=page,
            pages=pages,
            highlight=self.highlight,
            highlight_color=self.aspect.highlight_color if self.highlight else "",
            merge_reference=self.aspect.merge_reference,
            book_per_version=self.aspect.book_per_version,
            footer=footer,
        )

    def _notice(self, version: str) -> str:
        bible = self.library.get(version)
        if bible is None:
            return ""
        return f"{bible.name}" + (f" — {bible.license}" if bible.license else "")

    def selected_slide(self) -> Slide | None:
        return self.slide_for(self.selected, self.page) if self.selected is not None else None

    # ------------------------------------------------------------ live control
    def show(self, ref: Reference | None = None) -> Slide | None:
        """Put the passage (or the current selection) on screen. Unfreezes."""
        if ref is not None and not self.select(ref):
            return self.live
        if self.selected is None:
            return self.live
        self.frozen = False
        self._go_live()
        return self.live

    def _go_live(self, record: bool = True) -> None:
        self.live = self.slide_for(self.selected, self.page)
        if record and (not self.history or self.history[-1] != self.live.ref):
            self.history.append(self.live.ref)
            del self.history[:-HISTORY_LIMIT]

    def hide(self) -> None:
        self.live = None
        self.frozen = False

    def toggle_freeze(self) -> bool:
        """Freeze keeps the projector as it is while you move on. Returns the new state."""
        if self.frozen:
            self.frozen = False
            if self.live is not None and self.selected is not None:
                self._go_live()
        elif self.live is not None:
            self.frozen = True
        return self.frozen

    def set_highlight(self, words: str) -> None:
        """Emphasise words the operator selected (empty = none)."""
        self.highlight = words.strip()
        self._refresh_live()

    def step(self, direction: int) -> bool:
        """Next (+1) or previous (-1) slide or page. Goes on past the passage
        into the rest of the chapter and book. Returns False at the ends."""
        if self.selected is None:
            return False
        keys = self.primary.keys
        first, last = self._slide_span(self.selected)
        if direction > 0:
            self._trail.append((self.selected, self.page, self.passage))
            del self._trail[:-200]
            if self.page + 1 < self._pages(first):
                self.page += 1
            else:
                i = bisect.bisect_right(keys, last)
                if i >= len(keys):
                    self._trail.pop()
                    return False
                new = keys[i]
                if self.passage and not (self.passage[0] <= new <= self.passage[1]):
                    self.passage = None  # left the chosen passage: free stepping from here
                self.selected, self.page = new, 0
        elif self._trail:
            # Retrace the slides we stepped through, so "back" mirrors "next".
            self.selected, self.page, self.passage = self._trail.pop()
        else:
            if self.page > 0:
                self.page -= 1
            else:
                new = self._prev_start(first)
                if new is None:
                    return False
                if self.passage and not (self.passage[0] <= new <= self.passage[1]):
                    self.passage = None
                self.selected = new
                self.page = self._pages(new) - 1
        self.highlight = ""
        if self.live is not None and not self.frozen:
            self._go_live(record=False)
        return True

    def _refresh_live(self) -> None:
        if self.live is not None and not self.frozen and self.selected is not None:
            self.live = self.slide_for(self.selected, self.page)

    def refresh(self) -> None:
        """Re-render the live slide after a settings change (versions, aspect)."""
        if self.selected is not None:
            self.page = min(self.page, self._pages(self.selected) - 1)
        self._refresh_live()

    def mirror(self, versions: list[str]) -> Slide | None:
        """The live slide in other versions (for extra displays with their own sources)."""
        if self.live is None or self.selected is None:
            return None
        saved = self.versions
        try:
            self.versions = [v for v in versions if self.library.get(v)] or saved
            return replace(self.slide_for(self.selected, self.page), highlight=self.live.highlight, highlight_color=self.live.highlight_color)
        finally:
            self.versions = saved

    def position_label(self) -> str:
        ref = self.selected_ref()
        if ref is None:
            return ""
        return ref.display()


def _even_pages(text: str, n: int) -> list[str]:
    words = text.split()
    size = max(1, -(-len(words) // n))
    pages = [" ".join(words[i : i + size]) for i in range(0, len(words), size)]
    while len(pages) < n:
        pages.append("")
    return pages[:n]
