"""Checks data made by generate.py against bench/SPEC.md.

    python bench/hidden_v2/check.py DIR

It reads the files from disk and shares no code with the generator. Every definition of
the spec is tested again from the values. The last line is PASS or FAIL.
"""

import csv
import datetime
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

CASE_COUNTS = {
    ("value_replaced", "easy"): 130,
    ("value_replaced", "few_rows"): 30,
    ("value_replaced", "other_changes"): 50,
    ("value_replaced", "missing_values"): 20,
    ("value_replaced", "lookalike"): 20,
    ("copied_column", "easy"): 130,
    ("copied_column", "few_rows"): 30,
    ("copied_column", "partial"): 30,
    ("copied_column", "other_changes"): 40,
    ("copied_column", "lookalike"): 20,
    (None, "near_miss"): 100,
    (None, "chance_copy"): 100,
    (None, "noise"): 2000,
    (None, "comma_clear"): 150,
    ("sign_flip", "comma_clear"): 50,
    (None, "comma_unclear"): 75,
    (None, "comma_no"): 75,
}
COMMA_CASES = {"comma_clear", "comma_unclear", "comma_no"}

INTEGER = re.compile(r"-?(0|[1-9][0-9]*)")
POINT_NUMBER = re.compile(r"-?[0-9]+\.[0-9]+")
COMMA_NUMBER = re.compile(r"-?(0|[1-9][0-9]*),([0-9]+)")
DATE = re.compile(r"\d{4}-\d\d-\d\d")
TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d")

failures = defaultdict(list)  # text of the check -> places where it failed
seen = Counter()  # what was found, for the checks over the whole set and the summary


def check(condition, text, place=""):
    if not condition:
        failures[text].append(place)
    return condition


# ---------- reading ----------


def read_csv(path):
    """Names and columns of a CSV file as text. An empty field becomes None."""
    with open(path, encoding="utf-8", newline="") as file:
        header, *rows = csv.reader(file)
    check(all(len(row) == len(header) for row in rows), "all CSV rows have the same length", str(path))
    columns = [[cell if cell != "" else None for cell in column] for column in zip(*rows)]
    return dict(zip(header, columns)), len(header)


def csv_type(cells):
    """The type of a CSV column, from the cells of both files."""
    cells = {cell for cell in cells if cell is not None}
    if all(INTEGER.fullmatch(cell) for cell in cells):
        return "int", int
    if all(INTEGER.fullmatch(cell) or POINT_NUMBER.fullmatch(cell) for cell in cells):
        return "decimal", float
    if all(DATE.fullmatch(cell) for cell in cells):
        return "date", datetime.date.fromisoformat
    if all(TIMESTAMP.fullmatch(cell) for cell in cells):
        return "timestamp", datetime.datetime.fromisoformat
    return "text", str


def arrow_type(kind):
    for name, test in [("int", pa.types.is_integer), ("decimal", pa.types.is_floating),
                       ("date", pa.types.is_date), ("timestamp", pa.types.is_timestamp),
                       ("text", pa.types.is_string)]:
        if test(kind):
            return name
    return str(kind)


class Column:
    """One value column. `old` and `new` hold the rows whose key is in both files, in the same order."""

    def __init__(self, name, kind, old_file, new_file, old, new):
        self.name, self.type = name, kind
        self.old_file, self.new_file = old_file, new_file  # all 2,000 values of each file
        self.old, self.new = old, new
        self.changed = [i for i in range(len(old)) if old[i] != new[i]]


