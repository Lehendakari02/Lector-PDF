"""Opening LibreOffice and OpenOffice documents (.odt): written as a PDF that
looks like the original.

An .odt is a zip with the text in ``content.xml`` and the styles in
``styles.xml`` (the OpenDocument standard). They are read here and given to
MuPDF as HTML, the same way as Word documents (``word_import``): styles with
what they inherit, numbered lists and bullets, tables with joined cells,
pictures, links, footnotes, headers and footers with the page number, page
size and margins. Headings make the index of the PDF.

Nothing here needs LibreOffice nor any library besides PyMuPDF.
"""

from __future__ import annotations

import contextlib
import html
import re
from pathlib import Path
from xml.etree import ElementTree

import pymupdf

from app.core.word_import import (
    BASE_CSS,
    DEFAULT_PAGE,
    Fonts,
    Section,
    WordImportError,
    _bullet,
    _format_number,
    _Package,
    _picture_suffix,
    _to_png,
    _without_ligatures,
    write_pages,
)

NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "style": "urn:oasis:names:tc:opendocument:xmlns:style:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
    "fo": "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0",
    "xlink": "http://www.w3.org/1999/xlink",
    "svg": "urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0",
}


def _q(name: str) -> str:
    """«text:p» → «{urn:…:text:1.0}p»."""
    prefix, _, local = name.partition(":")
    return f"{{{NS[prefix]}}}{local}"


# Properties of a style that are kept: (kind of properties, attribute).
_TEXT_KEYS = (
    "fo:font-weight",
    "fo:font-style",
    "fo:color",
    "fo:font-size",
    "fo:background-color",
    "fo:text-transform",
    "fo:font-variant",
    "style:text-underline-style",
    "style:text-line-through-style",
    "style:text-position",
    "style:font-name",
    "fo:font-family",
    "text:display",
)
_PARA_KEYS = (
    "fo:text-align",
    "fo:margin-left",
    "fo:margin-right",
    "fo:margin-top",
    "fo:margin-bottom",
    "fo:text-indent",
    "fo:line-height",
    "fo:break-before",
    "fo:break-after",
    "fo:background-color",
    "fo:border",
    "fo:border-top",
    "fo:border-bottom",
    "fo:border-left",
    "fo:border-right",
    "fo:keep-with-next",
)
_CELL_KEYS = (
    "fo:background-color",
    "fo:border",
    "fo:border-top",
    "fo:border-bottom",
    "fo:border-left",
    "fo:border-right",
    "style:vertical-align",
    "fo:padding",
)


def length(value: str | None, base: float = 12) -> float | None:
    """An OpenDocument length («2cm», «0.5in», «12pt», «150%») in points."""
    if not value:
        return None
    match = re.fullmatch(r"\s*(-?[\d.]+)\s*(cm|mm|in|pt|pc|px|%)?\s*", value)
    if not match:
        return None
    number = float(match.group(1))
    unit = match.group(2) or "pt"
    if unit == "%":
        return number / 100 * base
    return (
        number * {"cm": 72 / 2.54, "mm": 72 / 25.4, "in": 72, "pt": 1, "pc": 12, "px": 0.75}[unit]
    )


