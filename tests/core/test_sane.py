"""Tests for the bridge to SANE, the scanners of Linux (``app.core.sane``).

The pieces that only read the scanner's answers are tried everywhere. The
whole scan is tried on Linux with the made-up scanner SANE itself brings
("test", in the package ``libsane1``): a grid on the glass and ten sheets in
its feeder, set up with a ``test.conf`` of our own.
"""

import sys
from pathlib import Path

import pymupdf
import pytest

from app.core import sane, scanner
from app.core.sane import DUPLEX, FEEDER, FLATBED
from app.core.scanner import ScanError

needs_sane = pytest.mark.skipif(
    not sys.platform.startswith("linux") or not sane.is_available(),
    reason="needs SANE (Linux with libsane1)",
)


def test_the_sources_of_each_driver_are_understood():
    assert sane.kind_of("Flatbed") == FLATBED
    assert sane.kind_of("Document Table") == FLATBED
    assert sane.kind_of("Automatic Document Feeder") == FEEDER
    assert sane.kind_of("ADF Front") == FEEDER
    assert sane.kind_of("ADF Duplex") == FEEDER | DUPLEX
    assert sane.kind_of("Duplex") == FEEDER | DUPLEX
    assert sane.kind_of("Transparency Unit") == 0


def test_what_a_scanner_has_comes_from_its_sources():
    assert sane.capabilities_of([], False) == FLATBED  # no choice: only the glass
    assert sane.capabilities_of(["Flatbed", "ADF"], False) == FLATBED | FEEDER
    assert sane.capabilities_of(["Flatbed", "ADF"], True) == FLATBED | FEEDER | DUPLEX
    assert sane.capabilities_of(["ADF Front", "ADF Duplex"], False) == FEEDER | DUPLEX
    assert sane.capabilities_of(["Flatbed"], True) == FLATBED


def test_the_source_chosen_is_the_one_asked_for():
    sources = ["Flatbed", "ADF Front", "ADF Back", "ADF Duplex"]
    assert sane.choose_source(sources, FLATBED) == "Flatbed"
    assert sane.choose_source(sources, FEEDER) == "ADF Front"
    assert sane.choose_source(sources, FEEDER | DUPLEX) == "ADF Duplex"
    # Both sides with a switch apart: the plain feeder.
    assert sane.choose_source(["Flatbed", "ADF"], FEEDER | DUPLEX) == "ADF"
    assert sane.choose_source(["Flatbed"], FEEDER) == ""


def test_grey_and_colour_are_found_by_their_names():
    assert sane._choose_mode(["Lineart", "Gray", "Color"], True) == "Gray"
    assert sane._choose_mode(["Binary", "Grayscale", "24bit Color"], False) == "24bit Color"
    assert sane._choose_mode(["Lineart"], True) == ""


def parameters(frame, depth, width, lines, bytes_per_line, last=1):
    return sane._Parameters(frame, last, bytes_per_line, width, lines, depth)


def test_each_kind_of_sheet_becomes_a_pixmap():
    gray = sane.to_pixmap([(parameters(0, 8, 3, 2, 4), bytes([0, 9, 255, 0, 1, 2, 3, 0]))], 200)
    assert (gray.width, gray.height, gray.n, gray.xres) == (3, 2, 1, 200)
    assert gray.samples == bytes([0, 9, 255, 1, 2, 3])
    # 1 bit (black and white), a 1 is black.
    lineart = sane.to_pixmap([(parameters(0, 1, 10, 1, 2), bytes([0b10000000, 0b01000000]))], 100)
    assert lineart.samples == bytes([0] + [255] * 8 + [0])
    # 16 bits, in this computer's order: the high byte is kept.
    words = (0x1234).to_bytes(2, sys.byteorder) + (0xFF00).to_bytes(2, sys.byteorder)
    deep = sane.to_pixmap([(parameters(0, 16, 2, 1, 4), words)], 100)
    assert deep.samples == bytes([0x12, 0xFF])
    # Colour, and a height told only at the end (-1).
    colour = sane.to_pixmap([(parameters(1, 8, 1, -1, 3), bytes([1, 2, 3, 4, 5, 6]))], 100)
    assert (colour.width, colour.height, colour.n) == (1, 2, 3)
    # Three passes: red, green and blue apart.
    planes = [
        (parameters(2, 8, 2, 1, 2, last=0), bytes([10, 11])),
        (parameters(3, 8, 2, 1, 2, last=0), bytes([20, 21])),
        (parameters(4, 8, 2, 1, 2), bytes([30, 31])),
    ]
    assert sane.to_pixmap(planes, 100).samples == bytes([10, 20, 30, 11, 21, 31])