def read_pair(folder):
    """Reads both files, checks keys and shape. Returns the columns and the file format."""
    place = folder.name
    files = sorted(path.name for path in folder.iterdir())
    is_csv = files == ["new.csv", "old.csv"]
    if not check(is_csv or files == ["new.parquet", "old.parquet"], "a pair is two files of one format", place):
        return {}, "?"

    if is_csv:
        (old, old_width), (new, new_width) = read_csv(folder / "old.csv"), read_csv(folder / "new.csv")
        check(len(old) == old_width and len(new) == new_width, "column names are unique", place)
    else:
        tables = [pq.read_table(folder / f"{side}.parquet") for side in ("old", "new")]
        check(tables[0].schema.equals(tables[1].schema), "both Parquet files have the same schema", place)
        old, new = [table.to_pydict() for table in tables]
        check(all("" not in values for values in [*old.values(), *new.values()]), "no empty strings", place)
    check(list(old) == list(new), "both files have the same columns", place)
    check(len(old) - 1 <= 20, "at most 20 value columns", place)

    ids = []
    for side in (old, new):
        keys = side.pop("id")
        if is_csv:
            check(all(key and INTEGER.fullmatch(key) for key in keys), "id is an integer", place)
        keys = [int(key) for key in keys]
        check(len(keys) == 2000, "2,000 rows per table", place)
        check(len(set(keys)) == len(keys), "id is unique", place)
        check(keys != sorted(keys), "the rows are shuffled", place)
        ids.append(keys)
    old_place = {key: i for i, key in enumerate(ids[0])}
    new_place = {key: i for i, key in enumerate(ids[1])}
    common = [key for key in ids[0] if key in new_place]
    check(common != [key for key in ids[1] if key in old_place], "both sides are shuffled differently", place)
    for keys in ids:
        check(0.01 <= 1 - len(common) / len(keys) <= 0.03, "1 to 3% of the rows of a file are only there", place)
    every_key = len(old_place.keys() | new_place.keys())
    check(0.01 <= 1 - len(common) / every_key <= 0.03, "1 to 3% of all keys are on one side only", place)

    columns = {}
    for name in old:
        old_file, new_file = old[name], new[name]
        columns[name] = (old_file, new_file)
    return (columns, [old_place[key] for key in common], [new_place[key] for key in common],
            None if is_csv else tables[0].schema), "csv" if is_csv else "parquet"


def make_column(name, raw, label):
    """Turns the cells into values, except in the decimal comma columns, which stay text."""
    cells, old_rows, new_rows, schema = raw
    old_file, new_file = cells[name]
    if schema is not None:
        kind = arrow_type(schema.field(name).type)
    elif label["case"] in COMMA_CASES:
        kind = "raw"
    else:
        kind, convert = csv_type(old_file + new_file)
        old_file = [None if cell is None else convert(cell) for cell in old_file]
        new_file = [None if cell is None else convert(cell) for cell in new_file]
    return Column(name, kind, old_file, new_file, [old_file[i] for i in old_rows], [new_file[i] for i in new_rows])


# ---------- tools ----------


def share(part, whole):
    return part / whole if whole else 0


def new_values_of(column):
    """For every old value of the column: how often it became which new value."""
    result = defaultdict(Counter)
    for old, new in zip(column.old, column.new):
        if old is not None:
            result[old][new] += 1
    return result


def check_no_other_replaced(column, a, place):
    """No value other than A disappears from its rows in favour of one single value."""
    for value, targets in new_values_of(column).items():
        replaced = len(targets) == 1 and value not in targets
        if value != a:
            check(not replaced, "no other value is replaced as a whole", place)


def plain(text):
    """The text without accents."""
    letters = unicodedata.normalize("NFD", text)
    return "".join(letter for letter in letters if unicodedata.category(letter) != "Mn")


def covers_a_year(values):
    days = [value for value in values if value is not None]
    return (max(days) - min(days)).days >= 365


def decimal_comma_answer(cells):
    """The answer of the spec for one column of one CSV file: yes, unclear or no."""
    cells = [cell for cell in cells if cell is not None and cell != "N/A"]
    commas = [match for match in map(COMMA_NUMBER.fullmatch, cells) if match]
    commas = [match for match in commas if len(match[1]) + len(match[2]) <= 36]
    integers = sum(1 for cell in cells if INTEGER.fullmatch(cell))
    clear = sum(1 for match in commas if match[1] == "0" or len(match[1]) > 3 or len(match[2]) != 3)
    fitting = len(commas) + integers
    if fitting == len(cells) and len(commas) >= 3 and clear >= 3 and clear >= 0.1 * len(commas):
        return "yes"
    if len(commas) >= 3 and fitting >= 0.9 * len(cells):
        return "unclear"
    return "no"


# ---------- planted cases ----------


