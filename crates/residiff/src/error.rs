//! The one error type of this library.

use std::io;

/// Everything that can stop a comparison. Each message says which file or column is affected.
#[derive(Debug, thiserror::Error)]
pub enum Error {
    #[error("cannot open {path}: {source}")]
    Open { path: String, source: io::Error },

    #[error("cannot read {path}: {message}")]
    Read { path: String, message: String },

    #[error("{path}: unknown file type, expected .csv, .tsv, .parquet or .pq")]
    UnknownFileType { path: String },

    #[error(
        "{path}: commas and semicolons could both separate the columns, please say which one does"
    )]
    UnclearDelimiter { path: String },

    #[error("{delimiter:?} cannot separate columns, expected one ASCII character such as ;")]
    BadDelimiter { delimiter: char },

    #[error("{path}: column `{column}` appears more than once")]
    RepeatedColumn { path: String, column: String },

    #[error("no key column given")]
    NoKey,

    #[error("{path}: key column `{column}` not found (columns: {available})")]
    MissingKey {
        path: String,
        column: String,
        available: String,
    },

    #[error("{path}: key column `{column}` has type {type_name}, which cannot be used as a key")]
    UnsupportedKey {
        path: String,
        column: String,
        type_name: String,
    },

    #[error("problem with a temporary file: {0}")]
    TemporaryFile(#[from] io::Error),
}

pub type Result<T> = std::result::Result<T, Error>;
