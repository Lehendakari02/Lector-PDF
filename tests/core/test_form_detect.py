"""«Buscar huecos» (R.9): where a form without fields is meant to be filled."""

import pymupdf
import pytest

from app.core.form_design import CHECK, DATE, SIGNATURE, TEXT, AddField, page_design_fields
from app.core.form_detect import find_gaps, label_near, specs_for


def flat_form(path):
    """A form made on a computer, with no fields: lines, «____», boxes, a
    table, check boxes, a grey box, a date and a place to sign."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 60), "SOLICITUD DE INSCRIPCIÓN", fontsize=14)
    page.insert_text((50, 100), "Nombre:")
    page.draw_line((100, 102), (300, 102), width=0.6)
    page.insert_text((320, 100), "DNI:")
    page.draw_line((345, 102), (540, 102), width=0.6)
    page.insert_text((50, 130), "Domicilio: _________________________________________")
    page.insert_text((50, 160), "Texto subrayado normal")
    page.draw_line((50, 162), (170, 162), width=0.5)
    page.draw_rect((50, 180, 300, 200), width=0.7)
    page.insert_text((50, 176), "Correo electrónico", fontsize=8)
    page.draw_rect((320, 180, 540, 200), width=0.7)
    page.insert_text((323, 193), "Teléfono:", fontsize=9)
    page.draw_rect((50, 220, 60, 230), width=0.7)
    page.insert_text((65, 229), "Acepto las condiciones", fontsize=9)
    page.draw_rect((200, 220, 210, 230), width=0.7)
    page.insert_text((215, 229), "Quiero recibir noticias", fontsize=9)
    for row in range(4):
        page.draw_line((50, 260 + row * 20), (540, 260 + row * 20), width=0.6)
    for x in (50, 200, 370, 540):
        page.draw_line((x, 260), (x, 320), width=0.6)
    page.insert_text((53, 274), "Concepto", fontsize=9)
    page.insert_text((203, 274), "Cantidad", fontsize=9)
    page.insert_text((373, 274), "Importe", fontsize=9)
    page.draw_rect((50, 350, 540, 430), width=0.7)
    page.insert_text((53, 362), "Observaciones", fontsize=9)
    page.draw_rect((50, 450, 250, 470), color=None, fill=(0.9, 0.9, 0.95))
    page.insert_text((50, 446), "Profesión", fontsize=8)
    page.insert_text((50, 520), "Fecha:")
    page.draw_line((85, 522), (200, 522), width=0.6)
    page.draw_line((320, 560), (520, 560), width=0.6)
    page.insert_text((370, 572), "Firma del solicitante", fontsize=9)
    page.insert_text((50, 620), "Capítulo 1 ..................... 5")
    doc.save(path)
    return path


def scanned(source, path):
    """The same form printed and scanned: one picture, no text."""
    with pymupdf.open(source) as doc:
        picture = doc[0].get_pixmap(dpi=200, colorspace=pymupdf.csGRAY)
        out = pymupdf.open()
        page = out.new_page(width=doc[0].rect.width, height=doc[0].rect.height)
        page.insert_image(page.rect, pixmap=picture)
        out.save(path)
    return path


@pytest.fixture
def form_path(tmp_path):
    return flat_form(tmp_path / "plano.pdf")


def gaps_of(path, page=0):
    with pymupdf.open(path) as doc:
        return find_gaps(doc, page)


def named(gaps):
    return {gap.label: gap for gap in gaps}


def test_the_gaps_of_a_flat_form_are_found_with_their_names(form_path):
    found = named(gaps_of(form_path))
    assert found["Nombre:"].kind == TEXT and found["Nombre:"].source == "line"
    x0, y0, x1, y1 = found["Nombre:"].rect
    assert (round(x0), round(x1)) == (100, 300) and y1 <= 102 and y1 - y0 >= 12
    assert found["DNI:"].kind == TEXT
    assert found["Domicilio:"].source == "text"  # «____» in the text
    assert found["Correo electrónico"].source == "box"
    assert found["Teléfono:"].rect[0] > 360, "beside its label, inside the box"
    assert found["Acepto las condiciones"].kind == CHECK
    assert found["Quiero recibir noticias"].kind == CHECK
    assert found["Observaciones"].multiline
    assert found["Profesión"].source == "fill"
    assert found["Fecha:"].kind == DATE
    assert found["Firma del solicitante"].kind == SIGNATURE


def test_what_is_not_a_gap_is_left_alone(form_path):
    gaps = gaps_of(form_path)
    # An underlined text, the title, the headings of the table and the dots of
    # an index are not gaps.
    for gap in gaps:
        assert not (155 < gap.rect[3] < 165), "an underlined text is not a line to write on"
        assert gap.rect[1] > 70, "nothing in the title"
        assert not (605 < gap.rect[3] < 625), "the dots of an index"
    table = [gap for gap in gaps if gap.rect[1] >= 260 and gap.rect[3] <= 320]
    assert len(table) == 6, "the two empty rows, not the headings"
    assert {gap.label for gap in table} == {"Concepto", "Cantidad", "Importe"}


def test_a_scanned_form_has_its_lines_and_boxes_found(form_path, tmp_path):
    gaps = gaps_of(scanned(form_path, tmp_path / "escaneado.pdf"))
    kinds = [gap.kind for gap in gaps]
    assert kinds.count(CHECK) == 2, "the two check boxes, not the letters"
    assert len([gap for gap in gaps if gap.source == "line"]) >= 4
    assert len([gap for gap in gaps if gap.source == "box"]) >= 9


def test_a_document_that_is_not_a_form_has_no_gaps(sample):
    with pymupdf.open(sample("boe.pdf")) as doc:
        assert [find_gaps(doc, page) for page in range(4)] == [[], [], [], []]


def test_a_page_with_fields_has_no_gaps_where_they_are(form_path):
    with pymupdf.open(form_path) as doc:
        first = find_gaps(doc, 0)
        specs = specs_for([(0, gap) for gap in first], set())
        for page, spec in specs:
            AddField(page, spec).apply(doc)
        assert find_gaps(doc, 0) == []
        assert len(page_design_fields(doc, 0)) == len(first)


def test_fields_are_named_after_their_labels_once_each(form_path):
    with pymupdf.open(form_path) as doc:
        gaps = [(0, gap) for gap in find_gaps(doc, 0)]
    specs = [spec for _page, spec in specs_for(gaps, {"Nombre"})]
    names = [spec.name for spec in specs]
    assert len(names) == len(set(names))
    assert "Nombre 2" in names, "«Nombre» was taken"
    assert "Concepto" in names and "Concepto 2" in names
    assert all(not spec.border for spec in specs if spec.kind != SIGNATURE)
    date = next(spec for spec in specs if spec.kind == DATE)
    assert date.date_format == "dd/mm/yyyy"


def test_a_field_put_by_hand_takes_its_label():
    from app.core.search import PageText

    text = "Nombre: "
    boxes = [(50 + 6 * i, 90, 56 + 6 * i, 102) for i in range(len(text))]
    page_text = PageText(text, boxes, [0] * len(text))
    assert label_near(page_text, (100, 85, 300, 103), TEXT) == "Nombre"
    assert label_near(None, (100, 85, 300, 103), TEXT) == ""


def test_a_damaged_page_has_no_gaps():
    class Broken:
        def __getitem__(self, number):
            raise RuntimeError("broken")

    assert find_gaps(Broken(), 0) == []
