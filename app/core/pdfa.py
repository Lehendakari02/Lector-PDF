"""Making a document PDF/A («Guardar como PDF/A», in «Preparar para enviar»).

PDF/A is the PDF for keeping and filing (ISO 19005): the one courts
(LexNET) and many e-government portals ask for. It is a PDF that carries
inside everything needed to look the same in fifty years: its fonts, how its
colours are to be understood, and nothing that depends on the outside
(scripts, sounds, files attached of any kind, encryption).

This module makes a document conform to **PDF/A-2b** (part 2, level «b»:
it looks the same everywhere). Part 2 rather than part 1 because part 1 does
not allow transparency, which highlighted text uses, and every validator
that accepts PDF/A accepts part 2. ``make_pdfa`` changes an open document;
it is then saved as usual (no encryption). What it does:

- **Fonts**: a font that is not inside the file is put in. The standard
  ones (Helvetica, Times, Courier, Symbol, ZapfDingbats), from the fonts
  MuPDF carries; any other, from the fonts of the computer, or, if the
  computer does not have it, a standard one with the same widths
  (Arial → Helvetica). When nothing fits a font without changing where the
  letters fall, the copy cannot be PDF/A: it is not marked as such and
  ``Outcome.missing_fonts`` names the font. A letter is never moved.
- **Colour**: an output intent with the sRGB profile (how screens show
  colour), so that plain RGB and grey are understood. Printing colours
  (CMYK) get a profile too (``DefaultCMYK``), made here, simple.
- **Out**: scripts and actions that are not allowed (JavaScript, launching
  programs, sounds, films…), attached files, transfer functions, picture
  smoothing and other things PDF/A forbids.
- **Annotations** that stay: printable, visible and with their own drawing.
- **Metadata**: the XML metadata that says «PDF/A-2b», agreeing with the
  document information (title, author…), if any is left.

The profiles are built here (``srgb_profile``, ``cmyk_profile``): no file,
no new dependency. The result is checked in the tests with veraPDF, the
validator of the PDF Association (only in the tests).
"""

import contextlib
import re
import struct
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

PART = 2
CONFORMANCE = "B"

# Kinds of things taken out, as ``Outcome.removed`` names them.
SCRIPTS = "javascript"
MULTIMEDIA = "multimedia"
ACTIONS = "acciones"
ATTACHMENTS = "adjuntos"

# Annotations PDF/A-2 does not allow (and the ones ISO 32000-1 does not know).
_FORBIDDEN_ANNOTATIONS = {"Sound", "Movie", "Screen", "3D", "RichMedia", "FileAttachment"}
_ALLOWED_ANNOTATIONS = {
    "Text", "Link", "FreeText", "Line", "Square", "Circle", "Polygon", "PolyLine",
    "Highlight", "Underline", "Squiggly", "StrikeOut", "Stamp", "Caret", "Ink",
    "Popup", "Widget", "PrinterMark", "TrapNet", "Watermark", "Redact",
}  # fmt: skip
# Actions PDF/A-2 does not allow.
_FORBIDDEN_ACTIONS = {
    "Launch", "Sound", "Movie", "ResetForm", "ImportData", "JavaScript", "Hide",
    "SetOCGState", "Rendition", "Trans", "GoTo3DView", "GoToE", "RichMediaExecute",
}  # fmt: skip
_ALLOWED_NAMED = {"NextPage", "PrevPage", "FirstPage", "LastPage"}

# Annotation flags.
_INVISIBLE, _HIDDEN, _PRINT, _NO_VIEW, _TOGGLE_NO_VIEW = 1, 2, 4, 32, 256

# Font descriptor flags.
_FIXED, _SERIF, _SYMBOLIC, _NONSYMBOLIC, _ITALIC = 1, 2, 4, 32, 64
WIDTH_TOLERANCE = 1  # thousandths of the size: what validators accept

# The fonts MuPDF carries, by (family, bold, italic).
_BASE14 = {
    ("helvetica", False, False): "helv",
    ("helvetica", True, False): "hebo",
    ("helvetica", False, True): "heit",
    ("helvetica", True, True): "hebi",
    ("times", False, False): "tiro",
    ("times", True, False): "tibo",
    ("times", False, True): "tiit",
    ("times", True, True): "tibi",
    ("courier", False, False): "cour",
    ("courier", True, False): "cobo",
    ("courier", False, True): "coit",
    ("courier", True, True): "cobi",
    ("symbol", False, False): "symb",
    ("zapfdingbats", False, False): "zadb",
}
_STANDARD_FAMILIES = {
    "helvetica": "helvetica",
    "times": "times",
    "timesroman": "times",
    "courier": "courier",
    "symbol": "symbol",
    "zapfdingbats": "zapfdingbats",
}
# Fonts made with the same widths as a standard one.
_SAME_WIDTHS = {
    "arial": "helvetica",
    "arimo": "helvetica",
    "liberationsans": "helvetica",
    "nimbussans": "helvetica",
    "timesnewroman": "times",
    "tinos": "times",
    "liberationserif": "times",
    "nimbusroman": "times",
    "couriernew": "courier",
    "cousine": "courier",
    "liberationmono": "courier",
    "nimbusmono": "courier",
}

_XMP_ID = "W5M0MpCehiHzreSzNTczkc9d"
_NUMBER = rb"[-+]?(?:\d+\.?\d*|\.\d+)"
_CMYK_OPERATOR = re.compile(rb"(?<![\w.])(?:" + _NUMBER + rb"\s+){4}[kK](?![\w])")


