"""Tests for the arithmetic of printing."""

import pytest

from app.core.printing import (
    BOOKLET,
    MAX_PRINT_DPI,
    PageRangeError,
    Scaling,
    Subset,
    booklet_order,
    cells,
    choose_pages,
    grid,
    is_landscape,
    parse_pages,
    pick_sides,
    placement,
    print_zoom,
    sheet_landscape,
    sheets,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("3", [2]),
        ("1-3", [0, 1, 2]),
        ("1-3, 7", [0, 1, 2, 6]),
        ("1 - 3 ; 7", [0, 1, 2, 6]),
        ("8-", [7, 8, 9]),
        ("-2", [0, 1]),
        ("5,1", [4, 0]),  # in the order asked
        ("3-1", [2, 1, 0]),
        ("2,2,1-3", [1, 0, 2]),  # never twice
        ("1–2", [0, 1]),  # a long dash, as Word writes it
        (" 4 ,, ", [3]),
    ],
)
def test_pages_typed_by_the_user(text, expected):
    assert parse_pages(text, 10) == expected


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("", PageRangeError.EMPTY),
        (" , ", PageRangeError.EMPTY),
        ("uno", PageRangeError.NOT_UNDERSTOOD),
        ("1-2-3", PageRangeError.NOT_UNDERSTOOD),
        ("-", PageRangeError.NOT_UNDERSTOOD),
        ("1.5", PageRangeError.NOT_UNDERSTOOD),
        ("0", PageRangeError.OUT_OF_RANGE),
        ("11", PageRangeError.OUT_OF_RANGE),
        ("8-12", PageRangeError.OUT_OF_RANGE),
    ],
)
def test_pages_that_cannot_be_understood(text, reason):
    with pytest.raises(PageRangeError) as error:
        parse_pages(text, 10)
    assert error.value.reason == reason


def test_the_piece_that_is_wrong_is_named():
    with pytest.raises(PageRangeError) as error:
        parse_pages("1-3, 40", 10)
    assert error.value.piece == "40"


def test_pages_are_drawn_sharp_but_not_absurdly():
    assert print_zoom(300) == pytest.approx(300 / 72)
    assert print_zoom(1200) == pytest.approx(MAX_PRINT_DPI / 72)
    assert print_zoom(72) == pytest.approx(150 / 72)


def test_fitting_keeps_the_shape_and_centres_the_page():
    # A wide page on tall paper: full width, centred up and down.
    left, top, width, height = placement(200, 100, 100, 100, Scaling.FIT)
    assert (left, width, height) == (0, 100, 50)
    assert top == 25
    # A small page grows until it touches the paper.
    assert placement(10, 20, 100, 100, Scaling.FIT) == (25, 0, 50, 100)


def test_real_size_does_not_change_the_page():
    assert placement(50, 80, 100, 100, Scaling.ACTUAL) == (25, 10, 50, 80)
    # Bigger than the paper: centred, the edges fall outside.
    assert placement(120, 100, 100, 100, Scaling.ACTUAL) == (-10, 0, 120, 100)


def test_an_empty_page_takes_no_room():
    assert placement(0, 0, 100, 100, Scaling.FIT) == (0, 0, 0, 0)


def test_landscape_pages_are_recognised():
    assert is_landscape(842, 595)
    assert not is_landscape(595, 842)
    assert not is_landscape(500, 500)


def test_scaling_from_the_settings():
    assert Scaling.from_setting("real") is Scaling.ACTUAL
    assert Scaling.from_setting("otra cosa") is Scaling.FIT


# ---- odd or even, reversed, several a side and booklets (task R.3f) --------


def test_odd_and_even_go_by_the_page_number_and_can_be_reversed():
    pages = list(range(7))  # pages 1 to 7
    assert choose_pages(pages, Subset.ODD) == [0, 2, 4, 6]
    assert choose_pages(pages, Subset.EVEN) == [1, 3, 5]
    assert choose_pages(pages, Subset.EVEN, reverse=True) == [5, 3, 1]
    assert choose_pages([4, 0, 2], reverse=True) == [2, 0, 4]
    assert Subset.from_setting("raro") is Subset.ALL


def test_a_booklet_of_eight_pages_folds_in_order():
    # Sheet 1: side one 8|1, side two 2|7; sheet 2: 6|3, then 4|5.
    assert booklet_order(list(range(8))) == [7, 0, 1, 6, 5, 2, 3, 4]


def test_a_booklet_is_made_up_with_blank_pages_at_the_end():
    order = booklet_order(list(range(5)))
    assert len(order) == 8
    assert order == [None, 0, 1, None, None, 2, 3, 4]
    assert sheets(list(range(5)), BOOKLET) == [[None, 0], [1, None], [None, 2], [3, 4]]


def test_several_pages_a_side_go_left_to_right_and_top_to_bottom():
    assert sheets(list(range(9)), 4) == [[0, 1, 2, 3], [4, 5, 6, 7], [8]]
    assert grid(2, sheet_landscape=True) == (2, 1)
    assert grid(6, sheet_landscape=False) == (2, 3)
    assert grid(16, sheet_landscape=False) == (4, 4)
    boxes = cells(4, 1000, 1400)
    assert len(boxes) == 4
    (left0, top0, width, height), (left1, top1, _w, _h) = boxes[0], boxes[1]
    assert top0 == top1 and left1 > left0 + width - 0.01
    assert boxes[2][1] > top0 + height - 0.01
    assert cells(BOOKLET, 1400, 1000) == [(0, 0, 700, 1000), (700, 0, 700, 1000)]


def test_the_paper_turns_to_fit_two_or_six_upright_pages():
    assert sheet_landscape(2, 595, 842)
    assert sheet_landscape(BOOKLET, 595, 842)
    assert not sheet_landscape(4, 595, 842)
    assert sheet_landscape(4, 842, 595)
    assert not sheet_landscape(2, 842, 595)


def test_a_booklet_can_be_printed_fronts_first_and_backs_after():
    sides = sheets(list(range(8)), BOOKLET)  # [[7, 0], [1, 6], [5, 2], [3, 4]]
    assert pick_sides(sides, Subset.ODD) == [[7, 0], [5, 2]]
    assert pick_sides(sides, Subset.EVEN, reverse=True) == [[3, 4], [1, 6]]
    assert pick_sides(sides) == sides
