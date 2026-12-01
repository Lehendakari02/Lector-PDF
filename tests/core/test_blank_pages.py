"""Quitar páginas en blanco (task E4): which pages are blank."""

import pymupdf

from app.core.blank_pages import blank_pages


def test_blank_and_dusty_pages_are_found_written_ones_are_not():
    doc = pymupdf.open()
    doc.new_page()  # 0: blank
    doc.new_page().insert_text((72, 72), "Texto")  # 1: text
    dusty = doc.new_page()  # 2: a scan of a blank sheet with two specks
    dusty.draw_circle((100, 100), 1, fill=(0, 0, 0))
    dusty.draw_circle((400, 600), 1, fill=(0, 0, 0))
    drawn = doc.new_page()  # 3: a picture with no letters (a scanned page)
    drawn.draw_rect(pymupdf.Rect(72, 72, 500, 700), fill=(0.2, 0.2, 0.2))
    noted = doc.new_page()  # 4: blank, but with a note on it
    noted.add_text_annot((100, 100), "ojo")
    assert blank_pages(doc) == [0, 2]
