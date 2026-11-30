"""Tests for «Números y marca de agua» in the window (task O.9)."""

import shutil

import pymupdf

from app.ui.main_window import Mode
from app.ui.page_marks_dialog import SETTING, PageMarksDialog


def open_copy(window, sample, tmp_path, wait_until, name="boe.pdf"):
    window.show_problem_dialogs = False
    path = tmp_path / name
    shutil.copy(sample(name), path)
    assert window.open_document(path)
    view = window.pdf_view
    wait_until(lambda: 0 in view.cached_pages())
    return view, path


def settle(view, wait_until):
    wait_until(lambda: not view._changing)


def save(window, view, wait_until):
    window.save_document()
    wait_until(lambda: not view.saving)


def test_numbering_with_a_copy_watermark_saved_in_the_pdf(window, sample, tmp_path, wait_until):
    view, path = open_copy(window, sample, tmp_path, wait_until)
    count = view.page_count
    seen = {}

    def answer(dialog):
        seen["remove"] = dialog.remove_button.isVisibleTo(dialog)
        assert dialog.numbers.isChecked(), "page numbers come chosen the first time"
        dialog.watermark.setChecked(True)
        dialog.word.setCurrentText("COPIA")
        dialog.header.setText("Ley de prueba")
        dialog._show_preview()
        picture = dialog.picture.pixmap()
        seen["preview"] = picture is not None and not picture.isNull()
        return True

    window.page_marks_answer = answer
    window.set_mode(Mode.ORGANIZE)
    window.feature_actions["page_marks"].trigger()
    settle(view, wait_until)
    assert seen == {"remove": False, "preview": True}
    assert view.has_page_marks() and view.modified
    assert view.breaks_signatures, "a signature does not cover new page content"
    assert window.settings.get(SETTING)["marca"] is True, "remembered for next time"
    save(window, view, wait_until)
    with pymupdf.open(path) as doc:
        last = doc[count - 1].get_text()
        assert f"Página {count} de {count}" in last
        assert "COPIA" in last and "Ley de prueba" in last
    # Undo takes it away from the open document.
    assert view.undo()
    settle(view, wait_until)
    assert not view.has_page_marks()


def test_taking_them_away_after_opening_again(window, sample, tmp_path, wait_until):
    view, path = open_copy(window, sample, tmp_path, wait_until)
    window.page_marks_answer = lambda dialog: True
    assert window.put_page_marks()
    settle(view, wait_until)
    save(window, view, wait_until)
    window.close_document()
    assert window.open_document(path)  # now only the file says it has them
    view = window.pdf_view
    wait_until(lambda: 0 in view.cached_pages())
    assert view.has_page_marks()

    def remove(dialog):
        assert dialog.remove_button.isVisibleTo(dialog)
        dialog.remove_button.click()
        return True

    window.page_marks_answer = remove
    assert window.put_page_marks()
    settle(view, wait_until)
    assert not view.has_page_marks()
    save(window, view, wait_until)
    with pymupdf.open(path) as doc:
        assert "Página 1 de" not in doc[0].get_text()


def test_the_dialog_builds_the_order(window):
    dialog = PageMarksDialog(None, None, None, 10, False, {"numerar": False})
    assert not dialog.put_button.isEnabled(), "nothing chosen: nothing to put"
    dialog.footer.setText("Anexo")
    dialog.some_pages.setChecked(True)
    dialog.first_page.setValue(2)
    dialog.start.setValue(1)
    order = dialog.order()
    assert dialog.put_button.isEnabled()
    assert order.texts == (("bottom-left", "Anexo"),)
    assert (order.first, order.last, order.start, order.total) == (1, 9, 1, 9)
    dialog.deleteLater()
