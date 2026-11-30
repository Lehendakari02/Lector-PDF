"""PowerPoint presentations («.pptx») as PDF, without PowerPoint.

Each slide is a page of the slide's size. What is on it is drawn where the
file says: the background, the boxes with their fill and line, the texts
(with their letters, bullets and numbers, alignment and the box's top,
middle or bottom), the pictures and the tables. A box that says nothing of
where it is or how its text looks takes it from the slide's layout and the
master, as PowerPoint does («placeholders»), and the theme's colours and
fonts are used. Each slide's title is an entry of the index.

Left out: animations, charts and SmartArt (drawn from their last picture if
the file keeps one), shapes other than boxes and ovals (drawn as boxes),
shadows and gradients (the first colour), and the speaker notes.
"""

from __future__ import annotations

import colorsys
import contextlib
import html
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

import pymupdf

from app.core.word_import import (
    EMU,
    Fonts,
    WordImportError,
    _bullet,
    _format_number,
    _picture_suffix,
    _plain_spaces,
    _to_png,
    _without_ligatures,
)

MAX_PART = 200 * 1024 * 1024
MAX_SLIDES = 2000

_NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}
_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_A = f"{{{_NS['a']}}}"
_P = f"{{{_NS['p']}}}"
_R = f"{{{_NS['r']}}}"

# What scheme colour names stand for (the usual colour map of a master).
_COLOR_MAP = {"tx1": "dk1", "bg1": "lt1", "tx2": "dk2", "bg2": "lt2"}
_DEFAULT_THEME = {
    "dk1": "000000",
    "lt1": "FFFFFF",
    "dk2": "44546A",
    "lt2": "E7E6E6",
    "accent1": "4472C4",
    "accent2": "ED7D31",
    "accent3": "A5A5A5",
    "accent4": "FFC000",
    "accent5": "5B9BD5",
    "accent6": "70AD47",
    "hlink": "0563C1",
    "folHlink": "954F72",
}
_AUTONUM = {
    "arabicPeriod": ("decimal", "{}."),
    "arabicParenR": ("decimal", "{})"),
    "arabicPlain": ("decimal", "{}"),
    "alphaLcPeriod": ("lowerLetter", "{}."),
    "alphaLcParenR": ("lowerLetter", "{})"),
    "alphaUcPeriod": ("upperLetter", "{}."),
    "alphaUcParenR": ("upperLetter", "{})"),
    "romanLcPeriod": ("lowerRoman", "{}."),
    "romanUcPeriod": ("upperRoman", "{}."),
}


class _Package:
    def __init__(self, source: Path) -> None:
        try:
            self.zip = zipfile.ZipFile(source)
        except (zipfile.BadZipFile, OSError) as error:
            raise WordImportError(str(error)) from error
        self.names = set(self.zip.namelist())

    def read(self, name: str) -> bytes | None:
        if name not in self.names:
            return None
        info = self.zip.getinfo(name)
        if info.file_size > MAX_PART:
            raise WordImportError(f"{name} too big")
        return self.zip.read(name)

    def xml(self, name: str) -> ElementTree.Element | None:
        data = self.read(name)
        if data is None:
            return None
        try:
            return ElementTree.fromstring(data)
        except ElementTree.ParseError:
            return None

    def rels(self, part: str) -> dict[str, str]:
        folder, name = posixpath.split(part)
        root = self.xml(posixpath.join(folder, "_rels", f"{name}.rels"))
        found = {}
        if root is None:
            return found
        for rel in root.iter(f"{{{_REL_NS}}}Relationship"):
            if rel.get("TargetMode") == "External":
                found[rel.get("Id", "")] = rel.get("Target", "")
                continue
            target = rel.get("Target", "")
            path = (
                target.lstrip("/")
                if target.startswith("/")
                else posixpath.normpath(posixpath.join(folder, target))
            )
            found[rel.get("Id", "")] = path
        return found


@dataclass
class _Part:
    """A slide, its layout or its master: the tree and its relations."""

    name: str
    root: ElementTree.Element
    rels: dict[str, str]


@dataclass
class _Theme:
    colors: dict[str, str] = field(default_factory=lambda: dict(_DEFAULT_THEME))
    major: str = "Calibri Light"
    minor: str = "Calibri"


