"""Builds the columns of every case except the decimal commas.

Each `make_...` function returns a list of columns. The first one is the column the case
is about, the others belong to it (for example the column that was copied).
`rows` is the number of keys that exist in both files. The rows that exist on one side
only are added later, in generate.py.
"""

import datetime
import math
import string
import unicodedata
from dataclasses import dataclass, field

import numpy as np

from base_data import KINDS, MISSING_WORDS, Kind, pick, whole_number

REPLACED_KINDS = {
    "codes": ["country_code", "currency", "airport", "product_code", "warehouse", "cost_center", "shelf"],
    "words": ["status", "department", "colour", "material", "payment", "shipping", "category",
              "job_title", "country_name", "city"],
    "integers": ["region_number", "reason_code", "postal_code", "account", "year"],
    "dates": ["date"],
}

COPIED_KINDS = {
    "text": ["city", "person", "product_code", "street", "address", "email", "order_ref", "cost_center"],
    "integers": ["postal_code", "account", "quantity", "reason_code"],
    "decimals": ["price", "weight", "rate", "temperature", "balance", "measurement"],
    "dates": ["date", "date", "timestamp"],
}

NOISE_KINDS = {
    "numbers": ["price", "weight", "rate", "temperature", "balance", "measurement", "quantity",
                "account", "postal_code"],
    "timestamps": ["timestamp", "timestamp", "timestamp", "timestamp", "date"],
    "text": ["person", "city", "street", "address", "email", "product_code", "order_ref", "comment"],
}

LOOKALIKE_KINDS = {
    "upper": ["city", "country_name", "status", "colour", "department", "category", "job_title"],
    "lower": ["city", "country_code", "currency", "department", "category", "airport", "job_title"],
    "accents": ["city"],
    "edges": ["city", "status", "category", "country_name", "shipping", "airport", "job_title"],
}

TWO_CODES = [
    ("Y", "N"), ("yes", "no"), (0, 1), (1, 2), ("M", "F"), ("A", "B"), ("active", "inactive"),
    ("new", "used"), ("EUR", "USD"), ("in", "out"), (10, 20), ("B2B", "B2C"),
]
CODE_NAMES = ["flag", "level", "type", "class", "priority", "group", "grade", "rating", "step", "channel"]
CODE_KINDS = ["status", "country_code", "currency", "colour", "payment", "shipping", "warehouse",
              "department", "reason_code", "region_number"]


@dataclass
class Column:
    kind: Kind
    old: np.ndarray
    new: np.ndarray
    case: str = "unchanged"
    planted: list = field(default_factory=list)
    separable: bool | None = None
    decimal_comma: dict | None = None
    copied_from: "Column | None" = None  # the name is not known yet, so the label is finished later
    name: str = ""


# ---------- small tools ----------


def as_array(values):
    """A numpy array of Python objects, so that text, dates and None can be mixed."""
    array = np.empty(len(values), dtype=object)
    array[:] = values
    return array


def differs(a, b):
    return np.array([x != y for x, y in zip(a, b)], dtype=bool)


def is_missing(values):
    return np.array([value is None for value in values], dtype=bool)


def whole_between(rng, low, high):
    """A random whole number, both ends included."""
    return int(rng.integers(low, high + 1))


def log_between(rng, low, high):
    """A random whole number, small ones as often as large ones (even on a log scale)."""
    value = math.exp(rng.uniform(math.log(low), math.log(high + 1)))
    return min(high, max(low, int(value)))


def many_rows(rng, low=60, high=1500):
    """How many rows a case has: half of the time even, half of the time on a log scale."""
    return whole_between(rng, low, high) if rng.random() < 0.5 else log_between(rng, low, high)


def falling_weights(rng, count, steepest=1.3):
    """Shares for `count` values: from all equal to a few common and many rare ones."""
    weights = 1 / np.arange(1, count + 1) ** rng.uniform(0, steepest)
    return weights / weights.sum()


def draw_many(rng, pool, count, different=0):
    """`count` values from the pool, at least `different` of them different."""
    pool = as_array(pool)
    first = rng.permutation(len(pool))[:different]
    rest = rng.choice(len(pool), size=count - len(first), p=falling_weights(rng, len(pool)))
    return pool[rng.permutation(np.concatenate([first, rest]).astype(int))]


