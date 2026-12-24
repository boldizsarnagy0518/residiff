"""Development data for tuning the rules, following bench/SPEC.md.

    python generate.py --group 1 --seed 1 --out DIR

Written by the author of the rules, so good scores here prove little. The hidden sets in
bench/hidden and bench/hidden_v2 come from separate sessions. Group 3 is version 0.2.0.
"""

import argparse
import json
import random
from pathlib import Path

import group1
from common import ROWS_PER_TABLE, noise_column, write_pair

COLUMNS_PER_TABLE = 20


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", type=int, choices=(1, 2, 3), required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    arguments = parser.parse_args()
    rng = random.Random(f"{arguments.group}-{arguments.seed}")

    if arguments.group == 1:
        group = group1
    elif arguments.group == 2:
        import group2 as group
    else:
        import group3 as group

    # Each entry builds one block: a list of (label, old values, new values). Most blocks have one column.
    builders = group.builders(rng)
    for kind in ("number", "time", "text", "code"):
        builders += [lambda matched, kind=kind: [noise_column(rng, matched, kind)]] * (500 if arguments.group == 3 else 250)
    rng.shuffle(builders)

    labels = []
    table = []
    pair_number = 0
    matched = ROWS_PER_TABLE - rng.randint(20, 60)

    def flush(file_type: str | None = None) -> None:
        nonlocal table, pair_number, matched
        if not table:
            return
        pair_number += 1
        pair = f"p{pair_number:03}"
        file_type = file_type or ("csv" if pair_number % 2 else "parquet")
        for i, (label, _, _) in enumerate(table):
            labels.append({"pair": pair, "column": f"c{i:02}", **label})
            for planted in label["planted"]:
                # A block refers to its other column by position; now the name is known.
                for name in ("with", "from"):
                    if isinstance(planted["params"].get(name), int):
                        planted["params"][name] = f"c{i + planted['params'][name]:02}"
        write_pair(rng, arguments.out / pair, file_type, matched, [(o, n) for _, o, n in table])
        table = []
        matched = ROWS_PER_TABLE - rng.randint(20, 60)

    for build in builders:
        block = build(matched)
        if len(table) + len(block) > COLUMNS_PER_TABLE:
            flush()
            block = build(matched)
        table += block
    flush()
    if arguments.group == 3:
        for i, build in enumerate(group.comma_builders(rng), start=1):
            table += build(matched)
            if i % COLUMNS_PER_TABLE == 0:
                flush("csv")
        flush("csv")
    (arguments.out / "labels.json").write_text(json.dumps(labels, indent=0), encoding="utf-8")
    print(f"{pair_number} pairs, {len(labels)} columns")


if __name__ == "__main__":
    main()
