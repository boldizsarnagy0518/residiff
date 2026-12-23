//! Numbers with the opposite sign, for example costs stored as negative amounts in one file.

use serde_json::{Value as Json, json};

use super::{Change, Rule, worth_testing};
use crate::value::Value;

pub fn propose(changes: &[Change]) -> Vec<Box<dyn Rule>> {
    worth_testing(vec![SignFlip], changes)
}

struct SignFlip;

impl Rule for SignFlip {
    fn name(&self) -> &'static str {
        "sign_flip"
    }

    fn params(&self) -> Json {
        json!({})
    }

    fn describe(&self) -> String {
        "sign changed (multiplied by -1)".to_string()
    }

    fn explains(&self, old: &Value, new: &Value) -> bool {
        match (old.as_f64(), new.as_f64()) {
            (Some(old), Some(new)) => old == -new,
            _ => false,
        }
    }

    fn expects_change(&self, value: &Value) -> bool {
        value.as_f64().is_some_and(|v| v != 0.0)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn zero_has_no_sign_to_change() {
        assert!(SignFlip.explains(&Value::Int(5), &Value::Int(-5)));
        assert!(!SignFlip.explains(&Value::Int(5), &Value::Int(-6)));
        assert!(!SignFlip.expects_change(&Value::Int(0)));
    }
}
