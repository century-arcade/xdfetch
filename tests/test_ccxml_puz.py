"""Crossword Compiler XML (ccxml) and Across Lite (puz), in the shapes Arkadium's feeds serve."""

import datetime as dt
import struct

import pytest
from synthetic import CCXML, CCXML_XD, FOUR_PUZ_XD, four_puz, puz, puz_scramble, puz_section

from xdfetch import convert
from xdfetch.convert import ccxml, uclick
from xdfetch.convert import puz as puz_converter

DAY = dt.date(2026, 10, 9)
TITLE_IS_DATE = {"title": "date"}


def ctx(day=DAY, params=TITLE_IS_DATE):
    return convert.Context("arkmini", day, "f", params=params)


# --- sniffing ---


def test_sniff():
    assert ccxml.sniff(CCXML)
    assert puz_converter.sniff(four_puz())
    assert not uclick.sniff(CCXML)  # its <crossword> is nested in <crossword-compiler>
    assert convert.detect(CCXML) == "ccxml"
    assert convert.detect(four_puz()) == "puz"
    assert not ccxml.sniff(b'{"data": {"crossword": [], "rectangular-puzzle": 1}}')  # XML only


# --- ccxml ---


def test_ccxml_fixture():
    fmt, p = convert.convert(CCXML, ctx())
    assert fmt == "ccxml"
    assert p.tricky == []
    assert p.check() == []
    assert p.to_xd() == CCXML_XD


def test_house_style_end_to_end_with_a_date_title():
    """The whole house style on one date-titled puzzle (`title=date`): the title is the date,
    typography flattened, mojibake repaired, HTML turned into xd markup, the copyright mark
    spaced, a circle lowercase, a rebus keyed, a missing clue written [XXX], notes last."""
    raw = CCXML.decode()
    for old, new in [
        ("<title>Mini Crossword</title>", "<title>Batch 7</title>"),
        ("<creator>Ann Setter</creator>", "<creator>Puzzle by Ann&#160;Setter</creator>"),
        ("<copyright>©Arkadium</copyright>", "<copyright>©2026  Arkadium</copyright>"),
        ("<description></description>", "<description>A note…  with\nspaces</description>"),
        ('<cell x="2" y="1" solution="H"', '<cell x="2" y="1" solution="H" background-shape="circle"'),
        ('<cell x="4" y="1" solution="P"', '<cell x="4" y="1" solution="PS"'),
        (">Small jump<", "><b>Small</b>&#160;jump<"),
        (">Herb <i>sometimes</i> dried<", ">Herb<i> </i>“sage”<"),
        (">Mash<", ">Mash cafÃ©<"),
        (">“Drag” a trailer’s load<", "><sup>2</sup>nd drag<"),
        ('<clue word="3" number="2" format="4">Eye</clue>', ""),
    ]:
        assert old in raw, old
        raw = raw.replace(old, new)
    _, p = convert.convert(raw.encode(), ctx())
    assert p.review == ["D2: no clue in the file"]
    assert p.check() == []
    assert p.to_xd() == (
        "Title: October 9, 2026\n"
        "Author: Ann Setter\n"
        "Copyright: © 2026  Arkadium\n"  # a run of spaces is kept as received (xdlint XD210)
        "Date: 2026-10-09\n"
        "Special: circle\n"
        "Rebus: 1=PS\n"
        "\n\n"
        "#hO1\nSAGE\nPULP\nALE#\n"
        "\n\n"
        "A1. {*Small*} jump ~ HOPS\n"
        'A4. Herb "sage" ~ SAGE\n'
        "A5. Mash café ~ PULP\n"
        "A6. Pub pour ~ ALE\n"
        "\n"
        "D1. {^2^}nd drag ~ HAUL\n"
        "D2. [XXX] ~ OGLE\n"
        "D3. Energy... ~ PSEP\n"
        "D4. Resort ~ SPA\n"
        "\n\n"
        "A note...  with spaces\n"
    )


def test_ccxml_title_without_the_date_param():
    _, p = convert.convert(CCXML, ctx(params={}))
    assert p.headers["Title"] == "Mini Crossword"
    _, p = convert.convert(CCXML.replace(b"<title>Mini Crossword</title>", b"<title></title>"), ctx(params={}))
    assert p.headers["Title"] == "October 9, 2026"


