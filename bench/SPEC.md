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

## Version 0.2.0: two new rules and decimal commas

Written on 2026-12-24, before any code for it. Everything above stays as it is. After this round the project is finished,
whatever the result.

"Row" below means a row whose key appears exactly once in both files. A cell with nothing in it is missing.
A value is what residiff compares: 1.50 and 1.5 are one value.

**Chance.** Both rules use one measure of how unlikely a coincidence is. If something holds in `hits` of `rows` rows, and
would hold in a share `c` of them by chance, then with `r = hits / rows`

`strength = rows * (r * ln(r / c) + (1 - r) * ln((1 - r) / (1 - c)))`

(terms with r = 1 are 0, and c = 0 gives infinity). The chance of seeing this many hits is at most `e^-strength`. The
strength must be at least 10, which is less than 1 in 20,000. If r is not larger than c, the strength is 0.

### Rule `value_replaced`: one value replaced everywhere

A → B, two different values, both not missing. `n` is the number of rows with A in the old file, `h` how many of them
have B in the new file.

It is an **explanation** if all of these hold:

- `h = n`: no row kept A, and none got a third value.
- `h >= 20`.
- Strength of `h` hits in `n` rows is at least 10, where `c` is the share of changed cells among all rows of the column
  whose old value is not A (0 if there is no such row). In a column where nearly everything changes, it means nothing that A
  is gone. *Made stricter before the freeze, see "Changes":* `c` is the larger one of this share and a second number. If at
  least 20 rows have neither A nor B in the old file, that number is the share of changed cells among them. Otherwise it is the number
  of rows that changed from B to A, divided by `n`, at most 1.
- At least 20 of the `h` rows are not explained by another rule. The other rules go first. One exception: if `value_mapping`
  was chosen and all its pairs other than A → B fit fewer than 20 rows together, `value_replaced` takes its place.

It does not have to cover 80% of the column's changes. The other changes stay unexplained. A column can have up to 5 such
explanations. Candidates are the 5 most frequent pairs (old, new) in the sample of at most 2,000 changes.

The report says how many rows had A, and that none kept it. Params: `{"old": "A", "new": "B"}`, both as text.

It is a **partial pattern** if the column has no explanation, `h < n` but `h >= 0.9 * n`, `h >= 20`, `h` is at least 30% of the
column's changes, and the strength is at least 10. Below 90% it is not mentioned at all.

### Rule `copied_column`: the new value was copied from another column

A changed cell in column C is a copy from column S if S holds the same value in both files in that row, this value is not
missing, and it is the new value of C. C and S must have the same type. Key columns are never S.

- It competes with the older rules under the same conditions: at least 20 rows, at least 80% of the column's changes alone
  or together with one other rule, and rules that fit equally well are shown together.
- In addition, the copied values must include at least 10 different ones.
- In addition, strength of `h` copies in all changed cells of C is at least 10. Here `c` is the sum over all values v of
  (share of v among the new values of C) * (share of v among the values of S), in a sample of at most 2,000 changed rows.
- Unchanged rows in which S is not missing and differs from C are shown as "rows it applies to that did not change".
- Candidates are up to 3 columns S per column C, those with most copies, if they fit at least 5% of the changes.
- Below 80% it can be a partial pattern under the existing conditions (30%), and the two additional ones hold as well.

Params: `{"from": "S"}`.

### Decimal commas in CSV files

A **comma number** is an optional minus, a whole part without a leading zero (0 alone is fine), a comma and at least one
digit, at most 36 digits in total. It is **clear** if the comma cannot be a thousands separator: the whole part is 0 or has more than
3 digits, or there are not exactly 3 digits after the comma. `2,50`, `0,125` and `1234,567` are clear, `1,234` is not.

Each column of each CSV file gets one of three answers. Missing cells and words for missing values such as `N/A` are ignored.

- **yes**: every cell is a comma number or an integer, at least 3 are comma numbers, and of the comma numbers at least 3 and at
  least 10% are clear. The column is read as numbers.
- **unclear**: not "yes", but at least 90% of the cells are comma numbers or integers, and at least 3 are comma numbers.
  The column stays text, and the report says so.
- **no**: everything else. As in version 0.1.0, without a word.

Thousands separators are not supported: `1.234,50` is text. Key columns are not touched. The report lists every column
with "yes" or "unclear" in at least one file, in JSON as `schema.decimal_commas`:
`[{"column": "price", "old": "yes", "new": "no"}]`. If `2.50` became `2,50`, the values are equal, so this list
is the only place that shows it.

### Generated data

Command: `python bench/hidden_v2/generate.py --seed N --out DIR`. Output, table size, keys, file types and shuffling are as in
"Generator command" above, but there is no `--group`. The generator is written from this file in a separate session. Its author reads no file in
`crates/`, `bench/hidden/`, `bench/dev/` and `bench/results/`. The author of the rules does not open it before the freeze.

**250 instances of `value_replaced`.** Text codes, words, integers and dates. B is new in about half of the columns and already
exists in the old file in the others. No other value of the column is replaced as a whole.

| case | instances | definition |
|---|---|---|
| `easy` | 130 | 60 to 1,500 rows have A, all get B, nothing else changes |
| `few_rows` | 30 | 25 to 40 rows have A |
| `other_changes` | 50 | also, 10 rows to 40% of the rows without A change at random |
| `missing_values` | 20 | 10 to 40% missing on both sides, and 1 to 3% of the rows without A become missing or stop being missing |
| `lookalike` | 20 | B is A in upper or lower case, without accents, or without spaces at the edges |