@dataclass(frozen=True)
class Outcome:
    done: bool  # the document is PDF/A-2b now (and says so)
    fonts_embedded: tuple[str, ...]  # fonts put into the file
    missing_fonts: tuple[str, ...]  # fonts that could not be: then not PDF/A
    removed: tuple[str, ...]  # kinds of things taken out (SCRIPTS…)


def claimed(doc) -> int | None:
    """The PDF/A part the document says it follows (1, 2, 3…), or None."""
    try:
        xml = doc.get_xml_metadata() or ""
    except Exception:  # PyMuPDF raises several unrelated error types
        return None
    found = re.search(r"pdfaid:part\s*(?:=\s*[\"']|>)\s*(\d)", xml)
    return int(found.group(1)) if found else None


def make_pdfa(doc, keep_information: bool = True) -> Outcome:
    """Make ``doc`` PDF/A-2b, ready to be saved (with no encryption).
    ``keep_information``: the title, author… left in the document stay (and
    are written in the XML metadata too); if not, they go."""
    removed: set[str] = set()
    _clean_catalog(doc, removed)
    _clean_annotations(doc, removed)
    _clean_objects(doc, removed)
    embedded, missing = embed_fonts(doc)
    set_colour(doc)
    _optional_content(doc)
    _metadata(doc, keep_information, claim=not missing)
    return Outcome(
        done=not missing,
        fonts_embedded=tuple(embedded),
        missing_fonts=tuple(missing),
        removed=tuple(sorted(removed)),
    )


def embed_fonts(doc) -> tuple[list[str], list[str]]:
    """Put inside ``doc`` the fonts it uses that are not (see ``make_pdfa``).
    Returns the fonts put in and the ones that could not be."""
    embedded, missing, whole = _embed_fonts(doc)
    if whole:
        # A font of the computer goes in whole (Arial weighs 1 MB): only
        # the letters used are kept.
        with contextlib.suppress(Exception):  # if it fails: bigger, but still right
            doc.subset_fonts()
    return embedded, missing


# ---- small helpers -----------------------------------------------------------


def _ref(value: str) -> int:
    return int(value.split()[0])


def _get(doc, xref: int, key: str) -> tuple[str, str]:
    try:
        return doc.xref_get_key(xref, key)
    except Exception:  # a damaged object
        return ("null", "null")


def _resolved(doc, xref: int, key: str) -> tuple[str, str, int | None]:
    """The value of ``key``; if it is a reference, the object it points to
    (kind, text, its xref)."""
    kind, value = _get(doc, xref, key)
    if kind != "xref":
        return kind, value, None
    target = _ref(value)
    text = doc.xref_object(target, compressed=True)
    if text.startswith("<<"):
        return "dict", text, target
    if text.startswith("["):
        return "array", text, target
    return "other", text, target


def _numbers(text: str) -> list[float]:
    return [float(n) for n in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)", text)]


def _action_forbidden(doc, kind: str, value: str) -> bool:
    """Whether an action (a dictionary, or a reference to one) is one PDF/A
    does not allow, or leads (Next) to one."""
    if kind == "xref":
        value = doc.xref_object(_ref(value), compressed=True)
    elif kind != "dict":
        return False
    found = re.search(r"/S\s*/(\w+)", value)
    if found is None:
        return False
    if found.group(1) in _FORBIDDEN_ACTIONS:
        return True
    if found.group(1) == "Named":
        name = re.search(r"/N\s*/(\w+)", value)
        return name is None or name.group(1) not in _ALLOWED_NAMED
    return "/Next" in value and "/JavaScript" in value


# ---- what is taken out -------------------------------------------------------


def _clean_catalog(doc, removed: set[str]) -> None:
    catalog = doc.pdf_catalog()
    if _get(doc, catalog, "AA")[0] != "null":
        doc.xref_set_key(catalog, "AA", "null")
        removed.add(ACTIONS)
    kind, value = _get(doc, catalog, "OpenAction")
    if _action_forbidden(doc, kind, value):
        text = doc.xref_object(_ref(value), compressed=True) if kind == "xref" else value
        doc.xref_set_key(catalog, "OpenAction", "null")
        removed.add(SCRIPTS if "JavaScript" in text else ACTIONS)
    names_kind, names, names_xref = _resolved(doc, catalog, "Names")
    if names_kind == "dict":
        holder, prefix = (names_xref, "") if names_xref else (catalog, "Names/")
        if "/JavaScript" in names:
            doc.xref_set_key(holder, prefix + "JavaScript", "null")
            removed.add(SCRIPTS)
        if "/EmbeddedFiles" in names:
            doc.xref_set_key(holder, prefix + "EmbeddedFiles", "null")
            removed.add(ATTACHMENTS)
    for key in ("AF", "Collection"):
        if _get(doc, catalog, key)[0] != "null":
            doc.xref_set_key(catalog, key, "null")
            removed.add(ATTACHMENTS)
    doc.xref_set_key(catalog, "NeedsRendering", "null")
    doc.xref_set_key(catalog, "Requirements", "null")
    form_kind, form, form_xref = _resolved(doc, catalog, "AcroForm")
    if form_kind == "dict":
        holder, prefix = (form_xref, "") if form_xref else (catalog, "AcroForm/")
        for key in ("XFA", "NeedAppearances"):
            if f"/{key}" in form:
                doc.xref_set_key(holder, prefix + key, "null")