def test_bar_between_letters_is_tricky():
    raw = CCXML.replace(b'<cell x="2" y="2" solution="A"', b'<cell x="2" y="2" solution="A" left-bar="true"')
    _, p = convert.convert(raw, ctx())
    assert p.tricky == ["cell (2, 2): a left-bar between two letters, not carried"]


def test_dropped_clue_is_tricky_and_placeholdered():
    """A file can drop a clue and leave its number on the end of the clue before."""
    raw = CCXML.replace(b'<clue word="5" number="4" format="4">Herb <i>sometimes</i> dried</clue>', b"")
    raw = raw.replace(b"Small jump</clue>", b"Small jump 4</clue>")
    _, p = convert.convert(raw, ctx())
    assert p.tricky == ["A4: no clue in the file; its number is on the end of A1"]
    assert p.review == p.tricky
    assert "A4. [XXX] ~ SAGE" in p.to_xd()


def test_byline_from_creator_line():
    raw = CCXML.replace(b"<creator>Ann Setter</creator>", b"<creator>Sunday Crossword by Ann Setter</creator>")
    _, p = convert.convert(raw, ctx())
    assert p.headers["Author"] == "Ann Setter"


def test_circles_and_rebus():
    raw = CCXML.replace(b'<cell x="2" y="1" solution="H"', b'<cell x="2" y="1" solution="H" background-shape="circle"')
    raw = raw.replace(b'<cell x="4" y="1" solution="P"', b'<cell x="4" y="1" solution="PS"')
    _, p = convert.convert(raw, ctx())
    assert p.grid[0] == "#hO1"
    assert p.headers["Special"] == "circle"
    assert p.headers["Rebus"] == "1=PS"
    assert "A1. Small jump ~ HOPS" in p.to_xd()
    assert "D3. Energy... ~ PSEP" in p.to_xd()


def test_unknown_cell_attributes_and_wrong_way_word():
    raw = CCXML.replace(b'<cell x="3" y="1" solution="O"', b'<cell x="3" y="1" solution="O" hint="true"')
    raw = raw.replace(b'<word id="2" x="2" y="1-4"/>', b'<word id="2" x="2-4" y="1"/>')
    _, p = convert.convert(raw, ctx())
    assert "cell (3, 1): attributes xd can't carry (hint)" in p.tricky
    assert "D1: its word runs the other way" in p.review


def _child_cells(raw: bytes, word: bytes, squares: list[tuple[int, int]]) -> bytes:
    """`word` (its x/y form) rewritten to list its squares as child <cells>."""
    wid = word.split(b'"')[1]
    kids = b"".join(b'<cells x="%d" y="%d"/>' % xy for xy in squares)
    return raw.replace(word, b'<word id="' + wid + b'">' + kids + b"</word>")


def test_word_squares_as_child_cells():
    """Some .jpz files list a word's squares as child elements instead of x/y ranges."""
    raw = _child_cells(CCXML, b'<word id="1" x="2-4" y="1"/>', [(2, 1), (3, 1), (4, 1)])
    raw = _child_cells(raw, b'<word id="2" x="2" y="1-4"/>', [(2, 1), (2, 2), (2, 3), (2, 4)])
    ranges = b'<word id="3"><cell x="3" y="1-2"/><cell x="3" y="3-4"/></word>'  # <cell>, and ranges in it
    raw = raw.replace(b'<word id="3" x="3" y="1-4"/>', ranges)
    assert b'x="2-4" y="1"' not in raw
    assert convert.convert(raw, ctx())[1].to_xd() == CCXML_XD


@pytest.mark.parametrize(
    ("squares", "error"),
    [
        ([(2, 1), (3, 1), (3, 2)], "isn't a straight run"),  # turns a corner
        ([(4, 1), (3, 1), (2, 1)], "isn't a straight run"),  # backwards
        ([(2, 1), (4, 1)], "isn't a straight run"),  # skips a square
        ([(2, 3), (2, 2), (2, 1)], "isn't a straight run"),  # bottom to top
        ([(2, 1)], "has 1 square"),
        ([], "word without cells"),
    ],
)
def test_child_cells_word_that_isnt_a_slot(squares, error):
    raw = _child_cells(CCXML, b'<word id="1" x="2-4" y="1"/>', squares)
    with pytest.raises(convert.ConvertError, match=error):
        ccxml.convert(raw, ctx())


def test_child_cells_beside_one_of_x_and_y():
    raw = CCXML.replace(b'<word id="1" x="2-4" y="1"/>', b'<word id="1" y="1"><cells x="2-4" y="1"/></word>')
    assert convert.convert(raw, ctx())[1].to_xd() == CCXML_XD


