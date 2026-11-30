"""Word 97-2003 documents («.doc») as PDF, without Word.

A «.doc» is a compound file (see ``ole``) whose «WordDocument» stream holds
the text and a «0Table» or «1Table» stream holds where everything is
(Microsoft's [MS-DOC]). The text is put together from its pieces (the
«piece table»); the format of the letters and of the paragraphs comes in
pages of 512 bytes (FKP) as lists of small changes («sprm»), over the
styles of the document. Read here: letters (font, size, bold, italic,
underline, colour, highlight, raised and lowered), paragraphs (alignment,
indents, spacing, page breaks), headings (for the index), numbered and
bulleted lists, tables (widths, joined cells, borders), links, pictures
(PNG and JPEG), footnotes (at the end) and the page size and margins.

Then it is written as HTML with the same piece as Word 2007 documents
(``word_import.write_pages``). Headers, footers and floating drawings are
left out.
"""

from __future__ import annotations

import bisect
import contextlib
import html
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from app.core.ole import OleError, OleFile
from app.core.word_import import (
    BASE_CSS,
    HIGHLIGHTS,
    TWIP,
    Fonts,
    Section,
    WordImportError,
    _bullet,
    _format_number,
    _picture_suffix,
    _to_png,
    _without_ligatures,
    write_pages,
)

_TAB = "       "
_MAX_CHARACTERS = 20_000_000

# Colours by number (old Word 97 «ico»).
_ICO = [
    None,
    "000000",
    "0000FF",
    "00FFFF",
    "00FF00",
    "FF00FF",
    "FF0000",
    "FFFF00",
    "FFFFFF",
    "000080",
    "008080",
    "008000",
    "800080",
    "800000",
    "808000",
    "808080",
    "C0C0C0",
]
_HIGHLIGHT_NAMES = [
    None,
    "black",
    "blue",
    "cyan",
    "green",
    "magenta",
    "red",
    "yellow",
    "white",
    "darkBlue",
    "darkCyan",
    "darkGreen",
    "darkMagenta",
    "darkRed",
    "darkYellow",
    "darkGray",
    "lightGray",
]
# Number formats of lists («nfc»), with the names Word 2007 uses.
_NFC = {
    0: "decimal",
    1: "upperRoman",
    2: "lowerRoman",
    3: "upperLetter",
    4: "lowerLetter",
    5: "decimal",  # ordinal
    22: "decimalZero",
    23: "bullet",
    255: "none",
}


def _u16(data: bytes, at: int) -> int:
    return struct.unpack_from("<H", data, at)[0] if at + 2 <= len(data) else 0


def _i16(data: bytes, at: int) -> int:
    return struct.unpack_from("<h", data, at)[0] if at + 2 <= len(data) else 0


def _u32(data: bytes, at: int) -> int:
    return struct.unpack_from("<I", data, at)[0] if at + 4 <= len(data) else 0


def _i32(data: bytes, at: int) -> int:
    return struct.unpack_from("<i", data, at)[0] if at + 4 <= len(data) else 0


def _sprms(grpprl: bytes):
    """Each change of a list of changes, as (code, operand)."""
    at = 0
    while at + 2 <= len(grpprl):
        sprm = _u16(grpprl, at)
        at += 2
        size = {0: 1, 1: 1, 2: 2, 3: 4, 4: 2, 5: 2, 7: 3}.get(sprm >> 13)
        if size is None:  # variable length
            if sprm == 0xD608:  # sprmTDefTable: a two-byte length, plus one
                size = _u16(grpprl, at) + 1
            elif sprm == 0xC615 and at < len(grpprl) and grpprl[at] == 255:
                size = 1 + grpprl[at + 1] * 4 if at + 1 < len(grpprl) else 1
                if at + 1 + size < len(grpprl):
                    size += 1 + grpprl[at + size] * 3
            else:
                size = 1 + (grpprl[at] if at < len(grpprl) else 0)
        yield sprm, grpprl[at : at + size]
        at += size


def _toggle(value: int, current: bool) -> bool:
    if value == 0x80:
        return current
    if value == 0x81:
        return not current
    return bool(value)


