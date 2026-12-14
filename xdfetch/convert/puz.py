"""Across Lite `.puz`, as many outlets serve it (Arkadium's feed of its 2 Minute Mini, for one:
`ams.cdn.arkadiumhosted.com/assets/gamesfeed/.../mini/puzzle_YYMMDD.puz`). Read, never written.

The layout (the reverse-engineered format, as puz.py and xd's puz2xd read it): a 0x34-byte
header (magic `ACROSS&DOWN\\0` at 0x02, the solution's checksum at 0x1E, width at 0x2C,
height at 0x2D, clue count at 0x2E, solution state at 0x32), the solution and the solver's
grid (width x height bytes each, `.` a block), then NUL-terminated strings in Latin-1: title,
author, copyright, the clues in grid order (for each numbered square, its across clue before
its down), notes. After them, tagged sections: GRBS + RTBL (rebus squares), GEXT (0x80 =
circled).

The solution state is 0x0004 when the solution is locked: scrambled with a 4-digit key.
Writers put junk in that field, so only 0x0004 counts; a locked solution is unlocked by
trying every key against the checksum stored at 0x1E, as puz.py does with a key it is given.

A solution square that holds one character other than an ASCII letter or digit (the
apostrophe of DON'T, a hyphen, an accented letter) is a rebus square whose value is that
character, `Rebus: 1='`, as puz2xd writes it and as the other converters here write a symbol
square: a grid row takes only letters, digits and declared rebus keys, and the clue's answer
spells the character out. A square that holds nothing an answer could (a control character,
a NUL, a space, `:`) is refused. A `-` is carried as a hyphen but held for review, since
Across Lite also writes a square without a letter that way; so is a `?`, which in an .xd
answer reads as a letter that isn't known.

Checksums are not checked: feeds serve some files whose stored checksums are wrong but
whose content is sound. Text goes through xd's mojibake repair,
as puz2xd does. A doubled apostrophe (`''Pet'' annoyance`) is a double quote: the corpus never
has `''`.

params: `title=date` (the title is the date, "October 9, 2026"), as in ccxml.
"""

from __future__ import annotations

import string
import struct

from ..xd import BLOCK, REBUS_KEYS, UNKNOWN, Clue, Puzzle, clue_text, number_grid, plain
from . import Context, ConvertError
from .ccxml import date_title

MAGIC = b"ACROSS&DOWN\0"
LOCKED = 0x0004


def sniff(data: bytes) -> bool:
    return data[2:14] == MAGIC


def _sections(data: bytes, pos: int) -> dict[bytes, bytes]:
    out = {}
    while pos + 8 <= len(data):
        tag = data[pos : pos + 4]
        (length,) = struct.unpack_from("<H", data, pos + 4)
        body = data[pos + 8 : pos + 8 + length]
        if len(body) < length:
            break
        out[tag] = body
        pos += 8 + length + 1  # each section ends with a NUL
    return out


# --- unlocking a scrambled solution, the inverse of puz.py's scramble ---


def _square(s: str, w: int, h: int) -> str:
    """The grid read column by column (puz.py's square())."""
    return "".join(s[r * w + c] for c in range(w) for r in range(h))


def _no_blocks(s: str) -> str:
    return s.replace(".", "")


def _restore(source: str, target: str) -> str:
    """Put `target` back in the squares of `source` that are not blocks."""
    it = iter(target)
    return "".join(c if c == "." else next(it) for c in source)


def _shift(s: str, digits: list[int]) -> str:
    atoz = string.ascii_uppercase
    return "".join(atoz[(atoz.index(c) + digits[i % 4]) % 26] for i, c in enumerate(s))


def _unscramble_string(s: str, key: int) -> str:
    """Undo puz.py's scramble_string() for one key: each digit unshuffles, unrotates, unshifts."""
    digits = [int(c) for c in f"{key:04d}"]
    for k in reversed(digits):
        s = s[1::2] + s[::2]  # unshuffle
        s = s[len(s) - k :] + s[: len(s) - k]
        s = _shift(s, [-d for d in digits])
    return s


def _unscramble(s: str, w: int, h: int, key: int) -> str:
    sq = _square(s, w, h)
    return _square(_restore(sq, _unscramble_string(_no_blocks(sq), key)), h, w)


def _cksum(data: bytes) -> int:
    cksum = 0
    for b in data:
        lowbit = cksum & 1
        cksum >>= 1
        if lowbit:
            cksum |= 0x8000
        cksum = (cksum + b) & 0xFFFF
    return cksum


def _solution_cksum(solution: str, w: int, h: int) -> int:
    """The checksum a locked file stores: that of the plain solution, column by column."""
    return _cksum(_no_blocks(_square(solution, w, h)).encode("latin-1"))


def _unlock(solution: str, w: int, h: int, cksum: int) -> str:
    """The plain solution, if exactly one key matches the checksum a locked file stores.

    Keys are 1000-9999, as in puz.py. Two keys can scramble to solutions with the same
    checksum, so an ambiguous file is refused rather than guessed.
    """
    if not set(solution) <= set(string.ascii_uppercase + "."):
        raise ConvertError("the solution is locked and is not plain A-Z letters")
    matches = []
    for key in range(1000, 10000):
        candidate = _unscramble(solution, w, h, key)
        if _solution_cksum(candidate, w, h) == cksum:
            matches.append(candidate)
    if not matches:
        raise ConvertError("the solution is locked and no key unlocks it")
    if len(matches) > 1:
        raise ConvertError(f"the solution is locked and {len(matches)} keys unlock it")
    return matches[0]


