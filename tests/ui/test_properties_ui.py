"""Archivo → Propiedades del documento."""

import pymupdf


def test_the_properties_window_shows_and_changes_the_title(window, sample, tmp_path, wait_until):
    window.show_problem_dialogs = False
    copy = tmp_path / "ley.pdf"
    copy.write_bytes(sample("boe.pdf").read_bytes())
    assert window.open_document(copy)
    shown = []

    def answer(dialog):
        shown.append(dialog)
        dialog.boxes["title"].setText("Ley de prueba")
        return True

    window.properties_answer = answer
    window.properties_action.trigger()
    wait_until(lambda: shown)
    wait_until(lambda: window.pdf_view.modified)
    window.save_document()
    wait_until(lambda: not window.pdf_view.modified)
    with pymupdf.open(copy) as doc:
        assert doc.metadata["title"] == "Ley de prueba"


def test_nothing_changed_changes_nothing(window, sample, wait_until):
    window.show_problem_dialogs = False
    assert window.open_document(sample("formulario.pdf"))
    shown = []
    window.properties_answer = lambda dialog: shown.append(dialog) or True
    window.show_properties()
    wait_until(lambda: shown)
    assert shown[0].order() is None
    assert not window.pdf_view.modified
