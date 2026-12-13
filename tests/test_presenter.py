"""Tests for the built-in presenter: slides, stepping, freeze, lists, word search, themes, data output."""

import json
from dataclasses import replace
import xml.etree.ElementTree as ET

import pytest

from smartbible.bible import verse_key
from smartbible.dataout import slide_xml, write_text_files
from smartbible.engine import build_engine
from smartbible.lists import AutoPlayTiming, RefList, expand_verses, parse_ini_refs
from smartbible.presenter import Presenter
from smartbible.reference import Reference, parse
from smartbible.themes import Theme, ThemeStore, builtin_themes
from smartbible.wordsearch import WordSearch, WordSearchOptions


@pytest.fixture(scope="module")
def library():
    return build_engine(use_semantic=False).library


@pytest.fixture
def presenter(library):
    return Presenter(library, ["KJV"])


def test_show_single_verse(presenter):
    slide = presenter.show(parse("john 3 16"))
    assert slide.ref.display() == "John 3:16"
    assert slide.parts[0].label == "John 3:16 (KJV)"
    assert slide.parts[0].text.startswith("For God so loved the world")
    assert presenter.history[-1].display() == "John 3:16"


def test_range_steps_through_and_beyond(presenter):
    presenter.show(parse("1 cor 13:4-7"))
    seen = [presenter.live.ref.display()]
    for _ in range(4):
        assert presenter.step(1)
        seen.append(presenter.live.ref.display())
    assert seen == [f"1 Corinthians 13:{v}" for v in (4, 5, 6, 7, 8)]
    assert presenter.step(-1)
    assert presenter.live.ref.display() == "1 Corinthians 13:7"


def test_step_crosses_chapter_and_stops_at_ends(presenter):
    presenter.show(parse("genesis 1 31"))
    assert presenter.step(1)
    assert presenter.live.ref.display() == "Genesis 2:1"
    presenter.show(parse("genesis 1 1"))
    assert not presenter.step(-1)
    presenter.show(parse("revelation 22 21"))
    assert not presenter.step(1)


def test_whole_chapter_starts_at_verse_one(presenter):
    presenter.show(parse("psalm 23"))
    assert presenter.live.ref.display() == "Psalms 23:1"


def test_several_verses_per_slide(presenter):
    presenter.verses_per_slide = 2
    presenter.show(parse("1 cor 13:4-7"))
    assert presenter.live.ref.display() == "1 Corinthians 13:4-5"
    assert len(presenter.live.parts[0].verses) == 2
    presenter.step(1)
    assert presenter.live.ref.display() == "1 Corinthians 13:6-7"
    presenter.step(1)  # leaves the passage, keeps going two at a time
    assert presenter.live.ref.display() == "1 Corinthians 13:8-9"
    presenter.step(-1)
    assert presenter.live.ref.display() == "1 Corinthians 13:6-7"


def test_freeze_keeps_screen_until_unfrozen(presenter):
    presenter.show(parse("john 3 16"))
    assert presenter.toggle_freeze()
    presenter.step(1)
    assert presenter.live.ref.display() == "John 3:16"
    assert presenter.selected_ref().display() == "John 3:17"
    assert not presenter.toggle_freeze()
    assert presenter.live.ref.display() == "John 3:17"


def test_hide_and_freeze_without_live(presenter):
    presenter.show(parse("john 3 16"))
    presenter.hide()
    assert presenter.live is None
    assert not presenter.toggle_freeze()  # nothing to freeze
    presenter.step(1)
    assert presenter.live is None  # stepping while hidden stays hidden


def test_parallel_versions(library):
    p = Presenter(library, ["KJV", "BSB", "NOPE"])
    p.set_versions(["KJV", "BSB", "NOPE"])
    assert p.versions == ["KJV", "BSB"]
    slide = p.show(parse("1 cor 13 4"))
    assert [part.version for part in slide.parts] == ["KJV", "BSB"]
    assert slide.parts[1].text.startswith("Love is patient")


def test_bad_reference_is_ignored(presenter):
    assert presenter.show(Reference(43, 99, 1)) is None


# ---------------------------------------------------------------- lists


def test_reflist_cursor_and_moves():
    lst = RefList()
    a, b, c = parse("jn 3 16"), parse("ps 23"), parse("rom 8 28")
    for r in (a, b, c):
        lst.add(r)
    assert lst.go(1) == a and lst.go(1) == b
    assert lst.move(0, 1) == 1 and lst.items[1] == a
    lst.remove(2)
    assert lst.index == 1 and len(lst.items) == 2
    assert lst.go(5) is None


def test_reflist_json_roundtrip(tmp_path):
    lst = RefList([parse("1 cor 13:4-7"), parse("psalm 23")])
    path = tmp_path / "service.sbprogram"
    lst.save(path, "program", {"timing": {"loop": True}})
    loaded, extra = RefList.load(path)
    assert [r.display() for r in loaded.items] == ["1 Corinthians 13:4-7", "Psalms 23"]
    assert extra["timing"]["loop"] is True
    assert json.loads(path.read_text())["kind"] == "program"


