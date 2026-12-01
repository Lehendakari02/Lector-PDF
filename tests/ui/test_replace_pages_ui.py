"""«Sustituir páginas» from the window (task E1)."""


def _open(window, sample, wait_until):
    window.show_problem_dialogs = False
    assert window.open_document(sample("boe.pdf"))
    view = window.pdf_view
    wait_until(lambda: 0 in view.cached_pages())
    return view


def test_pages_are_replaced_with_those_of_another_pdf(window, sample, wait_until, tmp_path):
    import pymupdf

    view = _open(window, sample, wait_until)
    count = view.page_count
    other = tmp_path / "firmada.pdf"
    with pymupdf.open() as doc:
        for _ in range(3):
            doc.new_page(width=612, height=792)
        doc.save(other)
    window.replace_answer = (other, 1, 1, [0, 1])
    assert window.replace_pages()
    wait_until(lambda: view.page_count == count + 1)
    assert view._sizes[1].width == 612 and view._sizes[2].width == 612
    view.undo()
    wait_until(lambda: view.page_count == count)
    assert view._sizes[1].width != 612


def test_fronts_and_backs_are_interleaved_and_undone(window, sample, wait_until):
    view = _open(window, sample, wait_until)
    window.reorder_answer = ("invertir", True)
    assert window.interleave_pages()
    wait_until(lambda: view.modified and not view._changing)
    assert view.can_undo
    view.undo()
    wait_until(lambda: not view.modified)


def test_blank_pages_are_found_and_taken_away(window, wait_until, tmp_path):
    import pymupdf

    path = tmp_path / "escaneo.pdf"
    with pymupdf.open() as doc:
        for number in range(4):
            page = doc.new_page()
            if number != 2:
                page.insert_text((72, 72), f"Hoja {number + 1}")
        doc.save(path)
    window.show_problem_dialogs = False
    assert window.open_document(path)
    view = window.pdf_view
    window.blank_answer = True
    assert window.remove_blank_pages()
    wait_until(lambda: view.page_count == 3)
    view.undo()
    wait_until(lambda: view.page_count == 4)


def test_pages_become_a4_and_back(window, wait_until, tmp_path):
    import pymupdf

    path = tmp_path / "mezcla.pdf"
    with pymupdf.open() as doc:
        doc.new_page(width=842, height=1191).insert_text((72, 72), "A3")
        doc.new_page(width=595, height=842).insert_text((72, 72), "A4")
        doc.save(path)
    window.show_problem_dialogs = False
    assert window.open_document(path)
    view = window.pdf_view
    window.resize_answer = ((595.0, 842.0), [0, 1])
    assert window.resize_pages()
    wait_until(lambda: abs(view._sizes[0].width - 595) < 1)
    assert abs(view._sizes[1].width - 595) < 1
    view.undo()
    wait_until(lambda: abs(view._sizes[0].width - 842) < 1)
    window.resize_answer = ((595.0, 842.0), [1])
    assert not window.resize_pages(), "already that size"


def test_pages_are_duplicated_and_the_copy_taken_away(window, wait_until, tmp_path):
    import pymupdf

    path = tmp_path / "dos.pdf"
    with pymupdf.open() as doc:
        doc.new_page(width=595, height=842)
        doc.new_page(width=842, height=595)
        doc.save(path)
    window.show_problem_dialogs = False
    assert window.open_document(path)
    view = window.pdf_view
    assert window.duplicate_pages([1])
    wait_until(lambda: view.page_count == 3)
    assert view._sizes[2].width == 842
    view.undo()
    wait_until(lambda: view.page_count == 2)


def test_pages_copied_in_one_tab_are_pasted_in_another(window, wait_until, tmp_path):
    import pymupdf

    first, second = tmp_path / "uno.pdf", tmp_path / "otro.pdf"
    with pymupdf.open() as doc:
        for number in range(3):
            doc.new_page(width=400 + number * 10, height=600).insert_text((50, 50), "x")
        doc.save(first)
    with pymupdf.open() as doc:
        doc.new_page(width=595, height=842)
        doc.save(second)
    window.show_problem_dialogs = False
    assert window.open_document(first)
    assert window.paste_pages() is False  # nothing copied yet
    assert window.copy_pages([1, 2])
    wait_until(lambda: window.copied_pages is not None)
    assert window.copied_pages[2] == 2
    assert window.open_document(second)
    view = window.pdf_view
    wait_until(lambda: view.page_count == 1)
    assert window.paste_pages(at=1)
    wait_until(lambda: view.page_count == 3)
    assert [round(size.width) for size in view._sizes] == [595, 410, 420]
    view.undo()
    wait_until(lambda: view.page_count == 1)