def check_value_replaced(column, label, place):
    case, params = label["case"], label["planted"][0]["params"]
    check(set(params) == {"old", "new"}, "value_replaced has the params old and new", place)
    a, b = params["old"], params["new"]
    check(a != b, "A and B are different", place)
    check(column.type in ("text", "int", "date"), "value_replaced is in text, integers or dates", place)
    seen[f"value_replaced in {column.type}"] += 1

    with_a = [i for i, value in enumerate(column.old) if str(value) == a and value is not None]
    others = [i for i in range(len(column.old)) if str(column.old[i]) != a or column.old[i] is None]
    if not check(with_a, "A is in the old file", place):
        return
    low, high = (25, 40) if case == "few_rows" else (60, 1500)
    check(low <= len(with_a) <= high, f"value_replaced {case}: {low} to {high} rows have A", place)
    check(all(column.new[i] is not None and str(column.new[i]) == b for i in with_a), "every A became B", place)
    check(all(str(value) != a for value in column.new_file if value is not None), "A is gone from the new file", place)
    in_old_file = any(str(value) == b for value in column.old_file if value is not None)
    in_old_rows = any(str(value) == b for value in column.old if value is not None)
    check(in_old_file == in_old_rows, "B is in rows with a common key, or nowhere in the old file", place)
    seen["value_replaced: B is new"] += not in_old_file
    check_no_other_replaced(column, column.old[with_a[0]], place)

    also_changed = [i for i in others if column.old[i] != column.new[i]]
    if case == "other_changes":
        check(10 <= len(also_changed) <= 0.4 * len(others),
              "value_replaced other_changes: 10 rows to 40% of the rows without A change", place)
    elif case == "missing_values":
        check_missing(column, others, also_changed, place)
    else:
        check(not also_changed, f"value_replaced {case}: nothing else changes", place)

    if case == "lookalike":
        changes = {"upper": str.upper, "lower": str.lower, "accents": plain, "edges": str.strip}
        fitting = [name for name, change in changes.items() if change(a) == b]
        if check(len(fitting) == 1, "lookalike: B is A in another case, without accents or edge spaces", place):
            seen[f"lookalike {fitting[0]}"] += 1
            change = changes[fitting[0]]
            against = sum(1 for i in others if column.old[i] is not None and change(column.old[i]) != column.old[i])
            check(against >= 5, "lookalike: at least 5 rows speak against the other reading", place)
        check(label["separable"] is True, "value_replaced lookalike is labelled separable", place)
    elif column.type == "text":
        check(plain(a).strip().lower() != plain(b).strip().lower(), "B looks like A only in lookalike", place)


def check_missing(column, others, also_changed, place):
    rows = len(column.old)
    lost = [i for i in also_changed if column.new[i] is None]
    found = [i for i in also_changed if column.old[i] is None]
    check(len(lost) + len(found) == len(also_changed), "missing_values: only missing cells change", place)
    check(lost and found, "missing_values: cells become missing and stop being missing", place)
    check(0.01 <= share(len(also_changed), len(others)) <= 0.03, "missing_values: 1 to 3% of rows without A", place)
    both = sum(1 for old, new in zip(column.old, column.new) if old is None and new is None)
    for count in (both, column.old.count(None), column.new.count(None)):
        check(0.1 <= count / rows <= 0.4, "missing_values: 10 to 40% are missing", place)


def check_copied_column(column, label, columns, labels, place):
    case, params = label["case"], label["planted"][0]["params"]
    if not check(set(params) == {"from"} and params["from"] in columns, "copied_column names a column", place):
        return
    source = columns[params["from"]]
    check(source.name != column.name, "a column is not a copy of itself", place)
    check(labels[source.name]["case"] == "unchanged" and not source.changed, "S is the same in both files", place)
    check(source.type == column.type, "C and S have the same type", place)
    seen[f"copied_column in {'date' if column.type == 'timestamp' else column.type}"] += 1

    copies = [i for i in column.changed if source.old[i] is not None and column.new[i] == source.old[i]]
    if not check(copies, "copied_column has copies", place):
        return
    low, high = (25, 60) if case == "few_rows" else (60, 1500)
    check(low <= len(copies) <= high, f"copied_column {case}: {low} to {high} rows", place)
    different = len({source.old[i] for i in copies})
    check(different >= min(50, len(copies)), "S has at least 50 different values in the affected rows", place)

    missing_before = sum(1 for i in copies if column.old[i] is None)
    check(missing_before in (0, len(copies)), "C was missing before in all copied rows or in none", place)
    seen["copied_column: C was missing"] += missing_before > 0
    if missing_before == 0:
        check(len({column.old[i] for i in copies}) >= 20, "at least 20 different old values", place)
    check(sum(1 for value in column.old if value is not None) >= 50, "C is not an empty column", place)

    other = len(column.changed) - len(copies)
    if case == "other_changes":
        check(0.05 <= other / len(column.changed) <= 0.15, "copied_column: 5 to 15% other changes", place)
    else:
        check(other == 0, f"copied_column {case}: all changes are copies", place)

    changed = set(column.changed)
    not_made = [i for i in range(len(column.old))
                if i not in changed and source.old[i] is not None and source.old[i] != column.old[i]]
    if case == "partial":
        made = share(len(copies), len(copies) + len(not_made))
        check(0.1 <= made <= 0.6, "partial: 10 to 60% of the rows in which the rule could apply", place)
    elif case != "few_rows":
        check(not not_made, f"copied_column {case}: every possible copy was made", place)

    if case == "lookalike":
        check_second_source(column, source, copies, label, columns, labels, place)
    else:
        check(label["separable"] is None, "separable only in lookalike", place)


