"""Old PowerPoint presentations («.ppt», 97-2003), read without PowerPoint.

The presentation is a compound file (see ``ole``) whose «PowerPoint
Document» stream is a tree of records (Microsoft's [MS-PPT]). What is read
here is the text of each slide, in order (the title, the points of the body
and the loose text boxes), and the slide size. Each slide becomes a page
with its title at the top and the rest below, as a plain outline: the
drawings, pictures and colours of the slide are left out. With PowerPoint
or LibreOffice installed the program uses them instead, and the slide is
seen as it is.
"""

from __future__ import annotations

import html
import struct
from pathlib import Path

import pymupdf

from app.core.ole import OleError, OleFile
from app.core.pptx_import import _Box, _Slide, draw_slides
from app.core.word_import import Fonts, WordImportError

_DOCUMENT, _DOCUMENT_ATOM, _SLIDE, _SLIDE_LIST = 0x03E8, 0x03E9, 0x03EE, 0x0FF0
_SLIDE_PERSIST, _TEXT_HEADER, _TEXT_CHARS, _TEXT_BYTES = 0x03F3, 0x0F9F, 0x0FA0, 0x0FA8
_PERSIST_DIRECTORY, _USER_EDIT = 0x1772, 0x0FF5
_TITLES = {0, 6}
_BODIES = {1, 5, 7, 8}
MAX_SLIDES = 2000


def _records(data: bytes, start: int = 0, end: int | None = None):
    """The records from ``start`` to ``end``: (where, version, instance, type, body)."""
    end = len(data) if end is None else min(end, len(data))
    at = start
    while at + 8 <= end:
        head, kind, length = struct.unpack_from("<HHI", data, at)
        body_end = min(at + 8 + length, end)
        yield at, head & 0x0F, head >> 4, kind, at + 8, body_end
        at = at + 8 + length


def _texts_inside(data: bytes, start: int, end: int, depth: int = 0) -> list[str]:
    found = []
    for _, version, _, kind, body, body_end in _records(data, start, end):
        if kind == _TEXT_CHARS:
            found.append(data[body:body_end].decode("utf-16-le", "replace"))
        elif kind == _TEXT_BYTES:
            found.append(data[body:body_end].decode("cp1252", "replace"))
        elif version == 0x0F and depth < 12:
            found.extend(_texts_inside(data, body, body_end, depth + 1))
    return found


def _read(stream: bytes) -> tuple[float, float, list[dict]]:
    width, height = 720.0, 540.0
    persist: dict[int, int] = {}
    slides: list[dict] = []
    for _, version, _, kind, body, end in _records(stream):
        if kind == _PERSIST_DIRECTORY:
            at = body
            while at + 4 <= end:
                value = struct.unpack_from("<I", stream, at)[0]
                first, count = value & 0xFFFFF, value >> 20
                at += 4
                for number in range(count):
                    if at + 4 > end:
                        break
                    persist[first + number] = struct.unpack_from("<I", stream, at)[0]
                    at += 4
        elif kind == _DOCUMENT and version == 0x0F:
            slides = []
            for _, _, inner_instance, inner_kind, inner_body, inner_end in _records(
                stream, body, end
            ):
                if inner_kind == _DOCUMENT_ATOM and inner_end - inner_body >= 8:
                    x, y = struct.unpack_from("<ii", stream, inner_body)
                    if 288 < x < 115200 and 288 < y < 115200:
                        width, height = x / 8, y / 8  # master units: 576 to the inch
                elif inner_kind == _SLIDE_LIST and inner_instance == 0:
                    slides = _slide_list(stream, inner_body, inner_end)
    for slide in slides:  # the loose text boxes, kept in the slide itself
        where = persist.get(slide["persist"])
        if where is None or where + 8 > len(stream):
            continue
        _, kind, length = struct.unpack_from("<HHI", stream, where)
        if kind != _SLIDE:
            continue
        known = {text for _, text in slide["texts"]}
        for text in _texts_inside(stream, where + 8, where + 8 + length):
            if text.strip() and text not in known:
                slide["texts"].append((4, text))
                known.add(text)
    return width, height, slides


