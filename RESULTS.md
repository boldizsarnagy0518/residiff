# Results

Raw results are in `bench/results/`.

| | generated data, hidden test | real data: airports | real data: railway stations |
|---|---|---|---|
| compared | 382 file pairs with planted changes | 86,000 rows, three months apart | 72,000 rows, three months apart |
| changes explained | 94.4% to 100% of the planted columns, depending on the rule | **60 of 1,120 rows, 5.4%** | **0 of 324 rows** |
| ambiguous | 44 of 3,250 planted columns | 0 rows | 0 rows |
| wrong or misleading | 1 explanation | 1 of 50 checked rows | no explanation to check |

The generated data shows how well residiff names a change that follows one of its rules. The real data shows how rare such changes can be.

## 1. Generated data: are the explanations right?

Measured on 2026-12-23.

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

Between the rounds, only the code of time shift changed. Round 1 used two versions: `af8bfbf` for the first five rules, before the other eight existed, and `be728e9` for those eight. Round 2 is `2410e0a`, round 3 is `69b74b3`.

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
- The hidden generator was not fully independent. It and the rules were written in separate sessions but have a common origin, so they may share blind spots.
- Before the second group was frozen, the author of the rules saw the commit titles of the hidden generator, but not its code or data. One title mentioned swapped columns.
- The spec was changed once, before any result of the second group: "old text was composed" and "new text is decomposed" count as the same answer.
- The checker of the hidden data reported one fault in round 2: in one of 2,689 columns, one row that should have changed did not. The data was not changed. residiff got that column right. Rounds 1 and 3 had no fault.
- The raw files of group 2 list whitespace and case as failed in rounds 1 and 2, because the rule was not planted there and any answer lowers its precision to 0%. The tables above combine both groups.
- Real data is messier, see sections 2 and 3. No generated table has two causes in one cell, and every table has 2,000 rows.

### Repeating it

```
python bench/hidden/generate.py --group 1 --seed 0x2e6abae2 --out DIR
python bench/score.py DIR --residiff target/release/residiff
```

This gives round 3 for the first five rules; `--group 2` gives the other eight. The seed is `0x` and the first 8 digits of the freeze commit, as it was called then.

Before publishing, the author's email address was replaced in the history, which gave every commit a new name. Files, dates and messages are the same. The seeds come from the old names, so the public history can no longer prove that a seed was not picked by hand:

| | old name, used as seed | commit now |
|---|---|---|
| round 1, first five rules | `ba244ee0` | `af8bfbf` |
| round 1, other eight rules | `c0fcc1e1` | `be728e9` |
| round 2 | `62f60c5d` | `2410e0a` |
| round 3 | `2e6abae2` | `69b74b3` |
| partial patterns | `9a783eb7` | `bf59f65` |

The data also depends on package versions: Python 3.12.10, numpy 2.5.5, pyarrow 27.0.0 and tzdata 2026.6 were used.

## 2. Real data: airports.csv

