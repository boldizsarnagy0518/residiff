//! The comparison from start to end. Read this file first to see how the parts work together.
//!
//! 1. Open both files and match their columns.
//! 2. Split both files into small parts on disk ([`crate::partition`]).
//! 3. First pass: count, and keep a sample of the changes in each column.
//! 4. Suggest rules from the samples ([`crate::rules`]).
//! 5. Second pass: test every suggested rule on every row, then choose ([`crate::choose`]).
//! 6. Third pass: find the rows that remain unexplained, and examples for each explanation and each
//!    partial pattern.

use std::cmp::Ordering;
use std::collections::BTreeMap;
use std::path::Path;

use xxhash_rust::xxh3::{xxh3_64, xxh3_64_with_seed};

use crate::choose::{
    MAX_RULES, Needs, TestCounts, Tied, add_replaced_values, bit, choose, partial_patterns,
};
use crate::error::{Error, Result};
use crate::input::Table;
use crate::join::{Pass, run};
use crate::partition::{Partitions, Selection, decode_key, encode, partition};
use crate::report::{
    CellChange, ColumnReport, CommaColumn, Explanation, FORMAT_VERSION, PartialPattern, Reading,
    RepeatedKeys, Report, RowCounts, RowExample, SchemaReport, TypeChange, cell_text,
};
use crate::rules::copied_column::{self, Agreement, CopiedColumn, Suspect};
use crate::rules::{Change, Rule, Sampled, propose, swapped_columns};
use crate::value::{DecimalComma, Value};

/// Rules are suggested from at most this many changes per column.
const SAMPLE_SIZE: usize = 2_000;

/// Settings of a comparison. None of them changes what counts as a difference.
#[derive(Debug, Clone)]
pub struct Options {
    /// How many example rows to keep of each kind.
    pub examples: usize,
    /// Memory for the rows being compared, in megabytes. A guideline, not an exact limit.
    pub memory_mb: u64,
    /// The character between the columns of the CSV files. `None`: comma or semicolon, found out for each
    /// file, and tab for .tsv.
    pub delimiter: Option<char>,
}

impl Default for Options {
    fn default() -> Self {
        Options {
            examples: 5,
            memory_mb: 1024,
            delimiter: None,
        }
    }
}

/// Compares two CSV or Parquet files. Rows are matched by the `key` columns.
pub fn compare(old: &Path, new: &Path, key: &[String], options: &Options) -> Result<Report> {
    let old = Table::open(old, options.delimiter)?;
    let new = Table::open(new, options.delimiter)?;
    let layout = Layout::new(&old, &new, key)?;

    let threads = std::thread::available_parallelism().map_or(4, |n| n.get().min(8));
    // Every thread holds one part in memory. The lookup table needs about as much
    // memory as the rows themselves, hence the factor of 2.
    let part_limit = options.memory_mb * (1 << 20) / (threads as u64 * 2);
    let partitions = partition(&layout.old, &layout.new, part_limit)?;
    let column_count = partitions.types.len();

    // First pass: counts and samples.
    let mut counts = Counts::new(column_count, options.examples);
    for part in run(&partitions, threads, &vec![true; column_count], || {
        Counts::new(column_count, options.examples)
    })? {
        counts.merge(part);
    }

    // Suggest rules, then test them in the second pass. Columns without suggestions are skipped.
    let rules = suggest_rules(&layout.names, &partitions, threads, &counts)?;
    let chosen = choose_rules(&partitions, threads, &rules)?;

    // Third pass: which rows remain unexplained?
    let mut findings = Findings::new(&rules, &chosen, options.examples);
    if counts.changed_rows > 0 {
        let changed = counts.changed.iter().map(|&changed| changed > 0).collect();
        let wanted = with_sources(changed, &rules);
        for part in run(&partitions, threads, &wanted, || {
            Findings::new(&rules, &chosen, options.examples)
        })? {
            findings.merge(part);
        }
    }
    Ok(build_report(
        &old,
        &new,
        key,
        &layout,
        &partitions,
        counts,
        findings,
    ))
}

// --- Step 1: which columns to compare ---

struct Layout<'a> {
    old: Selection<'a>,
    new: Selection<'a>,
    names: Vec<String>,
    schema: SchemaReport,
}

