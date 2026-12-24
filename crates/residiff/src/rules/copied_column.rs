//! Values copied from another column of the same row, for example an empty `phone` filled from `mobile`.
//!
//! Two columns with few different values agree in many rows without any copy. So the rule knows how often its two
//! columns would agree by chance, and [`crate::choose`] compares that with what happened.

use std::collections::{BTreeMap, HashMap};

use serde_json::{Value as Json, json};
use xxhash_rust::xxh3::xxh3_64;

use super::{Rule, Sampled};
use crate::partition::encode;
use crate::value::{ColumnType, Value};

/// How many source columns are tested per column.
const MAX_SOURCES: usize = 3;
/// A source must fit at least one in this many of the sampled changes.
const MIN_SHARE: usize = 20;
/// The copied values must include at least this many different ones.
const MIN_DISTINCT: usize = 10;

/// A column whose changes may be copies from `source`.
pub struct Suspect {
    pub column: usize,
    pub source: usize,
}

/// The columns that hold the new value of `column` in a changed row, and held it before.
pub fn sources(column: usize, old: &[Value], new: &[Value]) -> Vec<usize> {
    let copied = &new[column];
    if copied.is_null() {
        return Vec::new();
    }
    (0..new.len())
        .filter(|&i| i != column && new[i].same_as(copied) && old[i].same_as(copied))
        .collect()
}

/// The sources that fit most changes of each column.
pub fn suspects(types: &[ColumnType], samples: &[&BTreeMap<u64, Sampled>]) -> Vec<Suspect> {
    let mut suspects = Vec::new();
    for (column, sample) in samples.iter().enumerate() {
        let mut copies = vec![0; types.len()];
        for source in sample.values().flat_map(|sampled| &sampled.sources) {
            copies[*source] += 1;
        }
        let mut found: Vec<usize> = (0..types.len())
            .filter(|&i| types[i] == types[column])
            .filter(|&i| copies[i] > 0 && copies[i] * MIN_SHARE >= sample.len())
            .collect();
        found.sort_by_key(|&i| std::cmp::Reverse(copies[i]));
        found.truncate(MAX_SOURCES);
        suspects.extend(found.into_iter().map(|source| Suspect { column, source }));
    }
    suspects
}

/// How often each value appears in a column and in its suspected source, in the same sampled rows.
#[derive(Default)]
pub struct Agreement {
    rows: u64,
    /// By the hash of the value: rows with this new value, rows with this value in the source.
    values: HashMap<u64, [u64; 2]>,
}

impl Agreement {
    pub fn add(&mut self, new: &Value, source: &Value) {
        self.rows += 1;
        let mut bytes = Vec::new();
        for (side, value) in [new, source].into_iter().enumerate() {
            if !value.is_null() {
                bytes.clear();
                encode(value, &mut bytes);
                self.values.entry(xxh3_64(&bytes)).or_default()[side] += 1;
            }
        }
    }

    pub fn merge(&mut self, other: Agreement) {
        self.rows += other.rows;
        for (hash, [new, source]) in other.values {
            let mine = self.values.entry(hash).or_default();
            mine[0] += new;
            mine[1] += source;
        }
    }

    /// The share of rows in which both columns would hold the same value if they had nothing to do
    /// with each other: the sum over all values of (share in one column) * (share in the other).
    fn by_chance(&self) -> f64 {
        let rows = self.rows.max(1) as f64;
        self.values
            .values()
            .map(|[new, source]| (*new as f64 / rows) * (*source as f64 / rows))
            .sum()
    }
}

pub struct CopiedColumn {
    source: usize,
    source_name: String,
    chance: f64,
}

impl CopiedColumn {
    pub fn new(source: usize, source_name: &str, agreement: &Agreement) -> Self {
        CopiedColumn {
            source,
            source_name: source_name.to_string(),
            chance: agreement.by_chance(),
        }
    }
}

impl Rule for CopiedColumn {
    fn name(&self) -> &'static str {
        "copied_column"
    }

    fn params(&self) -> Json {
        json!({"from": self.source_name})
    }

    fn describe(&self) -> String {
        format!("values copied from column {}", self.source_name)
    }

    /// One column alone never shows a copy, see `explains_in_row`.
    fn explains(&self, _old: &Value, _new: &Value) -> bool {
        false
    }

    fn expects_change(&self, _value: &Value) -> bool {
        false
    }

    fn explains_in_row(&self, column: usize, old: &[Value], new: &[Value]) -> bool {
        let source = &new[self.source];
        !source.is_null() && source.same_as(&old[self.source]) && source.same_as(&new[column])
    }

    fn expects_change_in_row(&self, column: usize, row: &[Value]) -> bool {
        let source = &row[self.source];
        !source.is_null() && !source.same_as(&row[column])
    }

    fn min_distinct(&self) -> usize {
        MIN_DISTINCT
    }

    /// Ten old values that all became the same are one copied value, not ten.
    fn counts_new_values(&self) -> bool {
        true
    }

    fn chance(&self) -> f64 {
        self.chance
    }

    fn source_column(&self) -> Option<usize> {
        Some(self.source)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn chance_is_high_when_one_value_dominates_both_columns() {
        let mut same = Agreement::default();
        let mut different = Agreement::default();
        for i in 0..100 {
            same.add(&Value::Int(i / 90), &Value::Int(i / 80));
            different.add(&Value::Int(i), &Value::Int(i));
        }
        // 90% and 80% zeros, 10% and 20% ones.
        assert!((same.by_chance() - (0.9 * 0.8 + 0.1 * 0.2)).abs() < 1e-9);
        assert!((different.by_chance() - 0.01).abs() < 1e-9);
    }

    #[test]
    fn a_source_must_hold_the_same_value_in_both_files() {
        let old = [Value::Null, Value::Int(5), Value::Int(4), Value::Null];
        let new = [Value::Int(5), Value::Int(5), Value::Int(5), Value::Null];
        assert_eq!(sources(0, &old, &new), [1]);
        assert!(sources(3, &old, &new).is_empty());
    }
}
