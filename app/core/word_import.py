"""Opening Word documents (.docx): written as a PDF that looks like the original.

MuPDF can read a .docx by itself, but it loses bold, italics, justification,
table borders and the page size (tried with a real one: an academy's notes).
So the document is read here, paragraph by paragraph, with its styles,
numbered lists, tables, pictures, links, headers and footers, footnotes and
headings, and given to MuPDF as HTML to lay out on pages of the right size
(``pymupdf.Story``). The headings become the index of the PDF.

What is left out, on purpose: text in columns, floating pictures and boxes
placed at an exact spot (they go where they are anchored), comments and
tracked changes (the text is shown as it is now). Word lays lines out with its
own rules, so a page may end a few lines earlier or later than in Word.

Nothing here needs Word nor any library besides PyMuPDF.
"""

from __future__ import annotations

import contextlib
import html
import os
import re
import sys
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

import pymupdf

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
V = "urn:schemas-microsoft-com:vml"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
WPS = "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"
PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def _w(name: str) -> str:
    return f"{{{W}}}{name}"


# Twentieths of a point (twips) and English Metric Units, Word's measures.
TWIP = 1 / 20
EMU = 1 / 12700

# A4 with Word's normal margins, for a document that does not say.
DEFAULT_PAGE = (595.3, 841.9)
DEFAULT_MARGINS = (72.0, 72.0, 72.0, 72.0)  # top, right, bottom, left

# What is read from the file: more than this is not a document of a few pages
# but something made to fill the memory.
MAX_PART = 200 * 1024 * 1024
MAX_PAGES = 5000

HIGHLIGHTS = {
    "yellow": "#ffff00",
    "green": "#00ff00",
    "cyan": "#00ffff",
    "magenta": "#ff00ff",
    "blue": "#0000ff",
    "red": "#ff0000",
    "darkBlue": "#000080",
    "darkCyan": "#008080",
    "darkGreen": "#008000",
    "darkMagenta": "#800080",
    "darkRed": "#800000",
    "darkYellow": "#808000",
    "darkGray": "#808080",
    "lightGray": "#c0c0c0",
    "black": "#000000",
    "white": "#ffffff",
}

# Fonts with a serif, for when the font itself is not on the computer.
_SERIF_WORDS = (
    "times",
    "roman",
    "georgia",
    "garamond",
    "cambria",
    "book",
    "palatino",
    "bookman",
    "century schoolbook",
    "baskerville",
    "serif",
    "minion",
    "constantia",
    "charis",
    "liberation serif",
    "dejavu serif",
)
_MONO_WORDS = ("courier", "consolas", "mono", "lucida console")


class WordImportError(Exception):
    """The file is not a Word document this program can read."""


# ---- reading the parts of the file --------------------------------------


def _parse(data: bytes) -> ElementTree.Element:
    # Word files never use a DTD: one is refused, so no entity can be
    # declared and blown up to fill the memory.
    if b"<!DOCTYPE" in data[:2048] or b"<!ENTITY" in data:
        raise WordImportError("XML with a DTD")
    return ElementTree.fromstring(data)


class _Package:
    """The zip of a .docx, with the relations of each part."""

    def __init__(self, path: Path) -> None:
        try:
            self.zip = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError, ValueError) as error:
            raise WordImportError(f"not a zip: {error}") from error
        self.names = {info.filename: info for info in self.zip.infolist()}

    def close(self) -> None:
        self.zip.close()

    def read(self, name: str) -> bytes | None:
        info = self.names.get(name)
        if info is None or info.file_size > MAX_PART:
            return None
        try:
            return self.zip.read(info)
        except (zipfile.BadZipFile, OSError, ValueError, RuntimeError, EOFError):
            return None  # damaged or protected with a password

    def xml(self, name: str) -> ElementTree.Element | None:
        data = self.read(name)
        if data is None:
            return None
        try:
            return _parse(data)
        except ElementTree.ParseError:
            return None

    def main_part(self) -> str:
        """The name of the document itself (word/document.xml almost always)."""
        rels = self.xml("_rels/.rels")
        if rels is not None:
            for rel in rels:
                if rel.get("Type", "").endswith("/officeDocument"):
                    return rel.get("Target", "").lstrip("/")
        return "word/document.xml"

    def relations(self, part: str) -> dict[str, tuple[str, str, bool]]:
        """id → (type, target part or address, external) for ``part``."""
        folder, _, name = part.rpartition("/")
        rels = self.xml(f"{folder}/_rels/{name}.rels" if folder else f"_rels/{name}.rels")
        found: dict[str, tuple[str, str, bool]] = {}
        if rels is None:
            return found
        for rel in rels:
            target = rel.get("Target", "")
            external = rel.get("TargetMode") == "External"
            if not external:
                target = _join(folder, target)
            found[rel.get("Id", "")] = (rel.get("Type", "").rsplit("/", 1)[-1], target, external)
        return found


