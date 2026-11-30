"""Opening RTF documents (.rtf): written as a PDF that looks like the original.

RTF is plain text with commands between braces, the format WordPad and many
old programs save. It is read here command by command (letters, paragraphs,
tables, pictures, links, footnotes, headers and footers, page size) and
given to MuPDF as HTML, the same way as Word documents (``word_import``).

Nothing here needs Word nor any library besides PyMuPDF.
"""

from __future__ import annotations

import contextlib
import html
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

import pymupdf

from app.core.word_import import (
    BASE_CSS,
    TWIP,
    Fonts,
    Section,
    WordImportError,
    _bullet,
    _picture_suffix,
    _to_png,
    _without_ligatures,
    write_pages,
)

MAX_SIZE = 200 * 1024 * 1024
_TOKEN = re.compile(
    rb"\\([a-zA-Z]{1,32})(-?\d{1,10})? ?|\\'([0-9a-fA-F]{2})|\\(.)|([{}])|([^\\{}\r\n]+)|[\r\n]+",
    re.DOTALL,
)

# Groups whose text is not part of the document.
_SKIP = {
    "fonttbl",
    "colortbl",
    "stylesheet",
    "info",
    "listtable",
    "listoverridetable",
    "revtbl",
    "rsidtbl",
    "generator",
    "xmlnstbl",
    "themedata",
    "colorschememapping",
    "latentstyles",
    "datastore",
    "pgdsctbl",
    "filetbl",
    "nonshppict",
    "fldinst",
    "bkmkstart",
    "bkmkend",
    "object",
    "objdata",
    "pn",
    "annotation",
    "atnid",
    "atnauthor",
    "headerl",
    "headerf",
    "footerl",
    "footerf",
    "template",
    "docvar",
    "xmlopen",
    "mmathPr",
    "wgrffmtfilter",
    "listpicture",
    "pnseclvl",
    "userprops",
    "background",
    "shpinst",
    "sp",
    "sn",
    "sv",
    "do",
}
# Starred groups (\*) that hold text to show.
_KEEP_STARRED = {"shppict", "pict"}

_HIGHLIGHT = {
    1: "#000000",
    2: "#0000ff",
    3: "#00ffff",
    4: "#00ff00",
    5: "#ff00ff",
    6: "#ff0000",
    7: "#ffff00",
    9: "#000080",
    10: "#008080",
    11: "#008000",
    12: "#800080",
    13: "#800000",
    14: "#808000",
    15: "#808080",
    16: "#c0c0c0",
}


@dataclass
class _Chars:
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    size: float = 12.0
    color: int = 0
    background: int = 0
    font: int = -1
    vert: str = ""
    hidden: bool = False
    caps: bool = False


@dataclass
class _Para:
    align: str = "left"
    left: float = 0
    right: float = 0
    first: float = 0
    before: float = 0
    after: float = 0
    line: float = 0
    line_multiple: bool = False
    in_table: bool = False
    break_before: bool = False


@dataclass
class _State:
    chars: _Chars = field(default_factory=_Chars)
    para: _Para = field(default_factory=_Para)
    destination: str = ""  # "" for the text; or fonttbl, colortbl, pict, header…
    skip: bool = False
    unicode_skip: int = 1


@dataclass
class _Cell:
    right: float = 0  # where it ends, from the left margin
    merge: str = ""  # "first" / "next" (joined across), "vfirst" / "vnext" (down)
    background: int = 0
    borders: dict = field(default_factory=dict)
    html: list[str] = field(default_factory=list)


