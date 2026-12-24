"""Checks a residiff report on a real table with code that shares nothing with residiff.

    python check_table.py OLD NEW --key COLUMN --residiff PATH

Used for the two new tables of version 0.2.0. bench/SPEC.md names the sources and versions, RESULTS.md the exact
files. The tables are not part of this repository.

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


def load(path: Path, key: str) -> dict[str, dict]:
    with open(path, encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file, delimiter="\t" if path.suffix == ".tsv" else ","))
    by_key = {row[key]: row for row in rows}
    if len(by_key) != len(rows):
        sys.exit(f"{path}: the key {key} is not unique")
    return by_key


def same(a: str, b: str, column_type: str) -> bool:
    if a == b or column_type == "text":
        return a == b
    try:
        return float(a) == float(b)
    except ValueError:
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("--key", required=True)
    parser.add_argument("--residiff", type=Path, required=True)
    arguments = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    csv.field_size_limit(10**8)
    old, new = load(arguments.old, arguments.key), load(arguments.new, arguments.key)
    # Enough examples for a list of all unexplained rows. All other changed rows are explained.
    command = [
        arguments.residiff.resolve(), arguments.old, arguments.new,
        "--key", arguments.key, "--json", "--examples", "1000000",
    ]
    result = subprocess.run(command, capture_output=True, encoding="utf-8")
    if result.returncode not in (0, 1):
        sys.exit(result.stderr)
    report = json.loads(result.stdout)
    types = {c["name"]: c["type"] for c in report["columns"]}

    changed = {}
    names = [c for c in next(iter(old.values())) if c in next(iter(new.values()))]
    for key in old.keys() & new.keys():
        # A column that residiff does not mention has no change there, so it is compared as text here.
        columns = [c for c in names if not same(old[key][c], new[key][c], types.get(c, "text"))]
        if columns:
            changed[key] = columns
    rows = report["rows"]
    print("## Counts: raw files, then residiff")
    print(f"rows {len(old)} and {len(new)}, {rows['old']} and {rows['new']}")
    print(f"changed {len(changed)}, {rows['changed']}")
    print(f"added {len(new.keys() - old.keys())}, {rows['added']}")
    print(f"removed {len(old.keys() - new.keys())}, {rows['removed']}")
    per_column = Counter(c for columns in changed.values() for c in columns)
    counts = {c["name"]: c["changed"] for c in report["columns"]}
    wrong = {c: (per_column[c], counts.get(c, 0)) for c in names if per_column[c] != counts.get(c, 0)}
    print(f"changed cells {sum(per_column.values())} in {len(per_column)} columns, columns with another count: {wrong}")
    schema = {name: found for name, found in report["schema"].items() if found}
    print(f"differences between the columns: {json.dumps(schema)}")

    ambiguous = {c["name"] for c in report["columns"] for e in c["explanations"] if len(e["readings"]) > 1}
    unexplained = {row["key"][0] for row in report["unexplained_examples"]}
    explained = sorted(changed.keys() - unexplained)
    unclear = [k for k in explained if ambiguous & set(changed[k])]
    print("\n## Result")
    print(f"explained {len(explained) - len(unclear)}, ambiguous {len(unclear)}, unexplained {rows['unexplained']}")

    print("\n## Changes per column")
    for column in report["columns"]:
        name = column["name"]
        pairs = [(old[k][name], new[k][name]) for k in changed if name in changed[k]]
        filled = sum(a == "" for a, _ in pairs)
        emptied = sum(b == "" for _, b in pairs)
        print(
            f"{name}: {len(pairs)} changes, {filled} filled in, {emptied} removed; "
            f"explained {column['changed'] - column['unexplained']}"
        )
        for kind, field in (("explanation", "explanations"), ("partial pattern", "partial_patterns")):
            for found in column[field]:
                readings = " OR ".join(f"{r['rule']}: {r['description']}" for r in found["readings"])
                fits = found.get("explained", found.get("fits"))
                print(f"  {kind}: {readings}; fits {fits}, {found['not_changed']} rows it applies to did not change")

    print("\n## Up to 50 random explained rows: key | changes")
    for key in sorted(random.Random(20261224).sample(explained, min(50, len(explained)))):
        changes = "; ".join(f"{c}: {old[key][c]!r} -> {new[key][c]!r}" for c in changed[key])
        print(f"{key} | {changes}")


if __name__ == "__main__":
    main()
