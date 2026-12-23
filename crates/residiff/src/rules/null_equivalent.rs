//! Missing values written as a word or a special number in one of the files: `N/A`, `-999`, `1900-01-01`.

use std::cmp::Reverse;

use serde_json::{Value as Json, json};

use super::{Change, Rule, Side, worth_testing};
use crate::value::{Value, is_missing_word};

/// Numbers and dates that are often used in place of a missing value. For words, see [`is_missing_word`].
const NUMBERS: [&str; 10] = [
    "0", "-1", "-9", "-99", "-999", "-9999", "999", "9999", "99999", "999999",
];
const DATES: [&str; 6] = [
    "1900-01-01",
    "1970-01-01",
    "1899-12-30",
    "0001-01-01",
    "2999-12-31",
    "9999-12-31",
];

pub fn propose(changes: &[Change]) -> Vec<Box<dyn Rule>> {
    let mut rules = Vec::new();
    for side in Side::BOTH {
        // Which of the known tokens stand where the other file has nothing, and how often?
        let mut found: Vec<(usize, NullEquivalent)> = Vec::new();
        for (old, new) in changes {
            let (before, after) = side.before_and_after(old, new);
            if !before.is_null() {
                continue;
            }
            if let Some((count, _)) = found.iter_mut().find(|(_, r)| r.token.same_as(after)) {
                *count += 1;
            } else if is_known_token(after) {
                let token = after.clone();
                found.push((1, NullEquivalent { token, side }));
            }
        }
        found.sort_by_key(|(count, _)| Reverse(*count));
        rules.extend(found.into_iter().take(2).map(|(_, rule)| rule));
    }
    worth_testing(rules, changes)
}

fn is_known_token(value: &Value) -> bool {
    let text = token_name(value);
    match value {
        Value::Text(text) => {
            text.is_empty() || is_missing_word(text) || NUMBERS.contains(&text.as_str())
        }
        Value::Date(_) | Value::Timestamp(_) => DATES.contains(&text.as_str()),
        Value::Float(f) if f.is_nan() => true,
        _ => NUMBERS.contains(&text.as_str()),
    }
}

/// The token as text. Midnight is left out: `1900-01-01`, not `1900-01-01 00:00:00`.
fn token_name(value: &Value) -> String {
    let text = value.to_string();
    match text.strip_suffix(" 00:00:00") {
        Some(date) => date.to_string(),
        None => text,
    }
}

struct NullEquivalent {
    token: Value,
    /// The file that uses the token.
    side: Side,
}

impl Rule for NullEquivalent {
    fn name(&self) -> &'static str {
        "null_equivalent"
    }

    fn params(&self) -> Json {
        json!({"token": token_name(&self.token), "applied_to": self.side.name()})
    }

    fn describe(&self) -> String {
        format!(
            "missing values written as `{}` in the {} file",
            token_name(&self.token),
            self.side.name()
        )
    }

    fn explains(&self, old: &Value, new: &Value) -> bool {
        let (before, after) = self.side.before_and_after(old, new);
        before.is_null() && self.token.same_as(after)
    }

    fn expects_change(&self, value: &Value) -> bool {
        value.is_null()
    }

    /// Every row shows the same change here, "nothing" to the token, so one is enough.
    fn min_distinct(&self) -> usize {
        1
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finds_the_token_in_either_file() {
        let text = |s: &str| Value::Text(s.into());
        let changes = vec![(Value::Null, text("N/A")), (Value::Null, text("house"))];
        let rules = propose(&changes);
        assert_eq!(rules.len(), 1);
        assert_eq!(
            rules[0].params(),
            json!({"token": "N/A", "applied_to": "new"})
        );
        let rules = propose(&[(Value::Int(-999), Value::Null)]);
        assert_eq!(
            rules[0].params(),
            json!({"token": "-999", "applied_to": "old"})
        );
    }
}
