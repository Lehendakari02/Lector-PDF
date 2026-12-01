"""Tests for «Copia sin anotaciones» in the window."""

import shutil

import pymupdf
import pytest

from app.core.clean_copy import look
from app.core.combine import Source
from app.ui.clean_dialog import CleanDialog
from app.ui.main_window import CLEAN_SETTING, Mode
from tests.core.test_clean_copy import studied


@pytest.fixture
def opened(window, tmp_path, wait_until):
    window.show_problem_dialogs = False
    window.organize_target_answer = lambda proposal: proposal

    def open_it(path):
        assert window.open_document(path)
        wait_until(lambda: 0 in window.pdf_view.cached_pages())
        return path

    return open_it


def test_a_clean_copy_from_the_annotations_menu(window, opened, sample, tmp_path):
    path = tmp_path / "Tema 6.pdf"
    shutil.copy(sample("boe.pdf"), path)
    opened(studied(path))
    before = path.read_bytes()
    seen = {}

    def answer(dialog):
        seen["own"] = dialog.own.text()
        seen["theirs"] = dialog.theirs.isVisibleTo(dialog)
        dialog.theirs.setChecked(True)
        return True

    window.clean_answer = answer
    window.set_mode(Mode.STUDY)
    window.feature_actions["clean_copy"].trigger()
    copy = tmp_path / "Tema 6 (sin anotaciones).pdf"
    assert window.last_file_work[0] == "cleaned"
    assert copy.exists() and path.read_bytes() == before, "the document does not change"
    assert "marcadores (6)" in seen["own"] and seen["theirs"]
    with pymupdf.open(copy) as doc:
        assert [annot.type[1] for page in doc for annot in page.annots()] == ["Stamp"]
    assert "Tu documento no ha cambiado" in window.statusBar().currentMessage()
    assert window.settings.get(CLEAN_SETTING)["ajenas"] is True, "remembered for next time"
    # From the File menu too; the name already taken is not written over.
    window.clean_answer = lambda dialog: True
    window.clean_copy_action.trigger()
    assert (tmp_path / "Tema 6 (sin anotaciones) (2).pdf").exists()


def test_hiding_says_how_to_pass_it_on_clean(window, opened, sample, tmp_path):
    path = tmp_path / "boe.pdf"
    shutil.copy(sample("boe.pdf"), path)
    opened(path)
    window.toggle_annotations()
    assert "sin anotaciones" in window.statusBar().currentMessage()


def test_the_dialog_shows_only_what_there_is(qt_app, sample):
    plain = CleanDialog(None, look(Source(sample("boe.pdf"))))
    assert not plain.nothing.isHidden()
    assert plain.theirs.isHidden() and plain.pictures.isHidden() and plain.additions.isHidden()
    signed = CleanDialog(None, look(Source(sample("firmado.pdf"))), {"margenes": False})
    assert not signed.warning.isHidden() and not signed.options.additions
