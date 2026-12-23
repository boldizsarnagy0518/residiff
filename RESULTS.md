# Results

Measured on 2026-12-23. All data is synthetic. Raw scores are in `bench/results/`.

## 1. Are the explanations right?

[bench/SPEC.md](bench/SPEC.md) was committed before any rule code. It fixes what is planted, what counts as correct, and the limits:
precision at least 95% and recall at least 90% per rule, and an explanation for at most 1% of columns with random changes.

The test data comes from a generator that a separate session wrote from the spec alone. The rules were frozen in a commit first;
the seed of the data is taken from that commit. Each rule was planted in 250 columns, 100 of them hard cases.
*Ambiguous* means that residiff showed the right rule next to another one that fits as well. It is not counted as correct.

### Round 3, the current code: every rule is within the limits

Intervals are 95% Wilson intervals.

| rule | correct | ambiguous | missed | wrong | precision | recall | recall, hard cases |
|---|---|---|---|---|---|---|---|
| time shift | 236 | 14 | 0 | 0 | 100% (98.4–100) | 94.4% (90.8–96.6) | 88.0% |
| rounding | 240 | 10 | 0 | 0 | 100% (98.4–100) | 96.0% (92.8–97.8) | 90.0% |
| scaling | 250 | 0 | 0 | 0 | 100% (98.5–100) | 100% (98.5–100) | 100% |
| truncation | 240 | 10 | 0 | 0 | 100% (98.4–100) | 96.0% (92.8–97.8) | 90.0% |
| whitespace and case | 240 | 10 | 0 | 0 | 100% (98.4–100) | 96.0% (92.8–97.8) | 90.0% |
| day/month swap | 250 | 0 | 0 | 0 | 100% (98.5–100) | 100% (98.5–100) | 100% |
| 32-bit float | 250 | 0 | 0 | 0 | 100% (98.5–100) | 100% (98.5–100) | 100% |
| sign flip | 250 | 0 | 0 | 0 | 100% (98.5–100) | 100% (98.5–100) | 100% |
| Unicode form | 250 | 0 | 0 | 0 | 100% (98.5–100) | 100% (98.5–100) | 100% |
| wrong encoding | 249 | 0 | 1 | 0 | 100% (98.5–100) | 99.6% (97.8–99.9) | 99.0% |
| null equivalent | 247 | 0 | 3 | 0 | 100% (98.5–100) | 98.8% (96.5–99.6) | 97.0% |
| value mapping | 250 | 0 | 0 | 1 | 99.6% (97.8–99.9) | 100% (98.5–100) | 100% |
| swapped columns | 250 | 0 | 0 | 0 | 100% (98.5–100) | 100% (98.5–100) | 100% |

- Random changes: 0 of 2,000 columns got an explanation (0 of 1,000 in each group; upper bound 0.4% per group).
- Rule applied to 3 to 15 rows only: 0 of 200 columns got an explanation, as intended.
- Constant shift or daylight saving, where the data can tell: the exact type was found in 236 of 240 columns, 98.3% (95.8–99.4).

In 10 columns each for time shift, rounding, truncation and whitespace, the rule was planted so that another one fits every row as well. residiff showed both in all 40. The other 4 ambiguous time shifts could have been told apart.
For day/month swap, 10 columns were meant to look like a constant shift, too. There the unchanged rows rule the shift out, so one answer is right.

### Rounds 1 and 2

Between the rounds, only the code of time shift changed. Round 1 used two versions: `ba244ee` for the first five rules, before the other eight existed, and `c0fcc1e` for those eight. Round 2 is `62f60c5`, round 3 is `2e6abae`.

| rule | | correct | ambiguous | missed | wrong | precision | recall |
|---|---|---|---|---|---|---|---|
| **time shift** | round 1 | 170 | 73 | 7 | 7 | 96.0% (92.1–98.1) | **68.0% (62.0–73.5), fail** |
| | round 2 | 236 | 11 | 3 | 3 | 98.7% (96.4–99.6) | 94.4% (90.8–96.6) |
| rounding | 1, 2 | 240, 240 | 10, 10 | 0, 0 | 0, 0 | 100%, 100% | 96.0%, 96.0% |
| scaling | 1, 2 | 250, 250 | 0, 0 | 0, 0 | 0, 0 | 100%, 100% | 100%, 100% |
| truncation | 1, 2 | 240, 240 | 10, 10 | 0, 0 | 0, 0 | 100%, 100% | 96.0%, 96.0% |
| whitespace and case | 1, 2 | 240, 240 | 10, 10 | 0, 0 | 4, 2 | 98.4%, 99.2% | 96.0%, 96.0% |
| wrong encoding | 1, 2 | 249, 248 | 0, 0 | 1, 2 | 0, 0 | 100%, 100% | 99.6%, 99.2% |
| null equivalent | 1, 2 | 246, 250 | 0, 0 | 4, 0 | 0, 0 | 100%, 100% | 98.4%, 100% |
| value mapping | 1, 2 | 245, 248 | 1, 0 | 4, 2 | 1, 2 | 99.6%, 99.2% | 98.0%, 99.2% |
| other five rules | 1, 2 | 250, 250 each | 0, 0 | 0, 0 | 0, 0 | 100%, 100% | 100%, 100% |

