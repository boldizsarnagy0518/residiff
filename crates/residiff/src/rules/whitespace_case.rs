//! Texts that differ only in spaces or in upper and lower case.

use serde_json::{Value as Json, json};

use super::{Change, Rule, Side, worth_testing};
use crate::value::Value;

pub fn propose(changes: &[Change]) -> Vec<Box<dyn Rule>> {
    let mut rules = Vec::new();
    for side in Side::BOTH {
        for kind in [Kind::Edges, Kind::Inner, Kind::Upper, Kind::Lower] {
            rules.push(Cleanup { kind, side });
        }
    }
    worth_testing(rules, changes)
}

#[derive(Clone, Copy)]
enum Kind {
    Edges,
    Inner,
    Upper,
    Lower,
}

struct Cleanup {
    kind: Kind,
    side: Side,
}

impl Cleanup {
    fn apply(&self, text: &str) -> String {
        match self.kind {
            Kind::Edges => text.trim().to_string(),
            Kind::Inner => single_inner_spaces(text),
            Kind::Upper => text.to_uppercase(),
            Kind::Lower => text.to_lowercase(),
        }
    }
}

/// Reduces every run of spaces between words to one space. Spaces at the edges stay.
fn single_inner_spaces(text: &str) -> String {
    let words: Vec<&str> = text.split_whitespace().collect();
    let left = &text[..text.len() - text.trim_start().len()];
    let right = &text[text.trim_end().len().max(left.len())..];
    format!("{left}{}{right}", words.join(" "))
}

impl Rule for Cleanup {
    fn name(&self) -> &'static str {
        "whitespace_case"
    }

    fn params(&self) -> Json {
        let kind = match self.kind {
            Kind::Edges => "edges",
            Kind::Inner => "inner",
            Kind::Upper => "upper",
            Kind::Lower => "lower",
        };
        json!({"kind": kind, "applied_to": self.side.name()})
    }

    fn describe(&self) -> String {
        let side = self.side.name();
        match self.kind {
            Kind::Edges => format!("{side} texts without spaces at the edges"),
            Kind::Inner => format!("{side} texts with single instead of repeated spaces"),
            Kind::Upper => format!("{side} texts in upper case"),
            Kind::Lower => format!("{side} texts in lower case"),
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
        value.as_text().is_some_and(|text| self.apply(text) != text)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn apply(kind: Kind, text: &str) -> String {
        Cleanup {
            kind,
            side: Side::New,
        }
        .apply(text)
    }

    #[test]
    fn each_kind_changes_only_its_own_part() {
        assert_eq!(apply(Kind::Edges, "  a  b "), "a  b");
        assert_eq!(apply(Kind::Inner, "  a  b "), "  a b ");
        assert_eq!(apply(Kind::Inner, "   "), "   ");
        assert_eq!(apply(Kind::Upper, "Őr a"), "ŐR A");
        assert_eq!(apply(Kind::Lower, "ŐR a"), "őr a");
    }
}
