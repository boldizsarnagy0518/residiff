"""Writes the material of the two readers for one or more cases (see PROTOCOL.txt).

    python bench/causes/readers.py 01 02 03

Reader 1 gets the report of residiff, reader 2 a random sample of 50 changed rows. The files
have neutral names: nothing in them says which project or commit a case belongs to.
"""

import random
import subprocess
import sys
from collections import Counter
from pathlib import Path

import duckdb

ROOT = Path(__file__).parent.parent / "data"
CASES = ROOT / "causes"
RESIDIFF = ROOT.parent.parent / "target" / "release" / "residiff.exe"
SEED, SAMPLE = 2026, 50

KEYS = {
    "01": ["game_id"],
    "02": ["game_id"],
    "03": ["person_id", "condition_start_date", "condition_source_value"],
    "04": ["player_id", "date"],
    "05": ["payer_plan_period_id"],
    "06": ["projectID"],
}


def table(path):
    """Every column as text, NULL stays NULL. CSV files are read without guessing types."""
    if path.suffix == ".parquet":
        source = f"read_parquet('{path.as_posix()}')"
    else:
        source = f"read_csv('{path.as_posix()}', all_varchar=true, header=true)"
    rows = duckdb.sql(f"select columns(*)::varchar from {source}")
    return rows.columns, rows.fetchall()


def show(value):
    return "(empty)" if value is None else str(value)


def sample(old, new, key):
    (old_columns, old_rows), (new_columns, new_rows) = table(old), table(new)
    old_key = [old_columns.index(k) for k in key]
    new_key = [new_columns.index(k) for k in key]
    by_key = {}
    for row in new_rows:
        by_key.setdefault(tuple(row[i] for i in new_key), []).append(row)
    shared = [c for c in old_columns if c in new_columns]
    changed, removed, seen = [], [], set()
    for row in old_rows:
        k = tuple(row[i] for i in old_key)
        seen.add(k)
        if k not in by_key:
            removed.append(row)
        for other in by_key.get(k, []):  # like a join in SQL: every pair with the same key
            a, b = dict(zip(old_columns, row)), dict(zip(new_columns, other))
            if any(a[c] != b[c] for c in shared):
                changed.append((k, a, b))
    added = [r for r in new_rows if tuple(r[i] for i in new_key) not in seen]

    pick = random.Random(SEED)
    for rows in (changed, removed, added):
        rows.sort(key=lambda r: [show(x) for x in (r[0] if isinstance(r[0], tuple) else r)])
    chosen = pick.sample(changed, min(SAMPLE, len(changed)))
    rest = [("REMOVED", old_columns, r) for r in removed] + [("ADDED", new_columns, r) for r in added]
    rest = pick.sample(rest, min(SAMPLE - len(chosen), len(rest)))

    out = [f"Key: {', '.join(key)}", f"Columns of the old table: {', '.join(old_columns)}"]
    if new_columns != old_columns:
        out.append(f"Columns of the new table: {', '.join(new_columns)}")
    out.append(f"{len(chosen)} changed rows" + (f", {len(rest)} added or removed rows" if rest else ""))
    for n, (k, a, b) in enumerate(chosen, 1):
        out.append(f"\nRow {n}: " + ", ".join(f"{c}={show(v)}" for c, v in zip(key, k)))
        out += [f"  {c}: {show(a[c])} -> {show(b[c])}" for c in shared if a[c] != b[c]]
        out += [f"  {c}: (no such column) -> {show(b[c])}" for c in new_columns if c not in a]
        out += [f"  {c}: {show(a[c])} -> (no such column)" for c in old_columns if c not in b]
        same = [f"{c}={show(a[c])}" for c in shared if a[c] == b[c] and c not in key]
        out.append("  unchanged: " + ("; ".join(same) or "nothing"))
    for word, columns, row in rest:
        out.append(f"\n{word} row: " + "; ".join(f"{c}={show(v)}" for c, v in zip(columns, row)))
    print(f"  changed {len(changed)}, removed {len(removed)}, added {len(added)}")
    return "\n".join(out) + "\n"


for case in sys.argv[1:]:
    old, new, again = (next((CASES / case / v).glob("result.*")) for v in ("old", "new", "again"))
    # Every difference has to come from the code: the same code must give the same table twice.
    same = Counter(table(old)[1]) == Counter(table(again)[1])
    print(case, "same table when the old version runs again:", same)
    # Same names for every case, so that the report does not say more than the tables do.
    box = CASES / case / "compare"
    box.mkdir(exist_ok=True)
    names = [f"old{old.suffix}", f"new{new.suffix}"]
    for source, name in zip((old, new), names):
        (box / name).write_bytes(source.read_bytes())
    for arm in ("report", "rows"):
        (CASES / "readers" / arm).mkdir(parents=True, exist_ok=True)
    run = subprocess.run(
        [str(RESIDIFF), *names, "--key", ",".join(KEYS[case])], cwd=box, capture_output=True, encoding="utf-8"
    )
    print(f"  residiff exit code {run.returncode} {run.stderr.strip()[:300]}")
    (CASES / "readers" / "report" / f"case{case}.txt").write_text(run.stdout or run.stderr, encoding="utf-8")
    text = sample(old, new, KEYS[case])
    (CASES / "readers" / "rows" / f"case{case}.txt").write_text(text, encoding="utf-8")
