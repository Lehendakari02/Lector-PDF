"""Scanning from a scanner or a multifunction printer, to a PDF.

The scanner is reached through WIA, the scanning part of Windows
(``app.core.wia``), on Linux through SANE (``app.core.sane``) and on the Mac
through ImageCaptureCore (``app.core.mac_scanner``), task 7.8.
Sheets come from the glass (one at a time) or from the feeder (all the
sheets in it, one side or both). Each page the scanner gives is then made
ready here:

1. **Straightened**: a sheet put on slightly crooked gives slanted lines.
   The slant is measured in a small copy (the angle at which the dark dots
   fall into the clearest rows, as the lines of a text do) and the page is
   turned back by it (``fz_warp_pixmap``, as «De foto a PDF» does).
2. **Cleaned** with the look chosen (the same looks as «De foto a PDF»:
   white paper and dark letters, grey, black and white, or as it came).
3. **Blank sides left out** (if wanted): the backs of single-sided sheets
   when scanning both sides.

The pages become a PDF (``write_pdf``), each page as large as the paper
was, since the scanner says how many dots per inch it read.

For the tests (and to try the window without a scanner) a made-up scanner
can be used: ``PAPIRO_PDF_TEST_SCANNER`` names a folder of pictures, which
the made-up scanner gives as its pages (the feeder, all of them; the glass,
the next one each time).

Everything here works on PyMuPDF pixmaps, never Qt (``app.core`` rule).
"""

import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from app.core import mac_scanner, photo_scan, sane, wia
from app.core.photo_scan import BLACK_WHITE, DOCUMENT, GRAY, LOOKS, PHOTO

# Where the sheets come from.
GLASS = "cristal"
FEEDER = "alimentador"
BOTH_SIDES = "doble_cara"
SOURCES = (GLASS, FEEDER, BOTH_SIDES)
_WIA_SOURCE = {GLASS: wia.FLATBED, FEEDER: wia.FEEDER, BOTH_SIDES: wia.FEEDER | wia.DUPLEX}
_SANE_SOURCE = {GLASS: sane.FLATBED, FEEDER: sane.FEEDER, BOTH_SIDES: sane.FEEDER | sane.DUPLEX}
# SANE is the way on Linux (and the BSDs); never on Windows or the Mac.
USES_SANE = sys.platform not in ("win32", "darwin")
ON_A_MAC = sys.platform == "darwin"
_MAC_SOURCE = {
    GLASS: mac_scanner.FLATBED,
    FEEDER: mac_scanner.FEEDER,
    BOTH_SIDES: mac_scanner.FEEDER | mac_scanner.DUPLEX,
}

NORMAL_DPI = 200  # enough to read and to recognise the text, and small
HIGH_DPI = 300  # for small print
DPIS = (NORMAL_DPI, HIGH_DPI)

TEST_SCANNER = "PAPIRO_PDF_TEST_SCANNER"  # a folder of pictures (see above)
TEST_SCANNER_ID = "prueba"

# Why a scan failed, for the window to say it in words.
NOT_AVAILABLE = "no_disponible"  # no WIA in this Windows, no SANE in this Linux
NO_SCANNER = "no_esta"  # the scanner chosen is not connected now
NO_PAPER = "sin_papel"
JAMMED = "atasco"
BUSY = "ocupado"  # another program is using it
NEEDS_HAND = "atencion"  # cover open, lamp off, paper problem...
WARMING_UP = "calentando"
OFF = "apagado"  # off or not answering
OTHER = "otro"

