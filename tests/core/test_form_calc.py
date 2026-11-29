"""Calculations and formats of forms (totals, amounts, dates), without scripts."""

import datetime
import shutil
from decimal import Decimal

import pymupdf
import pytest

from app.core import form_calc
from app.core.commands import command_from_dict
from app.core.form_calc import (
    DateFormat,
    Expression,
    NumberFormat,
    Simple,
    display,
    editing_text,
    make_number,
    parse_calculation,
    parse_format,
    read_amount,
    read_date,
    typed_value,
)
from app.core.forms import TEXT, FillField, FillFields, page_fields

EURO = NumberFormat(2, 2, 0, " €", False)

# ---- formats ----


def test_the_standard_formats_are_recognised():
    assert parse_format('AFNumber_Format(2, 2, 0, 0, " €", false);') == EURO
    assert parse_format('AFNumber_Keystroke(2, 2, 0, 0, " €", false);') == EURO
    assert parse_format('AFNumber_Format(0, 0, 2, 0, "$", true)') == NumberFormat(
        0, 0, 2, "$", True
    )
    assert parse_format("AFPercent_Format(1, 2);") == NumberFormat(1, 2, percent=True)
    assert parse_format('AFDate_FormatEx("dd/mm/yyyy");') == DateFormat("dd/mm/yyyy")
    assert parse_format("AFDate_Format(2);") == DateFormat("mm/dd/yy")
    assert parse_format("/* Acrobat */\nAFDate_KeystrokeEx('yyyy-mm-dd')") == DateFormat(
        "yyyy-mm-dd"
    )


@pytest.mark.parametrize(
    "script",
    [
        None,
        "",
        'app.alert("hola"); AFNumber_Format(2, 2, 0, 0, "", false);',
        "AFNumber_Format(2, 2, 0, 0, getCurrency(), false);",
        "AFSpecial_Format(0);",
        "AFDate_Format(99);",
        'AFDate_FormatEx("");',
        "this.print();",
    ],
)
def test_other_scripts_are_not_a_format(script):
    assert parse_format(script) is None


@pytest.mark.parametrize(
    ("shape", "value", "shown"),
    [
        (EURO, "1234.5", "1.234,50 €"),
        (EURO, "1234567.891", "1.234.567,89 €"),
        (EURO, "0", "0,00 €"),
        (EURO, "-12.5", "-12,50 €"),
        (EURO, "2.675", "2,68 €"),
        (EURO, "", ""),
        (EURO, "no es un número", ""),
        (NumberFormat(2, 0), "1234.5", "1,234.50"),
        (NumberFormat(2, 1), "1234.5", "1234.50"),
        (NumberFormat(2, 3), "1234.5", "1234,50"),
        (NumberFormat(2, 4), "1234.5", "1'234.50"),
        (NumberFormat(0, 2), "1234.5", "1.235"),
        (NumberFormat(2, 0, 2, "$", True), "-5", "($5.00)"),
        (NumberFormat(2, 2, 3), "-5", "(5,00)"),
        (NumberFormat(0, 2, percent=True), "0.21", "21%"),
        (NumberFormat(1, 2, percent=True), "0.105", "10,5%"),
        (DateFormat(), "01/02/2026", "01/02/2026"),
    ],
)
def test_a_value_is_shown_with_its_format(shape, value, shown):
    assert display(shape, value) == shown


def test_without_a_format_the_value_shows_as_it_is():
    assert display(None, "1234.5") == "1234.5"


# ---- amounts written by people ----


@pytest.mark.parametrize(
    ("text", "comma", "number"),
    [
        ("1234,5", True, "1234.5"),
        ("1.234,50", True, "1234.50"),
        ("1.234", True, "1234"),
        ("1.234.567", True, "1234567"),
        ("12.5", True, "12.5"),  # not three digits after: a decimal point
        ("1234.50 €", True, "1234.50"),
        ("€ 1 234,50", True, "1234.50"),
        ("1,234.50", True, "1234.50"),
        ("1,234", False, "1234"),
        ("12,5", False, "12.5"),
        ("-12,5", True, "-12.5"),
        ("(30)", True, "-30"),
        ("30-", True, "-30"),
        ("21 %", True, "21"),
        ("1'234.5", False, "1234.5"),
        ("0,99 EUR", True, "0.99"),
    ],
)
def test_amounts_are_read_however_they_are_written(text, comma, number):
    assert read_amount(text, comma) == Decimal(number)