def draw_twice_at_least(rng, pool, count):
    """`count` values from the pool, every value of the pool at least twice."""
    pool = as_array(pool)
    twice = np.concatenate([np.arange(len(pool)), np.arange(len(pool))])
    rest = rng.choice(len(pool), size=count - len(twice), p=falling_weights(rng, len(pool)))
    return pool[rng.permutation(np.concatenate([twice, rest]).astype(int))]


def draw_other(rng, pool, avoid, different=0):
    """One value per row that is not the value of `avoid` in that row."""
    while True:
        values = draw_many(rng, pool, len(avoid), different)
        for row in range(len(values)):
            while values[row] == avoid[row]:
                values[row] = pick(rng, pool)
        if len(set(values)) >= different:
            return values


def edit_text(rng, text):
    """One to three random character edits."""
    letters = string.ascii_lowercase + string.digits
    while True:
        result = list(text)
        for _ in range(whole_between(rng, 1, 3)):
            place = whole_between(rng, 0, len(result) - 1)
            action = pick(rng, ["change", "insert", "delete", "swap"])
            if action == "change":
                result[place] = pick(rng, letters)
            elif action == "insert":
                result.insert(place, pick(rng, letters))
            elif action == "delete" and len(result) > 2:
                del result[place]
            elif action == "swap" and place + 1 < len(result):
                result[place], result[place + 1] = result[place + 1], result[place]
        new = "".join(result)
        clean_spaces = " ".join(new.split()) == new
        if new != text and clean_spaces and new.lower() not in MISSING_WORDS:
            return new


def rows_that_may_change(rng, old, except_value=None):
    """Filled rows in random order, but one row of every value is left out.

    That row keeps its value, so no value disappears from the column by accident.
    """
    seen = set()
    free = []
    for row in rng.permutation(len(old)):
        value = old[row]
        if value is None or value == except_value:
            continue
        if value in seen:
            free.append(row)
        seen.add(value)
    return np.array(free, dtype=int)


# ---------- value_replaced and near_miss ----------


def without_accents(text):
    parts = unicodedata.normalize("NFD", text)
    return "".join(sign for sign in parts if not unicodedata.combining(sign))


LOOKALIKE_CHANGE = {
    "upper": str.upper,
    "lower": str.lower,
    "accents": without_accents,
    "edges": str.strip,
}


def lookalike_values(rng, style):
    """The values A and B, the other values of the column, and the kind of the column."""
    kind = KINDS[pick(rng, LOOKALIKE_KINDS[style])]
    change = LOOKALIKE_CHANGE[style]
    while True:
        pool = kind.make(rng, whole_between(rng, 8, min(kind.largest, 90)))
        if style == "edges":
            share = rng.uniform(0.3, 0.8)
            pads = ["{} ", " {}", "{}  ", " {} "]
            pool = [pick(rng, pads).format(v) if rng.random() < share else v for v in pool]
        # Values that the change would touch. One becomes A, the others stay as they are.
        touched = [value for value in pool if change(value) != value]
        if len(touched) >= 6:
            a = touched[0]
            return a, change(a), [value for value in pool if value != a], kind


def random_new_value(rng, kind, value, pool, method):
    """Another value for one cell, used where a column has changes without a pattern."""
    while True:
        if method == "replace":
            new = pick(rng, pool)
        elif method == "edit":
            new = edit_text(rng, value)
        elif kind.type == "date":
            new = value + datetime.timedelta(days=whole_between(rng, -40, 40))
        else:
            new = value + whole_between(rng, -25, 25)
        if new != value:
            return new


