"""Hidden test data for residiff, written from bench/SPEC.md alone.

    python generate.py --group {1,2} --seed N --out DIR

plan.py lists what to plant, columns.py builds the columns, and this file puts them
into table pairs and writes the files. The same seed gives the same data.
"""

import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from columns import Rows, build_unit, unchanged_column
from files import write_csv, write_parquet
from plan import plan
from values import column_name

ROWS = 2000
MOST_COLUMNS = 20
WORKERS = min(4, os.cpu_count() or 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--group", type=int, choices=[1, 2], required=True)
    parser.add_argument("--seed", type=read_seed, required=True, help="decimal, or hexadecimal with 0x in front")
    parser.add_argument("--out", type=Path, required=True, help="a new or empty folder")
    args = parser.parse_args()
    if args.out.exists() and any(args.out.iterdir()):
        parser.error(f"{args.out} is not empty")

    rng = np.random.default_rng([args.seed, args.group])
    tables = split_into_tables(rng, plan(args.group, rng))
    is_csv = rng.permutation(np.arange(len(tables)) % 2 == 0)
    # Every pair has its own random generator, so the order of the work does not matter.
    jobs = [
        ([args.seed, args.group, number], args.out, f"p{number:03d}", units, bool(is_csv[number - 1]))
        for number, units in enumerate(tables, start=1)
    ]
    with ProcessPoolExecutor(WORKERS) as pool:
        labels = [label for pair_labels in pool.map(write_pair, *zip(*jobs)) for label in pair_labels]

    lines = ",\n".join(json.dumps(label, ensure_ascii=False) for label in labels)
    (args.out / "labels.json").write_text(f"[\n{lines}\n]\n", encoding="utf-8", newline="\n")
    print(f"{len(tables)} pairs, {len(labels)} columns in {args.out}")


def read_seed(text):
    return int(text, 16) if text.lower().startswith("0x") else int(text)


def split_into_tables(rng, units):
    """Shuffles the units and fills tables of 10 to 18 planted or noise columns."""
    tables, room = [], 0
    for i in rng.permutation(len(units)):
        width = units[i].width
        if room < width:
            tables.append([])
            room = int(rng.integers(10, 19))
        tables[-1].append(units[i])
        room -= width
    return tables


def write_pair(seed, out, pair, units, is_csv):
    rng = np.random.default_rng(seed)
    # The same number of rows is only in the old file and only in the new file.
    # 20 to 29 on each side is 1 to 3% of a table and also of all rows together.
    one_sided = int(rng.integers(20, 30))
    rows = Rows(common=ROWS - one_sided, total=ROWS + one_sided)

    columns = [(unit, column) for unit in units for column in build_unit(rng, unit, rows, is_csv)]
    extra = min(int(rng.integers(1, 5)), MOST_COLUMNS - len(columns))
    columns += [(None, unchanged_column(rng, rows)) for _ in range(extra)]
    columns = [columns[i] for i in rng.permutation(len(columns))]

    style = rng.choice(["snake", "camel", "upper", "title", "numbered"], p=[0.45, 0.2, 0.1, 0.1, 0.15])
    names = {}  # id of the column object -> name
    for _, column in columns:
        names[id(column)] = column_name(rng, column.kind, names.values(), style)

    common, one = np.arange(rows.common), rows.total - rows.common
    old_rows = rng.permutation(np.concatenate([common, rows.common + np.arange(one // 2)]))
    new_rows = rng.permutation(np.concatenate([common, rows.common + one // 2 + np.arange(one // 2)]))
    ids = unique_ids(rng, rows.total)

    folder = out / pair
    folder.mkdir(parents=True)
    old = {"id": (ids, np.zeros(rows.total, bool))}
    new = dict(old)
    for _, column in columns:
        old[names[id(column)]] = (column.old, column.old_missing)
        new[names[id(column)]] = (column.new, column.new_missing)
    write = write_csv if is_csv else write_parquet
    write(folder / "old", old, old_rows)
    write(folder / "new", new, new_rows)
    return [label_entry(pair, unit, column, names) for unit, column in columns]


def unique_ids(rng, n):
    start = int(10 ** rng.uniform(0, 7))
    gaps = rng.integers(1, rng.choice([2, 4, 30]), n)
    return rng.permutation(start + np.cumsum(gaps)).astype(np.int64)


def label_entry(pair, unit, column, names):
    planted = []
    for cause in column.causes:
        params = dict(cause.params)
        if cause.rule == "swapped_columns":
            params["with"] = names[id(column.partner)]
        planted.append({"rule": cause.rule, "params": params})
    return {
        "pair": pair,
        "column": names[id(column)],
        "case": unit.case if unit else "unchanged",
        "separable": unit.separable if unit else None,
        "planted": planted,
    }


if __name__ == "__main__":
    main()