impl<'a> Layout<'a> {
    fn new(old: &'a Table, new: &'a Table, key: &[String]) -> Result<Self> {
        if key.is_empty() {
            return Err(Error::NoKey);
        }
        let mut layout = Layout {
            old: Selection {
                table: old,
                keys: key_positions(old, key)?,
                compared: Vec::new(),
            },
            new: Selection {
                table: new,
                keys: key_positions(new, key)?,
                compared: Vec::new(),
            },
            names: Vec::new(),
            schema: SchemaReport::default(),
        };
        for (i, column) in old.columns.iter().enumerate() {
            let Some(j) = new.position(&column.name) else {
                layout.schema.only_in_old.push(column.name.clone());
                continue;
            };
            if key.contains(&column.name) {
                continue;
            }
            if column.supported && new.columns[j].supported {
                layout.names.push(column.name.clone());
                layout.old.compared.push(i);
                layout.new.compared.push(j);
            } else {
                layout.schema.not_compared.push(column.name.clone());
            }
        }
        for column in &new.columns {
            if old.position(&column.name).is_none() {
                layout.schema.only_in_new.push(column.name.clone());
            }
        }
        Ok(layout)
    }
}

fn key_positions(table: &Table, key: &[String]) -> Result<Vec<usize>> {
    key.iter()
        .map(|name| {
            let position = table.position(name).ok_or_else(|| Error::MissingKey {
                path: table.path.clone(),
                column: name.clone(),
                available: table
                    .columns
                    .iter()
                    .map(|c| c.name.as_str())
                    .collect::<Vec<_>>()
                    .join(", "),
            })?;
            let column = &table.columns[position];
            if !column.supported {
                return Err(Error::UnsupportedKey {
                    path: table.path.clone(),
                    column: name.clone(),
                    type_name: column.type_name.clone(),
                });
            }
            Ok(position)
        })
        .collect()
}

// --- Keeping a few items out of many, always the same ones ---

/// Keeps the `limit` items with the smallest keys. The result does not depend on the order in
/// which items arrive, so the row order of the files and the timing of threads do not matter.
struct Smallest<K: Ord, T> {
    limit: usize,
    items: BTreeMap<K, T>,
}

impl<K: Ord, T> Smallest<K, T> {
    fn new(limit: usize) -> Self {
        Smallest {
            limit,
            items: BTreeMap::new(),
        }
    }

    /// `item` is a function, so that nothing is copied for keys that are not kept.
    fn offer(&mut self, key: K, item: impl FnOnce() -> T) {
        let full = self.items.len() >= self.limit;
        if full
            && self
                .items
                .last_key_value()
                .is_none_or(|(last, _)| key >= *last)
        {
            return;
        }
        self.items.insert(key, item());
        if self.items.len() > self.limit {
            self.items.pop_last();
        }
    }

    fn merge(&mut self, other: Self) {
        for (key, item) in other.items {
            self.offer(key, || item);
        }
    }
}

/// A row key that can be sorted, so that examples start with the smallest key.
struct SortedKey(Vec<Value>);

impl SortedKey {
    fn new(bytes: &[u8]) -> Self {
        SortedKey(decode_key(bytes))
    }

    fn texts(&self) -> Vec<String> {
        self.0.iter().map(Value::to_string).collect()
    }
}

impl Ord for SortedKey {
    fn cmp(&self, other: &Self) -> Ordering {
        self.0
            .iter()
            .zip(&other.0)
            .map(|(a, b)| a.order(b))
            .find(|order| order.is_ne())
            .unwrap_or(Ordering::Equal)
    }
}

impl PartialOrd for SortedKey {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

impl PartialEq for SortedKey {
    fn eq(&self, other: &Self) -> bool {
        self.cmp(other).is_eq()
    }
}

impl Eq for SortedKey {}

// --- First pass ---

struct Counts {
    matched_rows: u64,
    changed_rows: u64,
    added: u64,
    removed: u64,
    repeated: RepeatedKeys,
    repeated_rows_old: u64,
    repeated_rows_new: u64,
    repeated_examples: Smallest<SortedKey, ()>,
    added_examples: Smallest<SortedKey, ()>,
    removed_examples: Smallest<SortedKey, ()>,
    /// Changes per column.
    changed: Vec<u64>,
    /// A random but repeatable sample of the changes per column: those with the smallest key hash.
    samples: Vec<Smallest<u64, Sampled>>,
}

impl Counts {
    fn new(columns: usize, examples: usize) -> Self {
        Counts {
            matched_rows: 0,
            changed_rows: 0,
            added: 0,
            removed: 0,
            repeated: RepeatedKeys::default(),
            repeated_rows_old: 0,
            repeated_rows_new: 0,
            repeated_examples: Smallest::new(examples),
            added_examples: Smallest::new(examples),
            removed_examples: Smallest::new(examples),
            changed: vec![0; columns],
            samples: (0..columns).map(|_| Smallest::new(SAMPLE_SIZE)).collect(),
        }
    }

