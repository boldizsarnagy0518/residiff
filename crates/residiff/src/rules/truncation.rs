//! Values cut off without rounding: long texts, decimals, or the end of a time.

use std::collections::HashMap;

use serde_json::{Value as Json, json};

use super::rounding::{in_units, is_whole, precision_in_words, tolerance};
use super::{Change, Rule, Side, worth_testing};
use crate::value::{MICROS_PER_DAY, MICROS_PER_SECOND, Value};

const UNITS: [(&str, i64); 4] = [
    ("second", MICROS_PER_SECOND),
    ("minute", 60 * MICROS_PER_SECOND),
    ("hour", 3600 * MICROS_PER_SECOND),
    ("day", MICROS_PER_DAY),
];

pub fn propose_text(changes: &[Change]) -> Vec<Box<dyn Rule>> {
    let mut rules = Vec::new();
    for side in Side::BOTH {
        // Among texts that are the beginning of the other text, which lengths are most common?
        let mut lengths: HashMap<usize, usize> = HashMap::new();
        for (old, new) in changes {
            let (before, after) = side.before_and_after(old, new);
            if let (Some(before), Some(after)) = (before.as_text(), after.as_text())
                && before.starts_with(after)
            {
                *lengths.entry(after.chars().count()).or_default() += 1;
            }
        }
        let mut lengths: Vec<_> = lengths.into_iter().collect();
        lengths.sort_by_key(|(length, count)| (std::cmp::Reverse(*count), *length));
        for (length, _) in lengths.into_iter().take(3) {
            rules.push(CutText { length, side });
        }
    }
    worth_testing(rules, changes)
}

pub fn propose_number(changes: &[Change]) -> Vec<Box<dyn Rule>> {
    let mut rules = Vec::new();
    for side in Side::BOTH {
        for decimals in 0..=6 {
            rules.push(CutDecimals { decimals, side });
        }
    }
    worth_testing(rules, changes)
}

pub fn propose_time(changes: &[Change]) -> Vec<Box<dyn Rule>> {
    let mut rules = Vec::new();
    for side in Side::BOTH {
        for (unit, micros) in UNITS {
            rules.push(CutTime { unit, micros, side });
        }
    }
    worth_testing(rules, changes)
}

// --- Texts ---

struct CutText {
    /// In characters, not bytes.
    length: usize,
    side: Side,
}

impl CutText {
    /// The first `length` characters, or `None` if the text is not longer than that.
    fn cut<'a>(&self, text: &'a str) -> Option<&'a str> {
        // The byte position of the first character that has to go. The result borrows from `text`,
        // so nothing is copied.
        let (end, _) = text.char_indices().nth(self.length)?;
        Some(&text[..end])
    }
}

impl Rule for CutText {
    fn name(&self) -> &'static str {
        "truncation"
    }

    fn params(&self) -> Json {
        json!({"kind": "text", "length": self.length, "applied_to": self.side.name()})
    }

    fn describe(&self) -> String {
        format!(
            "{} texts cut to {} characters",
            self.side.name(),
            self.length
        )
    }

    fn explains(&self, old: &Value, new: &Value) -> bool {
        let (before, after) = self.side.before_and_after(old, new);
        match (before.as_text(), after.as_text()) {
            (Some(before), Some(after)) => self.cut(before) == Some(after),
            _ => false,
        }
    }

    fn expects_change(&self, value: &Value) -> bool {
        value.as_text().is_some_and(|text| self.cut(text).is_some())
    }
}

// --- Numbers ---

struct CutDecimals {
    decimals: i32,
    side: Side,
}

impl Rule for CutDecimals {
    fn name(&self) -> &'static str {
        "truncation"
    }

    fn params(&self) -> Json {
        json!({"kind": "number", "decimals": self.decimals, "applied_to": self.side.name()})
    }

    fn describe(&self) -> String {
        format!(
            "{} values cut to {} without rounding",
            self.side.name(),
            precision_in_words(self.decimals)
        )
    }

    fn explains(&self, old: &Value, new: &Value) -> bool {
        let (before, after) = self.side.before_and_after(old, new);
        let (Some(before), Some(after)) = (before.as_f64(), after.as_f64()) else {
            return false;
        };
        let before = in_units(before, self.decimals);
        let after = in_units(after, self.decimals);
        // 0.29 * 100 is 28.999999999999996 in f64. Moving away from zero by a tiny amount first keeps
        // such numbers from being cut one unit too low.
        let cut = (before + tolerance(before).copysign(before)).trunc();
        is_whole(after) && (after - cut).abs() < 0.5
    }

    fn expects_change(&self, value: &Value) -> bool {
        value
            .as_f64()
            .is_some_and(|v| !is_whole(in_units(v, self.decimals)))
    }
}

// --- Times ---

struct CutTime {
    unit: &'static str,
    micros: i64,
    side: Side,
}

impl Rule for CutTime {
    fn name(&self) -> &'static str {
        "truncation"
    }

    fn params(&self) -> Json {
        json!({"kind": "time", "unit": self.unit, "applied_to": self.side.name()})
    }

    fn describe(&self) -> String {
        format!("{} times cut to the full {}", self.side.name(), self.unit)
    }

    fn explains(&self, old: &Value, new: &Value) -> bool {
        let (before, after) = self.side.before_and_after(old, new);
        match (before.as_micros(), after.as_micros()) {
            // `rem_euclid` is the time since the last full unit, also for years before 1970.
            (Some(before), Some(after)) => before - before.rem_euclid(self.micros) == after,
            _ => false,
        }
    }

    fn expects_change(&self, value: &Value) -> bool {
        value
            .as_micros()
            .is_some_and(|time| time.rem_euclid(self.micros) != 0)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn text_is_cut_by_characters() {
        let rule = CutText {
            length: 3,
            side: Side::New,
        };
        let text = |s: &str| Value::Text(s.into());
        assert!(rule.explains(&text("őrség"), &text("őrs")));
        assert!(!rule.explains(&text("őrség"), &text("őr")));
        assert!(rule.expects_change(&text("abcd")));
        assert!(!rule.expects_change(&text("abc")));
    }

    #[test]
    fn decimals_are_cut_toward_zero() {
        let rule = CutDecimals {
            decimals: 2,
            side: Side::New,
        };
        let explains = |a: f64, b: f64| rule.explains(&Value::Float(a), &Value::Float(b));
        assert!(explains(12.349, 12.34));
        assert!(!explains(12.349, 12.35));
        assert!(explains(-12.349, -12.34));
        assert!(!rule.expects_change(&Value::Float(0.29)));
    }

    #[test]
    fn times_are_cut_to_the_unit() {
        let rule = CutTime {
            unit: "minute",
            micros: 60 * MICROS_PER_SECOND,
            side: Side::New,
        };
        let time = |seconds: i64| Value::Timestamp(seconds * MICROS_PER_SECOND);
        assert!(rule.explains(&time(125), &time(120)));
        assert!(rule.explains(&time(-1), &time(-60)));
        assert!(!rule.explains(&time(125), &time(180)));
        assert!(!rule.expects_change(&time(120)));
    }
}