_REASONS = {
    wia.PAPER_EMPTY: NO_PAPER,
    wia.PAPER_JAM: JAMMED,
    wia.PAPER_PROBLEM: NEEDS_HAND,
    wia.USER_INTERVENTION: NEEDS_HAND,
    wia.COVER_OPEN: NEEDS_HAND,
    wia.LAMP_OFF: NEEDS_HAND,
    wia.BUSY: BUSY,
    wia.DEVICE_LOCKED: BUSY,
    wia.WARMING_UP: WARMING_UP,
    wia.OFFLINE: OFF,
    wia.DEVICE_COMMUNICATION: OFF,
    wia.NO_DEVICE: NO_SCANNER,
    wia.NOT_REGISTERED: NOT_AVAILABLE,
    wia.INVALID_PROGID: NOT_AVAILABLE,
    wia.SERVICE_STOPPED: NOT_AVAILABLE,
}
# What the Mac was doing when it failed (its error codes are not documented).
_MAC_STEPS = {"missing": NO_SCANNER, "open": OFF, "main": OTHER}
_SANE_REASONS = {
    sane.NO_DOCS: NO_PAPER,
    sane.JAMMED: JAMMED,
    sane.COVER_OPEN: NEEDS_HAND,
    sane.DEVICE_BUSY: BUSY,
    sane.HW_LOCKED: BUSY,
    sane.WARMING_UP: WARMING_UP,
    sane.IO_ERROR: OFF,
    sane.NOT_FOUND: NO_SCANNER,
    sane.INVAL: NO_SCANNER,  # what sane_open says of a scanner no longer there
    sane.UNSUPPORTED: NOT_AVAILABLE,
}

MOST_SLANT = 5.0  # degrees: a sheet more crooked than this is not guessed at
LEAST_SLANT = 0.25  # less than this is left as it is
SLANT_SIDE = 700  # the slant is measured in a copy this long
BLANK_SHARE = 0.0003  # fewer dark dots than this share: a blank side
BLANK_LEVEL = 150  # darker than this is a dark dot (on a 0-255 grey)
BLANK_EDGE = 0.04  # the edges of the page do not count (shadows of the sheet)


class ScanError(Exception):
    """The scanner could not scan. ``reason`` is one of the reasons above;
    ``pages`` the pages read before it failed (they are kept)."""

    def __init__(self, reason: str, details: str = "", pages: int = 0) -> None:
        self.reason = reason
        self.pages = pages
        super().__init__(details or reason)


@dataclass(frozen=True)
class Scanner:
    """A scanner Windows knows."""

    id: str
    name: str
    sources: tuple[str, ...]  # the sources it has, from SOURCES


@dataclass(frozen=True)
class ScannedPage:
    """A page made ready: a picture file and the paper's size in points."""

    path: Path
    width: float
    height: float
    slant: float = 0.0  # degrees it was turned back


def _test_folder() -> Path | None:
    folder = os.environ.get(TEST_SCANNER)
    return Path(folder) if folder else None


def is_available() -> bool:
    """Scanning can be tried here (Windows, a Linux with SANE, or the
    made-up scanner)."""
    if _test_folder() is not None:
        return True
    if ON_A_MAC:
        return mac_scanner.is_available()
    return sane.is_available() if USES_SANE else wia.is_available()


def _sources_of(capabilities: int) -> tuple[str, ...]:
    """The sources from what the scanner has (``wia`` and ``sane`` give it
    with the same values)."""
    if not capabilities:
        return SOURCES  # not known: all of them are offered
    sources = []
    if capabilities & wia.FLATBED:
        sources.append(GLASS)
    if capabilities & wia.FEEDER:
        sources.append(FEEDER)
        if capabilities & wia.DUPLEX:
            sources.append(BOTH_SIDES)
    return tuple(sources) or (GLASS,)


def _error(error: Exception, pages: int = 0) -> ScanError:
    if isinstance(error, ScanError):
        return error
    if isinstance(error, wia.ComError):
        return ScanError(_REASONS.get(error.code, OTHER), str(error), pages)
    if isinstance(error, mac_scanner.MacScanError):
        return ScanError(_MAC_STEPS.get(error.step, OTHER), str(error), pages)
    if isinstance(error, sane.SaneError):
        reason = _SANE_REASONS.get(error.status, OTHER)
        if reason == NO_PAPER and pages:
            reason = OTHER  # the feeder emptied is the normal end, so this is something else
        return ScanError(reason, str(error), pages)
    return ScanError(OTHER, f"{type(error).__name__}: {error}", pages)