def _emu(value: str | None, default: float = 0.0) -> float:
    try:
        return int(value) * EMU if value is not None else default
    except ValueError:
        return default


def _apply_modifiers(color: str, element: ElementTree.Element) -> str:
    r, g, b = (int(color[i : i + 2], 16) / 255 for i in (0, 2, 4))
    h, lum, s = colorsys.rgb_to_hls(r, g, b)
    for child in element:
        tag = child.tag.replace(_A, "")
        try:
            value = int(child.get("val", "0")) / 100000
        except ValueError:
            continue
        if tag == "lumMod":
            lum *= value
        elif tag == "lumOff":
            lum += value
        elif tag == "tint":
            lum = lum * value + (1 - value)
        elif tag == "shade":
            lum *= value
        elif tag == "satMod":
            s *= value
    r, g, b = colorsys.hls_to_rgb(h, min(max(lum, 0), 1), min(max(s, 0), 1))
    return f"{round(r * 255):02X}{round(g * 255):02X}{round(b * 255):02X}"


class _Reader:
    def __init__(self, package: _Package, fonts: Fonts) -> None:
        self.package = package
        self.fonts = fonts
        root = package.xml("ppt/presentation.xml")
        if root is None:
            raise WordImportError("not a PowerPoint presentation")
        size = root.find(f"{_P}sldSz")
        self.width = _emu(size.get("cx") if size is not None else None, 720)
        self.height = _emu(size.get("cy") if size is not None else None, 405)
        if not (36 < self.width < 14400 and 36 < self.height < 14400):
            self.width, self.height = 720, 405
        rels = package.rels("ppt/presentation.xml")
        self.slides: list[str] = []
        for slide in root.iterfind(f"{_P}sldIdLst/{_P}sldId"):
            target = rels.get(slide.get(f"{_R}id", ""))
            if target:
                self.slides.append(target)
        self.pictures: dict[str, bytes] = {}
        self._parts: dict[str, _Part | None] = {}
        self._themes: dict[str, _Theme] = {}

    # -- parts --

    def part(self, name: str | None) -> _Part | None:
        if not name:
            return None
        if name not in self._parts:
            root = self.package.xml(name)
            self._parts[name] = None if root is None else _Part(name, root, self.package.rels(name))
        return self._parts[name]

    def related(self, part: _Part, kind: str) -> _Part | None:
        for target in part.rels.values():
            if f"/{kind}" in f"/{target}" and target.endswith(".xml"):
                if kind == "slideLayouts/" and "slideLayouts/" in target:
                    return self.part(target)
                if kind == "slideMasters/" and "slideMasters/" in target:
                    return self.part(target)
                if kind == "theme/" and "theme/" in target:
                    return self.part(target)
        return None

    def theme(self, master: _Part | None) -> _Theme:
        if master is None:
            return _Theme()
        if master.name not in self._themes:
            theme = _Theme()
            part = self.related(master, "theme/")
            if part is not None:
                scheme = part.root.find(f".//{_A}clrScheme")
                if scheme is not None:
                    for item in scheme:
                        name = item.tag.replace(_A, "")
                        value = item.find(f"{_A}srgbClr")
                        system = item.find(f"{_A}sysClr")
                        if value is not None:
                            theme.colors[name] = value.get("val", "000000").upper()
                        elif system is not None:
                            theme.colors[name] = system.get("lastClr", "000000").upper()
                major = part.root.find(f".//{_A}majorFont/{_A}latin")
                minor = part.root.find(f".//{_A}minorFont/{_A}latin")
                if major is not None and major.get("typeface"):
                    theme.major = major.get("typeface")
                if minor is not None and minor.get("typeface"):
                    theme.minor = minor.get("typeface")
            self._themes[master.name] = theme
        return self._themes[master.name]

    def color(self, element: ElementTree.Element | None, theme: _Theme) -> str | None:
        """The colour of a fill (solidFill and the like) as «RRGGBB»."""
        if element is None:
            return None
        for child in element:
            tag = child.tag.replace(_A, "")
            base = None
            if tag == "srgbClr":
                base = child.get("val", "000000").upper()
            elif tag == "schemeClr":
                name = child.get("val", "tx1")
                base = theme.colors.get(_COLOR_MAP.get(name, name))
            elif tag == "sysClr":
                base = child.get("lastClr", "000000").upper()
            elif tag == "prstClr":
                base = {"black": "000000", "white": "FFFFFF", "red": "FF0000"}.get(
                    child.get("val", ""), "000000"
                )
            elif tag == "scrgbClr":
                with contextlib.suppress(ValueError):
                    parts = [int(child.get(k, "0")) / 100000 for k in ("r", "g", "b")]
                    base = "".join(f"{round(min(max(v, 0), 1) * 255):02X}" for v in parts)
            if base and re.fullmatch(r"[0-9A-F]{6}", base):
                return _apply_modifiers(base, child)
        return None

    def fill(self, props: ElementTree.Element | None, theme: _Theme) -> str | None:
        if props is None:
            return None
        solid = props.find(f"{_A}solidFill")
        if solid is not None:
            return self.color(solid, theme)
        gradient = props.find(f"{_A}gradFill/{_A}gsLst/{_A}gs")
        if gradient is not None:
            return self.color(gradient, theme)
        return None

    def picture(self, part: _Part, rel: str | None) -> str | None:
        target = part.rels.get(rel or "")
        if not target:
            return None
        if target not in self.pictures:
            data = self.package.read(target)
            if data is None:
                return None
            if _picture_suffix(data) == ".other":
                data = _to_png(data)
                if data is None:
                    return None
            self.pictures[target] = data
        return target

    # -- placeholders --

    @staticmethod
    def _placeholder(shape: ElementTree.Element) -> tuple[str, str] | None:
        ph = shape.find(f"./*/{_P}nvPr/{_P}ph")
        if ph is None:
            return None
        return ph.get("type", "body"), ph.get("idx", "")

    def _matching(self, part: _Part | None, kind: str, index: str, by_type: bool):
        if part is None:
            return None
        kinds = {kind}
        if kind in ("title", "ctrTitle"):
            kinds = {"title", "ctrTitle"}
        elif kind in ("body", "obj", "subTitle"):
            kinds = {kind, "body", "obj"} if by_type else {kind}
        tree = part.root.find(f"{_P}cSld/{_P}spTree")
        if tree is None:
            return None
        candidates = []
        for shape in tree.iter(f"{_P}sp"):
            found = self._placeholder(shape)
            if found is None:
                continue
            if index and found[1] == index and not by_type:
                return shape
            if found[0] in kinds:
                candidates.append(shape)
        if by_type or not index:
            return candidates[0] if candidates else None
        return candidates[0] if candidates and kind not in ("body", "obj") else None

    def inherited(self, shape, layout, master) -> list[ElementTree.Element]:
        """The placeholders of the layout and the master a shape takes from,
        the nearest first."""
        found = self._placeholder(shape)
        if found is None:
            return []
        kind, index = found
        chain = []
        in_layout = self._matching(layout, kind, index, False)
        if in_layout is None:
            in_layout = self._matching(layout, kind, index, True)
        if in_layout is not None:
            chain.append(in_layout)
            kind = (self._placeholder(in_layout) or (kind, ""))[0]
        in_master = self._matching(master, kind, "", True)
        if in_master is not None:
            chain.append(in_master)
        return chain


