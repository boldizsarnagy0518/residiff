//! Rules that may explain why a value changed. Each rule has its own file.
//!
//! A rule works in two steps:
//! 1. `propose` looks at a sample of changed values and suggests concrete rules, such as "+1 hour".
//!    It may be generous: a wrong suggestion costs a little time and nothing else.
//! 2. Every suggestion is then tested on every row of both files through the [`Rule`] trait.
//!    [`crate::choose`] decides from those counts what is reported.

pub mod copied_column;
mod day_month_swap;
mod float32_cast;
mod null_equivalent;
mod rounding;
mod scaling;
mod sign_flip;
pub mod swapped_columns;
mod time_shift;
mod truncation;
mod unicode;
mod value_mapping;
mod value_replaced;
mod whitespace_case;
mod wrong_encoding;

use serde_json::Value as Json;

use crate::choose::MIN_DISTINCT;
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

    /// The same two questions with the whole row at hand. Only a rule about two columns needs its own
    /// answer; for all others, the value of the column is enough.
    fn explains_in_row(&self, column: usize, old: &[Value], new: &[Value]) -> bool {
        self.explains(&old[column], &new[column])
    }
    fn expects_change_in_row(&self, column: usize, row: &[Value]) -> bool {
        self.expects_change(&row[column])
    }

    /// How many different changes must fit before the rule may be reported.
    fn min_distinct(&self) -> usize {
        MIN_DISTINCT
    }

    /// True if a different change means a different new value, whatever the old one was.
    fn counts_new_values(&self) -> bool {
        false
    }

    /// An extra cost when rules compete, for rules that can adapt to almost anything.
    fn cost(&self) -> f64 {
        0.0
    }

    /// The share of the changes that the rule would fit by chance, if that is more than almost none.
    fn chance(&self) -> f64 {
        0.0
    }

    /// The old and the new value, for the rule about one value that was replaced everywhere.
    fn replaced_value(&self) -> Option<(&Value, &Value)> {
        None
    }

    /// Another column that the rule has to read.
    fn source_column(&self) -> Option<usize> {
        None
    }
}

/// An old and a new value that differ.
pub type Change = (Value, Value);

/// A change in the sample of one column.
pub struct Sampled {
    pub change: Change,
    /// Columns from which the new value may have been copied, see [`copied_column::sources`].
    pub sources: Vec<usize>,
}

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

/// All rules worth testing that need only one column. The others are in [`swapped_columns`] and
/// [`copied_column`].
pub fn propose(column_type: ColumnType, changes: &[Change]) -> Vec<Box<dyn Rule>> {
    let mut rules: Vec<Box<dyn Rule>> = Vec::new();
    match column_type {
        ColumnType::Date | ColumnType::Timestamp => {
            rules.extend(time_shift::propose(changes));
            rules.extend(truncation::propose_time(changes));
            rules.extend(day_month_swap::propose(changes));
        }
        ColumnType::Int | ColumnType::Decimal | ColumnType::Float => {
            rules.extend(scaling::propose(changes));
            rules.extend(sign_flip::propose(changes));
            rules.extend(float32_cast::propose(changes));
            let mut lost_digits = rounding::propose(changes);
            lost_digits.extend(truncation::propose_number(changes));
            lost_digits
                .retain(|rule| !rules.iter().any(|exact| covers(&**exact, &**rule, changes)));
            rules.extend(lost_digits);
        }
        ColumnType::Text => {
            rules.extend(truncation::propose_text(changes));
            rules.extend(whitespace_case::propose(changes));
            rules.extend(unicode::propose(changes));
            rules.extend(wrong_encoding::propose(changes));
        }
        ColumnType::Empty | ColumnType::Bool => {}
    }
    if matches!(column_type, ColumnType::Int | ColumnType::Text) {
        rules.extend(value_mapping::propose(changes));
    }
    rules.extend(null_equivalent::propose(changes));
    rules.extend(value_replaced::propose(changes));
    rules
}

/// Does `exact` explain practically every change that `vague` explains?
///
/// 0.1 became 0.10000000149011612. "The old value is rounded to 1 decimal" is true, but it does not say where the
/// other digits come from. "Stored with 32 bits" predicts every one of them. If such an exact rule covers
/// the same rows, the vague one adds nothing.
fn covers(exact: &dyn Rule, vague: &dyn Rule, changes: &[Change]) -> bool {
    const NEARLY_ALL: f64 = 0.95;
    let explained: Vec<&Change> = changes
        .iter()
        .filter(|(old, new)| vague.explains(old, new))
        .collect();
    let covered = explained
        .iter()
        .filter(|(old, new)| exact.explains(old, new))
        .count();
    covered as f64 >= NEARLY_ALL * explained.len() as f64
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
