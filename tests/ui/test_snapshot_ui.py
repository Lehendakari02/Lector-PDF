"""«Capturar zona»: a box dragged on the page is copied as a picture."""

from PySide6.QtWidgets import QApplication

from app.ui.pdf_view import SNAPSHOT_TOOL


def test_a_dragged_box_is_copied_as_a_picture(window, sample, wait_until):
    window.show_problem_dialogs = False
    assert window.open_document(sample("boe.pdf"))
    view = window.pdf_view
    wait_until(lambda: 0 in view.cached_pages())
    assert window.take_snapshot_tool()
    assert view.markup_tool == SNAPSHOT_TOOL
    assert window.feature_actions["snapshot"].isChecked()
    QApplication.clipboard().clear()
    got = []
    view.area_captured.connect(got.append)
    # Straight through the drawing code, as a drag from (100, 100) to (300, 200) would.
    view._sketch = (0, SNAPSHOT_TOOL, [(100.0, 100.0), (300.0, 200.0)])
    view._finish_sketch()
    assert len(got) == 1
    whole = view._cache[0][1]
    expected = 200 * whole.width() / view._sizes[0].width
    assert abs(got[0].width() - expected) <= 2
    assert not QApplication.clipboard().image().isNull()
    assert view.markup_tool == SNAPSHOT_TOOL, "stays in hand for another one"
    window.take_snapshot_tool()
    assert view.markup_tool == ""


def test_the_picture_is_the_part_of_the_page_asked_for(window, sample, wait_until):
    window.show_problem_dialogs = False
    assert window.open_document(sample("boe.pdf"))
    view = window.pdf_view
    wait_until(lambda: 0 in view.cached_pages())
    whole = view._cache[0][1]
    size = view._sizes[0]
    half = view.area_picture(0, (0, 0, size.width / 2, size.height / 2))
    assert abs(half.width() - whole.width() / 2) <= 2
    assert abs(half.height() - whole.height() / 2) <= 2
    assert view.area_picture(5, (0, 0, 10, 10)) is None or 5 in view.cached_pages()