    fn merge(&mut self, other: Counts) {
        self.matched_rows += other.matched_rows;
        self.changed_rows += other.changed_rows;
        self.added += other.added;
        self.removed += other.removed;
        self.repeated.in_old += other.repeated.in_old;
        self.repeated.in_new += other.repeated.in_new;
        self.repeated.different += other.repeated.different;
        self.repeated_rows_old += other.repeated_rows_old;
        self.repeated_rows_new += other.repeated_rows_new;
        self.repeated_examples.merge(other.repeated_examples);
        self.added_examples.merge(other.added_examples);
        self.removed_examples.merge(other.removed_examples);
        for (mine, theirs) in self.changed.iter_mut().zip(other.changed) {
            *mine += theirs;
        }
        for (mine, theirs) in self.samples.iter_mut().zip(other.samples) {
            mine.merge(theirs);
        }
    }
}

/// Decides which rows are in the samples: always the same ones, whatever the order of the rows.
fn sample_hash(key: &[u8]) -> u64 {
    xxh3_64_with_seed(key, 1)
}

impl Pass for Counts {
    fn only_in_old(&mut self, key: &[u8]) {
        self.removed += 1;
        self.removed_examples.offer(SortedKey::new(key), || ());
    }

    fn only_in_new(&mut self, key: &[u8]) {
        self.added += 1;
        self.added_examples.offer(SortedKey::new(key), || ());
    }

    fn repeated(&mut self, key: &[u8], old_rows: u64, new_rows: u64, differs: bool) {
        self.repeated.in_old += u64::from(old_rows > 1);
        self.repeated.in_new += u64::from(new_rows > 1);
        self.repeated.different += u64::from(differs);
        self.repeated_rows_old += old_rows;
        self.repeated_rows_new += new_rows;
        self.repeated_examples.offer(SortedKey::new(key), || ());
    }

    fn matched(&mut self, key: &[u8], old: &[Value], new: &[Value], identical: bool) {
        self.matched_rows += 1;
        if identical {
            return;
        }
        let hash = sample_hash(key);
        let mut row_changed = false;
        for (column, (a, b)) in old.iter().zip(new).enumerate() {
            if !a.same_as(b) {
                row_changed = true;
                self.changed[column] += 1;
                self.samples[column].offer(hash, || Sampled {
                    change: (a.clone(), b.clone()),
                    sources: copied_column::sources(column, old, new),
                });
            }
        }
        self.changed_rows += u64::from(row_changed);
    }
}

// --- Second pass ---

/// One list of rules per column.
fn suggest_rules(
    names: &[String],
    partitions: &Partitions,
    threads: usize,
    counts: &Counts,
) -> Result<Vec<Vec<Box<dyn Rule>>>> {
    let mut rules: Vec<Vec<Box<dyn Rule>>> = partitions
        .types
        .iter()
        .zip(&counts.samples)
        .map(|(column_type, sample)| {
            let changes = sample.items.values().map(|sampled| sampled.change.clone());
            propose(*column_type, &changes.collect::<Vec<Change>>())
        })
        .collect();
    let samples: Vec<_> = counts.samples.iter().map(|sample| &sample.items).collect();
    for (column, rule) in swapped_columns::propose(names, &partitions.types, &samples) {
        rules[column].push(rule);
    }
    let suspects = copied_column::suspects(&partitions.types, &samples);
    let agreements = count_agreements(partitions, threads, &samples, &suspects)?;
    for (suspect, agreement) in suspects.iter().zip(&agreements) {
        let source = suspect.source;
        let rule = CopiedColumn::new(source, &names[source], agreement);
        rules[suspect.column].push(Box::new(rule));
    }
    for rules in &mut rules {
        rules.truncate(MAX_RULES);
    }
    Ok(rules)
}

/// An extra pass, needed only if some values look like copies from another column: how often would the
/// two columns agree by chance? The answer comes from the rows in the sample of the changed column.
fn count_agreements(
    partitions: &Partitions,
    threads: usize,
    samples: &[&BTreeMap<u64, Sampled>],
    suspects: &[Suspect],
) -> Result<Vec<Agreement>> {
    let new_counts = || AgreementCounts {
        samples,
        suspects,
        agreements: suspects.iter().map(|_| Agreement::default()).collect(),
    };
    let mut total = new_counts();
    if !suspects.is_empty() {
        let mut wanted = vec![false; samples.len()];
        for suspect in suspects {
            wanted[suspect.column] = true;
            wanted[suspect.source] = true;
        }
        for part in run(partitions, threads, &wanted, new_counts)? {
            for (mine, theirs) in total.agreements.iter_mut().zip(part.agreements) {
                mine.merge(theirs);
            }
        }
    }
    Ok(total.agreements)
}

struct AgreementCounts<'a> {
    samples: &'a [&'a BTreeMap<u64, Sampled>],
    suspects: &'a [Suspect],
    /// One per suspect.
    agreements: Vec<Agreement>,
}

