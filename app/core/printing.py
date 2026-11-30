"""The arithmetic of printing: which pages, and where each one goes on the paper.

Nothing here talks to a printer; the interface does that. Kept apart so it can
be tested on its own.
"""

import re
from enum import Enum

# Pages are drawn for the printer at most this sharp. More only makes the job
# slower and heavier without anything the eye can tell on paper.
MAX_PRINT_DPI = 300
MIN_PRINT_DPI = 150


class Scaling(Enum):
    """The value is what is stored in the settings file."""

    FIT = "ajustar"  # as big as the paper allows, whole page visible
    ACTUAL = "real"  # the size the document says, even if something is cut off

    @classmethod
    def from_setting(cls, value: object) -> "Scaling":
        return next((scaling for scaling in cls if scaling.value == value), cls.FIT)


class PageRangeError(ValueError):
    """What was typed in "Páginas" cannot be understood. ``reason`` says why."""

    EMPTY = "empty"
    NOT_UNDERSTOOD = "not understood"
    OUT_OF_RANGE = "out of range"

    def __init__(self, reason: str, piece: str = "") -> None:
        super().__init__(f"{reason}: {piece!r}")
        self.reason = reason
        self.piece = piece


_PIECE = re.compile(r"^(\d*)\s*(?:(-)\s*(\d*))?$")


def parse_pages(text: str, page_count: int) -> list[int]:
    """Turn "1-3, 7, 10-" into page numbers counting from 0, in the order asked.

    "10-" means from page 10 to the end and "-3" from the first to page 3. A
    page asked for twice is printed once. Raises ``PageRangeError``.
    """
    pages: list[int] = []
    pieces = [
        piece.strip() for piece in re.split(r"[,;]", text.replace("–", "-").replace("—", "-"))
    ]
    pieces = [piece for piece in pieces if piece]
    if not pieces:
        raise PageRangeError(PageRangeError.EMPTY)
    for piece in pieces:
        match = _PIECE.match(piece)
        if match is None or not (match.group(1) or match.group(3)):
            raise PageRangeError(PageRangeError.NOT_UNDERSTOOD, piece)
        first_text, dash, last_text = match.groups()
        first = int(first_text) if first_text else 1
        last = (int(last_text) if last_text else page_count) if dash else first
        if not (1 <= first <= page_count and 1 <= last <= page_count):
            raise PageRangeError(PageRangeError.OUT_OF_RANGE, piece)
        step = 1 if last >= first else -1
        for number in range(first, last + step, step):
            if number - 1 not in pages:
                pages.append(number - 1)
    return pages


def print_zoom(printer_dpi: float) -> float:
    """How much to enlarge a page (72 points per inch) when drawing it for a printer."""
    return min(max(printer_dpi, MIN_PRINT_DPI), MAX_PRINT_DPI) / 72


def is_landscape(width: float, height: float) -> bool:
    return width > height


def placement(
    page_width: float, page_height: float, area_width: float, area_height: float, scaling: Scaling
) -> tuple[float, float, float, float]:
    """Where a page goes inside the printable area: (left, top, width, height).

    All sizes in the same unit, the page at its real size. The page is centred.
    Fitting never enlarges a page more than the paper allows and never deforms it.
    """
    if page_width <= 0 or page_height <= 0:
        return 0.0, 0.0, 0.0, 0.0
    factor = 1.0
    if scaling is Scaling.FIT:
        factor = min(area_width / page_width, area_height / page_height)
    width, height = page_width * factor, page_height * factor
    return (area_width - width) / 2, (area_height - height) / 2, width, height


# ---- which pages, and how many on each sheet (task R.3f) ---------------------


class Subset(Enum):
    """«Solo las impares» / «Solo las pares», by the page's number (as Acrobat)."""

    ALL = "todas"
    ODD = "impares"
    EVEN = "pares"

    @classmethod
    def from_setting(cls, value: object) -> "Subset":
        return next((subset for subset in cls if subset.value == value), cls.ALL)


