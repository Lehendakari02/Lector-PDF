"""Tests for scanning (``app.core.scanner`` and the Windows bridge ``wia``).

No scanner is needed: the made-up scanner of ``PAPIRO_PDF_TEST_SCANNER``
gives pictures from a folder. The bridge to Windows is tried on Windows
with an object every Windows has (``Scripting.Dictionary``).
"""

import sys

import pymupdf
import pytest

from app.core import scanner, wia
from app.core.scanner import ScanError, ScannedPage

windows = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")


def text_page(angle: float = 0.0, dpi: int = 100, blank: bool = False):
    """A scanned-looking page of text, turned ``angle`` degrees."""
    doc = pymupdf.open()
    page = doc.new_page()
    if not blank:
        for line in range(36):
            page.insert_text(
                (60, 70 + line * 19),
                f"Artículo {line}. El contrato se firma en Madrid por las dos partes.",
                fontsize=10,
            )
    out = pymupdf.open()
    sheet = out.new_page(width=595, height=842)
    sheet.draw_rect(sheet.rect, color=None, fill=(1, 1, 1))
    sheet.show_pdf_page(sheet.rect, doc, 0, rotate=angle)
    return sheet.get_pixmap(dpi=dpi)


@pytest.fixture
def feeder(tmp_path, monkeypatch):
    """A made-up scanner with three sheets: straight, crooked and blank."""
    folder = tmp_path / "hojas"
    folder.mkdir()
    text_page(0).save(folder / "1.png")
    text_page(2).save(folder / "2.png")
    text_page(blank=True).save(folder / "3.png")
    monkeypatch.setenv(scanner.TEST_SCANNER, str(folder))
    monkeypatch.setattr(scanner, "_test_glass_next", 0)
    return folder


# ---- straightening and blank sides ----


@pytest.mark.parametrize("angle", [2, -3, 1])
def test_a_crooked_sheet_is_measured_and_straightened(angle):
    pix = text_page(angle)
    found = scanner.slant(pix)
    assert found == pytest.approx(-angle, abs=0.2)
    straight = scanner.straightened(pix, found)
    assert abs(scanner.slant(straight)) < scanner.LEAST_SLANT
    # It keeps nearly all the page: only a strip of margin goes.
    assert straight.width > pix.width * 0.9 and straight.height > pix.height * 0.9


def test_a_straight_sheet_and_a_blank_one_are_left_as_they_are():
    assert scanner.slant(text_page(0)) == 0.0
    blank = text_page(blank=True)
    assert scanner.slant(blank) == 0.0
    assert scanner.straightened(blank, 0.1) is blank


def test_a_picture_without_lines_is_not_turned():
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_circle((300, 400), 150, color=(0, 0, 0), fill=(0.2, 0.2, 0.2))
    assert abs(scanner.slant(page.get_pixmap(dpi=72))) < scanner.LEAST_SLANT


def test_blank_sides_are_told_apart_even_with_dark_edges():
    assert scanner.is_blank(text_page(blank=True))
    assert not scanner.is_blank(text_page(0))
    # A white side with the shadow of the sheet's edge is still blank.
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(0, 0, 595, 12), color=None, fill=(0, 0, 0))
    page.draw_rect(pymupdf.Rect(0, 0, 10, 842), color=None, fill=(0.1, 0.1, 0.1))
    assert scanner.is_blank(page.get_pixmap(dpi=72))
    # A side with only a short line written on it is not.
    page = doc.new_page()
    page.insert_text((200, 400), "Recibido el 3 de marzo", fontsize=14)
    assert not scanner.is_blank(page.get_pixmap(dpi=100))


def test_a_page_is_made_ready_with_the_size_of_its_paper(tmp_path):
    raw = tmp_path / "hoja-0001.png"
    text_page(2, dpi=150).save(raw)
    ready = scanner.make_ready(raw, scanner.DOCUMENT, 150)
    assert ready.path.exists() and ready.path.suffix == ".jpg"
    assert ready.slant == pytest.approx(-2, abs=0.2)
    # An A4 sheet read at 150 ppp, also after straightening.
    assert ready.width == pytest.approx(595, abs=1) and ready.height == pytest.approx(842, abs=1)
    bw = scanner.make_ready(raw, scanner.BLACK_WHITE, 150, straighten=False)
    assert bw.path.suffix == ".png" and bw.slant == 0
    assert bw.width == pytest.approx(595, abs=1)
    blank = tmp_path / "hoja-0002.png"
    text_page(blank=True).save(blank)
    assert scanner.make_ready(blank, skip_blank=True) is None
    assert scanner.make_ready(blank, skip_blank=False) is not None


