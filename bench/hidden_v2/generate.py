"""Makes the table pairs for the hidden accuracy test of version 0.2.0.

    python bench/hidden_v2/generate.py --seed N --out DIR

Written from bench/SPEC.md alone, without knowing the code of the rules. What happens in
each case is in cases.py and comma.py, the values come from base_data.py.
"""

import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from cases import (
    make_chance_copy,
    make_copied_column,
    make_noise,
    make_unchanged,
    make_value_replaced,
    whole_between,
)
from comma import make_comma_clear, make_comma_no, make_comma_unclear

PAIRS = 240  # half of them CSV, half Parquet
ROWS = 2000  # rows of each file
MOST_COLUMNS = 20

ARROW_TYPES = {
    "text": pa.string(),
    "int": pa.int64(),
    "decimal": pa.float64(),
    "date": pa.date32(),
    "timestamp": pa.timestamp("us"),
}


# ---------- the plan: which columns are made ----------


def plan_value_replaced(plan):
    groups = ["codes", "words", "integers", "dates"]
    styles = ["upper", "lower", "accents", "edges"]
    counts = {"easy": 130, "few_rows": 30, "other_changes": 50, "missing_values": 20, "lookalike": 20}
    for case, count in counts.items():
        for i in range(count):
            options = {"case": case, "b_exists": i % 2 == 1}
            if case == "lookalike":
                options["style"] = styles[i // 2 % 4]
            else:
                options["group"] = groups[i // 2 % 4]
            plan.append((make_value_replaced, options, 1))

    # near_miss has the same mixture of cases, without lookalike.
    counts = {"easy": 56, "few_rows": 13, "other_changes": 22, "missing_values": 9}
    for case, count in counts.items():
        for i in range(count):
            options = {"case": case, "b_exists": i % 2 == 1, "group": groups[i // 2 % 4], "near_miss": True}
            plan.append((make_value_replaced, options, 1))


def plan_copied_column(plan):
    groups = ["text", "integers", "decimals", "dates"]
    counts = {"easy": 130, "few_rows": 30, "partial": 30, "other_changes": 40, "lookalike": 20}
    for case, count in counts.items():
        for i in range(count):
            options = {"case": case, "group": groups[i // 2 % 4], "was_missing": i % 2 == 0}
            if case == "lookalike":
                options["separable"] = i >= 10
            if case == "few_rows":
                options["rest_differs"] = i // 8 % 2 == 1
            plan.append((make_copied_column, options, 3 if case == "lookalike" else 2))


def plan_noise(plan):
    for i in range(100):
        plan.append((make_chance_copy, {"one_common_value": i < 35}, 2))
    for group in ["numbers", "timestamps", "text"]:
        for i in range(500):
            plan.append((make_noise, {"group": group, "every_row": i < 55}, 1))
    for i in range(500):
        style = "two" if i < 120 else "one_common" if i < 240 else "any"
        # With two codes, "every row changes" would be a rule: the codes are exchanged.
        every_row = style != "two" and i % 6 == 0
        plan.append((make_noise, {"group": "codes", "every_row": every_row, "code_style": style}, 1))


def plan_comma(plan):
    styles = [1, 2, 4, "mixed", 3]
    uses = ["both"] * 50 + ["both_negated"] * 50 + ["old"] * 50 + ["new"] * 50
    for i, use in enumerate(uses):
        plan.append((make_comma_clear, {"style": styles[i % 5], "use": use}, 1))
    for _ in range(75):
        plan.append((make_comma_unclear, {}, 1))
    for i in range(75):
        plan.append((make_comma_no, {"sort": ["lists", "units", "mixed", "dates"][i % 4]}, 1))


def share_out(rng):
    """Put the planned columns into the pairs at random. Returns the format and plan of each pair."""
    formats = ["csv"] * (PAIRS // 2) + ["parquet"] * (PAIRS - PAIRS // 2)
    formats = [formats[i] for i in rng.permutation(PAIRS)]
    plans = [[] for _ in range(PAIRS)]
    used = [0] * PAIRS

    def place(entries, allowed):
        for i in rng.permutation(len(entries)):
            width = entries[i][2]
            free = [pair for pair in allowed if used[pair] + width < MOST_COLUMNS]
            pair = free[int(rng.integers(len(free)))]
            plans[pair].append(entries[i])
            used[pair] += width

    comma, other = [], []
    plan_comma(comma)
    plan_value_replaced(other)
    plan_copied_column(other)
    plan_noise(other)
    place(comma, [pair for pair in range(PAIRS) if formats[pair] == "csv"])
    place(other, list(range(PAIRS)))

    # One to three columns without changes, as far as there is room.
    for pair in range(PAIRS):
        extra = min(whole_between(rng, 1, 3), MOST_COLUMNS - used[pair])
        plans[pair] += [(make_unchanged, {}, 1)] * extra
    return formats, plans


# ---------- one pair of tables ----------


def give_names(rng, columns):
    """Realistic names. A name that comes again gets a number."""
    taken = {"id"}
    for column in columns:
        base = column.kind.names[int(rng.integers(len(column.kind.names)))]
        name, number = base, 2
        while name in taken:
            name = f"{base}_{number}"
            number += 1
        taken.add(name)
        column.name = name


def make_label(pair, column):
    planted = column.planted
    if column.copied_from is not None:
        planted = [{"rule": "copied_column", "params": {"from": column.copied_from.name}}]
    label = {
        "pair": pair,
        "column": column.name,
        "case": column.case,
        "separable": column.separable,
        "planted": planted,
    }
    if column.decimal_comma is not None:
        label["decimal_comma"] = column.decimal_comma
    return label


def as_text(value, kind):
    """One cell of a CSV file. An empty field means missing."""
    if value is None:
        return ""
    if kind.type == "decimal" and kind.decimals is not None:
        return f"{value:.{kind.decimals}f}"
    # str() gives all digits of a float and ISO text for dates.
    return str(value)


def write_table(path, ids, columns, values):
    if path.suffix == ".csv":
        cells = [[as_text(value, column.kind) for value in data] for column, data in zip(columns, values)]
        with open(path, "w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file, lineterminator="\n")
            writer.writerow(["id"] + [column.name for column in columns])
            writer.writerows(zip(ids.tolist(), *cells))
    else:
        arrays = [pa.array(ids, pa.int64())]
        arrays += [pa.array(data.tolist(), ARROW_TYPES[column.kind.type]) for column, data in zip(columns, values)]
        table = pa.Table.from_arrays(arrays, names=["id"] + [column.name for column in columns])
        pq.write_table(table, path)


def make_pair(rng, pair, file_format, plan, out):
    """Make, shuffle and write both files of a pair. Returns the labels of its columns."""
    # 20 to 30 rows of each file have a key that the other file does not have.
    single = whole_between(rng, 20, 30)
    common = ROWS - single
    columns, old_values, new_values = [], [], []
    for function, options, _ in plan:
        group = function(rng, common, **options)
        # The single rows look like the others: they take the values of random rows.
        old_rows = rng.integers(0, common, single)
        new_rows = rng.integers(0, common, single)
        for column in group:
            columns.append(column)
            old_values.append(np.concatenate([column.old, column.old[old_rows]]))
            new_values.append(np.concatenate([column.new, column.new[new_rows]]))

    order = rng.permutation(len(columns))
    columns = [columns[i] for i in order]
    old_values = [old_values[i] for i in order]
    new_values = [new_values[i] for i in order]
    give_names(rng, columns)

    first_id = 10 ** whole_between(rng, 0, 6)
    ids = first_id + rng.permutation(ROWS * 3)[: ROWS + single]
    old_ids = ids[:ROWS]
    new_ids = np.concatenate([ids[:common], ids[ROWS:]])

    folder = out / pair
    folder.mkdir()
    for side, side_ids, values in [("old", old_ids, old_values), ("new", new_ids, new_values)]:
        shuffled = rng.permutation(ROWS)
        write_table(folder / f"{side}.{file_format}", side_ids[shuffled], columns,
                    [data[shuffled] for data in values])
    return [make_label(pair, column) for column in columns]


def read_seed(text):
    try:
        return int(text, 16) if text.lower().startswith("0x") else int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text} is not a number (hex needs 0x)") from None


def main():
    parser = argparse.ArgumentParser(description="Make the hidden test data for version 0.2.0.")
    parser.add_argument("--seed", type=read_seed, required=True, help="decimal, or hex with 0x")
    parser.add_argument("--out", type=Path, required=True, help="a new or empty folder")
    args = parser.parse_args()
    if args.seed < 0:
        sys.exit("The seed must not be negative.")
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        sys.exit(f"{args.out} exists and is not an empty folder.")
    args.out.mkdir(parents=True, exist_ok=True)

    rng = np.random.default_rng(args.seed)
    formats, plans = share_out(rng)
    labels = []
    for i in range(PAIRS):
        labels += make_pair(rng, f"p{i + 1:03d}", formats[i], plans[i], args.out)
    with open(args.out / "labels.json", "w", encoding="utf-8", newline="\n") as file:
        json.dump(labels, file, ensure_ascii=False, indent=1)
        file.write("\n")
    print(f"{PAIRS} pairs with {len(labels)} columns written to {args.out}")


if __name__ == "__main__":
    main()