@pytest.mark.parametrize("word", [b'<word id="99" x="2" y="1"/>', b'<word id="99" x="1-4" y="1"/>'])
def test_a_word_no_clue_uses_isnt_checked(word):
    raw = CCXML.replace(b"<clues ", word + b"<clues ", 1)
    assert convert.convert(raw, ctx())[1].to_xd() == CCXML_XD


def test_word_over_a_block_is_refused():
    raw = CCXML.replace(b'<word id="1" x="2-4" y="1"/>', b'<word id="1" x="1-4" y="1"/>')
    with pytest.raises(convert.ConvertError, match="over blocks or off the grid"):
        ccxml.convert(raw, ctx())


def test_build_takes_a_document_from_elsewhere():
    """What a plugin reading another rendering of the same document hands to build()."""
    doc = ccxml.read(CCXML)
    doc["record"] = {"date": "2026-10-09"}
    doc["lost"] = ["A1: clue markup (b) out of place"]
    p = ccxml.build(doc, ctx(day=dt.date(2026, 10, 10)))
    assert p.tricky == [
        "A1: clue markup (b) out of place",
        "the feed dates this puzzle 2026-10-09, filed as 2026-10-10",
    ]
    del doc["record"], doc["lost"]
    assert ccxml.build(doc, ctx()).to_xd() == CCXML_XD


@pytest.mark.parametrize(
    "raw",
    [
        b'<?xml version="1.0"?><crossword-compiler><rectangular-puzzle/></crossword-compiler>',
        b'<?xml version="1.0"?><crossword-compiler><rectangular-puzzle><crossword/></rectangular-puzzle>'
        b"</crossword-compiler>",
        CCXML.replace(b'<cell x="1" y="1" type="block"/>', b""),
        CCXML.replace(b'<cell x="1" y="1" type="block"/>', b'<cell x="1" y="1" type="void"/>'),
    ],
)
def test_not_a_crossword(raw):
    with pytest.raises(convert.ConvertError):
        ccxml.convert(raw, convert.Context("arkmini", DAY, "f"))


# --- puz ---


def test_puz_fixture():
    fmt, p = convert.convert(four_puz(), ctx())
    assert fmt == "puz"
    assert p.tricky == []
    assert p.check() == []
    assert p.to_xd() == FOUR_PUZ_XD


def test_puz_title_without_the_date_param():
    _, p = convert.convert(four_puz(), ctx(params={}))
    assert p.headers["Title"] == "Mini 101"


def test_puz_rebus_and_circles():
    n = 16
    grbs = bytes(2 if i == 3 else 0 for i in range(n))  # square 3 is rebus entry 1
    gext = bytes(0x80 if i == 1 else 0 for i in range(n))
    extra = puz_section(b"GRBS", grbs) + puz_section(b"RTBL", b" 1:PS;") + puz_section(b"GEXT", gext)
    _, p = convert.convert(four_puz(extra), ctx())
    assert p.grid[0] == "#hO1"
    assert p.headers["Rebus"] == "1=PS"
    assert p.headers["Special"] == "circle"
    assert "A1. Small jump ~ HOPS" in p.to_xd()


def test_puz_other_square_flags_are_tricky():
    extra = puz_section(b"GEXT", bytes(0x10 if i == 1 else 0 for i in range(16)))
    _, p = convert.convert(four_puz(extra), ctx())
    assert p.tricky == ["GEXT square flags other than circles, not carried"]
    assert "Special" not in p.headers


def test_puz_rebus_without_its_table_entry():
    extra = puz_section(b"GRBS", bytes(5 if i == 3 else 0 for i in range(16))) + puz_section(b"RTBL", b" 1:PS;")
    with pytest.raises(convert.ConvertError, match="no entry in RTBL"):
        convert.convert(four_puz(extra), ctx())


def test_puz_junk_solution_state_is_ignored():
    """A publisher's generator leaves junk in the field a writer is meant to compute."""
    raw = bytearray(four_puz())
    struct.pack_into("<H", raw, 0x32, 0x0031)
    _, p = convert.convert(bytes(raw), ctx())
    assert p.to_xd() == FOUR_PUZ_XD


def test_puz_locked_solution_is_unlocked():
    _, p = convert.convert(puz_scramble(four_puz(), 1234), ctx())
    assert p.check() == []
    assert p.to_xd() == FOUR_PUZ_XD