def test_import_bibleshow_lists(tmp_path):
    prg = tmp_path / "salvation.prg"
    prg.write_bytes("\r\n[Programs]\r\nBm0=KJV:44:4:12\r\nBm1=KJV:45:10:10\r\nBm2=\r\n".encode("utf-16"))
    loaded, _ = RefList.load(prg)
    assert [r.display() for r in loaded.items] == ["Acts 4:12", "Romans 10:10"]
    refs = parse_ini_refs("[References]\nRef0=43:4:24\nRef4=51:3:14:17\nRef9=\n")
    assert [r.display() for r in refs] == ["John 4:24", "Colossians 3:14-17"]


def test_autoplay_expand_and_timing(library):
    kjv = library.get("KJV")
    keys = expand_verses([parse("psalm 23"), parse("jn 3 16-17")], kjv)
    assert len(keys) == 8 and keys[0] == verse_key(19, 23, 1) and keys[-1] == verse_key(43, 3, 17)
    t = AutoPlayTiming(base_seconds=4, seconds_per_word=0.5, min_seconds=5, max_seconds=20)
    assert t.duration("Jesus wept.") == 5
    assert t.duration("word " * 100) == 20
    assert t.duration("word " * 10) == 9


# ---------------------------------------------------------------- word search


@pytest.mark.parametrize(
    "query,ref",
    [
        ("Jesus wept", (43, 11, 35)),
        ("M?thus?la", (42, 3, 37)),
        ("<Mara", (2, 15, 23)),
        ("charity suffereth", (46, 13, 4)),
    ],
)
def test_word_search_finds(library, query, ref):
    hits, total = WordSearch(library.get("KJV")).search(query)
    assert verse_key(*ref) in hits and total >= 1


def test_word_search_wildcards_and_options(library):
    ws = WordSearch(library.get("KJV"))
    hits, total = ws.search("Paul * Barnabas")
    assert total >= 5
    endings, _ = ws.search("rim>")
    assert verse_key(1, 10, 14) in endings  # Caphtorim
    nt_only, _ = ws.search("shepherd", WordSearchOptions(book_from=40, book_to=66))
    assert nt_only and all(k >= verse_key(40, 1, 1) for k in nt_only)
    whole, _ = ws.search("sin", WordSearchOptions(whole_words=True))
    part, _ = ws.search("sin")
    assert len(part) > len(whole)
    case, _ = ws.search("LORD", WordSearchOptions(match_case=True))
    nocase, _ = ws.search("LORD")
    assert len(nocase) > len(case)
    assert ws.search("   ")[1] == 0


def test_word_search_ignores_accents(library):
    ws = WordSearch(library.get("KJV"))
    assert ws.search("Jésus wept")[1] == 1


# ---------------------------------------------------------------- themes & data


def test_themes_roundtrip_and_store(tmp_path):
    store = ThemeStore(tmp_path)
    assert "Lower Third" in store.names() and len(builtin_themes()) == len(store.names())
    base = store.get("Royal Purple")
    custom = base.copy(name="Youth Night", verse=replace(base.verse, max_size=60))
    store.save(custom)
    again = ThemeStore(tmp_path)
    t = again.get("Youth Night")
    assert t.verse.max_size == 60 and t.verse_box.width == custom.verse_box.width
    assert again.delete("Youth Night") and "Youth Night" not in again.names()
    (tmp_path / "broken.json").write_text("{not json")
    assert ThemeStore(tmp_path).errors
    assert Theme.from_dict({"name": "X", "unknown_field": 1}).name == "X"


def test_data_output(tmp_path, presenter):
    presenter.set_versions(["KJV", "BSB"])
    slide = presenter.show(parse("john 11 35"))
    write_text_files(tmp_path, slide, tmp_path / "image.png")
    root = ET.parse(tmp_path / "data.xml").getroot()
    assert root.find("Slide/Reference").text == "John 11:35"
    assert root.find("Slide/Text").text == "Jesus wept."
    assert root.find("Slide/Version2").text == "BSB"
    assert (tmp_path / "text.txt").read_text(encoding="utf-8") == "Jesus wept."
    hidden = ET.fromstring(slide_xml(None))
    assert hidden.find("Slide").get("live") == "false"


def test_wildcards_off_and_words_of_christ(library):
    ws = WordSearch(library.get("KJV"))
    on = ws.search("m?thus?lah", WordSearchOptions())[1]
    off = ws.search("m?thus?lah", WordSearchOptions(wildcards=False))[1]
    assert on > 0 and off == 0
    from smartbible.bible import WOC_OPEN, Bible, Library

    lib = Library([])
    lib.bibles["RL"] = Bible("RL", "Red letter", {43011025: f"Jesus said, {WOC_OPEN}I am the resurrection\ue001."}, license="Public domain")
    p = Presenter(lib, ["RL"])
    assert WOC_OPEN in p.show(parse("john 11 25")).parts[0].text
    p.aspect.words_of_christ = False
    p.refresh()
    assert WOC_OPEN not in p.live.parts[0].text
    p.aspect.copyright_notice = True
    p.refresh()
    assert p.live.footer == "Red letter — Public domain"


def test_theme_from_v02_file_is_upgraded():
    t = Theme.from_dict({"name": "Old", "verse_max_size": 50, "font_family": "Arial"})
    assert t.verse.max_size == 50 and t.verse.family == "Arial"
