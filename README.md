# residiff

residiff compares two CSV or Parquet tables by key. It is good at naming systematic changes: shifted times, rounded or rescaled numbers, renamed codes, broken encodings. The rows that **no rule explains** come first.

**On real data it explains little.** In two public tables, most changes were individual edits: 60 of 1,444 changed rows got an explanation. It missed patterns that a person sees at once.

Made-up example:

```
> residiff orders_old.csv orders_new.csv --key order_id --examples 1
orders_old.csv → orders_new.csv   key: order_id

7,108 rows changed, 42 remain unexplained
  31   note: leave at door → no contact 55
  … and 41 more

5 rows added, 20 removed   (12,000 → 11,985 rows)
  added, e.g. 12001
  removed, e.g. 184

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

## Why I built this

I wanted a serious Rust project in an area I work in. When two versions of a table differ, most tools show me which rows changed, but I still have to work out why. residiff tries to explain the differences and says clearly which ones it cannot explain.

## Does it work?

- Generated data, hidden test: 13 rules, each with at least 99% precision and 94% recall.
- Real [airports](https://github.com/davidmegginson/ourairports-data): 60 of 1,120 changed rows explained, 1 of 50 checked was misleading.
- Real [railway stations](https://github.com/trainline-eu/stations): 0 of 324. A time zone renamed in 210 rows was missed.

DuckDB finds the same differences about twice as fast. The value here is the explanation and low memory use, not speed. See [RESULTS.md](RESULTS.md).

## Use

```
cargo install --locked --path crates/residiff-cli
```

Exit codes: 0 equal, 1 different, 2 error. Options: `--json`, `--delimiter ";"`. Python package: `crates/residiff-python`.

## Limitations

- **Decimal commas:** `2,50` is read as text, so number rules fail.
- CSV dates must be ISO.
- A rule must fit 80% of a column's changes. From 30%, it is a partial pattern.

## Similar projects, checked 2026-12-23

- [alekseidonskikh/whydiff](https://github.com/alekseidonskikh/whydiff): many of the same causes, for PostgreSQL, DuckDB
- [alangan17/whydiff](https://github.com/alangan17/whydiff): keys, duplicates
- [theammarngp-makes/whydiff](https://github.com/theammarngp-makes/whydiff): SQL metrics
- [koala-diff](https://github.com/godalida/koala-diff): HTML reports
- [datadiffer](https://github.com/gauthierpiarrette/datadiffer): where changes concentrate
- [reladiff](https://github.com/erezsh/reladiff): across databases

## Licence

[MIT](LICENSE-MIT) or [Apache-2.0](LICENSE-APACHE).
