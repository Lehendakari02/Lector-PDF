"""«Recortar páginas» from the window: cut, see the page smaller, Deshacer."""

from app.ui.crop_dialog import CropChoice, CropDialog


def _open(window, sample, wait_until):
    window.show_problem_dialogs = False
    assert window.open_document(sample("boe.pdf"))
    view = window.pdf_view
    wait_until(lambda: 0 in view.cached_pages())
    return view


def test_white_margins_are_cut_and_undone(window, sample, wait_until):
    view = _open(window, sample, wait_until)
    before = view._sizes[0]
    counts = []
    view.cropped.connect(counts.append)
    window.crop_answer = CropChoice([0, 1], ("auto", 0.0))  # right down to the text
    assert window.crop_pages()
    wait_until(lambda: counts)
    assert counts == [2]
    wait_until(lambda: view._sizes[0] != before)  # once the helper has done it
    after = view._sizes[0]
    assert after.width < before.width - 30 and after.height < before.height - 30
    assert view._sizes[2] == before, "only the pages asked for"
    assert view.modified
    view.undo()
    wait_until(lambda: view._sizes[0] == before)


def test_nothing_to_cut_is_said(window, sample, wait_until):
    view = _open(window, sample, wait_until)
    counts = []
    view.cropped.connect(counts.append)
    window.crop_answer = CropChoice([0], ("whole",))
    window.crop_pages()
    wait_until(lambda: counts)
    assert counts == [0]
    assert not view.modified


def test_the_window_gives_the_measures_in_points(qt_app):
    dialog = CropDialog(3, 10)
    dialog.room_button.setChecked(True)
    for box in dialog.measure_boxes.values():
        box.setValue(0)
    dialog.measure_boxes["izquierda"].setValue(25)
    dialog.this_page.setChecked(True)
    dialog.accept()
    assert dialog.choice.pages == [3]
    assert dialog.choice.how[0] == "room"
    assert abs(dialog.choice.how[1] - 25 * 72 / 25.4) < 0.01 and dialog.choice.how[2:] == (0, 0, 0)
    assert dialog.remembered()["modo"] == "room"
    dialog.deleteLater()


def test_the_window_leaves_6_mm_around_what_is_printed_unless_changed(qt_app):
    dialog = CropDialog(0, 2)
    assert dialog.air_box.value() == 6
    dialog.accept()
    assert dialog.choice.how[0] == "auto"
    assert abs(dialog.choice.how[1] - 6 * 72 / 25.4) < 0.01
    dialog.air_box.setValue(0)
    assert dialog.remembered()["aire"] == 0
    again = CropDialog(0, 2, dialog.remembered())
    assert again.air_box.value() == 0
    dialog.deleteLater()
    again.deleteLater()
