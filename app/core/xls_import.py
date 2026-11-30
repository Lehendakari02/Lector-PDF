"""Old Excel books («.xls», Excel 97-2003), read without Excel.

The book is a compound file (see ``ole``) with a «Workbook» stream: a row of
records (Microsoft's [MS-XLS], «BIFF8»). Read here: the sheets and their
cells (numbers, texts, yes/no, the last result of formulas), the number
formats, the letters (font, size, bold, italic, colour), fills, alignment,
borders, column widths, hidden rows and columns and joined cells. The
result is a list of ``sheet_import.Sheet``.
"""

from __future__ import annotations

import struct
from pathlib import Path

from app.core.ole import OleError, OleFile
from app.core.sheet_import import BUILTIN_FORMATS, MAX_CELLS, Cell, Sheet, _width_points
from app.core.word_import import WordImportError

_BOF, _EOF, _SHEET, _SST, _CONTINUE = 0x0809, 0x000A, 0x0085, 0x00FC, 0x003C
_LABELSST, _NUMBER, _RK, _MULRK = 0x00FD, 0x0203, 0x027E, 0x00BD
_LABEL, _RSTRING, _FORMULA, _STRING = 0x0204, 0x00D6, 0x0006, 0x0207
_BOOLERR, _MERGED, _COLINFO, _ROW = 0x0205, 0x00E5, 0x007D, 0x0208
_FORMAT, _XF, _FONT, _DATEMODE = 0x041E, 0x00E0, 0x0031, 0x0022
_FILEPASS, _PALETTE = 0x002F, 0x0092
_DEFCOLWIDTH, _SETUP = 0x0055, 0x00A1

# Excel's 56 colours, as numbers 8 to 63 (a book may change them).
_PALETTE_COLORS = [
    "000000", "FFFFFF", "FF0000", "00FF00", "0000FF", "FFFF00", "FF00FF", "00FFFF",
    "800000", "008000", "000080", "808000", "800080", "008080", "C0C0C0", "808080",
    "9999FF", "993366", "FFFFCC", "CCFFFF", "660066", "FF8080", "0066CC", "CCCCFF",
    "000080", "FF00FF", "FFFF00", "00FFFF", "800080", "800000", "008080", "0000FF",
    "00CCFF", "CCFFFF", "CCFFCC", "FFFF99", "99CCFF", "FF99CC", "CC99FF", "FFCC99",
    "3366FF", "33CCCC", "99CC00", "FFCC00", "FF9900", "FF6600", "666699", "969696",
    "003366", "339966", "003300", "333300", "993300", "993366", "333399", "333333",
]  # fmt: skip
_ERRORS = {0x00: "#¡NULO!", 0x07: "#¡DIV/0!", 0x0F: "#¡VALOR!", 0x17: "#¡REF!",
           0x1D: "#¿NOMBRE?", 0x24: "#¡NUM!", 0x2A: "#N/D"}  # fmt: skip


def _records(stream: bytes):
    at = 0
    while at + 4 <= len(stream):
        kind, length = struct.unpack_from("<HH", stream, at)
        yield at, kind, stream[at + 4 : at + 4 + length]
        at += 4 + length