Exact type of time shift: 70.8% in round 1, 97.5% in round 2. Random changes explained: 0 of 2,000 in both rounds.

- **Why round 1 failed.** Egypt had no summer time from 2015 to 2022. For data from those years residiff offered "+2 hours outside summer time in Egypt" next to every constant shift. True, but useless. The development data had only recent years and did not show it. Also, with two causes in one column, only the most common shift per season was tested.
- **Why there is a round 3, although round 2 passed.** The fix for round 2 had a side effect: for rows from the same season of several years, residiff named the constant shift only, and did not say that daylight saving fits as well. That is the kind of false certainty this tool should avoid, so it was fixed and tested again.

### What weakens this test

- Rounds 2 and 3 use the same generator with new seeds, and the author of the rules had seen the errors of the round before. They are weaker tests than round 1.
- The rules and the hidden generator were written by the same AI model, in separate sessions. They may share blind spots.
- Before the second group was frozen, the author of the rules saw the commit titles of the hidden generator, but not its code or data. One title mentioned swapped columns.
- The spec was changed once, before any result of the second group: "old text was composed" and "new text is decomposed" count as the same answer.
- The checker of the hidden data reported one fault in round 2: in one of 2,689 columns, one row that should have changed did not. The data was not changed. residiff got that column right. Rounds 1 and 3 had no fault.
- The raw files of group 2 list whitespace and case as failed in rounds 1 and 2, because the rule was not planted there and any answer lowers its precision to 0%. The tables above combine both groups.
- Real data is messier. No table here has two causes in one cell, and every table has 2,000 rows.

### Repeating it

```
python bench/hidden/generate.py --group 1 --seed 0x2e6abae2 --out DIR
python bench/score.py DIR --residiff target/release/residiff
```

This gives round 3 for the first five rules; `--group 2` gives the other eight. The seed is `0x` and the first 8 digits of the freeze commit.
The data also depends on package versions: Python 3.12.10, numpy 2.5.5, pyarrow 27.0.0 and tzdata 2026.6 were used.

## 2. Are the differences right?

`bench/check_with_duckdb.py` compares all counts with a DuckDB query that shares no code with residiff: added, removed, changed, changed per column and repeated keys.
With 50,000 rows, 3 seeds, and CSV, Parquet and mixed files, 9 of 9 comparisons were identical. The mixed ones ran with a 2 MB limit, which forces the parts to be split again.

Property tests check on random tables that a file equals itself, that swapping the files mirrors the report, that row order does not matter, and that counts match a simple calculation.

## 3. Speed and memory

`bench/speed.py` compares two tables with 1,000,000 rows and 10 columns, of which 2% of the rows changed. Laptop with an Intel i5-1335U, 16 GB of memory, Windows 11.
Five runs per tool, taking turns. Time includes starting the program. Memory is the highest value of the five runs.

| files | tool | median | fastest to slowest | memory |
|---|---|---|---|---|
| CSV, 254 MB | residiff | 8.7 s | 7.3 to 44.0 s | 170 MB |
| | koala-diff 0.3.2 | 13.3 s | 9.2 to 15.4 s | 926 MB |
| | DuckDB 2.0.1 query | **4.0 s** | 3.3 to 4.7 s | 412 MB |
| Parquet, 141 MB | residiff | 4.5 s | 4.1 to 22.0 s | 62 MB |
| | koala-diff 0.3.2 | 4.2 s | 3.8 to 11.6 s | 680 MB |
| | DuckDB 2.0.1 query | **1.7 s** | 1.5 to 3.8 s | 434 MB |

- **DuckDB is about twice as fast or more.** If you only need counts, a query is the better tool.
- residiff needs the least memory. All three found the same 20,896 changed rows.
- The tools do different work: DuckDB only counts, koala-diff counts and collects samples, residiff also tests rules on every row.
- The times vary a lot, because other programs were open. On Parquet, residiff and koala-diff cannot be ranked. residiff had the two slowest runs of all; the cause was not found. It always ran first in a round, so the files may not have been in the cache yet.

**Larger files.** With 5,000,000 rows and `--memory 256`, residiff needed 22 s and 200 MB for 1,278 MB of CSV, and 14 s and 190 MB for 704 MB of Parquet (one run each).
Five times the rows took 200 MB instead of 170 MB. A file larger than the 16 GB of this machine was not tried.
