//! Numbers rounded to fewer decimals, or to tens or hundreds.

use serde_json::{Value as Json, json};

use super::{Change, Rule, Side, worth_testing};
use crate::value::Value;

pub fn propose(changes: &[Change]) -> Vec<Box<dyn Rule>> {
    let mut rules = Vec::new();
    for side in Side::BOTH {
        for decimals in -3..=6 {
            rules.push(Rounding { decimals, side });
        }
    }
    worth_testing(rules, changes)
}

struct Rounding {
    /// 2 means hundredths, 0 whole numbers, -2 hundreds.
    decimals: i32,
    side: Side,
}

/// `value` measured in units of the last kept digit: 12.345 at 2 decimals is 1234.5.
pub fn in_units(value: f64, decimals: i32) -> f64 {
    value * 10f64.powi(decimals)
}

/// How far a calculation with f64 may be off for a number of this size.
pub fn tolerance(units: f64) -> f64 {
    1e-6 + units.abs() * 1e-12
}

pub fn is_whole(units: f64) -> bool {
    (units - units.round()).abs() <= tolerance(units)
}

/// `2 decimals`, `whole numbers`, `hundreds`
pub fn precision_in_words(decimals: i32) -> String {
    match decimals {
        0 => "whole numbers".to_string(),
        1 => "1 decimal".to_string(),
        -1 => "tens".to_string(),
        -2 => "hundreds".to_string(),
        -3 => "thousands".to_string(),
        n => format!("{n} decimals"),
    }
}

impl Rule for Rounding {
    fn name(&self) -> &'static str {
        "rounding"
    }

    fn params(&self) -> Json {
        json!({"decimals": self.decimals, "applied_to": self.side.name()})
    }

    fn describe(&self) -> String {
        format!(
            "{} values rounded to {}",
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
        // Exactly half may go either way, because programs disagree on what to do with it.
        is_whole(after) && (before - after).abs() <= 0.5 + tolerance(before)
    }

    fn expects_change(&self, value: &Value) -> bool {
        value
            .as_f64()
            .is_some_and(|v| !is_whole(in_units(v, self.decimals)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rule(decimals: i32, side: Side) -> Rounding {
        Rounding { decimals, side }
    }

    #[test]
    fn explains_rounding_but_not_cutting() {
        let rule = rule(2, Side::New);
        let explains = |a: f64, b: f64| rule.explains(&Value::Float(a), &Value::Float(b));
        assert!(explains(12.3456, 12.35));
        assert!(!explains(12.3456, 12.34));
        assert!(explains(2.675, 2.68) && explains(2.675, 2.67));
        assert!(explains(-1.239, -1.24));
        assert!(!explains(12.3456, 12.3457));
    }

    #[test]
    fn direction_and_large_units() {
        let hundreds = rule(-2, Side::New);
        assert!(hundreds.explains(&Value::Int(1249), &Value::Int(1200)));
        assert!(!hundreds.explains(&Value::Int(1249), &Value::Int(1300)));
        let old_side = rule(1, Side::Old);
        assert!(old_side.explains(&Value::Float(1.2), &Value::Float(1.234)));
        assert!(!old_side.explains(&Value::Float(1.234), &Value::Float(1.2)));
    }

    #[test]
    fn already_rounded_values_should_not_change() {
        let rule = rule(2, Side::New);
        assert!(!rule.expects_change(&Value::Float(0.07)));
        assert!(!rule.expects_change(&Value::Float(1_234_567.89)));
        assert!(rule.expects_change(&Value::Float(0.075)));
        assert!(!rule.expects_change(&Value::Null));
    }
}