class _Styles:
    """The named and automatic styles, with what each inherits."""

    def __init__(self) -> None:
        self.styles: dict[tuple[str, str], dict] = {}  # (family, name) → style
        self.defaults: dict[str, dict] = {}  # family → properties
        self.lists: dict[str, dict[int, dict]] = {}  # list style → level → how
        self.fonts: dict[str, str] = {}  # font name → family
        self.page_layouts: dict[str, dict] = {}
        self.master_pages: dict[str, ElementTree.Element] = {}

    def read(self, root: ElementTree.Element | None) -> None:
        if root is None:
            return
        for face in root.iter(_q("style:font-face")):
            family = face.get(_q("svg:font-family"), "").strip("'\"")
            self.fonts[face.get(_q("style:name"), "")] = family or face.get(_q("style:name"), "")
        for holder in (
            root.find(_q("office:styles")),
            root.find(_q("office:automatic-styles")),
        ):
            if holder is None:
                continue
            for default in holder.findall(_q("style:default-style")):
                self.defaults[default.get(_q("style:family"), "")] = _properties(default)
            for style in holder.findall(_q("style:style")):
                props = _properties(style)
                props["parent"] = style.get(_q("style:parent-style-name"))
                props["list"] = style.get(_q("style:list-style-name"))
                props["master"] = style.get(_q("style:master-page-name"))
                props["outline"] = style.get(_q("style:default-outline-level"))
                key = (style.get(_q("style:family"), ""), style.get(_q("style:name"), ""))
                self.styles[key] = props
            for list_style in holder.findall(_q("text:list-style")):
                levels = {}
                for level in list_style:
                    number = int(level.get(_q("text:level"), "1") or 1)
                    how = {
                        "bullet": level.get(_q("text:bullet-char")),
                        "format": level.get(_q("style:num-format"), ""),
                        "prefix": level.get(_q("style:num-prefix"), ""),
                        "suffix": level.get(_q("style:num-suffix"), ""),
                        "start": int(level.get(_q("text:start-value"), "1") or 1),
                        "display": int(level.get(_q("text:display-levels"), "1") or 1),
                        "indent": 0.0,
                    }
                    props = level.find(_q("style:list-level-properties"))
                    if props is not None:
                        alignment = props.find(_q("style:list-level-label-alignment"))
                        source = alignment if alignment is not None else props
                        how["indent"] = (
                            length(source.get(_q("fo:margin-left")))
                            or length(props.get(_q("text:space-before")))
                            or 0.0
                        )
                        how["indent"] = max(how["indent"], 18.0 * number)
                    levels[number] = how
                self.lists[list_style.get(_q("style:name"), "")] = levels
            for layout in holder.findall(_q("style:page-layout")):
                props = layout.find(_q("style:page-layout-properties"))
                if props is not None:
                    self.page_layouts[layout.get(_q("style:name"), "")] = {
                        name: props.get(_q(name))
                        for name in (
                            "fo:page-width",
                            "fo:page-height",
                            "fo:margin-top",
                            "fo:margin-bottom",
                            "fo:margin-left",
                            "fo:margin-right",
                        )
                    }
        master = root.find(_q("office:master-styles"))
        if master is not None:
            for page in master.findall(_q("style:master-page")):
                self.master_pages[page.get(_q("style:name"), "")] = page

    def resolved(self, family: str, name: str | None) -> dict:
        """The properties of a style, with those of its parents and the defaults."""
        chain = []
        seen = set()
        while name and (family, name) in self.styles and name not in seen:
            seen.add(name)
            chain.append(self.styles[(family, name)])
            name = self.styles[(family, name)].get("parent")
        props = dict(self.defaults.get(family, {}))
        for style in reversed(chain):
            props.update({k: v for k, v in style.items() if v is not None})
        return props


def _properties(style: ElementTree.Element) -> dict:
    props: dict = {}
    for tag, keys in (
        ("style:text-properties", _TEXT_KEYS),
        ("style:paragraph-properties", _PARA_KEYS),
        ("style:table-cell-properties", _CELL_KEYS),
    ):
        found = style.find(_q(tag))
        if found is None:
            continue
        for key in keys:
            value = found.get(_q(key))
            if value is not None:
                props[("cell:" if tag.endswith("cell-properties") else "") + key] = value
    columns = style.find(_q("style:table-column-properties"))
    if columns is not None:
        props["column-width"] = columns.get(_q("style:column-width"))
    table = style.find(_q("style:table-properties"))
    if table is not None:
        props["table-width"] = table.get(_q("style:width"))
    return props


