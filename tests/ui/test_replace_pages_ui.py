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