impl Pass for AgreementCounts<'_> {
    fn matched(&mut self, key: &[u8], _old: &[Value], new: &[Value], identical: bool) {
        if identical {
            return;
        }
        let hash = sample_hash(key);
        for (suspect, agreement) in self.suspects.iter().zip(&mut self.agreements) {
            if self.samples[suspect.column].contains_key(&hash) {
                agreement.add(&new[suspect.column], &new[suspect.source]);
            }
        }
    }
}

/// Adds the columns that some rule has to read in another column's place.
fn with_sources(mut wanted: Vec<bool>, rules: &[Vec<Box<dyn Rule>>]) -> Vec<bool> {
    for source in rules.iter().flatten().filter_map(|r| r.source_column()) {
        wanted[source] = true;
    }
    wanted
}

/// The decision for one column. Partial patterns are looked for only if there is no explanation.
#[derive(Clone, Default)]
struct Choice {
    explanations: Vec<Tied>,
    partial: Vec<Tied>,
    /// For each rule about one value: how many rows had this value in the old file.
    rows_with_value: Vec<Option<u64>>,
}

/// Tests all suggested rules on every row and chooses the best for each column.
fn choose_rules(
    partitions: &Partitions,
    threads: usize,
    rules: &[Vec<Box<dyn Rule>>],
) -> Result<Vec<Choice>> {
    let wanted: Vec<bool> = rules.iter().map(|rules| !rules.is_empty()).collect();
    if !wanted.contains(&true) {
        return Ok(vec![Choice::default(); rules.len()]);
    }
    let wanted = with_sources(wanted, rules);
    let new_tests = || RuleTests {
        rules,
        counts: rules.iter().map(|r| TestCounts::new(r.len())).collect(),
        buffer: Vec::new(),
    };
    let mut total = new_tests();
    for part in run(partitions, threads, &wanted, new_tests)? {
        for (mine, theirs) in total.counts.iter_mut().zip(part.counts) {
            mine.merge(theirs);
        }
    }
    Ok(rules
        .iter()
        .zip(&total.counts)
        .map(|(rules, counts)| {
            let needs: Vec<Needs> = rules
                .iter()
                .map(|rule| Needs {
                    distinct: rule.min_distinct(),
                    cost: rule.cost(),
                    chance: rule.chance(),
                    one_value: rule.replaced_value().is_some(),
                })
                .collect();
            let mut explanations = choose(counts, &needs);
            add_replaced_values(counts, &needs, &mut explanations);
            let partial = if explanations.is_empty() {
                partial_patterns(counts, &needs)
            } else {
                Vec::new()
            };
            let rows_with_value = needs
                .iter()
                .enumerate()
                .map(|(r, needs)| needs.one_value.then(|| counts.values[r].with_a))
                .collect();
            Choice {
                explanations,
                partial,
                rows_with_value,
            }
        })
        .collect())
}

/// `'a` is the lifetime of the rule lists: every thread borrows the same rules, and `compare` keeps
/// them alive until all passes are done.
struct RuleTests<'a> {
    rules: &'a [Vec<Box<dyn Rule>>],
    counts: Vec<TestCounts>,
    buffer: Vec<u8>,
}