@pytest.mark.parametrize("text", ["", "abc", "12a", "1,2,3.4.5x", "--", "€", "1.2.3,4,5"])
def test_what_is_not_an_amount_is_not_read(text):
    assert read_amount(text) is None


def test_values_are_read_as_acrobat_does_and_a_bit_more():
    assert make_number("12") == 12
    assert make_number("12,5") == 12.5
    assert make_number("1.234,50 €") == 1234.5
    assert make_number("/1") == 1  # an option worth 1
    assert make_number("") is None
    assert make_number(None) is None
    assert make_number("Off") is None


def test_what_is_written_in_an_amount_is_kept_plain():
    assert typed_value(EURO, "1.234,5") == "1234.5"
    assert typed_value(EURO, "1234,50 €") == "1234.5"
    assert typed_value(EURO, "7") == "7"
    assert typed_value(EURO, "") == ""
    assert typed_value(EURO, "   ") == ""
    assert typed_value(EURO, "doce") is None
    percent = NumberFormat(0, 2, percent=True)
    assert typed_value(percent, "21 %") == "0.21"
    assert typed_value(percent, "0,21") == "0.21"  # as Acrobat: without % it is the fraction
    assert typed_value(None, "lo que sea") == "lo que sea"


def test_while_writing_an_amount_shows_with_the_comma_of_the_field():
    assert editing_text(EURO, "1234.5") == "1234,5"
    assert editing_text(NumberFormat(2, 0), "1234.5") == "1234.5"
    assert editing_text(NumberFormat(0, 2, percent=True), "0.21") == "21%"
    assert editing_text(EURO, "") == ""
    assert editing_text(None, "1234.5") == "1234.5"
    assert editing_text(DateFormat(), "01/02/2026") == "01/02/2026"
    # What is shown while writing is read back as the same value.
    for value in ("1234.5", "0.5", "-3"):
        assert typed_value(EURO, editing_text(EURO, value)) == value


def test_the_example_given_to_the_user_follows_the_format():
    assert EURO.example() == "1.234,50 €"
    assert NumberFormat(0, 2, percent=True).example() == "25%"
    assert DateFormat("dd/mm/yyyy").example() == "31/03/2026"


# ---- dates ----

TODAY = datetime.date(2026, 11, 29)


@pytest.mark.parametrize(
    ("text", "pattern", "when"),
    [
        ("1/2/26", "dd/mm/yyyy", (2026, 2, 1)),
        ("01-02-2026", "dd/mm/yyyy", (2026, 2, 1)),
        ("1.2.1998", "dd/mm/yyyy", (1998, 2, 1)),
        ("1 feb 2026", "dd/mm/yyyy", (2026, 2, 1)),
        ("1 de febrero de 2026", "dd/mm/yyyy", (2026, 2, 1)),
        ("01022026", "dd/mm/yyyy", (2026, 2, 1)),
        ("010226", "dd/mm/yy", (2026, 2, 1)),
        ("2/1/2026", "mm/dd/yyyy", (2026, 2, 1)),
        ("2026-02-01", "yyyy-mm-dd", (2026, 2, 1)),
        ("15/3", "dd/mm/yyyy", (2026, 3, 15)),
        ("hoy", "dd/mm/yyyy", (2026, 11, 29)),
        ("3/4/75", "dd/mm/yy", (1975, 4, 3)),
    ],
)
def test_dates_are_read_however_they_are_written(text, pattern, when):
    assert read_date(text, pattern, TODAY) == datetime.datetime(*when)


@pytest.mark.parametrize("text", ["31/02/2026", "32/1/2026", "mañana", "1/13/2026", "12"])
def test_what_is_not_a_date_is_not_read(text):
    assert read_date(text, "dd/mm/yyyy", TODAY) is None


