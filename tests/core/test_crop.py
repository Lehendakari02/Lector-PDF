"""Recortar páginas: the /CropBox, and Deshacer."""

import pymupdf

from app.core.commands import command_from_dict
from app.core.crop import CropPages, crop_boxes, shown_box


def _doc(rotation: int = 0):
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page(width=600, height=800)
        page.draw_rect(pymupdf.Rect(100, 150, 500, 650), fill=(0, 0, 0))  # what is printed
        page.set_rotation(rotation)
    return doc


def test_room_is_taken_off_the_sides_as_shown_and_undone():
    doc = _doc()
    crops = crop_boxes(doc, [0], ("room", 10, 20, 30, 40))
    assert len(crops) == 1
    order = CropPages(tuple(crops))
    order.apply(doc)
    # PDF boxes go up: the top (20) comes off y1, the bottom (40) off y0.
    assert shown_box(doc, doc[0]) == (10, 40, 570, 780)
    assert doc[0].rect.width == 560 and doc[0].rect.height == 740
    assert order.size_change(False) == {0: (-40, -60)}
    assert doc[1].rect.width == 600, "only the page asked for"
    order.undo(doc)
    assert doc.xref_get_key(doc[0].xref, "CropBox")[0] == "null"
    assert doc[0].rect.width == 600 and doc[0].rect.height == 800


def test_white_margins_go_down_to_what_is_printed():
    doc = _doc()
    order = CropPages(tuple(crop_boxes(doc, [0, 1], ("auto",))))
    assert order.pages() == [0, 1]
    order.apply(doc)
    width, height = doc[0].rect.width, doc[0].rect.height
    # About 6 mm of paper is left around it (R.6: 3 mm looked glued to the text).
    assert 400 + 2 * 15 <= width <= 400 + 2 * 17 + 6
    assert 500 + 2 * 15 <= height <= 500 + 2 * 17 + 6


def test_the_room_left_around_what_is_printed_can_be_chosen():
    doc = _doc()
    CropPages(tuple(crop_boxes(doc, [0], ("auto", 0.0)))).apply(doc)
    assert 400 <= doc[0].rect.width <= 406
    doc = _doc()
    CropPages(tuple(crop_boxes(doc, [0], ("auto", 50.0)))).apply(doc)
    assert 500 <= doc[0].rect.width <= 506
    doc = _doc()
    # More room than there is white: nothing changes.
    assert crop_boxes(doc, [0], ("auto", 200.0)) == []


def test_a_blank_page_and_a_page_that_would_vanish_are_left_alone():
    doc = pymupdf.open()
    doc.new_page(width=600, height=800)
    assert crop_boxes(doc, [0], ("auto",)) == []
    assert crop_boxes(doc, [0], ("room", 300, 0, 290, 0)) == []


def test_a_turned_page_is_cut_on_the_side_seen():
    doc = _doc(rotation=90)
    shown = doc[0].rect
    assert shown.width == 800  # turned: it is shown lying down
    order = CropPages(tuple(crop_boxes(doc, [0], ("room", 50, 0, 0, 0))))
    order.apply(doc)
    assert doc[0].rect.width == 750 and doc[0].rect.height == 600
    assert order.size_change(False) == {0: (-50, 0)}


def test_the_whole_page_again_and_through_the_journal():
    doc = _doc()
    CropPages(tuple(crop_boxes(doc, [0], ("room", 10, 10, 10, 10)))).apply(doc)
    whole = CropPages(tuple(crop_boxes(doc, [0], ("whole",))))
    again = command_from_dict(whole.to_dict())
    assert again == whole
    again.apply(doc)
    assert doc[0].rect.width == 600
    again.undo(doc)
    assert doc[0].rect.width == 580


def test_the_file_keeps_the_cut_for_other_readers(tmp_path):
    doc = _doc()
    CropPages(tuple(crop_boxes(doc, [0], ("room", 100, 0, 0, 0)))).apply(doc)
    target = tmp_path / "recortado.pdf"
    doc.save(target)
    with pymupdf.open(target) as saved:
        assert saved[0].cropbox.width == 500
        assert saved[0].get_drawings(), "nothing is taken out: it is only hidden"