impl Pass for RuleTests<'_> {
    fn matched(&mut self, _key: &[u8], old: &[Value], new: &[Value], _identical: bool) {
        for (column, rules) in self.rules.iter().enumerate() {
            if rules.is_empty() {
                continue;
            }
            let (a, b) = (&old[column], &new[column]);
            let counts = &mut self.counts[column];
            let mut set = 0;
            for (values, rule) in counts.values.iter_mut().zip(rules) {
                if let Some(pair) = rule.replaced_value() {
                    values.add(pair, a, b);
                }
            }
            if a.same_as(b) {
                for (i, rule) in rules.iter().enumerate() {
                    if rule.expects_change_in_row(column, old) {
                        set |= bit(i);
                    }
                }
                *counts.unchanged.entry(set).or_default() += 1;
                continue;
            }
            for (i, rule) in rules.iter().enumerate() {
                if !rule.explains_in_row(column, old, new) {
                    continue;
                }
                set |= bit(i);
                if counts.distinct[i].len() < rule.min_distinct() {
                    self.buffer.clear();
                    if !rule.counts_new_values() {
                        encode(a, &mut self.buffer);
                    }
                    encode(b, &mut self.buffer);
                    counts.distinct[i].insert(xxh3_64(&self.buffer));
                }
            }
            *counts.changed.entry(set).or_default() += 1;
        }
    }
}

// --- Third pass ---

/// What the third pass collects for one explanation or one partial pattern.
struct Evidence {
    /// Changes that it fits.
    fits: u64,
    not_changed: u64,
    examples: Smallest<SortedKey, Change>,
    counterexamples: Smallest<SortedKey, Change>,
}

struct Findings<'a> {
    rules: &'a [Vec<Box<dyn Rule>>],
    chosen: &'a [Choice],
    /// Per column, one entry per explanation.
    evidence: Vec<Vec<Evidence>>,
    /// Per column, one entry per partial pattern.
    partial: Vec<Vec<Evidence>>,
    unexplained: Vec<u64>,
    unexplained_rows: u64,
    unexplained_examples: Smallest<SortedKey, Vec<(usize, Change)>>,
}

/// Examples per explanation. The number the user can choose applies to unexplained rows.
const EVIDENCE_EXAMPLES: usize = 2;

impl Evidence {
    /// One empty entry for each item of `found`.
    fn empty(found: &[Tied]) -> Vec<Evidence> {
        let empty = |_: &Tied| Evidence {
            fits: 0,
            not_changed: 0,
            examples: Smallest::new(EVIDENCE_EXAMPLES),
            counterexamples: Smallest::new(EVIDENCE_EXAMPLES),
        };
        found.iter().map(empty).collect()
    }

    fn merge(&mut self, other: Evidence) {
        self.fits += other.fits;
        self.not_changed += other.not_changed;
        self.examples.merge(other.examples);
        self.counterexamples.merge(other.counterexamples);
    }
}

impl<'a> Findings<'a> {
    fn new(rules: &'a [Vec<Box<dyn Rule>>], chosen: &'a [Choice], examples: usize) -> Self {
        Findings {
            rules,
            chosen,
            evidence: chosen
                .iter()
                .map(|choice| Evidence::empty(&choice.explanations))
                .collect(),
            partial: chosen
                .iter()
                .map(|choice| Evidence::empty(&choice.partial))
                .collect(),
            unexplained: vec![0; chosen.len()],
            unexplained_rows: 0,
            unexplained_examples: Smallest::new(examples),
        }
    }

    fn merge(&mut self, other: Findings) {
        let mine = self.evidence.iter_mut().chain(&mut self.partial);
        let theirs = other.evidence.into_iter().chain(other.partial);
        for (mine, theirs) in mine.zip(theirs) {
            for (mine, theirs) in mine.iter_mut().zip(theirs) {
                mine.merge(theirs);
            }
        }
        for (mine, theirs) in self.unexplained.iter_mut().zip(other.unexplained) {
            *mine += theirs;
        }
        self.unexplained_rows += other.unexplained_rows;
        self.unexplained_examples.merge(other.unexplained_examples);
    }
}