def test_a_picture_that_cannot_be_read_says_so(tmp_path):
    broken = tmp_path / "hoja.png"
    broken.write_bytes(b"not a picture")
    with pytest.raises(ScanError) as caught:
        scanner.make_ready(broken)
    assert caught.value.reason == scanner.OTHER


def test_the_pdf_has_one_page_per_side_with_its_size(tmp_path):
    pages = []
    for number in range(3):
        raw = tmp_path / f"hoja-{number}.png"
        text_page(number, dpi=100).save(raw)
        pages.append(scanner.make_ready(raw, scanner.GRAY, 100))
    target = scanner.write_pdf(pages, tmp_path / "Escaneado.pdf")
    with pymupdf.open(target) as doc:
        assert doc.page_count == 3
        assert doc[0].rect.width == pytest.approx(pages[0].width, abs=0.5)
        assert doc[0].get_images()
    assert not list(tmp_path.glob(".*.tmp"))


def test_writing_the_pdf_can_be_stopped(tmp_path):
    raw = tmp_path / "hoja.png"
    text_page().save(raw)
    page = scanner.make_ready(raw)
    with pytest.raises(ScanError):
        scanner.write_pdf([page, page], tmp_path / "x.pdf", lambda done, total: done < 1)
    assert not (tmp_path / "x.pdf").exists()


# ---- the made-up scanner ----


def test_the_feeder_gives_every_sheet_and_the_glass_one(feeder, tmp_path):
    assert scanner.is_available()
    (found,) = scanner.scanners()
    assert found.id == scanner.TEST_SCANNER_ID and found.sources == scanner.SOURCES
    read = []
    count = scanner.scan(found.id, scanner.FEEDER, "documento", 200, tmp_path / "a", read.append)
    assert count == 3 and len(read) == 3 and all(path.exists() for path in read)
    read.clear()
    scanner.scan(found.id, scanner.GLASS, scanner.DOCUMENT, 200, tmp_path / "a", read.append)
    scanner.scan(found.id, scanner.GLASS, scanner.DOCUMENT, 200, tmp_path / "a", read.append)
    assert len(read) == 2 and read[0] != read[1], "the glass gives one sheet each time"


def test_answering_false_stops_the_feeder(feeder, tmp_path):
    read = []

    def keep(path):
        read.append(path)
        return False

    assert scanner.scan(scanner.TEST_SCANNER_ID, scanner.FEEDER, "gris", 200, tmp_path, keep) == 1


def test_an_empty_feeder_and_a_busy_scanner_say_why(feeder, tmp_path):
    for picture in feeder.iterdir():
        picture.unlink()
    with pytest.raises(ScanError) as caught:
        scanner.scan(scanner.TEST_SCANNER_ID, scanner.FEEDER, "gris", 200, tmp_path, print)
    assert caught.value.reason == scanner.NO_PAPER
    (feeder / "ocupado").touch()
    with pytest.raises(ScanError) as caught:
        scanner.scan(scanner.TEST_SCANNER_ID, scanner.GLASS, "gris", 200, tmp_path, print)
    assert caught.value.reason == scanner.BUSY


# ---- what Windows answers ----


def test_the_codes_of_windows_become_reasons():
    assert scanner._error(wia.ComError(wia.PAPER_JAM)).reason == scanner.JAMMED
    assert scanner._error(wia.ComError(wia.PAPER_EMPTY)).reason == scanner.NO_PAPER
    assert scanner._error(wia.ComError(wia.BUSY), 2).pages == 2
    assert scanner._error(wia.ComError(wia.NOT_REGISTERED)).reason == scanner.NOT_AVAILABLE
    assert scanner._error(wia.ComError(-2147024891)).reason == scanner.OTHER  # access denied
    assert scanner._error(OSError("x")).reason == scanner.OTHER
    assert wia.ComError(-2145320957).code == wia.PAPER_EMPTY, "negative codes are read right"