class _Writer:
    """Turns OpenDocument text into HTML for MuPDF."""

    def __init__(
        self, package: _Package, styles: _Styles, fonts: Fonts, archive: pymupdf.Archive
    ) -> None:
        self.package = package
        self.styles = styles
        self.fonts = fonts
        self.archive = archive
        self.pictures: dict[str, str] = {}
        self.notes: list[tuple[str, str]] = []
        self.counters: dict[str, list[int]] = {}
        self.anchor = 0

    # -- blocks --

    def blocks(self, parent: ElementTree.Element, out: list[str], list_info=None) -> None:
        for element in parent:
            tag = element.tag
            if tag in (_q("text:p"), _q("text:h")):
                self.paragraph(element, out, list_info)
            elif tag == _q("text:list"):
                self.list(element, out, list_info)
            elif tag == _q("table:table"):
                self.table(element, out)
            elif tag in (
                _q("text:section"),
                _q("text:index-body"),
                _q("text:table-of-content"),
                _q("text:alphabetical-index"),
                _q("text:illustration-index"),
            ):
                body = element.find(_q("text:index-body"))
                self.blocks(body if body is not None else element, out, list_info)
            elif tag == _q("text:soft-page-break"):
                continue

    def list(self, element: ElementTree.Element, out: list[str], outer=None) -> None:
        style = element.get(_q("text:style-name")) or (outer["style"] if outer else None)
        level = (outer["level"] + 1) if outer else 1
        restart = element.get(_q("text:continue-numbering")) != "true"
        if style and restart and level == 1 and not outer:
            pass  # a list carries on its numbers only when it says so
        key = style or ""
        counters = self.counters.setdefault(key, [0] * 11)
        if restart and not outer and element.get(_q("text:continue-list")) is None:
            counters[:] = [0] * 11
        for item in element:
            if item.tag not in (_q("text:list-item"), _q("text:list-header")):
                continue
            header = item.tag == _q("text:list-header")
            if not header:
                start = item.get(_q("text:start-value"))
                how = self.styles.lists.get(key, {}).get(level, {})
                if start:
                    counters[level] = int(start) - 1
                elif counters[level] == 0:
                    counters[level] = how.get("start", 1) - 1
                counters[level] += 1
                for deeper in range(level + 1, 11):
                    counters[deeper] = 0
            info = {"style": style, "level": level, "first": not header, "counters": list(counters)}
            self.blocks(item, out, info)

    def label(self, info: dict) -> str:
        how = self.styles.lists.get(info["style"] or "", {}).get(info["level"], {})
        if how.get("bullet") is not None:
            return _bullet(how["bullet"]) if how["bullet"] else "•"
        fmt = how.get("format", "")
        if not fmt:
            return ""
        shown = []
        first = info["level"] - min(how.get("display", 1), info["level"]) + 1
        for level in range(first, info["level"] + 1):
            other = self.styles.lists.get(info["style"] or "", {}).get(level, {})
            shown.append(_odf_number(info["counters"][level], other.get("format") or fmt))
        return f"{how.get('prefix', '')}{'.'.join(shown)}{how.get('suffix', '')}"

    def paragraph(self, p: ElementTree.Element, out: list[str], info=None) -> None:
        family_name = p.get(_q("text:style-name"))
        props = self.styles.resolved("paragraph", family_name)
        heading = None
        if p.tag == _q("text:h"):
            heading = min(int(p.get(_q("text:outline-level"), "1") or 1), 6)
        css = self.para_css(props)
        if info:
            how = self.styles.lists.get(info["style"] or "", {}).get(info["level"], {})
            indent = how.get("indent") or 18.0 * info["level"]
            css += f"margin-left:{indent:.1f}pt;text-indent:-12pt;"
        content: list[str] = []
        self.inline(p, props, content, None)
        text = "".join(content)
        if info and info.get("first"):
            label = self.label(info)
            if label:
                text = f"<span>{html.escape(label)}</span>   " + text
            info["first"] = False  # the next paragraphs of the item have no number
        if not re.sub(r"<[^>]+>|\s", "", text) and "<img" not in text:
            size = length(props.get("fo:font-size"), 12) or 12
            text = f'<span style="font-size:{size:.1f}pt"> </span>'
        tag = f"h{heading}" if heading else "p"
        self.anchor += 1
        out.append(f'<{tag} id="o{self.anchor}" style="{css}">{text}</{tag}>')

    def para_css(self, props: dict) -> str:
        css = []
        align = props.get("fo:text-align")
        if align:
            css.append(
                "text-align:"
                + {
                    "start": "left",
                    "end": "right",
                    "justify": "justify",
                    "center": "center",
                    "left": "left",
                    "right": "right",
                }.get(align, "left")
            )
        margins = [
            length(props.get(f"fo:margin-{side}")) or 0
            for side in ("top", "right", "bottom", "left")
        ]
        css.append("margin:" + " ".join(f"{max(m, 0):.1f}pt" for m in margins))
        indent = length(props.get("fo:text-indent"))
        if indent:
            css.append(f"text-indent:{indent:.1f}pt")
        line = props.get("fo:line-height")
        if line and line.endswith("%"):
            css.append(f"line-height:{max(float(line[:-1]) / 100, 0.5) * 1.15:.2f}")
        elif line and length(line):
            css.append(f"line-height:{length(line):.1f}pt")
        else:
            css.append("line-height:1.15")
        if props.get("fo:background-color", "transparent") not in ("transparent", "#ffffff"):
            css.append(f"background-color:{props['fo:background-color']}")
        for side in ("top", "bottom", "left", "right"):
            border = props.get(f"fo:border-{side}") or props.get("fo:border")
            if border and border != "none":
                css.append(f"border-{side}:{_border(border)};padding-{side}:1pt")
        if props.get("fo:break-before") == "page":
            css.append("page-break-before:always")
        if props.get("fo:break-after") == "page":
            css.append("page-break-after:always")
        return ";".join(css) + ";"

    # -- text --

    def inline(
        self, parent: ElementTree.Element, props: dict, out: list[str], link: str | None
    ) -> None:
        if parent.text:
            out.append(self.span(parent.text, props, link))
        for element in parent:
            tag = element.tag
            if tag == _q("text:span"):
                inner = {
                    **props,
                    **{
                        k: v
                        for k, v in self.styles.resolved(
                            "text", element.get(_q("text:style-name"))
                        ).items()
                        if v is not None
                    },
                }
                self.inline(element, inner, out, link)
            elif tag == _q("text:a"):
                self.inline(element, props, out, element.get(_q("xlink:href")) or link)
            elif tag == _q("text:s"):
                count = int(element.get(_q("text:c"), "1") or 1)
                out.append(
                    self.span(" " + " " * max(count - 1, 0) if count > 1 else " ", props, link)
                )
            elif tag == _q("text:tab"):
                out.append("       ")
            elif tag == _q("text:line-break"):
                out.append("<br/>")
            elif tag == _q("text:note"):
                out.append(self.note(element))
            elif tag == _q("draw:frame"):
                out.extend(self.frame(element))
            elif tag in (_q("draw:a"),):
                for frame in element.findall(_q("draw:frame")):
                    out.extend(self.frame(frame))
            elif tag == _q("text:page-number"):
                out.append(self.span("{PAGE}", props, link))
            elif tag in (
                _q("office:annotation"),
                _q("text:bookmark-ref"),
                _q("office:annotation-end"),
                _q("text:tracked-changes"),
            ):
                pass  # comments and change marks are not part of the text
            elif tag == _q("text:soft-page-break"):
                pass
            else:
                # Fields (dates, chapter names, references…): their text as shown.
                self.inline(element, props, out, link)
            if element.tail:
                out.append(self.span(element.tail, props, link))

    def span(self, text: str, props: dict, link: str | None) -> str:
        if props.get("text:display") == "none":
            return ""
        if props.get("fo:text-transform") == "uppercase":
            text = text.upper()
        escaped = html.escape(text, quote=False).replace("\n", " ")
        escaped = re.sub(r"  +", lambda m: " " + " " * (len(m.group(0)) - 1), escaped)
        css = []
        size = length(props.get("fo:font-size"), 12) or 12
        position = props.get("style:text-position", "")
        vert = None
        if position.startswith(("super", "sub")) or re.match(r"-?\d", position):
            first = position.split()[0]
            vert = (
                "sup"
                if first == "super" or (first[0].isdigit() and float(first.rstrip("%")) > 0)
                else "sub"
            )
            size *= 0.65
        css.append(f"font-size:{size:.1f}pt")
        font = self.styles.fonts.get(props.get("style:font-name", ""), "") or props.get(
            "fo:font-family", ""
        )
        css.append(
            f"font-family:{self.fonts.css_family(font.strip(chr(39)) or 'Liberation Serif')}"
        )
        bold = props.get("fo:font-weight") in ("bold", "600", "700", "800", "900")
        italic = props.get("fo:font-style") in ("italic", "oblique")
        css.append(f"font-weight:{'bold' if bold else 'normal'}")
        css.append(f"font-style:{'italic' if italic else 'normal'}")
        decorations = []
        if props.get("style:text-underline-style", "none") != "none":
            decorations.append("underline")
        if props.get("style:text-line-through-style", "none") != "none":
            decorations.append("line-through")
        css.append(f"text-decoration:{' '.join(decorations) or 'none'}")
        css.append(f"color:{props.get('fo:color') or '#000000'}")
        background = props.get("fo:background-color")
        if background and background != "transparent":
            css.append(f"background-color:{background}")
        if props.get("fo:font-variant") == "small-caps":
            css.append("font-variant:small-caps")
        inner = f'<span style="{";".join(css)}">{escaped}</span>'
        if vert:
            inner = f"<{vert}>{inner}</{vert}>"
        if link and re.match(r"(https?|mailto|ftp):", link, re.IGNORECASE):
            return f'<a href="{html.escape(link)}">{inner}</a>'
        return inner

    def note(self, note: ElementTree.Element) -> str:
        citation = note.find(_q("text:note-citation"))
        number = (
            citation.text if citation is not None and citation.text else str(len(self.notes) + 1)
        )
        body = note.find(_q("text:note-body"))
        content: list[str] = []
        if body is not None:
            self.blocks(body, content)
        self.notes.append((number, "".join(content)))
        return f'<sup><span style="font-size:7.5pt">{html.escape(number)}</span></sup>'

    # -- pictures --

    def frame(self, frame: ElementTree.Element) -> list[str]:
        found = []
        width = length(frame.get(_q("svg:width")))
        height = length(frame.get(_q("svg:height")))
        image = frame.find(_q("draw:image"))
        if image is not None:
            picture = self.picture(image.get(_q("xlink:href")), width, height)
            if picture:
                found.append(picture)
        box = frame.find(_q("draw:text-box"))
        if box is not None:
            inner: list[str] = []
            self.blocks(box, inner)
            text = re.sub(r"</?(p|h\d)[^>]*>", " ", "".join(inner))
            if text.strip():
                found.append(text)
        return found

    def picture(self, href: str | None, width: float | None, height: float | None) -> str | None:
        if not href or re.match(r"[a-z]+:", href):
            return None  # pictures linked from elsewhere are not inside the file
        href = href.lstrip("./")
        if href not in self.pictures:
            data = self.package.read(href)
            name = ""
            if data is not None:
                suffix = _picture_suffix(data)
                if suffix == ".other":
                    data = _to_png(data)
                    suffix = ".png"
                if data is not None:
                    name = f"img{len(self.pictures)}{suffix}"
                    self.archive.add(data, name)
            self.pictures[href] = name
        name = self.pictures[href]
        if not name:
            return None
        style = ""
        if width and height:
            style = f' style="width:{width:.1f}pt;height:{height:.1f}pt"'
        return f'<img src="{name}"{style}/>'

    # -- tables --

    def table(self, table: ElementTree.Element, out: list[str]) -> None:
        widths: list[float] = []
        rows: list[ElementTree.Element] = []

        def collect(parent: ElementTree.Element) -> None:
            for element in parent:
                if element.tag == _q("table:table-column"):
                    props = self.styles.resolved(
                        "table-column", element.get(_q("table:style-name"))
                    )
                    repeat = min(
                        int(element.get(_q("table:number-columns-repeated"), "1") or 1), 200
                    )
                    widths.extend([length(props.get("column-width")) or 0] * repeat)
                elif element.tag == _q("table:table-row"):
                    repeat = min(int(element.get(_q("table:number-rows-repeated"), "1") or 1), 50)
                    rows.extend([element] * repeat)
                elif element.tag in (
                    _q("table:table-header-rows"),
                    _q("table:table-rows"),
                    _q("table:table-column-group"),
                    _q("table:table-columns"),
                    _q("table:table-header-columns"),
                    _q("table:table-row-group"),
                ):
                    collect(element)

        collect(table)
        html_rows = []
        for row in rows:
            cells = []
            column = 0
            for cell in row:
                if cell.tag == _q("table:covered-table-cell"):
                    column += 1
                    continue
                if cell.tag != _q("table:table-cell"):
                    continue
                span = int(cell.get(_q("table:number-columns-spanned"), "1") or 1)
                rows_spanned = int(cell.get(_q("table:number-rows-spanned"), "1") or 1)
                props = self.styles.resolved("table-cell", cell.get(_q("table:style-name")))
                css = ["vertical-align:top", "padding:1pt 4pt"]
                width = sum(widths[column : column + span]) if widths else 0
                if width:
                    css.append(f"width:{max(width - 8, 5):.1f}pt")
                for side in ("top", "bottom", "left", "right"):
                    border = props.get(f"cell:fo:border-{side}") or props.get("cell:fo:border")
                    if border and border != "none":
                        css.append(f"border-{side}:{_border(border)}")
                background = props.get("cell:fo:background-color")
                if background and background != "transparent":
                    css.append(f"background-color:{background}")
                valign = props.get("cell:style:vertical-align")
                if valign in ("middle", "bottom"):
                    css[0] = f"vertical-align:{valign}"
                inner: list[str] = []
                self.blocks(cell, inner)
                spans = (f' colspan="{span}"' if span > 1 else "") + (
                    f' rowspan="{rows_spanned}"' if rows_spanned > 1 else ""
                )
                cells.append(f'<td{spans} style="{";".join(css)}">{"".join(inner)}</td>')
                column += span
            html_rows.append(f"<tr>{''.join(cells)}</tr>")
        total = sum(widths)
        width_css = f";width:{total:.1f}pt" if total else ""
        out.append(
            f'<table style="border-collapse:collapse;margin:0 0 6pt 0{width_css}">'
            f"{''.join(html_rows)}</table>"
        )


