"""Opening Word documents and others in the window (task O.12)."""

from pathlib import Path

import pymupdf
import pytest
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent

from app.core import other_formats
from tests.core.word_maker import make_docx, para, run


@pytest.fixture(autouse=True)
def converted_here(tmp_path, monkeypatch):
    folder = tmp_path / "convertidos"
    folder.mkdir()
    monkeypatch.setattr(other_formats, "converted_folder", lambda: folder)
    return folder


def notes(path: Path) -> Path:
    return make_docx(path, para(runs=run("Artículo 36.", "<w:b/>") + run(" La pena de prisión.")))


def test_a_word_document_named_pdf_opens_as_what_it_is(window, tmp_path, wait_until):
    """The academy's «ART. 36 CODIGO PENAL.docx.pdf»: a Word document named as a PDF."""
    window.show_problem_dialogs = False
    original = notes(tmp_path / "ART. 36 CODIGO PENAL.docx.pdf")
    assert window.open_document(original)
    page = window.current_document
    assert page.converted_from == original.absolute()
    assert page.path.name == "ART. 36 CODIGO PENAL.pdf"
    assert page.path.parent.parent == tmp_path / "convertidos"
    wait_until(lambda: 0 in window.pdf_view.cached_pages())
    assert "se llama .pdf pero es un documento de Word" in window.statusBar().currentMessage()
    assert window.history.recent()[0] == original.absolute()
    # Opening it again goes to its tab, not to a second copy.
    assert window.open_document(original)
    assert len(window.documents) == 1
    # The original is never touched.
    assert original.read_bytes().startswith(b"PK")


def test_keeping_it_as_a_pdf_beside_the_original(window, tmp_path, wait_until):
    window.show_problem_dialogs = False
    original = notes(tmp_path / "Tema 5.docx")
    assert window.open_document(original)
    view = window.pdf_view
    wait_until(lambda: 0 in view.cached_pages())
    asked = []
    window.save_as_answer = lambda suggested: asked.append(suggested) or str(suggested)
    assert window.save_document()  # Ctrl+S, even with nothing changed: «Guardar como»
    wait_until(lambda: not view.saving and (tmp_path / "Tema 5.pdf").exists())
    assert asked == [tmp_path / "Tema 5.pdf"]
    page = window.current_document
    assert page.path == tmp_path / "Tema 5.pdf"
    assert page.converted_from is None
    assert page.remembered  # now a file of one's own: it comes back next time
    with pymupdf.open(tmp_path / "Tema 5.pdf") as doc:
        assert "Artículo 36." in doc[0].get_text()


def test_the_suggested_name_does_not_take_an_existing_pdf(window, tmp_path, wait_until):
    window.show_problem_dialogs = False
    original = notes(tmp_path / "Tema 5.pdf")  # a Word document that took the name
    assert window.open_document(original)
    wait_until(lambda: 0 in window.pdf_view.cached_pages())
    asked = []
    window.save_as_answer = lambda suggested: asked.append(suggested) or ""
    window.save_document()
    assert asked[0].parent == tmp_path
    assert asked[0] != original


def test_a_damaged_word_document_says_so(window, tmp_path):
    window.show_problem_dialogs = False
    broken = tmp_path / "roto.docx"
    with open(broken, "wb") as file:
        file.write(b"PK\x03\x04" + b"\x00" * 200)
    assert not window.open_document(broken)
    assert not window.documents
    assert "No se puede abrir el documento" in window.statusBar().currentMessage()


def test_dropping_word_documents_and_pdfs(window, tmp_path, wait_until):
    window.show_problem_dialogs = False
    word = notes(tmp_path / "apuntes.docx")
    other = tmp_path / "foto.exe"
    other.write_bytes(b"MZ")
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(word)), QUrl.fromLocalFile(str(other))])
    event = QDropEvent(
        QPointF(10, 10),
        Qt.DropAction.CopyAction,
        data,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    assert [Path(name) for name in window._dropped_pdfs(event)] == [word]
    window.dropEvent(event)
    assert len(window.documents) == 1
    assert window.current_document.converted_from == word.absolute()


def test_a_text_file_opens_too(window, tmp_path, wait_until):
    window.show_problem_dialogs = False
    text = tmp_path / "notas.txt"
    text.write_bytes("Repasar el artículo 14 de la Constitución.".encode("cp1252"))
    assert window.open_document(text)
    wait_until(lambda: 0 in window.pdf_view.cached_pages())
    with pymupdf.open(window.current_document.path) as doc:
        assert "artículo 14" in doc[0].get_text()


def test_an_excel_book_opens_waiting_for_the_conversion(window, tmp_path, wait_until, monkeypatch):
    """Office documents are converted in a thread of their own (Excel can take
    some seconds to start): the window keeps being painted meanwhile."""
    from app.core import office_apps

    def no_program(*args):
        raise office_apps.AppError("not installed")

    monkeypatch.setattr(office_apps, "convert_with_office", no_program)
    monkeypatch.setattr(office_apps, "convert_with_libreoffice", no_program)
    window.show_problem_dialogs = False
    sample = Path(__file__).parent.parent / "ejemplos" / "office" / "gastos.xls"
    original = tmp_path / "gastos.xls"
    original.write_bytes(sample.read_bytes())
    assert window.open_document(original)
    page = window.current_document
    assert page.converted_from == original.absolute()
    assert page.path.name == "gastos.pdf"
    wait_until(lambda: 0 in window.pdf_view.cached_pages())
    assert "libro de Excel" in window.statusBar().currentMessage()


def test_two_documents_with_the_same_name_have_tabs_of_their_own(window, tmp_path, wait_until):
    """«Tema.doc» and «Tema.docx» used to give two tabs called «Tema.pdf» (R.6)."""
    window.show_problem_dialogs = False
    word = notes(tmp_path / "Tema.docx")
    rich = tmp_path / "Tema.rtf"
    rich.write_text(r"{\rtf1\ansi Articulo 36.\par}", encoding="ascii")
    assert window.open_document(word)
    assert window.open_document(rich)
    assert len(window.documents) == 2
    tabs = [window.document_tabs.tabText(index) for index in range(2)]
    assert tabs == ["Tema.docx", "Tema.rtf"]
    assert window.windowTitle().startswith("Tema.rtf")


def test_an_empty_file_says_it_is_empty(window, tmp_path):
    window.show_problem_dialogs = False
    empty = tmp_path / "Contrato.pdf"
    empty.write_bytes(b"")
    assert not window.open_document(empty)
    assert "está vacío" in window.statusBar().currentMessage()
    assert window.documents == []


def test_old_temporary_copies_are_forgotten_at_start(window, monkeypatch, wait_until):
    from app.core import attachments

    asked = {}
    monkeypatch.setattr(other_formats, "forget_converted", lambda keep: asked.update(keep=keep))
    monkeypatch.setattr(attachments, "forget_opened", lambda: asked.update(opened=True))
    window.forget_old_temporary()
    wait_until(lambda: "opened" in asked)
    assert asked["keep"] == []  # nothing waiting in the recovery journal
