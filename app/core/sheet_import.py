"""Excel books (``.xlsx`` and the old ``.xls``) as PDF, without Excel.

Each sheet is written as a table, as Excel prints it: the columns with their
widths, the letters with their font, bold, colour and fill, the borders, the
joined cells and the numbers and dates with their format (in Spanish: «1.234,50»,
«30/11/2026»). A sheet that does not fit across an A4 goes on its side; one
that does not fit either is cut in blocks of columns, one after the other.
Each sheet starts a page and is an entry of the index.

``.xlsx`` is read with openpyxl (already used by «Rellenar en serie»); the old
``.xls`` with ``xls_import``. Both give ``Sheet`` objects to ``write_sheets``.
"""

from __future__ import annotations

import contextlib
import datetime
import decimal
import html
import io
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from app.core.word_import import (
    BASE_CSS,
    Fonts,
    Section,
    WordImportError,
    _without_ligatures,
    write_pages,
)

MAX_CELLS = 200_000  # more than this is a database, not a sheet to read
MAX_SIZE = 100 * 1024 * 1024
GAP = 50  # empty rows or columns in a row that are still shown (more are left out)
DEFAULT_WIDTH = 48.0  # Excel's column of 8.43 characters, in points
_MARGINS = (54.0, 50.4, 54.0, 50.4)  # Excel's normal margins: 1.9 cm and 1.8 cm
_A4 = (595.3, 841.9)
_MIN_SCALE = 0.7

_MONTHS = [
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
]
_DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

# Excel's own number formats, by number (the ones a file may name without
# writing them).
BUILTIN_FORMATS = {
    0: "General",
    1: "0",
    2: "0.00",
    3: "#,##0",
    4: "#,##0.00",
    5: '#,##0 "€";-#,##0 "€"',
    6: '#,##0 "€";[Red]-#,##0 "€"',
    7: '#,##0.00 "€";-#,##0.00 "€"',
    8: '#,##0.00 "€";[Red]-#,##0.00 "€"',
    9: "0%",
    10: "0.00%",
    11: "0.00E+00",
    12: "# ?/?",
    13: "# ??/??",
    14: "dd/mm/yyyy",
    15: "d-mmm-yy",
    16: "d-mmm",
    17: "mmm-yy",
    18: "h:mm AM/PM",
    19: "h:mm:ss AM/PM",
    20: "h:mm",
    21: "h:mm:ss",
    22: "dd/mm/yyyy h:mm",
    37: "#,##0 ;(#,##0)",
    38: "#,##0 ;[Red](#,##0)",
    39: "#,##0.00;(#,##0.00)",
    40: "#,##0.00;[Red](#,##0.00)",
    45: "mm:ss",
    46: "[h]:mm:ss",
    47: "mm:ss.0",
    48: "##0.0E+0",
    49: "@",
}


@dataclass
class Cell:
    value: object = None  # number, text, bool, datetime or None
    number_format: str = "General"
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    size: float = 11.0
    font: str = ""
    color: str | None = None  # "RRGGBB"
    fill: str | None = None
    align: str = ""  # "left", "center", "right", "justify" or "" (by the value)
    vertical: str = "bottom"
    wrap: bool = False
    borders: tuple[bool, bool, bool, bool] = (False, False, False, False)  # top right bottom left


@dataclass
class Sheet:
    name: str
    cells: dict[tuple[int, int], Cell] = field(default_factory=dict)  # (row, column), from 0
    widths: dict[int, float] = field(default_factory=dict)  # points
    default_width: float = DEFAULT_WIDTH
    hidden_rows: set[int] = field(default_factory=set)
    hidden_columns: set[int] = field(default_factory=set)
    merged: list[tuple[int, int, int, int]] = field(default_factory=list)  # first/last row, col
    landscape: bool | None = None  # as the sheet says it is printed, if it says


# -- numbers as Excel shows them --