def _join(folder: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    parts = [p for p in folder.split("/") if p] if folder else []
    for piece in target.split("/"):
        if piece == "..":
            if parts:
                parts.pop()
        elif piece and piece != ".":
            parts.append(piece)
    return "/".join(parts)


# ---- properties: styles, defaults and what each paragraph or run says -------


def _on(element: ElementTree.Element | None) -> bool | None:
    """A Word on/off property: <w:b/> is on, <w:b w:val="0"/> is off."""
    if element is None:
        return None
    return element.get(_w("val"), "true").lower() not in ("0", "false", "off", "none")


def _num(value: str | None, default: float | None = None) -> float | None:
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _run_props(rpr: ElementTree.Element | None) -> dict:
    """The character properties written in a <w:rPr>, as a plain dict."""
    props: dict = {}
    if rpr is None:
        return props
    for name, key in (
        ("b", "bold"),
        ("i", "italic"),
        ("strike", "strike"),
        ("dstrike", "strike"),
        ("caps", "caps"),
        ("smallCaps", "small_caps"),
        ("vanish", "hidden"),
        ("webHidden", "hidden"),
    ):
        value = _on(rpr.find(_w(name)))
        if value is not None:
            props[key] = value
    u = rpr.find(_w("u"))
    if u is not None:
        props["underline"] = u.get(_w("val"), "single") != "none"
    color = rpr.find(_w("color"))
    if color is not None:
        value = color.get(_w("val"), "auto")
        props["color"] = None if value == "auto" else _hex(value)
    size = rpr.find(_w("sz"))
    if size is not None and _num(size.get(_w("val"))):
        props["size"] = _num(size.get(_w("val"))) / 2
    highlight = rpr.find(_w("highlight"))
    if highlight is not None:
        props["background"] = HIGHLIGHTS.get(highlight.get(_w("val"), ""))
    shading = rpr.find(_w("shd"))
    if shading is not None and "background" not in props:
        fill = _shading(shading)
        if fill:
            props["background"] = fill
    vert = rpr.find(_w("vertAlign"))
    if vert is not None:
        props["vert"] = vert.get(_w("val"))
    else:
        position = rpr.find(_w("position"))  # raised or lowered by hand
        raised = _num(position.get(_w("val")), 0) if position is not None else 0
        if raised:
            props["vert"] = "superscript" if raised > 0 else "subscript"
    fonts = rpr.find(_w("rFonts"))
    if fonts is not None:
        font = fonts.get(_w("ascii")) or fonts.get(_w("hAnsi"))
        theme = fonts.get(_w("asciiTheme")) or fonts.get(_w("hAnsiTheme"))
        if font:
            props["font"] = font
        elif theme:
            props["font"] = "@" + ("major" if theme.startswith("major") else "minor")
    style = rpr.find(_w("rStyle"))
    if style is not None:
        props["style"] = style.get(_w("val"))
    return props


def _shading(shd: ElementTree.Element) -> str | None:
    fill = shd.get(_w("fill"))
    if fill and fill.lower() not in ("auto", "ffffff"):
        return _hex(fill)
    return None


def _hex(value: str) -> str | None:
    value = value.strip().lstrip("#")
    if re.fullmatch(r"[0-9A-Fa-f]{6}", value):
        return "#" + value.lower()
    return None


def _para_props(ppr: ElementTree.Element | None) -> dict:
    """The paragraph properties written in a <w:pPr>."""
    props: dict = {}
    if ppr is None:
        return props
    jc = ppr.find(_w("jc"))
    if jc is not None:
        props["align"] = {
            "both": "justify",
            "distribute": "justify",
            "center": "center",
            "right": "right",
            "end": "right",
            "left": "left",
            "start": "left",
        }.get(jc.get(_w("val"), ""), "left")
    spacing = ppr.find(_w("spacing"))
    if spacing is not None:
        for name, key in (("before", "before"), ("after", "after")):
            if spacing.get(_w(f"{name}Autospacing")) in ("1", "true"):
                props[key] = 14 * 20
            elif spacing.get(_w(name)) is not None:
                props[key] = _num(spacing.get(_w(name)), 0)
        if spacing.get(_w("line")) is not None:
            props["line"] = (
                _num(spacing.get(_w("line")), 240),
                spacing.get(_w("lineRule"), "auto"),
            )
    ind = ppr.find(_w("ind"))
    if ind is not None:
        for names, key in (
            (("left", "start"), "left"),
            (("right", "end"), "right"),
            (("firstLine",), "first"),
        ):
            for name in names:
                if ind.get(_w(name)) is not None:
                    props[key] = _num(ind.get(_w(name)), 0)
                    break
        if ind.get(_w("hanging")) is not None:
            props["first"] = -(_num(ind.get(_w("hanging")), 0) or 0)
    for name, key in (
        ("keepNext", "keep_next"),
        ("pageBreakBefore", "break_before"),
        ("contextualSpacing", "contextual"),
    ):
        value = _on(ppr.find(_w(name)))
        if value is not None:
            props[key] = value
    shading = ppr.find(_w("shd"))
    if shading is not None:
        props["background"] = _shading(shading)
    outline = ppr.find(_w("outlineLvl"))
    if outline is not None and _num(outline.get(_w("val"))) is not None:
        level = int(_num(outline.get(_w("val"))) or 0)
        props["outline"] = level if level < 9 else None
    num = ppr.find(_w("numPr"))
    if num is not None:
        num_id = num.find(_w("numId"))
        level = num.find(_w("ilvl"))
        props["num"] = (
            num_id.get(_w("val")) if num_id is not None else None,
            int(_num(level.get(_w("val")), 0) or 0) if level is not None else None,
        )
    borders = ppr.find(_w("pBdr"))
    if borders is not None:
        props["borders"] = {
            side: _border(borders.find(_w(side))) for side in ("top", "bottom", "left", "right")
        }
    style = ppr.find(_w("pStyle"))
    if style is not None:
        props["style"] = style.get(_w("val"))
    return props


def _border(element: ElementTree.Element | None) -> str | None:
    """CSS for one side of a border, or None when there is none."""
    if element is None:
        return None
    kind = element.get(_w("val"), "single")
    if kind in ("nil", "none"):
        return "none"
    width = max(0.5, (_num(element.get(_w("sz")), 4) or 4) / 8)
    color = element.get(_w("color"), "auto")
    color = "#000000" if color == "auto" else (_hex(color) or "#000000")
    style = {"dotted": "dotted", "dashed": "dashed", "double": "double"}.get(kind, "solid")
    return f"{width:.2f}pt {style} {color}"


@dataclass
class _Style:
    kind: str
    based_on: str | None
    para: dict
    run: dict
    name: str
    table_borders: dict = field(default_factory=dict)


class _Styles:
    """The styles of the document, with their inheritance resolved."""

    def __init__(self, root: ElementTree.Element | None) -> None:
        self.styles: dict[str, _Style] = {}
        self.default_para: dict = {}
        self.default_run: dict = {}
        self.default_paragraph_style: str | None = None
        self.default_table_style: str | None = None
        if root is None:
            return
        defaults = root.find(_w("docDefaults"))
        if defaults is not None:
            self.default_run = _run_props(defaults.find(f"{_w('rPrDefault')}/{_w('rPr')}"))
            self.default_para = _para_props(defaults.find(f"{_w('pPrDefault')}/{_w('pPr')}"))
        for style in root.findall(_w("style")):
            style_id = style.get(_w("styleId"), "")
            kind = style.get(_w("type"), "paragraph")
            based = style.find(_w("basedOn"))
            name = style.find(_w("name"))
            borders = {}
            tblpr = style.find(_w("tblPr"))
            if tblpr is not None:
                borders = _table_borders(tblpr)
            self.styles[style_id] = _Style(
                kind,
                based.get(_w("val")) if based is not None else None,
                _para_props(style.find(_w("pPr"))),
                _run_props(style.find(_w("rPr"))),
                (name.get(_w("val"), "") if name is not None else "").lower(),
                borders,
            )
            if style.get(_w("default")) in ("1", "true"):
                if kind == "paragraph":
                    self.default_paragraph_style = style_id
                elif kind == "table":
                    self.default_table_style = style_id

    def chain(self, style_id: str | None) -> list[_Style]:
        """The style and those it is based on, the most general first."""
        found: list[_Style] = []
        seen: set[str] = set()
        while style_id and style_id in self.styles and style_id not in seen:
            seen.add(style_id)
            style = self.styles[style_id]
            found.append(style)
            style_id = style.based_on
        return list(reversed(found))

    def para(self, style_id: str | None) -> tuple[dict, dict]:
        """(paragraph, run) properties of a paragraph style, defaults included."""
        para = dict(self.default_para)
        run = dict(self.default_run)
        for style in self.chain(style_id or self.default_paragraph_style):
            para.update(style.para)
            run.update(style.run)
        return para, run

    def run(self, style_id: str | None) -> dict:
        run: dict = {}
        for style in self.chain(style_id):
            run.update(style.run)
        return run

    def table_borders(self, style_id: str | None) -> dict:
        borders: dict = {}
        for style in self.chain(style_id or self.default_table_style):
            borders.update(style.table_borders)
        return borders

    def heading_level(self, style_id: str | None) -> int | None:
        """1 to 6 for a heading style (by its level in the outline or its name)."""
        level = None
        for style in self.chain(style_id):
            if "outline" in style.para:
                level = style.para["outline"]
        if level is not None:
            return min(level + 1, 6)
        for style in reversed(self.chain(style_id)):
            match = re.fullmatch(r"(?:heading|título|titulo)\s*(\d)", style.name)
            if match:
                return min(int(match.group(1)), 6)
            if style.name == "title":
                return 1
        return None


def _table_borders(tblpr: ElementTree.Element) -> dict:
    found = tblpr.find(_w("tblBorders"))
    if found is None:
        return {}
    borders = {}
    for side in ("top", "left", "bottom", "right", "start", "end", "insideH", "insideV"):
        element = found.find(_w(side))
        if element is not None:
            borders[{"start": "left", "end": "right"}.get(side, side)] = _border(element)
    return borders


# ---- numbered and bulleted lists -----------------------------------------


@dataclass
class _Level:
    fmt: str = "decimal"
    text: str = "%1."
    start: int = 1
    para: dict = field(default_factory=dict)
    run: dict = field(default_factory=dict)


class _Numbering:
    """Word's lists: what number or bullet each paragraph gets."""

    def __init__(self, root: ElementTree.Element | None) -> None:
        self.abstract: dict[str, dict[int, _Level]] = {}
        self.nums: dict[str, tuple[str, dict[int, int]]] = {}
        self.counters: dict[str, dict[int, int]] = {}
        if root is None:
            return
        for abstract in root.findall(_w("abstractNum")):
            levels = {}
            for lvl in abstract.findall(_w("lvl")):
                levels[int(_num(lvl.get(_w("ilvl")), 0) or 0)] = _level(lvl)
            self.abstract[abstract.get(_w("abstractNumId"), "")] = levels
        for num in root.findall(_w("num")):
            abstract_id = num.find(_w("abstractNumId"))
            starts = {}
            for override in num.findall(_w("lvlOverride")):
                start = override.find(_w("startOverride"))
                level = int(_num(override.get(_w("ilvl")), 0) or 0)
                if start is not None:
                    starts[level] = int(_num(start.get(_w("val")), 1) or 1)
                lvl = override.find(_w("lvl"))
                if lvl is not None and abstract_id is not None:
                    self.abstract.setdefault(abstract_id.get(_w("val"), ""), {})[level] = _level(
                        lvl
                    )
            if abstract_id is not None:
                self.nums[num.get(_w("numId"), "")] = (abstract_id.get(_w("val"), ""), starts)

    def level(self, num_id: str, level: int) -> _Level | None:
        if num_id not in self.nums:
            return None
        abstract, _starts = self.nums[num_id]
        return self.abstract.get(abstract, {}).get(level)

    def label(self, num_id: str, level: int) -> str | None:
        """The number or bullet of the next paragraph of list ``num_id``, at ``level``."""
        lvl = self.level(num_id, level)
        if lvl is None:
            return None
        abstract, starts = self.nums[num_id]
        counters = self.counters.setdefault(abstract, {})
        start = starts.get(level, lvl.start)
        counters[level] = counters.get(level, start - 1) + 1
        for deeper in [key for key in counters if key > level]:
            del counters[deeper]  # a new item starts its sub-lists again
        if lvl.fmt == "none":
            return ""
        if lvl.fmt == "bullet":
            return _bullet(lvl.text)

        def number(match: re.Match) -> str:
            at = int(match.group(1)) - 1
            other = self.level(num_id, at)
            if other is None:
                return ""
            value = counters.get(at, starts.get(at, other.start))
            return _format_number(value, other.fmt if at != level else lvl.fmt)

        return re.sub(r"%(\d)", number, lvl.text)


def _level(lvl: ElementTree.Element) -> _Level:
    found = _Level()
    fmt = lvl.find(_w("numFmt"))
    if fmt is not None:
        found.fmt = fmt.get(_w("val"), "decimal")
    text = lvl.find(_w("lvlText"))
    if text is not None:
        found.text = text.get(_w("val"), "")
    start = lvl.find(_w("start"))
    if start is not None:
        found.start = int(_num(start.get(_w("val")), 1) or 1)
    found.para = _para_props(lvl.find(_w("pPr")))
    found.run = _run_props(lvl.find(_w("rPr")))
    return found


def _bullet(text: str) -> str:
    """Bullets drawn with the Symbol and Wingdings fonts, as ordinary characters."""
    if not text:
        return "•"
    code = ord(text[0])
    if 0xF000 <= code <= 0xF0FF:
        code -= 0xF000
    return {
        0xB7: "•",
        0xA7: "▪",
        0x6F: "◦",
        0xD8: "➢",
        0xFC: "✓",
        0x76: "❖",
        0x71: "❑",
        0x6E: "■",
        0x2D: "–",
    }.get(code, text if code > 0x7F or text.isprintable() else "•")


def _format_number(value: int, fmt: str) -> str:
    if fmt in ("lowerLetter", "upperLetter"):
        letters = ""
        n = max(value, 1)
        while n:
            n, rest = divmod(n - 1, 26)
            letters = chr(97 + rest) + letters
        return letters.upper() if fmt == "upperLetter" else letters
    if fmt in ("lowerRoman", "upperRoman"):
        roman = _roman(value)
        return roman if fmt == "upperRoman" else roman.lower()
    if fmt == "decimalZero":
        return f"{value:02d}"
    if fmt == "ordinal":
        return f"{value}.º"
    return str(value)


def _roman(value: int) -> str:
    if value <= 0:
        return str(value)
    found = ""
    for number, letters in (
        (1000, "M"),
        (900, "CM"),
        (500, "D"),
        (400, "CD"),
        (100, "C"),
        (90, "XC"),
        (50, "L"),
        (40, "XL"),
        (10, "X"),
        (9, "IX"),
        (5, "V"),
        (4, "IV"),
        (1, "I"),
    ):
        while value >= number:
            found += letters
            value -= number
    return found


# ---- fonts ------------------------------------------------------------------


class Fonts:
    """The fonts of the computer, so the text looks as it does in Word.

    ``files`` maps a family name in lower case to its files by look:
    {"regular": path, "bold": path, "italic": path, "bolditalic": path}.
    """

    def __init__(self, files: dict[str, dict[str, Path]] | None = None) -> None:
        self.files = files if files is not None else _installed_fonts()
        self.used: dict[str, str] = {}  # family → CSS name given to it

    def css_family(self, name: str) -> str:
        """The CSS font-family for the font ``name`` of the document."""
        key = name.strip().lower()
        if self._has_regular(key):
            self.used.setdefault(key, f"f{len(self.used)}")
            return f"{self.used[key]}, {_generic(key)}"
        for similar in _SIMILAR.get(key, ()):
            if self._has_regular(similar):
                self.used.setdefault(similar, f"f{len(self.used)}")
                return f"{self.used[similar]}, {_generic(key)}"
        return _generic(key)

    def _has_regular(self, key: str) -> bool:
        # A family found only in bold (Cambria on Windows: its regular face is
        # in a collection, cambria.ttc, which is left out) would draw all the
        # text in bold, so it does not count.
        return "regular" in self.files.get(key, {})

    def css(self) -> tuple[str, list[tuple[str, Path]]]:
        """@font-face rules for the fonts used, and the files they name."""
        rules: list[str] = []
        files: list[tuple[str, Path]] = []
        for key, css_name in self.used.items():
            for look, path in self.files[key].items():
                file_name = f"{css_name}-{look}{path.suffix.lower()}"
                files.append((file_name, path))
                weight = "bold" if "bold" in look else "normal"
                style = "italic" if "italic" in look else "normal"
                rules.append(
                    f"@font-face {{font-family: {css_name}; src: url({file_name}); "
                    f"font-weight: {weight}; font-style: {style};}}"
                )
        return "\n".join(rules), files


# Fonts that look alike, for when the one of the document is not there.
_SIMILAR = {
    "aptos": ("calibri", "segoe ui", "arial"),
    "aptos display": ("calibri light", "calibri", "arial"),
    "calibri": ("carlito", "arial"),
    "calibri light": ("calibri", "carlito", "arial"),
    "cambria": ("caladea", "times new roman"),
    "arial": ("liberation sans", "helvetica"),
    "helvetica": ("arial", "liberation sans"),
    "times new roman": ("liberation serif", "times"),
    "times": ("times new roman", "liberation serif"),
    "courier new": ("liberation mono",),
    "verdana": ("dejavu sans", "arial"),
}


def _generic(name: str) -> str:
    if any(word in name for word in _MONO_WORDS):
        return "monospace"
    if any(word in name for word in _SERIF_WORDS):
        return "serif"
    return "sans-serif"


_fonts_elsewhere: dict[str, dict[str, Path]] | None = None


def _installed_fonts_elsewhere() -> dict[str, dict[str, Path]]:
    """The TrueType fonts of a Mac or of Linux, from their font folders (Fase 7).

    Read once: the name inside each file says its family and look.
    """
    global _fonts_elsewhere
    if _fonts_elsewhere is not None:
        return _fonts_elsewhere
    from app.core.text_edit import BIGGEST_FONT_FILE, font_folders

    found: dict[str, dict[str, Path]] = {}
    for folder in font_folders():
        try:
            files = sorted(folder.rglob("*")) if folder.is_dir() else []
        except OSError:
            continue
        for path in files:
            if path.suffix.lower() not in (".ttf", ".otf"):
                continue
            try:
                if path.stat().st_size > BIGGEST_FONT_FILE:
                    continue
                name = pymupdf.Font(fontfile=str(path)).name
            except Exception:  # noqa: BLE001, S112 - a damaged font is left out
                continue
            name = re.sub(r"\s+(Regular|Book|Roman|Normal)$", "", name.strip(), flags=re.I)
            _add_font(found, name, str(path), None)
    _fonts_elsewhere = found
    return found


def _installed_fonts() -> dict[str, dict[str, Path]]:
    """The TrueType fonts Windows knows, from its list in the registry (on a Mac
    and on Linux, the ones in their font folders)."""
    if sys.platform != "win32":
        return _installed_fonts_elsewhere()
    import winreg

    found: dict[str, dict[str, Path]] = {}
    windows_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    places = [
        (winreg.HKEY_LOCAL_MACHINE, windows_fonts),
        (winreg.HKEY_CURRENT_USER, None),  # fonts installed only for this person
    ]
    for hive, folder in places:
        with contextlib.suppress(OSError):
            key = winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts")
            with key:
                index = 0
                while True:
                    try:
                        name, value, _kind = winreg.EnumValue(key, index)
                    except OSError:
                        break
                    index += 1
                    _add_font(found, str(name), str(value), folder)
    return found


def _add_font(found: dict, name: str, value: str, folder: Path | None) -> None:
    path = Path(value)
    if not path.is_absolute():
        if folder is None:
            return
        path = folder / value
    if path.suffix.lower() not in (".ttf", ".otf"):
        return  # collections (.ttc) hold several fonts: MuPDF takes the first only
    name = re.sub(r"\s*\((TrueType|OpenType)\)\s*$", "", name).strip()
    look = "regular"
    lowered = name.lower()
    for words, kind in (
        ((" bold italic", " bold oblique"), "bolditalic"),
        ((" bold",), "bold"),
        ((" italic", " oblique"), "italic"),
    ):
        for word in words:
            if lowered.endswith(word):
                lowered = lowered[: -len(word)]
                look = kind
                break
        if look != "regular":
            break
    found.setdefault(lowered.strip(), {}).setdefault(look, path)


# ---- the document, as HTML ----------------------------------------------------


@dataclass
class Section:
    """A part of the document with its own page size, margins, headers and footers."""

    width: float = DEFAULT_PAGE[0]
    height: float = DEFAULT_PAGE[1]
    margins: tuple[float, float, float, float] = DEFAULT_MARGINS
    header_distance: float = 35.4
    footer_distance: float = 35.4
    headers: dict[str, str] = field(default_factory=dict)  # type → part
    footers: dict[str, str] = field(default_factory=dict)
    title_page: bool = False
    html: list[str] = field(default_factory=list)


def _section(sect: ElementTree.Element | None, previous: Section | None) -> Section:
    section = Section()
    if previous is not None:  # headers and footers carry on unless said again
        section.headers = dict(previous.headers)
        section.footers = dict(previous.footers)
    if sect is None:
        return section
    size = sect.find(_w("pgSz"))
    if size is not None:
        width = (_num(size.get(_w("w")), 0) or 0) * TWIP
        height = (_num(size.get(_w("h")), 0) or 0) * TWIP
        if 72 < width < 14400 and 72 < height < 14400:
            section.width, section.height = width, height
            if size.get(_w("orient")) == "landscape" and height > width:
                section.width, section.height = height, width
    margins = sect.find(_w("pgMar"))
    if margins is not None:
        values = [
            abs(_num(margins.get(_w(side)), default) or 0) * TWIP
            for side, default in (("top", 1440), ("right", 1440), ("bottom", 1440), ("left", 1440))
        ]
        if (
            values[1] + values[3] < section.width - 72
            and values[0] + values[2] < section.height - 72
        ):
            section.margins = tuple(values)  # type: ignore[assignment]
        section.header_distance = (_num(margins.get(_w("header")), 708) or 0) * TWIP
        section.footer_distance = (_num(margins.get(_w("footer")), 708) or 0) * TWIP
    for tag, store in (("headerReference", section.headers), ("footerReference", section.footers)):
        for reference in sect.findall(_w(tag)):
            store[reference.get(_w("type"), "default")] = reference.get(f"{{{R}}}id", "")
    section.title_page = bool(_on(sect.find(_w("titlePg"))))
    return section


class _Writer:
    """Turns the XML of Word into HTML for MuPDF."""

    def __init__(
        self,
        package: _Package,
        part: str,
        styles: _Styles,
        numbering: _Numbering,
        fonts: Fonts,
        theme: dict[str, str],
        archive: pymupdf.Archive,
    ) -> None:
        self.package = package
        self.part = part
        self.rels = package.relations(part)
        self.styles = styles
        self.numbering = numbering
        self.fonts = fonts
        self.theme = theme
        self.archive = archive
        self.pictures: dict[str, str] = {}
        self.footnotes: list[tuple[int, str]] = []  # (number, HTML)
        self.notes_part: dict[str, ElementTree.Element] = {}
        self.anchor = 0
        self.page_field = False  # a PAGE field was found (in a header or footer)

    def child(self, part: str) -> _Writer:
        """The same, for a header, a footer or the notes (with their own relations)."""
        other = _Writer(
            self.package, part, self.styles, self.numbering, self.fonts, self.theme, self.archive
        )
        other.pictures = self.pictures
        return other

    # -- blocks --

    def blocks(self, parent: ElementTree.Element, out: list[str], width: float) -> None:
        """The paragraphs and tables inside ``parent``, one after the other."""
        previous_style: list[str | None] = [None]
        for element in self._block_children(parent):
            if element.tag == _w("p"):
                self.paragraph(element, out, width, previous_style)
            elif element.tag == _w("tbl"):
                self.table(element, out, width)
                previous_style[0] = None

    def _block_children(self, parent: ElementTree.Element):
        for element in parent:
            if element.tag in (_w("p"), _w("tbl")):
                yield element
            elif element.tag in (_w("sdt"),):
                content = element.find(_w("sdtContent"))
                if content is not None:
                    yield from self._block_children(content)
            elif element.tag in (_w("customXml"), _w("ins"), _w("smartTag")):
                yield from self._block_children(element)
            elif element.tag == f"{{{MC}}}AlternateContent":
                fallback = element.find(f"{{{MC}}}Fallback")
                if fallback is not None:
                    yield from self._block_children(fallback)

    def paragraph(
        self, p: ElementTree.Element, out: list[str], width: float, previous_style: list[str | None]
    ) -> None:
        ppr = p.find(_w("pPr"))
        direct = _para_props(ppr)
        style_id = direct.get("style")
        para, base_run = self.styles.para(style_id)
        if style_id is None:
            style_id = self.styles.default_paragraph_style
        num = direct.get("num") or para.get("num")
        label = None
        label_run: dict = {}
        if num and num[0] and num[0] != "0":
            level = num[1] if num[1] is not None else 0
            lvl = self.numbering.level(num[0], level)
            if lvl is not None:
                para.update(lvl.para)
                label = self.numbering.label(num[0], level)
                label_run = lvl.run
        para.update({key: value for key, value in direct.items() if key != "style"})
        # The mark at the end of the paragraph (rPr inside pPr) styles the
        # number of a list, and the line of an empty paragraph.
        mark = _run_props(ppr.find(_w("rPr")) if ppr is not None else None)

        content: list[str] = []
        breaks_before = bool(para.get("break_before"))
        pieces = self.inline(p, base_run, content)
        # A page break inside the paragraph: the text after it goes to a new page.
        parts: list[list[str]] = [[]]
        for piece in pieces:
            if piece is _PAGE_BREAK:
                parts.append([])
            else:
                parts[-1].append(piece)

        heading = self.styles.heading_level(style_id)
        if "outline" in direct:
            heading = None if direct["outline"] is None else min(direct["outline"] + 1, 6)
        css = self.para_css(para, previous_style[0] == style_id)
        empty_size = self.run_css_size({**base_run, **mark})
        for index, part in enumerate(parts):
            text = "".join(part)
            if index == 0 and label is not None and (text.strip() or label):
                label_props = {
                    **base_run,
                    **{k: v for k, v in mark.items() if k != "style"},
                    **label_run,
                }
                label_props.pop("underline", None)
                text = (
                    f'<span style="{self.run_css(label_props)}">{html.escape(label)}</span>'
                    + " \u00a0 "
                    + text
                )
            if not text.strip() and not part:
                text = f'<span style="font-size:{empty_size:.1f}pt">\u00a0</span>'
            style = css
            if (index == 0 and breaks_before) or index > 0:
                style += "page-break-before:always;"
            tag = f"h{heading}" if heading else "p"
            self.anchor += 1
            out.append(f'<{tag} id="a{self.anchor}" style="{style}">{text}</{tag}>')
        previous_style[0] = style_id
        if para.get("contextual") and out:
            pass  # handled through previous_style in para_css

    def para_css(self, para: dict, same_as_previous: bool) -> str:
        css = [f"text-align:{para.get('align', 'left')}"]
        before = (para.get("before") or 0) * TWIP
        after = (para.get("after") or 0) * TWIP
        if para.get("contextual") and same_as_previous:
            before = 0
        css.append(
            f"margin:{before:.1f}pt {max((para.get('right') or 0) * TWIP, 0):.1f}pt "
            f"{after:.1f}pt {max((para.get('left') or 0) * TWIP, 0):.1f}pt"
        )
        if para.get("first"):
            css.append(f"text-indent:{para['first'] * TWIP:.1f}pt")
        line = para.get("line")
        if line:
            value, rule = line
            if rule == "auto":
                css.append(f"line-height:{max(value / 240, 0.5) * 1.15:.2f}")
            elif value:
                css.append(f"line-height:{value * TWIP:.1f}pt")
        else:
            css.append("line-height:1.15")
        if para.get("background"):
            css.append(f"background-color:{para['background']}")
        for side, value in (para.get("borders") or {}).items():
            if value and value != "none":
                css.append(f"border-{side}:{value}")
                css.append(f"padding-{side}:1pt")
        if para.get("keep_next"):
            css.append("page-break-after:avoid")
        return ";".join(css) + ";"

    # -- text --

    def inline(
        self, parent: ElementTree.Element, base_run: dict, out: list[str], link: str | None = None
    ) -> list:
        """The runs inside a paragraph (or a link, or a field), as HTML pieces."""
        field_state = [0]  # 0 outside a field, 1 in its instruction, 2 in its result
        instructions: list[str] = []
        for element in parent:
            tag = element.tag
            if tag == _w("r"):
                self.run(element, base_run, out, field_state, instructions, link)
            elif tag == _w("hyperlink"):
                target = None
                rel = element.get(f"{{{R}}}id")
                if rel and rel in self.rels and self.rels[rel][2]:
                    target = self.rels[rel][1]
                elif element.get(_w("anchor")):
                    target = None  # links inside the document: kept as text
                self.inline(element, base_run, out, target or link)
            elif tag in (
                _w("ins"),
                _w("smartTag"),
                _w("customXml"),
                _w("fldSimple"),
                _w("dir"),
                _w("bdo"),
            ):
                if tag == _w("fldSimple") and "PAGE" in element.get(_w("instr"), "").split():
                    self.page_field = True
                    out.append("{PAGE}")
                    continue
                self.inline(element, base_run, out, link)
            elif tag == _w("sdt"):
                content = element.find(_w("sdtContent"))
                if content is not None:
                    self.inline(content, base_run, out, link)
            elif tag == f"{{{MC}}}AlternateContent":
                fallback = element.find(f"{{{MC}}}Fallback")
                if fallback is not None:
                    self.inline(fallback, base_run, out, link)
        return out

    def run(
        self,
        r: ElementTree.Element,
        base_run: dict,
        out: list,
        field_state: list[int],
        instructions: list[str],
        link: str | None,
    ) -> None:
        direct = _run_props(r.find(_w("rPr")))
        props = {**base_run, **self.styles.run(direct.get("style")), **direct}
        if props.get("hidden"):
            return
        text: list[str] = []

        def flush() -> None:
            if text:
                out.append(self.span("".join(text), props, link))
                text.clear()

        for element in r:
            tag = element.tag
            if tag == _w("fldChar"):
                kind = element.get(_w("fldCharType"))
                if kind == "begin":
                    flush()
                    field_state[0] = 1
                    instructions.clear()
                elif kind == "separate":
                    field_state[0] = 2
                    if "PAGE" in "".join(instructions).split():
                        self.page_field = True
                        out.append("{PAGE}")
                        field_state[0] = 3  # its old result is left out
                elif kind == "end":
                    flush()
                    field_state[0] = 0
                continue
            if field_state[0] == 1:
                if tag == _w("instrText"):
                    instructions.append(element.text or "")
                continue
            if field_state[0] == 3:
                continue
            if tag == _w("t"):
                text.append(element.text or "")
            elif tag == _w("tab"):
                # About up to Word's next stop, with spaces that searching
                # and copying take as one.
                flush()
                out.append(_TAB)
            elif tag in (_w("br"), _w("cr")):
                if element.get(_w("type")) == "page":
                    flush()
                    out.append(_PAGE_BREAK)
                elif element.get(_w("type")) != "column":
                    flush()
                    out.append("<br/>")
            elif tag == _w("noBreakHyphen"):
                text.append("\u2011")
            elif tag == _w("softHyphen"):
                text.append("\u00ad")
            elif tag == _w("sym"):
                char = element.get(_w("char"), "")
                with contextlib.suppress(ValueError):
                    text.append(_bullet(chr(int(char, 16))))
            elif tag in (_w("footnoteReference"), _w("endnoteReference")):
                flush()
                out.append(self.note(element))
            elif tag in (_w("drawing"), _w("pict"), _w("object")):
                flush()
                out.extend(self.drawing(element))
            elif tag == f"{{{MC}}}AlternateContent":
                flush()
                choice = element.find(f"{{{MC}}}Choice")
                fallback = element.find(f"{{{MC}}}Fallback")
                for option in (choice, fallback):
                    if option is not None:
                        found = []
                        for inner in option:
                            if inner.tag in (_w("drawing"), _w("pict")):
                                found.extend(self.drawing(inner))
                        if found:
                            out.extend(found)
                            break
        flush()

    def span(self, text: str, props: dict, link: str | None) -> str:
        if props.get("caps"):
            text = text.upper()
        escaped = html.escape(text, quote=False)
        # Several spaces in a row stay (HTML would join them into one).
        escaped = re.sub(r"  +", lambda m: " " + "\u00a0" * (len(m.group(0)) - 1), escaped)
        escaped = escaped.replace("\n", " ")
        css = self.run_css(props)
        inner = f'<span style="{css}">{escaped}</span>'
        if props.get("vert") == "superscript":
            inner = f"<sup>{inner}</sup>"
        elif props.get("vert") == "subscript":
            inner = f"<sub>{inner}</sub>"
        if link and re.match(r"(https?|mailto|ftp):", link, re.IGNORECASE):
            return f'<a href="{html.escape(link)}">{inner}</a>'
        return inner

    def run_css_size(self, props: dict) -> float:
        size = props.get("size") or 11
        if props.get("vert") in ("superscript", "subscript"):
            size *= 0.65
        return max(size, 1)

    def run_css(self, props: dict) -> str:
        css = [f"font-size:{self.run_css_size(props):.1f}pt"]
        font = props.get("font")
        if font and font.startswith("@"):
            font = self.theme.get(font[1:])
        css.append(f"font-family:{self.fonts.css_family(font or 'Calibri')}")
        css.append(f"font-weight:{'bold' if props.get('bold') else 'normal'}")
        css.append(f"font-style:{'italic' if props.get('italic') else 'normal'}")
        decorations = []
        if props.get("underline"):
            decorations.append("underline")
        if props.get("strike"):
            decorations.append("line-through")
        css.append(f"text-decoration:{' '.join(decorations) or 'none'}")
        css.append(f"color:{props.get('color') or '#000000'}")
        if props.get("background"):
            css.append(f"background-color:{props['background']}")
        if props.get("small_caps"):
            css.append("font-variant:small-caps")
        return ";".join(css)

    # -- footnotes --

    def note(self, reference: ElementTree.Element) -> str:
        note_id = reference.get(_w("id"), "")
        kind = "footnote" if reference.tag == _w("footnoteReference") else "endnote"
        number = len(self.footnotes) + 1
        element = self.notes_part.get(f"{kind}:{note_id}")
        if element is not None:
            body: list[str] = []
            self.blocks(element, body, 400)
            self.footnotes.append((number, "".join(body)))
        return f'<sup><span style="font-size:7.5pt">{number}</span></sup>'

    # -- pictures --

    def drawing(self, element: ElementTree.Element) -> list[str]:
        """The pictures (and the text of boxes) inside a drawing."""
        found: list[str] = []
        for blip in element.iter(f"{{{A}}}blip"):
            rel = blip.get(f"{{{R}}}embed")
            size = _drawing_size(element)
            picture = self.picture(rel, size)
            if picture:
                found.append(picture)
            break  # one picture per drawing; the others are previews or effects
        else:
            for image in element.iter(f"{{{V}}}imagedata"):
                rel = image.get(f"{{{R}}}id")
                shape = next(element.iter(f"{{{V}}}shape"), None)
                picture = self.picture(rel, _vml_size(shape) if shape is not None else None)
                if picture:
                    found.append(picture)
                break
        # Words written in a text box or a shape: kept, where it is anchored.
        for box in list(element.iter(f"{{{WPS}}}txbx")) + list(element.iter(f"{{{V}}}textbox")):
            content = box.find(_w("txbxContent"))
            if content is not None:
                inner: list[str] = []
                self.blocks(content, inner, 300)
                text = re.sub(r"</?(p|h\d)[^>]*>", " ", "".join(inner))
                if text.strip():
                    found.append(text)
        return found

    def picture(self, rel: str | None, size: tuple[float, float] | None) -> str | None:
        if not rel or rel not in self.rels:
            return None
        _kind, target, external = self.rels[rel]
        if external:
            return None
        if target not in self.pictures:
            data = self.package.read(target)
            if data is None:
                return None
            name = f"img{len(self.pictures)}{_picture_suffix(data)}"
            if not name.endswith((".png", ".jpg", ".gif", ".bmp", ".tif")):
                converted = _to_png(data)
                if converted is None:
                    self.pictures[target] = ""
                    return None
                data, name = converted, name.rsplit(".", 1)[0] + ".png"
            self.archive.add(data, name)
            self.pictures[target] = name
        name = self.pictures[target]
        if not name:
            return None
        style = ""
        if size and size[0] > 0 and size[1] > 0:
            style = f' style="width:{size[0]:.1f}pt;height:{size[1]:.1f}pt"'
        return f'<img src="{name}"{style}/>'

    # -- tables --

    def table(self, tbl: ElementTree.Element, out: list[str], width: float) -> None:
        tblpr = tbl.find(_w("tblPr"))
        style_el = tblpr.find(_w("tblStyle")) if tblpr is not None else None
        style_id = style_el.get(_w("val")) if style_el is not None else None
        borders = self.styles.table_borders(style_id)
        if tblpr is not None:
            borders.update(_table_borders(tblpr))
        grid = [
            (_num(col.get(_w("w")), 0) or 0) * TWIP
            for col in tbl.findall(f"{_w('tblGrid')}/{_w('gridCol')}")
        ]
        total = sum(grid)
        if total > width and total:
            grid = [g * width / total for g in grid]  # never wider than the page
        rows = [row for row in tbl if row.tag == _w("tr")]
        # Cells merged down: the first one gets a rowspan, the others go.
        layout: list[list[dict]] = []
        for row in rows:
            cells = []
            column = 0
            for tc in self._cells(row):
                tcpr = tc.find(_w("tcPr"))
                span = 1
                merge = None
                if tcpr is not None:
                    span_el = tcpr.find(_w("gridSpan"))
                    if span_el is not None:
                        span = max(int(_num(span_el.get(_w("val")), 1) or 1), 1)
                    merge_el = tcpr.find(_w("vMerge"))
                    if merge_el is not None:
                        merge = merge_el.get(_w("val"), "continue")
                cells.append({"tc": tc, "column": column, "span": span, "merge": merge, "rows": 1})
                column += span
            layout.append(cells)
        for index, cells in enumerate(layout):
            for cell in cells:
                if cell["merge"] == "restart":
                    below = index + 1
                    while below < len(layout):
                        match = [c for c in layout[below] if c["column"] == cell["column"]]
                        if match and match[0]["merge"] == "continue":
                            cell["rows"] += 1
                            match[0]["skip"] = True
                            below += 1
                        else:
                            break
        has_inside = any(borders.get(side) not in (None, "none") for side in ("insideH", "insideV"))
        default_border = borders.get("insideH") or borders.get("top") or "0.5pt solid #000000"
        drawn = has_inside or any(
            borders.get(side) not in (None, "none") for side in ("top", "bottom", "left", "right")
        )
        table_width = sum(grid) if grid else width
        html_rows = []
        for cells in layout:
            html_cells = []
            for cell in cells:
                if cell.get("skip"):
                    continue
                tc = cell["tc"]
                tcpr = tc.find(_w("tcPr"))
                cell_width = (
                    sum(grid[cell["column"] : cell["column"] + cell["span"]]) if grid else 0
                )
                css = ["padding:1pt 5pt", "vertical-align:top"]
                if cell_width:
                    css.append(f"width:{max(cell_width - 10, 5):.1f}pt")
                if drawn:
                    css.append(f"border:{default_border if has_inside else 'none'}")
                cell_borders = tcpr.find(_w("tcBorders")) if tcpr is not None else None
                if cell_borders is not None:
                    for side in ("top", "bottom", "left", "right", "start", "end"):
                        value = _border(cell_borders.find(_w(side)))
                        if value:
                            css.append(f"border-{_SIDES.get(side, side)}:{value}")
                if tcpr is not None:
                    shading = tcpr.find(_w("shd"))
                    if shading is not None and _shading(shading):
                        css.append(f"background-color:{_shading(shading)}")
                    valign = tcpr.find(_w("vAlign"))
                    if valign is not None:
                        css[1] = "vertical-align:" + {"center": "middle", "bottom": "bottom"}.get(
                            valign.get(_w("val"), "top"), "top"
                        )
                inner: list[str] = []
                self.blocks(tc, inner, cell_width or width / max(len(cells), 1))
                spans = ""
                if cell["span"] > 1:
                    spans += f' colspan="{cell["span"]}"'
                if cell["rows"] > 1:
                    spans += f' rowspan="{cell["rows"]}"'
                html_cells.append(f'<td{spans} style="{";".join(css)}">{"".join(inner)}</td>')
            html_rows.append(f"<tr>{''.join(html_cells)}</tr>")
        outer = "border-collapse:collapse;margin:0 0 6pt 0"
        if drawn and not has_inside:
            for side in ("top", "bottom", "left", "right"):
                value = borders.get(side)
                if value and value != "none":
                    outer += f";border-{side}:{value}"
        outer += f";width:{min(table_width, width):.1f}pt"
        out.append(f'<table style="{outer}">{"".join(html_rows)}</table>')

    def _cells(self, row: ElementTree.Element):
        for element in row:
            if element.tag == _w("tc"):
                yield element
            elif element.tag in (_w("sdt"),):
                content = element.find(_w("sdtContent"))
                if content is not None:
                    yield from self._cells(content)
            elif element.tag == _w("customXml"):
                yield from self._cells(element)


_PAGE_BREAK = object()
_SIDES = {"start": "left", "end": "right"}  # Word's names for the sides, in CSS
# MuPDF leaves out the margins of an empty span: spaces that do not join.
_TAB = " \u00a0 \u00a0 \u00a0 "  # about 1.25 cm, Word's stop


def _drawing_size(element: ElementTree.Element) -> tuple[float, float] | None:
    extent = next(element.iter(f"{{{WP}}}extent"), None)
    if extent is None:
        return None
    return ((_num(extent.get("cx"), 0) or 0) * EMU, (_num(extent.get("cy"), 0) or 0) * EMU)


def _vml_size(shape: ElementTree.Element) -> tuple[float, float] | None:
    style = shape.get("style", "")
    sizes = {}
    for key in ("width", "height"):
        match = re.search(rf"{key}:\s*([\d.]+)\s*(pt|in|px)?", style)
        if match:
            value = float(match.group(1))
            unit = match.group(2) or "px"
            sizes[key] = value * {"pt": 1, "in": 72, "px": 0.75}[unit]
    if len(sizes) == 2:
        return sizes["width"], sizes["height"]
    return None


def _picture_suffix(data: bytes) -> str:
    if data.startswith(b"\x89PNG"):
        return ".png"
    if data.startswith(b"\xff\xd8"):
        return ".jpg"
    if data[:4] in (b"GIF8",):
        return ".gif"
    if data.startswith(b"BM"):
        return ".bmp"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return ".tif"
    return ".other"


def _to_png(data: bytes) -> bytes | None:
    """Pictures MuPDF does not take as they are (WebP, JXR…), as PNG if it can read them."""
    try:
        return pymupdf.Pixmap(data).tobytes("png")
    except Exception:
        return None  # Windows metafiles (EMF, WMF) and others: left out


def _theme_fonts(package: _Package, rels: dict) -> dict[str, str]:
    fonts = {"minor": "Calibri", "major": "Calibri Light"}
    for kind, target, external in rels.values():
        if kind == "theme" and not external:
            theme = package.xml(target)
            if theme is None:
                break
            for which in ("minor", "major"):
                latin = theme.find(f".//{{{A}}}{which}Font/{{{A}}}latin")
                if latin is not None and latin.get("typeface"):
                    fonts[which] = latin.get("typeface")
            break
    return fonts


# ---- laying out the pages ------------------------------------------------------


BASE_CSS = """
body {margin:0; padding:0;}
p, h1, h2, h3, h4, h5, h6 {padding:0; orphans:2; widows:2;}
h1, h2, h3, h4, h5, h6 {font-size:inherit; font-weight:normal;}
table {border-spacing:0;}
td p, td h1, td h2, td h3, td h4, td h5, td h6 {margin-top:0;}
sup, sub {line-height:0;}
a {color:inherit;}
"""


def is_word_document(path: str | Path) -> bool:
    """True if ``path`` is a Word 2007 or later document, whatever its name."""
    try:
        with zipfile.ZipFile(path) as package:
            names = set(package.namelist())
    except (zipfile.BadZipFile, OSError, ValueError):
        return False
    return "word/document.xml" in names or (
        "[Content_Types].xml" in names and any(n.startswith("word/") for n in names)
    )


def convert(
    source: str | Path,
    target: str | Path,
    fonts: Fonts | None = None,
    stop: Callable[[], bool] | None = None,
) -> int:
    """Write the Word document ``source`` as the PDF ``target``. Returns its pages.

    Raises ``WordImportError`` if it cannot be read. ``fonts`` are the fonts
    of the computer (found by themselves when not given).
    """
    source = Path(source)
    package = _Package(source)
    try:
        return _convert(package, Path(target), fonts if fonts is not None else Fonts())
    finally:
        package.close()


def _convert(package: _Package, target: Path, fonts: Fonts) -> int:
    main = package.main_part()
    document = package.xml(main)
    if document is None or document.find(_w("body")) is None:
        raise WordImportError("no word/document.xml")
    rels = package.relations(main)
    styles_part = numbering_part = None
    notes_parts: list[tuple[str, str]] = []
    for kind, part, external in rels.values():
        if external:
            continue
        if kind == "styles":
            styles_part = part
        elif kind == "numbering":
            numbering_part = part
        elif kind in ("footnotes", "endnotes"):
            notes_parts.append((kind[:-1], part))
    styles = _Styles(package.xml(styles_part) if styles_part else None)
    numbering = _Numbering(package.xml(numbering_part) if numbering_part else None)
    archive = pymupdf.Archive()
    writer = _Writer(package, main, styles, numbering, fonts, _theme_fonts(package, rels), archive)
    for kind, part in notes_parts:
        root = package.xml(part)
        if root is not None:
            note_writer_rels = package.relations(part)
            for note in root.findall(_w(kind)):
                if note.get(_w("type")) in (None, "normal"):
                    writer.notes_part[f"{kind}:{note.get(_w('id'))}"] = note
            if note_writer_rels:
                writer.rels = {**note_writer_rels, **writer.rels}

    body = document.find(_w("body"))
    sections: list[Section] = []
    current: list[ElementTree.Element] = []
    groups: list[tuple[list[ElementTree.Element], ElementTree.Element | None]] = []
    for element in body:
        if element.tag == _w("sectPr"):
            continue
        current.append(element)
        ppr = element.find(_w("pPr")) if element.tag == _w("p") else None
        sect = ppr.find(_w("sectPr")) if ppr is not None else None
        if sect is not None:  # the last paragraph of a section says how it is
            groups.append((current, sect))
            current = []
    groups.append((current, body.find(_w("sectPr"))))
    previous = None
    for elements, sect in groups:
        section = _section(sect, previous)
        previous = section
        holder = ElementTree.Element("holder")
        holder.extend(elements)
        content_width = section.width - section.margins[1] - section.margins[3]
        writer.blocks(holder, section.html, content_width)
        sections.append(section)
    if writer.footnotes:
        notes = ['<hr style="width:30%;text-align:left"/>']
        for number, note in writer.footnotes:
            notes.append(
                f'<div style="font-size:9pt"><sup>{number}</sup> '
                f"{re.sub(r'font-size:[0-9.]+pt', 'font-size:9pt', note)}</div>"
            )
        sections[-1].html.extend(notes)

    face_css, face_files = fonts.css()
    for name, path in face_files:
        with contextlib.suppress(OSError):
            archive.add(_without_ligatures(path.read_bytes()), name)
    css = BASE_CSS + face_css
    return write_pages(sections, _header_reader(writer), archive, css, target)


def _header_reader(writer: _Writer) -> Callable[[str | None], str]:
    """The HTML of a header or footer of Word, by its relation id."""
    cache: dict[str, str] = {}

    def content(rel: str | None) -> str:
        if not rel or rel not in writer.rels:
            return ""
        part = writer.rels[rel][1]
        if part not in cache:
            root = writer.package.xml(part)
            html_parts: list[str] = []
            if root is not None:
                child = writer.child(part)
                child.blocks(root, html_parts, 400)
            cache[part] = "".join(html_parts)
        return cache[part]

    return content


def write_pages(
    sections: list[Section],
    header: Callable[[str | None], str],
    archive: pymupdf.Archive,
    css: str,
    target: Path,
) -> int:
    """Lay out the HTML of each section on its pages and write the PDF ``target``.

    ``header`` gives the HTML of a header or footer from what a section
    keeps in ``headers`` and ``footers``; «{PAGE}» in it is the page number.
    Used for Word and for the other documents written as HTML (ODT, RTF).
    Returns how many pages there are.
    """
    result = pymupdf.open()
    toc: list[list] = []
    section_of_page: list[Section] = []
    for section in sections:
        if not section.html:
            continue
        body = "".join(section.html)
        story = pymupdf.Story(html=f"<body>{body}</body>", user_css=css, archive=archive)
        page_rect = pymupdf.Rect(0, 0, section.width, section.height)
        top, right, bottom, left = section.margins
        where = pymupdf.Rect(left, top, section.width - right, section.height - bottom)
        if where.is_empty:
            where = page_rect + (36, 36, -36, -36)
        first_page = result.page_count
        positions: list = []

        def rect_fn(_number, _filled, page_rect=page_rect, where=where):
            return page_rect, where, None

        def position_fn(position, positions=positions):
            if position.heading and position.open_close & 1 and position.text.strip():
                positions.append(position)

        try:
            written = story.write_with_links(rect_fn, position_fn)
        except Exception as error:  # MuPDF raises several unrelated error types
            raise WordImportError(f"layout failed: {error}") from error
        if written.page_count > MAX_PAGES:
            raise WordImportError("too many pages")
        result.insert_pdf(written)
        written.close()
        for position in positions:
            toc.append(
                [
                    position.heading,
                    position.text.strip()[:200],
                    first_page + position.page_num - 1,
                    position.rect[1],
                ]
            )
        section_of_page.extend([section] * (result.page_count - first_page))
    if result.page_count == 0:
        result.new_page(width=DEFAULT_PAGE[0], height=DEFAULT_PAGE[1])
        section_of_page.append(Section())
    _headers_and_footers(result, section_of_page, header, archive, css)
    if toc:
        _set_toc(result, toc)
    with contextlib.suppress(Exception):
        result.subset_fonts()
    _plain_spaces(result)
    try:
        result.save(target, garbage=3, deflate=True)
    except Exception as error:
        raise WordImportError(f"cannot write {target}: {error}") from error
    finally:
        count = result.page_count
        result.close()
    return count


def _without_ligatures(data: bytes) -> bytes:
    """The font with its letter substitutions (GSUB) hidden.

    Calibri joins «t» and «í» into one drawing, and MuPDF then says that
    drawing is a «ơ»: «Artículo» could not be found nor copied. Without the
    table (renamed, so nothing reads it) every letter is drawn on its own,
    as Word does by default. Spacing between letters (GPOS) stays.
    """
    if len(data) < 12 or data[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
        return data  # not a single TrueType or OpenType font: left as it is
    count = int.from_bytes(data[4:6], "big")
    changed = bytearray(data)
    for index in range(count):
        at = 12 + 16 * index
        if changed[at : at + 4] == b"GSUB":
            changed[at : at + 4] = b"GSUZ"  # same place in the sorted list of tables
    return bytes(changed)


# What some codes of a font are said to be, and what they are better said to be:
# the no-break space as a plain one (fonts such as Calibri draw both alike, and
# copied text had odd spaces), the hyphens as «-» (a minus sign was copied as
# «‐»), and letters the font joins in one drawing (ﬁ, ﬂ…) as the letters
# themselves, so that copied text and other readers' searches find the word.
_BETTER_TEXT = {
    0x00A0: " ",
    0x2010: "-",  # Calibri draws «-» and the hyphen alike, and says it is the hyphen
    0x2011: "-",
    0xFB00: "ff",
    0xFB01: "fi",
    0xFB02: "fl",
    0xFB03: "ffi",
    0xFB04: "ffl",
    0xFB06: "st",
}
_CMAP_BLOCK = re.compile(rb"(\d+)\s+begin(bfchar|bfrange)(.*?)end\2", re.DOTALL)
_CMAP_CHAR = re.compile(rb"<([0-9A-Fa-f]+)>\s*()(<[0-9A-Fa-f]*>)")
_CMAP_RANGE = re.compile(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]*>|\[[^\]]*\])")