@dataclass
class _Chars:
    bold: bool = False
    italic: bool = False
    strike: bool = False
    underline: bool = False
    caps: bool = False
    hidden: bool = False
    size: float = 10.0
    color: str | None = None
    highlight: str | None = None
    font: int = 0
    position: str = ""  # "super" or "sub"
    special: bool = False  # the character stands for something (a picture, a note…)
    picture: int = -1  # where its picture is in the «Data» stream

    def apply(self, grpprl: bytes, styles: _Styles | None = None) -> _Chars:
        chars = _Chars(**self.__dict__)
        for sprm, op in _sprms(grpprl):
            value = op[0] if op else 0
            if sprm == 0x0835:
                chars.bold = _toggle(value, chars.bold)
            elif sprm == 0x0836:
                chars.italic = _toggle(value, chars.italic)
            elif sprm in (0x0837, 0x2A53):
                chars.strike = _toggle(value, chars.strike)
            elif sprm == 0x083B:
                chars.caps = _toggle(value, chars.caps)
            elif sprm == 0x083C:
                chars.hidden = _toggle(value, chars.hidden)
            elif sprm == 0x2A3E:
                chars.underline = value != 0
            elif sprm == 0x4A43:
                chars.size = max(_u16(op, 0) / 2, 1)
            elif sprm == 0x2A42:
                chars.color = _ICO[value] if value < len(_ICO) else None
            elif sprm == 0x6870 and len(op) >= 4:
                chars.color = None if op[3] == 0xFF else f"{op[0]:02X}{op[1]:02X}{op[2]:02X}"
            elif sprm == 0x2A0C:
                name = _HIGHLIGHT_NAMES[value] if value < len(_HIGHLIGHT_NAMES) else None
                chars.highlight = HIGHLIGHTS.get(name) if name else None
            elif sprm in (0x4A4F, 0x4A3D):
                chars.font = _u16(op, 0)
            elif sprm == 0x2A48:
                chars.position = {1: "super", 2: "sub"}.get(value, "")
            elif sprm == 0x0855:
                chars.special = _toggle(value, chars.special)
            elif sprm == 0x6A03:
                chars.picture = _u32(op, 0)
            elif sprm == 0x4A30 and styles is not None:  # a character style
                chars = chars.apply(styles.chars_grpprl(_u16(op, 0)), None)
        return chars


@dataclass
class _Para:
    align: int = 0
    left: int = 0
    right: int = 0
    first: int = 0
    before: int = 0
    after: int = 0
    line: int = 0
    line_multiple: bool = True
    in_table: bool = False
    row_end: bool = False
    depth: int = 0
    list_id: int = 0
    list_level: int = 0
    outline: int = 9
    page_break: bool = False
    table: bytes = b""  # sprmTDefTable of a row end
    borders: bool = False
    has_left: bool = False
    has_first: bool = False

    def apply(self, grpprl: bytes) -> _Para:
        para = _Para(**self.__dict__)
        for sprm, op in _sprms(grpprl):
            value = op[0] if op else 0
            if sprm in (0x2403, 0x2461):
                para.align = value
            elif sprm in (0x840F, 0x845E):
                para.left, para.has_left = _i16(op, 0), True
            elif sprm in (0x840E, 0x845D):
                para.right = _i16(op, 0)
            elif sprm in (0x8411, 0x8460):
                para.first, para.has_first = _i16(op, 0), True
            elif sprm == 0xA413:
                para.before = _u16(op, 0)
            elif sprm == 0xA414:
                para.after = _u16(op, 0)
            elif sprm == 0x6412:
                para.line, para.line_multiple = _i16(op, 0), bool(_i16(op, 2))
            elif sprm == 0x2416:
                para.in_table = bool(value)
                para.depth = max(para.depth, 1) if value else 0
            elif sprm == 0x6649:
                para.depth = _i32(op, 0)
                para.in_table = para.depth > 0
            elif sprm in (0x2417, 0x244C):
                para.row_end = bool(value)
            elif sprm == 0x460B:
                para.list_id = _u16(op, 0)
            elif sprm == 0x260A:
                para.list_level = value
            elif sprm == 0x2640:
                para.outline = value
            elif sprm == 0x2407:
                para.page_break = bool(value)
            elif sprm == 0xD608:
                para.table = op
            elif sprm in (0xD605, 0xD613):
                step = 4 if sprm == 0xD605 else 8
                kind_at = 1 if sprm == 0xD605 else 5
                for border in range(1 + 0, len(op) - step + 1, step):
                    if op[border + kind_at] not in (0, 0xFF):
                        para.borders = True
        return para


