"""What is on screen: the live slide, verse stepping, freeze, and history.

This module has no Qt dependency so it can be tested headless. The display
window, the monitor and the data output all render whatever ``Presenter``
says is live.

Terms used here (the same as the buttons in the app):

* **selected**: the passage the operator is working on (shown in the monitor
  when Preview is on).
* **live**: the slide on the projector, or ``None`` when hidden.
* **frozen**: the projector keeps the current slide while the operator moves
  on; unfreezing puts the selected passage on screen.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field

from . import books
from .bible import Library, split_key, verse_key
from .reference import Reference

MAX_PARALLEL = 4
HISTORY_LIMIT = 500


@dataclass(frozen=True)
class SlidePart:
    """One translation's text on a slide."""

    version: str
    label: str  # e.g. "John 3:16 KJV"
    text: str
    verses: tuple[tuple[int, int, str], ...] = ()  # (chapter, verse, text) rows


@dataclass(frozen=True)
class Slide:
    ref: Reference
    parts: tuple[SlidePart, ...]

    @property
    def reference_text(self) -> str:
        return self.ref.display()


def ref_for_keys(start: int, stop: int) -> Reference:
    b, c, v = split_key(start)
    _, c2, v2 = split_key(stop)
    return Reference(b, c, v, c2, v2)


@dataclass
class Presenter:
    library: Library
    versions: list[str] = field(default_factory=lambda: ["KJV"])
    verses_per_slide: int = 1
    show_version_label: bool = True

    selected: int | None = None  # verse key of the first verse on the slide
    passage: tuple[int, int] | None = None  # (start, stop) keys of the chosen passage
    live: Slide | None = None
    frozen: bool = False
    history: list[Reference] = field(default_factory=list)

    # ------------------------------------------------------------ versions
    def set_versions(self, versions: list[str]) -> None:
        valid = [v for v in versions if self.library.get(v)]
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
        if split_key(start)[0] != ref.book:
            return False
        self.selected = start
        self.passage = (start, max(start, stop))
        return True

    def selected_ref(self) -> Reference | None:
        if self.selected is None:
            return None
        return ref_for_keys(*self._slide_span(self.selected))

    def _slide_span(self, start: int) -> tuple[int, int]:
        """First and last verse key shown on a slide starting at ``start``."""
        keys = self.primary.keys
        i = bisect.bisect_left(keys, start)
        n = max(1, self.verses_per_slide)
        book, chapter, _ = split_key(start)
        j = i
        limit = self.passage[1] if self.passage and self.passage[0] <= start <= self.passage[1] else None
        while j + 1 < len(keys) and j + 1 - i < n:
            b, c, _ = split_key(keys[j + 1])
            if (b, c) != (book, chapter) or (limit is not None and keys[j + 1] > limit):
                break
            j += 1
        return keys[i], keys[j]

    # ------------------------------------------------------------ slides
    def slide_for(self, start: int) -> Slide:
        first, last = self._slide_span(start)
        ref = ref_for_keys(first, last)
        parts = []
        for version in self.versions:
            bible = self.library.get(version)
            if bible is None:
                continue
            rows = []
            i = bisect.bisect_left(bible.keys, first)
            while i < len(bible.keys) and bible.keys[i] <= last:
                _, c, v = split_key(bible.keys[i])
                rows.append((c, v, bible.texts[bible.keys[i]]))
                i += 1
            if not rows:
                continue  # verse missing in this translation (e.g. textual variants)
            if len(rows) == 1:
                text = rows[0][2]
            else:
                text = " ".join(f"{v} {t}" for _, v, t in rows)
            label = ref.display() + (f" {bible.id}" if self.show_version_label else "")
            parts.append(SlidePart(bible.id, label, text, tuple(rows)))
        return Slide(ref, tuple(parts))

    def selected_slide(self) -> Slide | None:
        return self.slide_for(self.selected) if self.selected is not None else None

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
        self.live = self.slide_for(self.selected)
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

    def step(self, direction: int) -> bool:
        """Next (+1) or previous (-1) slide. Goes on past the passage into the
        rest of the chapter and book, like turning pages. Returns False at the
        ends of the Bible."""
        if self.selected is None:
            return False
        keys = self.primary.keys
        first, last = self._slide_span(self.selected)
        if direction > 0:
            i = bisect.bisect_right(keys, last)
            if i >= len(keys):
                return False
            new = keys[i]
        else:
            i = bisect.bisect_left(keys, first) - 1
            if i < 0:
                return False
            new = keys[i]
            # Step back a whole slide when several verses are shown at once.
            book, chapter, _ = split_key(new)
            for _ in range(max(1, self.verses_per_slide) - 1):
                if i - 1 < 0:
                    break
                b, c, _ = split_key(keys[i - 1])
                if (b, c) != (book, chapter) or (self.passage and keys[i - 1] < self.passage[0] <= new):
                    break
                i -= 1
            new = keys[i]
        if self.passage and not (self.passage[0] <= new <= self.passage[1]):
            self.passage = None  # left the chosen passage: free stepping from here
        self.selected = new
        if self.live is not None and not self.frozen:
            self._go_live(record=False)
        return True

    def _refresh_live(self) -> None:
        if self.live is not None and not self.frozen and self.selected is not None:
            self.live = self.slide_for(self.selected)

    def refresh(self) -> None:
        """Re-render the live slide after a settings change (versions, verses per slide)."""
        self._refresh_live()

    def position_label(self) -> str:
        if self.selected is None:
            return ""
        ref = self.selected_ref()
        return f"{books.NAMES[ref.book]} {ref.chapter}:{ref.verse}" + (
            f"-{ref.end_verse}" if ref.end_verse and ref.end_verse != ref.verse else ""
        )
