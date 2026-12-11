"""Amuse Labs (PuzzleMe) puzzle JSON, as the `amuse` adapter saves it (the player's `rawc`,
unscrambled).

The fields used:
  title, author, copyright, description, subtitle      headers and notes
  publishTime (ms), publishTimeZone                   checked against the puzzle's date
  w, h, box[col][row]                                 the grid: "\\x00" is a block, "" an empty
                                                      square, several characters a rebus. Some
                                                      outlets write a block as "-": a square
                                                      with no letter or digit that no clue's
                                                      answer runs through is a block too
  cellInfos[{x, y, isCircled, bgColor, fgColor,        circles and shading; bars, voids and
             rightWall, bottomWall, isVoid}]           images are listed as tricky
  preRevealIdxs[col][row]                             squares filled in from the start: tricky
  placedWords[{x, y, acrossNotDown, clueNum, nBoxes,
               clue: {clue, media}}]                   the clues; clue text has <i>, <b>, <sup>, <a>;
                                                      media[{URL, mediaType}] is a picture clue
  unlinkGridAndClues, clueSections, puzzleType        anything unusual needs review or is tricky

A byline "A / Ed. B" (or "A, edited by B", or "A, Ed. B") splits into Author and Editor; "A & B" becomes
"A and B". Circled letters are lowercase with `Special: circle`, shaded ones lowercase with
`Special: shaded` (both kinds at once is tricky: the shading is kept as circles). A rebus
square gets a digit key, or a lowercase letter key when it is circled or shaded. The
description and subtitle go in the notes; the player's own messages (help, pauseMessage,
endMessage) are not carried. A puzzle with no title is titled by its date ("October 28, 2026").
A clue that is only a picture (no text, an image in `media`) is written `[picture]`; the picture
isn't kept, and every clue with a picture is listed as tricky. Coloured letters (fgColor) are
tricky too, unless one colour is on every cell, blocks included: that is the outlet's styling.

Outlet conventions come from ctx.params:
  publish_offset  days from the puzzle's date to the payload's publishTime, for an outlet that
                  uploads the evening before (-1); otherwise a publishTime on another day is
                  tricky
  editor          the outlet's editor, for bylines that name none. Left off a puzzle whose
                  author line names the editor.
  title_drop      text to leave out of the title, such as "(Themeless)"
  copyright=year  write "(c)" and a bare year as "© year", and give a line with no year the
                  puzzle's year
  date_title=weekday  title an untitled puzzle "Wednesday, October 28, 2026" instead of
                  "October 28, 2026"
  subtitle=drop   leave the payload's subtitle out of the notes, for an outlet whose subtitle
                  field holds text its player never shows; the description is still kept
"""

from __future__ import annotations

import datetime as dt
import json
import re
from zoneinfo import ZoneInfo

from ..xd import BLOCK, REBUS_KEYS, Clue, Puzzle, clue_text, number_grid, plain
from . import Context, ConvertError
from .ccxml import date_title

BLOCK_CELL = "\x00"
GREY_SQUARE_COLOURS = frozenset({"#ccc", "#cccccc"})
"""The shading colours Amuse uses for a plain shaded square; any other colour is tricky."""


def sniff(data: bytes) -> bool:
    head = data[:200].lstrip()
    return head.startswith(b"{") and b'"placedWords"' in data and b'"box"' in data


def split_author(author: str) -> tuple[str, str]:
    """'Ann Setter / Ed. Cy Editor' -> ('Ann Setter', 'Cy Editor')."""
    m = re.match(r"^(.*?)\s*/\s*Ed(?:ited|\.)?\s*(?:by\s+)?(.+)$", author, flags=re.I)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    m = re.match(r"^(.*?)\s*[,;]\s*(?:edited by|ed\.(?:\s*by)?)\s+(.+)$", author, flags=re.I)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return author.strip(), ""


