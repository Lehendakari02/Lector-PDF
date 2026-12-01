"""Quitar páginas en blanco (task E4): the pages of a scan with nothing on them.

A page counts as blank when, looked at small, almost every dot is paper: a
scanner sees the grain of the paper and a little dust, so «nothing at all» is
too strict. Pages with letters (text a program can read), form fields or
notes are never blank, however light they look.
"""

from __future__ import annotations

LOOK_DPI = 30  # how sharp each page is looked at
DARK = 200  # grey below which a dot is ink, not paper
MOST_INK = 0.002  # share of ink dots a blank page may have (dust, grain)


def ink_share(page) -> float:
    """The share of the page (as shown) that is ink."""
    import pymupdf

    pixmap = page.get_pixmap(dpi=LOOK_DPI, colorspace=pymupdf.csGRAY, annots=False)
    width, stride = pixmap.width, pixmap.stride
    samples = pixmap.samples
    paper = bytes(range(DARK, 256))
    ink = 0
    for row in range(pixmap.height):
        line = samples[row * stride : row * stride + width]
        ink += len(line.translate(None, paper))  # what is left once the paper goes
    return ink / max(1, width * pixmap.height)


def is_blank(page) -> bool:
    if page.get_text("text").strip():
        return False
    if page.first_widget is not None or page.first_annot is not None:
        return False
    return ink_share(page) <= MOST_INK


def blank_pages(doc) -> list[int]:
    """The blank pages of ``doc``, from 0. A page that cannot be looked at
    is not blank."""
    found = []
    for number in range(doc.page_count):
        try:
            if is_blank(doc[number]):
                found.append(number)
        except Exception:
            continue
    return found