def _clean_annotations(doc, removed: set[str]) -> None:
    for page in doc:
        if _get(doc, page.xref, "AA")[0] != "null":
            doc.xref_set_key(page.xref, "AA", "null")
            removed.add(ACTIONS)
        for key in ("PresSteps", "Dur", "Trans"):
            doc.xref_set_key(page.xref, key, "null")
        gone = []
        for xref, kind, _id in page.annot_xrefs():
            subtype = _get(doc, xref, "Subtype")[1].lstrip("/")
            if subtype in _FORBIDDEN_ANNOTATIONS or subtype not in _ALLOWED_ANNOTATIONS:
                gone.append(xref)
                removed.add(ATTACHMENTS if subtype == "FileAttachment" else MULTIMEDIA)
                continue
            if _get(doc, xref, "AA")[0] != "null":
                doc.xref_set_key(xref, "AA", "null")
                removed.add(ACTIONS)
            action_kind, action = _get(doc, xref, "A")
            if _action_forbidden(doc, action_kind, action):
                doc.xref_set_key(xref, "A", "null")
                removed.add(SCRIPTS if "JavaScript" in action else ACTIONS)
            if subtype == "Popup":
                continue
            flags_kind, flags = _get(doc, xref, "F")
            flags_value = int(float(flags)) if flags_kind == "int" or flags_kind == "float" else 0
            flags_value = (flags_value | _PRINT) & ~(
                _INVISIBLE | _HIDDEN | _NO_VIEW | _TOGGLE_NO_VIEW
            )
            if subtype == "Text":
                flags_value |= 8 | 16  # NoZoom, NoRotate
            doc.xref_set_key(xref, "F", str(flags_value))
            if subtype == "Link":
                continue
            if _get(doc, xref, "AP")[0] == "null":
                _draw(page, xref, kind)
            if _get(doc, xref, "AP")[0] == "null":
                gone.append(xref)  # nothing draws it: it would not be seen anyway
                continue
            for key in ("D", "R"):
                if _get(doc, xref, f"AP/{key}")[0] != "null":
                    doc.xref_set_key(xref, f"AP/{key}", "null")
        for xref in gone:
            if _get(doc, xref, "Subtype")[1] == "/Widget":
                page.delete_widget(page.load_widget(xref))
            else:
                page.delete_annot(page.load_annot(xref))


def _draw(page, xref: int, kind: int) -> None:
    """Make the drawing of an annotation that has none."""
    import pymupdf

    try:
        if kind == pymupdf.PDF_ANNOT_WIDGET:
            page.load_widget(xref).update()
        else:
            page.load_annot(xref).update()
    except Exception:  # an annotation MuPDF cannot draw
        pass


def _clean_objects(doc, removed: set[str]) -> None:
    """Every object: pictures, form drawings, graphic states, fields,
    streams compressed in ways PDF/A does not allow."""
    for xref in range(1, doc.xref_length()):
        try:
            text = doc.xref_object(xref, compressed=True)
        except Exception:
            continue
        if not text.startswith("<<"):
            continue
        subtype = _get(doc, xref, "Subtype")[1]
        if subtype == "/Image":
            for key in ("Alternates", "OPI"):
                doc.xref_set_key(xref, key, "null")
            if _get(doc, xref, "Interpolate")[1] == "true":
                doc.xref_set_key(xref, "Interpolate", "false")
        elif subtype == "/Form":
            for key in ("OPI", "PS", "Subtype2", "Ref"):
                doc.xref_set_key(xref, key, "null")
        if _get(doc, xref, "Type")[1] == "/ExtGState" or "/TR" in text or "/HTP" in text:
            for key in ("TR", "HTP"):
                doc.xref_set_key(xref, key, "null")
            if _get(doc, xref, "TR2")[1] not in ("null", "/Default"):
                doc.xref_set_key(xref, "TR2", "/Default")
        if _get(doc, xref, "FT")[0] == "name" and _get(doc, xref, "AA")[0] != "null":
            doc.xref_set_key(xref, "AA", "null")  # field scripts (calculations)
            removed.add(SCRIPTS)
        if doc.xref_is_stream(xref):
            for key in ("F", "FFilter", "FDecodeParms"):
                if f"/{key}" in text and _get(doc, xref, key)[0] != "null":
                    doc.xref_set_key(xref, key, "null")
            if "/LZWDecode" in text or "/Crypt" in text:
                _recompress(doc, xref)


def _recompress(doc, xref: int) -> None:
    """A stream compressed with LZW: written again with Flate."""
    try:
        data = doc.xref_stream(xref)
    except Exception:
        return
    if data is None:
        return
    doc.xref_set_key(xref, "Filter", "null")
    doc.xref_set_key(xref, "DecodeParms", "null")
    doc.update_stream(xref, data, compress=True)


# ---- fonts -------------------------------------------------------------------


def _fonts(doc) -> list[int]:
    found = []
    for xref in range(1, doc.xref_length()):
        try:
            if doc.xref_get_key(xref, "Type")[1] == "/Font":
                found.append(xref)
        except Exception:
            continue
    return found


def _is_embedded(doc, descriptor: int | None, text: str) -> bool:
    return any(f"/{key}" in text for key in ("FontFile", "FontFile2", "FontFile3"))