def _plain_spaces(doc: pymupdf.Document) -> None:
    """Spaces that copy as spaces.

    In fonts such as Calibri the space and the no-break space are one same
    drawing, and MuPDF may say it is the no-break one: copied text then had
    odd spaces. Every no-break space of the text is said to be a plain one
    (they all look the same).
    """
    for xref in range(1, doc.xref_length()):
        with contextlib.suppress(Exception):
            kind, value = doc.xref_get_key(xref, "ToUnicode")
            if kind != "xref":
                continue
            cmap_xref = int(value.split()[0])
            cmap = doc.xref_stream(cmap_xref)
            fixed = _space_cmap(cmap)
            if fixed != cmap:
                doc.update_stream(cmap_xref, fixed)


def _space_cmap(cmap: bytes) -> bytes:
    """A ToUnicode map where the codes said to be one of ``_BETTER_TEXT`` say
    the better text. A range that covers one is split into single codes."""

    def hex_text(text: str) -> bytes:
        return b"<" + text.encode("utf-16-be").hex().upper().encode() + b">"

    def better(value: int) -> str | None:
        return _BETTER_TEXT.get(value)

    def block(match: re.Match) -> bytes:
        kind = match.group(2)
        entries = []
        changed = False
        pattern = _CMAP_CHAR if kind == b"bfchar" else _CMAP_RANGE
        found = list(pattern.finditer(match.group(3)))
        if len(found) != int(match.group(1)):
            return match.group(0)  # not a map this understands: left alone
        for entry in found:
            first, last, target = entry.groups()
            if not target.startswith(b"<") or len(target) != 6:
                entries.append(entry.group(0).strip())
                continue
            start = int(target[1:-1], 16)
            if kind == b"bfchar":
                text = better(start)
                if text is not None:
                    entries.append(b"<" + first + b"> " + hex_text(text))
                    changed = True
                else:
                    entries.append(entry.group(0).strip())
                continue
            low, high = int(first, 16), int(last, 16)
            if not any(better(start + i) for i in range(high - low + 1)):
                entries.append(entry.group(0).strip())
                continue
            changed = True
            width = len(first)
            run_from = None
            for code in range(low, high + 1):
                text = better(start + code - low)
                if text is None:
                    if run_from is None:
                        run_from = code
                    continue
                if run_from is not None:
                    entries.append(
                        b"<%s> <%s> <%04X>"
                        % (
                            f"{run_from:0{width}X}".encode(),
                            f"{code - 1:0{width}X}".encode(),
                            start + run_from - low,
                        )
                    )
                    run_from = None
                code_hex = f"{code:0{width}X}".encode()
                entries.append(b"<" + code_hex + b"> <" + code_hex + b"> " + hex_text(text))
            if run_from is not None:
                entries.append(
                    b"<%s> <%s> <%04X>"
                    % (
                        f"{run_from:0{width}X}".encode(),
                        f"{high:0{width}X}".encode(),
                        start + run_from - low,
                    )
                )
        if not changed:
            return match.group(0)
        # A block holds at most 100 entries.
        blocks = []
        for index in range(0, len(entries), 100):
            part = entries[index : index + 100]
            blocks.append(b"%d begin%s\n%s\nend%s" % (len(part), kind, b"\n".join(part), kind))
        return b"\n".join(blocks)

    return _CMAP_BLOCK.sub(block, cmap)