def test_a_date_is_written_as_the_field_wants_it():
    when = datetime.datetime(2026, 2, 1, 14, 5)
    assert form_calc.format_date(when, "dd/mm/yyyy") == "01/02/2026"
    assert form_calc.format_date(when, "d-mmm-yy") == "1-Feb-26"
    assert form_calc.format_date(when, "mmmm d, yyyy") == "February 1, 2026"
    assert form_calc.format_date(when, "dd/mm/yy HH:MM") == "01/02/26 14:05"
    assert form_calc.format_date(when, "h:MM tt") == "2:05 pm"
    assert typed_value(DateFormat("dd/mm/yyyy"), "1/2/26") == "01/02/2026"
    assert typed_value(DateFormat("dd/mm/yyyy"), "31/2/26") is None


def test_a_date_with_hours_keeps_them():
    assert read_date("1/2/26 14:30", "dd/mm/yy HH:MM", TODAY) == datetime.datetime(
        2026, 2, 1, 14, 30
    )


# ---- calculations ----


def test_the_simple_calculations_of_acrobat_are_recognised():
    names = ("a", "b")
    for function in ("SUM", "PRD", "AVG", "MIN", "MAX"):
        script = f'AFSimple_Calculate("{function}", new Array ("a", "b"));'
        assert parse_calculation(script) == Simple(function, names)
    assert parse_calculation("AFSimple_Calculate('SUM', ['a', 'b'])") == Simple("SUM", names)
    assert parse_calculation('AFSimple_Calculate("SUM", "a, b");') == Simple("SUM", names)
    assert parse_calculation(
        '// total\nAFSimple_Calculate("SUM", new Array ("linea.importe"));'
    ) == Simple("SUM", ("linea.importe",))


def test_the_simplified_notation_is_recognised():
    found = parse_calculation(
        '/** BVCALC cantidad * precio EVCALC **/ event.value = AFMakeNumber(getField("x"));'
    )
    assert isinstance(found, Expression)
    assert found.fields() == ("cantidad", "precio")
    escaped = parse_calculation(r"/** BVCALC Precio\ unidad * 2 EVCALC **/")
    assert escaped.fields() == ("Precio unidad",)


@pytest.mark.parametrize(
    "script",
    [
        None,
        "",
        'event.value = this.getField("a").value * 2;',
        'AFSimple_Calculate("SUM", new Array ("a")); app.alert("x");',
        'AFSimple_Calculate("COUNT", new Array ("a"));',
        'AFSimple_Calculate("SUM", new Array ());',
        'AFSimple_Calculate("SUM", lista);',
        "/** BVCALC a * EVCALC **/",
        "/** BVCALC (a + b EVCALC **/",
        "/** BVCALC a b EVCALC **/",
    ],
)
def test_other_scripts_are_not_calculated(script):
    assert parse_calculation(script) is None


def _values(known: dict[str, list]):
    return lambda name: known.get(name, [None])


def test_simple_calculations_work_out_like_acrobat():
    known = _values({"a": [2.0], "b": [None], "c": [5.0]})
    names = ("a", "b", "c")
    assert Simple("SUM", names).work_out(known) == 7
    assert Simple("PRD", ("a", "c")).work_out(known) == 10
    assert Simple("AVG", names).work_out(known) == pytest.approx(7 / 3)  # empty counts as 0
    assert Simple("MIN", names).work_out(known) == 0
    assert Simple("MAX", names).work_out(known) == 5


@pytest.mark.parametrize(
    ("notation", "result"),
    [
        ("a * b", 6.0),
        ("a + b * c", 2 + 3 * 4),
        ("(a + b) * c", 20.0),
        ("a - b - c", -5.0),
        ("c / a", 2.0),
        ("-a + 10", 8.0),
        ("a * 1.5", 3.0),
        ("c / vacio", None),  # divided by zero: nothing to show
    ],
)
def test_the_simplified_notation_works_out(notation, result):
    known = _values({"a": [2.0], "b": [3.0], "c": [4.0], "vacio": [None]})
    found = parse_calculation(f"/** BVCALC {notation} EVCALC **/")
    assert found.work_out(known) == result