def _embed_fonts(doc) -> tuple[list[str], list[str], bool]:
    """Put in every font that is not inside the file. Returns the names put
    in, the names that could not be, and whether a font of the computer
    went in."""
    embedded: list[str] = []
    missing: list[str] = []
    programs: dict[str, int] = {}  # one copy of each font file (by its key)
    for xref in _fonts(doc):
        subtype = _get(doc, xref, "Subtype")[1]
        name = _get(doc, xref, "BaseFont")[1].lstrip("/")
        if subtype == "/Type0":
            descendants = _resolved(doc, xref, "DescendantFonts")[1]
            refs = re.findall(r"(\d+)\s+0\s+R", descendants)
            if not refs:  # written inside the font: rare
                if not _is_embedded(doc, None, descendants) and name not in missing:
                    missing.append(name)
                continue
            cid = int(refs[0])
            if (
                _get(doc, cid, "Subtype")[1] == "/CIDFontType2"
                and _get(doc, cid, "CIDToGIDMap")[0] == "null"
            ):
                # Identity is what a missing map means; PDF/A wants it said.
                doc.xref_set_key(cid, "CIDToGIDMap", "/Identity")
            kind, text, holder = _resolved(doc, cid, "FontDescriptor")
            if kind == "dict":
                _forget_charset(doc, holder, cid, "FontDescriptor/")
            if kind != "dict" or not _is_embedded(doc, holder, text):
                missing.append(name)
            continue
        if subtype not in ("/Type1", "/MMType1", "/TrueType"):
            continue  # Type 3 fonts are drawings: nothing to put in
        kind, text, holder = _resolved(doc, xref, "FontDescriptor")
        if kind == "dict":
            _forget_charset(doc, holder, xref, "FontDescriptor/")
            if _is_embedded(doc, holder, text):
                continue
        if _put_in(doc, xref, name, programs):
            if name not in embedded:
                embedded.append(name)
        elif name not in missing:
            missing.append(name)
    whole = any(key not in _BASE14.values() for key in programs)
    return embedded, missing, whole


def _forget_charset(doc, holder: int | None, font: int, prefix: str) -> None:
    """CharSet and CIDSet are optional in PDF/A-2 but, if present, must be
    exact; old programs often wrote them wrong."""
    for key in ("CharSet", "CIDSet"):
        if holder:
            doc.xref_set_key(holder, key, "null")
        else:
            doc.xref_set_key(font, prefix + key, "null")


@dataclass
class _Program:
    key: str  # to share it between fonts
    data: bytes
    shape: object  # pymupdf.Font
    truetype: bool  # a TrueType file (FontFile2); else CFF (FontFile3/Type1C)
    symbolic: bool


def _candidates(name: str, flags: int) -> list[_Program]:
    """Font files that could stand for the font ``name``, best first."""
    import pymupdf

    from app.core import text_edit

    family, bold, italic = text_edit._family(name)
    bold = bold or bool(flags & (1 << 18))  # ForceBold
    italic = italic or bool(flags & _ITALIC)
    standard = _STANDARD_FAMILIES.get(family)
    found = []
    if standard is None:
        installed = text_edit._installed_fonts()
        # The same font, or one made with its widths (Carlito for Calibri).
        twins = [other for other, same in text_edit._SAME_AS.items() if same == family]
        for wanted in [family, *twins]:
            path = installed.get((wanted, bold, italic))
            if path is None or path.suffix.lower() != ".ttf":
                continue
            try:
                data = path.read_bytes()
                found.append(_Program(str(path), data, pymupdf.Font(fontbuffer=data), True, False))
            except Exception:
                continue
        standard = _SAME_WIDTHS.get(family)
    if standard is not None:
        code = _BASE14.get((standard, bold, italic)) or _BASE14.get((standard, False, False))
        shape = pymupdf.Font(code)
        symbolic = standard in ("symbol", "zapfdingbats")
        found.append(_Program(code, shape.buffer, shape, False, symbolic))
    return found


def _put_in(doc, xref: int, name: str, programs: dict[str, int]) -> bool:
    kind, descriptor_text, descriptor = _resolved(doc, xref, "FontDescriptor")
    flags = 0
    if kind == "dict":
        found = re.search(r"/Flags\s+(\d+)", descriptor_text)
        flags = int(found.group(1)) if found else 0
    codes = _code_letters(doc, xref)
    widths = _widths(doc, xref)
    for program in _candidates(name, flags):
        if widths is not None and not _same_widths(program, codes, widths):
            continue
        _attach(doc, xref, name, program, flags, codes, widths, programs)
        return True
    return False


def _code_letters(doc, xref: int) -> dict[int, int]:
    """Code → Unicode letter, from the encoding of a simple font."""
    import pymupdf

    kind, text, _holder = _resolved(doc, xref, "Encoding")
    base = text if kind == "name" else ""
    if kind == "dict":
        found = re.search(r"/BaseEncoding\s*/(\w+)", text)
        base = "/" + found.group(1) if found else ""
    letters: dict[int, int] = {}
    if base == "/MacRomanEncoding":
        for code in range(32, 256):
            letters[code] = ord(bytes([code]).decode("mac_roman"))
    elif base == "/WinAnsiEncoding" or not base and _get(doc, xref, "Subtype")[1] == "/TrueType":
        for code in range(32, 256):
            try:
                letters[code] = ord(bytes([code]).decode("cp1252"))
            except UnicodeDecodeError:
                continue
    else:  # the font's own (standard) encoding: the plain letters agree
        for code in range(32, 127):
            letters[code] = code
        letters[39], letters[96] = 0x2019, 0x2018
    if kind == "dict":
        differences = re.search(r"/Differences\s*\[(.*?)\]", text, re.S)
        if differences:
            code = 0
            for token in re.findall(r"/[^\s/\[\]]+|\d+", differences.group(1)):
                if token.startswith("/"):
                    letter = pymupdf.mupdf.fz_unicode_from_glyph_name(token[1:])
                    if letter:
                        letters[code] = letter
                    code += 1
                else:
                    code = int(token)
    return letters


