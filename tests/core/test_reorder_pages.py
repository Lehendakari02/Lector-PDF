"""Intercalar caras y dar la vuelta al orden (task E3)."""

import pymupdf
import pytest

from app.core.commands import CommandError, command_from_dict
from app.core.page_orders import interleaved, reorder_pages, reversed_order


def test_fronts_and_backs_go_one_after_the_other():
    # Scanned: fronts 1 3 5, then the pile turned over: backs 6 4 2.
    assert interleaved(6) == [0, 5, 1, 4, 2, 3]
    assert interleaved(6, backs_reversed=False) == [0, 3, 1, 4, 2, 5]
    assert interleaved(5) == [0, 4, 1, 3, 2]
    assert reversed_order(3) == [2, 1, 0]


def test_the_pages_move_and_come_back():
    doc = pymupdf.open()
    for word in ["1", "3", "5", "6", "4", "2"]:
        doc.new_page().insert_text((72, 72), word)
    order = command_from_dict(reorder_pages(interleaved(6)).to_dict())
    order.apply(doc)
    assert [doc[n].get_text().strip() for n in range(6)] == ["1", "2", "3", "4", "5", "6"]
    mapping, _sizes = order.layout([(1, 1)] * 6, False)
    assert mapping[5] == 1  # the old last page is now the second
    order.undo(doc)
    assert [doc[n].get_text().strip() for n in range(6)] == ["1", "3", "5", "6", "4", "2"]


def test_an_order_that_misses_a_page_is_refused():
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page()
    with pytest.raises(CommandError):
        reorder_pages([0, 0, 1]).apply(doc)
