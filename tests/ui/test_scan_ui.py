"""Tests for «Escanear» in the window, with the made-up scanner."""

import pymupdf
import pytest

from app.core import scanner
from app.ui.main_window import Mode
from app.ui.scan_dialog import FOLDER_SETTING, LOOK_SETTING, SOURCE_SETTING, ScanDialog
from tests.core.test_scanner import text_page


@pytest.fixture
def sheets(tmp_path, monkeypatch):
    folder = tmp_path / "hojas"
    folder.mkdir()
    text_page(0).save(folder / "1.png")
    text_page(2).save(folder / "2.png")
    text_page(blank=True).save(folder / "3.png")
    monkeypatch.setenv(scanner.TEST_SCANNER, str(folder))
    monkeypatch.setattr(scanner, "_test_glass_next", 0)
    return folder


@pytest.fixture
def dialog(qt_app, settings, sheets, wait_until):
    shown = ScanDialog(None, settings)
    shown.show()
    wait_until(lambda: not shown.searching)
    yield shown
    shown.done(ScanDialog.DialogCode.Rejected)
    wait_until(lambda: not shown.busy)
    shown.cleanup()
    shown.deleteLater()


def scan_and_wait(dialog, wait_until) -> None:
    assert dialog.scan()
    wait_until(lambda: not dialog.busy)


def test_the_scanner_is_found_and_its_sources_offered(dialog):
    assert dialog.current_scanner.id == scanner.TEST_SCANNER_ID
    sources = [dialog.source_box.itemData(row) for row in range(dialog.source_box.count())]
    assert sources == list(scanner.SOURCES)
    assert dialog.scan_button.isEnabled() and not dialog.create_button.isEnabled()


def test_the_feeder_scans_every_sheet_and_leaves_out_the_blank_one(dialog, wait_until):
    dialog.source_box.setCurrentIndex(dialog.source_box.findData(scanner.BOTH_SIDES))
    scan_and_wait(dialog, wait_until)
    assert dialog.list.count() == 2
    assert dialog.blank_left_out == 1
    assert "en blanco" in dialog.status.text()
    assert dialog.pages[1].slant == pytest.approx(-2, abs=0.2), "the crooked one is straightened"
    assert dialog.create_button.isEnabled()
    assert dialog.list.item(1).text() == "Página 2"


def test_the_glass_scans_one_sheet_each_time_and_pages_can_be_removed(dialog, wait_until):
    dialog.source_box.setCurrentIndex(dialog.source_box.findData(scanner.GLASS))
    scan_and_wait(dialog, wait_until)
    assert dialog.list.count() == 1
    assert "otra hoja" in dialog.scan_button.text()
    scan_and_wait(dialog, wait_until)
    scan_and_wait(dialog, wait_until)  # the blank sheet: kept, it is not a back side
    assert dialog.list.count() == 3
    dialog.list.setCurrentRow(0)
    dialog.remove_current()
    assert dialog.list.count() == 2
    assert dialog.list.item(0).text() == "Página 1"


def test_a_problem_of_the_scanner_is_said_in_words(dialog, sheets, wait_until):
    (sheets / "ocupado").touch()
    scan_and_wait(dialog, wait_until)
    assert "Otro programa está usando el escáner" in dialog.status.text()
    assert dialog.list.count() == 0 and dialog.scan_button.isEnabled()


def test_scanning_makes_the_pdf_opens_it_and_reads_its_text(
    window, settings, sheets, tmp_path, wait_until
):
    target = tmp_path / "salida" / "Albarán escaneado.pdf"
    target.parent.mkdir()
    asked = []

    def answer(dialog):
        wait_until(lambda: not dialog.searching)
        dialog.source_box.setCurrentIndex(dialog.source_box.findData(scanner.FEEDER))
        dialog.look_box.setCurrentIndex(dialog.look_box.findData(scanner.GRAY))
        scan_and_wait(dialog, wait_until)
        asked.append(dialog.folder)
        return True

    window.scan_answer = answer
    window.organize_target_answer = lambda suggested: str(target)
    window.set_mode(Mode.ORGANIZE)
    window.feature_actions["scan"].trigger()
    with pymupdf.open(target) as doc:
        assert doc.page_count == 2
    assert window.current_document.path == target
    page = window.current_document
    assert page.text_recognition is not None or page.recognize_when_known
    assert not asked[0].exists(), "the pictures of the scan are removed"
    assert settings.get(SOURCE_SETTING) == scanner.FEEDER
    assert settings.get(LOOK_SETTING) == scanner.GRAY
    assert settings.get(FOLDER_SETTING) == str(target.parent)
    window.cancel_text_recognition(page)


def test_cancelling_makes_nothing(window, sheets, tmp_path, wait_until):
    def answer(dialog):
        wait_until(lambda: not dialog.searching)
        scan_and_wait(dialog, wait_until)
        return False

    window.scan_answer = answer
    window.organize_target_answer = lambda suggested: pytest.fail("nothing to save")
    assert not window.scan_document()