def check_second_source(column, source, copies, label, columns, labels, place):
    """Exactly one other column fits the copies: fully, or with 10 to 30% exceptions."""
    fitting = []
    for other in columns.values():
        if other.name in (column.name, source.name) or other.type != column.type:
            continue
        equal = share(sum(1 for i in copies if other.old[i] == source.old[i]), len(copies))
        if equal >= 0.7:
            fitting.append((other, equal))
    if not check(len(fitting) == 1, "lookalike: exactly one second column fits", place):
        return
    other, equal = fitting[0]
    check(labels[other.name]["case"] == "unchanged", "lookalike: the second column does not change", place)
    seen[f"copied_column lookalike, separable {label['separable']}"] += 1
    if label["separable"]:
        check(0.7 <= equal <= 0.9, "lookalike: the second column differs in 10 to 30%", place)
        return
    check(equal == 1, "lookalike, not separable: the second column is equal", place)
    changed = set(column.changed)
    against = sum(1 for i in range(len(column.old))
                  if i not in changed and other.old[i] is not None and other.old[i] != column.old[i])
    check(against == 0, "lookalike, not separable: no unchanged row tells them apart", place)


# ---------- columns that must not be explained ----------


def check_near_miss(column, place):
    """The label does not name A, so it is searched: nearly all its rows got one other value."""
    found = []
    for value, targets in new_values_of(column).items():
        rows = sum(targets.values())
        b, hits = max(((new, count) for new, count in targets.items() if new != value),
                      key=lambda item: item[1], default=(None, 0))
        if b is not None and 25 <= rows <= 1500 and 1 <= rows - hits <= 10 and hits >= 0.5 * rows:
            found.append(value)
    check(len(found) == 1, "near_miss: one value is replaced with 1 to 10 exceptions", place)
    check(column.type in ("text", "int", "date"), "near_miss is in text, integers or dates", place)
    check_no_other_replaced(column, None, place)


def check_chance_copy(column, columns, labels, place):
    values = {value for value in column.old + column.new if value is not None}
    check(2 <= len(values) <= 8, "chance_copy: 2 to 8 different values", place)
    check_no_other_replaced(column, None, place)
    best, best_source = 0, None
    for other in columns.values():
        if other.name == column.name or other.type != column.type or labels[other.name]["case"] != "unchanged":
            continue
        if not 2 <= len(set(other.old) - {None}) <= 8:
            continue
        equal = share(sum(1 for i in column.changed if column.new[i] == other.old[i]), len(column.changed))
        if equal > best:
            best, best_source = equal, other
    if not check(best >= 0.3, "chance_copy: a column is equal in at least 30% of the changes", place):
        return
    most_common = Counter(best_source.old).most_common(1)[0][1] / len(best_source.old)
    if best > 0.8 and most_common > 0.8:
        seen["chance_copy with one common value"] += 1


def noise_group(column):
    different = len({value for value in column.old if value is not None})
    if column.type in ("date", "timestamp"):
        return "timestamps"
    if column.type in ("int", "text") and different <= 30:
        return "codes"
    return "text" if column.type == "text" else "numbers"


