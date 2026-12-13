"""Program lists (a service's prepared references) and auto-play verse lists.

Saved as small JSON files. Program and verse lists exported by BibleShow
(``.prg`` / ``.vls``, UTF-16 INI text such as ``Bm0=KJV:44:4:12`` or
``Ref0=43:4:24``) can be imported, so an existing service plan carries over.
"""

from __future__ import annotations

import bisect
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import reference
from .bible import Bible, split_key, verse_key
from .reference import Reference

PROGRAM_SUFFIX = ".sbprogram"
AUTOPLAY_SUFFIX = ".sbautoplay"


def ref_to_text(ref: Reference) -> str:
    return ref.display()


def ref_from_text(text: str) -> Reference | None:
    return reference.parse(text)


@dataclass
class RefList:
    """An ordered list of references with a cursor (used by Program and AutoPlay)."""

    items: list[Reference] = field(default_factory=list)
    index: int = -1

    def add(self, ref: Reference, at: int | None = None) -> int:
        if at is None or not 0 <= at <= len(self.items):
            at = len(self.items)
        self.items.insert(at, ref)
        return at

    def remove(self, i: int) -> None:
        if 0 <= i < len(self.items):
            del self.items[i]
            if self.index >= len(self.items):
                self.index = len(self.items) - 1

    def move(self, i: int, delta: int) -> int:
        j = i + delta
        if not (0 <= i < len(self.items) and 0 <= j < len(self.items)):
            return i
        self.items[i], self.items[j] = self.items[j], self.items[i]
        return j

    def clear(self) -> None:
        self.items.clear()
        self.index = -1

    def go(self, delta: int) -> Reference | None:
        """Move the cursor forward/back and return the reference there."""
        if not self.items:
            return None
        j = self.index + delta
        if not 0 <= j < len(self.items):
            return None
        self.index = j
        return self.items[j]

    # ------------------------------------------------------------ files
    def to_json(self, kind: str, extra: dict | None = None) -> str:
        data = {"kind": kind, "version": 1, "references": [ref_to_text(r) for r in self.items]}
        if extra:
            data.update(extra)
        return json.dumps(data, indent=2)

    def save(self, path: Path, kind: str, extra: dict | None = None) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(self.to_json(kind, extra), encoding="utf-8")
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path) -> tuple["RefList", dict]:
        """Load our JSON lists or BibleShow .prg/.vls files. Returns (list, extra data)."""
        raw = path.read_bytes()
        text = _decode(raw)
        stripped = text.lstrip()
        if stripped.startswith("{"):
            data = json.loads(stripped)
            refs = [r for r in (ref_from_text(t) for t in data.get("references", [])) if r]
            return cls(refs), data
        return cls(parse_ini_refs(text)), {}


def _decode(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if raw[:2] and raw[1:2] == b"\x00":
        return raw.decode("utf-16-le")
    return raw.decode("utf-8-sig", errors="replace")


_INI_LINE = re.compile(r"^\s*(?:Bm|Ref)\d+\s*=\s*(?:([A-Za-z][A-Za-z0-9_\-]*):)?(\d+):(\d+):(\d+)(?::(\d+))?\s*$")


def parse_ini_refs(text: str) -> list[Reference]:
    """Read ``Bm0=KJV:44:4:12`` / ``Ref0=43:4:24`` / ``Ref4=51:3:14:17`` lines."""
    refs = []
    for line in text.splitlines():
        m = _INI_LINE.match(line)
        if not m:
            continue
        b, c, v = int(m.group(2)), int(m.group(3)), int(m.group(4))
        if not 1 <= b <= 66 or c < 1 or v < 1:
            continue
        end = int(m.group(5)) if m.group(5) else v
        refs.append(Reference(b, c, v, c, max(v, end)))
    return refs


# ---------------------------------------------------------------- auto-play


@dataclass
class AutoPlayTiming:
    """How long each slide stays up: a base time plus reading time per word."""

    base_seconds: float = 4.0
    seconds_per_word: float = 0.35
    min_seconds: float = 5.0
    max_seconds: float = 40.0
    loop: bool = False

    def duration(self, text: str) -> float:
        words = len(text.split())
        return max(self.min_seconds, min(self.max_seconds, self.base_seconds + words * self.seconds_per_word))


def expand_verses(refs: list[Reference], bible: Bible) -> list[int]:
    """Every verse key covered by the references, in order (whole chapters included)."""
    out: list[int] = []
    for ref in refs:
        if ref.verse is None:
            last = bible.last_verse(ref.book, ref.chapter)
            out += [verse_key(ref.book, ref.chapter, v) for v in range(1, last + 1) if bible.has(ref.book, ref.chapter, v)]
            continue
        start = verse_key(ref.book, ref.chapter, ref.verse)
        stop = verse_key(ref.book, ref.end_chapter or ref.chapter, ref.end_verse or ref.verse)
        out += _range_keys(bible, start, stop)
    return out


def _range_keys(bible: Bible, start: int, stop: int) -> list[int]:
    i = bisect.bisect_left(bible.keys, start)
    j = bisect.bisect_right(bible.keys, stop)
    return bible.keys[i:j]


def key_ref(key: int) -> Reference:
    b, c, v = split_key(key)
    return Reference(b, c, v, c, v)