class _Reader:
    def __init__(self, data: bytes, fonts: Fonts, archive: pymupdf.Archive) -> None:
        self.data = data
        self.fonts = fonts
        self.archive = archive
        self.codepage = "cp1252"
        self.font_names: dict[int, str] = {}
        self.font_pages: dict[int, str] = {}
        self.colors: list[str | None] = []
        self.section = Section(width=612, height=792, margins=(72, 90, 72, 90))
        self.out: list[str] = self.section.html
        self.paragraph: list[str] = []
        self.notes: list[str] = []
        self.headers: dict[str, list[str]] = {}
        self.pictures = 0
        # Tables: the cells defined for the row, the cells of the row so far,
        # and the rows of the table being made.
        self.row_cells: list[_Cell] = []
        self.cells: list[_Cell] = []
        self.rows: list[list[_Cell]] = []
        self.link: str | None = None

    # -- reading --

    def read(self) -> None:
        stack: list[_State] = []
        state = _State()
        pending_bytes = bytearray()
        text_buffer: list[str] = []
        hex_data: list[bytes] = []
        picture: dict = {}
        group_text: list[str] = []  # text of the font and color tables
        skip_chars = 0
        targets: list[list[str]] = []  # where text goes: paragraph, a note, a header…
        field_instructions: list[str] = []

        def flush_bytes() -> None:
            if pending_bytes:
                page = self.font_pages.get(state.chars.font, self.codepage)
                text_buffer.append(bytes(pending_bytes).decode(page, errors="replace"))
                pending_bytes.clear()

        def flush_text() -> None:
            flush_bytes()
            if text_buffer:
                self.add_text("".join(text_buffer), state)
                text_buffer.clear()

        for match in _TOKEN.finditer(self.data):
            word, param, hex_byte, symbol, brace, text = match.groups()
            if skip_chars and (text is not None or hex_byte is not None):
                # Characters after \uN that stand in for it in old readers.
                if text is not None:
                    taken = min(skip_chars, len(text))
                    skip_chars -= taken
                    text = text[taken:]
                    if not text:
                        continue
                else:
                    skip_chars -= 1
                    continue
            if brace == b"{":
                flush_text()
                stack.append(state)
                state = _State(
                    replace(state.chars),
                    replace(state.para),
                    state.destination,
                    state.skip,
                    state.unicode_skip,
                )
                continue
            if brace == b"}":
                flush_text()
                ended = state.destination
                if not stack:
                    break
                state_before = state
                state = stack.pop()
                if ended in ("footnote", "header", "footer") and ended != state.destination:
                    if re.sub(r"<[^>]+>|\s", "", "".join(self.paragraph)):
                        self.end_paragraph(state_before)  # the last one, without \par
                    if ended == "footnote" and self.notes:
                        self.notes[-1] = "".join(self.out)
                    self.out, self.paragraph = targets.pop() if targets else (self.section.html, [])
                elif ended != state.destination or state_before.skip != state.skip:
                    self.group_ended(ended, state_before, hex_data, picture, field_instructions)
                continue
            if state.skip:
                if word == b"bin" and param:  # binary data inside a skipped group
                    continue
                continue
            if state.destination in ("fonttbl", "colortbl") and word is None:
                if text is not None:
                    self.table_text(state.destination, text.decode("latin-1"), group_text)
                continue
            if state.destination == "pict":
                if text is not None:
                    hex_data.append(text)
                elif word is not None:
                    name = word.decode()
                    value = int(param) if param else None
                    picture[name] = value
                continue
            if state.destination == "fldinst":
                if text is not None:
                    field_instructions.append(text.decode("latin-1"))
                continue
            if hex_byte is not None:
                pending_bytes.append(int(hex_byte, 16))
                continue
            flush_bytes()
            if text is not None:
                if state.destination not in ("fonttbl", "colortbl"):
                    text_buffer.append(text.decode(self.codepage, errors="replace"))
                continue
            if symbol is not None:
                char = symbol.decode("latin-1")
                if char == "*":
                    state.destination = "*"
                elif char in "\\{}":
                    text_buffer.append(char)
                elif char == "~":
                    text_buffer.append("\u00a0")
                elif char == "_":
                    text_buffer.append("\u2011")
                elif char == "-":
                    text_buffer.append("\u00ad")
                elif char in "\r\n":
                    flush_text()
                    self.end_paragraph(state)
                continue
            if word is None:
                continue
            name = word.decode()
            value = int(param) if param is not None else None
            if state.destination == "*":
                if name == "fldinst":  # the field's instruction (a link, the page…)
                    state.destination = name
                    field_instructions.clear()
                elif name in _KEEP_STARRED:
                    state.destination = name
                    if name == "pict":
                        hex_data.clear()
                        picture.clear()
                else:
                    state.skip = True
                    state.destination = name
                continue
            if name in _SKIP or (name in ("fonttbl", "colortbl")):
                flush_text()
                if name in ("fonttbl", "colortbl"):
                    group_text.clear()
                    state.destination = name
                    if name == "colortbl":
                        self.colors = []
                else:
                    state.destination = name
                    if name == "fldinst":
                        field_instructions.clear()
                    else:
                        state.skip = True
                continue
            if state.destination == "fonttbl":
                self.font_table_word(name, value, group_text)
                continue
            if state.destination == "colortbl":
                self.color_word(name, value, group_text)
                continue
            if name == "u" and value is not None:
                text_buffer.append(
                    chr(value % 65536 if value < 0 else value) if (value % 65536) else ""
                )
                skip_chars = state.unicode_skip
                continue
            if name == "uc" and value is not None:
                state.unicode_skip = max(value, 0)
                continue
            if name in ("pict",):
                flush_text()
                state.destination = "pict"
                hex_data.clear()
                picture.clear()
                continue
            if name in ("footnote", "header", "headerr", "footer", "footerr"):
                flush_text()
                kind = {"headerr": "header", "footerr": "footer"}.get(name, name)
                state.destination = kind
                targets.append((self.out, self.paragraph))
                if kind == "footnote":
                    self.notes.append("")
                    self.out = []
                else:
                    self.out = self.headers.setdefault(kind, [])
                    self.out.clear()
                self.paragraph = []
                continue
            if name == "field":
                flush_text()
                state.destination = "field"
                continue
            if name == "fldrslt":
                continue
            flush_text()
            self.control(name, value, state, text_buffer)
        flush_text()
        self.end_paragraph(state)
        self.end_table()

    def group_ended(
        self,
        destination: str,
        state: _State,
        hex_data: list[bytes],
        picture: dict,
        instructions: list[str],
    ) -> None:
        if destination == "pict":
            self.add_picture(b"".join(hex_data), picture, state)
            hex_data.clear()
        elif destination == "fldinst":
            found = re.search(r'HYPERLINK\s+"([^"]+)"', "".join(instructions))
            self.link = found.group(1) if found else None
            if re.match(r"\s*PAGE\b", "".join(instructions)):
                self.paragraph.append("{PAGE}")
        elif destination == "field":
            self.link = None

    # -- tables of fonts and colours --

    _font = -1
    _rgb: list[int] | None = None

    def font_table_word(self, name: str, value: int | None, group_text: list[str]) -> None:
        if name == "f" and value is not None:
            self._font = value
            group_text.clear()
        elif name == "fcharset" and value is not None:
            page = {
                161: "cp1253",
                162: "cp1254",
                204: "cp1251",
                238: "cp1250",
                186: "cp1257",
                177: "cp1255",
                178: "cp1256",
            }.get(value)
            if page:
                self.font_pages[self._font] = page

    def color_word(self, name: str, value: int | None, group_text: list[str]) -> None:
        if name in ("red", "green", "blue") and value is not None:
            if self._rgb is None:
                self._rgb = [0, 0, 0]
            self._rgb[("red", "green", "blue").index(name)] = max(0, min(value, 255))

    def table_text(self, table: str, text: str, group_text: list[str]) -> None:
        """Text in the font table (names ending in «;») or the colour table
        (each «;» ends a colour; the first, empty, is «automatic»)."""
        for piece in re.split(r"(;)", text):
            if piece != ";":
                group_text.append(piece)
            elif table == "fonttbl":
                name = "".join(group_text).strip()
                if name:
                    self.font_names[self._font] = name
                group_text.clear()
            else:
                rgb = self._rgb
                self.colors.append("#{:02x}{:02x}{:02x}".format(*rgb) if rgb else None)
                self._rgb = None

    # -- commands --

    def control(self, name: str, value: int | None, state: _State, text_buffer: list[str]) -> None:
        chars, para = state.chars, state.para
        on = value != 0
        if name == "ansicpg" and value:
            with contextlib.suppress(LookupError):
                "".encode(f"cp{value}")
                self.codepage = f"cp{value}"
        elif name == "par":
            self.end_paragraph(state)
        elif name in ("line",):
            self.paragraph.append("<br/>")
        elif name == "page":
            self.end_paragraph(state)
            self.page_break = True
        elif name == "tab":
            self.paragraph.append(" \u00a0 \u00a0 \u00a0 ")
        elif name in (
            "emdash",
            "endash",
            "bullet",
            "lquote",
            "rquote",
            "ldblquote",
            "rdblquote",
            "emspace",
            "enspace",
        ):
            text_buffer.append(
                {
                    "emdash": "—",
                    "endash": "–",
                    "bullet": "•",
                    "lquote": "‘",
                    "rquote": "’",
                    "ldblquote": "“",
                    "rdblquote": "”",
                    "emspace": "\u2003",
                    "enspace": "\u2002",
                }[name]
            )
            self.add_text("".join(text_buffer), state)
            text_buffer.clear()
        elif name == "plain":
            state.chars = _Chars()
        elif name == "pard":
            state.para = _Para()
        elif name == "b":
            chars.bold = on
        elif name == "i":
            chars.italic = on
        elif name in ("ul", "uld", "uldb", "ulw", "uldash", "ulth"):
            chars.underline = on
        elif name == "ulnone":
            chars.underline = False
        elif name in ("strike", "striked"):
            chars.strike = on
        elif name == "fs" and value:
            chars.size = value / 2
        elif name == "cf" and value is not None:
            chars.color = value
        elif name in ("highlight", "cb", "chcbpat") and value is not None:
            chars.background = value if name != "highlight" else -value
        elif name == "f" and value is not None:
            chars.font = value
        elif name == "super":
            chars.vert = "sup"
        elif name == "sub":
            chars.vert = "sub"
        elif name in ("up", "dn") and value != 0:
            chars.vert = "sup" if name == "up" else "sub"
        elif name == "nosupersub":
            chars.vert = ""
        elif name == "v":
            chars.hidden = on
        elif name == "caps":
            chars.caps = on
        elif name in ("ql", "qr", "qc", "qj", "qd"):
            para.align = {
                "ql": "left",
                "qr": "right",
                "qc": "center",
                "qj": "justify",
                "qd": "justify",
            }[name]
        elif name in ("li", "lin") and value is not None:
            para.left = value * TWIP
        elif name in ("ri", "rin") and value is not None:
            para.right = value * TWIP
        elif name == "fi" and value is not None:
            para.first = value * TWIP
        elif name == "sb" and value is not None:
            para.before = value * TWIP
        elif name == "sa" and value is not None:
            para.after = value * TWIP
        elif name == "sl" and value is not None:
            para.line = value
        elif name == "slmult":
            para.line_multiple = value == 1
        elif name == "pagebb":
            para.break_before = True
        elif name == "intbl":
            para.in_table = True
        elif name == "trowd":
            self.row_cells = []
            self._cell_def = _Cell()
        elif name == "cellx" and value is not None:
            definition = getattr(self, "_cell_def", _Cell())
            definition.right = value * TWIP
            self.row_cells.append(definition)
            self._cell_def = _Cell()
        elif name in ("clmgf", "clmrg", "clvmgf", "clvmrg"):
            definition = getattr(self, "_cell_def", None) or _Cell()
            definition.merge = {
                "clmgf": "first",
                "clmrg": "next",
                "clvmgf": "vfirst",
                "clvmrg": "vnext",
            }[name]
            self._cell_def = definition
        elif name == "clcbpat" and value is not None:
            definition = getattr(self, "_cell_def", None) or _Cell()
            definition.background = value
            self._cell_def = definition
        elif name in ("clbrdrt", "clbrdrb", "clbrdrl", "clbrdrr"):
            definition = getattr(self, "_cell_def", None) or _Cell()
            definition.borders[
                {"clbrdrt": "top", "clbrdrb": "bottom", "clbrdrl": "left", "clbrdrr": "right"}[name]
            ] = True
            self._cell_def = definition
        elif name == "cell":
            self.end_paragraph(state)
            index = len(self.cells)
            cell = replace(self.row_cells[index]) if index < len(self.row_cells) else _Cell()
            cell.html = self.cell_html
            self.cell_html = []
            self.cells.append(cell)
        elif name == "row":
            self.rows.append(self.cells)
            self.cells = []
        elif name == "paperw" and value:
            self.section.width = max(value * TWIP, 144)
        elif name == "paperh" and value:
            self.section.height = max(value * TWIP, 144)
        elif name in ("margl", "margr", "margt", "margb") and value is not None:
            top, right, bottom, left = self.section.margins
            twips = max(value * TWIP, 0)
            top, right, bottom, left = (
                twips if name == "margt" else top,
                twips if name == "margr" else right,
                twips if name == "margb" else bottom,
                twips if name == "margl" else left,
            )
            self.section.margins = (top, right, bottom, left)
        elif name == "chpgn":
            self.paragraph.append("{PAGE}")
        elif name == "landscape" and self.section.height > self.section.width:
            self.section.width, self.section.height = self.section.height, self.section.width
        elif name == "chftn" and state.destination != "footnote":
            self.paragraph.append(
                f'<sup><span style="font-size:7.5pt">{len(self.notes) + 1}</span></sup>'
            )
        elif name == "chftn":
            self.paragraph.append(f"<sup>{len(self.notes)}</sup> ")

    # -- text --

    cell_html: list[str] = []
    page_break = False

    def add_text(self, text: str, state: _State) -> None:
        chars = state.chars
        if chars.hidden or not text or state.skip:
            return
        if state.destination not in ("", "field", "footnote", "header", "footer", "shppict"):
            return  # names of fonts, pictures as hex…
        if chars.caps:
            text = text.upper()
        escaped = html.escape(text, quote=False)
        escaped = re.sub(r"  +", lambda m: " " + "\u00a0" * (len(m.group(0)) - 1), escaped)
        size = chars.size * (0.65 if chars.vert else 1)
        font = self.font_names.get(chars.font, "Times New Roman")
        if (
            "symbol" in font.lower()
            or "wingdings" in font.lower()
            or re.search("[\uf000-\uf0ff]", escaped)
        ):
            escaped = "".join(_bullet(c) if c.strip() else c for c in escaped)
        css = [
            f"font-size:{size:.1f}pt",
            f"font-family:{self.fonts.css_family(font)}",
            f"font-weight:{'bold' if chars.bold else 'normal'}",
            f"font-style:{'italic' if chars.italic else 'normal'}",
        ]
        decorations = [
            n for n, on in (("underline", chars.underline), ("line-through", chars.strike)) if on
        ]
        css.append(f"text-decoration:{' '.join(decorations) or 'none'}")
        css.append(f"color:{self.color(chars.color) or '#000000'}")
        background = (
            _HIGHLIGHT.get(-chars.background)
            if chars.background < 0
            else self.color(chars.background)
        )
        if background:
            css.append(f"background-color:{background}")
        piece = f'<span style="{";".join(css)}">{escaped}</span>'
        if chars.vert:
            piece = f"<{chars.vert}>{piece}</{chars.vert}>"
        if self.link and re.match(r"(https?|mailto|ftp):", self.link, re.IGNORECASE):
            piece = f'<a href="{html.escape(self.link)}">{piece}</a>'
        self.paragraph.append(piece)

    def color(self, index: int) -> str | None:
        if 0 < index < len(self.colors):
            return self.colors[index]
        return None

    def end_paragraph(self, state: _State) -> None:
        para = state.para
        text = "".join(self.paragraph)
        self.paragraph = []
        if not para.in_table:
            self.end_table()
        if not re.sub(r"<[^>]+>|\s", "", text) and "<img" not in text:
            text = f'<span style="font-size:{state.chars.size:.1f}pt">\u00a0</span>'
        css = [
            f"text-align:{para.align}",
            f"margin:{para.before:.1f}pt {max(para.right, 0):.1f}pt {para.after:.1f}pt "
            f"{max(para.left, 0):.1f}pt",
        ]
        if para.first:
            css.append(f"text-indent:{para.first:.1f}pt")
        if para.line and para.line_multiple:
            css.append(f"line-height:{max(abs(para.line) / 240, 0.5) * 1.15:.2f}")
        elif para.line:
            css.append(f"line-height:{abs(para.line) * TWIP:.1f}pt")
        else:
            css.append("line-height:1.15")
        if para.break_before or self.page_break:
            css.append("page-break-before:always")
            self.page_break = False
        paragraph = f'<p style="{";".join(css)};">{text}</p>'
        if para.in_table:
            self.cell_html = [*self.cell_html, paragraph]
        else:
            self.out.append(paragraph)

    def end_table(self) -> None:
        if self.cells:  # a row not closed with \row
            self.rows.append(self.cells)
            self.cells = []
        if not self.rows:
            return
        html_rows = []
        # Rows may end their cells at different places: a cell covers as many
        # columns of the whole table as edges fall inside it.
        edges = sorted({round(cell.right, 1) for row in self.rows for cell in row})
        for row_index, row in enumerate(self.rows):
            cells = []
            left = 0.0
            index = 0
            while index < len(row):
                cell = row[index]
                if cell.merge in ("next", "vnext"):
                    left = cell.right
                    index += 1
                    continue
                span = 1
                while index + span < len(row) and row[index + span].merge == "next":
                    span += 1
                right = row[index + span - 1].right
                rows_down = 1
                if cell.merge == "vfirst":
                    for below in self.rows[row_index + 1 :]:
                        if index < len(below) and below[index].merge == "vnext":
                            rows_down += 1
                        else:
                            break
                css = [
                    "vertical-align:top",
                    "padding:1pt 5pt",
                    "border:0.5pt solid #000000" if cell.borders else "border:none",
                ]
                if right > left:
                    css.append(f"width:{max(right - left - 10, 5):.1f}pt")
                background = self.color(cell.background)
                if background:
                    css.append(f"background-color:{background}")
                columns = max(
                    sum(1 for edge in edges if round(left, 1) < edge <= round(right, 1)), 1
                )
                spans = (f' colspan="{columns}"' if columns > 1 else "") + (
                    f' rowspan="{rows_down}"' if rows_down > 1 else ""
                )
                cells.append(f'<td{spans} style="{";".join(css)}">{"".join(cell.html)}</td>')
                left = right
                index += span
            html_rows.append(f"<tr>{''.join(cells)}</tr>")
        self.rows = []
        self.out.append(
            f'<table style="border-collapse:collapse;margin:0 0 6pt 0">{"".join(html_rows)}</table>'
        )

    def add_picture(self, hex_data: bytes, picture: dict, state: _State) -> None:
        if not any(key in picture for key in ("pngblip", "jpegblip")):
            return  # Windows metafiles and others are left out
        try:
            data = bytes.fromhex(re.sub(rb"[^0-9a-fA-F]", b"", hex_data).decode())
        except ValueError:
            return
        suffix = _picture_suffix(data)
        if suffix == ".other":
            converted = _to_png(data)
            if converted is None:
                return
            data, suffix = converted, ".png"
        name = f"rtf{self.pictures}{suffix}"
        self.pictures += 1
        self.archive.add(data, name)
        width = (picture.get("picwgoal") or 0) * TWIP * (picture.get("picscalex") or 100) / 100
        height = (picture.get("pichgoal") or 0) * TWIP * (picture.get("picscaley") or 100) / 100
        style = f' style="width:{width:.1f}pt;height:{height:.1f}pt"' if width and height else ""
        self.paragraph.append(f'<img src="{name}"{style}/>')


