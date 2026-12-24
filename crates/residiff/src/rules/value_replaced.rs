//! One value replaced everywhere: every row with `Europe/Kiev` now has `Europe/Kyiv`.
//!
//! All these rows show the same change, so this rule cannot meet the conditions of the others. Its proof is
//! that no row kept the old value. [`crate::choose`] checks that on every row.

use std::cmp::Reverse;
use std::collections::HashMap;

use serde_json::{Value as Json, json};

use super::{Change, Rule};
use crate::value::Value;

/// How many pairs of an old and a new value are tested per column.
const MAX_PAIRS: usize = 5;

/// Suggests the most frequent pairs in the sample.
pub fn propose(changes: &[Change]) -> Vec<Box<dyn Rule>> {
    // `Value` cannot be a key of a HashMap, because it may hold an f64. Its text can.
    let mut counts: HashMap<(String, String), (usize, &Change)> = HashMap::new();
    for change in changes {
        let (old, new) = change;
        if !old.is_null() && !new.is_null() {
            let key = (old.to_string(), new.to_string());
            counts.entry(key).or_insert((0, change)).0 += 1;
        }
    }
    let mut pairs: Vec<_> = counts.into_iter().collect();
    pairs.sort_by(|a, b| (Reverse(a.1.0), &a.0).cmp(&(Reverse(b.1.0), &b.0)));
    pairs
        .into_iter()
        .take(MAX_PAIRS)
        .map(|(_, (_, (old, new)))| {
            let (old, new) = (old.clone(), new.clone());
            Box::new(ValueReplaced { old, new }) as Box<dyn Rule>
        })
        .collect()
}

struct ValueReplaced {
    old: Value,
    new: Value,
}

impl Rule for ValueReplaced {
    fn name(&self) -> &'static str {
        "value_replaced"
    }

    fn params(&self) -> Json {
        json!({"old": self.old.to_string(), "new": self.new.to_string()})
    }

    fn describe(&self) -> String {
        format!("one value replaced: {} → {}", self.old, self.new)
    }

    fn explains(&self, old: &Value, new: &Value) -> bool {
        self.old.same_as(old) && self.new.same_as(new)
    }

    fn expects_change(&self, value: &Value) -> bool {
        self.old.same_as(value)
    }

    fn replaced_value(&self) -> Option<(&Value, &Value)> {
        Some((&self.old, &self.new))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn suggests_the_most_frequent_pairs_but_no_missing_values() {
        let text = |s: &str| Value::Text(s.into());
        let mut changes = vec![(Value::Null, text("x")); 50];
        changes.extend(vec![(text("Kiev"), text("Kyiv")); 30]);
        for i in 0..10 {
            changes.push((text("a"), Value::Int(i)));
        }
        let rules = propose(&changes);
        assert_eq!(rules.len(), MAX_PAIRS);
        assert_eq!(rules[0].params(), json!({"old": "Kiev", "new": "Kyiv"}));
    }
}