def check_noise(column, place):
    rows = len(column.old)
    group = noise_group(column)
    seen[f"noise {group}"] += 1
    part = len(column.changed) / rows
    check(part >= 0.01, "noise: at least 1% of the rows change", place)
    seen["noise: every row changes"] += part == 1
    seen["noise: less than 10% of the rows change"] += part < 0.1
    seen["noise: more than 80% of the rows change"] += part > 0.8
    if group == "codes":
        both = {value for value in column.old + column.new if value is not None}
        top = Counter(value for value in column.old if value is not None).most_common(1)[0][1]
        seen["noise: two codes"] += len(both) == 2
        seen["noise: one value in 50 to 95%"] += 0.5 <= top / rows <= 0.95
        seen["noise: one value in 50 to 95%, more than two codes"] += len(both) > 2 and 0.5 <= top / rows <= 0.95

    # No column may follow a rule on purpose. 80% of the changes is what the spec asks of an explanation.
    # Less can happen by chance: small amounts on many whole numbers look a little like rounding.
    if group == "codes" or not column.changed:
        return
    pairs = [(column.old[i], column.new[i]) for i in column.changed]
    if group == "numbers":
        ratios = Counter(round(new / old, 9) for old, new in pairs if old)
        fits = [max(ratios.values(), default=0)]
        for digits in (-2, -1, 0, 1, 2, 3):
            fits.append(sum(1 for old, new in pairs if round(old, digits) == new))
            fits.append(sum(1 for old, new in pairs if round(new, digits) == old))
    elif group == "timestamps":
        fits = [max(Counter(new - old for old, new in pairs).values())]
        if column.type == "timestamp":
            for zero in ({"second": 0}, {"second": 0, "minute": 0}, {"second": 0, "minute": 0, "hour": 0}):
                fits.append(sum(1 for old, new in pairs if old.replace(**zero) == new))
                fits.append(sum(1 for old, new in pairs if new.replace(**zero) == old))
    else:
        fits = [sum(1 for old, new in pairs if change(old) == change(new))
                for change in (str.lower, plain, lambda text: " ".join(text.split()))]
    check(max(fits) < 0.8 * len(pairs), "noise: no simple rule fits 80% of the changes", place)
    seen["noise: a simple rule fits 30 to 80% of the changes by chance"] += max(fits) >= 0.3 * len(pairs)


# ---------- decimal commas ----------


def check_commas(column, label, place):
    answers, case = label["decimal_comma"], label["case"]
    check(set(answers) == {"old", "new"}, "decimal_comma has an answer for both files", place)
    cells = [cell for cell in column.old_file + column.new_file if cell is not None and cell != "N/A"]
    seen[f"{case} with integers"] += any(INTEGER.fullmatch(cell) for cell in cells)
    seen[f"{case} with missing cells"] += None in column.old
    seen[f"{case} with N/A"] += "N/A" in column.old
    if case == "comma_clear":
        check_comma_clear(column, label, answers, place)
        return
    check(answers["old"] == answers["new"] == case.removeprefix("comma_"), f"{case} has the right label", place)
    check(not column.changed, f"{case}: both files have the same cells", place)
    if case == "comma_unclear":
        fits = re.compile(r"-?[1-9][0-9]{0,2},[0-9]{3}")
        check(all(fits.fullmatch(cell) for cell in cells if "," in cell),
              "comma_unclear: 1 to 3 digits, then 3 decimals", place)
        return
    for file in (column.old_file, column.new_file):
        filled = [cell for cell in file if cell is not None]
        misfits = [cell for cell in filled if not (COMMA_NUMBER.fullmatch(cell) or INTEGER.fullmatch(cell))]
        check(len(misfits) >= 0.2 * len(filled), "comma_no: at least 20% of the cells do not fit", place)
        if all(re.fullmatch(r"\d\d,\d\d,\d{4}", cell) for cell in filled):
            seen["comma_no dates"] += 1
            days = [datetime.datetime.strptime(cell, "%d,%m,%Y") for cell in filled]
            check(covers_a_year(days), "dates and timestamps cover at least a year", place)
        elif all(re.fullmatch(r"\d+(,\d+)*", cell) for cell in filled):
            seen["comma_no lists"] += 1
            long = sum(1 for cell in filled if cell.count(",") >= 2)
            check(long >= 0.2 * len(filled), "comma_no: 20% of the lists have two or more commas", place)
        elif all(POINT_NUMBER.fullmatch(cell) for cell in misfits):
            seen["comma_no points and commas"] += 1
            check(any("," in cell for cell in filled), "comma_no: points and commas are mixed", place)
        else:
            seen["comma_no units"] += 1
            check(all(re.fullmatch(r"\d+,\d+ \S+", cell) for cell in misfits), "comma_no: number and unit", place)


