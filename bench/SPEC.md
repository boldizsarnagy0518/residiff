# Accuracy test for residiff

Written and committed before any rule code. It defines what is planted, what counts
as right, and how scores are published. Changes after the first hidden round are
listed at the bottom, never made silently.

## Who writes what

- **Development set:** written by the author of the rules. Used freely for tuning.
- **Hidden set:** its generator is written from this file alone, in a separate session
  that has not seen rule code. The rules' author does not open the generator before
  the first freeze.
- **Freeze:** a commit after which rules and thresholds do not change. The hidden data
  is generated only then, with seed = first 8 hex digits of the freeze commit.
- **Rounds:** if a rule misses a limit, its score is published, the rule is fixed,
  frozen again and tested on new data from a new seed. At most three rounds per rule.
  A rule that still fails is left out or marked experimental.

## Generator command

`python generate.py --group {1,2} --seed N --out DIR` writes table pairs
`DIR/<pair>/old.<ext>`, `DIR/<pair>/new.<ext>` and one `DIR/labels.json`.

- About half of the pairs are CSV, half Parquet. Both files of a pair use one format.
- 2,000 rows per table, one unique integer key column named `id`, at most 20 value columns.
- 1 to 3% of rows exist on one side only. Row order is shuffled on both sides.
- Timestamps cover at least one full year unless a case says otherwise. CSV timestamps
  are ISO text (`2026-03-05 14:20:00`). Real numbers in CSV are written in full.
- Planted columns have at least 20 different old values among their affected rows
  (exceptions: `null_equivalent`, `value_mapping`).
- A CSV file cannot hold an empty string: an empty field means "missing".

## What is planted

"Affected" rows are the rows where the rule was applied and the value really changed.
Where a rule is not symmetric it is applied to the new file in about 75% of cases and
to the old file in 25%.

Group 1:

| rule | what the generator does | params in the label |
|---|---|---|
| `time_shift` | half of the cases `constant`: adds a fixed offset, from 15 minutes to 14 hours in quarter-hour steps, or 1 to 3 whole days, either sign. Half `daylight_saving`: converts between UTC and local time of a real zone, or adds one hour only in summer time | `{"type":"constant","seconds":3600}` or `{"type":"daylight_saving","standard_seconds":0,"dst_seconds":3600}` (new minus old in standard time and in summer time) |
| `rounding` | rounds numbers to 0 to 3 decimals, or to tens or hundreds (-1, -2) | `{"decimals":2,"applied_to":"new"}` |
| `scaling` | multiplies by one factor > 0: powers of ten, unit conversions, percentages. Half stored in full, half rounded to the decimals of the old column (at least 2) | `{"factor":1.27}` (new / old) |
| `truncation` | cuts text to n characters; or drops decimals without rounding; or drops time below second, minute, hour or day | `{"kind":"text","length":10,"applied_to":"new"}`, `{"kind":"number","decimals":2,...}`, `{"kind":"time","unit":"minute",...}` |
| `whitespace_case` | removes spaces at the edges, reduces runs of inner spaces to one, or changes text to upper or lower case | `{"kind":"edges","applied_to":"new"}`; kinds `edges`, `inner`, `upper`, `lower` |

Group 2:

| rule | what the generator does | params in the label |
|---|---|---|
| `day_month_swap` | swaps day and month in dates or timestamps where both are 12 or less | `{}` |
| `float32_cast` | stores a 64-bit number as 32-bit and back | `{"applied_to":"new"}` |
| `sign_flip` | multiplies by -1 | `{}` |
| `unicode` | converts text between composed and decomposed form, or removes accents | `{"kind":"nfc","applied_to":"new"}`; kinds `nfc`, `nfd`, `accents_removed` |
| `wrong_encoding` | reads UTF-8 bytes as another encoding (Windows-1252, Windows-1250 or Latin-1) | `{"encoding":"windows-1252","applied_to":"new"}` |
| `null_equivalent` | replaces missing values by one token: `N/A`, `NULL`, `-`, `0`, `-999`, `1900-01-01` | `{"token":"N/A","applied_to":"new"}` |
| `value_mapping` | renames each of 3 to 20 codes to another code, one to one | `{}` |
| `swapped_columns` | exchanges the values of two columns of the same type | `{"with":"other_column"}`, one label on each column |

## Cases per rule: 250 planted instances

| case | instances | definition |
|---|---|---|
| `easy` | 150 | all eligible rows affected; 0 to 3% of the changes replaced by random values |
| `few_rows` | 20 | 25 to 60 affected rows, the rest of the column unchanged |
| `partial` | 20 | a random 10 to 60% of eligible rows affected |
| `two_causes` | 20 | two causes from the same group on separate rows of one column, the smaller one 25 to 50% of the changes; each cause is its own instance. They may be the same rule with different params |
| `missing_values` | 20 | 10 to 40% missing on both sides, plus 1 to 3% of rows that become missing or stop being missing |
| `lookalike` | 20 | a second reading fits nearly as well, see below. Half `separable`, half not |

"Separable" means at least 5 rows on which the two readings disagree (10 to 30 is typical).
Not separable means no row tells them apart; there, showing both is the right answer.

| planted | looks like | not separable when |
|---|---|---|
| `time_shift` constant / daylight saving | each other | all rows lie in one season |
| `rounding` / `truncation` of numbers | each other | every rounding would go toward zero |
| `truncation` of time | constant shift | the dropped part is the same in all rows |
| `truncation` of text / `edges` | each other | all values have the same trimmed length |
| `scaling` | a constant offset (not a rule) | always separable |
| `day_month_swap` | constant shift | all affected rows have the same day and month |
| `value_mapping` | upper or lower case | always separable; codes that only change case are labelled `whitespace_case` |
| all others | nothing natural | the 20 instances go to `few_rows` and `partial`, 10 each |

