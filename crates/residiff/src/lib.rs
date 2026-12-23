//! residiff compares two tables by key, sets aside the changes that follow a rule, and shows the
//! rows that remain unexplained.
//!
//! Start reading in [`diff`], which runs the whole comparison.

mod choose;
mod diff;
mod error;
mod input;
mod join;
mod partition;
mod report;
mod rules;
mod value;

pub use diff::{Options, compare};
pub use error::{Error, Result};
pub use report::{
    CellChange, ColumnReport, Explanation, FORMAT_VERSION, Reading, RepeatedKeys, Report,
    RowCounts, RowExample, SchemaReport, TypeChange,
};