def _picture_pdf(path):
    import pymupdf

    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
    pixmap.set_rect(pixmap.irect, (200, 0, 0))
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=600)
        page.insert_text((50, 40), "Texto")
        page.insert_image(pymupdf.Rect(50, 60, 150, 110), stream=pixmap.tobytes("png"))
        doc.save(path)


def test_a_picture_of_the_document_is_dragged_and_taken_away(window, wait_until, tmp_path):
    from PySide6.QtCore import QPoint

    from app.ui.pdf_view import IMAGE_TOOL

    path = tmp_path / "logo.pdf"
    _picture_pdf(path)
    window.show_problem_dialogs = False
    assert window.open_document(path)
    view = window.pdf_view
    wait_until(lambda: 0 in view.cached_pages())
    assert window.take_image_tool()
    assert view.markup_tool == IMAGE_TOOL
    wait_until(lambda: view.page_images_of(0))
    zoom = view._render_zoom() / view._scale()
    left = view._page_left(0) / view._scale()
    top = (view._tops[0] - view._scroll_y()) / view._scale()

    def at(x, y):
        return QPoint(round(left + x * zoom), round(top + y * zoom))

    view._press_image(at(100, 85))
    assert view.picked_image() is not None
    view._drag_image(at(130, 125))
    view._end_image_grab()
    wait_until(lambda: view.modified and not view._changing)
    wait_until(lambda: view.page_images_of(0))
    x0, y0, _x1, _y1 = view.page_images_of(0)[0].box
    assert abs(x0 - 80) < 2 and abs(y0 - 100) < 2
    view.pick_image((0, view.page_images_of(0)[0]))
    assert view.remove_picked_image()
    wait_until(lambda: view.page_images_of(0) == [])
    view.undo()
    wait_until(lambda: view.page_images_of(0))
    assert window.take_image_tool() is False  # the button again leaves it
    assert view.markup_tool == ""


def test_a_picture_of_the_document_does_not_leave_the_page(window, wait_until, tmp_path):
    """R.6: a logo could be made bigger than the page, or dragged off it."""
    from PySide6.QtCore import QPoint

    path = tmp_path / "logo.pdf"
    _picture_pdf(path)  # a 100 x 50 picture at (50, 60) on a 400 x 600 page
    window.show_problem_dialogs = False
    assert window.open_document(path)
    view = window.pdf_view
    wait_until(lambda: 0 in view.cached_pages())
    assert window.take_image_tool()
    wait_until(lambda: view.page_images_of(0))
    zoom = view._render_zoom() / view._scale()
    left = view._page_left(0) / view._scale()
    top = (view._tops[0] - view._scroll_y()) / view._scale()

    def at(x, y):
        return QPoint(round(left + x * zoom), round(top + y * zoom))

    view._press_image(at(100, 85))
    view._drag_image(at(-300, -300))  # far off the top left
    assert view._image_grab["box"] == (0, 0, 100, 50)
    view._image_grab = None
    view.pick_image((0, view.page_images_of(0)[0]))
    corner = view._corners(view.page_images_of(0)[0].box)[2]  # the bottom right one
    view._press_image(at(*corner))
    assert view._image_grab["corner"] is not None
    view._drag_image(at(2000, 2000))  # far past the bottom right
    x0, y0, x1, y1 = view._image_grab["box"]
    assert (x0, y0) == (50, 60)
    assert abs(x1 - 400) < 0.01, "it stops at the right edge"
    assert abs((x1 - x0) / (y1 - y0) - 2) < 0.01, "without being deformed"
    view._image_grab = None


def test_a_picture_is_swapped_for_a_file(window, wait_until, tmp_path):
    from PySide6.QtGui import QColor, QImage

    path = tmp_path / "logo.pdf"
    _picture_pdf(path)
    picture = tmp_path / "nuevo.png"
    image = QImage(10, 30, QImage.Format.Format_RGB888)
    image.fill(QColor(0, 0, 200))
    image.save(str(picture))
    window.show_problem_dialogs = False
    assert window.open_document(path)
    view = window.pdf_view
    assert window.take_image_tool()
    wait_until(lambda: view.page_images_of(0))
    view.pick_image((0, view.page_images_of(0)[0]))
    window.swap_image_answer = picture
    assert window.swap_picked_image()
    wait_until(lambda: view.modified and not view._changing)
    wait_until(lambda: view.page_images_of(0))
    assert view.page_images_of(0)[0].pixels == (10, 30)
