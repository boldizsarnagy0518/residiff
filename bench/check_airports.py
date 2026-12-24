"""Checks a residiff report on real data against the raw files, with code that shares nothing with residiff.

    python check_airports.py DIR --residiff PATH

DIR holds two versions of airports.csv and of regions.csv from https://github.com/davidmegginson/ourairports-data
(public domain). They are not part of this repository. COMMIT is one of the two below:

    https://raw.githubusercontent.com/davidmegginson/ourairports-data/COMMIT/airports.csv
    old  5ed85eed28722bea80ebdde9e255e09b1e7317a8  2026-09-19  saved as airports_old.csv, regions_old.csv
    new  d1f7235c9ac8b4356cc8626fd2d70604a241a25a  2026-12-19  saved as airports_new.csv, regions_new.csv

It prints the counts, everything that is known about each renamed code, and 50 random explained rows for
reading. Whether an explanation is misleading is decided by a person, not by this script.
"""

import argparse
import csv
import json
import random
import subprocess
import sys
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

COORDINATES = ("latitude_deg", "longitude_deg")


def load(path: Path, key: str) -> dict[str, dict]:
    with open(path, encoding="utf-8", newline="") as file:
        return {row[key]: row for row in csv.DictReader(file)}


def same(a: str, b: str) -> bool:
    if a == b:  # first, because "NAN" is an airport code and not a number
        return True
    try:
        return float(a) == float(b)
    except ValueError:
        return False


def is_rounded(old: str, new: str) -> bool:
    return Decimal(old).quantize(Decimal("0.000001"), ROUND_HALF_UP) == Decimal(new)


def follows_a_pattern(before: dict, after: dict, column: str, renamed: dict) -> bool:
    """Is this change one of the patterns below, a renamed region, or a code moved to the keywords?"""
    a, b = before[column], after[column]
    if column in COORDINATES:
        return is_rounded(a, b)
    if column == "iso_region":
        return renamed.get(a) == b
    if column == "icao_code":
        return a == "" and b == before["gps_code"]
    if column in ("gps_code", "local_code"):
        return b == "" and (after["type"] == "closed" or after["keywords"] == a)
    if column == "keywords":
        return a == "" and b in (before["gps_code"], before["local_code"])
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--residiff", type=Path, required=True)
    arguments = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    folder = arguments.folder
    old, new = load(folder / "airports_old.csv", "id"), load(folder / "airports_new.csv", "id")
    regions_old, regions_new = load(folder / "regions_old.csv", "code"), load(folder / "regions_new.csv", "code")
    command = [arguments.residiff.resolve(), folder / "airports_old.csv", folder / "airports_new.csv", "--key", "id", "--json"]
    report = json.loads(subprocess.run(command, capture_output=True, encoding="utf-8").stdout)

    changed = {}
    for key in old.keys() & new.keys():
        columns = [c for c in old[key] if not same(old[key][c], new[key][c])]
        if columns:
            changed[key] = columns
    print("## Counts: raw files, then residiff")
    print(f"changed {len(changed)}, {report['rows']['changed']}")
    print(f"added {len(new.keys() - old.keys())}, {report['rows']['added']}")
    print(f"removed {len(old.keys() - new.keys())}, {report['rows']['removed']}")
    per_column = Counter(c for columns in changed.values() for c in columns)
    wrong = [c["name"] for c in report["columns"] if c["changed"] != per_column[c["name"]]]
    print(f"changed cells {sum(per_column.values())} in {len(per_column)} columns, columns with another count: {wrong}")

    explanations = [(c["name"], e) for c in report["columns"] for e in c["explanations"]]
    print("\n## Explanations")
    for column, explanation in explanations:
        print(f"{column}: {explanation['explained']} cells, {len(explanation['readings'])} reading(s):",
              [r["rule"] for r in explanation["readings"]])

    # Everything below is about the one explanation in this data: renamed region codes.
    pairs = explanations[0][1]["readings"][0]["params"]["pairs"]
    cells = [k for k in changed if pairs.get(old[k]["iso_region"]) == new[k]["iso_region"]]
    rows = [k for k in cells if changed[k] == ["iso_region"]]
    print(f"\nrows explained completely {len(rows)}, unexplained {report['rows']['unexplained']}, "
          f"explained cells in rows with other changes {len(cells) - len(rows)}")

    print("\n## Was each code really renamed?")
    for before, after in pairs.items():
        print(f"{before} -> {after}: {sum(old[k]['iso_region'] == before for k in cells)} cells; airports with {before} "
              f"in the new file: {sum(r['iso_region'] == before for r in new.values())}; airports with {after} in the old "
              f"file: {sum(r['iso_region'] == after for r in old.values())}")
        for name, regions in (("old", regions_old), ("new", regions_new)):
            print(f"    regions.csv, {name}:", {c: regions[c]["name"] for c in (before, after) if c in regions})

    print("\n## 50 random rows that are explained completely")
    random.seed(20261224)
    for key in sorted(random.sample(sorted(rows), 50), key=int):
        a, b = old[key], new[key]
        print(f"{key} | {a['name']} | {a['municipality']} | {a['iso_region']} -> {b['iso_region']}")

    print("\n## Patterns that do not explain a row in the report")
    print("1. Coordinates rounded to 6 decimals")
    for column in COORDINATES:
        keys = [k for k in changed if column in changed[k]]
        rounded = sum(is_rounded(old[k][column], new[k][column]) for k in keys)
        print(f"{column}: {rounded} of {len(keys)} changes ({rounded / len(keys):.0%})")
    only_rounded = sum(
        all(c in COORDINATES and is_rounded(old[k][c], new[k][c]) for c in columns) for k, columns in changed.items()
    )
    print(f"rows in which nothing else changed: {only_rounded}")
    longer = [k for k in old.keys() & new.keys() if Decimal(old[k]["latitude_deg"]).as_tuple().exponent < -6]
    print(f"latitudes with more than 6 decimals in the old file: {len(longer)}, "
          f"unchanged in the new file: {sum(old[k]['latitude_deg'] == new[k]['latitude_deg'] for k in longer)}")
    print("2. icao_code filled in with a copy of gps_code")
    filled = [k for k in changed if not old[k]["icao_code"] and new[k]["icao_code"]]
    copied = [k for k in filled if new[k]["icao_code"] == old[k]["gps_code"]]
    print(f"missing icao_code filled in: {len(filled)}, equal to the old gps_code: {len(copied)}")
    print(f"rows in which nothing else changed: {sum(changed[k] == ['icao_code'] for k in copied)}")
    print("3. Codes removed when an airport was closed")
    emptied = [k for k in changed if old[k]["gps_code"] and not new[k]["gps_code"]]
    closed = [k for k in emptied if old[k]["type"] != "closed" and new[k]["type"] == "closed"]
    print(f"gps_code removed: {len(emptied)}, airport closed at the same time: {len(closed)}")

    print("\n## Partial patterns that residiff reports")
    for column in report["columns"]:
        for pattern in column["partial_patterns"]:
            readings = " OR ".join(r["description"] for r in pattern["readings"])
            print(f"{column['name']}: {readings}; fits {pattern['fits']} of {column['changed']} changes, "
                  f"{pattern['not_changed']} rows it applies to did not change")

    print("\n## How much is left without any known pattern?")
    rest = sum(not all(follows_a_pattern(old[k], new[k], c, pairs) for c in columns) for k, columns in changed.items())
    print(f"rows with at least one change that follows none of the patterns above: {rest} of {len(changed)}")


if __name__ == "__main__":
    main()