def _set_toc(doc: pymupdf.Document, toc: list[list]) -> None:
    # A table of contents must not jump down more than one level at a time.
    fixed = []
    level = 0
    for heading, text, page, y in toc:
        heading = min(heading, level + 1)
        level = heading
        fixed.append(
            [
                heading,
                text,
                page + 1,
                {"kind": pymupdf.LINK_GOTO, "page": page, "to": pymupdf.Point(0, y), "zoom": 0},
            ]
        )
    with contextlib.suppress(Exception):
        doc.set_toc(fixed)


def _headers_and_footers(
    doc: pymupdf.Document,
    sections: list[Section],
    content: Callable[[str | None], str],
    archive: pymupdf.Archive,
    css: str,
) -> None:
    section_start = 0
    for index, page in enumerate(doc):
        section = sections[index] if index < len(sections) else sections[-1]
        if index == 0 or section is not sections[index - 1]:
            section_start = index
        first = index == section_start and section.title_page
        even = (index + 1) % 2 == 0
        for store, at_top in ((section.headers, True), (section.footers, False)):
            rel = (
                store.get("first")
                if first
                else (store.get("even") if even and "even" in store else store.get("default"))
            )
            if first and "first" not in store:
                rel = None
            text = content(rel)
            if not re.sub(r"<[^>]+>|\u00a0|\s", "", text):
                continue  # nothing written in it
            text = text.replace("{PAGE}", str(index + 1))
            top, right, bottom, left = section.margins
            if at_top:
                rect = pymupdf.Rect(
                    left,
                    section.header_distance,
                    page.rect.width - right,
                    max(top, section.header_distance + 12),
                )
            else:
                rect = pymupdf.Rect(
                    left,
                    min(page.rect.height - bottom, page.rect.height - section.footer_distance - 24),
                    page.rect.width - right,
                    page.rect.height - section.footer_distance,
                )
            with contextlib.suppress(Exception):
                page.insert_htmlbox(rect, text, css=css, archive=archive)
