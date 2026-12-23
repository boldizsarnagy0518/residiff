//! Numbers that were stored with 32 instead of 64 bits. That keeps about 7 digits: 0.1 becomes
//! 0.10000000149011612.

use serde_json::{Value as Json, json};

use super::{Change, Rule, Side, worth_testing};
use crate::value::Value;

pub fn propose(changes: &[Change]) -> Vec<Box<dyn Rule>> {
    let rules = Side::BOTH.map(|side| Float32Cast { side }).to_vec();
    worth_testing(rules, changes)
}

#[derive(Clone)]
struct Float32Cast {
    side: Side,
}

/// Stores a number with 32 bits and reads it back.
fn through_32_bits(value: f64) -> f64 {
    f64::from(value as f32)
}

impl Rule for Float32Cast {
    fn name(&self) -> &'static str {
        "float32_cast"
    }

    fn params(&self) -> Json {
        json!({"applied_to": self.side.name()})
    }

    fn describe(&self) -> String {
        format!(
            "{} values stored as 32-bit floating point (about 7 digits)",
            self.side.name()
        )
    }

    fn explains(&self, old: &Value, new: &Value) -> bool {
        let (before, after) = self.side.before_and_after(old, new);
        match (before.as_f64(), after.as_f64()) {
            // Exact comparison on purpose: the result of the cast is one specific number.
            (Some(before), Some(after)) => through_32_bits(before) == after,
            _ => false,
        }
    }

    fn expects_change(&self, value: &Value) -> bool {
        value.as_f64().is_some_and(|v| through_32_bits(v) != v)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_exact_32_bit_number_is_explained() {
        let rule = Float32Cast { side: Side::New };
        let explains = |a: f64, b: f64| rule.explains(&Value::Float(a), &Value::Float(b));
        assert!(explains(0.1, 0.10000000149011612));
        assert!(!explains(0.1, 0.1000000015));
        assert!(!rule.expects_change(&Value::Float(0.5)));
    }
}
