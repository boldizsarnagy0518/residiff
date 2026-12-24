//! The `residiff` command.

use std::path::PathBuf;
use std::process::ExitCode;

use clap::Parser;
use residiff::{Options, compare};

/// Compare two tables by key and show which changes remain unexplained.
///
/// Exit codes: 0 = no differences, 1 = differences found, 2 = error.
#[derive(Parser)]
#[command(version)]
struct Arguments {
    /// The old file (.csv, .tsv or .parquet)
    old: PathBuf,
    /// The new file (.csv, .tsv or .parquet)
    new: PathBuf,
    /// Key column that identifies a row. For several columns: --key region,id
    #[arg(short, long, required = true, value_delimiter = ',')]
    key: Vec<String>,
    /// Print the report as JSON
    #[arg(long)]
    json: bool,
    /// The character between the columns of CSV files, for example --delimiter ";". Default: comma
    /// or semicolon, found out for each file. No effect on Parquet
    #[arg(long)]
    delimiter: Option<char>,
    /// How many unexplained, added and removed rows to show
    #[arg(long, default_value_t = 5)]
    examples: usize,
    /// Memory for comparing rows, in megabytes (a guideline, not an exact limit)
    #[arg(long, default_value_t = 1024)]
    memory: u64,
}

fn main() -> ExitCode {
    let arguments = Arguments::parse();
    let options = Options {
        examples: arguments.examples,
        memory_mb: arguments.memory,
        delimiter: arguments.delimiter,
    };
    match compare(&arguments.old, &arguments.new, &arguments.key, &options) {
        Ok(report) => {
            if arguments.json {
                println!("{}", report.to_json());
            } else {
                print!("{}", report.to_text());
            }
            ExitCode::from(u8::from(!report.is_equal()))
        }
        Err(error) => {
            eprintln!("error: {error}");
            ExitCode::from(2)
        }
    }
}