@pytest.fixture
def test_scanner(tmp_path, monkeypatch):
    """SANE with only its made-up scanner, which gives a grid."""
    folder = tmp_path / "sane"
    folder.mkdir()
    (folder / "dll.conf").write_text("test\n")
    settings = ["number_of_devices 1", 'test-picture "Grid"', "br_x 100.0", "br_y 150.0"]

    def set_up(*more: str) -> None:
        (folder / "test.conf").write_text("\n".join([*settings, *more]) + "\n")

    set_up()
    monkeypatch.setenv("SANE_CONFIG_DIR", str(folder))
    monkeypatch.delenv(scanner.TEST_SCANNER, raising=False)
    return set_up


@needs_sane
def test_the_made_up_scanner_of_sane_is_found(test_scanner):
    assert scanner.is_available()
    found = scanner.scanners()
    assert [one.id for one in found] == ["test:0"]
    assert found[0].sources == (scanner.GLASS, scanner.FEEDER)


@needs_sane
def test_the_glass_gives_one_sheet_at_the_dots_asked_for(test_scanner, tmp_path):
    read = []
    pages = scanner.scan("test:0", scanner.GLASS, scanner.GRAY, 200, tmp_path / "out", read.append)
    assert pages == 1 and len(read) == 1
    pix = pymupdf.Pixmap(str(read[0]))
    # The whole glass of the made-up scanner: 200 mm a side.
    assert abs(pix.width - 200 / 25.4 * 200) < 3 and pix.n == 1
    ready = scanner.make_ready(read[0], scanner.DOCUMENT, 200)
    assert abs(ready.width - 200 / 25.4 * 72) < 2


@needs_sane
def test_the_feeder_gives_every_sheet_and_can_stop(test_scanner, tmp_path):
    read = []
    folder = tmp_path / "all"
    pages = scanner.scan("test:0", scanner.FEEDER, scanner.PHOTO, 100, folder, read.append)
    assert pages == 10 and len(read) == 10  # the made-up feeder has ten
    assert pymupdf.Pixmap(str(read[0])).n == 3  # in colour
    some = []
    pages = scanner.scan(
        "test:0",
        scanner.FEEDER,
        scanner.GRAY,
        100,
        tmp_path / "some",
        lambda path: some.append(path) or len(some) < 3,
    )
    assert pages == 3


@needs_sane
def test_a_scanner_no_longer_there_is_said_in_words(test_scanner, tmp_path):
    with pytest.raises(ScanError) as caught:
        scanner.scan("test:7", scanner.GLASS, scanner.GRAY, 100, tmp_path, lambda path: True)
    assert caught.value.reason == scanner.NO_SCANNER


@needs_sane
def test_a_jammed_feeder_is_said_in_words(test_scanner, tmp_path):
    test_scanner('read-status-code "SANE_STATUS_JAMMED"')
    with pytest.raises(ScanError) as caught:
        scanner.scan("test:0", scanner.FEEDER, scanner.GRAY, 100, tmp_path, lambda path: True)
    assert caught.value.reason == scanner.JAMMED


def _ignores_broken_pipes() -> bool:
    status = Path("/proc/self/status").read_text(encoding="ascii")
    ignored = next(line for line in status.splitlines() if line.startswith("SigIgn"))
    return bool(int(ignored.split()[1], 16) >> 12 & 1)  # SIGPIPE is 13


@needs_sane
def test_after_scanning_a_closed_pipe_does_not_end_the_program(test_scanner, tmp_path):
    # The "test" driver of SANE sets SIGPIPE back to "end the program" (it
    # ended the tests on GitHub, 9-dic-2026): it is ignored again after.
    assert _ignores_broken_pipes()
    scanner.scan("test:0", scanner.GLASS, scanner.GRAY, 50, tmp_path, lambda path: True)
    assert _ignores_broken_pipes()