def _widths(doc, xref: int) -> dict[int, float] | None:
    """Code → width the document gives (thousandths), or None if it gives none."""
    first = _get(doc, xref, "FirstChar")
    kind, text, _holder = _resolved(doc, xref, "Widths")
    if first[0] != "int" or kind != "array" and kind != "other":
        return None
    values = _numbers(text)
    start = int(first[1])
    return {start + index: value for index, value in enumerate(values)}


def _same_widths(program: _Program, codes: dict[int, int], widths: dict[int, float]) -> bool:
    """Whether the font file gives every letter the width the document
    says (so nothing moves)."""
    if program.symbolic:
        return True
    for code, width in widths.items():
        letter = codes.get(code)
        if letter is None or width <= 0 or not program.shape.has_glyph(letter):
            continue
        if abs(program.shape.glyph_advance(letter) * 1000 - width) > WIDTH_TOLERANCE:
            return False
    return True


def _attach(doc, xref, name, program: _Program, flags, codes, widths, programs) -> None:
    shape = program.shape
    stream = programs.get(program.key)
    if stream is None:
        stream = doc.get_new_xref()
        if program.truetype:
            doc.update_object(stream, f"<</Length1 {len(program.data)}>>")
        else:
            doc.update_object(stream, "<</Subtype/Type1C>>")
        doc.update_stream(stream, program.data, compress=True)
        programs[program.key] = stream
    kind, _text, descriptor = _resolved(doc, xref, "FontDescriptor")
    if kind != "dict":
        descriptor = doc.get_new_xref()
        x0, y0, x1, y1 = (round(v * 1000) for v in _box(shape))
        doc.update_object(
            descriptor,
            f"<</Type/FontDescriptor/FontName/{name}/FontBBox[{x0} {y0} {x1} {y1}]"
            f"/ItalicAngle 0/Ascent {round(shape.ascender * 1000)}"
            f"/Descent {round(shape.descender * 1000)}/CapHeight {round(y1 * 0.7)}"
            f"/StemV 80>>",
        )
        doc.xref_set_key(xref, "FontDescriptor", f"{descriptor} 0 R")
    elif descriptor is None:  # written inside the font
        descriptor = doc.get_new_xref()
        doc.update_object(descriptor, doc.xref_get_key(xref, "FontDescriptor")[1])
        doc.xref_set_key(xref, "FontDescriptor", f"{descriptor} 0 R")
    family = name.lower()
    flags &= ~(_SYMBOLIC | _NONSYMBOLIC)
    flags |= _SYMBOLIC if program.symbolic else _NONSYMBOLIC
    if "italic" in family or "oblique" in family:
        flags |= _ITALIC
    if program.key in ("cour", "cobo", "coit", "cobi"):
        flags |= _FIXED
    if program.key in ("tiro", "tibo", "tiit", "tibi"):
        flags |= _SERIF
    doc.xref_set_key(descriptor, "Flags", str(flags))
    for key in ("FontFile", "FontFile2", "FontFile3"):
        if _get(doc, descriptor, key)[0] != "null":
            doc.xref_set_key(descriptor, key, "null")
    doc.xref_set_key(descriptor, "FontFile2" if program.truetype else "FontFile3", f"{stream} 0 R")
    doc.xref_set_key(xref, "Subtype", "/TrueType" if program.truetype else "/Type1")
    if program.truetype and not program.symbolic and _get(doc, xref, "Encoding")[0] == "null":
        doc.xref_set_key(xref, "Encoding", "/WinAnsiEncoding")
    measured = _measured_widths(doc, xref) if widths is None or program.symbolic else []
    if widths is None and measured:
        # A standard font gives no widths; once inside, they are written, as
        # MuPDF measures them with the same font.
        doc.xref_set_key(xref, "FirstChar", str(FIRST_CODE))
        doc.xref_set_key(xref, "LastChar", str(FIRST_CODE + len(measured) - 1))
        widths_text = " ".join(str(width) for width, _glyph in measured)
        doc.xref_set_key(xref, "Widths", f"[{widths_text}]")
    if measured and program.symbolic:
        # MuPDF knows the codes of Symbol and ZapfDingbats by itself; the
        # file says them, so that every program finds the same letters.
        import pymupdf

        names = []
        for _width, glyph in measured:
            name = pymupdf.mupdf.fz_get_glyph_name2(shape.this, glyph) if glyph else ""
            names.append("/" + name if name and re.fullmatch(r"[\w.]+", name) else "/.notdef")
        doc.xref_set_key(xref, "Encoding", f"<</Differences[{FIRST_CODE} {' '.join(names)}]>>")


FIRST_CODE = 32