def _slide_list(stream: bytes, start: int, end: int) -> list[dict]:
    slides: list[dict] = []
    kind_of_text = 4
    for _, _, _, kind, body, body_end in _records(stream, start, end):
        if kind == _SLIDE_PERSIST and body_end - body >= 4:
            persist = struct.unpack_from("<I", stream, body)[0]
            slides.append({"persist": persist, "texts": []})
            kind_of_text = 4
        elif kind == _TEXT_HEADER and body_end - body >= 4:
            kind_of_text = struct.unpack_from("<I", stream, body)[0]
        elif kind in (_TEXT_CHARS, _TEXT_BYTES) and slides:
            raw = stream[body:body_end]
            text = raw.decode("utf-16-le" if kind == _TEXT_CHARS else "cp1252", "replace")
            slides[-1]["texts"].append((kind_of_text, text))
    return slides


def _paragraphs(text: str) -> list[str]:
    return [line for line in text.replace("\x0b", "\n").split("\r")]


def _slide(width: float, height: float, texts: list[tuple[int, str]], family: str) -> _Slide:
    slide = _Slide()
    titles = [text for kind, text in texts if kind in _TITLES]
    rest = [(kind, text) for kind, text in texts if kind not in _TITLES]
    margin = width * 0.06
    if titles:
        slide.title = " ".join(t.replace("\r", " ").strip() for t in titles).strip()
        body = "".join(
            f'<p style="font-family:{family};font-size:30pt;font-weight:bold;line-height:1.1">'
            f"{html.escape(line).replace(chr(10), '<br/>')}</p>"
            for text in titles
            for line in _paragraphs(text)
        )
        rect = pymupdf.Rect(margin, height * 0.05, width - margin, height * 0.22)
        slide.boxes.append(_Box(rect, html=body, anchor="ctr", insets=(0, 0, 0, 0)))
    parts = []
    for kind, text in rest:
        for line in _paragraphs(text):
            if not line.strip():
                continue
            level = len(line) - len(line.lstrip("\t"))
            line = line.lstrip("\t")
            bullet = "•  " if kind in _BODIES else ""
            parts.append(
                f'<p style="font-family:{family};font-size:{20 if kind in _BODIES else 16}pt;'
                "line-height:1.15;"
                f'margin:0 0 6pt {level * 24}pt">{html.escape(bullet + line)}'.replace(
                    "\n", "<br/>"
                )
                + "</p>"
            )
    if parts:
        top = height * 0.25 if titles else height * 0.06
        rect = pymupdf.Rect(margin, top, width - margin, height * 0.95)
        slide.boxes.append(_Box(rect, html="".join(parts), insets=(0, 0, 0, 0)))
    return slide


def convert(source: str | Path, target: str | Path, fonts: Fonts | None = None) -> int:
    """Write the presentation ``source`` as the PDF ``target``. Returns its pages."""
    try:
        ole = OleFile.open(source)
        if ole.exists("EncryptedPackage") or ole.exists("EncryptedSummary"):
            raise WordImportError("password")
        stream = ole.read("PowerPoint Document")
    except OleError as error:
        raise WordImportError(str(error)) from error
    width, height, slides = _read(stream)
    if not slides:
        raise WordImportError("no slides")
    fonts = fonts if fonts is not None else Fonts()
    family = fonts.css_family("Calibri")
    pages = [_slide(width, height, slide["texts"], family) for slide in slides[:MAX_SLIDES]]
    return draw_slides(pages, width, height, {}, fonts, Path(target))


def is_ppt(path: str | Path) -> bool:
    try:
        return OleFile.open(path).exists("PowerPoint Document")
    except OleError:
        return False
