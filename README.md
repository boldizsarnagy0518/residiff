# residiff

```
> residiff orders_old.csv orders_new.csv --key order_id --examples 2
orders_old.csv → orders_new.csv   key: order_id

7,108 rows changed, 42 remain unexplained
  31   note: leave at door → no contact 55
  72   note: no contact → leave at door 25
  … and 40 more

5 rows added, 20 removed   (12,000 → 11,985 rows)
  added, e.g. 12001; 12002
  removed, e.g. 184; 1754

created_at (timestamp): 6,910 changes
  consistent with: +1 hour, only in summer time (EU)
    fits 6,907 of 6,910 changes (99.9%)
    but 6 of 6,913 rows it applies to did not change
    example  1   2026-05-06 18:20:24 → 2026-05-06 19:20:24
    example  2   2026-09-10 19:08:56 → 2026-09-10 20:08:56
    against  4223   2026-04-29 20:39:43 unchanged
    against  4267   2026-07-09 10:39:19 unchanged
  unexplained: 3

shipped_at (timestamp): 400 changes
  consistent with any of these, the data does not tell them apart:
    - +1 hour, at any time of the year
    - +1 hour in summer time; no rows show what happens otherwise (EU, US, Israel or Egypt)
    - +1 hour outside summer time; no rows show what happens in summer time (Australia, New Zealand or Chile)
    fits 400 of 400 changes (100%)
    every row it applies to changed
    example  30   2026-08-03 23:58:29 → 2026-08-04 00:58:29
    example  60   2026-07-11 16:09:05 → 2026-07-11 17:09:05

note (text): 39 changes
  no rule fits
```

residiff compares two CSV or Parquet tables by key. It finds systematic changes, such as a time shift, and shows the rows that **no rule explains**. It says "consistent with", never "caused by".

## Use

```
cargo install --locked --path crates/residiff-cli
python examples/make_orders.py DIR     # the made-up files above
```

Exit codes: 0 equal, 1 different, 2 error. `--json` prints JSON. In Python: `residiff.compare("old.csv", "new.csv", key="id")`, built with `maturin` in `crates/residiff-python`.

It knows 13 kinds of change: time shift and daylight saving, day/month swap, scaling, rounding, 32-bit floats, sign, truncation, spaces and case, Unicode, encoding, null words, renamed codes, swapped columns.

## Does it work?

On hidden synthetic data every rule reached at least 99% precision and 94% recall. No column with random changes got an explanation. The first round failed for time shifts. [RESULTS.md](RESULTS.md) has every round, and speed.

## Limitations

- Tested on synthetic data only.
- No rule for constant offsets, inverted booleans or two causes in one cell.
- CSV needs commas (or tabs in `.tsv`) and ISO dates. An empty field means missing.
- Needs temporary disk space.

## Similar projects, checked 2026-12-23

- [alekseidonskikh/whydiff](https://github.com/alekseidonskikh/whydiff) names many of the same causes for PostgreSQL and DuckDB tables. Planned: CSV, Parquet.
- [alangan17/whydiff](https://github.com/alangan17/whydiff) checks DuckDB relations: keys, duplicates, date boundaries; also dbt.
- [theammarngp-makes/whydiff](https://github.com/theammarngp-makes/whydiff) splits the gap between two SQL metrics into causes.
- [koala-diff](https://github.com/godalida/koala-diff): file comparison with HTML reports. Planned: a command line.
- [datadiffer](https://github.com/gauthierpiarrette/datadiffer) shows where changes concentrate. Planned: BigQuery.
- [reladiff](https://github.com/erezsh/reladiff) compares tables across databases.

## AI assistance

Claude wrote the code, tests and documents from the author's brief. See [REVIEW.md](REVIEW.md).

## Why I built this

*To be written by the author.*