impl Pass for Findings<'_> {
    fn matched(&mut self, key: &[u8], old: &[Value], new: &[Value], identical: bool) {
        let mut unexplained = Vec::new();
        for (column, choice) in self.chosen.iter().enumerate() {
            let explanations = &choice.explanations;
            if identical && explanations.is_empty() && choice.partial.is_empty() {
                continue;
            }
            let (a, b) = (&old[column], &new[column]);
            let change = || (a.clone(), b.clone());

            // Partial patterns only collect numbers and examples. They have no effect on what follows.
            for (tied, evidence) in choice.partial.iter().zip(&mut self.partial[column]) {
                let rule = &self.rules[column][tied[0]];
                if a.same_as(b) {
                    evidence.not_changed += u64::from(rule.expects_change_in_row(column, old));
                } else if rule.explains_in_row(column, old, new) {
                    evidence.fits += 1;
                    evidence.examples.offer(SortedKey::new(key), change);
                }
            }

            let evidence = &mut self.evidence[column];
            // The first of several equally good rules stands for the explanation.
            let rules = explanations.iter().map(|tied| &self.rules[column][tied[0]]);
            if a.same_as(b) {
                for (rule, evidence) in rules.zip(evidence) {
                    if rule.expects_change_in_row(column, old) {
                        evidence.not_changed += 1;
                        evidence.counterexamples.offer(SortedKey::new(key), change);
                    }
                }
                continue;
            }
            match rules
                .zip(evidence)
                .find(|(rule, _)| rule.explains_in_row(column, old, new))
            {
                Some((_, evidence)) => {
                    evidence.fits += 1;
                    evidence.examples.offer(SortedKey::new(key), change);
                }
                None => {
                    self.unexplained[column] += 1;
                    unexplained.push((column, change()));
                }
            }
        }
        if !unexplained.is_empty() {
            self.unexplained_rows += 1;
            self.unexplained_examples
                .offer(SortedKey::new(key), || unexplained);
        }
    }
}

// --- The report ---

fn build_report(
    old: &Table,
    new: &Table,
    key: &[String],
    layout: &Layout,
    partitions: &Partitions,
    counts: Counts,
    findings: Findings,
) -> Report {
    let names = &layout.names;
    let row_example = |key: SortedKey, changes: Vec<(usize, Change)>| RowExample {
        key: key.texts(),
        changes: changes
            .into_iter()
            .map(|(column, (old, new))| CellChange {
                column: names[column].clone(),
                old: cell_text(&old),
                new: cell_text(&new),
            })
            .collect(),
    };
    let keys = |examples: Smallest<SortedKey, ()>| -> Vec<Vec<String>> {
        examples.items.into_keys().map(|key| key.texts()).collect()
    };

    let mut columns = Vec::new();
    let found = findings.evidence.into_iter().zip(findings.partial);
    for (column, (evidence, partial)) in found.enumerate() {
        let changed = counts.changed[column];
        if changed == 0 {
            continue;
        }
        let to_examples = |examples: Smallest<SortedKey, Change>| -> Vec<RowExample> {
            examples
                .items
                .into_iter()
                .map(|(key, change)| row_example(key, vec![(column, change)]))
                .collect()
        };
        let rows_with_value = |tied: &Tied| findings.chosen[column].rows_with_value[tied[0]];
        let partial_patterns = findings.chosen[column]
            .partial
            .iter()
            .zip(partial)
            .map(|(tied, evidence)| PartialPattern {
                readings: readings(&findings.rules[column], tied),
                fits: evidence.fits,
                share: evidence.fits as f64 / changed as f64,
                not_changed: evidence.not_changed,
                rows_with_old_value: rows_with_value(tied),
                examples: to_examples(evidence.examples),
            })
            .collect();
        let explanations = findings.chosen[column]
            .explanations
            .iter()
            .zip(evidence)
            .map(|(tied, evidence)| Explanation {
                readings: readings(&findings.rules[column], tied),
                explained: evidence.fits,
                coverage: evidence.fits as f64 / changed as f64,
                not_changed: evidence.not_changed,
                rows_with_old_value: rows_with_value(tied),
                examples: to_examples(evidence.examples),
                counterexamples: to_examples(evidence.counterexamples),
            })
            .collect();
        columns.push(ColumnReport {
            name: names[column].clone(),
            column_type: partitions.types[column].name(),
            changed,
            unexplained: findings.unexplained[column],
            explanations,
            partial_patterns,
        });
    }

    Report {
        format_version: FORMAT_VERSION,
        old: old.path.clone(),
        new: new.path.clone(),
        key: key.to_vec(),
        rows: RowCounts {
            old: counts.matched_rows + counts.removed + counts.repeated_rows_old,
            new: counts.matched_rows + counts.added + counts.repeated_rows_new,
            changed: counts.changed_rows,
            unexplained: findings.unexplained_rows,
            added: counts.added,
            removed: counts.removed,
        },
        repeated_keys: RepeatedKeys {
            examples: keys(counts.repeated_examples),
            ..counts.repeated
        },
        unexplained_examples: findings
            .unexplained_examples
            .items
            .into_iter()
            .map(|(key, changes)| row_example(key, changes))
            .collect(),
        added_examples: keys(counts.added_examples),
        removed_examples: keys(counts.removed_examples),
        columns,
        schema: SchemaReport {
            type_changes: type_changes(layout, partitions),
            decimal_commas: decimal_commas(names, partitions),
            only_in_old: layout.schema.only_in_old.clone(),
            only_in_new: layout.schema.only_in_new.clone(),
            not_compared: layout.schema.not_compared.clone(),
        },
    }
}