def make_value_replaced(rng, rows, case, group=None, style=None, b_exists=False,
                        near_miss=False):
    """One value A becomes B in every row that has it. For near_miss: in almost every row."""
    if case == "few_rows":
        rows_a = whole_between(rng, 25, 40)
    else:
        rows_a = many_rows(rng)
    missing = 0
    if case == "missing_values":
        missing = whole_between(rng, math.ceil(0.12 * rows), int(0.37 * rows))
        rows_a = min(rows_a, rows - missing - 300)
    filled = rows - rows_a - missing  # rows with a value other than A

    if case == "lookalike":
        a, b, others, kind = lookalike_values(rng, style)
    else:
        kind = KINDS[pick(rng, REPLACED_KINDS[group])]
        size = log_between(rng, 3, min(kind.largest - 2, filled // 3, 400))
        a, b, *others = kind.make(rng, size + 2)
    if b_exists:
        # At a random place, because the first values of the list are the common ones.
        others.insert(whole_between(rng, 0, len(others) - 1), b)

    old = as_array([a] * rows_a + list(draw_twice_at_least(rng, others, filled)) + [None] * missing)
    old = old[rng.permutation(rows)]
    new = old.copy()
    has_a = np.flatnonzero(old == a)
    new[has_a] = b

    if near_miss:
        for row in rng.permutation(has_a)[: whole_between(rng, 1, 10)]:
            third = pick(rng, [value for value in others if value != b])
            new[row] = a if rng.random() < 0.5 else third

    if case == "other_changes":
        free = rows_that_may_change(rng, old, a)
        most = int(0.4 * (rows - rows_a))
        count = whole_between(rng, 10, most) if rng.random() < 0.5 else log_between(rng, 10, most)
        method = "replace"
        if kind.type in ("int", "date"):
            method = pick(rng, ["replace", "amount"])
        elif min(len(value) for value in others) >= 4:
            method = pick(rng, ["replace", "edit"])
        for row in free[:count]:
            value = a
            while value == a:
                value = random_new_value(rng, kind, old[row], others, method)
            new[row] = value

    if case == "missing_values":
        without_a = rows - rows_a
        count = whole_between(rng, math.ceil(0.01 * without_a), int(0.03 * without_a))
        lost = whole_between(rng, 1, count - 1)
        new[rows_that_may_change(rng, old, a)[:lost]] = None
        for row in rng.permutation(np.flatnonzero(is_missing(old)))[: count - lost]:
            new[row] = pick(rng, others)

    column = Column(kind, old, new, case)
    if near_miss:
        column.case = "near_miss"
    else:
        column.planted = [{"rule": "value_replaced", "params": {"old": str(a), "new": str(b)}}]
        column.separable = True if case == "lookalike" else None
    return [column]


# ---------- copied_column ----------


def make_copied_column(rng, rows, case, group, was_missing, separable=None, rest_differs=False):
    """Column C takes the value of column S in some rows. S is the same in both files.

    Every row has one of four roles:
      copied   the value of S was copied to C
      other    C changed to something else at random
      idle     the copy would change C here too, but it was not made
      settled  the copy would change nothing: S is missing, or C is already equal to S
    """
    if case == "few_rows":
        copied_rows = whole_between(rng, 25, 60)
    else:
        copied_rows = many_rows(rng)
    other_rows = idle_rows = 0
    if case == "other_changes":
        copied_rows = min(copied_rows, 1450)
        low = math.ceil(copied_rows * 0.05 / 0.95)
        high = int(copied_rows * 0.15 / 0.85)
        other_rows = whole_between(rng, low, high)
    if case == "partial":
        possible = whole_between(rng, 600, int(0.95 * rows))
        copied_rows = whole_between(rng, math.ceil(0.1 * possible), int(0.6 * possible))
        idle_rows = possible - copied_rows
    if rest_differs:
        idle_rows = int(rng.uniform(0.5, 0.98) * (rows - copied_rows))

    kind = KINDS[pick(rng, COPIED_KINDS[group])]
    pool = kind.make(rng, log_between(rng, 60, min(kind.largest, 1500)))

    order = rng.permutation(rows)
    copied, other, idle, settled = np.split(
        order, np.cumsum([copied_rows, other_rows, idle_rows])
    )
    source = as_array([None] * rows)
    old = as_array([None] * rows)

    source[copied] = draw_many(rng, pool, copied_rows, different=min(50, copied_rows))
    if not was_missing:
        old[copied] = draw_other(rng, pool, source[copied], different=20)

    source[idle] = draw_many(rng, pool, idle_rows)
    if case == "partial" and was_missing:
        pass  # these cells are missing too, and stay missing
    else:
        old[idle] = draw_other(rng, pool, source[idle])

    values = draw_many(rng, pool, len(settled))
    source_filled = 0 if rng.random() < 0.25 else rng.uniform(0.5, 1)
    has_source = rng.random(len(settled)) < source_filled
    both_missing = rng.random(len(settled)) < pick(rng, [0, 0, 0.1, 0.4])
    values[both_missing & ~has_source] = None
    old[settled] = values
    source[settled[has_source]] = values[has_source]

    source[other] = draw_many(rng, pool, other_rows)
    old[other] = draw_many(rng, pool, other_rows)
    new = old.copy()
    new[copied] = source[copied]
    for row in other:
        if was_missing and rng.random() < 0.5:
            old[row] = None
        while new[row] == old[row] or new[row] == source[row]:
            new[row] = pick(rng, pool)

    source_column = Column(kind, source, source.copy())
    column = Column(kind, old, new, case, copied_from=source_column, separable=separable)
    if case != "lookalike":
        return [column, source_column]

    # A second column that could be the source as well.
    second = as_array([None] * rows)
    second[copied] = source[copied]
    has_second = rng.random(len(settled)) < rng.uniform(0.5, 1)
    second[settled[has_second]] = values[has_second]
    if separable:
        low, high = math.ceil(0.1 * copied_rows), int(0.3 * copied_rows)
        changed = rng.permutation(copied)[: whole_between(rng, low, high)]
        second[changed] = draw_other(rng, pool, source[changed])
    return [column, source_column, Column(kind, second, second.copy())]


# ---------- columns of a few codes: chance_copy and part of the noise ----------


def code_pool(rng, count):
    """`count` different codes or small whole numbers, and a kind for the column."""
    if count == 2:
        values = list(pick(rng, TWO_CODES))
    elif rng.random() < 0.5:
        start = whole_between(rng, 0, 3)
        values = list(range(start, start + count))
    else:
        kind = KINDS[pick(rng, CODE_KINDS)]
        return kind.make(rng, count), kind
    values = [values[i] for i in rng.permutation(len(values))]
    type_name = "int" if isinstance(values[0], int) else "text"
    return values, Kind(type_name, CODE_NAMES, whole_number(0, 9), count)


def common_weights(rng, count, low, high):
    """Shares where the first value holds between `low` and `high` of the rows."""
    top = rng.uniform(low, high)
    return np.concatenate([[top], (1 - top) * falling_weights(rng, count - 1)])


def draw_codes(rng, pool, count, weights):
    return as_array(pool)[rng.choice(len(pool), size=count, p=weights)]


def make_chance_copy(rng, rows, one_common_value):
    """C and S are filled independently. They are often equal only because values are few."""
    while True:
        pool, kind = code_pool(rng, whole_between(rng, 2, 8))
        if one_common_value:
            weights_s = common_weights(rng, len(pool), 0.92, 0.98)
            weights_c = common_weights(rng, len(pool), 0.92, 0.98)
            share = rng.uniform(0.08, 0.35)
        else:
            weights_s = np.sort(rng.dirichlet(np.ones(len(pool))))[::-1]
            weights_c = np.sort(rng.dirichlet(np.ones(len(pool))))[::-1]
            share = rng.uniform(0.08, 0.6)
        source = draw_codes(rng, pool, rows, weights_s)
        new = draw_codes(rng, pool, rows, weights_c)
        old = new.copy()
        changed = rng.permutation(rows)[: int(share * rows)]
        old[changed] = draw_other(rng, pool, new[changed])

        # One row of every value keeps it, so that no value is replaced as a whole.
        for value in pool:
            has_value = np.flatnonzero(old == value)
            if len(has_value) and not np.any(new[has_value] == value):
                new[has_value[0]] = value

        changed = differs(old, new)
        equal = np.mean(new[changed] == source[changed])
        enough_values = min(len(set(source)), len(set(new)), len(set(old))) >= 2
        if enough_values and (equal > 0.82 if one_common_value else 0.3 <= equal <= 0.8):
            return [Column(kind, old, new, "chance_copy"), Column(kind, source, source.copy())]


# ---------- noise ----------


def shuffle_rows(rng, values, chosen):
    """Exchange the values of the chosen rows at random."""
    result = values.copy()
    result[chosen] = values[rng.permutation(chosen)]
    return result


def random_amount(rng, kind, scale, shape):
    """A random amount for one number, never zero."""
    while True:
        amount = float(rng.normal(0, scale) if shape == "normal" else rng.uniform(-scale, scale))
        if kind.type == "int":
            amount = round(amount)
        elif kind.decimals is not None:
            amount = round(amount, kind.decimals)
        if amount != 0:
            return amount


def random_time(rng, unit):
    """A random shift, never zero. Hours are drawn evenly from -12 to 12."""
    most = {"seconds": 59, "minutes": 59, "hours": 12, "days": 30}[unit]
    amount = 0
    while amount == 0:
        amount = whole_between(rng, -most, most)
    return datetime.timedelta(**{unit: amount})


def noise_methods(group, kind, every_row, codes):
    """The ways in which a column of this kind may change."""
    if group == "numbers":
        methods = ["amount", "amount", "replace", "shuffle"]
    elif group == "timestamps" and kind.type == "date":
        methods = ["days", "replace", "shuffle"]
    elif group == "timestamps":
        methods = ["seconds", "minutes", "hours", "hours", "replace", "shuffle"]
    elif group == "text":
        methods = ["edit", "edit", "replace", "shuffle"]
    elif kind.type == "int" and codes > 2:
        methods = ["replace", "amount", "shuffle"]
    else:
        methods = ["replace", "shuffle"]
    if every_row:
        methods = [method for method in methods if method != "shuffle"]
    return methods


def noise_base(rng, rows, group, code_style):
    """The kind, the pool, the shares of the pool values, and the old values."""
    if group != "codes":
        kind = KINDS[pick(rng, NOISE_KINDS[group])]
        pool = kind.make(rng, log_between(rng, 60, min(kind.largest, 2000)))
        weights = falling_weights(rng, len(pool), steepest=1.0)
        return kind, pool, weights, draw_many(rng, pool, rows, different=50)
    if code_style == "two":
        pool, kind = code_pool(rng, 2)
        weights = common_weights(rng, 2, 0.5, 0.93)
    elif code_style == "one_common":
        pool, kind = code_pool(rng, whole_between(rng, 3, 12))
        weights = common_weights(rng, len(pool), 0.53, 0.92)
    else:
        pool, kind = code_pool(rng, whole_between(rng, 3, 20))
        weights = falling_weights(rng, len(pool))
    return kind, pool, weights, draw_codes(rng, pool, rows, weights)


def make_noise(rng, rows, group, every_row=False, code_style=None):
    """A column whose changes are random. No row follows a rule."""
    kind, pool, weights, old = noise_base(rng, rows, group, code_style)
    method = pick(rng, noise_methods(group, kind, every_row, len(pool)))

    if not every_row and rng.random() < 0.15:
        old[rng.random(rows) < rng.uniform(0.02, 0.2)] = None
    filled = np.flatnonzero(~is_missing(old))

    if every_row:
        share = 1.0
    elif rng.random() < 0.3:
        share = math.exp(rng.uniform(math.log(0.01), 0))
    else:
        share = rng.uniform(0.01, 1)
    count = max(math.ceil(0.01 * rows), round(share * len(filled)))

    if group == "numbers":
        numbers = np.array([float(old[row]) for row in filled])
        scale = float(np.std(numbers)) * 10 ** rng.uniform(-2, 0.2)
        scale = max(scale, 1.0 if kind.type == "int" else 10.0 ** -(kind.decimals or 3))
        shape = pick(rng, ["normal", "even"])

    while True:
        chosen = rng.permutation(filled)[:count]
        new = old.copy()
        if method == "shuffle":
            new = shuffle_rows(rng, old, chosen)
        elif method == "replace":
            new[chosen] = draw_codes(rng, pool, len(chosen), weights)
            for row in chosen:
                while new[row] == old[row]:
                    new[row] = pick(rng, pool)
        else:
            for row in chosen:
                if method == "edit":
                    new[row] = edit_text(rng, old[row])
                elif group == "timestamps":
                    new[row] = old[row] + random_time(rng, method)
                elif group == "codes":
                    new[row] = old[row] + pick(rng, [-3, -2, -1, 1, 2, 3])
                else:
                    new[row] = old[row]
                    while new[row] == old[row]:
                        new[row] = old[row] + random_amount(rng, kind, scale, shape)
                        if kind.decimals is not None:
                            new[row] = round(new[row], kind.decimals) + 0.0
        if np.sum(differs(old, new)) >= math.ceil(0.01 * rows):
            return [Column(kind, old, new, "noise")]
        count = min(2 * count, len(filled))  # after a shuffle many cells can be as before


# ---------- columns without changes ----------


def make_unchanged(rng, rows):
    kind = KINDS[pick(rng, list(KINDS))]
    pool = kind.make(rng, log_between(rng, min(8, kind.largest), min(kind.largest, 2000)))
    values = draw_many(rng, pool, rows, different=len(pool) if len(pool) < rows else 0)
    if rng.random() < 0.3:
        values[rng.random(rows) < rng.uniform(0.02, 0.4)] = None
    return [Column(kind, values, values.copy())]
