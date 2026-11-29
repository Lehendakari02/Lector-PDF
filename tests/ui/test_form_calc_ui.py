"""Filling an invoice: totals worked out, amounts and dates in their format."""

import shutil

import pymupdf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from app.core.forms import page_fields
from tests.ui.test_forms_ui import click_field, settle, value_of


@pytest.fixture
def invoice(window, sample, tmp_path, wait_until):
    window.show_problem_dialogs = False
    path = tmp_path / "factura.pdf"
    shutil.copy(sample("factura.pdf"), path)
    assert window.open_document(path)
    view = window.pdf_view
    wait_until(lambda: view.fields_of(0))
    view.path_for_test = path
    return view


def write(view, name: str, text: str, wait_until) -> None:
    click_field(view, name)
    editor = view.field_editor
    assert editor is not None and editor.field.name == name
    editor.box.selectAll()
    editor.box.insert(text)
    QTest.keyClick(editor.box, Qt.Key.Key_Return)
    settle(view, wait_until)


def test_filling_the_lines_works_out_the_total(invoice, wait_until):
    write(invoice, "cantidad1", "3", wait_until)
    write(invoice, "precio1", "1.234,5", wait_until)
    wait_until(lambda: value_of(invoice, "total") == "4481.235")
    assert value_of(invoice, "precio1") == "1234.5"
    assert value_of(invoice, "importe1") == "3703.5"
    assert invoice.undo()
    wait_until(lambda: value_of(invoice, "total") == "0")
    assert invoice.redo()
    wait_until(lambda: value_of(invoice, "total") == "4481.235")
    assert invoice.save()
    wait_until(lambda: not invoice.modified)
    with pymupdf.open(invoice.path_for_test) as saved:
        values = {field.name: field.value for field in page_fields(saved, 0)}
        total = next(w for w in saved[0].widgets() if w.field_name == "total")
        assert saved[0].get_textbox(total.rect).strip() == "4.481,24 €"
    assert values["total"] == "4481.235"


def test_a_worked_out_field_is_not_written_in(window, invoice):
    click_field(invoice, "total")
    assert invoice.field_editor is None
    assert "se calcula solo" in window.statusBar().currentMessage()


def test_tab_jumps_over_the_worked_out_fields(invoice, wait_until):
    click_field(invoice, "precio1")
    QTest.keyClick(invoice.field_editor.box, Qt.Key.Key_Tab)
    wait_until(lambda: invoice.field_editor is not None)
    assert invoice.field_editor.field.name == "concepto2"  # not «Importe»


def test_letters_in_an_amount_are_not_kept_and_it_says_why(window, invoice, wait_until):
    write(invoice, "precio1", "10", wait_until)
    write(invoice, "precio1", "diez euros", wait_until)
    assert value_of(invoice, "precio1") == "10"
    message = window.statusBar().currentMessage()
    assert "una cantidad" in message and "1.234,50 €" in message


def test_an_amount_is_shown_with_a_comma_while_writing_it(invoice, wait_until):
    write(invoice, "precio1", "1234,5", wait_until)
    click_field(invoice, "precio1")
    assert invoice.field_editor.text == "1234,5"


def test_a_date_is_written_as_the_form_wants_it(window, invoice, wait_until):
    write(invoice, "fecha", "1/2/26", wait_until)
    wait_until(lambda: value_of(invoice, "fecha") == "01/02/2026")
    write(invoice, "fecha", "31/2/26", wait_until)
    assert value_of(invoice, "fecha") == "01/02/2026"
    assert "una fecha" in window.statusBar().currentMessage()


def test_the_vat_is_written_as_a_percentage(invoice, wait_until):
    click_field(invoice, "tipo_iva")
    assert invoice.field_editor.text == "21%"
    invoice.field_editor.box.selectAll()
    invoice.field_editor.box.insert("10 %")
    QTest.keyClick(invoice.field_editor.box, Qt.Key.Key_Return)
    settle(invoice, wait_until)
    wait_until(lambda: value_of(invoice, "tipo_iva") == "0.1")


def test_my_data_does_not_write_in_worked_out_fields(invoice):
    fields = invoice.fields_of(0)
    total = next(field for field in fields if field.name == "total")
    assert invoice.fill_many([(total, "999")]) == 0