def _measured_widths(doc, xref: int) -> list[tuple[int, int]]:
    """The width (in thousandths) and the glyph of each code from 32 to 255
    of a font that is not inside the file, as MuPDF draws it."""
    import pymupdf

    entries = []
    for key in ("Type", "Subtype", "BaseFont", "Encoding"):
        kind, text, _holder = _resolved(doc, xref, key)
        if kind != "null":
            entries.append(f"/{key} {text}")
    codes = bytes(range(FIRST_CODE, 256))
    with pymupdf.open() as scratch:
        page = scratch.new_page()
        font = scratch.get_new_xref()
        scratch.update_object(font, "<<" + "".join(entries) + ">>")
        scratch.xref_set_key(page.xref, "Resources", f"<</Font<</F {font} 0 R>>>>")
        content = scratch.get_new_xref()
        scratch.update_object(content, "<<>>")
        shown = b"BT /F 1000 Tf 0 0 Td <" + codes.hex().encode() + b"> Tj ET"
        scratch.update_stream(content, shown)
        scratch.xref_set_key(page.xref, "Contents", f"{content} 0 R")
        try:
            letters = [c for span in scratch[0].get_texttrace() for c in span["chars"]]
        except Exception:
            return []
    if len(letters) != len(codes):
        return []
    starts = [letter[2][0] for letter in letters]
    last = letters[-1][3]
    ends = starts[1:] + [last[0] + (last[2] - last[0])]
    return [
        (round(end - start), letter[1])
        for start, end, letter in zip(starts, ends, letters, strict=True)
    ]


# ---- colour ------------------------------------------------------------------


def set_colour(doc) -> None:
    """How the colours are to be understood: sRGB for screens, and a
    profile for printing colours (CMYK) where they are used."""
    catalog = doc.pdf_catalog()
    profile = doc.get_new_xref()
    doc.update_object(profile, "<</N 3>>")
    doc.update_stream(profile, srgb_profile(), compress=True)
    intent = (
        "<</Type/OutputIntent/S/GTS_PDFA1/OutputConditionIdentifier(sRGB IEC61966-2.1)"
        "/RegistryName(http://www.color.org)/Info(sRGB IEC61966-2.1)"
        f"/DestOutputProfile {profile} 0 R>>"
    )
    doc.xref_set_key(catalog, "OutputIntents", f"[{intent}]")
    if _uses_cmyk(doc):
        cmyk = doc.get_new_xref()
        doc.update_object(cmyk, "<</N 4/Alternate/DeviceCMYK>>")
        doc.update_stream(cmyk, usual_cmyk_profile() or cmyk_profile(), compress=True)
        space = doc.get_new_xref()
        doc.update_object(space, f"[/ICCBased {cmyk} 0 R]")
        for holder, path in _resource_places(doc):
            _set_default_cmyk(doc, holder, path, space)


def _uses_cmyk(doc) -> bool:
    for xref in range(1, doc.xref_length()):
        try:
            text = doc.xref_object(xref, compressed=True)
        except Exception:
            continue
        if "/DeviceCMYK" in text:
            return True
        if not doc.xref_is_stream(xref) or "/Image" in text or "/FontFile" in text:
            continue
        if "/Length1" in text or "/Type1C" in text or "/Metadata" in text or "/N " in text:
            continue
        try:
            data = doc.xref_stream(xref) or b""
        except Exception:
            continue
        if b"/CMYK" in data or b"/DeviceCMYK" in data or _CMYK_OPERATOR.search(data):
            return True
    return False


def _resource_places(doc) -> list[tuple[int, str]]:
    """Where every resource dictionary is: (object, path of the key)."""
    from app.core.text_layer import _inherited_resources

    places = []
    for page in doc:
        kind, value = _get(doc, page.xref, "Resources")
        if kind == "xref":
            places.append((_ref(value), ""))
        else:
            if kind != "dict":  # taken from the tree of pages: the page gets its own copy
                doc.xref_set_key(page.xref, "Resources", _inherited_resources(doc, page.xref))
            places.append((page.xref, "Resources/"))
    pages = {page.xref for page in doc}
    for xref in range(1, doc.xref_length()):
        if xref in pages:
            continue
        kind, value = _get(doc, xref, "Resources")
        if kind == "xref":
            places.append((_ref(value), ""))
        elif kind == "dict":
            places.append((xref, "Resources/"))
    return list(dict.fromkeys(places))


def _set_default_cmyk(doc, holder: int, path: str, space: int) -> None:
    kind, value = _get(doc, holder, path + "ColorSpace")
    if kind == "xref":
        doc.xref_set_key(_ref(value), "DefaultCMYK", f"{space} 0 R")
    else:
        if kind != "dict":
            doc.xref_set_key(holder, path + "ColorSpace", "<<>>")
        doc.xref_set_key(holder, path + "ColorSpace/DefaultCMYK", f"{space} 0 R")


def _s15(value: float) -> bytes:
    return struct.pack(">i", round(value * 65536))


def _xyz(x: float, y: float, z: float) -> bytes:
    return b"XYZ " + bytes(4) + _s15(x) + _s15(y) + _s15(z)


def _text_description(text: str) -> bytes:
    ascii_text = text.encode("ascii") + b"\0"
    return (
        b"desc" + bytes(4) + struct.pack(">I", len(ascii_text)) + ascii_text
        + bytes(4) + bytes(4)  # no Unicode description
        + bytes(2) + bytes(1) + bytes(67)  # no Macintosh description
    )  # fmt: skip


def _profile(
    device_class: bytes, space: bytes, pcs: bytes, tags: list[tuple[bytes, bytes]]
) -> bytes:
    """An ICC profile, version 2.1."""
    table = b""
    data = b""
    offset = 128 + 4 + 12 * len(tags)
    places: dict[bytes, tuple[int, int]] = {}
    for signature, content in tags:
        if content not in places:
            places[content] = (offset + len(data), len(content))
            data += content + bytes(-len(content) % 4)
        start, size = places[content]
        table += signature + struct.pack(">II", start, size)
    body = struct.pack(">I", len(tags)) + table + data
    size = 128 + len(body)
    header = (
        struct.pack(">I", size) + b"none" + struct.pack(">I", 0x02100000)
        + device_class + space + pcs
        + struct.pack(">6H", 2026, 1, 1, 0, 0, 0) + b"acsp" + bytes(4) + bytes(4) + bytes(4)
        + bytes(4) + bytes(8) + struct.pack(">I", 0)
        + _s15(0.9642) + _s15(1.0) + _s15(0.8249) + bytes(4) + bytes(16) + bytes(28)
    )  # fmt: skip
    assert len(header) == 128
    return header + body