def test_numbers_are_kept_as_short_as_they_are():
    assert form_calc.number_text(3.0) == "3"
    assert form_calc.number_text(0.1 + 0.2) == "0.3"
    assert form_calc.number_text(1234.5) == "1234.5"
    assert form_calc.number_text(-0.0) == "0"
    assert form_calc.number_text(None) == ""
    assert form_calc.number_text(float("inf")) == ""
    assert form_calc.number_text(Decimal("12.50")) == "12.5"


# ---- a whole invoice ----


@pytest.fixture
def invoice(sample, tmp_path):
    path = tmp_path / "factura.pdf"
    shutil.copy(sample("factura.pdf"), path)
    doc = pymupdf.open(path)
    yield doc
    doc.close()


def values(doc) -> dict[str, str]:
    return {field.name: field.value for field in page_fields(doc, 0)}


def shown(doc, name: str) -> str:
    """What the page shows in a field (its look, as other readers draw it)."""
    widget = next(w for w in doc[0].widgets() if w.field_name == name)
    return doc[0].get_textbox(widget.rect).strip()


def fill(doc, name: str, value: str):
    before = values(doc)[name]
    order = FillField(0, name, TEXT, before, value)
    order.apply(doc)
    return order


def test_the_invoice_knows_which_fields_are_worked_out(invoice):
    fields = {field.name: field for field in page_fields(invoice, 0)}
    worked_out = {name for name, field in fields.items() if field.calculated}
    assert worked_out == {"importe1", "importe2", "importe3", "base", "iva", "total"}
    assert fields["precio1"].format == EURO
    assert fields["fecha"].format == DateFormat("dd/mm/yyyy")
    assert fields["tipo_iva"].format == NumberFormat(0, 2, percent=True)
    assert fields["concepto1"].format is None


def test_filling_the_lines_works_out_the_total(invoice):
    fill(invoice, "cantidad1", "3")
    fill(invoice, "precio1", "1234.5")
    fill(invoice, "cantidad2", "2")
    fill(invoice, "precio2", "10.25")
    got = values(invoice)
    assert got["importe1"] == "3703.5"
    assert got["importe2"] == "20.5"
    assert got["base"] == "3724"
    assert got["iva"] == "782.04"
    assert got["total"] == "4506.04"
    assert shown(invoice, "total") == "4.506,04 €"
    assert shown(invoice, "precio1") == "1.234,50 €"
    assert shown(invoice, "tipo_iva") == "21%"


def test_undoing_gives_back_the_totals_there_were(invoice):
    fill(invoice, "cantidad1", "2")
    order = fill(invoice, "precio1", "100")
    assert values(invoice)["total"] == "242"
    order.undo(invoice)
    assert values(invoice)["total"] == "0"
    assert shown(invoice, "total") == "0,00 €"
    order.apply(invoice)
    assert values(invoice)["total"] == "242"


def test_a_change_of_vat_changes_the_total(invoice):
    fill(invoice, "cantidad1", "1")
    fill(invoice, "precio1", "100")
    fill(invoice, "tipo_iva", "0.1")
    assert values(invoice)["iva"] == "10"
    assert values(invoice)["total"] == "110"
    assert shown(invoice, "tipo_iva") == "10%"


def test_several_fields_at_once_work_out_once_more(invoice):
    order = FillFields(
        (
            FillField(0, "cantidad1", TEXT, "", "4"),
            FillField(0, "precio1", TEXT, "", "2.5"),
        )
    )
    order.apply(invoice)
    assert values(invoice)["total"] == "12.1"
    order.undo(invoice)
    assert values(invoice)["total"] == "0"


def test_the_change_comes_back_from_the_journal_with_its_totals(invoice):
    fill(invoice, "cantidad1", "5")
    order = command_from_dict(FillField(0, "precio1", TEXT, "", "3").to_dict())
    order.apply(invoice)
    assert values(invoice)["total"] == "18.15"