@dataclass
class _Box:
    """Something to draw on a page."""

    rect: pymupdf.Rect
    fill: str | None = None
    line: str | None = None
    line_width: float = 0.0
    oval: bool = False
    rounded: bool = False
    picture: str | None = None
    html: str = ""
    anchor: str = "t"
    insets: tuple[float, float, float, float] = (7.2, 3.6, 7.2, 3.6)  # left top right bottom
    rotation: float = 0.0


@dataclass
class _Slide:
    boxes: list[_Box] = field(default_factory=list)
    background: str | None = None
    background_picture: str | None = None
    title: str = ""


class _Writer:
    def __init__(self, reader: _Reader) -> None:
        self.reader = reader
        self.fonts = reader.fonts

    def slide(self, name: str) -> _Slide | None:
        reader = self.reader
        part = reader.part(name)
        if part is None:
            return None
        if part.root.get("show") == "0":
            return None  # a hidden slide
        layout = reader.related(part, "slideLayouts/")
        master = reader.related(layout, "slideMasters/") if layout is not None else None
        theme = reader.theme(master)
        slide = _Slide()
        for source in (part, layout, master):
            if source is None:
                continue
            background = source.root.find(f"{_P}cSld/{_P}bg")
            if background is None:
                continue
            props = background.find(f"{_P}bgPr")
            if props is not None:
                slide.background = reader.fill(props, theme)
                blip = props.find(f"{_A}blipFill/{_A}blip")
                if blip is not None:
                    slide.background_picture = reader.picture(source, blip.get(f"{_R}embed"))
            reference = background.find(f"{_P}bgRef")
            if reference is not None and slide.background is None:
                slide.background = reader.color(reference, theme)
            break
        # What the master and the layout draw themselves (logos, lines…) goes first.
        hide_master = part.root.get("showMasterSp") == "0" or (
            layout is not None and layout.root.get("showMasterSp") == "0"
        )
        decorations = (layout,) if hide_master else (master, layout)
        if part.root.get("showMasterSp") == "0":
            decorations = ()
        for source in decorations:
            if source is None:
                continue
            tree = source.root.find(f"{_P}cSld/{_P}spTree")
            if tree is not None:
                self.shapes(tree, source, None, None, theme, slide, decoration=True)
        tree = part.root.find(f"{_P}cSld/{_P}spTree")
        if tree is not None:
            self.shapes(tree, part, layout, master, theme, slide, decoration=False)
        return slide

    def shapes(self, tree, part, layout, master, theme, slide, decoration, transform=None):
        for shape in tree:
            tag = shape.tag.replace(_P, "")
            if tag == "AlternateContent" or shape.tag.endswith("AlternateContent"):
                fallback = shape.find(
                    "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
                )
                if fallback is not None:
                    self.shapes(fallback, part, layout, master, theme, slide, decoration, transform)
                continue
            if decoration and self.reader._placeholder(shape) is not None:
                continue  # an empty place for the slide's own text
            if tag == "sp" or tag == "cxnSp":
                self.shape(shape, part, layout, master, theme, slide, transform)
            elif tag == "pic":
                self.picture_shape(shape, part, slide, transform)
            elif tag == "grpSp":
                self.group(shape, part, layout, master, theme, slide, decoration, transform)
            elif tag == "graphicFrame":
                self.frame(shape, part, theme, slide, transform)

    def _rect(self, xfrm, transform) -> pymupdf.Rect | None:
        if xfrm is None:
            return None
        offset = xfrm.find(f"{_A}off")
        extent = xfrm.find(f"{_A}ext")
        if offset is None or extent is None:
            return None
        x, y = _emu(offset.get("x")), _emu(offset.get("y"))
        w, h = _emu(extent.get("cx")), _emu(extent.get("cy"))
        if transform is not None:
            x, y, w, h = transform(x, y, w, h)
        return pymupdf.Rect(x, y, x + w, y + h)

    def group(self, shape, part, layout, master, theme, slide, decoration, transform):
        xfrm = shape.find(f"{_P}grpSpPr/{_A}xfrm")
        rect = self._rect(xfrm, transform)
        child_offset = xfrm.find(f"{_A}chOff") if xfrm is not None else None
        child_extent = xfrm.find(f"{_A}chExt") if xfrm is not None else None
        inner = transform
        if rect is not None and child_offset is not None and child_extent is not None:
            cx, cy = _emu(child_offset.get("x")), _emu(child_offset.get("y"))
            cw, ch = _emu(child_extent.get("cx")), _emu(child_extent.get("cy"))
            sx = rect.width / cw if cw else 1
            sy = rect.height / ch if ch else 1

            def inner(x, y, w, h, rect=rect, cx=cx, cy=cy, sx=sx, sy=sy):
                return rect.x0 + (x - cx) * sx, rect.y0 + (y - cy) * sy, w * sx, h * sy

        self.shapes(shape, part, layout, master, theme, slide, decoration, inner)

    def shape(self, shape, part, layout, master, theme, slide, transform):
        reader = self.reader
        chain = reader.inherited(shape, layout, master)
        props = shape.find(f"{_P}spPr")
        rect = self._rect(props.find(f"{_A}xfrm") if props is not None else None, transform)
        for other in chain:
            if rect is not None:
                break
            rect = self._rect(other.find(f"{_P}spPr/{_A}xfrm"), transform)
        if rect is None or rect.is_empty and rect.width <= 0 and rect.height <= 0:
            return
        box = _Box(rect)
        if props is not None:
            box.fill = None if props.find(f"{_A}noFill") is not None else reader.fill(props, theme)
            line = props.find(f"{_A}ln")
            if line is not None and line.find(f"{_A}noFill") is None:
                box.line = reader.fill(line, theme)
                box.line_width = max(_emu(line.get("w"), 0.75), 0.5) if box.line else 0
            geometry = props.find(f"{_A}prstGeom")
            if geometry is not None:
                box.oval = geometry.get("prst") == "ellipse"
                box.rounded = geometry.get("prst") == "roundRect"
            xfrm = props.find(f"{_A}xfrm")
            if xfrm is not None:
                with contextlib.suppress(ValueError):
                    box.rotation = int(xfrm.get("rot", "0")) / 60000
        style = shape.find(f"{_P}style")
        if style is not None and props is not None:
            if box.fill is None and props.find(f"{_A}noFill") is None:
                reference = style.find(f"{_A}fillRef")
                if reference is not None and reference.get("idx", "0") != "0":
                    box.fill = reader.color(reference, theme)
            line = props.find(f"{_A}ln")
            if box.line is None and (line is None or line.find(f"{_A}noFill") is None):
                reference = style.find(f"{_A}lnRef")
                if reference is not None and reference.get("idx", "0") != "0":
                    box.line = reader.color(reference, theme)
                    box.line_width = 0.75
        body = shape.find(f"{_P}txBody")
        if body is not None:
            box.html, title = self.text(body, shape, chain, master, theme, style)
            body_props = [body.find(f"{_A}bodyPr")] + [
                other.find(f"{_P}txBody/{_A}bodyPr") for other in chain
            ]
            for item in body_props:
                if item is None:
                    continue
                if item.get("anchor") and box.anchor == "t":
                    box.anchor = item.get("anchor")
                    break
            own = body_props[0]
            if own is not None:
                box.insets = (
                    _emu(own.get("lIns"), 7.2),
                    _emu(own.get("tIns"), 3.6),
                    _emu(own.get("rIns"), 7.2),
                    _emu(own.get("bIns"), 3.6),
                )
            if title and not slide.title:
                slide.title = title
        slide.boxes.append(box)

    def picture_shape(self, shape, part, slide, transform):
        rect = self._rect(shape.find(f"{_P}spPr/{_A}xfrm"), transform)
        blip = shape.find(f"{_P}blipFill/{_A}blip")
        if rect is None or blip is None:
            return
        name = self.reader.picture(part, blip.get(f"{_R}embed"))
        if name:
            slide.boxes.append(_Box(rect, picture=name))

    def frame(self, shape, part, theme, slide, transform):
        rect = self._rect(shape.find(f"{_P}xfrm"), transform)
        if rect is None:
            return
        table = shape.find(f".//{_A}tbl")
        if table is not None:
            widths = [_emu(col.get("w")) for col in table.iterfind(f"{_A}tblGrid/{_A}gridCol")]
            rows = []
            for row in table.iterfind(f"{_A}tr"):
                cells = []
                column = 0
                for cell in row.iterfind(f"{_A}tc"):
                    if cell.get("hMerge") == "1" or cell.get("vMerge") == "1":
                        column += 1
                        continue
                    span = int(cell.get("gridSpan", "1") or 1)
                    rowspan = int(cell.get("rowSpan", "1") or 1)
                    width = sum(widths[column : column + span])
                    column += span
                    props = cell.find(f"{_A}tcPr")
                    fill = self.reader.fill(props, theme)
                    body = cell.find(f"{_A}txBody")
                    inner = (
                        self.text(body, None, [], None, theme, None, base_size=18)[0]
                        if (body is not None)
                        else ""
                    )
                    style = f"width:{width:.1f}pt;padding:3.6pt 7.2pt;border:0.5pt solid #FFFFFF;"
                    if fill:
                        style += f"background-color:#{fill};"
                    attributes = f' colspan="{span}"' if span > 1 else ""
                    attributes += f' rowspan="{rowspan}"' if rowspan > 1 else ""
                    cells.append(f'<td{attributes} style="{style}">{inner}</td>')
                rows.append(f"<tr>{''.join(cells)}</tr>")
            html_table = f'<table style="border-collapse:collapse">{"".join(rows)}</table>'
            slide.boxes.append(_Box(rect, html=html_table, insets=(0, 0, 0, 0)))
            return
        # A chart, a diagram…: the picture kept for programs that cannot draw it.
        blip = shape.find(f".//{_A}blip")
        if blip is not None:
            name = self.reader.picture(part, blip.get(f"{_R}embed"))
            if name:
                slide.boxes.append(_Box(rect, picture=name))

    # -- text --

    def _level_props(self, kind: str, chain, master, level: int, shape_lists) -> list:
        """The paragraph properties that apply at ``level``, the most general first."""
        found = []
        if master is not None:
            styles = master.root.find(f"{_P}txStyles")
            if styles is not None:
                which = {"title": "titleStyle", "ctrTitle": "titleStyle"}.get(
                    kind, "bodyStyle" if kind in ("body", "obj", "subTitle") else "otherStyle"
                )
                item = styles.find(f"{_P}{which}/{_A}lvl{level + 1}pPr")
                if item is not None:
                    found.append(item)
        for other in reversed(chain):
            item = other.find(f"{_P}txBody/{_A}lstStyle/{_A}lvl{level + 1}pPr")
            if item is not None:
                found.append(item)
        if shape_lists is not None:
            item = shape_lists.find(f"{_A}lvl{level + 1}pPr")
            if item is not None:
                found.append(item)
        return found

    def text(self, body, shape, chain, master, theme, style, base_size: float = 18.0):
        reader = self.reader
        found = reader._placeholder(shape) if shape is not None else None
        kind = found[0] if found else ("other" if shape is not None else "table")
        if master is None and chain:
            master = None
        default_color = None
        if style is not None:
            default_color = reader.color(style.find(f"{_A}fontRef"), theme)
        lists = body.find(f"{_A}lstStyle")
        paragraphs = []
        counters: dict[int, int] = {}
        title_text = []
        for paragraph in body.iterfind(f"{_A}p"):
            props = paragraph.find(f"{_A}pPr")
            level = 0
            if props is not None:
                with contextlib.suppress(ValueError):
                    level = min(int(props.get("lvl", "0")), 8)
            layers = self._level_props(kind, chain, master if found else None, level, lists)
            if props is not None:
                layers.append(props)
            merged: dict[str, str] = {}
            run_defaults: dict = {}
            bullet: str | None = None
            autonum: tuple[str, str, int] | None = None
            bullet_font = ""
            for layer in layers:
                merged.update(layer.attrib)
                default = layer.find(f"{_A}defRPr")
                if default is not None:
                    run_defaults = self._run_props(default, theme, run_defaults)
                if layer.find(f"{_A}buNone") is not None:
                    bullet, autonum = None, None
                char = layer.find(f"{_A}buChar")
                if char is not None:
                    bullet, autonum = char.get("char", "•"), None
                number = layer.find(f"{_A}buAutoNum")
                if number is not None:
                    with contextlib.suppress(ValueError):
                        autonum = (
                            *_AUTONUM.get(number.get("type", ""), ("decimal", "{}.")),
                            int(number.get("startAt", "1")),
                        )
                    bullet = None
                font = layer.find(f"{_A}buFont")
                if font is not None:
                    bullet_font = font.get("typeface", "")
            runs = []
            plain = []
            for run in paragraph:
                tag = run.tag.replace(_A, "")
                if tag in ("r", "fld"):
                    props_run = self._run_props(run.find(f"{_A}rPr"), theme, run_defaults)
                    text = run.findtext(f"{_A}t") or ""
                    if tag == "fld" and run.get("type") == "slidenum":
                        text = "{SLIDE}"
                    plain.append(text)
                    runs.append(self._span(text, props_run, theme, default_color, base_size))
                elif tag == "br":
                    runs.append("<br/>")
                    plain.append(" ")
            if kind in ("title", "ctrTitle"):
                title_text.append("".join(plain))
            text_present = "".join(plain).strip()
            label = ""
            if text_present and autonum is not None:
                counters[level] = counters.get(level, autonum[2] - 1) + 1
                for deeper in [k for k in counters if k > level]:
                    del counters[deeper]
                label = autonum[1].format(_format_number(counters[level], autonum[0]))
            elif text_present and bullet is not None:
                label = (
                    _bullet(bullet)
                    if bullet_font.lower() in ("symbol", "wingdings")
                    else (bullet if bullet not in ("", "") else "•")
                )
                if not label.strip() or ord(label[0]) >= 0xE000 and ord(label[0]) < 0xF900:
                    label = "•"
            if label:
                props_run = run_defaults
                runs.insert(
                    0,
                    self._span(label, props_run, theme, default_color, base_size) + "  ",
                )
            if not runs:
                end = paragraph.find(f"{_A}endParaRPr")
                props_run = self._run_props(end, theme, run_defaults)
                runs.append(self._span(" ", props_run, theme, default_color, base_size))
            align = {"ctr": "center", "r": "right", "just": "justify", "dist": "justify"}.get(
                merged.get("algn", "l"), "left"
            )
            left = _emu(merged.get("marL"), 0)
            indent = _emu(merged.get("indent"), 0)
            css = [f"text-align:{align}", f"margin:0 0 0 {max(left, 0):.1f}pt"]
            if indent:
                css.append(f"text-indent:{indent:.1f}pt")
            spacing = paragraph.find(f"{_A}pPr/{_A}spcBef/{_A}spcPts")
            if spacing is not None:
                with contextlib.suppress(ValueError):
                    css.append(f"margin-top:{int(spacing.get('val', '0')) / 100:.1f}pt")
            paragraphs.append(f'<p style="{";".join(css)};line-height:1.1">{"".join(runs)}</p>')
        return "".join(paragraphs), " ".join(t for t in title_text if t).strip()

    def _run_props(self, element, theme: _Theme, base: dict) -> dict:
        props = dict(base)
        if element is None:
            return props
        for key in ("b", "i"):
            if element.get(key) is not None:
                props[key] = element.get(key) in ("1", "true")
        if element.get("u") is not None:
            props["u"] = element.get("u") != "none"
        if element.get("strike") is not None:
            props["strike"] = element.get("strike") != "noStrike"
        if element.get("sz"):
            with contextlib.suppress(ValueError):
                props["size"] = int(element.get("sz")) / 100
        if element.get("baseline"):
            with contextlib.suppress(ValueError):
                props["baseline"] = int(element.get("baseline"))
        if element.get("cap") is not None:
            props["caps"] = element.get("cap") == "all"
        color = self.reader.color(element.find(f"{_A}solidFill"), theme)
        if color:
            props["color"] = color
        latin = element.find(f"{_A}latin")
        if latin is not None and latin.get("typeface"):
            face = latin.get("typeface")
            face = {"+mj-lt": theme.major, "+mn-lt": theme.minor}.get(face, face)
            props["font"] = face
        link = element.find(f"{_A}hlinkClick")
        if link is not None:
            props["link"] = link.get(f"{_R}id")
        return props

    def _span(self, text: str, props: dict, theme: _Theme, default_color, base_size) -> str:
        size = props.get("size", base_size)
        css = [f"font-size:{size:.1f}pt"]
        font = props.get("font") or theme.minor
        css.append(f"font-family:{self.fonts.css_family(font)}")
        css.append(f"font-weight:{'bold' if props.get('b') else 'normal'}")
        css.append(f"font-style:{'italic' if props.get('i') else 'normal'}")
        lines = [n for n, k in (("underline", "u"), ("line-through", "strike")) if props.get(k)]
        if lines:
            css.append(f"text-decoration:{' '.join(lines)}")
        color = props.get("color") or default_color or theme.colors.get("dk1", "000000")
        css.append(f"color:#{color}")
        if props.get("caps"):
            css.append("text-transform:uppercase")
        body = html.escape(text).replace("\t", "     ")
        piece = f'<span style="{";".join(css)}">{body}</span>'
        if props.get("baseline", 0) > 0:
            piece = f"<sup>{piece}</sup>"
        elif props.get("baseline", 0) < 0:
            piece = f"<sub>{piece}</sub>"
        return piece


