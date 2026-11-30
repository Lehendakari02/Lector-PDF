"""Cambiar el tamaño de las páginas (task E5)."""

import pymupdf

from app.core.commands import command_from_dict
from app.core.page_size import ResizePages, planned

A4 = (595.28, 841.89)


def _doc():
    doc = pymupdf.open()
    big = doc.new_page(width=842, height=1191)  # A3
    big.insert_text((100, 200), "Artículo uno")
    big.add_highlight_annot(big.search_for("Artículo")[0])
    big.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(100, 300, 200, 320),
                     "uri": "https://example.org"})  # fmt: skip
    doc.new_page(width=612, height=792).insert_text((72, 72), "Carta")  # Letter
    doc.new_page(width=842, height=595).insert_text((72, 72), "Tumbada")  # A4 lying down
    return doc


def test_pages_become_a4_and_keep_their_notes_over_the_text():
    doc = _doc()
    wide = doc[0].search_for("Artículo")[0].width
    order = ResizePages(tuple(planned(doc, [0, 1, 2], A4)))
    assert order.pages() == [0, 1], "the A4 lying down is already A4"
    order = command_from_dict(order.to_dict())
    order.apply(doc)
    page = doc[0]
    assert abs(page.rect.width - A4[0]) < 1 and abs(page.rect.height - A4[1]) < 1
    word = page.search_for("Artículo")[0]
    mark = page.first_annot.rect
    assert abs(mark.x0 - word.x0) < 3 and abs(mark.y1 - word.y1) < 3
    assert abs(word.width - wide * A4[0] / 842) < 1, "the text is smaller, in proportion"
    link = page.get_links()[0]["from"]
    assert link.width < 100 * 0.8
    assert "Carta" in doc[1].get_text()
    assert abs(order.size_change(False)[0][0] - (A4[0] - 842)) < 1


def test_undo_puts_back_the_page_as_it_was():
    doc = _doc()
    first = doc[0]
    before = first.first_annot.rect
    order = ResizePages(tuple(planned(doc, [0, 1], A4)))
    order.apply(doc)
    order.undo(doc)
    page = doc.reload_page(first)
    assert page.rect.width == 842 and doc[1].rect.width == 612
    assert page.first_annot.rect == before
    assert page.search_for("Artículo")[0].width > 35


def test_the_result_is_a_valid_pdf(tmp_path):
    doc = _doc()
    ResizePages(tuple(planned(doc, [0, 1], A4))).apply(doc)
    target = tmp_path / "a4.pdf"
    doc.save(target, garbage=3)
    with pymupdf.open(target) as again:
        assert [round(again[n].rect.width) for n in range(3)] == [595, 595, 842]
        assert "Artículo uno" in again[0].get_text()