def test_the_sources_offered_are_the_ones_the_scanner_has():
    assert scanner._sources_of(0) == scanner.SOURCES
    assert scanner._sources_of(wia.FLATBED) == (scanner.GLASS,)
    assert scanner._sources_of(wia.FLATBED | wia.FEEDER) == (scanner.GLASS, scanner.FEEDER)
    assert scanner._sources_of(wia.FEEDER | wia.DUPLEX) == (scanner.FEEDER, scanner.BOTH_SIDES)


@pytest.mark.skipif(sys.platform == "win32", reason="checks the answer outside Windows")
def test_without_a_way_to_scan_it_says_so_instead_of_failing_badly(monkeypatch):
    # A Mac, or a Linux without SANE.
    monkeypatch.delenv(scanner.TEST_SCANNER, raising=False)
    monkeypatch.setattr(scanner.sane, "is_available", lambda: False)
    monkeypatch.setattr(scanner.mac_scanner, "is_available", lambda: False)
    assert not scanner.is_available()
    with pytest.raises(ScanError) as caught:
        scanner.scanners()
    assert caught.value.reason == scanner.NOT_AVAILABLE
    with pytest.raises(wia.ComError):
        wia.create("WIA.DeviceManager")


@windows
def test_the_bridge_speaks_to_a_windows_object():
    with wia.com_thread():
        dictionary = wia.create("Scripting.Dictionary")
        dictionary.call("Add", "dni", "12345678Z")
        dictionary.call("Add", "paginas", 7)
        dictionary.call("Add", "firmado", True)
        dictionary.call("Add", "precio", 2.5)
        assert dictionary.get("Count") == 4
        assert dictionary.get("Item", "dni") == "12345678Z"
        assert dictionary.get("Item", "paginas") == 7
        assert dictionary.get("Item", "firmado") is True
        assert dictionary.get("Item", "precio") == 2.5
        assert dictionary.call("Exists", "nombre") is False
        dictionary.put("Item", "Ana", "nombre")
        assert dictionary.get("Item", "nombre") == "Ana"
        other = wia.create("Scripting.Dictionary")
        dictionary.call("Add", "otro", other)
        other.call("Add", "a", 1)
        assert dictionary.get("Item", "otro").get("Count") == 1, "objects go in and come out"
        with pytest.raises(wia.ComError):
            dictionary.call("Add", "dni", "repetido")  # Windows says the key is taken
        with pytest.raises(wia.ComError):
            dictionary.call("NoExiste")
        with pytest.raises(wia.ComError) as caught:
            wia.create("Lector.NoExiste")
        assert caught.value.code == wia.INVALID_PROGID


@windows
def test_objects_kept_after_com_is_closed_do_not_crash():
    kept = []
    with pytest.raises(wia.ComError), wia.com_thread():
        kept.append(wia.create("Scripting.Dictionary"))
        kept[0].call("NoExiste")  # its error keeps the object in its traceback
    with pytest.raises(wia.ComError):
        kept[0].get("Count")  # let go of when COM closed: says so, no crash
    kept.clear()
    import gc

    gc.collect()


@windows
def test_looking_for_scanners_on_windows_never_breaks(monkeypatch):
    monkeypatch.delenv(scanner.TEST_SCANNER, raising=False)
    try:
        found = scanner.scanners()  # GitHub's Windows has none (or no WIA at all)
    except ScanError as error:
        assert error.reason in (scanner.NOT_AVAILABLE, scanner.OTHER, scanner.OFF)
    else:
        assert all(isinstance(item, scanner.Scanner) for item in found)


def test_scanned_page_keeps_its_facts(tmp_path):
    page = ScannedPage(tmp_path / "a.jpg", 595.0, 842.0, 1.5)
    assert page.slant == 1.5


def test_specks_of_dust_do_not_make_a_side_written():
    pix = text_page(blank=True, dpi=72)
    for spot in range(0, 400):  # lone dark dots spread over the page
        pix.set_pixel(60 + (spot * 37) % 470, 60 + (spot * 53) % 700, (0, 0, 0))
    assert scanner.is_blank(pix)
