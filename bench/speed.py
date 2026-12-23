"""Measures time and peak memory of residiff, koala-diff and plain DuckDB on the same files.

    python speed.py --residiff PATH --koala-python PATH [--rows 1000000] [--runs 3] [--out FILE]

koala-diff lives in its own Python environment (`--koala-python`), because it brings its own
versions of other packages. Every measurement is a fresh process. Time includes starting it, so Python
tools carry about half a second of start-up. Peak memory is what Windows reports for the process.

The tools do not do the same work. DuckDB only counts, koala-diff counts and collects samples, residiff also
tests rules on every row. The table says so.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import duckdb

KOALA = """
import sys
from koala_diff import DataDiff
result = DataDiff(key_columns=["id"]).compare(sys.argv[1], sys.argv[2])
print(result)
"""

DUCKDB = """
import sys, duckdb
old, new = sys.argv[1], sys.argv[2]
db = duckdb.connect()
db.execute(f"set memory_limit='{sys.argv[3]}'")
columns = [r[0] for r in db.execute(f"describe select * from '{old}'").fetchall() if r[0] != "id"]
changed = " or ".join(f"o.{c} is distinct from n.{c}" for c in columns)
per_column = ", ".join(f"count(*) filter (o.id is not null and n.id is not null and o.{c} is distinct from n.{c})" for c in columns)
print(db.execute(f'''
    select count(*) filter (o.id is null), count(*) filter (n.id is null),
           count(*) filter (o.id is not null and n.id is not null and ({changed})), {per_column}
    from '{old}' o full join '{new}' n on o.id = n.id
''').fetchone())
"""


MEMORY = '''
import ctypes
from ctypes import wintypes


class MemoryCounters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
        (name, ctypes.c_size_t)
        for name in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
            "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
        )
    ]


def peak_memory(handle):
    counters = MemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    ctypes.windll.psapi.GetProcessMemoryInfo(wintypes.HANDLE(handle), ctypes.byref(counters), counters.cb)
    return counters.PeakWorkingSetSize
'''
REPORT_MEMORY = MEMORY + 'print(f"peak={peak_memory(-1)}")'  # -1 stands for the current process
exec(MEMORY)  # this script needs the same function for residiff


def measure(command: list) -> tuple[float, float, str]:
    start = time.perf_counter()
    process = subprocess.Popen(
        [str(part) for part in command], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},  # koala-diff prints an emoji
    )
    out, err = process.communicate()
    seconds = time.perf_counter() - start
    if process.returncode not in (0, 1) or (process.returncode == 1 and not out):
        raise SystemExit(f"{command[0]} failed: {err[-2000:]}")
    # The python.exe of a virtual environment only starts the real one, so the Python tools report
    # their own memory in the last line.
    last = out.strip().splitlines()[-1]
    peak = int(last.split("=")[1]) if last.startswith("peak=") else peak_memory(int(process._handle))
    return seconds, peak / 1e6, out


def make_files(folder: Path, rows: int) -> None:
    """Ten columns, 1% changed rows with a systematic cause, 0.1% with a random one."""
    db = duckdb.connect()
    # Large tables go to disk instead of filling the memory of the machine.
    db.execute(f"set memory_limit='1500MB'; set temp_directory='{folder / 'duckdb'}'")
    db.execute("select setseed(0.5)")
    db.execute(f"""
        create table old as select
            i as id,
            (random() * 1000)::int as qty,
            round(random() * 1000, 4) as price,
            round(random() * 100, 2) as weight,
            timestamp '2025-01-01' + to_seconds((random() * 3e7)::int) as created,
            timestamp '2025-01-01' + to_seconds((random() * 3e7)::int) as shipped,
            'customer ' || (random() * 100000)::int as customer,
            ['open', 'closed', 'paid', 'lost'][1 + (random() * 3)::int] as status,
            md5(i::varchar) as reference,
            case when random() < 0.1 then null else 'note ' || (random() * 1000)::int end as note
        from range({rows}) t(i)
    """)
    db.execute("""
        create table new as select * replace (
            case when id % 100 = 0 then round(price, 2) else price end as price,
            case when id % 100 = 50 then created + interval 1 hour else created end as created,
            case when id % 1000 = 7 then 'changed' else note end as note
        ) from old where id % 1000 <> 3
    """)
    for side in ("old", "new"):
        for kind in ("csv", "parquet"):
            db.execute(f"copy (select * from {side} order by hash(id)) to '{folder / f'{side}.{kind}'}'")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--residiff", type=Path, required=True)
    parser.add_argument("--koala-python", type=Path, required=True)
    parser.add_argument("--rows", type=int, default=1_000_000)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--memory", type=int, default=1024, help="limit for residiff and DuckDB, in MB")
    parser.add_argument("--only", help="run only tools whose name contains this")
    parser.add_argument("--out", type=Path)
    arguments = parser.parse_args()

    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        make_files(folder, arguments.rows)
        (folder / "koala.py").write_text(KOALA + REPORT_MEMORY, encoding="utf-8")
        (folder / "duck.py").write_text(DUCKDB + REPORT_MEMORY, encoding="utf-8")
        results = []
        for kind in ("csv", "parquet"):
            old, new = folder / f"old.{kind}", folder / f"new.{kind}"
            tools = {
                "residiff": [arguments.residiff.resolve(), old, new, "--key", "id", "--json",
                             "--memory", arguments.memory],
                "koala-diff": [arguments.koala_python, folder / "koala.py", old, new],
                "DuckDB query": [sys.executable, folder / "duck.py", old, new, f"{arguments.memory}MB"],
            }
            size = sum(f.stat().st_size for f in (old, new)) / 1e6
            tools = {t: c for t, c in tools.items() if not arguments.only or arguments.only in t}
            # The tools take turns, so that other work on the machine disturbs all of them alike.
            runs = {tool: [] for tool in tools}
            for _ in range(arguments.runs):
                for tool, command in tools.items():
                    runs[tool].append(measure(command))
            for tool, measured in runs.items():
                seconds = sorted(m[0] for m in measured)
                peak = max(m[1] for m in measured)
                results.append({
                    "files": kind, "size_mb": round(size), "rows": arguments.rows, "tool": tool,
                    "seconds": seconds, "peak_memory_mb": peak,
                })
                print(f"{kind} {size:,.0f} MB, {tool}: median {seconds[len(seconds) // 2]:.2f} s "
                      f"({seconds[0]:.2f} to {seconds[-1]:.2f}), {peak:,.0f} MB", flush=True)
                print("   ", measured[0][2].replace("\n", " ")[:300], file=sys.stderr)
    if arguments.out:
        arguments.out.write_text(json.dumps(results, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