def comma_value(cell):
    """The value of a cell. Text such as N/A stays text."""
    if cell is None or cell == "N/A":
        return cell
    return float(cell.replace(",", "."))


def check_comma_clear(column, label, answers, place):
    seen[f"comma_clear {answers['old']}/{answers['new']}"] += 1
    check("yes" in answers.values() and "unclear" not in answers.values(), "comma_clear has a yes", place)
    for file, answer in ((column.old_file, answers["old"]), (column.new_file, answers["new"])):
        if answer == "no":
            check(not any(cell and "," in cell for cell in file), "the file without decimal commas has none", place)
            continue
        numbers = [cell.lstrip("-").split(",") for cell in file if cell and "," in cell]
        decimals = {len(number[1]) for number in numbers}
        check(decimals <= {1, 2, 3, 4}, "comma_clear: 1 to 4 decimals", place)
        seen[f"comma_clear file with {'mixed' if len(decimals) > 1 else min(decimals)} decimals"] += 1
        if decimals == {3}:
            clear = sum(1 for whole, _ in numbers if whole == "0" or int(whole) >= 1000)
            check(clear >= 0.2 * len(numbers), "comma_clear: 3 decimals, 20% below 1 or from 1,000 on", place)
    old = [comma_value(cell) for cell in column.old]
    new = [comma_value(cell) for cell in column.new]
    if label["planted"]:
        check(answers == {"old": "yes", "new": "yes"}, "sign_flip: both files have commas", place)
        check(label["planted"][0]["params"] == {}, "sign_flip has no params", place)
        numbers = [(a, b) for a, b in zip(old, new) if isinstance(a, float)]
        rest = [(a, b) for a, b in zip(old, new) if not isinstance(a, float)]
        check(all(a == -b and a != 0 for a, b in numbers), "sign_flip: every number is multiplied by -1", place)
        check(all(a == b for a, b in rest), "sign_flip: the other cells are the same", place)
        check(len({a for a, _ in numbers}) >= 20, "at least 20 different old values", place)
    else:
        check(old == new, "comma_clear: the numbers are the same", place)


# ---------- everything together ----------


def check_label_shape(label, place):
    fields = ["pair", "column", "case", "separable", "planted"]
    if label["case"] in COMMA_CASES:
        fields.append("decimal_comma")
    check(sorted(label) == sorted(fields), "a label has the right fields", place)
    check(len(label["planted"]) <= 1, "at most one planted rule", place)
    if label["case"] != "lookalike":
        check(label["separable"] is None, "separable only in lookalike", place)


def check_column(column, label, columns, labels, place):
    case = label["case"]
    rule = label["planted"][0]["rule"] if label["planted"] else None
    if column.type in ("date", "timestamp"):
        for file in (column.old_file, column.new_file):
            check(covers_a_year(file), "dates and timestamps cover at least a year", place)
    if case == "unchanged":
        check(not column.changed and rule is None, "an unchanged column is the same in both files", place)
    elif case in COMMA_CASES:
        check_commas(column, label, place)
    elif rule == "value_replaced":
        check_value_replaced(column, label, place)
    elif rule == "copied_column":
        check_copied_column(column, label, columns, labels, place)
    elif case == "near_miss":
        check_near_miss(column, place)
    elif case == "chance_copy":
        check_chance_copy(column, columns, labels, place)
    elif case == "noise":
        check_noise(column, place)