def _sections(code: str) -> list[str]:
    parts, current, quoted = [], [], False
    escape = False
    for char in code:
        if escape:
            current.append(char)
            escape = False
        elif char == "\\":
            current.append(char)
            escape = True
        elif char == '"':
            quoted = not quoted
            current.append(char)
        elif char == ";" and not quoted:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return parts


def _plain(section: str) -> str:
    """The format without colours, conditions and locale marks."""
    section = re.sub(
        r"\[(?:Red|Black|Blue|Green|White|Yellow|Magenta|Cyan|Color\s*\d+)\]",
        "",
        section,
        flags=re.IGNORECASE,
    )
    section = re.sub(r"\[[<>=][^\]]*\]", "", section)
    section = re.sub(r"\[\$([^\]-]*)(?:-[^\]]*)?\]", lambda m: f'"{m.group(1)}"', section)
    return section


def _is_date_format(code: str) -> bool:
    bare = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", _plain(_sections(code)[0]))
    return bool(re.search(r"[dDyY]|[hH]|[sS]|(?<![#0])[mM]", bare)) and not re.search(
        r"[#0?]", bare.replace("ss.0", "").replace(".0", "")
    )


def is_date_format(code: str) -> bool:
    return code not in ("General", "@", "") and _is_date_format(code)


def excel_date(serial: float, base_1904: bool = False) -> datetime.datetime | None:
    """The day and time a number of days stands for (Excel's way of keeping dates)."""
    if serial < 0 or serial > 2958465:
        return None
    start = datetime.datetime(1904, 1, 1) if base_1904 else datetime.datetime(1899, 12, 30)
    if not base_1904 and serial < 60:
        serial += 1  # Excel thinks 1900 was a leap year
    return start + datetime.timedelta(days=serial)


def _group(digits: str) -> str:
    out = []
    while len(digits) > 3:
        out.insert(0, digits[-3:])
        digits = digits[:-3]
    out.insert(0, digits)
    return ".".join(out)


def _general(value: float) -> str:
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    if abs(value) >= 1e11 or abs(value) < 1e-9:
        number, exponent = f"{value:.5E}".split("E")
        number = number.rstrip("0").rstrip(".").replace(".", ",")
        return f"{number}E{exponent[0]}{int(exponent[1:]):02d}"
    text = f"{value:.10g}"
    if "e" in text:
        text = f"{value:.9f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def _literal(part: str) -> str:
    """The text a piece of a format shows as it is."""
    out = []
    index = 0
    while index < len(part):
        char = part[index]
        if char == '"':
            end = part.find('"', index + 1)
            end = len(part) if end < 0 else end
            out.append(part[index + 1 : end])
            index = end + 1
            continue
        if char == "\\" and index + 1 < len(part):
            out.append(part[index + 1])
            index += 2
            continue
        if char == "_" and index + 1 < len(part):
            out.append(" ")
            index += 2
            continue
        if char == "*" and index + 1 < len(part):
            index += 2
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _number(value: float, section: str) -> str:
    section = _plain(section)
    # The format is what goes before the number, the number and what follows;
    # texts in quotes are hidden while looking for the number.
    hidden = re.sub(r'"[^"]*"|\\.', lambda match: "\x00" * len(match.group(0)), section)
    found = re.search(r"[#0?][#0?,.]*(?:[eE][+-][#0]+)?", hidden)
    if not found:
        return _literal(section)
    prefix, pattern, suffix = (
        section[: found.start()],
        section[found.start() : found.end()],
        section[found.end() :],
    )
    if "%" in hidden:
        value *= 100
    thousands = re.search(r"(,+)$", pattern.split(".")[0])
    if thousands and "." not in pattern:  # «#,##0,» shows thousands
        value /= 1000 ** len(thousands.group(1))
        pattern = pattern[: -len(thousands.group(1))]
    if re.search(r"[eE][+-]", pattern):
        mantissa = re.split(r"[eE]", pattern)[0]
        decimals = len(mantissa.split(".")[1]) if "." in mantissa else 0
        number, exponent = f"{value:.{decimals}E}".split("E")
        text = f"{number.replace('.', ',')}E{exponent[0]}{int(exponent[1:]):02d}"
        return _literal(prefix) + text + _literal(suffix)
    integer, _, fraction = pattern.partition(".")
    decimals = sum(1 for char in fraction if char in "0#?")
    least_decimals = fraction.count("0")
    # Excel rounds halves up (2,5 → 3), not to the even number as Python does.
    exact = decimal.Decimal(repr(abs(value))).quantize(
        decimal.Decimal(1).scaleb(-decimals), rounding=decimal.ROUND_HALF_UP
    )
    rounded = float(exact)
    whole_text, _, fraction_text = f"{exact:f}".partition(".")
    if decimals > least_decimals:
        fraction_text = fraction_text[: max(len(fraction_text.rstrip("0")), least_decimals)]
    least_digits = integer.replace(",", "").count("0")
    if least_digits:
        whole_text = whole_text.rjust(least_digits, "0")
    elif whole_text == "0" and fraction_text:
        whole_text = ""  # «#.00» shows «,50»
    if "," in integer:
        whole_text = _group(whole_text)
    text = whole_text + ("," + fraction_text if fraction_text else "") or "0"
    if value < 0 and rounded != 0:
        text = "-" + text
    return _literal(prefix) + text + _literal(suffix)