def _srgb_to_linear(value: float) -> float:
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def srgb_profile() -> bytes:
    """The sRGB profile (IEC 61966-2.1), as screens show colour: primaries
    adapted to D50 and its tone curve in 1024 steps."""
    curve = b"curv" + bytes(4) + struct.pack(">I", 1024)
    curve += b"".join(
        struct.pack(">H", round(_srgb_to_linear(i / 1023) * 65535)) for i in range(1024)
    )
    return _profile(
        b"mntr",
        b"RGB ",
        b"XYZ ",
        [
            (b"desc", _text_description("sRGB IEC61966-2.1")),
            (b"cprt", b"text" + bytes(4) + b"No copyright, use freely\0"),
            (b"wtpt", _xyz(0.9642, 1.0, 0.8249)),
            (b"rXYZ", _xyz(0.4360747, 0.2225045, 0.0139322)),
            (b"gXYZ", _xyz(0.3850649, 0.7168786, 0.0971045)),
            (b"bXYZ", _xyz(0.1430804, 0.0606169, 0.7141733)),
            (b"rTRC", curve),
            (b"gTRC", curve),
            (b"bTRC", curve),
        ],
    )


def _lab_of_srgb(r: float, g: float, b: float) -> tuple[float, float, float]:
    r, g, b = (_srgb_to_linear(v) for v in (r, g, b))
    x = 0.4360747 * r + 0.3850649 * g + 0.1430804 * b
    y = 0.2225045 * r + 0.7168786 * g + 0.0606169 * b
    z = 0.0139322 * r + 0.0971045 * g + 0.7141733 * b

    def f(t: float) -> float:
        return t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116

    fx, fy, fz = f(x / 0.9642), f(y / 1.0), f(z / 0.8249)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


CMYK_GRID = 9


def usual_cmyk_profile() -> bytes | None:
    """The profile MuPDF uses for printing colours (CMYK) that come without
    one: with it the copy looks exactly as before here (and as Ghostscript
    shows it). 190 kB, only in documents with printing colours. None if
    MuPDF does not hand it over."""
    import pymupdf

    try:
        with pymupdf.open() as scratch:
            page = scratch.new_page()
            dot = pymupdf.Pixmap(pymupdf.csCMYK, pymupdf.IRect(0, 0, 1, 1), False)
            page.insert_image(pymupdf.Rect(0, 0, 1, 1), pixmap=dot)
            for xref in range(1, scratch.xref_length()):
                if scratch.xref_get_key(xref, "N")[1] == "4" and scratch.xref_is_stream(xref):
                    data = scratch.xref_stream(xref)
                    if data[36:40] == b"acsp" and data[16:20] == b"CMYK":
                        return data
    except Exception:  # PyMuPDF raises several unrelated error types
        return None
    return None


