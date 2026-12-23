"""Compares the counts of residiff with an independent DuckDB query on generated tables.

    python check_with_duckdb.py --residiff PATH [--rows N] [--seeds N]

DuckDB reads both files as text or as Parquet types and counts added, removed and changed rows and
repeated keys on its own. Any difference between the two programs ends the script with exit code 1.
"""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

import duckdb

COLUMNS = ["qty", "price", "created", "name"]


def make_tables(db: duckdb.DuckDBPyConnection, rows: int, seed: int) -> None:
    """Two tables with every kind of difference. Keys are two columns, and some repeat."""
    db.execute(f"select setseed({seed / 1000})")
    db.execute(f"""
        create or replace table old as
        select
            (i / 100)::int as shop,
            'A' || (i % 100) as code,
            case when random() < 0.05 then null else (random() * 50)::int end as qty,
            (random() * 100000)::int::decimal(12, 2) / 100 as price,
            timestamp '2025-01-01' + to_seconds((random() * 4e7)::int) as created,
            case when random() < 0.1 then null
                 else ['x', 'Árvíz', 'a "b", c', 'line' || chr(10) || 'two'][1 + (random() * 3)::int]
            end as name
        from range({rows}) t(i)
    """)
    db.execute("alter table old alter price type decimal(12, 2)")
    db.execute("""
        create or replace table new as
        select
            shop, code,
            case when random() < 0.02 then null when random() < 0.05 then qty + 1 else qty end as qty,
            case when random() < 0.05 then price + 0.01 else price end as price,
            case when random() < 0.05 then created + interval 1 hour else created end as created,
            case when random() < 0.05 then 'y' else name end as name
        from old where random() > 0.01
    """)
    # Added rows, and repeated keys: some identical on both sides, some with one more row in `new`.
    db.execute(f"""
        insert into new select -1 - i, 'B', i, 1.5, timestamp '2025-06-01', 'added'
        from range({rows // 200}) t(i)
    """)
    db.execute("create or replace temp table twice as select * from old where random() < 0.01")
    db.execute("insert into old select * from twice")
    db.execute("insert into new select * from twice where random() < 0.7")


def count_with_duckdb(db: duckdb.DuckDBPyConnection) -> dict:
    """The expected counts. Only plain joins and groups, no code shared with residiff."""
    changed = " or ".join(f"o.{c} is distinct from n.{c}" for c in COLUMNS)
    per_column = ", ".join(f"count(*) filter (o.{c} is distinct from n.{c})" for c in COLUMNS)
    db.execute("""
        create or replace temp table keys as
        select shop, code, coalesce(o.n, 0) as old_rows, coalesce(n.n, 0) as new_rows
        from (select shop, code, count(*) n from old group by all) o
        full join (select shop, code, count(*) n from new group by all) n using (shop, code)
    """)
    one = lambda sql: db.execute(sql).fetchone()
    changes = one(f"""
        select count(*) filter ({changed}), {per_column}
        from keys join old o using (shop, code) join new n using (shop, code)
        where old_rows = 1 and new_rows = 1
    """)
    names = ", ".join(["shop", "code", *COLUMNS])
    # A repeated key differs if one side has a row more often than the other side.
    different = one(f"""
        select count(distinct (shop, code)) from (
            (select {names} from old except all select {names} from new)
            union all
            (select {names} from new except all select {names} from old)
        ) join keys using (shop, code) where old_rows > 1 or new_rows > 1
    """)[0]
    return {
        "rows in old": one("select count(*) from old")[0],
        "rows in new": one("select count(*) from new")[0],
        "added": one("select count(*) from keys where old_rows = 0 and new_rows = 1")[0],
        "removed": one("select count(*) from keys where old_rows = 1 and new_rows = 0")[0],
        "changed": changes[0],
        **{f"changed in {c}": n for c, n in zip(COLUMNS, changes[1:])},
        "repeated in old": one("select count(*) from keys where old_rows > 1")[0],
        "repeated in new": one("select count(*) from keys where new_rows > 1")[0],
        "repeated and different": different,
    }


def count_with_residiff(program: Path, old: Path, new: Path, memory: int) -> dict:
    command = [program, old, new, "--key", "shop,code", "--json", "--memory", str(memory)]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
    if result.returncode not in (0, 1):
        raise SystemExit(result.stderr)
    report = json.loads(result.stdout)
    columns = {c["name"]: c["changed"] for c in report["columns"]}
    return {
        "rows in old": report["rows"]["old"],
        "rows in new": report["rows"]["new"],
        "added": report["rows"]["added"],
        "removed": report["rows"]["removed"],
        "changed": report["rows"]["changed"],
        **{f"changed in {c}": columns.get(c, 0) for c in COLUMNS},
        "repeated in old": report["repeated_keys"]["in_old"],
        "repeated in new": report["repeated_keys"]["in_new"],
        "repeated and different": report["repeated_keys"]["different"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--residiff", type=Path, required=True)
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--seeds", type=int, default=5)
    arguments = parser.parse_args()
    program = arguments.residiff.resolve()

    wrong = 0
    for seed in range(1, arguments.seeds + 1):
        db = duckdb.connect()
        make_tables(db, arguments.rows, seed)
        expected = count_with_duckdb(db)
        with tempfile.TemporaryDirectory() as folder:
            files = {}
            for side in ("old", "new"):
                # A random row order, so that nothing depends on both files being sorted the same way.
                for kind in ("csv", "parquet"):
                    files[side, kind] = Path(folder, f"{side}.{kind}")
                    db.execute(f"copy (select * from {side} order by random()) to '{files[side, kind]}'")
            for old_kind, new_kind, memory in [
                ("csv", "csv", 1024), ("parquet", "parquet", 1024), ("csv", "parquet", 2),
            ]:
                found = count_with_residiff(program, files["old", old_kind], files["new", new_kind], memory)
                differences = {k: (expected[k], found[k]) for k in expected if expected[k] != found[k]}
                wrong += bool(differences)
                state = f"DIFFERENT {differences}" if differences else "same"
                print(f"seed {seed}, {old_kind} and {new_kind}, {memory} MB: {state}")
        if seed == 1:
            print("  " + ", ".join(f"{k} {v:,}" for k, v in expected.items()))
    raise SystemExit(1 if wrong else 0)


if __name__ == "__main__":
    main()
