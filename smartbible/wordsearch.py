"""Exact word/phrase search in one translation, with wildcards.

Wildcards:
    ?      any one letter         m?thus?la    -> Methuselah, Mathusala
    *      any run of text        Paul * Barnabas -> "Paul and Barnabas", ...
    <abc   word starting abc      <Mara        -> Marah, Maranatha
    abc>   word ending abc        rim>         -> Caphtorim, Abarim

Accents are ignored by default, so typing without diacritics still matches.
This is the operator's "find the exact words" tool; the smart search box
handles meaning and fuzzy quotes.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .bible import Bible, split_key

OLD_TESTAMENT = (1, 39)
NEW_TESTAMENT = (40, 66)


def fold(text: str) -> str:
    """Remove accents (é -> e) without changing the string length much."""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


@dataclass
class WordSearchOptions:
    whole_words: bool = False
    match_case: bool = False
    ignore_accents: bool = True
    wildcards: bool = True  # ? * < > have their special meaning
    book_from: int = 1
    book_to: int = 66


def compile_pattern(query: str, options: WordSearchOptions) -> re.Pattern | None:
    query = query.strip()
    if not query:
        return None
    if options.ignore_accents:
        query = fold(query)
    pattern = ""
    gap = False  # a lone "*" between words: anything may come between them
    if not options.wildcards:
        rx = r"\W+".join(re.escape(t) for t in query.split())
        if options.whole_words:
            rx = r"\b" + rx + r"\b"
        return re.compile(rx, 0 if options.match_case else re.IGNORECASE)
    for token in query.split():
        if token == "*":
            gap = True
            continue
        starts = token.startswith("<")
        ends = token.endswith(">")
        core = token.strip("<>")
        if not core:
            continue
        rx = ""
        for ch in core:
            if ch == "?":
                rx += r"\w"
            elif ch == "*":
                rx += r"\w*"
            else:
                rx += re.escape(ch)
        if starts:
            rx = r"\b" + rx + r"\w*"
        if ends:
            rx = r"\w*" + rx + r"\b"
        if options.whole_words:
            rx = (r"\b" if not rx.startswith(r"\b") else "") + rx + (r"\b" if not rx.endswith(r"\b") else "")
        if pattern:
            pattern += r"\b.*?\b" if gap else r"\W+"
        pattern += rx
        gap = False
    if not pattern:
        return None
    flags = 0 if options.match_case else re.IGNORECASE
    return re.compile(pattern, flags)


class WordSearch:
    def __init__(self, bible: Bible):
        self.bible = bible
        self._folded: dict[int, str] | None = None

    def _texts(self, ignore_accents: bool) -> dict[int, str]:
        if not ignore_accents:
            return self.bible.texts
        if self._folded is None:
            self._folded = {k: fold(t) for k, t in self.bible.texts.items()}
        return self._folded

    def search(self, query: str, options: WordSearchOptions | None = None, limit: int = 2000) -> tuple[list[int], int]:
        """Matching verse keys (in Bible order, at most ``limit``) and the total count."""
        options = options or WordSearchOptions()
        rx = compile_pattern(query, options)
        if rx is None:
            return [], 0
        lo, hi = sorted((options.book_from, options.book_to))
        hits: list[int] = []
        total = 0
        texts = self._texts(options.ignore_accents)
        for key in self.bible.keys:
            book = split_key(key)[0]
            if book < lo:
                continue
            if book > hi:
                break
            if rx.search(texts[key]):
                total += 1
                if len(hits) < limit:
                    hits.append(key)
        return hits, total

    def highlight_spans(self, query: str, key: int, options: WordSearchOptions | None = None) -> list[tuple[int, int]]:
        """Character spans in the verse text that match, for bolding in the UI."""
        options = options or WordSearchOptions()
        rx = compile_pattern(query, options)
        if rx is None:
            return []
        text = self._texts(options.ignore_accents)[key]
        return [m.span() for m in rx.finditer(text) if m.end() > m.start()]