def cmyk_profile() -> bytes:
    """A simple profile for printing colours (CMYK), in case MuPDF does not
    hand over its own: the plain conversion (red = (1 − cyan)(1 − black)…),
    as a 9-step table to Lab (20 kB)."""
    grid = CMYK_GRID
    table = bytearray()
    steps = [i / (grid - 1) for i in range(grid)]
    for c in steps:
        for m in steps:
            for y in steps:
                for k in steps:
                    lab = _lab_of_srgb((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
                    table += bytes(
                        (
                            max(0, min(255, round(lab[0] * 255 / 100))),
                            max(0, min(255, round(lab[1] + 128))),
                            max(0, min(255, round(lab[2] + 128))),
                        )
                    )
    identity = struct.pack(">9i", 65536, 0, 0, 0, 65536, 0, 0, 0, 65536)
    ramp = bytes(range(256))
    lut = (
        b"mft1" + bytes(4) + bytes((4, 3, grid, 0)) + identity
        + ramp * 4 + bytes(table) + ramp * 3
    )  # fmt: skip
    return _profile(
        b"scnr",
        b"CMYK",
        b"Lab ",
        [
            (b"desc", _text_description("Lector-PDF plain CMYK")),
            (b"cprt", b"text" + bytes(4) + b"No copyright, use freely\0"),
            (b"wtpt", _xyz(0.9642, 1.0, 0.8249)),
            (b"A2B0", lut),
        ],
    )


# ---- optional content (layers) -----------------------------------------------


def _optional_content(doc) -> None:
    catalog = doc.pdf_catalog()
    kind, text, holder = _resolved(doc, catalog, "OCProperties")
    if kind != "dict":
        return
    if holder is None:
        holder, prefix = catalog, "OCProperties/"
    else:
        prefix = ""
    listed = re.search(r"/OCGs\s*\[(.*?)\]", text, re.S)
    groups = re.findall(r"(\d+)\s+0\s+R", listed.group(1)) if listed else []
    configs = [(holder, prefix + "D")]
    configs_kind, configs_text, configs_xref = _resolved(doc, holder, prefix + "Configs")
    if configs_kind == "array":
        for ref in re.findall(r"(\d+)\s+0\s+R", configs_text):
            configs.append((int(ref), ""))
    for number, (owner, path) in enumerate(configs):
        key = (path + "/") if path else ""
        config_kind, config, config_xref = (
            _resolved(doc, owner, path)
            if path
            else ("dict", doc.xref_object(owner, compressed=True), owner)
        )
        if config_kind != "dict":
            continue
        if config_xref is not None and path:
            owner, key = config_xref, ""
        doc.xref_set_key(owner, key + "AS", "null")
        if "/Name" not in config:
            doc.xref_set_key(owner, key + "Name", f"(Capas {number + 1})" if number else "(Capas)")
        order = re.search(r"/Order\s*\[(.*)\]", config, re.S)
        if order:
            listed = set(re.findall(r"(\d+)\s+0\s+R", order.group(1)))
            absent = [ref for ref in groups if ref not in listed]
            if absent:
                inside = order.group(1).strip()
                doc.xref_set_key(
                    owner,
                    key + "Order",
                    "[" + inside + " " + " ".join(f"{ref} 0 R" for ref in absent) + "]",
                )


# ---- metadata ----------------------------------------------------------------


def _pdf_date(text: str) -> datetime | None:
    found = re.match(
        r"D:(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?(?:([Zz+\-])(\d{2})?'?(\d{2})?'?)?",
        text.strip(),
    )
    if not found:
        return None
    year, month, day, hour, minute, second, sign, zone_h, zone_m = found.groups()
    try:
        moment = datetime(
            int(year),
            int(month or 1),
            int(day or 1),
            int(hour or 0),
            int(minute or 0),
            int(second or 0),
        )
    except ValueError:
        return None
    if sign in ("+", "-"):
        shift = timedelta(hours=int(zone_h or 0), minutes=int(zone_m or 0))
        moment = moment.replace(tzinfo=timezone(shift if sign == "+" else -shift))
    elif sign in ("Z", "z"):
        moment = moment.replace(tzinfo=UTC)
    return moment


def _xml_escaped(text: str) -> str:
    text = "".join(letter for letter in text if letter in "\t\n\r" or ord(letter) >= 32)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def xmp(information: dict) -> str:
    """The XML metadata of a PDF/A-2b document, agreeing with ``information``
    (PyMuPDF's metadata keys)."""
    parts = [
        f'<rdf:Description rdf:about="" xmlns:pdfaid="http://www.aiim.org/pdfa/ns/id/">'
        f"<pdfaid:part>{PART}</pdfaid:part><pdfaid:conformance>{CONFORMANCE}</pdfaid:conformance>"
        f"</rdf:Description>"
    ]
    dc = []
    if information.get("title"):
        dc.append(
            '<dc:title><rdf:Alt><rdf:li xml:lang="x-default">'
            f"{_xml_escaped(information['title'])}</rdf:li></rdf:Alt></dc:title>"
        )
    if information.get("author"):
        dc.append(
            f"<dc:creator><rdf:Seq><rdf:li>{_xml_escaped(information['author'])}"
            "</rdf:li></rdf:Seq></dc:creator>"
        )
    if information.get("subject"):
        dc.append(
            '<dc:description><rdf:Alt><rdf:li xml:lang="x-default">'
            f"{_xml_escaped(information['subject'])}</rdf:li></rdf:Alt></dc:description>"
        )
    if dc:
        parts.append(
            '<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/">'
            + "".join(dc)
            + "</rdf:Description>"
        )
    pdf = []
    if information.get("producer"):
        pdf.append(f"<pdf:Producer>{_xml_escaped(information['producer'])}</pdf:Producer>")
    if information.get("keywords"):
        pdf.append(f"<pdf:Keywords>{_xml_escaped(information['keywords'])}</pdf:Keywords>")
    if pdf:
        parts.append(
            '<rdf:Description rdf:about="" xmlns:pdf="http://ns.adobe.com/pdf/1.3/">'
            + "".join(pdf)
            + "</rdf:Description>"
        )
    tool = []
    if information.get("creator"):
        tool.append(f"<xmp:CreatorTool>{_xml_escaped(information['creator'])}</xmp:CreatorTool>")
    for key, tag in (("creationDate", "CreateDate"), ("modDate", "ModifyDate")):
        moment = _pdf_date(information.get(key) or "")
        if moment is not None:
            tool.append(f"<xmp:{tag}>{moment.isoformat()}</xmp:{tag}>")
    if tool:
        parts.append(
            '<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/">'
            + "".join(tool)
            + "</rdf:Description>"
        )
    return (
        f'<?xpacket begin="﻿" id="{_XMP_ID}"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        + "\n".join(parts)
        + "\n</rdf:RDF>\n</x:xmpmeta>\n"
        + " " * 2000  # room to grow, as the XMP specification suggests
        + '\n<?xpacket end="w"?>'
    )


_INFORMATION_KEYS = ("title", "author", "subject", "keywords", "creator", "producer")


def _metadata(doc, keep_information: bool, claim: bool) -> None:
    information = dict(doc.metadata or {}) if keep_information else {}
    kept = {key: (information.get(key) or "").strip() for key in _INFORMATION_KEYS}
    for key in ("creationDate", "modDate"):
        value = (information.get(key) or "").strip()
        kept[key] = value if _pdf_date(value) is not None else ""
    doc.set_metadata({key: value for key, value in kept.items() if value})
    doc.del_xml_metadata()
    if claim:
        doc.set_xml_metadata(xmp(kept))


def _box(shape) -> tuple[float, float, float, float]:
    import pymupdf

    box = pymupdf.Rect(shape.bbox)
    return box.x0, box.y0, box.x1, box.y1