class _Styles:
    def __init__(self, table: bytes, at: int, size: int) -> None:
        self.paras: dict[int, bytes] = {}
        self.chars: dict[int, bytes] = {}
        self.bases: dict[int, int] = {}
        self.sti: dict[int, int] = {}
        self.default_font = 0
        self._chars_cache: dict[int, bytes] = {}
        self._paras_cache: dict[int, bytes] = {}
        if not size or at + size > len(table):
            return
        data = table[at : at + size]
        header_size = _u16(data, 0)
        stshi = data[2 : 2 + header_size]
        count = _u16(stshi, 0)
        base_size = _u16(stshi, 2) or 10
        self.default_font = _u16(stshi, 12)
        place = 2 + header_size
        for istd in range(count):
            if place + 2 > len(data):
                break
            size_std = _u16(data, place)
            std = data[place + 2 : place + 2 + size_std]
            place += 2 + size_std
            if not size_std or len(std) < base_size:
                continue
            self.sti[istd] = _u16(std, 0) & 0xFFF
            kind = _u16(std, 2) & 0xF
            self.bases[istd] = _u16(std, 2) >> 4
            parts = _u16(std, 4) & 0xF
            at_name = base_size
            name_length = _u16(std, at_name)
            at_upx = at_name + 2 + (name_length + 1) * 2
            upxs = []
            for _ in range(parts):
                if at_upx % 2:
                    at_upx += 1
                length = _u16(std, at_upx)
                upxs.append(std[at_upx + 2 : at_upx + 2 + length])
                at_upx += 2 + length
            if kind == 1 and len(upxs) >= 2:
                self.paras[istd] = upxs[0][2:]
                self.chars[istd] = upxs[1]
            elif kind == 2 and upxs:
                self.chars[istd] = upxs[0]

    def _chain(self, istd: int) -> list[int]:
        chain = []
        while istd in self.sti and istd not in chain and istd != 0xFFF and len(chain) < 20:
            chain.append(istd)
            istd = self.bases.get(istd, 0xFFF)
        return list(reversed(chain))

    def chars_grpprl(self, istd: int) -> bytes:
        if istd not in self._chars_cache:
            self._chars_cache[istd] = b"".join(self.chars.get(i, b"") for i in self._chain(istd))
        return self._chars_cache[istd]

    def paras_grpprl(self, istd: int) -> bytes:
        if istd not in self._paras_cache:
            self._paras_cache[istd] = b"".join(self.paras.get(i, b"") for i in self._chain(istd))
        return self._paras_cache[istd]

    def heading(self, istd: int) -> int | None:
        sti = self.sti.get(istd)
        return sti if sti is not None and 1 <= sti <= 9 else None


@dataclass
class _Level:
    start: int = 1
    nfc: int = 0
    text: str = ""
    grpprl_para: bytes = b""


@dataclass
class _List:
    levels: list[_Level] = field(default_factory=list)


def _lists(table: bytes, fib) -> dict[int, _List]:
    """The lists of the document, by the number paragraphs give them (ilfo)."""
    at, size = fib(73)
    if not size or at + size > len(table):
        return {}
    data = table[at:]  # the levels come right after the lists, outside their size
    count = _i16(data, 0)
    by_id: dict[int, _List] = {}
    order = []
    place = 2
    for _ in range(max(count, 0)):
        list_id = _u32(data, place)
        simple = data[place + 26] & 1 if place + 26 < len(data) else 1
        order.append((list_id, 1 if simple else 9))
        place += 28
    for list_id, levels in order:
        found = _List()
        for _ in range(levels):
            if place + 28 > len(data):
                break
            start = _i32(data, place)
            nfc = data[place + 4]
            chpx_size = data[place + 24]
            papx_size = data[place + 25]
            place += 28
            papx = data[place : place + papx_size]
            place += papx_size + chpx_size
            length = _u16(data, place)
            text = data[place + 2 : place + 2 + length * 2].decode("utf-16-le", "replace")
            place += 2 + length * 2
            found.levels.append(_Level(start, nfc, text, papx))
        by_id[list_id] = found
    at, size = fib(74)
    lists: dict[int, _List] = {}
    if size and at + size <= len(table):
        data = table[at : at + size]
        for index in range(_i32(data, 0)):
            list_id = _u32(data, 4 + index * 16)
            if list_id in by_id:
                lists[index + 1] = by_id[list_id]
    return lists