_CSS = "body {margin:0; padding:0;} p {margin:0; padding:0;} table {border-spacing:0;}"


def draw_slides(
    slides: list[_Slide],
    width: float,
    height: float,
    pictures: dict[str, bytes],
    fonts: Fonts,
    target: Path,
) -> int:
    """Draw the slides as pages of ``width`` × ``height`` and save the PDF."""
    archive = pymupdf.Archive()
    face_css, face_files = fonts.css()
    for name, path in face_files:
        with contextlib.suppress(OSError):
            archive.add(_without_ligatures(path.read_bytes()), name)
    css = _CSS + face_css
    toc = []
    with pymupdf.open() as doc:
        for number, slide in enumerate(slides, 1):
            page = doc.new_page(width=width, height=height)
            if slide.background:
                page.draw_rect(page.rect, color=None, fill=_rgb(slide.background), width=0)
            if slide.background_picture and slide.background_picture in pictures:
                with contextlib.suppress(Exception):
                    page.insert_image(page.rect, stream=pictures[slide.background_picture])
            for box in slide.boxes:
                _draw(page, box, pictures, css, archive, number)
            if slide.title:
                toc.append([1, slide.title[:200], number])
        if doc.page_count == 0:
            doc.new_page(width=width, height=height)
        with contextlib.suppress(Exception):
            doc.set_toc(toc)
        with contextlib.suppress(Exception):
            doc.subset_fonts()
        _plain_spaces(doc)
        doc.save(target, garbage=3, deflate=True)
        return doc.page_count


