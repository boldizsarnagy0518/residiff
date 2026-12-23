//! The same letters stored as different characters, or accents that were removed.
//!
//! `é` can be one character (composed, NFC) or an `e` followed by a separate accent (decomposed, NFD). Both
//! look the same on the screen.

use serde_json::{Value as Json, json};
use unicode_normalization::UnicodeNormalization;
use unicode_normalization::char::is_combining_mark;

use super::{Change, Rule, Side, worth_testing};
use crate::value::Value;

pub fn propose(changes: &[Change]) -> Vec<Box<dyn Rule>> {
    let mut rules = Vec::new();
    for side in Side::BOTH {
        for form in [Form::Composed, Form::Decomposed, Form::WithoutAccents] {
            rules.push(UnicodeForm { form, side });
        }
    }
    // "The old file is composed" and "the new file is decomposed" describe the same change. The version
    // about the old file is only useful if it explains a change that no version about the new file does.
    let (new_side, old_side): (Vec<_>, Vec<_>) =
        rules.into_iter().partition(|rule| rule.side == Side::New);
    let adds_something = |rule: &UnicodeForm| {
        changes.iter().any(|(old, new)| {
            rule.explains(old, new) && !new_side.iter().any(|other| other.explains(old, new))
        })
    };
    let old_side: Vec<_> = old_side.into_iter().filter(adds_something).collect();
    worth_testing([new_side, old_side].concat(), changes)
}

#[derive(Clone, Copy)]
enum Form {
    Composed,
    Decomposed,
    WithoutAccents,
}

#[derive(Clone)]
struct UnicodeForm {
    form: Form,
    side: Side,
}

impl UnicodeForm {
    fn apply(&self, text: &str) -> String {
        match self.form {
            Form::Composed => text.nfc().collect(),
            Form::Decomposed => text.nfd().collect(),
            Form::WithoutAccents => text.nfd().filter(|c| !is_combining_mark(*c)).collect(),
        }
    }
}

impl Rule for UnicodeForm {
    fn name(&self) -> &'static str {
        "unicode"
    }

    fn params(&self) -> Json {
        let kind = match self.form {
            Form::Composed => "nfc",
            Form::Decomposed => "nfd",
            Form::WithoutAccents => "accents_removed",
        };
        json!({"kind": kind, "applied_to": self.side.name()})
    }

    fn describe(&self) -> String {
        let side = self.side.name();
        match self.form {
            Form::Composed => format!("{side} accented letters stored as one character (NFC)"),
            Form::Decomposed => format!("{side} accents stored as separate characters (NFD)"),
            Form::WithoutAccents => format!("{side} texts without accents"),
        }
    }

    fn explains(&self, old: &Value, new: &Value) -> bool {
        let (before, after) = self.side.before_and_after(old, new);
        match (before.as_text(), after.as_text()) {
            (Some(before), Some(after)) => self.apply(before) == after,
            _ => false,
        }
    }

    fn expects_change(&self, value: &Value) -> bool {
        // Plain ASCII text has only one form. Checking that first saves most of the work.
        value
            .as_text()
            .is_some_and(|text| !text.is_ascii() && self.apply(text) != text)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn change(old: &str, new: &str) -> Change {
        (Value::Text(old.into()), Value::Text(new.into()))
    }

    #[test]
    fn composed_to_decomposed_is_one_rule_not_two() {
        let rules = propose(&[change("Gy\u{151}r", "Gyo\u{30b}r")]);
        assert_eq!(rules.len(), 1);
        assert_eq!(
            rules[0].params(),
            json!({"kind": "nfd", "applied_to": "new"})
        );
    }

    #[test]
    fn removed_accents_have_a_direction() {
        let rules = propose(&[change("Gyor", "Győr")]);
        assert_eq!(rules.len(), 1);
        assert_eq!(
            rules[0].params(),
            json!({"kind": "accents_removed", "applied_to": "old"})
        );
    }
}
