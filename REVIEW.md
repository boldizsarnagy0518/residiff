# Review guide

For reviewing the code for the first time. About 5,700 lines of Rust, of which about a fifth are tests.

## Eight files, in this order

1. `crates/residiff/src/diff.rs`: the whole comparison from start to end. Read `compare` first, then only the comments above each pass.
2. `crates/residiff/src/value.rs`: what one cell is, how CSV text gets a type, when two values are the same.
3. `crates/residiff/src/partition.rs`: how two files are split into small parts on disk. This is why files may be larger than memory.
4. `crates/residiff/src/join.rs`: rows with the same key meet here, one part per thread. Every pass over the data uses it.
5. `crates/residiff/src/rules/mod.rs`: the `Rule` trait. Every rule answers the same questions.
6. `crates/residiff/src/rules/sign_flip.rs`: the smallest rule, 49 lines. Then the largest one, `time_shift.rs`, as far as you like.
7. `crates/residiff/src/choose.rs`: decides what is reported. The most important file to doubt.
8. `crates/residiff/tests/properties.rs`: what must hold for any two tables.

`bench/SPEC.md` was written before the rules and says what "correct" means. `RESULTS.md` has all scores.

## The five hardest decisions

**1. Split both files by key into temporary files.**
Reading each file once and writing it into up to 128 parts keeps memory small, whatever the row order.
*Alternatives:* sorting both files (slower, more code); building on DuckDB or Polars (faster, but a large dependency, and the rules would have to be written as queries).
*Price:* free disk space about as large as the uncompressed data, and a slower start than an engine that stays in memory.

**2. Suggest rules from a sample, test them on every row.**
2,000 changes per column are enough to suggest "+1 hour". The counts in the report come from all rows, never from the sample.
*Alternatives:* judging by the sample alone (faster, but the counterexamples you need are the rare rows it misses); trying a fixed list of parameters (misses a factor such as 1.0837).
*Price:* a cause behind fewer than about 5% of a column's changes is not suggested.

**3. Compare all rules with one number instead of taking the first that fits.**
`choose.rs` asks how surprising the files would be if a rule were true. Unexplained changes and rows that should have changed but did not both add surprise. Rules within 3 points of the best are shown together.
*Alternatives:* a fixed order of checks, where the first above 95% wins. That is easier to explain, but it hides that a second rule fits just as well.
*Price:* the constants (7, 10 and 3) are judgement, tuned on development data. The hidden test shows that they work there, not that they are right for your data.

**4. Numbers are exact decimals, not floating point.**
1.50 equals 1.5, but 0.1 and 0.10000000149 differ. Otherwise the 32-bit rule and the rounding rule would have nothing to see.
*Alternatives:* `f64` with a tolerance (faster, hides small real changes); a decimal library (one more dependency for under 100 lines).
*Price:* no tolerance option. A harmless difference in the last digit counts as a change.

**5. Say when daylight saving cannot be told from a constant shift.**
If all rows lie in one season, both are shown. The first version also did this for countries that had no summer time in the years of the data, such as Egypt from 2015 to 2022. That was true and useless, and it failed the first hidden round.
*Alternatives:* always prefer the constant shift (simple, and wrong for UTC conversions seen only in summer); let the user name a time zone (exact, but the point is not to know it yet).
*Price:* seven regions are built in. Another region's clock changes are matched only as far as they agree with one of these.

## Three small changes for you

Each is small enough for one sitting, and each touches a different part. Write the test first.

**1. Show the unexplained share.** The report says `42 remain unexplained`. Make it `42 remain unexplained (0.6%)`.
Look at `report.rs`, where the line is written, and at the function there that already formats shares. Decide what to print for 1 row in a million, and for no changed rows.

**2. One more word for a missing value.** Many European tables write `n.a.` with dots. Teach `is_missing_word` in `value.rs` to accept it.
A number column with a few `n.a.` cells should then stay a number column. `words_for_missing_values_do_not_turn_numbers_into_text` in `tests/files.rs` shows how to test that.

**3. CSV files with semicolons.** Hungarian and German Excel write them, and residiff cannot read them yet. Add `--delimiter ";"`.
The path is `main.rs` → `Options` in `diff.rs` → `Table::open` and `Format` in `input.rs`. Decide what should happen if the option is given for a Parquet file. Guessing the delimiter is the tempting alternative; think about a file where the guess is wrong.