def scanners() -> list[Scanner]:
    """The scanners connected now. May take some seconds (a scanner on the
    network is asked too): call it away from the window's thread. Raises
    ScanError (NOT_AVAILABLE when this system cannot scan)."""
    folder = _test_folder()
    if folder is not None:
        return [Scanner(TEST_SCANNER_ID, "Escáner de prueba", SOURCES)]
    if ON_A_MAC:
        if not mac_scanner.is_available():
            raise ScanError(NOT_AVAILABLE, "scanning needs ImageCaptureCore")
        try:
            found = mac_scanner.scanners()
        except Exception as error:
            raise _error(error) from error
        return [Scanner(device, name, _sources_of(kinds)) for device, name, kinds in found]
    if USES_SANE:
        if not sane.is_available():
            raise ScanError(NOT_AVAILABLE, "scanning needs SANE (libsane)")
        try:
            found = sane.scanners()
        except Exception as error:
            raise _error(error) from error
        return [Scanner(device, name, _sources_of(kinds)) for device, name, kinds in found]
    if not wia.is_available():
        raise ScanError(NOT_AVAILABLE, "scanning needs Windows")
    try:
        with wia.com_thread():
            found = wia.scanners()
    except Exception as error:
        raise _error(error) from error
    return [Scanner(device, name, _sources_of(kinds)) for device, name, kinds in found]


_test_glass_next = 0  # the picture the made-up scanner's glass gives next


def scan(scanner_id: str, source: str, look: str, dpi: int, folder: Path, page_read) -> int:
    """Scan into ``folder``: from the glass one sheet, from the feeder every
    sheet in it. Each page, as the scanner gave it, is saved there and passed
    to ``page_read(path)``; when that answers False no more sheets are read.
    Returns how many pages were read. Slow (seconds a sheet): call it away
    from the window's thread. Raises ScanError."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    gray = look in (GRAY, BLACK_WHITE)
    test_folder = _test_folder()
    if scanner_id == TEST_SCANNER_ID and test_folder is not None:
        return _test_scan(test_folder, source, folder, page_read)
    pages = 0
    numbers = iter(range(1, 100000))

    def save(image) -> bool:
        nonlocal pages
        path = _free(folder, next(numbers), wia.extension_of(image))
        image.call("SaveFile", str(path))
        pages += 1
        return page_read(path) is not False

    def save_pixmap(pix) -> bool:
        nonlocal pages
        path = _free(folder, next(numbers), "png")
        pix.save(str(path))
        pages += 1
        return page_read(path) is not False

    def save_mac_file(path: Path, read_at: int) -> bool:
        nonlocal pages
        if read_at and read_at != dpi:  # as asked, so the paper keeps its size
            _resize_file(path, read_at, dpi)
        pages += 1
        return page_read(path) is not False

    try:
        if ON_A_MAC:
            mac_scanner.scan(
                scanner_id,
                _MAC_SOURCE.get(source, mac_scanner.FLATBED),
                gray,
                dpi,
                folder,
                save_mac_file,
            )
            return pages
        if USES_SANE:
            sane.scan(scanner_id, _SANE_SOURCE.get(source, sane.FLATBED), gray, dpi, save_pixmap)
            return pages
        with wia.com_thread():
            wia.scan(scanner_id, _WIA_SOURCE.get(source, wia.FLATBED), gray, dpi, save)
    except Exception as error:
        raise _error(error, pages) from error
    return pages


def _resize_file(path: Path, read_at: int, dpi: int) -> None:
    import pymupdf

    pix = pymupdf.Pixmap(str(path))
    width = max(1, round(pix.width * dpi / read_at))
    height = max(1, round(pix.height * dpi / read_at))
    resized = pymupdf.Pixmap(pix, width, height, None)
    resized.set_dpi(dpi, dpi)
    resized.save(str(path))


def _free(folder: Path, number: int, extension: str) -> Path:
    path = folder / f"hoja-{number:04d}.{extension}"
    while path.exists():  # WIA does not write over a file
        number += 1
        path = folder / f"hoja-{number:04d}.{extension}"
    return path


def _test_scan(pictures: Path, source: str, folder: Path, page_read) -> int:
    global _test_glass_next
    found = sorted(path for path in pictures.iterdir() if photo_scan.is_photo(path))
    if (pictures / "ocupado").exists():
        raise ScanError(BUSY, "the test scanner is busy")
    if source == GLASS:
        if not found:
            raise ScanError(NO_PAPER, "no pictures")
        found = [found[_test_glass_next % len(found)]]
        _test_glass_next += 1
    elif not found:
        raise ScanError(NO_PAPER, "the test feeder is empty")
    pages = 0
    for number, picture in enumerate(found, start=1):
        path = _free(folder, number, picture.suffix.lstrip(".").lower())
        path.write_bytes(picture.read_bytes())
        pages += 1
        if page_read(path) is False:
            break
    return pages


# ---- making each page ready -----------------------------------------------


def _gray_copy(pix, longest: int):
    """A small grey copy of ``pix``: (levels, width, height)."""
    import pymupdf

    gray = pymupdf.Pixmap(pymupdf.csGRAY, pix) if pix.n - pix.alpha != 1 else pix
    if gray.alpha:
        gray = pymupdf.Pixmap(gray, 0)
    shrink = 0
    while max(gray.width, gray.height) >> (shrink + 1) >= longest:
        shrink += 1
    if shrink:
        gray = pymupdf.Pixmap(gray, 0)  # a copy that can be shrunk
        gray.shrink(shrink)
    return gray.samples, gray.width, gray.height, gray.stride


def _dark_dots(pix, longest: int = SLANT_SIDE) -> tuple[list[tuple[int, int]], int, int]:
    """The dark dots of a small copy, as (x, y), without the edges."""
    samples, width, height, stride = _gray_copy(pix, longest)
    left, right = int(width * BLANK_EDGE), width - int(width * BLANK_EDGE)
    top, bottom = int(height * BLANK_EDGE), height - int(height * BLANK_EDGE)
    dots = []
    for y in range(top, bottom):
        row = samples[y * stride + left : y * stride + right]
        dots.extend((left + x, y) for x, level in enumerate(row) if level < BLANK_LEVEL)
    return dots, width, height


def _row_score(dots, angle: float, height: int) -> float:
    """How clearly the dots fall into rows when the page is turned back by
    ``angle`` degrees: the sum of the squares of the rows' counts."""
    slope = math.tan(math.radians(angle))
    rows: dict[int, int] = {}
    for x, y in dots:
        row = int(y - x * slope)
        rows[row] = rows.get(row, 0) + 1
    return float(sum(count * count for count in rows.values()))


