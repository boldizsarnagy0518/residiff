"""Checks a residiff report on the second real table with code that shares nothing with residiff.

    python check_stations.py DIR --residiff PATH

DIR holds two versions of stations.csv from https://github.com/trainline-eu/stations (licence: ODbL 1.0).
They are not part of this repository. COMMIT is one of the two below:

    https://raw.githubusercontent.com/trainline-eu/stations/COMMIT/stations.csv
    old  936d193e30f0a249b5c42a40634855eb75b7a2a9  2026-09-16  saved as stations_old.csv
    new  d379d23644779bb3f6a839f4827ef1205c43bfac  2026-12-16  saved as stations_new.csv

It prints the counts, the changes per column, all explanations and partial patterns, and up to 50 random
explained rows for reading. Whether an explanation is misleading is decided by a person.
"""

import argparse
import csv
import json
import random
import subprocess
import sys
from collections import Counter
from pathlib import Path


def load(path: Path) -> dict[str, dict]:
    with open(path, encoding="utf-8", newline="") as file:
        return {row["id"]: row for row in csv.DictReader(file, delimiter=";")}


def same(a: str, b: str) -> bool:
    if a == b:
        return True
    try:
        return float(a) == float(b)
    except ValueError:
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--residiff", type=Path, required=True)
    arguments = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    paths = [arguments.folder / "stations_old.csv", arguments.folder / "stations_new.csv"]
    old, new = load(paths[0]), load(paths[1])
    # Enough examples for a list of all unexplained rows. All other changed rows are explained.
    command = [arguments.residiff.resolve(), *paths, "--key", "id", "--json", "--examples", "100000"]
    result = subprocess.run(command, capture_output=True, encoding="utf-8")
    if result.returncode not in (0, 1):
        sys.exit(result.stderr)
    report = json.loads(result.stdout)

    changed = {}
    for key in old.keys() & new.keys():
        columns = [c for c in old[key] if not same(old[key][c], new[key][c])]
        if columns:
            changed[key] = columns
    rows = report["rows"]
    print("## Counts: raw files, then residiff")
    print(f"rows {len(old)} and {len(new)}, {rows['old']} and {rows['new']}")
    print(f"changed {len(changed)}, {rows['changed']}")
    print(f"added {len(new.keys() - old.keys())}, {rows['added']}")
    print(f"removed {len(old.keys() - new.keys())}, {rows['removed']}")
    per_column = Counter(c for columns in changed.values() for c in columns)
    wrong = [c["name"] for c in report["columns"] if c["changed"] != per_column[c["name"]]]
    print(f"changed cells {sum(per_column.values())} in {len(per_column)} columns, columns with another count: {wrong}")

    ambiguous = {c["name"] for c in report["columns"] for e in c["explanations"] if len(e["readings"]) > 1}
    unexplained = {row["key"][0] for row in report["unexplained_examples"]}
    explained = sorted(changed.keys() - unexplained, key=int)
    unclear = [k for k in explained if ambiguous & set(changed[k])]
    print("\n## Result")
    print(f"explained {len(explained) - len(unclear)}, ambiguous {len(unclear)}, unexplained {rows['unexplained']}")

    print("\n## Changes per column")
    for column in report["columns"]:
        name = column["name"]
        pairs = [(old[k][name], new[k][name]) for k in changed if name in changed[k]]
        filled = sum(a == "" for a, _ in pairs)
        emptied = sum(b == "" for _, b in pairs)
        print(f"{name}: {len(pairs)} changes, {filled} filled in, {emptied} removed")
        for kind, field in (("explanation", "explanations"), ("partial pattern", "partial_patterns")):
            for found in column[field]:
                readings = " OR ".join(r["description"] for r in found["readings"])
                fits = found.get("explained", found.get("fits"))
                print(f"  {kind}: {readings}; fits {fits}, {found['not_changed']} rows it applies to did not change")

    print("\n## Patterns that residiff did not report, found by reading the raw values")
    zones = Counter((old[k]["time_zone"], new[k]["time_zone"]) for k in changed if "time_zone" in changed[k])
    print(f"time_zone: {dict(zones)}")
    print(f"rows in which only time_zone changed: {sum(columns == ['time_zone'] for columns in changed.values())}")
    old_name = [sum(r["time_zone"] == "Europe/Kiev" for r in rows.values()) for rows in (old, new)]
    print(f"stations with Europe/Kiev: {old_name[0]} before, {old_name[1]} after")
    for name in ("distribusion", "trenitalia", "ntv", "smt"):
        filled = [k for k in changed if not old[k][f"{name}_id"] and new[k][f"{name}_id"]]
        enabled = [k for k in changed if (old[k][f"{name}_is_enabled"], new[k][f"{name}_is_enabled"]) == ("f", "t")]
        print(f"{name}: id filled in {len(filled)}, switched on {len(enabled)}, both {len(set(filled) & set(enabled))}")

    print("\n## Up to 50 random explained rows: id | name | changes")
    for key in sorted(random.Random(20261224).sample(explained, min(50, len(explained))), key=int):
        changes = "; ".join(f"{c}: {old[key][c]!r} -> {new[key][c]!r}" for c in changed[key])
        print(f"{key} | {new[key]['name']} | {changes}")


if __name__ == "__main__":
    main()