def test_puz_locked_without_a_matching_key_is_refused():
    raw = bytearray(puz_scramble(four_puz(), 1234))
    struct.pack_into("<H", raw, 0x1E, 1)  # no key checksums to 1
    with pytest.raises(convert.ConvertError, match="no key unlocks it"):
        convert.convert(bytes(raw), ctx())


def test_puz_locked_with_two_matching_keys_is_refused():
    raw = puz_scramble(four_puz(), 1000)  # 1000 and 4319 checksum the same
    with pytest.raises(convert.ConvertError, match="2 keys unlock it"):
        convert.convert(raw, ctx())


def test_puz_too_few_clues():
    raw = bytearray(four_puz())
    struct.pack_into("<H", raw, 0x2E, 7)
    with pytest.raises(convert.ConvertError, match="7 clues for 8 slots"):
        convert.convert(bytes(raw), ctx())


# DON'T across and I'M down share a square that holds an apostrophe
SYMBOL_ROWS = ["###I#", "DON'T", "###M#"]
SYMBOL_PUZ_XD = """\
Title: October 9, 2026
Author: Ann Setter
Copyright: Arkadium
Date: 2026-10-09
Rebus: 1='


###I#
DON1T
###M#


A2. Refusal, contracted ~ DON'T

D1. Being, contracted ~ I'M

"""


def symbol_puz(square: str = "'", top: str = "I", extra: bytes = b"") -> bytes:
    """A 3x5 .puz whose crossing square holds `square` (any byte, set in the file itself:
    the helper reads # as a block), with `top` in the square above it."""
    rows = ["###" + top + "#", "DON'T", "###M#"]
    raw = bytearray(
        puz(rows, ["Being, contracted", "Refusal, contracted"], "Mini 102", "Ann Setter", "Arkadium", extra=extra)
    )
    raw[0x34 + 8 : 0x34 + 9] = square.encode("latin-1")
    return bytes(raw)


@pytest.mark.parametrize("square", ["'", "\x92"])  # the second is cp1252's curly apostrophe
def test_puz_apostrophe_square_is_a_rebus_of_itself(square):
    fmt, p = convert.convert(symbol_puz(square), ctx())
    assert fmt == "puz"
    assert p.tricky == []
    assert p.check() == []
    assert p.to_xd() == SYMBOL_PUZ_XD


@pytest.mark.parametrize("square", ["!", "&", "/", "#", "_", "\xc9"])  # the last is É
def test_puz_other_symbol_squares(square):
    _, p = convert.convert(symbol_puz(square), ctx())
    assert p.headers["Rebus"] == f"1={square}"
    assert p.grid == ["###I#", "DON1T", "###M#"]
    assert [(c.direction, c.number, c.answer) for c in p.clues] == [("D", 1, f"I{square}M"), ("A", 2, f"DON{square}T")]
    assert p.review == []
    assert p.check() == []


@pytest.mark.parametrize(("square", "note"), [("-", "Across Lite also writes"), ("?", "isn't known")])
def test_puz_ambiguous_symbol_squares_are_held_for_review(square, note):
    _, p = convert.convert(symbol_puz(square), ctx())
    assert p.headers["Rebus"] == f"1={square}"
    assert p.grid[1] == "DON1T"
    (held,) = p.review
    assert "row 2, column 4" in held
    assert note in held


@pytest.mark.parametrize("square", ["\x00", "\x07", " ", "\x7f", "\x81", "\xa0", ":"])
def test_puz_garbage_square_is_refused(square):
    with pytest.raises(convert.ConvertError, match="row 2, column 4"):
        convert.convert(symbol_puz(square), ctx())


def test_puz_symbol_key_avoids_a_digit_square():
    _, p = convert.convert(symbol_puz(top="1"), ctx())
    assert p.headers["Rebus"] == "2='"
    assert p.grid == ["###1#", "DON2T", "###M#"]
    assert "D1. Being, contracted ~ 1'M" in p.to_xd()


def test_puz_symbol_square_beside_a_rebus_square():
    grbs = bytes(1 if i == 5 else 0 for i in range(15))  # the D of DON'T is rebus entry 0
    extra = puz_section(b"GRBS", grbs) + puz_section(b"RTBL", b" 0:DD;")
    _, p = convert.convert(symbol_puz(extra=extra), ctx())
    assert p.headers["Rebus"] == "1=DD 2='"
    assert p.grid[1] == "1ON2T"
    assert "A2. Refusal, contracted ~ DDON'T" in p.to_xd()
