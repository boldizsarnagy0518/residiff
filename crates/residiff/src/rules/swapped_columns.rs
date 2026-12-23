//! Two columns that hold each other's values, for example first and last name.
//!
//! This is the only rule that has to look at another column of the same row.

use std::collections::BTreeMap;

use serde_json::{Value as Json, json};

use super::{Change, Rule};
use crate::value::{ColumnType, Value};

/// This many shared rows are compared per pair of columns to see if a swap is worth testing.
const ROWS_TO_CHECK: usize = 200;
/// The swap must fit at least one in this many of them.
const MIN_SHARE: usize = 20;

/// Looks at every pair of columns. `samples` holds the changes per column by a hash of the row key, so the
/// same hash in two columns means the same row. Returns each rule with the position of its column.
pub fn propose(
    names: &[String],
    types: &[ColumnType],
    samples: &[&BTreeMap<u64, Change>],
) -> Vec<(usize, Box<dyn Rule>)> {
    let mut rules: Vec<(usize, Box<dyn Rule>)> = Vec::new();
    for first in 0..names.len() {
        for second in first + 1..names.len() {
            if types[first] != types[second] || !looks_swapped(samples[first], samples[second]) {
                continue;
            }
            for (column, other) in [(first, second), (second, first)] {
                let rule = SwappedColumns {
                    other,
                    other_name: names[other].clone(),
                };
                rules.push((column, Box::new(rule)));
            }
        }
    }
    rules
}

fn looks_swapped(first: &BTreeMap<u64, Change>, second: &BTreeMap<u64, Change>) -> bool {
    let rows = first.iter().take(ROWS_TO_CHECK);
    let checked = rows.len();
    let hits = rows
        .filter_map(|(key, change)| Some((change, second.get(key)?)))
        .filter(|(a, b)| a.0.same_as(&b.1) && a.1.same_as(&b.0))
        .count();
    hits > 0 && hits * MIN_SHARE >= checked
}

struct SwappedColumns {
    other: usize,
    other_name: String,
}

impl Rule for SwappedColumns {
    fn name(&self) -> &'static str {
        "swapped_columns"
    }

    fn params(&self) -> Json {
        json!({"with": self.other_name})
    }

    fn describe(&self) -> String {
        format!("values exchanged with column {}", self.other_name)
    }

    /// One column alone never shows a swap, see `explains_in_row`.
    fn explains(&self, _old: &Value, _new: &Value) -> bool {
        false
    }

    fn expects_change(&self, _value: &Value) -> bool {
        false
    }

    fn explains_in_row(&self, column: usize, old: &[Value], new: &[Value]) -> bool {
        old[column].same_as(&new[self.other]) && new[column].same_as(&old[self.other])
    }

    fn expects_change_in_row(&self, column: usize, row: &[Value]) -> bool {
        !row[column].same_as(&row[self.other])
    }
}
