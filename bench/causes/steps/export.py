"""Writes one table of a DuckDB file to /work/result.parquet."""

import sys

import duckdb

path, table = sys.argv[1:]
db = duckdb.connect(path, read_only=True)
schema = db.execute(
    "select table_schema from information_schema.tables where table_name = ?", [table]
).fetchall()
assert len(schema) == 1, schema
db.execute(f"""copy (select * from "{schema[0][0]}"."{table}") to '/work/result.parquet' (format parquet)""")
print(db.execute("select count(*) from '/work/result.parquet'").fetchone()[0], "rows")