def slant(pix) -> float:
    """How many degrees the lines of the page go down to the right (minus:
    up); 0 when there are too few dark dots to know or it is not a text."""
    dots, width, height = _dark_dots(pix)
    if len(dots) < 200:
        return 0.0
    if len(dots) > 40000:  # enough to measure, and quicker
        dots = dots[:: len(dots) // 40000 + 1]

    def best(angles):
        return max(angles, key=lambda angle: _row_score(dots, angle, height))

    rough = best([step / 2 for step in range(int(-MOST_SLANT * 2), int(MOST_SLANT * 2) + 1)])
    fine = best([rough + step / 10 for step in range(-5, 6)])
    straight = _row_score(dots, 0.0, height)
    if _row_score(dots, fine, height) < straight * 1.02:
        return 0.0  # no clear rows: not a text, or already straight
    return fine


def straightened(pix, angle: float):
    """The page turned back by ``angle`` degrees (as ``slant`` gives it),
    keeping the part of the page that stays inside: the edges lose a few
    millimetres, where there is only margin."""
    if abs(angle) < LEAST_SLANT:
        return pix
    width, height = pix.width, pix.height
    turn = math.radians(angle)
    cos, sin = math.cos(turn), abs(math.sin(turn))
    keep = min(1 / (cos + height / width * sin), 1 / (cos + width / height * sin))
    half_w, half_h = width * keep / 2, height * keep / 2
    middle_x, middle_y = width / 2, height / 2
    turn_cos, turn_sin = math.cos(turn), math.sin(turn)

    def point(x: float, y: float) -> tuple[float, float]:
        # A corner of the rectangle turned by the slant, in the page.
        return (middle_x + x * turn_cos - y * turn_sin, middle_y + x * turn_sin + y * turn_cos)

    corners = [point(-half_w, -half_h), point(half_w, -half_h), point(half_w, half_h)]
    corners.append(point(-half_w, half_h))
    import pymupdf

    quad = pymupdf.mupdf.fz_make_quad(*(value for corner in corners for value in corner))
    out = pymupdf.Pixmap(
        pymupdf.mupdf.fz_warp_pixmap(pix.this, quad, round(width * keep), round(height * keep))
    )
    if out.alpha:
        out = pymupdf.Pixmap(out, 0)
    if hasattr(pix, "xres") and pix.xres:
        out.set_dpi(pix.xres, pix.yres)
    return out


def is_blank(pix) -> bool:
    """A side with (almost) nothing on it. A lone dark dot (dust, a speck of
    the glass) does not count: only dots with a dark one beside them."""
    samples, width, height, stride = _gray_copy(pix, SLANT_SIDE)
    left, right = int(width * BLANK_EDGE), width - int(width * BLANK_EDGE)
    top, bottom = int(height * BLANK_EDGE), height - int(height * BLANK_EDGE)
    to_marks = bytes(35 if level < BLANK_LEVEL else 46 for level in range(256))  # "#" or "."
    dark = 0
    for y in range(top, bottom):
        marks = samples[y * stride + left : y * stride + right].translate(to_marks)
        if b"##" in marks:
            dark += sum(len(run) for run in marks.split(b".") if len(run) > 1)
    total = max(1, (right - left) * (bottom - top))
    return dark / total < BLANK_SHARE


def open_page(path):
    """The page the scanner gave, as an RGB pixmap."""
    import pymupdf

    try:
        pix = pymupdf.Pixmap(str(path))
    except Exception as error:
        raise ScanError(OTHER, f"{Path(path).name} cannot be read: {error}") from error
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)
    if pix.colorspace is None or pix.colorspace.n != 3:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return pix