def _date(moment: datetime.datetime, section: str) -> str:
    section = _plain(section)
    twelve = bool(re.search(r"AM/PM|A/P", section, re.IGNORECASE))
    tokens = re.findall(
        r'"[^"]*"|\\.|\[h+\]|\[m+\]|\[s+\]|AM/PM|A/P|y+|m+|d+|h+|s+(?:\.0+)?|.',
        section,
        re.IGNORECASE,
    )
    out = []
    for index, token in enumerate(tokens):
        lower = token.lower()
        if token.startswith('"') or token.startswith("\\"):
            out.append(_literal(token))
        elif lower.startswith("y"):
            out.append(str(moment.year) if len(token) > 2 else f"{moment.year % 100:02d}")
        elif lower.startswith("d"):
            if len(token) >= 4:
                out.append(_DAYS[moment.weekday()])
            elif len(token) == 3:
                out.append(_DAYS[moment.weekday()][:3])
            else:
                out.append(f"{moment.day:0{len(token)}d}")
        elif lower.startswith("m") and not lower.startswith("[m"):
            before = [t.lower() for t in tokens[:index] if t.strip() and t not in ":/-. "]
            after = [t.lower() for t in tokens[index + 1 :] if t.strip() and t not in ":/-. "]
            minute = (before and before[-1].startswith(("h", "[h"))) or (
                after and after[0].startswith("s")
            )
            if minute:
                out.append(f"{moment.minute:0{min(len(token), 2)}d}")
            elif len(token) >= 5:
                out.append(_MONTHS[moment.month - 1][0])
            elif len(token) == 4:
                out.append(_MONTHS[moment.month - 1])
            elif len(token) == 3:
                out.append(_MONTHS[moment.month - 1][:3])
            else:
                out.append(f"{moment.month:0{len(token)}d}")
        elif lower.startswith("[h"):
            days = moment - datetime.datetime(1899, 12, 30)
            out.append(str(int(days.total_seconds() // 3600)))
        elif lower.startswith("[m"):
            days = moment - datetime.datetime(1899, 12, 30)
            out.append(str(int(days.total_seconds() // 60)))
        elif lower.startswith("h"):
            hour = moment.hour
            if twelve:
                hour = hour % 12 or 12
            out.append(f"{hour:0{min(len(token), 2)}d}")
        elif lower.startswith("s"):
            seconds = moment.second + moment.microsecond / 1e6
            if "." in token:
                places = len(token.split(".")[1])
                out.append(f"{seconds:0{3 + places}.{places}f}".replace(".", ","))
            else:
                out.append(f"{int(seconds):0{min(len(token), 2)}d}")
        elif lower == "am/pm":
            out.append("a. m." if moment.hour < 12 else "p. m.")
        elif lower == "a/p":
            out.append("a" if moment.hour < 12 else "p")
        else:
            out.append(token)
    return "".join(out)


def format_value(value: object, code: str = "General", base_1904: bool = False) -> str:
    """``value`` as Excel shows it with the number format ``code``, in Spanish."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "VERDADERO" if value else "FALSO"
    if isinstance(value, str):
        sections = _sections(code or "General")
        if len(sections) >= 4 and "@" in sections[3]:
            return _literal(_plain(sections[3])).replace("@", value)
        return value
    if isinstance(value, datetime.time):
        value = datetime.datetime.combine(datetime.date(1899, 12, 30), value)
    if isinstance(value, datetime.timedelta):
        value = datetime.datetime(1899, 12, 30) + value
    if isinstance(value, datetime.date) and not isinstance(value, datetime.datetime):
        value = datetime.datetime.combine(value, datetime.time())
    code = code or "General"
    try:
        if isinstance(value, datetime.datetime):
            if not is_date_format(code):
                code = "dd/mm/yyyy" if not (value.hour or value.minute) else "dd/mm/yyyy h:mm"
            return _date(value, _sections(code)[0])
        if not isinstance(value, (int, float)) or math.isnan(value) or math.isinf(value):
            return str(value)
        if code.lower() == "general" or code == "@":
            return _general(value)
        sections = _sections(code)
        if is_date_format(code):
            moment = excel_date(float(value), base_1904)
            return _date(moment, sections[0]) if moment else "#####"
        if value < 0 and len(sections) >= 2 and sections[1].strip():
            return _number(-value, sections[1])
        if value == 0 and len(sections) >= 3 and sections[2].strip():
            return _number(0, sections[2])
        if re.fullmatch(r"\s*General\s*", _plain(sections[0]), re.IGNORECASE):
            return _general(value)
        return _number(value, sections[0])
    except (ValueError, OverflowError, IndexError):
        return _general(value) if isinstance(value, (int, float)) else str(value)


# -- writing the sheets --


def _css_color(color: str | None) -> str | None:
    if not color or not re.fullmatch(r"[0-9A-Fa-f]{6}", color):
        return None
    return f"#{color.upper()}"


def _blocks(widths: list[float], room: float) -> list[tuple[int, int]]:
    """Columns cut in blocks that fit across ``room`` points."""
    blocks, start, used = [], 0, 0.0
    for index, width in enumerate(widths):
        if used and used + width > room:
            blocks.append((start, index))
            start, used = index, 0.0
        used += width
    blocks.append((start, len(widths)))
    return blocks


def _kept(used: set[int]) -> list[int]:
    """The rows (or columns) to show: from the first one to the last one
    used, as Excel prints, but a run of more than ``GAP`` empty ones is left
    out (a cell typed by mistake in row 1,048,576 would be thousands of
    empty pages, and too much for the computer)."""
    kept: list[int] = []
    for number in sorted(used):
        start = kept[-1] + 1 if kept else 0
        if number - start > GAP:
            start = number
        kept.extend(range(start, number + 1))
    return kept


def _sheet_sections(sheet: Sheet, fonts: Fonts, base_1904: bool) -> list[Section]:
    used = [
        key
        for key, cell in sheet.cells.items()
        if cell.value not in (None, "") or cell.fill or any(cell.borders)
    ]
    for first_row, first_col, last_row, last_col in sheet.merged:
        if (first_row, first_col) in sheet.cells:
            # A joined cell reaches as far as it goes, but one joined to the
            # end of the sheet (a million rows) does not make empty pages.
            used.append((min(last_row, first_row + GAP), min(last_col, first_col + GAP)))
    heading = (
        f'<h1 style="font-size:9pt;color:#7F7F7F;margin:0 0 4pt 0;font-weight:normal;">'
        f"{html.escape(sheet.name)}</h1>"
    )
    if not used:
        section = Section(width=_A4[0], height=_A4[1], margins=_MARGINS)
        section.html = [heading]
        return [section]
    rows = [r for r in _kept({row for row, _ in used}) if r not in sheet.hidden_rows]
    columns = [c for c in _kept({col for _, col in used}) if c not in sheet.hidden_columns]
    widths = [sheet.widths.get(c, sheet.default_width) for c in columns]
    # Excel lets a long text run over the empty cells beside it and shows
    # «####» for a number that does not fit; a table cannot, so a column is
    # made as wide as what it holds (up to a limit), for it all to be read.
    merged_starts = {(first_row, first_col) for first_row, first_col, _, _ in sheet.merged}
    for index, c in enumerate(columns):
        needed = widths[index]
        for r in rows:
            cell = sheet.cells.get((r, c))
            if cell is None or cell.wrap or (r, c) in merged_starts or cell.value in (None, ""):
                continue
            text = format_value(cell.value, cell.number_format, base_1904)
            longest = max(text.split("\n"), key=len)
            font = "hebo" if cell.bold else "helv"
            needed = max(needed, pymupdf.get_text_length(longest, font, cell.size) + 6)
        widths[index] = min(needed, max(widths[index], 300.0))
    total = sum(widths)
    portrait_room = _A4[0] - _MARGINS[1] - _MARGINS[3]
    landscape_room = _A4[1] - _MARGINS[1] - _MARGINS[3]
    landscape = sheet.landscape if sheet.landscape is not None else total > portrait_room
    room = landscape_room if landscape else portrait_room
    scale = 1.0
    if total > room:
        scale = max(room / total, _MIN_SCALE)
    page = (_A4[1], _A4[0]) if landscape else _A4
    # Joined cells: where each starts and what it covers.
    spans: dict[tuple[int, int], tuple[int, int]] = {}
    covered: set[tuple[int, int]] = set()
    for first_row, first_col, end_row, end_col in sheet.merged:
        visible_rows = [r for r in rows if first_row <= r <= end_row]
        inside_columns = [c for c in columns if first_col <= c <= end_col]
        for r in visible_rows:
            for c in inside_columns:
                covered.add((r, c))
        covered.discard((first_row, first_col))
        spans[(first_row, first_col)] = (len(visible_rows), end_col)
    blocks = _blocks([width * scale for width in widths], room)
    parts = []
    for block_index, (start, end) in enumerate(blocks):
        block_columns = columns[start:end]
        html_rows = []
        for r in rows:
            tds = []
            for c in block_columns:
                if (r, c) in covered:
                    continue
                cell = sheet.cells.get((r, c))
                span_rows, end_col = spans.get((r, c), (1, c))
                span_cols = sum(1 for col in block_columns if c <= col <= end_col)
                width = (
                    sum(
                        widths[start + i]
                        for i, col in enumerate(block_columns)
                        if c <= col <= end_col
                    )
                    * scale
                )
                style = [f"width:{width:.1f}pt", "padding:0.5pt 2pt", "overflow:hidden"]
                text = ""
                if cell is not None:
                    text = format_value(cell.value, cell.number_format, base_1904)
                    align = cell.align or (
                        "right"
                        if isinstance(cell.value, (int, float, datetime.date, datetime.time))
                        and not isinstance(cell.value, bool)
                        else ("center" if isinstance(cell.value, bool) else "left")
                    )
                    style.append(f"text-align:{align}")
                    vertical = {"center": "middle"}.get(cell.vertical, cell.vertical)
                    style.append(f"vertical-align:{vertical}")
                    style.append(f"font-size:{cell.size * scale:.1f}pt")
                    style.append(f"font-family:{fonts.css_family(cell.font or 'Calibri')}")
                    if cell.bold:
                        style.append("font-weight:bold")
                    if cell.italic:
                        style.append("font-style:italic")
                    decorations = (("underline", cell.underline), ("line-through", cell.strike))
                    lines = [name for name, on in decorations if on]
                    if lines:
                        style.append(f"text-decoration:{' '.join(lines)}")
                    color = _css_color(cell.color)
                    if color:
                        style.append(f"color:{color}")
                    fill = _css_color(cell.fill)
                    if fill:
                        style.append(f"background-color:{fill}")
                    sides = ("top", "right", "bottom", "left")
                    for side, on in zip(sides, cell.borders, strict=True):
                        if on:
                            style.append(f"border-{side}:0.5pt solid #000000")
                else:
                    style.append(f"font-size:{11 * scale:.1f}pt")
                attributes = ""
                if span_cols > 1:
                    attributes += f' colspan="{span_cols}"'
                if span_rows > 1:
                    attributes += f' rowspan="{span_rows}"'
                body = html.escape(text).replace("\n", "<br/>") or " "
                if cell is not None and not cell.wrap and "<br/>" not in body:
                    body = body.replace(" ", " ") if len(text) < 40 else body
                tds.append(f'<td{attributes} style="{";".join(style)}">{body}</td>')
            html_rows.append(f"<tr>{''.join(tds)}</tr>")
        title = heading if block_index == 0 else ""
        page_break = "page-break-before:always;" if block_index else ""
        parts.append(
            f'<div style="{page_break}">{title}'
            f'<table style="border-collapse:collapse;font-family:{fonts.css_family("Calibri")}">'
            f"{''.join(html_rows)}</table></div>"
        )
    section = Section(width=page[0], height=page[1], margins=_MARGINS)
    section.html = parts
    return [section]


def write_sheets(
    sheets: list[Sheet], target: Path, fonts: Fonts | None = None, base_1904: bool = False
) -> int:
    """Write the sheets as the PDF ``target``; each starts a page. Returns the pages."""
    fonts = fonts if fonts is not None else Fonts()
    if sum(len(sheet.cells) for sheet in sheets) > MAX_CELLS:
        raise WordImportError("too many cells")
    sections: list[Section] = []
    for sheet in sheets:
        sections.extend(_sheet_sections(sheet, fonts, base_1904))
    if not sections:
        section = Section(width=_A4[0], height=_A4[1], margins=_MARGINS)
        section.html = ["<p> </p>"]
        sections.append(section)
    archive = pymupdf.Archive()
    face_css, face_files = fonts.css()
    for name, path in face_files:
        with contextlib.suppress(OSError):
            archive.add(_without_ligatures(path.read_bytes()), name)
    return write_pages(sections, lambda key: "", archive, BASE_CSS + face_css, Path(target))


# -- .xlsx, with openpyxl --


def _openpyxl_color(color) -> str | None:
    if color is None:
        return None
    with contextlib.suppress(Exception):
        if color.type == "rgb" and isinstance(color.rgb, str) and len(color.rgb) >= 6:
            return color.rgb[-6:]
        if color.type == "indexed" and color.indexed is not None:
            from openpyxl.styles.colors import COLOR_INDEX

            if color.indexed < len(COLOR_INDEX):
                return COLOR_INDEX[color.indexed][-6:]
        if color.type == "theme":
            return _THEME_COLORS.get(color.theme)
    return None


# Office's own colour theme (the one nearly every book uses), by number.
_THEME_COLORS = {
    0: "FFFFFF",
    1: "000000",
    2: "E7E6E6",
    3: "44546A",
    4: "4472C4",
    5: "ED7D31",
    6: "A5A5A5",
    7: "FFC000",
    8: "5B9BD5",
    9: "70AD47",
}


def read_xlsx(source: Path) -> list[Sheet]:
    try:
        import openpyxl
    except ImportError as error:  # pragma: no cover - it is a dependency
        raise WordImportError("openpyxl missing") from error
    try:
        if source.stat().st_size > MAX_SIZE:
            raise WordImportError("too big")
        data = io.BytesIO(source.read_bytes())
        book = openpyxl.load_workbook(data, data_only=True)
    except WordImportError:
        raise
    except Exception as error:  # openpyxl raises many kinds
        raise WordImportError(f"{type(error).__name__}: {error}") from error
    sheets = []
    count = 0
    for worksheet in book.worksheets:
        if worksheet.sheet_state != "visible":
            continue
        sheet = Sheet(worksheet.title)
        with contextlib.suppress(Exception):
            default = worksheet.sheet_format.defaultColWidth or worksheet.sheet_format.baseColWidth
            if default:
                sheet.default_width = _width_points(float(default))
        for letter, dimension in worksheet.column_dimensions.items():
            with contextlib.suppress(Exception):
                from openpyxl.utils import column_index_from_string

                first = column_index_from_string(letter) - 1
                last = (dimension.max or first + 1) - 1 if dimension.min else first
                first = (dimension.min or first + 1) - 1
                for column in range(first, max(last, first) + 1):
                    if dimension.hidden:
                        sheet.hidden_columns.add(column)
                    if dimension.width:
                        sheet.widths[column] = _width_points(float(dimension.width))
        for number, dimension in worksheet.row_dimensions.items():
            if dimension.hidden:
                sheet.hidden_rows.add(number - 1)
        for merged in worksheet.merged_cells.ranges:
            sheet.merged.append(
                (merged.min_row - 1, merged.min_col - 1, merged.max_row - 1, merged.max_col - 1)
            )
        with contextlib.suppress(Exception):
            orientation = worksheet.page_setup.orientation
            if orientation == "landscape":  # «portrait» is often only the default written
                sheet.landscape = True
        # The cells written in the file, not every cell of its stated size:
        # «A1:XFD1048576» would be seventeen thousand million of them.
        for _place, item in sorted(worksheet._cells.items()):
            if item.value is None and not item.has_style:
                continue
            count += 1
            if count > MAX_CELLS:
                raise WordImportError("too many cells")
            cell = Cell(item.value, item.number_format or "General")
            font = item.font
            if font is not None:
                cell.bold = bool(font.b)
                cell.italic = bool(font.i)
                cell.underline = bool(font.u)
                cell.strike = bool(font.strike)
                cell.size = float(font.sz or 11)
                cell.font = font.name or ""
                color = _openpyxl_color(font.color)
                cell.color = None if color in (None, "000000") else color
            fill = item.fill
            if fill is not None and fill.fill_type == "solid":
                cell.fill = _openpyxl_color(fill.fgColor)
            alignment = item.alignment
            if alignment is not None:
                horizontal = alignment.horizontal or ""
                cell.align = {
                    "centerContinuous": "center",
                    "distributed": "justify",
                    "general": "",
                    "fill": "left",
                }.get(horizontal, horizontal)
                cell.vertical = alignment.vertical or "bottom"
                cell.wrap = bool(alignment.wrap_text)
            border = item.border
            if border is not None:
                cell.borders = tuple(
                    bool(getattr(border, side) and getattr(border, side).style)
                    for side in ("top", "right", "bottom", "left")
                )
            if cell.value is None and not cell.fill and not any(cell.borders):
                continue
            sheet.cells[(item.row - 1, item.column - 1)] = cell
        sheets.append(sheet)
    return sheets


def _width_points(characters: float) -> float:
    """A column width in Excel's characters (of Calibri 11), in points."""
    pixels = math.trunc((256 * characters + math.trunc(128 / 7)) / 256 * 7)
    return max(pixels * 0.75, 2.0)


def is_xlsx(path: str | Path) -> bool:
    import zipfile

    try:
        with zipfile.ZipFile(path) as package:
            return any(name.startswith("xl/") for name in package.namelist())
    except (zipfile.BadZipFile, OSError):
        return False


def convert(source: str | Path, target: str | Path, fonts: Fonts | None = None) -> int:
    """Write the Excel book ``source`` (``.xlsx`` or ``.xls``) as the PDF ``target``."""
    source = Path(source)
    if is_xlsx(source):
        return write_sheets(read_xlsx(source), Path(target), fonts)
    from app.core import xls_import

    sheets, base_1904 = xls_import.read(source)
    return write_sheets(sheets, Path(target), fonts, base_1904)
