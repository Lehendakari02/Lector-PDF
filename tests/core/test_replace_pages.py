"""«Sustituir páginas» (task E1): pages swapped for those of another PDF."""

import pymupdf
import pytest

from app.core.commands import CommandError, command_from_dict
from app.core.page_orders import ReplacePages, replace_pages


def _pdf(path, words, width=595, height=842):
    with pymupdf.open() as doc:
        for word in words:
            page = doc.new_page(width=width, height=height)
            page.insert_text((72, 72), word)
        doc.save(path)
    return path


def _words(doc):
    return [doc[number].get_text().strip() for number in range(doc.page_count)]


def test_pages_are_swapped_and_put_back(tmp_path):
    doc = pymupdf.open(_pdf(tmp_path / "a.pdf", ["uno", "dos", "tres", "cuatro"]))
    other = _pdf(tmp_path / "b.pdf", ["DOS firmada", "TRES firmada", "extra"], 612, 792)
    order = replace_pages(1, 2, [other]).prepared(doc)
    order.apply(doc)
    assert _words(doc) == ["uno", "DOS firmada", "TRES firmada", "extra", "cuatro"]
    mapping, sizes = order.layout([(595, 842)] * 4, False)
    assert mapping == [0, None, None, 4]
    assert len(sizes) == 5 and sizes[1] == (612, 792)
    again = command_from_dict(order.to_dict())
    assert isinstance(again, ReplacePages)
    again.undo(doc)
    assert _words(doc) == ["uno", "dos", "tres", "cuatro"]
    mapping, sizes = order.layout(sizes, True)
    assert mapping == [0, None, None, None, 3] and len(sizes) == 4


def test_the_whole_document_is_not_replaced(tmp_path):
    doc = pymupdf.open(_pdf(tmp_path / "a.pdf", ["uno", "dos"]))
    other = _pdf(tmp_path / "b.pdf", ["otra"])
    with pytest.raises(CommandError):
        replace_pages(0, 1, [other]).prepared(doc)
