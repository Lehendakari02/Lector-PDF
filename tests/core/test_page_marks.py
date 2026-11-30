"""Tests for page numbers, headers, footers and watermarks (task O.9)."""

import pymupdf
import pytest

from app.core.commands import CommandError, command_from_dict
from app.core.page_marks import (
    BOTTOM_CENTER,
    BOTTOM_RIGHT,
    NUMBER_STYLES,
    PAGE,
    TOP_LEFT,
    TOP_RIGHT,
    TOTAL,
    PageMarks,
    Watermark,
    filled,
    has_marks,
    page_number_text,
    place_texts,
    preview,
    remove_all,
    watermark_size,
)


def make(count=4, text="cuerpo"):
    doc = pymupdf.open()
    for number in range(count):
        page = doc.new_page()
        page.insert_text((72, 100), f"{text} {number}")
    return doc


def words(page):
    return page.get_text().split()


def numbers(count=4, **changes):
    values = dict(
        texts=((BOTTOM_CENTER, f"Página {PAGE} de {TOTAL}"),),
        first=0,
        last=count - 1,
        count=count,
    )
    values.update(changes)
    return PageMarks(**values)


def reopened(doc):
    return pymupdf.open("pdf", doc.tobytes(garbage=3))


def test_every_page_gets_its_number():
    doc = make()
    numbers().apply(doc)
    for number, page in enumerate(doc):
        assert words(page)[-4:] == ["Página", str(number + 1), "de", "4"]
    assert has_marks(doc)


def test_the_number_is_at_the_bottom_in_the_middle():
    doc = make()
    numbers().apply(doc)
    page = doc[0]
    found = page.search_for("Página 1 de 4")[0]
    assert found.y0 > page.rect.height - 60, "near the bottom"
    middle = (found.x0 + found.x1) / 2
    assert middle == pytest.approx(page.rect.width / 2, abs=2)


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_turned_pages_have_it_where_they_are_seen(rotation):
    doc = make(1)
    doc[0].set_cropbox(pymupdf.Rect(30, 40, 500, 700))  # cut too: the hard case
    doc[0].set_rotation(rotation)
    PageMarks(texts=((BOTTOM_RIGHT, "ABC"),), count=1).apply(doc)
    page = doc[0]
    found = page.search_for("ABC")[0] * page.rotation_matrix  # as shown
    shown = page.rect
    assert found.y1 > shown.height - 50 and found.y1 < shown.height, "at the foot"
    assert found.x1 > shown.width - 50 and found.x1 < shown.width, "on the right"
    assert found.width > found.height, "written level, not on its side"


def test_header_footer_and_a_range_starting_at_another_number():
    doc = make(5)
    texts = place_texts(
        [(TOP_LEFT, "Contrato de alquiler"), (TOP_RIGHT, PAGE), (TOP_RIGHT, "Anexo")]
    )
    assert texts == ((TOP_LEFT, "Contrato de alquiler"), (TOP_RIGHT, f"{PAGE}     Anexo"))
    PageMarks(texts=texts, first=1, last=3, start=1, count=5).apply(doc)
    assert words(doc[0]) == ["cuerpo", "0"], "the cover is left as it was"
    assert words(doc[4]) == ["cuerpo", "4"]
    assert "Contrato" in words(doc[1]) and words(doc[1])[-2:] == ["1", "Anexo"]
    assert words(doc[3])[-2:] == ["3", "Anexo"]
    header = doc[2].search_for("Contrato")[0]
    assert header.y1 < 60


def test_texts_are_filled_and_styles_shown():
    assert filled(f"Página {PAGE} de {TOTAL}", 3, 9) == "Página 3 de 9"
    assert filled("{pagina}/{total}", 3, 9) == "3/9", "without the accent too"
    assert page_number_text(NUMBER_STYLES[2]) == "Página 1 de 12"
    assert place_texts([(BOTTOM_CENTER, "  "), (TOP_LEFT, " a   b ")]) == ((TOP_LEFT, "a b"),)


def test_spanish_letters_and_a_long_text_fit():
    doc = make(1)
    long = "Solicitud de autorización de ñandúes " * 8
    PageMarks(texts=((TOP_LEFT, long), (BOTTOM_CENTER, "¿Año? ¡Sí! 25 €")), count=1).apply(doc)
    page = doc[0]
    text = page.get_text()
    assert "¿Año? ¡Sí! 25 €" in text
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            assert line["bbox"][2] <= page.rect.width + 0.5, "nothing outside the page"


def test_the_watermark_crosses_the_page_and_lets_the_text_be_read():
    doc = make(2)
    PageMarks(watermark=Watermark("COPIA"), first=0, last=1, count=2).apply(doc)
    page = doc[0]
    assert "COPIA" in words(page) and "cuerpo" in words(page)
    spans = [
        span
        for block in page.get_text("rawdict")["blocks"]
        for line in block.get("lines", [])
        for span in line["spans"]
        if span["font"].startswith("Helvetica-Bold")
    ]
    assert spans, "in bold Helvetica"
    line = next(
        line
        for block in page.get_text("dict")["blocks"]
        for line in block.get("lines", [])
        if "COPIA" in "".join(span["text"] for span in line["spans"])
    )
    dx, dy = line["dir"]
    assert dx > 0.5 and dy < -0.5, "diagonal, going up to the right"
    # Seen through: the page under it is not covered with solid grey.
    middle = pymupdf.Rect(200, 300, 400, 550)  # nothing else there
    picture = page.get_pixmap(dpi=30, colorspace=pymupdf.csGRAY, clip=middle)
    assert min(picture.samples) > 140, "light: what is below is still read"
    assert min(picture.samples) < 245, "but it is seen"


