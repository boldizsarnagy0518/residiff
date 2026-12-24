"""Builds the columns for the decimal commas. They exist only in CSV files.

The cells are made as text, exactly as they stand in the file. None is an empty cell.
"""

import datetime

import numpy as np

from base_data import Kind, pick
from cases import Column, as_array, whole_between

NUMBER_NAMES = ["price", "amount", "total", "fee", "tax", "discount", "weight", "length", "ratio", "cost"]
UNITS = ["kg", "g", "m", "cm", "l", "EUR", "Ft", "km", "°C"]
RANGES = [(0.05, 5), (0.5, 90), (3, 400), (10, 9000), (200, 60000)]  # smallest and largest value


def text_kind(names):
    # "raw" cells are written to the CSV file as they are.
    return Kind("raw", names, None, 0)


def random_number(rng, low, high, decimals):
    """A number as text with a comma, never zero. Small numbers are as common as large ones."""
    while True:
        value = np.exp(rng.uniform(np.log(low), np.log(high)))
        text = f"{value:.{decimals}f}"
        if float(text) != 0:
            return text.replace(".", ",")


def number_cells(rng, rows, style):
    """Comma numbers with 1, 2, 3, 4 or mixed decimals."""
    low, high = pick(rng, RANGES)
    clear_share = rng.uniform(0.35, 0.8)  # only for 3 decimals
    cells = []
    for _ in range(rows):
        if style == "mixed":
            cells.append(random_number(rng, low, high, whole_between(rng, 1, 4)))
        elif style == 3 and rng.random() < clear_share:
            # Below 1 or from 1,000 on: the comma cannot separate thousands.
            small = rng.random() < 0.5
            cells.append(random_number(rng, 0.02, 0.99, 3) if small else random_number(rng, 1000, 90000, 3))
        elif style == 3:
            cells.append(random_number(rng, 1.01, 999, 3))
        else:
            cells.append(random_number(rng, low, high, style))
    return cells


def add_minus(rng, cells):
    """In a quarter of the columns some numbers are negative."""
    if rng.random() < 0.25:
        share = rng.uniform(0.05, 0.5)
        cells = ["-" + cell if rng.random() < share else cell for cell in cells]
    return cells


def add_other_cells(rng, cells):
    """Some columns also have whole numbers, missing cells or the text N/A."""
    cells = list(cells)
    if rng.random() < 0.3:
        share = rng.uniform(0.03, 0.3)
        cells = [str(whole_between(rng, 1, 900)) if rng.random() < share else cell for cell in cells]
    if rng.random() < 0.3:
        share = rng.uniform(0.02, 0.25)
        cells = [None if rng.random() < share else cell for cell in cells]
    if rng.random() < 0.3:
        share = rng.uniform(0.01, 0.1)
        cells = ["N/A" if rng.random() < share else cell for cell in cells]
    return cells


def negative(cell):
    if cell is None or cell == "N/A":
        return cell
    return cell[1:] if cell.startswith("-") else "-" + cell


def with_point(cell):
    return cell.replace(",", ".") if cell is not None else None


def make_comma_clear(rng, rows, style, use):
    """`use` says which file has commas: "both", "both_negated", "old" or "new"."""
    cells = add_other_cells(rng, add_minus(rng, number_cells(rng, rows, style)))
    old = new = cells
    planted = []
    if use == "both_negated":
        new = [negative(cell) for cell in cells]
        planted = [{"rule": "sign_flip", "params": {}}]
    elif use == "old":
        new = [with_point(cell) for cell in cells]
    elif use == "new":
        old = [with_point(cell) for cell in cells]
    answers = {
        "old": "no" if use == "new" else "yes",
        "new": "no" if use == "old" else "yes",
    }
    kind = text_kind(NUMBER_NAMES)
    return [Column(kind, as_array(old), as_array(new), "comma_clear", planted, decimal_comma=answers)]


def make_comma_unclear(rng, rows):
    """Numbers such as 1,234: a decimal comma or a thousands separator, nobody can tell."""
    top = pick(rng, [9, 60, 250, 999])
    cells = [f"{whole_between(rng, 1, top)},{whole_between(rng, 0, 999):03d}" for _ in range(rows)]
    cells = as_array(add_other_cells(rng, add_minus(rng, cells)))
    answers = {"old": "unclear", "new": "unclear"}
    kind = text_kind(NUMBER_NAMES)
    return [Column(kind, cells, cells.copy(), "comma_unclear", decimal_comma=answers)]


def list_cells(rng, rows):
    """Lists of whole numbers such as 4,17,3."""
    long_share = rng.uniform(0.3, 0.95)
    top = pick(rng, [9, 40, 300])
    cells = []
    for _ in range(rows):
        length = whole_between(rng, 3, 7) if rng.random() < long_share else whole_between(rng, 1, 2)
        cells.append(",".join(str(whole_between(rng, 1, top)) for _ in range(length)))
    return cells


def unit_cells(rng, rows):
    """Numbers with a unit, in some columns not in every cell."""
    unit = pick(rng, UNITS)
    share = 1 if rng.random() < 0.6 else rng.uniform(0.3, 0.95)
    cells = number_cells(rng, rows, pick(rng, [1, 2]))
    return [f"{cell} {unit}" if rng.random() < share else cell for cell in cells]


def mixed_cells(rng, rows):
    """Commas and points in the same column."""
    share = rng.uniform(0.25, 0.8)
    cells = number_cells(rng, rows, pick(rng, [1, 2, 4]))
    return [with_point(cell) if rng.random() < share else cell for cell in cells]


def date_cells(rng, rows):
    """Dates such as 12,05,2026."""
    first = datetime.date(2018, 1, 1) + datetime.timedelta(days=whole_between(rng, 0, 900))
    length = whole_between(rng, 800, 2000)
    days = [first + datetime.timedelta(days=whole_between(rng, 0, length)) for _ in range(rows)]
    return [day.strftime("%d,%m,%Y") for day in days]


NOT_NUMBERS = {
    "lists": (list_cells, ["items", "related_ids", "sizes", "tags"]),
    "units": (unit_cells, ["weight", "length", "size", "price", "distance"]),
    "mixed": (mixed_cells, NUMBER_NAMES),
    "dates": (date_cells, ["day", "invoice_day", "checked_on"]),
}


def make_comma_no(rng, rows, sort):
    """Cells with commas that are not decimal commas."""
    make, names = NOT_NUMBERS[sort]
    cells = make(rng, rows)
    if rng.random() < 0.3:
        share = rng.uniform(0.02, 0.2)
        cells = [None if rng.random() < share else cell for cell in cells]
    cells = as_array(cells)
    answers = {"old": "no", "new": "no"}
    return [Column(text_kind(names), cells, cells.copy(), "comma_no", decimal_comma=answers)]
