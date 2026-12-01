"""«Editar imágenes» (task E6): the pictures of the document itself."""

import pymupdf
import pytest

from app.core import page_images
from app.core.commands import CommandError, command_from_dict


def _png(width: int, height: int, color=(200, 0, 0)) -> bytes:
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), False)
    pixmap.set_rect(pixmap.irect, color)
    return pixmap.tobytes("png")


def _doc(rotation: int = 0):
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=600)
    page.insert_text((50, 40), "Encima y debajo")
    page.insert_image(pymupdf.Rect(50, 60, 150, 110), stream=_png(40, 20))
    page.insert_image(pymupdf.Rect(200, 300, 300, 400), stream=_png(10, 10, (0, 200, 0)))
    page.set_rotation(rotation)
    return doc


def test_the_pictures_of_a_page_are_found_where_they_are_seen():
    with _doc() as doc:
        found = page_images.page_images(doc, 0)
        assert [image.box for image in found] == [(50, 60, 150, 110), (200, 300, 300, 400)]
        assert found[0].pixels == (40, 20)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_a_picture_moves_and_grows_and_comes_back(rotation):
    with _doc(rotation) as doc:
        image = page_images.page_images(doc, 0)[0]
        x0, y0, x1, y1 = image.box
        wanted = (x0 + 20, y0 + 30, x0 + 20 + (x1 - x0) * 1.5, y0 + 30 + (y1 - y0) * 1.5)
        order = page_images.move_image(image, 0, wanted).prepared(doc)
        order.apply(doc)
        moved = page_images.page_images(doc, 0)[0].box
        assert all(abs(a - b) < 0.01 for a, b in zip(moved, wanted, strict=True))
        assert "Encima y debajo" in doc[0].get_text()
        order.undo(doc)
        assert page_images.page_images(doc, 0)[0].box == image.box


def test_a_picture_is_taken_away_and_put_back_and_the_text_stays():
    with _doc() as doc:
        image = page_images.page_images(doc, 0)[0]
        order = page_images.remove_image(image, 0).prepared(doc)
        order.apply(doc)
        assert len(page_images.page_images(doc, 0)) == 1
        assert "Encima y debajo" in doc[0].get_text()
        order.undo(doc)
        assert len(page_images.page_images(doc, 0)) == 2


@pytest.mark.parametrize("rotation", [0, 90])
def test_a_swapped_picture_is_upright_and_keeps_its_proportions(rotation):
    with _doc(rotation) as doc:
        image = page_images.page_images(doc, 0)[1]  # a square box
        order = page_images.swap_image(image, 0, _png(30, 10, (0, 0, 200))).prepared(doc)
        order.apply(doc)
        new = page_images.page_images(doc, 0)[1]
        assert new.pixels == (30, 10)
        x0, y0, x1, y1 = new.box
        assert abs((x1 - x0) / (y1 - y0) - 3) < 0.01, "wide as the new picture, as seen"
        assert abs((x0 + x1) / 2 - (image.box[0] + image.box[2]) / 2) < 0.01  # centred
        order.undo(doc)
        assert page_images.page_images(doc, 0)[1].pixels == (10, 10)


def test_the_order_is_written_down_and_read_back():
    with _doc() as doc:
        image = page_images.page_images(doc, 0)[0]
        order = page_images.swap_image(image, 0, _png(5, 5)).prepared(doc)
        again = command_from_dict(order.to_dict())
        assert again == order


def test_a_picture_that_is_not_there_any_more_is_not_changed():
    with _doc() as doc:
        image = page_images.page_images(doc, 0)[0]
        page_images.remove_image(image, 0).prepared(doc).apply(doc)
        with pytest.raises(CommandError):
            page_images.remove_image(image, 0).prepared(doc).apply(doc)


def test_too_small_is_not_asked():
    with _doc() as doc:
        image = page_images.page_images(doc, 0)[0]
        assert page_images.move_image(image, 0, (10, 10, 11, 11)) is None


PAGE = (600.0, 800.0)


def test_a_picture_moved_stays_on_the_page():
    box = (100.0, 100.0, 200.0, 150.0)
    assert page_images.moved_box(box, 50, 20, PAGE) == (150, 120, 250, 170)
    assert page_images.moved_box(box, 900, -900, PAGE) == (500, 0, 600, 50)
    # A scanned page wider than the page moves freely sideways.
    wide = (-10.0, 0.0, 700.0, 100.0)
    assert page_images.moved_box(wide, -40, 0, PAGE)[0] == -50


def test_a_picture_grown_stops_at_the_edge_of_the_page():
    box = (400.0, 100.0, 500.0, 150.0)  # 100 x 50
    grown = page_images.resized_box(box, (400, 100), (900, 400), PAGE)
    assert grown[2] == 600, "the right edge of the page"
    assert grown == (400, 100, 600, 200), "without being deformed"
    # Pulling up and left from the bottom right corner stops at the top.
    grown = page_images.resized_box(box, (500, 150), (-300, -300), PAGE)
    assert grown[1] == 0 and grown[3] == 150
    assert abs((grown[2] - grown[0]) / (grown[3] - grown[1]) - 2) < 1e-9
    # Deformed with Mayús: each side stops at its own edge.
    stretched = page_images.resized_box(box, (400, 100), (900, 400), PAGE, keep_shape=False)
    assert stretched == (400, 100, 600, 400)
    # Made smaller freely.
    assert page_images.resized_box(box, (400, 100), (450, 125), PAGE) == (400, 100, 450, 125)


def test_a_picture_already_past_the_edge_keeps_its_size_but_does_not_grow():
    box = (500.0, 100.0, 700.0, 200.0)  # sticks out on the right
    same = page_images.resized_box(box, (500, 100), (800, 200), PAGE)
    assert same == (500, 100, 700, 200)