PER_SHEET = (1, 2, 4, 6, 9, 16)  # pages on one side of the paper, as Acrobat offers
BOOKLET = "folleto"  # a folded booklet: 2 pages a side, in the order of the fold


def choose_pages(pages: list[int], subset: Subset = Subset.ALL, reverse: bool = False) -> list[int]:
    """The pages that go to the printer, in the order they go."""
    if subset is Subset.ODD:
        pages = [page for page in pages if page % 2 == 0]  # page 1, 3, 5… counting from 1
    elif subset is Subset.EVEN:
        pages = [page for page in pages if page % 2 == 1]
    return list(reversed(pages)) if reverse else list(pages)


def booklet_order(pages: list[int]) -> list[int | None]:
    """The pages of a booklet as they go on the sides of the paper, two a side.

    Folded in the middle and stapled, the sheets read in order. The count is
    made up to a multiple of four with blank pages (``None``) at the end, as
    Acrobat does. Side 1 holds the last page and the first, side 2 the second
    and the one before the last, and so on.
    """
    padded: list[int | None] = list(pages)
    while len(padded) % 4:
        padded.append(None)
    count = len(padded)
    order: list[int | None] = []
    for sheet in range(count // 4):
        front, back = 2 * sheet, 2 * sheet + 1
        order += [padded[count - 1 - front], padded[front]]
        order += [padded[back], padded[count - 1 - back]]
    return order


def sheets(pages: list[int], per_sheet: int | str = 1) -> list[list[int | None]]:
    """The pages of each side of paper, left to right and top to bottom."""
    if per_sheet == BOOKLET:
        order = booklet_order(pages)
        return [order[at : at + 2] for at in range(0, len(order), 2)]
    size = max(1, int(per_sheet))
    return [list(pages[at : at + size]) for at in range(0, len(pages), size)]


def pick_sides(
    sides: list[list[int | None]], subset: Subset = Subset.ALL, reverse: bool = False
) -> list[list[int | None]]:
    """Only the front sides (1st, 3rd…: ``Subset.ODD``) or the back ones, and in
    reverse: a booklet on a printer that cannot print both sides is printed
    the fronts first, the paper turned over, then the backs."""
    if subset is Subset.ODD:
        sides = sides[0::2]
    elif subset is Subset.EVEN:
        sides = sides[1::2]
    return list(reversed(sides)) if reverse else list(sides)


def grid(per_sheet: int | str, sheet_landscape: bool) -> tuple[int, int]:
    """Columns and rows of pages on a side of paper."""
    if per_sheet == BOOKLET:
        per_sheet = 2
    columns, rows = {
        1: (1, 1),
        2: (2, 1),
        4: (2, 2),
        6: (3, 2),
        9: (3, 3),
        16: (4, 4),
    }.get(int(per_sheet), (1, 1))
    return (columns, rows) if sheet_landscape or columns == rows else (rows, columns)


def sheet_landscape(per_sheet: int | str, page_width: float, page_height: float) -> bool:
    """How the paper goes: 2 and 6 upright pages fit best on paper turned
    sideways (and the other way round); 4, 9 and 16 the way the pages are."""
    upright = page_height >= page_width
    if per_sheet == BOOKLET or int(per_sheet) in (2, 6):
        return upright
    return not upright


CELL_GAP = 0.03  # of the smaller side of the paper, between pages on one side


def cells(
    per_sheet: int | str, area_width: float, area_height: float
) -> list[tuple[float, float, float, float]]:
    """The box of each page on a side of paper: (left, top, width, height),
    left to right and top to bottom. A booklet has no gap: the fold is the
    middle."""
    columns, rows = grid(per_sheet, area_width > area_height)
    gap = 0.0 if per_sheet == BOOKLET or columns * rows == 1 else CELL_GAP
    gap *= min(area_width, area_height)
    width = (area_width - gap * (columns - 1)) / columns
    height = (area_height - gap * (rows - 1)) / rows
    return [
        (column * (width + gap), row * (height + gap), width, height)
        for row in range(rows)
        for column in range(columns)
    ]