def test_saved_values_stay_plain_and_look_formatted_in_every_reader(invoice, tmp_path):
    fill(invoice, "cantidad1", "2")
    fill(invoice, "precio1", "1234.5")
    fill(invoice, "fecha", "01/02/2026")
    saved = tmp_path / "rellena.pdf"
    invoice.save(saved)
    with pymupdf.open(saved) as again:
        got = values(again)
        assert got["precio1"] == "1234.5"  # the value, as Acrobat keeps it
        assert got["total"] == "2987.49"
        assert got["fecha"] == "01/02/2026"
        assert shown(again, "precio1") == "1.234,50 €"  # how it looks
        assert shown(again, "total") == "2.987,49 €"
        # The scripts are still there, for Adobe to go on with them.
        catalog = again.pdf_catalog()
        assert again.xref_get_key(catalog, "AcroForm/CO")[0] == "array"


def test_emptying_a_price_empties_its_line(invoice):
    fill(invoice, "cantidad1", "2")
    fill(invoice, "precio1", "10")
    fill(invoice, "precio1", "")
    got = values(invoice)
    assert got["precio1"] == ""
    assert shown(invoice, "precio1") == ""
    assert got["importe1"] == "0"
    assert got["total"] == "0"


def test_a_document_without_calculations_is_left_alone(sample):
    with pymupdf.open(sample("formulario.pdf")) as doc:
        assert form_calc.calculated_fields(doc) == []
        assert form_calc.recalculate(doc) == []
        assert not any(field.calculated for field in page_fields(doc, 0))


def _form_with(scripts: dict[str, str | None], formats: dict[str, str] | None = None):
    doc = pymupdf.open()
    page = doc.new_page()
    top = 50
    for name, calc in scripts.items():
        widget = pymupdf.Widget()
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        widget.field_name = name
        widget.rect = pymupdf.Rect(100, top, 300, top + 20)
        if calc:
            widget.script_calc = calc
        if formats and name in formats:
            widget.script_format = formats[name]
        page.add_widget(widget)
        top += 30
    return pymupdf.open("pdf", doc.tobytes())


def test_a_script_of_its_own_is_not_run_and_its_field_is_filled_by_hand():
    doc = _form_with({"a": None, "raro": 'event.value = this.getField("a").value * 3;'})
    fields = {field.name: field for field in page_fields(doc, 0)}
    assert not fields["raro"].calculated
    FillField(0, "a", TEXT, "", "2").apply(doc)
    assert values(doc)["raro"] == ""
    FillField(0, "raro", TEXT, "", "lo que diga").apply(doc)
    assert values(doc)["raro"] == "lo que diga"


def test_a_total_of_the_fields_under_a_name():
    doc = pymupdf.open()
    page = doc.new_page()
    for index, name in enumerate(("linea.1", "linea.2", "total")):
        widget = pymupdf.Widget()
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        widget.field_name = name
        widget.rect = pymupdf.Rect(100, 50 + 30 * index, 300, 70 + 30 * index)
        if name == "total":
            widget.script_calc = 'AFSimple_Calculate("SUM", new Array ("linea"));'
        page.add_widget(widget)
    doc = pymupdf.open("pdf", doc.tobytes())
    names = {field.name for field in page_fields(doc, 0)}
    first = next(name for name in names if name.endswith("1"))
    second = next(name for name in names if name.endswith("2"))
    FillField(0, first, TEXT, "", "4").apply(doc)
    FillField(0, second, TEXT, "", "6").apply(doc)
    assert values(doc)["total"] == "10"


def test_a_total_of_itself_is_not_worked_out():
    doc = _form_with({"a": None, "t": 'AFSimple_Calculate("SUM", new Array ("a", "t"));'})
    FillField(0, "a", TEXT, "", "2").apply(doc)
    assert values(doc)["t"] == ""


def test_totals_follow_on_other_pages_too():
    doc = pymupdf.open()
    for number, (name, calc) in enumerate(
        (("precio", None), ("total", 'AFSimple_Calculate("SUM", new Array ("precio"));'))
    ):
        page = doc.new_page()
        widget = pymupdf.Widget()
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        widget.field_name = name
        widget.rect = pymupdf.Rect(100, 50, 300, 70)
        if calc:
            widget.script_calc = calc
        page.add_widget(widget)
        assert page.number == number
    doc = pymupdf.open("pdf", doc.tobytes())
    changed = FillField(0, "precio", TEXT, "", "9").apply(doc)
    assert changed == [0, 1]
    assert {field.name: field.value for field in page_fields(doc, 1)}["total"] == "9"
