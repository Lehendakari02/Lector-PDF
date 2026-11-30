"""The book's own page numbers (i, ii, iii…) in the page box."""

import pymupdf


def labelled_book(path):
    doc = pymupdf.open()
    for number in range(12):
        doc.new_page().insert_text((72, 72), f"Hoja {number + 1}")
    doc.set_page_labels(
        [
            {"startpage": 0, "prefix": "", "style": "r", "firstpagenum": 1},
            {"startpage": 4, "prefix": "", "style": "D", "firstpagenum": 1},
        ]
    )
    doc.save(path)
    return path


def test_the_page_box_shows_and_takes_the_book_s_numbers(window, tmp_path, wait_until):
    window.show_problem_dialogs = False
    assert window.open_document(labelled_book(tmp_path / "libro.pdf"))
    box = window.page_box
    wait_until(lambda: box.edit.text() == "i")
    assert box.total.text() == "(1 de 12)"
    box.edit.setText("iii")
    box._go()
    wait_until(lambda: window.pdf_view.current_page == 2)
    box.edit.setText("5")  # the book's page 5 is the ninth sheet
    box._go()
    wait_until(lambda: window.pdf_view.current_page == 8)
    box.refresh()
    assert box.edit.text() == "5" and box.total.text() == "(9 de 12)"
