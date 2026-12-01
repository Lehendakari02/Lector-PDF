"""Tests for «Guardar una copia sin anotaciones»."""

import shutil

import pymupdf
import pytest

from app.core import file_work
from app.core.bookmarks import AddBookmark
from app.core.clean_copy import CleanError, Options, clean, clean_name, look
from app.core.combine import NeedsPassword, Source
from app.core.commands import AddMarkup, Mark, new_name
from app.core.doc_links import AddDocLink
from app.core.drawing import new_ink
from app.core.forms import TEXT, FillField
from app.core.margins import MARGINS_KEY, AddMargin
from app.core.notes import new_note, new_text_box
from app.core.pictures import AddPicture
from app.core.sheets import is_sheet, new_sheet

SECRET = "mi apunte secreto"


def signature() -> bytes:
    """A small picture, as a handwritten signature is kept."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 10), True)
    pix.clear_with(0)
    pix.set_rect(pymupdf.IRect(5, 4, 35, 6), (20, 40, 160, 255))
    return pix.tobytes("png")


def studied(path):
    """The BOE sample worked on as one studies: marks, a note, a text box, a
    drawing, a link to another document, a bookmark, a signature, a margin,
    a ruled sheet, and a note of another program."""
    doc = pymupdf.open(path)
    AddMarkup("highlight", (Mark(0, ((72, 100, 300, 112),), new_name()),), (1, 1, 0)).apply(doc)
    new_note(0, (400, 300), SECRET).apply(doc)
    new_text_box(1, (80, 200), "otro apunte").apply(doc)
    new_ink(1, [[(100, 100), (150, 160), (200, 120)]]).apply(doc)
    AddDocLink(0, ((72.0, 400.0, 200.0, 412.0),), "Ley.pdf", 2, None, "enlace").apply(doc)
    AddBookmark(2, 100.0, "Artículo 14", "b1").apply(doc)
    AddPicture(1, (100.0, 500.0, 240.0, 540.0), signature(), new_name(), "Firma").apply(doc)
    AddMargin((0, 1), 0.0, 120.0, 0.0, "margen").apply(doc)
    new_sheet(1).apply(doc)
    other = doc[3].add_text_annot((100, 100), "de otra persona")  # another program
    other.update()
    doc.saveIncr()  # as Guardar does: what was there before stays inside the file
    doc.close()
    return path


@pytest.fixture
def tema(tmp_path, sample):
    path = tmp_path / "Tema 6.pdf"
    shutil.copy(sample("boe.pdf"), path)
    return path


def flat(rects):
    return [number for rect in rects for number in rect]


def annotation_types(doc):
    return [annot.type[1] for page in doc for annot in page.annots()]


def test_looking_counts_each_kind(tema):
    with pymupdf.open(tema) as original:
        pages = original.page_count
    findings = look(Source(studied(tema)))
    assert findings.own == 5  # mark, note, text box, drawing, link
    assert findings.pictures == 1
    assert findings.theirs == 1
    assert findings.bookmarks == 1
    assert findings.margins == 2
    assert findings.sheets == 1
    assert findings.anything and not findings.signed
    with pymupdf.open(tema) as doc:
        assert doc.page_count == pages + 1


def test_by_default_only_ones_own_go_and_the_copy_is_like_the_original(tema, sample):
    with pymupdf.open(sample("boe.pdf")) as original:
        sizes = [tuple(page.rect) for page in original]
        toc = original.get_toc()
        words = original[0].get_text()
    studied(tema)
    before = tema.read_bytes()
    report = clean(Source(tema), clean_name(tema))
    assert tema.read_bytes() == before, "the document itself is never touched"
    assert report.target.name == "Tema 6 (sin anotaciones).pdf"
    assert (report.annotations, report.bookmarks, report.margins, report.sheets) == (5, 1, 2, 1)
    assert report.margins_left == 0
    with pymupdf.open(report.target) as copy:
        assert flat([page.rect for page in copy]) == pytest.approx(flat(sizes))
        assert copy.get_toc() == toc, "the document's own index stays, the bookmarks go"
        assert copy[0].get_text() == words
        # The signature (a picture) and the note of another program stay.
        assert sorted(annotation_types(copy)) == ["Stamp", "Text"]
        assert not any(is_sheet(copy, n) for n in range(copy.page_count))
        assert all(copy.xref_get_key(page.xref, MARGINS_KEY)[0] == "null" for page in copy)
        assert not [link for link in copy[0].get_links() if link["kind"] == pymupdf.LINK_GOTOR]
    # Taken away for real: not even an old version inside the file keeps it.
    assert SECRET.encode() not in report.target.read_bytes()
    assert b"lectorpdf-" not in report.target.read_bytes()


def test_everything_goes_when_asked(tema):
    studied(tema)
    report = clean(Source(tema), tema.with_name("limpio.pdf"), Options(True, True, True))
    assert report.annotations == 7
    with pymupdf.open(report.target) as copy:
        assert annotation_types(copy) == []


def test_margins_and_sheets_can_stay(tema):
    studied(tema)
    with pymupdf.open(tema) as worked:
        sizes = [tuple(page.rect) for page in worked]
    report = clean(Source(tema), tema.with_name("limpio.pdf"), Options(additions=False))
    assert (report.margins, report.sheets) == (0, 0)
    with pymupdf.open(report.target) as copy:
        assert flat([page.rect for page in copy]) == pytest.approx(flat(sizes))


def test_a_margin_whose_room_is_not_written_is_counted(tema):
    with pymupdf.open(tema) as doc:
        AddMargin((0,), 0.0, 100.0, 0.0, "viejo").apply(doc)
        # As a margin added before its room was written in the page.
        doc.xref_set_key(doc[0].xref, "LectorPDFMarginRoom", "null")
        doc.saveIncr()
    report = clean(Source(tema), tema.with_name("limpio.pdf"))
    assert (report.margins, report.margins_left) == (0, 1)


def test_form_fields_and_what_is_filled_stay(sample, tmp_path):
    path = tmp_path / "f.pdf"
    shutil.copy(sample("formulario.pdf"), path)
    with pymupdf.open(path) as doc:
        FillField(0, "nombre", TEXT, "", "María Ejemplo").apply(doc)
        new_note(0, (400, 700), SECRET).apply(doc)
        doc.saveIncr()
    report = clean(Source(path), tmp_path / "limpio.pdf", Options(theirs=True, pictures=True))
    assert report.annotations == 1
    with pymupdf.open(report.target) as copy:
        values = {widget.field_name: widget.field_value for widget in copy[0].widgets()}
        assert values["nombre"] == "María Ejemplo"
        assert len(values) == 7


def test_a_protected_document_keeps_its_password(sample, tmp_path):
    path = tmp_path / "c.pdf"
    shutil.copy(sample("con-contrasena.pdf"), path)
    with pytest.raises(NeedsPassword):
        clean(Source(path), tmp_path / "limpio.pdf")
    report = clean(Source(path, "lector"), tmp_path / "limpio.pdf")
    with pymupdf.open(report.target) as copy:
        assert copy.needs_pass and copy.authenticate("lector")


def test_the_copy_never_goes_over_the_original(tema):
    with pytest.raises(CleanError):
        clean(Source(tema), tema)


def test_options_go_to_the_other_process_and_back():
    for options in (Options(), Options(True, True, False), Options(False, True, True)):
        assert Options.from_text(options.as_text()) == options
    assert Options.from_text("rubbish") == Options()


def test_it_runs_in_its_own_process_as_the_other_copies(tema):
    studied(tema)
    target = tema.with_name("limpio.pdf")
    answer = file_work.run(file_work.CLEAN, str(tema), None, str(target), Options().as_text())
    assert answer[0] == "cleaned" and answer[1].annotations == 5
    assert target.exists()