def block_cells(d: dict, w: int, h: int) -> set[tuple[int, int]]:
    """The (row, col) of every block: a "\\x00" square, or a square with no letter or digit
    in it (some outlets write "-") that no placedWords answer runs through. The same mark
    inside an answer is part of the answer, a rebus square."""
    box = d["box"]
    covered: set[tuple[int, int]] = set()
    for pw in d["placedWords"]:
        try:
            x, y, n = int(pw["x"]), int(pw["y"]), int(pw.get("nBoxes") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        across = pw.get("acrossNotDown", pw.get("direction") == "E")
        covered.update((y, x + i) if across else (y + i, x) for i in range(n))
    blocks = set()
    for r in range(h):
        for c in range(w):
            cell = box[c][r]
            unused_mark = cell and (r, c) not in covered and not any(ch.isalnum() for ch in cell)
            if cell == BLOCK_CELL or unused_mark:
                blocks.add((r, c))
    return blocks


def normalise_author(author: str) -> str:
    author = re.sub(r"^\s*by\s+", "", author, flags=re.I)
    return re.sub(r"\s+&\s+", " and ", author)


def convert(data: bytes, ctx: Context) -> Puzzle:
    try:
        d = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ConvertError(f"not JSON: {e}") from e
    if not isinstance(d, dict) or "box" not in d or "placedWords" not in d:
        raise ConvertError("not an Amuse Labs puzzle (no box/placedWords)")
    p = Puzzle()
    params = ctx.params
    w, h = int(d.get("w") or 0), int(d.get("h") or 0)
    box = d["box"]
    if not w or not h or len(box) != w or any(len(col) != h for col in box):
        raise ConvertError(f"box is not {w}x{h}")
    if d.get("puzzleType", "CROSSWORD") != "CROSSWORD":
        p.needs_review(f"puzzleType is {d.get('puzzleType')}")
    if d.get("unlinkGridAndClues"):
        p.needs_review("unlinkGridAndClues: clues are not tied to grid slots")

    # headers
    title = plain(d.get("title") or "")
    if params.get("title_drop"):
        title = plain(title.replace(params["title_drop"], " "))
    if ctx.date and not title:
        day = ctx.date
        title = (
            f"{day:%A}, {day:%B} {day.day}, {day.year}" if params.get("date_title") == "weekday" else date_title(day)
        )
    p.set("Title", title)
    author, editor = split_author(plain(d.get("author") or ""))
    p.set("Author", normalise_author(author))
    if "Author" not in p.headers:
        p.tricky.append("no author in the source")
    outlet_editor = params.get("editor", "")
    if not editor and outlet_editor and outlet_editor not in p.headers.get("Author", ""):
        editor = outlet_editor
    if editor:
        p.set("Editor", editor)
    p.set("Copyright", copyright_line(d.get("copyright") or "", ctx))
    if ctx.date:
        p.set("Date", ctx.date.isoformat())
    published = publish_date(d)
    offset = int(params.get("publish_offset", "0"))
    if ctx.date and published and published != ctx.date + dt.timedelta(days=offset):
        p.tricky.append(f"payload publishTime is {published}, file dated {ctx.date}")

    blocks = block_cells(d, w, h)

    # cell marks
    circled: set[tuple[int, int]] = set()
    shaded: set[tuple[int, int]] = set()
    letter_colours: dict[tuple[int, int], str] = {}
    square_colours: dict[tuple[int, int], str] = {}
    for ci in d.get("cellInfos") or []:
        x, y = ci.get("x"), ci.get("y")
        if not (isinstance(x, int) and isinstance(y, int)) or isinstance(x, bool) or isinstance(y, bool):
            continue  # a cellInfo without usable coordinates marks no cell
        is_block = (y, x) in blocks
        if ci.get("isCircled"):
            circled.add((y, x))
        if ci.get("bgColor") and not is_block:  # a bgColor on a block is styling
            shaded.add((y, x))
            square_colours[(y, x)] = str(ci["bgColor"]).lower()
        if ci.get("fgColor") and 0 <= x < w and 0 <= y < h:
            letter_colours[(y, x)] = str(ci["fgColor"]).lower()
        if ci.get("isVoid"):
            p.tricky.append(f"void cell at row {y} col {x}")
        if ci.get("rightWall") or ci.get("bottomWall"):
            p.tricky.append(f"bar at row {y} col {x}")
        if ci.get("bgImage") or ci.get("image"):
            p.tricky.append(f"image in cell at row {y} col {x}")
    # squares the player fills in from the start; xd has no way to mark them
    reveal = d.get("preRevealIdxs")
    if isinstance(reveal, list):
        for x, col in enumerate(reveal[:w]):
            if isinstance(col, list):
                for y, shown in enumerate(col[:h]):
                    if shown is True:
                        p.tricky.append(f"pre-filled square at row {y} col {x}")
    # one colour on every cell is styling; otherwise the colour may be part of the theme,
    # which xd can't mark yet
    uniform = len(letter_colours) == w * h and len(set(letter_colours.values())) == 1
    if letter_colours and not uniform:
        cells = ", ".join(f"row {r} col {c}" for r, c in sorted(letter_colours))
        p.tricky.append(f"coloured letters (fgColor) at {cells}")
    coloured_squares = {cell: colour for cell, colour in square_colours.items() if colour not in GREY_SQUARE_COLOURS}
    uniform_squares = len(square_colours) == w * h and len(set(square_colours.values())) == 1
    if coloured_squares and not uniform_squares:
        cells = ", ".join(f"row {r} col {c}" for r, c in sorted(coloured_squares))
        p.tricky.append(f"coloured squares (bgColor) at {cells}")
    if circled and shaded:
        p.tricky.append("both circled and shaded squares; xd marks only one kind (shading kept as circles)")
    marked = circled | shaded
    if circled:
        p.set("Special", "circle")
    elif shaded:
        p.set("Special", "shaded")

    # grid, with rebus keys
    rebus: dict[str, str] = {}  # value -> key
    plain_keys = iter(REBUS_KEYS)
    letters = iter("abcdefghijklmnopqrstuvwxyz")
    grid: list[str] = []
    for r in range(h):
        row = []
        for c in range(w):
            cell = box[c][r]
            if (r, c) in blocks:
                row.append(BLOCK)
            elif cell == "":
                row.append(" ")
                p.needs_review(f"empty square at row {r} col {c}")
            elif len(cell) == 1 and cell.isalpha() and cell.isascii():
                row.append(cell.lower() if (r, c) in marked else cell.upper())
            else:
                value = cell.upper() if cell.isalpha() else cell
                key = rebus.get(value)
                if key is None:
                    try:
                        key = next(letters) if (r, c) in marked else next(plain_keys)
                    except StopIteration:
                        raise ConvertError("more rebus values than keys") from None
                    rebus[value] = key
                row.append(key)
        grid.append("".join(row))
    p.grid = grid
    if rebus:
        p.set("Rebus", " ".join(f"{k}={v}" for v, k in rebus.items()))
    for r, c in sorted(circled):
        if not (0 <= r < h and 0 <= c < w) or grid[r][c] == BLOCK:
            p.tricky.append(f"circle on a block at row {r} col {c}")

    # clues
    numbering = number_grid([row.replace(" ", "?") for row in grid])
    sections = {pw.get("clueSection") for pw in d["placedWords"] if pw.get("clueSection")}
    if sections - {"Across", "Down", ""}:
        p.tricky.append(f"clue sections: {', '.join(sorted(s for s in sections if s))}")
    for pw in d["placedWords"]:
        across = pw.get("acrossNotDown", pw.get("direction") == "E")
        direction = "A" if across else "D"
        try:
            number = int(pw.get("clueNum"))
        except (TypeError, ValueError):
            p.needs_review(f"clue with no number at row {pw.get('y')} col {pw.get('x')}")
            continue
        x, y, n = int(pw["x"]), int(pw["y"]), int(pw.get("nBoxes") or 0)
        cells = [box[x + i][y] if across else box[x][y + i] for i in range(n)]
        answer = "".join(cell.upper() if cell.isalpha() else cell for cell in cells if cell != BLOCK_CELL)
        clue = pw.get("clue")
        raw = clue.get("clue", "") if isinstance(clue, dict) else str(clue or "")
        if re.search(r"<a\s", raw, flags=re.I):
            p.tricky.append(f"{direction}{number}: link in clue; the words are kept, the URL is not")
        media = clue.get("media") if isinstance(clue, dict) else None
        pictured = any(isinstance(m, dict) and str(m.get("mediaType", "")).upper() == "IMAGE" for m in media or [])
        if pictured or re.search(r"<img\s", raw, flags=re.I):
            p.tricky.append(f"{direction}{number}: image in clue")
        if numbering.get((direction, number)) != (y, x):
            p.needs_review(f"{direction}{number}: numbered at row {y} col {x}, standard numbering disagrees")
        text = clue_text(raw)
        if pictured and not text.strip():
            text = "[picture]"
        p.clues.append(Clue(direction, number, text, answer))
    if not p.clues:
        raise ConvertError("no clues")

    note_fields = ("description",) if params.get("subtitle") == "drop" else ("subtitle", "description")
    notes = [plain(d.get(k) or "") for k in note_fields]
    p.notes = "\n".join(n for n in notes if n)
    return p


def copyright_line(text: str, ctx: Context) -> str:
    """The payload's copyright, as served unless the row says `copyright=year`: then "(c)"
    and a bare year are written "© year", and a line with no year takes the puzzle's."""
    text = plain(text)
    if ctx.params.get("copyright") != "year" or not text:
        return text
    text = re.sub(r"^\(c\)\s*", "© ", text, flags=re.I)
    if re.fullmatch(r"\d{4}", text):
        return f"© {text}"
    if ctx.date and not re.search(r"\d{4}", text):
        return f"© {ctx.date.year} {text.removeprefix('©').strip()}"
    return text


def publish_date(d: dict) -> dt.date | None:
    ts = d.get("publishTime")
    if not ts:
        return None
    tz = d.get("publishTimeZone") or "America/New_York"
    try:
        return dt.datetime.fromtimestamp(int(ts) / 1000, ZoneInfo(tz)).date()
    except (ValueError, TypeError, OverflowError, OSError, KeyError):
        return None