def is_rtf(path: str | Path) -> bool:
    try:
        with open(path, "rb") as file:
            return file.read(6).startswith(b"{\\rtf")
    except OSError:
        return False


def convert(source: str | Path, target: str | Path, fonts: Fonts | None = None) -> int:
    """Write the RTF document ``source`` as the PDF ``target``. Returns its pages.

    Raises ``WordImportError`` if it cannot be read.
    """
    source = Path(source)
    try:
        if source.stat().st_size > MAX_SIZE:
            raise WordImportError("too big")
        data = source.read_bytes()
    except OSError as error:
        raise WordImportError(str(error)) from error
    if not data.lstrip().startswith(b"{\\rtf"):
        raise WordImportError("not RTF")
    fonts = fonts if fonts is not None else Fonts()
    archive = pymupdf.Archive()
    reader = _Reader(data, fonts, archive)
    reader.read()
    section = reader.section
    for kind in ("header", "footer"):
        if reader.headers.get(kind):
            getattr(section, f"{kind}s")["default"] = kind
    section.header_distance = max(section.margins[0] - 30, 12)
    section.footer_distance = max(section.margins[2] - 30, 12)
    if reader.notes:
        section.html.append('<hr style="width:30%;text-align:left"/>')
        for note in reader.notes:
            section.html.append(
                f'<div style="font-size:9pt">'
                f"{re.sub(r'font-size:[0-9.]+pt', 'font-size:9pt', note)}</div>"
            )

    def header(key: str | None) -> str:
        return "".join(reader.headers.get(key or "", []))

    face_css, face_files = fonts.css()
    for name, path in face_files:
        with contextlib.suppress(OSError):
            archive.add(_without_ligatures(path.read_bytes()), name)
    return write_pages([section], header, archive, BASE_CSS + face_css, Path(target))