Additional columns, per group:

- **1,000 noise columns.** Numbers, timestamps and text, 250 each, plus 250 columns of small
  integers or codes. From 1 to 100% of rows change at random: added random amounts,
  random replacement, values shuffled between rows, random character edits, random
  seconds, minutes, or whole hours drawn evenly from -12 to 12. No column may follow a
  rule on purpose. Expected: no explanation.
- **100 columns with too few rows:** a group rule applied to only 3 to 15 rows.
  Expected: no explanation, because a few rows must not produce a confident rule.

## Label file

A JSON list, one entry per value column:

```json
{"pair": "p001", "column": "c07", "case": "lookalike", "separable": true,
 "planted": [{"rule": "rounding", "params": {"decimals": 2, "applied_to": "new"}}]}
```

`case` is one of the names above, or `noise` or `too_few`. `planted` is empty for noise and has
two entries for `two_causes`. `separable` is `null` unless the case is `lookalike`.
Every column not planted, not noise and not `too_few` is identical on both sides and labelled `unchanged`.

## Scoring

The report lists explanations per column. An explanation has one reading, or several if
they fit equally well. A reading matches a label if the rule is the same and the params agree:
numbers exactly, `factor` within 0.1%. A param reported as `null` means "not observable
in this data" and matches anything; it is allowed only when there are several readings.
For `wrong_encoding`, a list of encodings matches if the planted one is in it.

Each planted instance is one of:

- **correct:** an explanation with exactly one reading, and it matches.
- **ambiguous:** an explanation with several readings, one of which matches. Counted
  separately, never as correct.
- **missed:** neither.

An explanation that matches nothing planted in its column is **wrong**.

- **Recall** of a rule = correct / all planted instances of that rule. Ambiguous ones stay in the
  total, so they lower recall.
- **Precision** of a rule = correct / (correct + wrong), over every column of the set,
  including noise. A wrong explanation counts against the rule of its first reading.
- **False explanation rate** = noise columns with any explanation / noise columns.
- **Exact type** (`time_shift` only) = where constant and daylight saving can be separated,
  the share of instances reported with the right type and only that type. Every case is separable
  except `lookalike` with `separable: false`.

All rates are published with 95% Wilson intervals, overall and for easy and hard
cases apart (hard = every case except `easy`), with counts of ambiguous, wrong and missed.

**Limits, on the overall score of a round:** precision at least 95%, recall at least 90%
per rule, false explanation rate at most 1%. Hard-case scores have no limit and
are published even if poor.

## Partial patterns

Added on 2026-12-24, before the first line of code for it. A partial pattern is an existing rule that fits a part of a
column's changes, but too few to explain the column. It is shown in a section of its own. Its rows still count as
unexplained, so nothing above changes: no rule, no limit, no score.

**Limit for showing one.** All of these must hold:

- The column has no explanation.
- The rule fits at least 20% of the column's changes, and at least 20 rows. If a column has several partial patterns,
  each one after the first must reach this with changes that no earlier one fits.
- The rule is seen on as many different changes as an explanation needs (5 for most rules).

Unchanged rows that the rule should have changed do not count against it, but the report shows their number. Otherwise a
pattern that touches a small part of a large table could never be shown. If two rules fit the same rows and have the same
number of such unchanged rows, both are shown.

**Test.** The 2,000 noise columns of round 3 (1,000 per group). Expected: no partial pattern. At most 1% may have one.
If more do, the limit becomes stricter once: 30% instead of 20%. Both results are published. There is no third limit.

**Results of that test: failed twice.** With 20%, 109 of 2,000 noise columns had a partial pattern (5.5%). With 30%, 73 had
one (3.7%). Of those 73 columns, 65 had it only because of the rule for renamed codes: in a column of small random numbers, many
changes agree with some one-to-one list of codes.

**One change after the results.** The limit stays at 30%. The rule for renamed codes is no longer allowed as a partial
pattern. On the same 2,000 columns this leaves 8 (0.4%), but those columns were used to find the change, so this number
proves nothing.

**The deciding test, written before its data exists.** The hidden generator makes new data for both groups with a new
seed, the first 8 hex digits of the commit that contains this text and the code. That gives 2,000 new noise columns. They
are measured once. If at most 1% have a partial pattern, the feature stays. If more do, it is removed from version 0.1.0.
There is no further change either way, and all results are published.

## Second real table

Written on 2026-12-24, before residiff saw the files.

- Table: `stations.csv` from [trainline-eu/stations](https://github.com/trainline-eu/stations), railway stations in Europe.
  Licence: ODbL 1.0. Key: `id`, described there as "internal unique identifier". The columns are separated by semicolons.
- New version: the last one on the main branch, 2026-12-16, commit `d379d236`.
- Old version: the last one at least 90 days older, 2026-09-16, commit `936d193e`.
- If fewer than 100 rows changed, the old version is the last one at least 365 days older instead.
- The counts are compared with a separate script. If rows are explained, up to 50 of them, chosen at random, are checked by
  hand against the raw values.
- The result is published as it is. No rule and no limit is changed after it.

## Known limits of this test

Synthetic data, one table size, no case where two causes hit the same cell, no
rules outside the list. A numeric constant offset has no rule and should stay unexplained.

## Changes

- 2026-12-23, after the freeze of group 1 and before any result of group 2: for `unicode`, the label
  `nfc` applied to `old` and the label `nfd` applied to `new` count as the same answer. If one file is
  composed and the other decomposed, both sentences describe the same data, so no program could tell
  which one was meant. `nfd`/`old` and `nfc`/`new` likewise.
