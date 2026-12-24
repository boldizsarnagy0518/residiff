"""Writes the material of the two readers for one or more cases (see PROTOCOL.txt).

    python bench/causes/readers.py 01 02 03

Reader 1 gets the report of residiff, reader 2 a random sample of 50 changed rows. The files
have neutral names: nothing in them says which project or commit a case belongs to.
"""

import random
import subprocess
import sys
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
    "07": ["result_id", "lift"],
    "08": ["Country", "Year"],
    "09": ["Country", "Year"],
    "10": ["gppd_idnr"],
    "11": ["Country", "Year"],
    "12": ["game_id"],
    "R1": ["game_id"],
}
# Old and new were equal in case 7. The first reserve takes its place, under its number.
REPLACED = {"07": "R1"}


def as_text(path):
    """Every column as text, NULL stays NULL. CSV files are read without guessing types."""
    if path.suffix == ".parquet":
        table = f"read_parquet('{path.as_posix()}')"
    else:
        table = f"read_csv('{path.as_posix()}', all_varchar=true, header=true)"
    return f"(select columns(*)::varchar from {table})"


def show(value):
    return "(empty)" if value is None else str(value)


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def sample(old, new, key):
    db = duckdb.connect()
    db.execute("set preserve_insertion_order = true")
    for name, path in (("o", old), ("n", new)):
        db.execute(f"create table {name} as select row_number() over () as rowid_, * from {as_text(path)}")
    old_columns, new_columns = (
        [c for c in db.sql(f"select * from {t}").columns if c != "rowid_"] for t in ("o", "n")
    )
    shared = [c for c in old_columns if c in new_columns]
    same_key = " and ".join(f"o.{quote(k)} is not distinct from n.{quote(k)}" for k in key)
    differs = " or ".join(f"o.{quote(c)} is distinct from n.{quote(c)}" for c in shared)
    text = "coalesce({}, '(empty)')"

    def rows(query):
        return db.execute(query).fetchall()

    # Like a join in SQL: if a key is repeated, every pair with the same key counts.
    order = ", ".join(text.format(f"o.{quote(k)}") for k in key)
    db.execute(f"""create table changed as select o.rowid_ as a, n.rowid_ as b,
        row_number() over (order by {order}, o.rowid_, n.rowid_) - 1 as i
        from o join n on {same_key} where {differs}""")
    changed = rows("select count(*) from changed")[0][0]
    only = {}
    for word, t, other, columns in (("REMOVED", "o", "n", old_columns), ("ADDED", "n", "o", new_columns)):
        by = ", ".join(text.format(f"{t}.{quote(c)}") for c in columns)
        only[word] = [
            r[0]
            for r in rows(f"select {t}.rowid_ from {t} where not exists (select 1 from {other} where {same_key}) order by {by}")
        ]

    pick = random.Random(SEED)
    numbers = pick.sample(range(changed), min(SAMPLE, changed))
    rest = [("REMOVED", "o", r) for r in only["REMOVED"]] + [("ADDED", "n", r) for r in only["ADDED"]]
    rest = pick.sample(rest, min(SAMPLE - len(numbers), len(rest)))

    def fetch(t, columns, rowid):
        return dict(zip(columns, rows(f"select * exclude (rowid_) from {t} where rowid_ = {rowid}")[0]))

    out = [f"Key: {', '.join(key)}", f"Columns of the old table: {', '.join(old_columns)}"]
    if new_columns != old_columns:
        out.append(f"Columns of the new table: {', '.join(new_columns)}")
    out.append(f"{len(numbers)} changed rows" + (f", {len(rest)} added or removed rows" if rest else ""))
    for n, i in enumerate(numbers, 1):
        a, b = rows(f"select a, b from changed where i = {i}")[0]
        a, b = fetch("o", old_columns, a), fetch("n", new_columns, b)
        out.append(f"\nRow {n}: " + ", ".join(f"{k}={show(a[k])}" for k in key))
        out += [f"  {c}: {show(a[c])} -> {show(b[c])}" for c in shared if a[c] != b[c]]
        out += [f"  {c}: (no such column) -> {show(b[c])}" for c in new_columns if c not in a]
        out += [f"  {c}: {show(a[c])} -> (no such column)" for c in old_columns if c not in b]
        same = [f"{c}={show(a[c])}" for c in shared if a[c] == b[c] and c not in key]
        out.append("  unchanged: " + ("; ".join(same) or "nothing"))
    for word, t, r in rest:
        row = fetch(t, old_columns if t == "o" else new_columns, r)
        out.append(f"\n{word} row: " + "; ".join(f"{c}={show(v)}" for c, v in row.items()))
    print(f"  changed {changed}, removed {len(only['REMOVED'])}, added {len(only['ADDED'])}")
    return "\n".join(out) + "\n"


def equal(one, other):
    """The same rows, whatever their order."""
    a, b = as_text(one), as_text(other)
    query = "select count(*) from ({} except all {})"
    return not any(duckdb.sql(query.format(x, y)).fetchall()[0][0] for x, y in ((a, b), (b, a)))


for number in sys.argv[1:]:
    case = REPLACED.get(number, number)
    old, new, again = (next((CASES / case / v).glob("result.*")) for v in ("old", "new", "again"))
    # Every difference has to come from the code: the same code must give the same table twice.
    same = equal(old, again)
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
    (CASES / "readers" / "report" / f"case{number}.txt").write_text(run.stdout or run.stderr, encoding="utf-8")
    text = sample(old, new, KEYS[case])
    (CASES / "readers" / "rows" / f"case{number}.txt").write_text(text, encoding="utf-8")