Measured on 2026-12-24 with two versions of [airports.csv](https://github.com/davidmegginson/ourairports-data) from OurAirports, which is in the public domain (Unlicense).
Old: 2026-09-19, commit `5ed85eed`. New: 2026-12-19, commit `d1f7235c`. Key: `id`. The two versions were chosen before the first run, and no rule or threshold was changed afterwards.

| | rows |
|---|---|
| in both files and changed | 1,120 |
| explained completely, one reading | 60 (5.4%) |
| explained, but ambiguous | 0 |
| **unexplained** | **1,060 (94.6%)** |
| added, removed | 496, 9 |

A separate script, `bench/check_airports.py`, found the same numbers in the raw files, also for each of the 17 changed columns.

**This is a weak result.** All 60 rows come from one explanation: region codes renamed one to one, such as `ZA-NP → ZA-LP`. The same explanation covers 31 more cells in rows that have other changes too.
The rest is a mix of single edits, such as moved coordinates and corrected names, and of patterns that residiff missed, see below.

### 50 explained rows, checked against the raw values

Every value was reported as it is in the files. For 49 rows the explanation is right: the old code is gone from the new file, and the table of regions has the same region under the new code (Limpopo, Alborz, Logar, Vakaga).

Wrong or misleading:

- **`GB-U-A → GB-ENG`, row 610456 (RNAS Culham).** `GB-U-A` means "unassigned", and 1,267 airports already had `GB-ENG`. The airport was assigned to England; no code was renamed. The rule looks at the changed rows only and does not notice that the new code was in use before.

The same is true for row 599256 (Clifton Dykes), which is not one of the 50, because it has other changes too. In total this concerns 2 of the 91 explained cells. The 50 rows are listed in `bench/results/airports.txt`.

### What residiff missed

"Unexplained" means that residiff found no rule. It does not mean that there is none. Looking for them by hand showed three patterns:

**Rounded coordinates.** In 211 of 560 changed latitudes (38%) and 211 of 557 changed longitudes, the new value is the old one rounded to 6 decimals. residiff has a rule for that, but reports a rule only if it covers 80% of a column's changes.
So it says "no rule fits", which is true for the column and hides a pattern that a person would want to see. It matters little for the count: only 11 rows changed in nothing else.

**Codes copied from another column.** 244 missing `icao_code` values were filled in, 216 of them with the value of `gps_code`. In 82 rows nothing else changed. residiff has no rule for a value that comes from another column, except for two swapped columns.

**Codes removed from closed airports.** 186 airports lost their `gps_code`, 115 of them were closed in the same period. residiff looks at each column alone and cannot see that.

**What is left.** In 914 of the 1,120 rows, at least one change follows none of these patterns. Those look like individual edits.

Partial patterns (section 4) were added after this test and because of it. residiff now shows the rounded coordinates, and also a pattern that the check by hand had not found: 89 of 252 changes in `gps_code` and 77 of 203 in `local_code` are codes that moved to the empty column `keywords`. All these rows still count as unexplained, so the table above is the same.

## 3. Real data: stations.csv

Measured on 2026-12-24 with two versions of [stations.csv](https://github.com/trainline-eu/stations) from Trainline, European railway stations. The data is available under the [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
Old: 2026-09-16, commit `936d193e`. New: 2026-12-16, commit `d379d236`. Key: `id`. Table and versions were fixed in `bench/SPEC.md` before the first run. Nothing was changed afterwards.

| | rows |
|---|---|
| in both files and changed | 324 |
| explained | **0** |
| ambiguous | 0 |
| **unexplained** | **324 (100%)** |
| added, removed | 64, 0 |

No partial pattern was shown either. A separate script, `bench/check_stations.py`, found the same counts in the raw files, also for each of the 23 changed columns.

**This is a bad result, and not only because of the data.** In 210 of the 324 rows, the only change is `Europe/Kiev → Europe/Kyiv`. Every station with the old name got the new one. A person sees that at once, and residiff says "no rule fits".
The reason is a decision made on purpose: a rename of codes needs at least two different codes, because many rows that all go from A to B are a single observation. Here that is too strict.

In 97 of the other 114 rows, the station code of a railway company was filled in. For the four companies with an on/off column next to the code, 45 of 54 new codes came together with a switch from `f` to `t`. residiff has no rule for that.

Two tables are not a sample. Both are lists maintained by many people. An export after a system change, for which the rules were written, may give a very different picture.

## 4. Partial patterns

A partial pattern is a rule that fits a part of a column's changes, but too few to explain the column. The report shows it in a section of its own, and its rows still count as unexplained.
The test counts partial patterns in columns with random changes, where every one is false. `bench/SPEC.md` allowed at most 1% and was written before the code.

| version | data | columns with a false partial pattern | |
|---|---|---|---|
| 1. fits at least 20% of the changes | round 3 | 109 of 2,000, 5.5% (4.5–6.5) | **fail** |
| 2. at least 30% | round 3 | 73 of 2,000, 3.7% (2.9–4.6) | **fail** |
| 3. at least 30%, no renamed codes | new seed `0x9a783eb7` | 7 of 2,000, 0.35% (0.17–0.72) | pass |

- The spec allowed one stricter limit, version 2. Version 3 is one change more, made after seeing why version 2 failed: 65 of its 73 false patterns were renamed codes, which fit a part of any column of small numbers.
- On the data of round 3, version 3 has 8 of 2,000. That number proves nothing, because the change was found there. So version 3 was measured once on new data, with the decision to remove the feature if it failed.
- The new data comes from the same generator. It says little about other kinds of random changes.
- A partial pattern can also be true and unimportant. That is why the report shows how many rows the rule applies to that did not change.

**Nothing else changed.** On all 1,145 file pairs of the three hidden rounds, the version before and this one give the same JSON, text and exit code, apart from the partial patterns. So do the 383 new pairs. All outputs of `bench/check_partial.py` are in `bench/results/partial.txt`.

## 5. Are the differences right?

`bench/check_with_duckdb.py` compares all counts with a DuckDB query that shares no code with residiff: added, removed, changed, changed per column and repeated keys.
With 50,000 rows, 3 seeds, and CSV, Parquet and mixed files, 9 of 9 comparisons were identical. The mixed ones ran with a 2 MB limit, which forces the parts to be split again.

Support for semicolons was added after the last hidden round. On all 1,145 file pairs of the three rounds, the program before and after gives the same output, byte for byte. The 574 CSV pairs among them were also rewritten with semicolons, again with the same output.

Property tests check on random tables that a file equals itself, that swapping the files mirrors the report, that row order does not matter, and that counts match a simple calculation.

## 6. Speed and memory

`bench/speed.py` compares two tables with 1,000,000 rows and 10 columns, of which 2% of the rows changed. Laptop with an Intel i5-1335U, 16 GB of memory, Windows 11.
Measured on 2026-12-23 with commit `69b74b3`. Five runs per tool, taking turns. Time includes starting the program. Memory is the highest value of the five runs.

| files | tool | median | fastest to slowest | memory |
|---|---|---|---|---|
| CSV, 254 MB | residiff | 8.7 s | 7.3 to 44.0 s | 170 MB |
| | koala-diff 0.3.2 | 13.3 s | 9.2 to 15.4 s | 926 MB |
| | DuckDB 2.0.1 query | **4.0 s** | 3.3 to 4.7 s | 412 MB |
| Parquet, 141 MB | residiff | 4.5 s | 4.1 to 22.0 s | 62 MB |
| | koala-diff 0.3.2 | 4.2 s | 3.8 to 11.6 s | 680 MB |
| | DuckDB 2.0.1 query | **1.7 s** | 1.5 to 3.8 s | 434 MB |

- **DuckDB is about twice as fast.** If you only need counts, a query is the better tool. The value of residiff is the explanation and the low memory use, not speed.
- residiff needs the least memory. All three found the same 20,896 changed rows.
- The tools do different work: DuckDB only counts, koala-diff counts and collects samples, residiff also tests rules on every row.
- The times vary a lot, because other programs were open. On Parquet, residiff and koala-diff cannot be ranked. One residiff run on CSV took 44 s, five times the median, and one on Parquet 22 s. The cause was not found. residiff always ran first in a round, so the files may not have been in the cache yet.

**Larger files.** With 5,000,000 rows and `--memory 256`, residiff needed 22 s and 200 MB for 1,278 MB of CSV, and 14 s and 190 MB for 704 MB of Parquet (one run each).
Five times the rows took 200 MB instead of 170 MB. A file larger than the 16 GB of this machine was not tried.

## Future work

Seen in the real data, and not built:

- One code renamed in every row, such as `Europe/Kiev → Europe/Kyiv`.
- A value copied from another column, such as `icao_code` from `gps_code`.
- Values cleared or filled in together with a change in another column, such as the codes of closed airports.
- Telling a renamed code from a row that moved to another, existing code.