def _rgb(color: str) -> tuple[float, float, float]:
    return tuple(int(color[i : i + 2], 16) / 255 for i in (0, 2, 4))


def _draw(page, box: _Box, pictures, css, archive, number: int) -> None:
    rect = box.rect
    if box.picture:
        data = pictures.get(box.picture)
        if data:
            with contextlib.suppress(Exception):
                page.insert_image(rect, stream=data, keep_proportion=False)
        return
    if box.fill or box.line:
        fill = _rgb(box.fill) if box.fill else None
        line = _rgb(box.line) if box.line else None
        width = box.line_width if line else 0
        with contextlib.suppress(Exception):
            if box.oval:
                page.draw_oval(rect, color=line, fill=fill, width=width)
            else:
                radius = 0.15 if box.rounded else None
                page.draw_rect(rect, color=line, fill=fill, width=width, radius=radius)
    if not box.html:
        return
    left, top, right, bottom = box.insets
    inner = pymupdf.Rect(rect.x0 + left, rect.y0 + top, rect.x1 - right, rect.y1 - bottom)
    if inner.width < 4:
        return
    if inner.height < 4:
        inner.y1 = inner.y0 + 4
    text = box.html.replace("{SLIDE}", str(number))
    if box.anchor in ("ctr", "b"):
        with contextlib.suppress(Exception):
            story = pymupdf.Story(text, user_css=css, archive=archive)
            more, filled = story.place(pymupdf.Rect(0, 0, inner.width, 100000))
            used = filled.y1 - filled.y0
            spare = inner.height - used
            if spare > 0:
                shift = spare / 2 if box.anchor == "ctr" else spare
                inner = pymupdf.Rect(inner.x0, inner.y0 + shift, inner.x1, inner.y1)
    # Text that does not fit is made smaller, as PowerPoint does with «shrink».
    with contextlib.suppress(Exception):
        page.insert_htmlbox(inner, text, css=css, archive=archive, rotate=0)


def is_pptx(path: str | Path) -> bool:
    try:
        with zipfile.ZipFile(path) as package:
            return any(name.startswith("ppt/") for name in package.namelist())
    except (zipfile.BadZipFile, OSError):
        return False


def convert(source: str | Path, target: str | Path, fonts: Fonts | None = None) -> int:
    """Write the presentation ``source`` as the PDF ``target``. Returns its pages."""
    fonts = fonts if fonts is not None else Fonts()
    package = _Package(Path(source))
    reader = _Reader(package, fonts)
    if not reader.slides:
        raise WordImportError("no slides")
    writer = _Writer(reader)
    slides = []
    for name in reader.slides[:MAX_SLIDES]:
        slide = writer.slide(name)
        if slide is not None:
            slides.append(slide)
    return draw_slides(slides, reader.width, reader.height, reader.pictures, fonts, Path(target))