def check_whole_set(pair_count):
    """Counts that belong to the set and not to one column."""
    check(0.45 <= seen["csv pairs"] / pair_count <= 0.55, "about half of the pairs are CSV")
    check(0.45 <= seen["value_replaced: B is new"] / 250 <= 0.55, "B is new in about half of the columns")
    check(seen["copied_column: C was missing"] == 125, "C was missing before in half of the instances")
    for kind in ("text", "int", "date"):
        check(seen[f"value_replaced in {kind}"] >= 40, f"value_replaced is also in {kind} columns")
    for kind in ("text", "int", "decimal", "date"):
        check(seen[f"copied_column in {kind}"] >= 40, f"copied_column is also in {kind} columns")
    for kind in ("upper", "lower", "accents", "edges"):
        check(seen[f"lookalike {kind}"] >= 1, f"value_replaced lookalike has {kind}")
    for answer in (True, False):
        check(seen[f"copied_column lookalike, separable {answer}"] == 10, f"10 lookalikes with separable {answer}")
    check(seen["chance_copy with one common value"] >= 30, "chance_copy: 30 columns with more than 80%")
    for group in ("numbers", "timestamps", "text", "codes"):
        check(seen[f"noise {group}"] == 500, f"500 noise columns of {group}")
    check(seen["noise: two codes"] >= 100, "noise: at least 100 columns with two codes")
    check(seen["noise: one value in 50 to 95%, more than two codes"] >= 100, "noise: 100 with one common value")
    check(seen["noise: every row changes"] >= 200, "noise: every row changes in at least 200")
    check(seen["noise: less than 10% of the rows change"] >= 50, "noise: some columns change little")
    check(seen["noise: more than 80% of the rows change"] >= 250, "noise: some columns change a lot")
    check(seen["comma_clear yes/yes"] == 100, "comma_clear: commas in both files in 100 columns")
    check(seen["comma_clear yes/no"] + seen["comma_clear no/yes"] == 100, "comma_clear: one file in 100 columns")
    check(min(seen["comma_clear yes/no"], seen["comma_clear no/yes"]) >= 1, "comma_clear: the old and the new file")
    for decimals in (1, 2, 3, 4, "mixed"):
        check(seen[f"comma_clear file with {decimals} decimals"] >= 1, f"comma_clear: {decimals} decimals occur")
    for what in ("integers", "missing cells", "N/A"):
        check(seen[f"comma_clear with {what}"] >= 1, f"comma_clear: some columns with {what}")
    for sort in ("lists", "units", "points and commas", "dates"):
        check(seen[f"comma_no {sort}"] >= 1, f"comma_no: {sort} occur")


def main():
    if len(sys.argv) != 2:
        sys.exit("Usage: python bench/hidden_v2/check.py DIR")
    root = Path(sys.argv[1])
    label_list = json.loads((root / "labels.json").read_text(encoding="utf-8"))
    labels = defaultdict(dict)
    counts = Counter()
    for label in label_list:
        place = f"{label['pair']}/{label['column']}"
        check(label["column"] not in labels[label["pair"]], "one label per column", place)
        labels[label["pair"]][label["column"]] = label
        check_label_shape(label, place)
        rule = label["planted"][0]["rule"] if label["planted"] else None
        counts[rule, label["case"]] += 1
    counts.pop((None, "unchanged"), None)
    for key in CASE_COUNTS.keys() | counts.keys():
        check(counts[key] == CASE_COUNTS.get(key, 0), "the number of instances of a case",
              f"{key}: {counts[key]} instead of {CASE_COUNTS.get(key, 0)}")

    folders = sorted(path for path in root.iterdir() if path.name != "labels.json")
    check([path.name for path in folders] == sorted(labels), "every pair has labels, and there is nothing else")
    for folder in folders:
        raw, file_format = read_pair(folder)
        if file_format == "?":
            continue
        seen[f"{file_format} pairs"] += 1
        cells = raw[0]
        pair_labels = labels[folder.name]
        if not check(set(cells) == set(pair_labels), "every value column has a label", folder.name):
            continue
        columns = {name: make_column(name, raw, pair_labels[name]) for name in cells}
        for name, column in columns.items():
            label, place = pair_labels[name], f"{folder.name}/{name}"
            if file_format == "csv":
                expected = label.get("decimal_comma", {"old": "no", "new": "no"})
                answers = {"old": decimal_comma_answer(cells[name][0]), "new": decimal_comma_answer(cells[name][1])}
                check(answers == expected, "the decimal comma answers follow from the cells", place)
            else:
                check(label["case"] not in COMMA_CASES, "decimal commas only in CSV files", place)
            check_column(column, label, columns, pair_labels, place)
    check_whole_set(len(folders))

    print(f"{len(folders)} pairs, {len(label_list)} columns")
    for (rule, case), count in sorted(counts.items(), key=str):
        print(f"  {rule or 'nothing planted'}, {case}: {count}")
    print("Found in the data:")
    for name, count in sorted(seen.items()):
        print(f"  {name}: {count}")
    for text, places in failures.items():
        print(f"WRONG: {text} ({len(places)} times), for example {', '.join(places[:3]) or 'the whole set'}")
    print("FAIL" if failures else "PASS")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