class _Reader:
    def __init__(self, ole: OleFile, fonts: Fonts, archive: pymupdf.Archive) -> None:
        self.fonts = fonts
        self.archive = archive
        try:
            self.word = ole.read("WordDocument")
        except OleError as error:
            raise WordImportError(str(error)) from error
        word = self.word
        if _u16(word, 0) != 0xA5EC:
            raise WordImportError("not a Word 97-2003 document")
        flags = _u16(word, 0x0A)
        if flags & 0x0100:
            raise WordImportError("password")
        table_name = "1Table" if flags & 0x0200 else "0Table"
        try:
            self.table = ole.read(table_name)
        except OleError as error:
            raise WordImportError(str(error)) from error
        self.data = ole.read("Data") if ole.exists("Data") else b""
        place = 32
        words = _u16(word, place)
        place += 2 + words * 2
        longs = _u16(word, place)
        self.longs_at = place + 2
        place = self.longs_at + longs * 4
        self.pairs_count = _u16(word, place)
        self.pairs_at = place + 2
        self.text_length = _i32(word, self.longs_at + 3 * 4)
        self.notes_length = _i32(word, self.longs_at + 4 * 4)
        self.styles = _Styles(self.table, *self.fib(1))
        self.font_names = self._font_names()
        self.lists = _lists(self.table, self.fib)
        self.pieces = self._pieces()
        self.char_runs = self._runs(12, paragraphs=False)
        self.para_runs = self._runs(13, paragraphs=True)
        self.char_starts = [run[0] for run in self.char_runs]
        self.para_starts = [run[0] for run in self.para_runs]
        self.default_chars = _Chars(font=self.styles.default_font)
        self.pictures = 0
        self.links: list[str | None] = []
        self.note_number = 0
        self._chars_cache: dict[tuple[int, int], _Chars] = {}
        self._paras_cache: dict[int, tuple[_Para, int]] = {}

    def fib(self, index: int) -> tuple[int, int]:
        if index >= self.pairs_count:
            return 0, 0
        at = self.pairs_at + index * 8
        return _u32(self.word, at), _u32(self.word, at + 4)

    def _font_names(self) -> list[str]:
        at, size = self.fib(15)
        if not size or at + size > len(self.table):
            return []
        data = self.table[at : at + size]
        count = _u16(data, 0)
        place = 4 if count != 0xFFFF else 6
        if count == 0xFFFF:
            count = _u16(data, 2)
        names = []
        for _ in range(count):
            if place >= len(data):
                break
            length = data[place] + 1
            entry = data[place : place + length]
            name = entry[40:].decode("utf-16-le", "replace").split("\0")[0]
            names.append(name)
            place += length
        return names

    def _pieces(self) -> list[tuple[int, int, int, bool]]:
        at, size = self.fib(33)
        clx = self.table[at : at + size]
        place = 0
        while place < len(clx) and clx[place] == 1:  # property changes, not needed
            place += 3 + _u16(clx, place + 1)
        if place >= len(clx) or clx[place] != 2:
            raise WordImportError("no piece table")
        length = _u32(clx, place + 1)
        plc = clx[place + 5 : place + 5 + length]
        count = (len(plc) - 4) // 12
        positions = struct.unpack_from(f"<{count + 1}i", plc, 0)
        pieces = []
        for index in range(count):
            descriptor = 4 * (count + 1) + index * 8
            fc = _u32(plc, descriptor + 2)
            compressed = bool(fc & 0x40000000)
            if compressed:
                fc = (fc & ~0x40000000) // 2
            pieces.append((positions[index], positions[index + 1], fc, compressed))
        return pieces

    def _runs(self, index: int, paragraphs: bool) -> list[tuple[int, int, bytes, int]]:
        """Pieces of formatting by where they are in the file: (from, to, changes, style)."""
        at, size = self.fib(index)
        data = self.table[at : at + size]
        count = (len(data) - 4) // 8
        runs = []
        for page_index in range(count):
            number = _u32(data, 4 * (count + 1) + page_index * 4) & 0x3FFFFF
            page = self.word[number * 512 : number * 512 + 512]
            if len(page) < 512:
                continue
            total = page[511]
            for item in range(total):
                start, end = _u32(page, item * 4), _u32(page, item * 4 + 4)
                if paragraphs:
                    offset = page[4 * (total + 1) + item * 13] * 2
                    if not offset:
                        runs.append((start, end, b"", 0))
                        continue
                    length = page[offset]
                    if length == 0:
                        length = page[offset + 1] * 2
                        body = page[offset + 2 : offset + 2 + length]
                    else:
                        body = page[offset + 1 : offset + 1 + length * 2 - 1]
                    runs.append((start, end, body[2:], _u16(body, 0)))
                else:
                    offset = page[4 * (total + 1) + item] * 2
                    body = page[offset + 1 : offset + 1 + page[offset]] if offset else b""
                    runs.append((start, end, body, 0))
        runs.sort(key=lambda run: run[0])
        return runs

    def text(self, start: int, end: int) -> tuple[str, list[int]]:
        """The text from character ``start`` to ``end`` and where each is in the file."""
        out: list[str] = []
        places: list[int] = []
        for piece_start, piece_end, fc, compressed in self.pieces:
            low, high = max(start, piece_start), min(end, piece_end)
            if low >= high:
                continue
            first = low - piece_start
            count = high - low
            if compressed:
                raw = self.word[fc + first : fc + first + count]
                out.append(raw.decode("cp1252", "replace"))
                places.extend(range(fc + first, fc + first + len(raw)))
            else:
                at = fc + first * 2
                raw = self.word[at : at + count * 2]
                out.append(raw.decode("utf-16-le", "replace"))
                places.extend(range(at, at + len(raw), 2))
        text = "".join(out)
        return text, places[: len(text)]

    def chars_at(self, fc: int, style: int) -> _Chars:
        index = bisect.bisect_right(self.char_starts, fc) - 1
        if index >= 0:
            start, end, _, _ = self.char_runs[index]
            if not start <= fc < end:
                index = -1
        key = (index, style)
        found = self._chars_cache.get(key)
        if found is None:
            found = self.default_chars.apply(self.styles.chars_grpprl(style), self.styles)
            if index >= 0 and self.char_runs[index][2]:
                found = found.apply(self.char_runs[index][2], self.styles)
            self._chars_cache[key] = found
        return found

    def para_at(self, fc: int) -> tuple[_Para, int]:
        index = bisect.bisect_right(self.para_starts, fc) - 1
        if index < 0 or not self.para_runs[index][0] <= fc < self.para_runs[index][1]:
            return _Para(), 0
        found = self._paras_cache.get(index)
        if found is None:
            _, _, grpprl, style = self.para_runs[index]
            para = _Para().apply(self.styles.paras_grpprl(style))
            level = self._level(para.apply(grpprl))
            if level is not None:
                para = para.apply(level.grpprl_para)
            found = (para.apply(grpprl), style)
            self._paras_cache[index] = found
        return found

    def _level(self, para: _Para) -> _Level | None:
        found = self.lists.get(para.list_id)
        if found and para.list_level < len(found.levels):
            return found.levels[para.list_level]
        return None

    # -- pictures --

    def picture(self, place: int) -> str:
        if not self.data or place <= 0 or place + 0x44 > len(self.data):
            return ""
        size = _u32(self.data, place)
        header = _u16(self.data, place + 4)
        block = self.data[place : place + size]
        width = _i16(block, 0x1C) * TWIP * (_u16(block, 0x20) or 1000) / 1000
        height = _i16(block, 0x1E) * TWIP * (_u16(block, 0x22) or 1000) / 1000
        picture = None
        for mark, ending in ((b"\x89PNG\r\n\x1a\n", b"IEND\xaeB`\x82"), (b"\xff\xd8\xff", None)):
            found = block.find(mark, header)
            if found < 0:
                continue
            if ending is not None:
                end = block.find(ending, found)
                picture = block[found : end + len(ending)] if end > 0 else None
            else:
                picture = block[found:]
            break
        if not picture:
            return ""
        suffix = _picture_suffix(picture)
        if suffix == ".other":
            picture = _to_png(picture)
            if picture is None:
                return ""
            suffix = ".png"
        name = f"doc{self.pictures}{suffix}"
        self.pictures += 1
        self.archive.add(picture, name)
        style = f' style="width:{width:.1f}pt;height:{height:.1f}pt"' if width > 1 else ""
        return f'<img src="{name}"{style}/>'

    # -- the HTML --

    def span_css(self, chars: _Chars) -> str:
        css = [f"font-size:{chars.size:.1f}pt"]
        if chars.font < len(self.font_names):
            css.append(f"font-family:{self.fonts.css_family(self.font_names[chars.font])}")
        css.append(f"font-weight:{'bold' if chars.bold else 'normal'}")
        css.append(f"font-style:{'italic' if chars.italic else 'normal'}")
        lines = [
            name
            for name, on in (("underline", chars.underline), ("line-through", chars.strike))
            if on
        ]
        css.append(f"text-decoration:{' '.join(lines) or 'none'}")
        css.append(f"color:#{chars.color or '000000'}")
        if chars.highlight:
            css.append(f"background-color:{chars.highlight}")
        if chars.caps:
            css.append("text-transform:uppercase")
        return ";".join(css)

    def paragraphs(self, start: int, end: int, notes: bool = False) -> list[str]:
        text, places = self.text(start, end)
        out: list[str] = []
        rows: list[list[tuple[list[str], int | None, int | None]]] = []
        cells: list[list[str]] = []
        cell: list[str] = []
        table_bordered = False
        counters: dict[int, list[int]] = {}
        break_next = False
        field_stack: list[dict] = []
        pieces: list[str] = []
        current: tuple | None = None
        current_text: list[str] = []

        def close_span() -> None:
            nonlocal current
            if current is not None and current_text:
                chars = current[1]
                body = html.escape("".join(current_text)).replace("\t", _TAB)
                body = body.replace("\x0b", "<br/>")
                css = self.span_css(chars)
                piece = f'<span style="{css}">{body}</span>'
                if chars.position == "super":
                    piece = f"<sup>{piece}</sup>"
                elif chars.position == "sub":
                    piece = f"<sub>{piece}</sub>"
                link = current[2]
                if link and re.match(r"(https?|mailto|ftp):", link, re.IGNORECASE):
                    piece = f'<a href="{html.escape(link)}">{piece}</a>'
                pieces.append(piece)
            current_text.clear()
            current = None

        def flush_table() -> None:
            nonlocal rows, table_bordered
            if not rows:
                return
            border = "border:0.5pt solid #000000;" if table_bordered else ""
            # Rows may end their cells at different places: a cell covers as
            # many columns of the whole table as edges fall inside it.
            edges = sorted({right for row in rows for _, _, right in row if right is not None})
            html_rows = []
            for row in rows:
                tds = []
                for content, left, right in row:
                    style = f"vertical-align:top;padding:1pt 5pt;{border}"
                    span = 1
                    if left is not None and right is not None:
                        style += f"width:{max(right - left, 0) * TWIP:.1f}pt;"
                        span = max(sum(1 for edge in edges if left + 5 < edge <= right + 5), 1)
                    colspan = f' colspan="{span}"' if span > 1 else ""
                    tds.append(f'<td{colspan} style="{style}">{"".join(content)}</td>')
                html_rows.append(f"<tr>{''.join(tds)}</tr>")
            out.append(
                '<table style="border-collapse:collapse;margin:0 0 6pt 0">'
                f"{''.join(html_rows)}</table>"
            )
            rows = []
            table_bordered = False

        def end_paragraph(mark_index: int) -> None:
            nonlocal break_next, cells, cell, table_bordered
            close_span()
            body = "".join(pieces)
            pieces.clear()
            fc = places[mark_index] if mark_index < len(places) else 0
            para, style = self.para_at(fc)
            if para.row_end:
                close_row(para)
                return
            heading = self.styles.heading(style)
            if para.outline < 9:
                heading = para.outline + 1
            label = ""
            level = self._level(para)
            if level is not None and level.nfc != 255:
                count = counters.setdefault(para.list_id, [0] * 9)
                count[para.list_level] += 1
                for deeper in range(para.list_level + 1, 9):
                    count[deeper] = 0
                found = self.lists[para.list_id]

                def number(match: re.Match) -> str:
                    which = ord(match.group(0))
                    lvl = found.levels[which] if which < len(found.levels) else level
                    value = lvl.start - 1 + max(count[which], 1)
                    if lvl.nfc == 23:
                        return ""
                    return _format_number(value, _NFC.get(lvl.nfc, "decimal"))

                if level.nfc == 23:
                    label = _bullet(level.text)
                else:
                    label = re.sub(r"[\x00-\x08]", number, level.text)
            chars = self.chars_at(fc, style)
            if label:
                css = self.span_css(chars)
                body = f'<span style="{css}">{html.escape(label)}</span>   {body}'
            if not re.sub(r"<[^>]+>|\s", "", body) and "<img" not in body:
                body = f'<span style="font-size:{chars.size:.1f}pt"> </span>'
            css = [
                f"text-align:{['left', 'center', 'right', 'justify'][para.align & 3]}",
                f"margin:{para.before * TWIP:.1f}pt {max(para.right, 0) * TWIP:.1f}pt "
                f"{para.after * TWIP:.1f}pt {max(para.left, 0) * TWIP:.1f}pt",
            ]
            if para.first:
                css.append(f"text-indent:{para.first * TWIP:.1f}pt")
            if para.line and para.line_multiple:
                css.append(f"line-height:{max(abs(para.line) / 240, 0.5) * 1.15:.2f}")
            elif para.line:
                css.append(f"line-height:{abs(para.line) * TWIP:.1f}pt")
            else:
                css.append("line-height:1.15")
            if (break_next or para.page_break) and not para.in_table:
                css.append("page-break-before:always")
                break_next = False
            tag = f"h{min(heading, 6)}" if heading and not notes else "p"
            paragraph = f'<{tag} style="{";".join(css)};">{body}</{tag}>'
            if para.in_table:
                cell.append(paragraph)
                if text[mark_index] == "\x07":
                    cells.append(cell)
                    cell = []
            else:
                flush_table()
                out.append(paragraph)

        def close_row(para: _Para) -> None:
            nonlocal cells, cell, table_bordered
            if cell:
                cells.append(cell)
                cell = []
            row: list[tuple[list[str], int | None, int | None]] = []
            definition = para.table
            count = definition[2] if len(definition) > 3 else 0
            if count and len(cells) == count:
                edges = [_i16(definition, 3 + i * 2) for i in range(count + 1)]
                cells_at = 3 + (count + 1) * 2
                for index in range(count):
                    at = cells_at + index * 20
                    joined = at + 20 <= len(definition) and _u16(definition, at) & 3 == 2
                    if joined and row:  # joined to the cell before it
                        content, left, _ = row[-1]
                        row[-1] = (content + cells[index], left, edges[index + 1])
                    else:
                        row.append((cells[index], edges[index], edges[index + 1]))
                    if at + 20 <= len(definition) and any(
                        definition[at + 5 + side * 4] not in (0, 0xFF) for side in range(4)
                    ):
                        table_bordered = True
            else:
                row = [(content, None, None) for content in cells]
            if para.borders:
                table_bordered = True
            rows.append(row)
            cells = []

        for index, char in enumerate(text):
            fc = places[index] if index < len(places) else 0
            if char in "\r\x07":
                end_paragraph(index)
                continue
            if char == "\x13":
                close_span()
                field_stack.append({"instruction": [], "result": False})
                continue
            if char == "\x14" and field_stack:
                close_span()
                found = re.search(r'HYPERLINK\s+"([^"]+)"', "".join(field_stack[-1]["instruction"]))
                field_stack[-1]["result"] = True
                field_stack[-1]["link"] = found.group(1) if found else None
                continue
            if char == "\x15" and field_stack:
                close_span()
                field_stack.pop()
                continue
            if field_stack and not field_stack[-1]["result"]:
                field_stack[-1]["instruction"].append(char)
                continue
            if char == "\x0c":
                close_span()
                break_next = True
                continue
            style = self.para_at(fc)[1]
            chars = self.chars_at(fc, style)
            if chars.hidden:
                continue
            if chars.special or char in "\x01\x02\x05\x08":
                if char == "\x01" and chars.picture >= 0:
                    close_span()
                    pieces.append(self.picture(chars.picture))
                elif char == "\x02":
                    close_span()
                    self.note_number += 1
                    size = max(chars.size * 0.65, 5)
                    pieces.append(f'<sup><span style="font-size:{size:.1f}pt">')
                    pieces.append(f"{self.note_number}</span></sup>")
                continue
            if char in "\x00\x1f\x0e":
                continue
            if char == "\x1e":
                char = "‑"
            elif char == "\xa0":
                char = " "
            link = next((f.get("link") for f in reversed(field_stack) if f.get("link")), None)
            key = (id(chars), link)
            if current is None or current[0] != key:
                close_span()
                current = (key, chars, link)
            current_text.append(char)
        close_span()
        if pieces:
            out.append(f"<p>{''.join(pieces)}</p>")
            pieces.clear()
        if cell:
            cells.append(cell)
        if cells:
            rows.append([(content, None, None) for content in cells])
        flush_table()
        return out

    def section(self) -> Section:
        section = Section(width=12240 * TWIP, height=15840 * TWIP)
        section.margins = (1440 * TWIP, 1800 * TWIP, 1440 * TWIP, 1800 * TWIP)
        at, size = self.fib(6)
        data = self.table[at : at + size]
        if len(data) >= 20:
            count = (len(data) - 4) // 16
            place = _u32(data, 4 * (count + 1) + 2)
            if place != 0xFFFFFFFF and place + 2 <= len(self.word):
                length = _u16(self.word, place)
                grpprl = self.word[place + 2 : place + 2 + length]
                values: dict[int, int] = {}
                for sprm, op in _sprms(grpprl):
                    if sprm in (0xB01F, 0xB020, 0xB021, 0xB022):
                        values[sprm] = _u16(op, 0)
                    elif sprm in (0x9023, 0x9024):
                        values[sprm] = abs(_i16(op, 0))
                width = values.get(0xB01F, 0) * TWIP
                height = values.get(0xB020, 0) * TWIP
                if 72 < width < 14400 and 72 < height < 14400:
                    section.width, section.height = width, height
                top, bottom = values.get(0x9023), values.get(0x9024)
                left, right = values.get(0xB021), values.get(0xB022)
                old = section.margins
                section.margins = (
                    top * TWIP if top is not None else old[0],
                    right * TWIP if right is not None else old[1],
                    bottom * TWIP if bottom is not None else old[2],
                    left * TWIP if left is not None else old[3],
                )
        return section


