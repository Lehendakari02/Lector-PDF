"""Tests for the profiles of «Mis datos»: a company's data (task O.4)."""

from pathlib import Path

import pymupdf
import pytest

from app.core.my_data import (
    COMPANY,
    COMPANY_ID,
    COMPANY_NAME,
    IBAN,
    ID,
    NAME,
    PERSON,
    REP_ID,
    REP_NAME,
    SURNAMES,
    MyData,
    Profiles,
)
from app.ui.my_data_dialog import MyDataDialog
from tests.ui.test_forms_ui import place, settle

# A company form: the company's data and its representative's.
FIELDS = (
    ("razon", "Razón social"),
    ("cif", "N.I.F. de la entidad"),
    ("cuenta", "IBAN"),
    ("rep", "Nombre del representante"),
    ("repdni", "DNI del representante"),
    ("nombre", "Nombre"),
)


def _company_form(path: Path) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page()
        for number, (name, label) in enumerate(FIELDS):
            widget = pymupdf.Widget()
            widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
            widget.field_name = name
            widget.field_label = label
            widget.rect = pymupdf.Rect(100, 100 + 40 * number, 400, 120 + 40 * number)
            page.add_widget(widget)
        doc.save(path)


@pytest.fixture
def company_form(window, tmp_path, wait_until):
    path = tmp_path / "alta-empresa.pdf"
    _company_form(path)
    window.show_problem_dialogs = False
    assert window.open_document(path)
    view = window.pdf_view
    wait_until(lambda: view.fields_of(0))
    return view


def values(view) -> dict:
    return {field.name: field.value for field in view.fields_of(0)}


PROFILES = Profiles(
    (
        MyData.from_setting({NAME: "Ane", SURNAMES: "Etxeberria Goñi", ID: "12345678Z"}),
        MyData.from_setting(
            {
                COMPANY_NAME: "Txalupa S.L.",
                COMPANY_ID: "B12345674",
                IBAN: "ES91 2100 0418 4502 0005 1332",
                REP_NAME: "Ane Etxeberria Goñi",
                REP_ID: "12345678Z",
            },
            COMPANY,
            "Mi empresa",
        ),
    )
)


def test_a_company_form_is_filled_choosing_the_profile(window, company_form, wait_until):
    window.my_data_answer = PROFILES
    assert window.edit_my_data()
    assert window.settings.get("mis_datos")[NAME] == "Ane", "one's own data where they were"
    assert window.settings.get("mis_datos/perfiles")[0]["nombre"] == "Mi empresa"
    menu = window.show_my_data()
    texts = [action.text() for action in menu.actions()]
    assert texts[0] == "Rellenar con «Yo» (1 campos)"
    assert texts[1] == "Rellenar con «Mi empresa» (5 campos)"
    assert "Mi empresa" in texts and "Yo" in texts, "each profile's data in its own menu"
    menu.actions()[1].trigger()
    settle(company_form, wait_until)
    wait_until(lambda: values(company_form)["razon"] == "Txalupa S.L.")
    assert values(company_form) == {
        "razon": "Txalupa S.L.",
        "cif": "B12345674",
        "cuenta": "ES91 2100 0418 4502 0005 1332",
        "rep": "Ane Etxeberria Goñi",
        "repdni": "12345678Z",
        "nombre": "",  # a person's name: not the company's
    }
    assert "5 campos" in window.statusBar().currentMessage()
    assert company_form.undo(), "one change"
    wait_until(lambda: values(company_form)["razon"] == "")


def test_the_menu_of_a_field_offers_each_profile(window, company_form):
    window.my_data_answer = PROFILES
    assert window.edit_my_data()
    field = next(f for f in company_form.fields_of(0) if f.name == "cif")
    x0, y0, x1, y1 = field.rect
    menu = company_form.context_menu(place(company_form, 0, (x0 + x1) / 2, (y0 + y1) / 2))
    mine = next(a for a in menu.actions() if a.text() == "Poner mis datos").menu()
    assert [a.text() for a in mine.actions()] == ["Yo", "Mi empresa"]
    company = mine.actions()[1].menu()
    assert "CIF / NIF: B12345674" in [a.text() for a in company.actions()]


def test_only_one_s_own_data_change_and_the_rest_stays(window):
    window.my_data_answer = PROFILES
    assert window.edit_my_data()
    window.my_data_answer = MyData.from_setting({NAME: "Miren"})
    assert window.edit_my_data()
    profiles = window.my_profiles
    assert profiles.mine.value(NAME) == "Miren"
    assert [p.title for p in profiles.profiles] == ["", "Mi empresa"]


def test_the_window_adds_a_company_with_oneself_as_representative(qt_app):
    dialog = MyDataDialog(PROFILES.profiles[0])
    assert dialog.list.count() == 1 and not dialog.remove.isEnabled(), "«Yo» stays"
    dialog.add_company.click()
    page = dialog.page(1)
    assert dialog.list.item(1).text() == "Mi empresa"
    assert page.boxes[REP_NAME].text() == "Ane Etxeberria Goñi"
    assert page.boxes[REP_ID].text() == "12345678Z"
    page.title.setText("Naviera del Norte")
    assert dialog.list.item(1).text() == "Naviera del Norte", "the list follows the name"
    page.boxes[COMPANY_NAME].setText("Naviera del Norte S.A.")
    page.boxes[COMPANY_ID].setText("B12345678")
    assert page.warns(COMPANY_ID), "a figure does not add up"
    page.boxes[COMPANY_ID].setText("B12345674")
    assert not page.warns(COMPANY_ID)
    page.boxes[IBAN].setText("ES91 2100 0418 4502 0005 1333")
    assert page.warns(IBAN)
    dialog.add_person.click()
    assert dialog.list.item(2).text() == "Otra persona"
    assert dialog.page(2).kind == PERSON
    dialog.remove.click()
    assert dialog.list.count() == 2
    dialog.accept()
    titles = [(p.title, p.kind) for p in dialog.profiles.profiles]
    assert titles == [("", PERSON), ("Naviera del Norte", COMPANY)]
    assert dialog.profiles.profiles[1].value(COMPANY_NAME) == "Naviera del Norte S.A."
    assert dialog.data.value(NAME) == "Ane"
