"""Tests for «Rellenar en serie» in the window."""

import shutil

import pymupdf
import pytest

from app.core import forms, series
from app.core.combine import Source
from app.ui.main_window import SERIES_SETTING, Mode
from app.ui.series_dialog import SeriesDialog


@pytest.fixture
def opened(window, wait_until):
    window.show_problem_dialogs = False

    def open_it(path):
        assert window.open_document(path)
        wait_until(lambda: 0 in window.pdf_view.cached_pages())
        return path

    return open_it


def test_filling_a_form_for_each_client(window, opened, sample, tmp_path):
    path = tmp_path / "Solicitud.pdf"
    shutil.copy(sample("formulario.pdf"), path)
    opened(path)
    table = tmp_path / "clientes.csv"
    table.write_bytes("Nombre;DNI;Ciudad\nAna Ruiz;1X;Bilbao\nBea Sanz;2Y;Vigo\n".encode("cp1252"))
    window.series_table_answer = table
    seen = {}

    def answer(dialog):
        seen["example"] = dialog.example_name.text()
        seen["first"] = dialog.places.item(0, 2).text()
        dialog.choose("direccion", "Ciudad")
        dialog.together.setChecked(True)
        return True

    window.series_answer = answer
    window.set_mode(Mode.FILL_SIGN)
    window.feature_actions["fill_series"].trigger()
    assert window.last_file_work[0] == "series"
    assert seen["example"] == "Por ejemplo: «Solicitud - Ana Ruiz.pdf»"
    assert seen["first"] == "Ana Ruiz"
    folder = tmp_path / "Solicitud - rellenos"
    copy = folder / "Solicitud - Bea Sanz.pdf"
    assert copy.exists() and (folder / "Solicitud - todos.pdf").exists()
    with pymupdf.open(copy) as doc:
        values = {f.name: f.value for f in forms.page_fields(doc, 0)}
    assert values["nombre"] == "Bea Sanz" and values["direccion"] == "Vigo"
    assert "2 PDF" in window.statusBar().currentMessage()
    assert window.settings.get(SERIES_SETTING) == {"fijar": False, "juntos": True}


def test_an_old_excel_book_is_explained(window, opened, sample, tmp_path):
    path = tmp_path / "f.pdf"
    shutil.copy(sample("formulario.pdf"), path)
    opened(path)
    book = tmp_path / "clientes.xls"
    book.write_bytes(b"\xd0\xcf\x11\xe0")
    window.series_table_answer = book
    window.series_answer = lambda dialog: pytest.fail("no window: the table cannot be read")
    assert not window.fill_in_series()
    assert "CSV" in window.statusBar().currentMessage()


def test_a_document_without_places_is_explained(window, opened, sample, tmp_path):
    path = tmp_path / "boe.pdf"
    shutil.copy(sample("boe.pdf"), path)
    opened(path)
    table = tmp_path / "t.csv"
    table.write_text("Nombre\nAna\n")
    window.series_table_answer = table  # the BOE has words between «», but no «Nombre»
    window.series_answer = lambda dialog: pytest.fail("nothing to fill")
    assert not window.fill_in_series()
    assert "{Nombre}" in window.statusBar().currentMessage()


def test_the_dialog_warns_and_names(qt_app, sample, tmp_path):
    template = series.look(Source(sample("firmado.pdf")))
    table = series.parse_table("a;b\n1;2\n")
    dialog = SeriesDialog(None, template, table, "Doc", tmp_path, {"fijar": True})
    assert dialog.flatten.isChecked() and not dialog.together.isChecked()
    assert dialog.go.text() == "Crear 1 PDF"
    if template.signed:
        assert not dialog.warning.isHidden()
    dialog.stem.setText("Carta: nueva")
    assert dialog.example_name.text() == "Por ejemplo: «Carta nueva - 1.pdf»"
    assert dialog.plan().folder == str(tmp_path)


def test_filling_from_an_excel_book(window, opened, sample, tmp_path):
    from tests.core.test_series import excel_book

    path = tmp_path / "Solicitud.pdf"
    shutil.copy(sample("formulario.pdf"), path)
    opened(path)
    window.series_table_answer = excel_book(tmp_path / "c.xlsx", [["Nombre", "DNI"], ["Ana", 1]])
    window.series_answer = lambda dialog: True
    assert window.fill_in_series()
    with pymupdf.open(tmp_path / "Solicitud - rellenos" / "Solicitud - Ana.pdf") as doc:
        assert {f.name: f.value for f in forms.page_fields(doc, 0)}["dni"] == "1"