def test_a_horizontal_watermark_and_its_sizes():
    doc = make(1)
    mark = Watermark("BORRADOR", diagonal=False, size=1.0)
    PageMarks(watermark=mark, count=1).apply(doc)
    line = next(
        line
        for block in doc[0].get_text("dict")["blocks"]
        for line in block.get("lines", [])
        if "BORRADOR" in "".join(span["text"] for span in line["spans"])
    )
    assert line["dir"] == pytest.approx((1, 0))
    assert line["bbox"][0] > 0 and line["bbox"][2] < doc[0].rect.width
    small = watermark_size(595, 842, Watermark("BORRADOR", size=0.45))
    big = watermark_size(595, 842, Watermark("BORRADOR", size=1.0))
    assert small < big
    assert watermark_size(595, 842, Watermark("   ")) == 0


def test_putting_them_again_replaces_the_old_ones():
    doc = make(3)
    numbers(3).apply(doc)
    again = numbers(3, texts=((BOTTOM_RIGHT, PAGE),), watermark=Watermark("COPIA"))
    again.apply(doc)
    assert words(doc[1]) == ["cuerpo", "1", "COPIA", "2"], "one number, not two"
    again.undo(doc)
    assert words(doc[1])[-4:] == ["Página", "2", "de", "3"], "the first ones come back"


def test_remove_and_undo():
    doc = make(3)
    first = numbers(3, watermark=Watermark("CONFIDENCIAL"))
    first.apply(doc)
    removal = remove_all(3)
    assert removal.empty
    removal.apply(doc)
    assert [words(page) for page in doc] == [["cuerpo", str(n)] for n in range(3)]
    assert not has_marks(doc)
    removal.undo(doc)
    assert "CONFIDENCIAL" in words(doc[2])
    first.undo(doc)
    assert [words(page) for page in doc] == [["cuerpo", str(n)] for n in range(3)]


def test_other_programs_marks_are_not_touched():
    doc = make(1)
    page = doc[0]
    page.insert_text((300, 820), "Pie de otro programa")
    order = numbers(1)
    order.apply(doc)
    remove_all(1).apply(doc)
    assert "otro" in words(doc[0]) and "Página" not in words(doc[0])


def test_saved_and_opened_again_then_undone():
    doc = reopened(make(3))
    order = numbers(3, watermark=Watermark("COPIA"))
    order.apply(doc)
    saved = reopened(doc)
    assert has_marks(saved)
    assert words(saved[2])[-4:] == ["Página", "3", "de", "3"]
    order.apply(saved)  # recovered from the journal after it was saved: nothing twice
    assert words(saved[2]).count("COPIA") == 1
    order.undo(saved)
    assert [words(page) for page in saved] == [["cuerpo", str(n)] for n in range(3)]
    remove_all(3).apply(saved)  # the program opens it later and takes them away
    assert not has_marks(saved)


def test_journal_round_trip():
    order = numbers(watermark=Watermark("COPIA", (1, 0, 0), 0.5, False, 0.45), start=7)
    again = command_from_dict(order.to_dict())
    assert again == order
    removal = remove_all(2)
    assert command_from_dict(removal.to_dict()) == removal


def test_wrong_pages_and_places_are_refused():
    doc = make(2)
    with pytest.raises(CommandError):
        numbers(2, last=5).apply(doc)
    with pytest.raises(CommandError):
        PageMarks(texts=(("middle", "x"),), count=2).apply(doc)
    assert not has_marks(doc)


def test_inherited_resources_and_shared_contents(sample):
    """A real PDF (the BOE): its pages keep their letters and pictures."""
    with pymupdf.open(sample("boe.pdf")) as doc:
        before = [page.get_text() for page in doc]
        count = doc.page_count
        PageMarks(
            texts=((BOTTOM_RIGHT, f"{PAGE}/{TOTAL}"),),
            watermark=Watermark("COPIA"),
            last=count - 1,
            count=count,
        ).apply(doc)
        for number, page in enumerate(doc):
            text = page.get_text()
            assert before[number].split()[:20] == text.split()[:20]
            assert f"{number + 1}/{count}" in text


def test_a_form_stays_a_form(sample, tmp_path):
    with pymupdf.open(sample("formulario.pdf")) as doc:
        last = doc.page_count - 1
        PageMarks(watermark=Watermark("COPIA"), count=last + 1, last=last).apply(doc)
        doc.save(tmp_path / "copia.pdf")
    with pymupdf.open(tmp_path / "copia.pdf") as again:
        assert "COPIA" in again[0].get_text()
        assert list(again[0].widgets()), "the form is still a form"


def test_preview_does_not_change_the_file(sample, tmp_path):
    path = tmp_path / "boe.pdf"
    path.write_bytes(sample("boe.pdf").read_bytes())
    before = path.read_bytes()
    order = numbers(1, last=0, watermark=Watermark("COPIA"))
    png = preview(path, None, 0, order, 300)
    assert png.startswith(b"\x89PNG")
    assert path.read_bytes() == before
    picture = pymupdf.Pixmap(png)
    assert picture.width == 300
