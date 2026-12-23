//! Codes that were renamed one to one: `open` became `O`, `closed` became `C`.
//!
//! A list of pairs can describe any change of a column with few codes, even a random one. So this rule needs
//! more proof than the others: random changes between the same codes must be very unlikely to look
//! like it, and every pair counts as a cost when it competes with a simpler rule.

use std::collections::{HashMap, HashSet};

use serde_json::{Map, Value as Json, json};

use super::{Change, Rule};
use crate::value::Value;

/// Columns with more different repeated values than this do not hold codes.
const MAX_CODES: usize = 50;
/// A pair seen only once could be anything.
const MIN_ROWS_PER_PAIR: usize = 2;
/// Accept a list of pairs only if random changes would produce it less than once in about 20,000 columns
/// (e^-10).
const MAX_LOG_CHANCE: f64 = -10.0;
/// The cost of one pair when rules are compared, the same as one unexplained row.
const COST_PER_PAIR: f64 = 7.0;

pub fn propose(changes: &[Change]) -> Vec<Box<dyn Rule>> {
    find_pairs(changes)
        .map(|pairs| Box::new(ValueMapping { pairs }) as Box<dyn Rule>)
        .into_iter()
        .collect()
}

struct ValueMapping {
    pairs: Vec<(Value, Value)>,
}

fn find_pairs(changes: &[Change]) -> Option<Vec<(Value, Value)>> {
    // Values that appear or disappear are not renamed codes.
    let changes: Vec<&Change> = changes
        .iter()
        .filter(|(old, new)| !old.is_null() && !new.is_null())
        .collect();

    // `Value` cannot be a key of a HashMap, because it may hold an f64. Its text can.
    let mut counts: HashMap<(String, String), (usize, &Change)> = HashMap::new();
    for change in &changes {
        let key = (change.0.to_string(), change.1.to_string());
        counts.entry(key).or_insert((0, change)).0 += 1;
    }
    counts.retain(|_, (count, _)| *count >= MIN_ROWS_PER_PAIR);
    let old_codes: HashSet<&str> = counts.keys().map(|(old, _)| old.as_str()).collect();
    let new_codes: HashSet<&str> = counts.keys().map(|(_, new)| new.as_str()).collect();
    if old_codes.len() > MAX_CODES {
        return None;
    }

    // Take the most common pairs first. Each code may be used once per side, which makes it one to one.
    let mut sorted: Vec<_> = counts.iter().collect();
    sorted.sort_by(|a, b| b.1.0.cmp(&a.1.0).then(a.0.cmp(b.0)));
    let (mut used_old, mut used_new) = (HashSet::new(), HashSet::new());
    let mut pairs = Vec::new();
    let mut explained = 0;
    for ((old, new), (count, change)) in sorted {
        if !used_old.contains(old) && !used_new.contains(new) {
            used_old.insert(old);
            used_new.insert(new);
            pairs.push((*change).clone());
            explained += count;
        }
    }

    // With two codes that are the same on both sides, every change is "the other code".
    let renamed_to_new_codes = old_codes.is_disjoint(&new_codes);
    if pairs.len() < 2 || (pairs.len() == 2 && !renamed_to_new_codes) {
        return None;
    }
    let choices = if renamed_to_new_codes {
        new_codes.len()
    } else {
        new_codes.len() - 1
    };
    let chance = log_chance(changes.len(), explained, pairs.len(), choices);
    (chance <= MAX_LOG_CHANCE).then_some(pairs)
}

/// Logarithm of the chance that random changes fit some list of pairs this well.
///
/// If every row picks one of `choices` codes at random, a given list of pairs fits `explained` rows with
/// chance choices^-explained. There are choices^pairs lists to try, and "rows over explained" ways to
/// choose which rows are the exceptions.
fn log_chance(rows: usize, explained: usize, pairs: usize, choices: usize) -> f64 {
    let ways: f64 = (1..=rows - explained)
        .map(|i| ((explained + i) as f64 / i as f64).ln())
        .sum();
    ways + (pairs as f64 - explained as f64) * (choices as f64).ln()
}

impl Rule for ValueMapping {
    fn name(&self) -> &'static str {
        "value_mapping"
    }

    fn params(&self) -> Json {
        let pairs: Map<String, Json> = self
            .pairs
            .iter()
            .map(|(old, new)| (old.to_string(), json!(new.to_string())))
            .collect();
        json!({ "pairs": pairs })
    }

    fn describe(&self) -> String {
        let shown: Vec<String> = self
            .pairs
            .iter()
            .take(3)
            .map(|(old, new)| format!("{old} → {new}"))
            .collect();
        let more = match self.pairs.len().saturating_sub(3) {
            0 => String::new(),
            n => format!(" and {n} more"),
        };
        format!("codes renamed one to one: {}{more}", shown.join(", "))
    }

    fn explains(&self, old: &Value, new: &Value) -> bool {
        self.pairs
            .iter()
            .any(|(from, to)| from.same_as(old) && to.same_as(new))
    }

    fn expects_change(&self, value: &Value) -> bool {
        self.pairs.iter().any(|(from, _)| from.same_as(value))
    }

    fn min_distinct(&self) -> usize {
        2
    }

    fn cost(&self) -> f64 {
        COST_PER_PAIR * self.pairs.len() as f64
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn changes(pairs: &[(&str, &str, usize)]) -> Vec<Change> {
        let text = |s: &str| Value::Text(s.into());
        pairs
            .iter()
            .flat_map(|(a, b, n)| vec![(text(a), text(b)); *n])
            .collect()
    }

    #[test]
    fn finds_renamed_codes_and_ignores_a_few_odd_rows() {
        let found = find_pairs(&changes(&[
            ("open", "O", 30),
            ("closed", "C", 20),
            ("closed", "O", 1),
        ]));
        assert_eq!(found.unwrap().len(), 2);
    }

    #[test]
    fn two_codes_that_change_places_prove_nothing() {
        assert!(find_pairs(&changes(&[("a", "b", 500), ("b", "a", 500)])).is_none());
    }

    #[test]
    fn random_changes_between_three_codes_are_not_a_mapping() {
        let random = changes(&[
            ("a", "b", 9),
            ("a", "c", 7),
            ("b", "a", 6),
            ("b", "c", 9),
            ("c", "a", 9),
            ("c", "b", 5),
        ]);
        assert!(find_pairs(&random).is_none());
    }
}