def make_ready(
    path,
    look: str = DOCUMENT,
    dpi: int = NORMAL_DPI,
    straighten: bool = True,
    skip_blank: bool = False,
) -> ScannedPage | None:
    """Make the page the scanner gave at ``path`` ready: straightened and
    cleaned, saved beside it as «…-lista.jpg» (or .png). None when it is a
    blank side and ``skip_blank``. Raises ScanError."""
    path = Path(path)
    if look not in LOOKS:
        look = DOCUMENT
    pix = open_page(path)
    if skip_blank and is_blank(pix):
        return None
    # The page keeps the size of the paper read, also when straightening
    # trims a strip of its edges.
    width, height = pix.width, pix.height
    angle = slant(pix) if straighten else 0.0
    if abs(angle) >= LEAST_SLANT:
        pix = straightened(pix, angle)
    else:
        angle = 0.0
    if look != PHOTO:
        pix = photo_scan.clean(pix, look)
    ready = path.with_name(f"{path.stem}-lista.{'png' if look == BLACK_WHITE else 'jpg'}")
    ready.write_bytes(photo_scan.picture_bytes(pix, look))
    dots = dpi if dpi > 0 else NORMAL_DPI
    return ScannedPage(ready, width * 72 / dots, height * 72 / dots, angle)


def write_pdf(pages: list[ScannedPage], target: Path, progress=None) -> Path:
    """Make a PDF at ``target`` with ``pages``, each as large as its paper.
    ``progress(done, total)`` may return False to stop. Written beside its
    place and then put there. Raises ScanError."""
    import pymupdf

    target = Path(target)
    doc = pymupdf.open()
    try:
        for done, page in enumerate(pages):
            if progress is not None and progress(done, len(pages)) is False:
                raise ScanError(OTHER, "stopped")
            new = doc.new_page(width=page.width, height=page.height)
            new.insert_image(new.rect, filename=str(page.path))
        doc.set_metadata({"creator": "Papiro PDF", "producer": "Papiro PDF"})
        temporary = target.with_name(f".{target.name}.tmp")
        try:
            doc.save(temporary, garbage=3, deflate=True)
            os.replace(temporary, target)
        except Exception as error:
            temporary.unlink(missing_ok=True)
            raise ScanError(OTHER, f"{target.name} cannot be written: {error}") from error
    finally:
        doc.close()
    if progress is not None:
        progress(len(pages), len(pages))
    return target