class _Text:
    """Reads Excel texts, which may go on in the records after (CONTINUE)."""

    def __init__(self, pieces: list[bytes]) -> None:
        self.pieces = pieces
        self.piece = 0
        self.at = 0

    def _need(self, count: int) -> bytes:
        out = bytearray()
        while count > 0 and self.piece < len(self.pieces):
            data = self.pieces[self.piece]
            take = min(count, len(data) - self.at)
            out += data[self.at : self.at + take]
            self.at += take
            count -= take
            if self.at >= len(data):
                self.piece += 1
                self.at = 0
        return bytes(out)

    def u8(self) -> int:
        data = self._need(1)
        return data[0] if data else 0

    def u16(self) -> int:
        data = self._need(2)
        return struct.unpack("<H", data)[0] if len(data) == 2 else 0

    def u32(self) -> int:
        data = self._need(4)
        return struct.unpack("<I", data)[0] if len(data) == 4 else 0

    def string(self) -> str:
        count = self.u16()
        flags = self.u8()
        runs = self.u16() if flags & 0x08 else 0
        extra = self.u32() if flags & 0x04 else 0
        wide = flags & 0x01
        out = []
        while count > 0 and self.piece < len(self.pieces):
            data = self.pieces[self.piece]
            if self.at >= len(data):
                # The letters go on in the next record, which says again
                # whether they take one byte or two.
                self.piece += 1
                self.at = 0
                if self.piece < len(self.pieces):
                    wide = self.u8() & 0x01
                continue
            size = 2 if wide else 1
            take = min(count, (len(data) - self.at) // size)
            if take == 0:
                self.at = len(data)
                continue
            raw = data[self.at : self.at + take * size]
            self.at += take * size
            out.append(raw.decode("utf-16-le" if wide else "latin-1", "replace"))
            count -= take
        self._need(runs * 4 + extra)
        return "".join(out)


def _short_string(data: bytes, at: int, length_size: int = 1) -> str:
    count = data[at] if length_size == 1 else struct.unpack_from("<H", data, at)[0]
    flags = data[at + length_size]
    start = at + length_size + 1
    if flags & 0x01:
        return data[start : start + count * 2].decode("utf-16-le", "replace")
    return data[start : start + count].decode("latin-1", "replace")


def _rk(value: int) -> float:
    if value & 0x02:
        number = float(value >> 2 if not value & 0x80000000 else (value >> 2) - (1 << 30))
    else:
        number = struct.unpack("<d", struct.pack("<Q", (value & 0xFFFFFFFC) << 32))[0]
    return number / 100 if value & 0x01 else number


class _Book:
    def __init__(self, stream: bytes) -> None:
        self.stream = stream
        self.formats: dict[int, str] = dict(BUILTIN_FORMATS)
        self.fonts: list[dict] = []
        self.xfs: list[dict] = []
        self.palette = list(_PALETTE_COLORS)
        self.strings: list[str] = []
        self.sheets: list[tuple[str, int, int]] = []  # name, where, visibility
        self.base_1904 = False
        self._globals()

    def _globals(self) -> None:
        records = []
        for _, kind, data in _records(self.stream):
            records.append((kind, data))
            if kind == _EOF:
                break
        index = 0
        while index < len(records):
            kind, data = records[index]
            if kind == _FILEPASS:
                raise WordImportError("password")
            if kind == _SHEET and len(data) >= 8:
                where = struct.unpack_from("<I", data, 0)[0]
                visibility, sheet_type = data[4] & 3, data[5]
                if sheet_type == 0:  # a worksheet (not a chart or a macro sheet)
                    self.sheets.append((_short_string(data, 6), where, visibility))
            elif kind == _FONT and len(data) >= 15:
                height, options, color, weight = struct.unpack_from("<HHHH", data, 0)
                underline = data[10]
                self.fonts.append(
                    {
                        "size": height / 20,
                        "italic": bool(options & 0x02),
                        "strike": bool(options & 0x08),
                        "bold": weight >= 700,
                        "color": color,
                        "underline": underline != 0,
                        "name": _short_string(data, 14),
                    }
                )
                if len(self.fonts) == 4:
                    self.fonts.append(self.fonts[0])  # number 4 is never used
            elif kind == _FORMAT and len(data) >= 5:
                number = struct.unpack_from("<H", data, 0)[0]
                self.formats[number] = _short_string(data, 2, 2)
            elif kind == _XF and len(data) >= 20:
                font, number_format, kinds, align = struct.unpack_from("<HHHB", data, 0)
                lines = struct.unpack_from("<I", data, 10)[0]
                fill = struct.unpack_from("<I", data, 14)[0]
                colors = struct.unpack_from("<H", data, 18)[0]
                self.xfs.append(
                    {
                        "font": font,
                        "format": number_format,
                        "align": align & 0x07,
                        "wrap": bool(align & 0x08),
                        "vertical": (align >> 4) & 0x07,
                        "borders": (
                            bool((lines >> 8) & 0xF),  # top
                            bool((lines >> 4) & 0xF),  # right
                            bool((lines >> 12) & 0xF),  # bottom
                            bool(lines & 0xF),  # left
                        ),
                        "pattern": (fill >> 26) & 0x3F,
                        "fill": colors & 0x7F,
                    }
                )
            elif kind == _DATEMODE and len(data) >= 2:
                self.base_1904 = bool(struct.unpack_from("<H", data, 0)[0])
            elif kind == _PALETTE and len(data) >= 2:
                count = struct.unpack_from("<H", data, 0)[0]
                for number in range(min(count, 56)):
                    r, g, b = data[2 + number * 4 : 5 + number * 4]
                    self.palette[number] = f"{r:02X}{g:02X}{b:02X}"
            elif kind == _SST:
                pieces = [data[8:]]
                while index + 1 < len(records) and records[index + 1][0] == _CONTINUE:
                    index += 1
                    pieces.append(records[index][1])
                total = struct.unpack_from("<I", data, 4)[0] if len(data) >= 8 else 0
                reader = _Text(pieces)
                for _ in range(total):
                    if reader.piece >= len(pieces):
                        break
                    self.strings.append(reader.string())
            index += 1

    def color(self, number: int) -> str | None:
        if 8 <= number < 64:
            return self.palette[number - 8]
        if number < 8:
            return _PALETTE_COLORS[number]
        return None  # the window's own colours (automatic)

    def cell(self, value: object, xf_number: int) -> Cell:
        xf = self.xfs[xf_number] if 0 <= xf_number < len(self.xfs) else {}
        cell = Cell(value, self.formats.get(xf.get("format", 0), "General"))
        font_number = xf.get("font", 0)
        font = self.fonts[font_number] if font_number < len(self.fonts) else {}
        if font:
            cell.bold, cell.italic = font["bold"], font["italic"]
            cell.underline, cell.strike = font["underline"], font["strike"]
            cell.size, cell.font = font["size"], font["name"]
            color = self.color(font["color"])
            cell.color = None if color in (None, "000000") else color
        if xf:
            cell.align = {1: "left", 2: "center", 3: "right", 5: "justify", 6: "center"}.get(
                xf["align"], ""
            )
            cell.vertical = {0: "top", 1: "middle", 2: "bottom"}.get(xf["vertical"], "bottom")
            cell.wrap = xf["wrap"]
            cell.borders = xf["borders"]
            if xf["pattern"] == 1:
                cell.fill = self.color(xf["fill"])
        return cell

    def sheet(self, name: str, where: int, counter: list[int]) -> Sheet:
        sheet = Sheet(name)
        last_formula: tuple[int, int, int] | None = None
        for _, kind, data in _records(self.stream[where:]):
            if kind == _EOF:
                break
            cell_at: tuple[int, int] | None = None
            if kind in (_LABELSST, _NUMBER, _RK, _LABEL, _RSTRING, _BOOLERR, _FORMULA):
                if len(data) < 6:
                    continue
                row, column, xf = struct.unpack_from("<HHH", data, 0)
                cell_at = (row, column)
                value: object = None
                if kind == _LABELSST and len(data) >= 10:
                    number = struct.unpack_from("<I", data, 6)[0]
                    value = self.strings[number] if number < len(self.strings) else ""
                elif kind == _NUMBER and len(data) >= 14:
                    value = struct.unpack_from("<d", data, 6)[0]
                elif kind == _RK and len(data) >= 10:
                    value = _rk(struct.unpack_from("<I", data, 6)[0])
                elif kind in (_LABEL, _RSTRING):
                    value = _short_string(data, 6, 2)
                elif kind == _BOOLERR and len(data) >= 8:
                    value = bool(data[6]) if data[7] == 0 else _ERRORS.get(data[6], "#¡ERROR!")
                elif kind == _FORMULA and len(data) >= 14:
                    result = data[6:14]
                    if result[6:8] == b"\xff\xff":
                        if result[0] == 0:
                            last_formula = (row, column, xf)
                            continue  # the text comes in the next record
                        if result[0] == 1:
                            value = bool(result[2])
                        elif result[0] == 2:
                            value = _ERRORS.get(result[2], "#¡ERROR!")
                        else:
                            value = ""
                    else:
                        value = struct.unpack("<d", result)[0]
                sheet.cells[cell_at] = self.cell(value, xf)
            elif kind == _STRING and last_formula is not None:
                row, column, xf = last_formula
                sheet.cells[(row, column)] = self.cell(_short_string(data, 0, 2), xf)
                last_formula = None
                counter[0] += 1
            elif kind == _MULRK and len(data) >= 6:
                row, first = struct.unpack_from("<HH", data, 0)
                count = (len(data) - 6) // 6
                for index in range(count):
                    xf, raw = struct.unpack_from("<HI", data, 4 + index * 6)
                    sheet.cells[(row, first + index)] = self.cell(_rk(raw), xf)
                counter[0] += count
            elif kind == _MERGED and len(data) >= 2:
                count = struct.unpack_from("<H", data, 0)[0]
                for index in range(count):
                    if 2 + index * 8 + 8 > len(data):
                        break
                    r1, r2, c1, c2 = struct.unpack_from("<HHHH", data, 2 + index * 8)
                    sheet.merged.append((r1, c1, r2, c2))
            elif kind == _COLINFO and len(data) >= 10:
                first, last, width, _, options = struct.unpack_from("<HHHHH", data, 0)
                for column in range(first, min(last, 255) + 1):
                    if options & 0x01:
                        sheet.hidden_columns.add(column)
                    sheet.widths[column] = _width_points(width / 256)
            elif kind == _DEFCOLWIDTH and len(data) >= 2:
                sheet.default_width = _width_points(struct.unpack_from("<H", data, 0)[0] + 0.71)
            elif kind == _ROW and len(data) >= 16:
                row = struct.unpack_from("<H", data, 0)[0]
                if struct.unpack_from("<I", data, 12)[0] & 0x20:
                    sheet.hidden_rows.add(row)
            elif kind == _SETUP and len(data) >= 12:
                options = struct.unpack_from("<H", data, 10)[0]
                if not options & 0x04 and not options & 0x02:  # said, and on its side
                    sheet.landscape = True
            if cell_at is not None:
                counter[0] += 1
            if counter[0] > MAX_CELLS:
                raise WordImportError("too many cells")
        # Cells with nothing to show (only a format) are not kept.
        for key in [k for k, c in sheet.cells.items() if c.value in (None, "") and not c.fill
                    and not any(c.borders)]:  # fmt: skip
            del sheet.cells[key]
        return sheet


def read(source: str | Path) -> tuple[list[Sheet], bool]:
    """The sheets of the book, and whether its dates count from 1904."""
    try:
        ole = OleFile.open(source)
        name = "Workbook" if ole.exists("Workbook") else "Book"
        if ole.exists("EncryptedPackage"):
            raise WordImportError("password")
        stream = ole.read(name)
    except OleError as error:
        raise WordImportError(str(error)) from error
    if len(stream) < 8 or struct.unpack_from("<H", stream, 0)[0] != _BOF:
        raise WordImportError("not an Excel 97-2003 book")
    if struct.unpack_from("<H", stream, 4)[0] != 0x0600:
        raise WordImportError("Excel 5 or older")
    book = _Book(stream)
    counter = [0]
    sheets = [
        book.sheet(name, where, counter)
        for name, where, visibility in book.sheets
        if visibility == 0 and where < len(stream)
    ]
    return sheets, book.base_1904


def is_xls(path: str | Path) -> bool:
    try:
        ole = OleFile.open(path)
    except OleError:
        return False
    return ole.exists("Workbook") or ole.exists("Book")