def _border(value: str) -> str:
    """«0.5pt solid #000000» as it comes, made safe for CSS."""
    parts = value.split()
    width = next((length(p) for p in parts if length(p)), 0.5) or 0.5
    color = next((p for p in parts if p.startswith("#")), "#000000")
    style = next((p for p in parts if p in ("solid", "dotted", "dashed", "double")), "solid")
    return f"{max(width, 0.5):.2f}pt {style} {color}"


def _odf_number(value: int, fmt: str) -> str:
    return {
        "1": str(value),
        "a": _format_number(value, "lowerLetter"),
        "A": _format_number(value, "upperLetter"),
        "i": _format_number(value, "lowerRoman"),
        "I": _format_number(value, "upperRoman"),
    }.get(fmt, str(value))


def _page(styles: _Styles, master_name: str | None) -> Section:
    section = Section()
    master = styles.master_pages.get(master_name or "Standard")
    if master is None:
        master = next(iter(styles.master_pages.values()), None)
    if master is None:
        return section
    layout = styles.page_layouts.get(master.get(_q("style:page-layout-name"), ""), {})
    width = length(layout.get("fo:page-width"))
    height = length(layout.get("fo:page-height"))
    if width and height and 72 < width < 14400 and 72 < height < 14400:
        section.width, section.height = width, height
    margins = tuple(
        length(layout.get(f"fo:margin-{side}")) or 56.7
        for side in ("top", "right", "bottom", "left")
    )
    if (
        margins[1] + margins[3] < section.width - 72
        and margins[0] + margins[2] < section.height - 72
    ):
        section.margins = margins  # type: ignore[assignment]
    section.header_distance = max(section.margins[0] - 24, 12)
    section.footer_distance = max(section.margins[2] - 24, 12)
    if master.find(_q("style:header")) is not None:
        section.headers["default"] = f"{master.get(_q('style:name'))}|header"
    if master.find(_q("style:footer")) is not None:
        section.footers["default"] = f"{master.get(_q('style:name'))}|footer"
    return section


