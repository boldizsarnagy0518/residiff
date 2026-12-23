//! Rules that may explain why a value changed. Each rule has its own file.
//!
//! A rule works in two steps:
//! 1. `propose` looks at a sample of changed values and suggests concrete rules, such as "+1 hour".
//!    It may be generous: a wrong suggestion costs a little time and nothing else.
//! 2. Every suggestion is then tested on every row of both files through the [`Rule`] trait.
//!    [`crate::choose`] decides from those counts what is reported.

mod rounding;
mod scaling;
mod time_shift;
mod truncation;
mod whitespace_case;

use serde_json::Value as Json;

use crate::value::{ColumnType, Value};

/// A concrete rule with all its numbers filled in.
///
/// `Send + Sync` because several threads test the same rule at the same time.
pub trait Rule: Send + Sync {
    /// The name used in the JSON report.
    fn name(&self) -> &'static str;

    /// The numbers of this rule for the JSON report. `null` means that the data cannot show them.
    fn params(&self) -> Json;

    /// The rule in words, following "consistent with:".
    fn describe(&self) -> String;

    /// A detail that often cannot be told apart, such as which daylight-saving calendar applies.
    /// Rules that differ only in this detail are reported as one reading.
    fn variant(&self) -> Option<&str> {
        None
    }

    /// Does this rule turn `old` into `new`? Called only for values that differ.
    fn explains(&self, old: &Value, new: &Value) -> bool;

    /// Should this rule have changed a value that is in fact the same on both sides?
    fn expects_change(&self, value: &Value) -> bool;
}

/// An old and a new value that differ.
pub type Change = (Value, Value);

/// The file whose values look like the result of a rule. A rule such as rounding has a direction: either
/// the new values are rounded, or the old ones were and the new file has more digits.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Side {
    Old,
    New,
}

impl Side {
    pub const BOTH: [Side; 2] = [Side::New, Side::Old];

    pub fn name(self) -> &'static str {
        match self {
            Side::Old => "old",
            Side::New => "new",
        }
    }

    /// Puts the two values in the order in which the rule works.
    ///
    /// `'a` says that both results are the same references that came in, not copies.
    pub fn before_and_after<'a>(self, old: &'a Value, new: &'a Value) -> (&'a Value, &'a Value) {
        match self {
            Side::New => (old, new),
            Side::Old => (new, old),
        }
    }
}

/// All rules worth testing for one column.
pub fn propose(column_type: ColumnType, changes: &[Change]) -> Vec<Box<dyn Rule>> {
    let mut rules: Vec<Box<dyn Rule>> = Vec::new();
    match column_type {
        ColumnType::Date | ColumnType::Timestamp => {
            rules.extend(time_shift::propose(changes));
            rules.extend(truncation::propose_time(changes));
        }
        ColumnType::Int | ColumnType::Decimal | ColumnType::Float => {
            rules.extend(rounding::propose(changes));
            rules.extend(truncation::propose_number(changes));
            rules.extend(scaling::propose(changes));
        }
        ColumnType::Text => {
            rules.extend(truncation::propose_text(changes));
            rules.extend(whitespace_case::propose(changes));
        }
        ColumnType::Empty | ColumnType::Bool => {}
    }
    rules
}

/// Drops rules that explain almost none of the sampled changes, so that they are not tested on every row.
fn worth_testing<R: Rule + 'static>(rules: Vec<R>, changes: &[Change]) -> Vec<Box<dyn Rule>> {
    const MIN_SAMPLE_SHARE: usize = 20; // one in twenty
    rules
        .into_iter()
        .filter(|rule| {
            let hits = changes.iter().filter(|(a, b)| rule.explains(a, b)).count();
            hits > 0 && hits * MIN_SAMPLE_SHARE >= changes.len()
        })
        // Each rule type becomes the same "some rule" type, so that one list can hold all of them.
        .map(|rule| Box::new(rule) as Box<dyn Rule>)
        .collect()
}