def is_doc(path: str | Path) -> bool:
    try:
        return OleFile.open(path).exists("WordDocument")
    except OleError:
        return False


def convert(source: str | Path, target: str | Path, fonts: Fonts | None = None) -> int:
    """Write the Word 97-2003 document ``source`` as the PDF ``target``.
    Returns its pages. Raises ``WordImportError`` if it cannot be read."""
    try:
        ole = OleFile.open(source)
    except OleError as error:
        raise WordImportError(str(error)) from error
    if not ole.exists("WordDocument"):
        raise WordImportError("not a Word document")
    fonts = fonts if fonts is not None else Fonts()
    archive = pymupdf.Archive()
    reader = _Reader(ole, fonts, archive)
    length = min(max(reader.text_length, 0), _MAX_CHARACTERS)
    section = reader.section()
    section.html = reader.paragraphs(0, length)
    if reader.notes_length > 0:
        reader.note_number = 0
        notes = reader.paragraphs(length, length + min(reader.notes_length, _MAX_CHARACTERS), True)
        if notes:
            section.html.append('<hr style="width:30%;text-align:left"/>')
            section.html.append(f'<div style="font-size:9pt">{"".join(notes)}</div>')
    face_css, face_files = fonts.css()
    for name, path in face_files:
        with contextlib.suppress(OSError):
            archive.add(_without_ligatures(path.read_bytes()), name)
    return write_pages([section], lambda key: "", archive, BASE_CSS + face_css, Path(target))