def is_odt(path: str | Path) -> bool:
    import zipfile

    try:
        with zipfile.ZipFile(path) as package:
            return package.read("mimetype")[:60].strip() in (
                b"application/vnd.oasis.opendocument.text",
                b"application/vnd.oasis.opendocument.text-template",
            )
    except (zipfile.BadZipFile, OSError, KeyError, ValueError):
        return False


def convert(source: str | Path, target: str | Path, fonts: Fonts | None = None) -> int:
    """Write the OpenDocument text ``source`` as the PDF ``target``. Returns its pages.

    Raises ``WordImportError`` if it cannot be read.
    """
    package = _Package(Path(source))
    try:
        fonts = fonts if fonts is not None else Fonts()
        content = package.xml("content.xml")
        if content is None:
            raise WordImportError("no content.xml")
        body = content.find(f"{_q('office:body')}/{_q('office:text')}")
        if body is None:
            raise WordImportError("not a text document")
        styles = _Styles()
        styles.read(package.xml("styles.xml"))
        styles.read(content)
        archive = pymupdf.Archive()
        writer = _Writer(package, styles, fonts, archive)
        first = next((e for e in body if e.tag in (_q("text:p"), _q("text:h"))), None)
        master = None
        if first is not None:
            master = styles.resolved("paragraph", first.get(_q("text:style-name"))).get("master")
        section = _page(styles, master)
        writer.blocks(body, section.html)
        if writer.notes:
            section.html.append('<hr style="width:30%;text-align:left"/>')
            for number, note in writer.notes:
                note = re.sub(r"font-size:[0-9.]+pt", "font-size:9pt", note)
                section.html.append(
                    f'<div style="font-size:9pt"><sup>{html.escape(number)}</sup> {note}</div>'
                )

        cache: dict[str, str] = {}

        def header(key: str | None) -> str:
            if not key:
                return ""
            if key not in cache:
                name, _, which = key.partition("|")
                part = styles.master_pages.get(name)
                element = part.find(_q(f"style:{which}")) if part is not None else None
                found: list[str] = []
                if element is not None:
                    writer.blocks(element, found)
                cache[key] = "".join(found)
            return cache[key]

        face_css, face_files = fonts.css()
        for name, path in face_files:
            with contextlib.suppress(OSError):
                archive.add(_without_ligatures(path.read_bytes()), name)
        return write_pages([section], header, archive, BASE_CSS + face_css, Path(target))
    finally:
        package.close()


__all__ = ["DEFAULT_PAGE", "convert", "is_odt", "length"]