**250 instances of `copied_column`.** Text, integers, numbers with decimals and dates. S has at least 50 different values in the affected rows.
In half of the instances C was missing before, in the others it had another value.

| case | instances | definition |
|---|---|---|
| `easy` | 130 | 60 to 1,500 rows, all changes are copies |
| `few_rows` | 30 | 25 to 60 rows |
| `partial` | 30 | only 10 to 60% of the rows in which the rule could apply |
| `other_changes` | 40 | 5 to 15% of the changes are something else at random |
| `lookalike` | 20 | a second column of the same type also fits. In 10 (`separable: false`) it is equal to S in every affected row, in 10 (`separable: true`) it differs in 10 to 30% of them |

**Columns that must not be explained:**

- `near_miss`, 100: as `value_replaced`, but 1 to 10 of the rows with A keep it or get a third value.
- `chance_copy`, 100: C changes at random, and equals a column S by chance in at least 30% of the changes, because both have few
  different values (2 to 8). In at least 30 of them one value is so common that it is more than 80%.
- `noise`, 2,000: 500 each of numbers, timestamps, text, and small integers or codes, changed at random as described for the noise
  columns above. At least 100 have only two different codes, in at least 100 one value holds 50 to 95% of the rows, and
  in at least 200 every row changes.

**350 columns for decimal commas**, in CSV files only. Their label has one more field, `"decimal_comma": {"old": "yes", "new": "no"}`:

- `comma_clear`, 200: in 100 both files use commas, and in 50 of these every number is multiplied by -1 in the new file
  (planted `sign_flip`). In the other 100 only one of the files uses commas and all numbers are the same, so no change may be reported.
  1, 2, 4 or mixed decimals; if 3, at least 20% of the values are below 1 or from 1,000 on. Some have integers, missing cells or `N/A`.
- `comma_unclear`, 75: every comma number has 1 to 3 digits, the first not 0, and then exactly 3 decimals.
- `comma_no`, 75: lists such as `4,17,3` (at least 20% of the cells with two or more commas), numbers with a unit, `2.50` and `2,50` mixed in
  one column, dates such as `12,05,2026`. At least 20% of the cells do not fit the format.

Label file as above, one entry per value column, `case` as named here. Every other column is `unchanged`.

### Limits

Scoring as above. Ambiguous answers are never correct.

| | limit |
|---|---|
| `value_replaced`, `copied_column`: precision, recall, each | at least 95%, at least 90% |
| decimal commas, recall: `comma_clear` columns with the right answer for both files and the right changes | at least 90% |
| decimal commas, precision: columns with a "yes" that are labelled so | at least 95% |
| `comma_unclear` columns reported as unclear | at least 90% |
| noise columns with an explanation, from any rule | at most 1% |
| noise columns with a partial pattern, from any rule | at most 1% |
| `near_miss` and `chance_copy` columns with an explanation, each | at most 1 of 100 |

**Freeze and rounds.** The code is frozen in a commit, and the seed is the first 8 hex digits of its hash. One round, plus at most one round after
fixing bugs, with a new seed. A bug is code that does not do what this section says; limits do not change. A
rule that still fails a limit is removed. Every round is published.

### Results from before

All 1,145 file pairs of the three hidden rounds and the 383 pairs of the test of partial patterns are compared with version 0.1.0. A result may
differ only where a new rule explains something or is shown as a partial pattern, or where a decimal comma was read. Every difference is
listed in `bench/results/`.

`airports.csv` and `stations.csv` are run again as **known data**: these rules were designed after seeing them, so the new
numbers prove nothing.

### Two new real tables

Chosen on 2026-12-24 by name, licence and dates only. Nobody has looked at the changes. For both: the newest version, and the newest one at
least 90 days older. If fewer than 100 rows changed, the newest one at least 365 days older instead.

| | genes | research organisations |
|---|---|---|
| source | HUGO Gene Nomenclature Committee, [archive](https://www.genenames.org/download/archive/), quarterly complete set, TSV | [Research Organization Registry](https://doi.org/10.5281/zenodo.6347574), data dump, the CSV file in it |
| licence | CC0 | CC0 |
| key | `hgnc_id` | `id` |
| old | 2026-07-07 | v2.12, 2026-08-25 |
| new | 2026-10-06 | v2.17, 2026-12-14 |

They are run once, after the last round, with the frozen program. The counts are compared with a separate script. 50 explained rows per
table, chosen at random, or all if there are fewer, are checked by hand against the raw values. The results are published as they are, and nothing is
changed afterwards.

## Known limits of this test

Synthetic data, one table size, no case where two causes hit the same cell, no
rules outside the list. A numeric constant offset has no rule and should stay unexplained.

## Changes

- 2026-12-23, after the freeze of group 1 and before any result of group 2: for `unicode`, the label
  `nfc` applied to `old` and the label `nfd` applied to `new` count as the same answer. If one file is
  composed and the other decomposed, both sentences describe the same data, so no program could tell
  which one was meant. `nfd`/`old` and `nfc`/`new` likewise.
- 2026-12-24, before the freeze of version 0.2.0 and before any hidden data for it existed: `c` for `value_replaced` became
  stricter. The development data of the rules' author had columns in which 90% of the cells hold the same value B and cells are
  drawn again at random. There, all 20 to 40 rows with a rare A get B by chance, while most B stay B, so the first formula saw
  few changes and called it systematic (2 of 100 columns). No limit was changed.