def _symbol(ch: str) -> str | None:
    """What a solution square that isn't an ASCII letter or digit holds, or None if it's
    nothing an answer can hold: a control character, a space, a byte the mojibake repair
    can't decide, or `:` (Across Lite's black square in a diagramless, a void elsewhere)."""
    value = plain(ch)  # a cp1252 curly apostrophe (0x92) is an apostrophe, as in clues
    if len(value) != 1 or not value.isprintable() or value.isspace() or value == ":":
        return None
    return value.upper() if value.isalpha() else value


def convert(data: bytes, ctx: Context) -> Puzzle:
    if not sniff(data) or len(data) < 0x34:
        raise ConvertError("not an Across Lite file")
    w, h = data[0x2C], data[0x2D]
    (nclues,) = struct.unpack_from("<H", data, 0x2E)
    (state,) = struct.unpack_from("<H", data, 0x32)
    n = w * h
    solution = data[0x34 : 0x34 + n].decode("latin-1")
    if state == LOCKED:
        (cksum,) = struct.unpack_from("<H", data, 0x1E)
        solution = _unlock(solution, w, h, cksum)
    pos = 0x34 + 2 * n
    strings = []
    for _ in range(3 + nclues + 1):
        end = data.find(b"\0", pos)
        if end < 0:
            raise ConvertError("the file ends inside its strings")
        strings.append(data[pos:end].decode("latin-1"))
        pos = end + 1
    title, author, copyright_, *clues = strings
    notes = clues.pop()
    sections = _sections(data, pos)

    p = Puzzle()
    cells = [solution[r * w : (r + 1) * w] for r in range(h)]
    # only `.` is a block; every other square is open, whatever its character turns out to be
    rows: list[str] = ["".join(BLOCK if ch == "." else "A" for ch in row) for row in cells]
    numbering = number_grid(rows)
    grid = [[BLOCK if ch == "." else ch for ch in row] for row in cells]
    # a key must not be a character some square holds as itself (a digit square)
    keys, assigned = (k for k in REBUS_KEYS if k not in solution), {}
    answers_override = {}

    def rebus(r: int, c: int, value: str) -> None:
        if value not in assigned:
            try:
                assigned[value] = next(keys)
            except StopIteration:
                raise ConvertError("more rebus values than keys") from None
        grid[r][c] = assigned[value]
        answers_override[(r, c)] = value

    if b"GRBS" in sections and b"RTBL" in sections:
        table = {}
        for item in sections[b"RTBL"].decode("latin-1").split(";"):
            if ":" in item:
                k, v = item.split(":", 1)
                table[int(k.strip())] = v
        for i, b in enumerate(sections[b"GRBS"][:n]):
            if b:
                sol = table.get(b - 1)
                if sol is None:
                    raise ConvertError(f"rebus square {i} has no entry in RTBL")
                rebus(i // w, i % w, sol)
    for r, row in enumerate(cells):
        for c, ch in enumerate(row):
            if ch == "." or (r, c) in answers_override or (ch.isascii() and ch.isalnum()):
                continue
            value = _symbol(ch)
            if value is None:
                raise ConvertError(
                    f"the solution's square at row {r + 1}, column {c + 1} is {ch!r}: "
                    "neither a letter, a block nor a character an answer can hold"
                )
            rebus(r, c, value)
            if value == "-":
                p.needs_review(
                    f"the square at row {r + 1}, column {c + 1} is '-', written as a hyphen in the answers; "
                    "Across Lite also writes a square with no letter that way"
                )
            elif value == UNKNOWN:
                p.needs_review(
                    f"the square at row {r + 1}, column {c + 1} is a question mark, "
                    "which in an answer reads as a letter that isn't known"
                )
    if assigned:
        p.set("Rebus", " ".join(f"{k}={v}" for v, k in assigned.items()))
    if b"GEXT" in sections:
        circled = [i for i, b in enumerate(sections[b"GEXT"][:n]) if b & 0x80]
        for i in circled:
            ch = grid[i // w][i % w]
            if ch.isalpha():
                grid[i // w][i % w] = ch.lower()
        if circled:
            p.set("Special", "circle")
        if any(b & ~0x80 & 0xFF for b in sections[b"GEXT"][:n]):
            p.tricky.append("GEXT square flags other than circles, not carried")
    p.grid = ["".join(r) for r in grid]

    if ctx.params.get("title") == "date" and ctx.date:
        title = date_title(ctx.date)
    p.set("Title", title or (date_title(ctx.date) if ctx.date else ""))
    p.set("Author", author)
    p.set("Copyright", copyright_)
    if ctx.date:
        p.set("Date", ctx.date.isoformat())
    if plain(notes):
        p.notes = plain(notes)

    slots = sorted(numbering.items(), key=lambda kv: (kv[1], kv[0][0]))
    if len(slots) != len(clues):
        raise ConvertError(f"{len(clues)} clues for {len(slots)} slots")
    for ((direction, number), (r, c)), raw in zip(slots, clues, strict=True):
        dr, dc = (0, 1) if direction == "A" else (1, 0)
        answer, rr, cc = "", r, c
        while rr < h and cc < w and rows[rr][cc] != BLOCK:
            answer += answers_override.get((rr, cc), cells[rr][cc])
            rr, cc = rr + dr, cc + dc
        p.clues.append(Clue(direction, number, clue_text(raw.replace("''", '"')), answer))
    return p