/// Turns tied rules into readings. Rules that differ only in a variant become one reading.
fn readings(rules: &[Box<dyn Rule>], tied: &[usize]) -> Vec<Reading> {
    let mut readings: Vec<Reading> = Vec::new();
    for &i in tied {
        let rule = &rules[i];
        let params = rule.params();
        let same = readings
            .iter_mut()
            .find(|r| r.rule == rule.name() && r.params == params);
        let variant = rule.variant().map(str::to_string);
        match same {
            Some(reading) => reading.variants.extend(variant),
            None => readings.push(Reading {
                rule: rule.name(),
                params,
                variants: variant.into_iter().collect(),
                description: rule.describe(),
            }),
        }
    }
    // "+1 hour in summer, unknown otherwise" replaces "+1 hour in summer, none otherwise": if both fit
    // equally well, there was no row to support the more specific claim.
    let less_specific: Vec<Reading> = readings.clone();
    readings.retain(|r| !less_specific.iter().any(|other| leaves_open(other, r)));
    readings
}

/// True if `open` makes the same claim as `specific`, but says `null` where `specific` has a value.
fn leaves_open(open: &Reading, specific: &Reading) -> bool {
    let (Some(a), Some(b)) = (open.params.as_object(), specific.params.as_object()) else {
        return false;
    };
    open.rule == specific.rule
        && open.params != specific.params
        && a.len() == b.len()
        && a.iter()
            .all(|(name, value)| value.is_null() || b.get(name) == Some(value))
}

fn decimal_commas(names: &[String], partitions: &Partitions) -> Vec<CommaColumn> {
    let files = partitions.old_found.iter().zip(&partitions.new_found);
    names
        .iter()
        .zip(files)
        .map(|(name, (old, new))| (name, old.decimal_comma, new.decimal_comma))
        .filter(|(_, old, new)| (*old, *new) != (DecimalComma::No, DecimalComma::No))
        .map(|(name, old, new)| CommaColumn {
            column: name.clone(),
            old: old.name(),
            new: new.name(),
        })
        .collect()
}

fn type_changes(layout: &Layout, partitions: &Partitions) -> Vec<TypeChange> {
    let mut changes = Vec::new();
    for (i, name) in layout.names.iter().enumerate() {
        let old_type = partitions.old_found[i].column_type;
        let new_type = partitions.new_found[i].column_type;
        // Parquet files know their type names. For CSV, the name of the detected type is used.
        let shown = |selection: &Selection, detected: crate::value::ColumnType| {
            let name = &selection.table.columns[selection.compared[i]].type_name;
            if name.is_empty() {
                detected.name().to_string()
            } else {
                name.clone()
            }
        };
        let old_name = shown(&layout.old, old_type);
        let new_name = shown(&layout.new, new_type);
        // A CSV column without any value has no type, so it cannot have changed its type either.
        let empty = crate::value::ColumnType::Empty;
        if old_name != new_name && old_type != empty && new_type != empty {
            changes.push(TypeChange {
                column: name.clone(),
                old: old_name,
                new: new_name,
            });
        }
    }
    changes
}
