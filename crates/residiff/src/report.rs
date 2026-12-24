//! The result of a comparison, as data (for JSON) and as text (for the terminal).

use std::fmt::Write;

use serde::Serialize;
use serde_json::Value as Json;

use crate::value::{DecimalComma, Value};

/// Raised when a field is removed or changes its meaning. New fields do not raise it.
pub const FORMAT_VERSION: u32 = 1;

#[derive(Debug, Serialize)]
pub struct Report {
    pub format_version: u32,
    pub old: String,
    pub new: String,
    pub key: Vec<String>,
    pub rows: RowCounts,
    pub repeated_keys: RepeatedKeys,
    /// The rows that matter most: changed rows with at least one change that no rule explains.
    pub unexplained_examples: Vec<RowExample>,
    pub added_examples: Vec<Vec<String>>,
    pub removed_examples: Vec<Vec<String>>,
    pub columns: Vec<ColumnReport>,
    pub schema: SchemaReport,
}

#[derive(Debug, Serialize)]
pub struct RowCounts {
    pub old: u64,
    pub new: u64,
    pub changed: u64,
    /// Changed rows with at least one change that no reported rule explains.
    pub unexplained: u64,
    pub added: u64,
    pub removed: u64,
}

/// Keys that appear more than once. Their rows cannot be matched one to one, so they are counted here
/// and nowhere else.
#[derive(Debug, Default, Serialize)]
pub struct RepeatedKeys {
    pub in_old: u64,
    pub in_new: u64,
    /// Repeated keys whose sets of rows are not the same on both sides.
    pub different: u64,
    pub examples: Vec<Vec<String>>,
}

#[derive(Debug, Serialize)]
pub struct RowExample {
    pub key: Vec<String>,
    pub changes: Vec<CellChange>,
}

#[derive(Debug, Serialize)]
pub struct CellChange {
    pub column: String,
    /// `null` stands for a missing value.
    pub old: Option<String>,
    pub new: Option<String>,
}

#[derive(Debug, Serialize)]
pub struct ColumnReport {
    pub name: String,
    #[serde(rename = "type")]
    pub column_type: &'static str,
    pub changed: u64,
    pub unexplained: u64,
    pub explanations: Vec<Explanation>,
    /// Hints for a column without an explanation. The changes they fit still count as unexplained.
    pub partial_patterns: Vec<PartialPattern>,
}

#[derive(Debug, Serialize)]
pub struct Explanation {
    /// More than one reading means that the data does not tell them apart.
    pub readings: Vec<Reading>,
    /// Changes that this explanation fits.
    pub explained: u64,
    /// `explained` as a share of all changes in the column.
    pub coverage: f64,
    /// Rows that should have changed under the first reading but did not.
    pub not_changed: u64,
    /// Only for `value_replaced`: rows that had the replaced value in the old file.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub rows_with_old_value: Option<u64>,
    pub examples: Vec<RowExample>,
    pub counterexamples: Vec<RowExample>,
}

/// A rule that fits a part of a column's changes, but too few to explain the column.
#[derive(Debug, Serialize)]
pub struct PartialPattern {
    /// More than one reading means that the data does not tell them apart.
    pub readings: Vec<Reading>,
    pub fits: u64,
    /// `fits` as a share of all changes in the column.
    pub share: f64,
    /// Rows that should have changed under the first reading but did not.
    pub not_changed: u64,
    /// Only for `value_replaced`: rows that had the replaced value in the old file.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub rows_with_old_value: Option<u64>,
    pub examples: Vec<RowExample>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Reading {
    pub rule: &'static str,
    pub params: Json,
    /// Details that the data does not tell apart, such as several daylight-saving calendars.
    pub variants: Vec<String>,
    pub description: String,
}

#[derive(Debug, Default, Serialize)]
pub struct SchemaReport {
    pub only_in_old: Vec<String>,
    pub only_in_new: Vec<String>,
    pub type_changes: Vec<TypeChange>,
    /// Columns with decimal commas such as `2,50`, or with commas that could mean two things.
    pub decimal_commas: Vec<CommaColumn>,
    /// Columns with a type this tool cannot compare, such as lists.
    pub not_compared: Vec<String>,
}

#[derive(Debug, Serialize)]
pub struct TypeChange {
    pub column: String,
    pub old: String,
    pub new: String,
}

/// `yes`, `unclear` or `no` for each file, see [`DecimalComma`].
#[derive(Debug, Serialize)]
pub struct CommaColumn {
    pub column: String,
    pub old: &'static str,
    pub new: &'static str,
}

impl Report {
    /// True if both files have the same columns and the same rows, in any order.
    pub fn is_equal(&self) -> bool {
        let rows = &self.rows;
        let schema = &self.schema;
        rows.changed + rows.added + rows.removed + self.repeated_keys.different == 0
            && schema.only_in_old.is_empty()
            && schema.only_in_new.is_empty()
            && schema.type_changes.is_empty()
    }

    pub fn to_json(&self) -> String {
        // A struct of numbers, texts and lists can always be turned into JSON.
        serde_json::to_string_pretty(self).unwrap_or_default()
    }

    /// The report for the terminal. What remains unexplained comes first.
    pub fn to_text(&self) -> String {
        let mut out = String::new();
        // Writing to a String cannot fail, so the result of `write_text` carries no information.
        let _ = self.write_text(&mut out);
        out
    }

    fn write_text(&self, out: &mut String) -> std::fmt::Result {
        let rows = &self.rows;
        let key = self.key.join(", ");
        writeln!(out, "{} → {}   key: {key}\n", self.old, self.new)?;

        if self.is_equal() {
            writeln!(out, "No differences in {} rows.", number(rows.old))?;
            return self.write_how_read(out);
        }

        // 1. The main result.
        if rows.changed == 0 {
            writeln!(out, "No rows changed.")?;
        } else {
            writeln!(
                out,
                "{} changed, {} unexplained",
                count(rows.changed, "row"),
                if rows.unexplained == 0 {
                    "none remain".to_string()
                } else {
                    format!("{} remain", number(rows.unexplained))
                },
            )?;
            for example in &self.unexplained_examples {
                writeln!(out, "  {}", example_line(example, true))?;
            }
            let hidden = rows.unexplained - self.unexplained_examples.len() as u64;
            if hidden > 0 && !self.unexplained_examples.is_empty() {
                writeln!(out, "  … and {} more", number(hidden))?;
            }
        }

        // 2. Rows without a partner, on their own line.
        writeln!(
            out,
            "\n{} added, {} removed   ({} → {} rows)",
            count(rows.added, "row"),
            number(rows.removed),
            number(rows.old),
            number(rows.new)
        )?;
        for (label, examples) in [
            ("added", &self.added_examples),
            ("removed", &self.removed_examples),
        ] {
            if !examples.is_empty() {
                let keys: Vec<String> = examples.iter().map(|k| k.join(", ")).collect();
                writeln!(out, "  {label}, e.g. {}", keys.join("; "))?;
            }
        }
        let repeated = &self.repeated_keys;
        if repeated.in_old + repeated.in_new > 0 {
            writeln!(
                out,
                "Repeated keys: {} in old, {} in new; {} differ. Their rows are not matched.",
                number(repeated.in_old),
                number(repeated.in_new),
                number(repeated.different)
            )?;
            let keys: Vec<String> = repeated.examples.iter().map(|k| k.join(", ")).collect();
            writeln!(out, "  e.g. {}", keys.join("; "))?;
        }

        // 3. Explanations, column by column.
        for column in &self.columns {
            writeln!(
                out,
                "\n{} ({}): {}",
                column.name,
                column.column_type,
                count(column.changed, "change")
            )?;
            if !column.partial_patterns.is_empty() {
                writeln!(out, "  no rule fits, but see the partial patterns below")?;
            } else if column.explanations.is_empty() {
                writeln!(out, "  no rule fits")?;
            }
            for explanation in &column.explanations {
                write_explanation(out, column, explanation)?;
            }
            if !column.explanations.is_empty() && column.unexplained > 0 {
                writeln!(out, "  unexplained: {}", number(column.unexplained))?;
            }
        }

        // 4. Partial patterns.
        self.write_partial_patterns(out)?;

        // 5. Columns that exist on one side only or changed their type.
        let schema = &self.schema;
        for (label, columns) in [
            ("Columns only in old", &schema.only_in_old),
            ("Columns only in new", &schema.only_in_new),
        ] {
            if !columns.is_empty() {
                writeln!(out, "\n{label}: {}", columns.join(", "))?;
            }
        }
        for change in &schema.type_changes {
            writeln!(
                out,
                "\nType of {}: {} → {}",
                change.column, change.old, change.new
            )?;
        }
        self.write_how_read(out)
    }

    fn write_partial_patterns(&self, out: &mut String) -> std::fmt::Result {
        let mut title = "\nPartial patterns. They fit too few changes to explain a column, so these rows still count as unexplained.\n";
        for column in &self.columns {
            for pattern in &column.partial_patterns {
                write!(out, "{title}")?;
                title = "";
                let readings: Vec<String> = pattern.readings.iter().map(reading_line).collect();
                writeln!(
                    out,
                    "  {}: {} of the changes ({} of {}) are consistent with: {}",
                    column.name,
                    percent(pattern.share),
                    number(pattern.fits),
                    number(column.changed),
                    readings.join(", or: "),
                )?;
                if let Some(rows) = pattern.rows_with_old_value {
                    writeln!(
                        out,
                        "    but of {} with the old value, {} kept it and {} changed to something else",
                        count(rows, "row"),
                        number(pattern.not_changed),
                        number(rows - pattern.fits - pattern.not_changed)
                    )?;
                } else if pattern.not_changed > 0 {
                    writeln!(
                        out,
                        "    but {} of {} rows it applies to did not change",
                        number(pattern.not_changed),
                        number(pattern.fits + pattern.not_changed)
                    )?;
                }
                for example in &pattern.examples {
                    writeln!(out, "    example  {}", example_line(example, false))?;
                }
            }
        }
        Ok(())
    }

    /// What the reader has to know about how the columns were read.
    fn write_how_read(&self, out: &mut String) -> std::fmt::Result {
        for column in &self.schema.decimal_commas {
            let (yes, unclear) = (DecimalComma::Yes.name(), DecimalComma::Unclear.name());
            let is_unclear = [column.old, column.new].contains(&unclear);
            let answer = if is_unclear { unclear } else { yes };
            let files = match (column.old == answer, column.new == answer) {
                (true, true) => "both files",
                (true, false) => "the old file",
                _ => "the new file",
            };
            let name = &column.column;
            if is_unclear {
                writeln!(
                    out,
                    "\nCompared as text: {name}. It is not clear if the commas in {files} are decimal commas."
                )?;
            } else {
                writeln!(out, "\nDecimal commas in {files}: {name}")?;
            }
        }
        if !self.schema.not_compared.is_empty() {
            let columns = self.schema.not_compared.join(", ");
            writeln!(out, "\nNot compared (type not supported): {columns}")?;
        }
        Ok(())
    }
}

fn write_explanation(
    out: &mut String,
    column: &ColumnReport,
    explanation: &Explanation,
) -> std::fmt::Result {
    match explanation.readings.as_slice() {
        [only] => writeln!(out, "  consistent with: {}", reading_line(only))?,
        several => {
            writeln!(
                out,
                "  consistent with any of these, the data does not tell them apart:"
            )?;
            for reading in several {
                writeln!(out, "    - {}", reading_line(reading))?;
            }
        }
    }
    let expected = explanation.explained + explanation.not_changed;
    writeln!(
        out,
        "    fits {} of {} ({})",
        number(explanation.explained),
        count(column.changed, "change"),
        percent(explanation.coverage),
    )?;
    if let Some(rows) = explanation.rows_with_old_value {
        writeln!(
            out,
            "    all {} with the old value changed to the new one, none kept it",
            count(rows, "row")
        )?;
    } else if explanation.not_changed > 0 {
        writeln!(
            out,
            "    but {} of {} rows it applies to did not change",
            number(explanation.not_changed),
            number(expected)
        )?;
    } else {
        writeln!(out, "    every row it applies to changed")?;
    }
    for example in &explanation.examples {
        writeln!(out, "    example  {}", example_line(example, false))?;
    }
    for example in &explanation.counterexamples {
        writeln!(out, "    against  {}", example_line(example, false))?;
    }
    Ok(())
}

fn reading_line(reading: &Reading) -> String {
    match reading.variants.as_slice() {
        [] => reading.description.clone(),
        [only] => format!("{} ({only})", reading.description),
        [first @ .., last] => {
            format!("{} ({} or {last})", reading.description, first.join(", "))
        }
    }
}

fn example_line(example: &RowExample, with_column: bool) -> String {
    let changes: Vec<String> = example
        .changes
        .iter()
        .map(|change| {
            let name = if with_column {
                format!("{}: ", change.column)
            } else {
                String::new()
            };
            if change.old == change.new {
                format!("{name}{} unchanged", shown(change.old.as_deref()))
            } else {
                format!(
                    "{name}{} → {}",
                    shown(change.old.as_deref()),
                    shown(change.new.as_deref())
                )
            }
        })
        .collect();
    format!("{}   {}", example.key.join(", "), changes.join("   "))
}

/// Makes spaces at the edges and invisible characters visible, and shortens long texts.
fn shown(text: Option<&str>) -> String {
    const LONGEST: usize = 60;
    let Some(text) = text else {
        return "(missing)".to_string();
    };
    let needs_quotes = text.trim() != text || text.contains("  ") || text.is_empty();
    let mut line = if needs_quotes || text.chars().any(char::is_control) {
        format!("{text:?}")
    } else {
        text.to_string()
    };
    if line.chars().count() > LONGEST {
        line = line.chars().take(LONGEST).collect::<String>() + "…";
    }
    line
}

/// How a cell appears in JSON: its text, or `null` if the value is missing.
pub fn cell_text(value: &Value) -> Option<String> {
    (!value.is_null()).then(|| value.to_string())
}

/// `4,012`
fn number(n: u64) -> String {
    let digits = n.to_string();
    let mut out = String::new();
    for (i, digit) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(digit);
    }
    out
}

/// `1 row`, `4,012 rows`
fn count(n: u64, noun: &str) -> String {
    let plural = if n == 1 { "" } else { "s" };
    format!("{} {noun}{plural}", number(n))
}

/// Never rounds up to 100% while something is left over.
fn percent(share: f64) -> String {
    let rounded = (share * 1000.0).floor() / 10.0;
    format!("{rounded}%")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers_and_shares() {
        assert_eq!(number(0), "0");
        assert_eq!(number(999), "999");
        assert_eq!(number(1_234_567), "1,234,567");
        assert_eq!(count(1, "row"), "1 row");
        assert_eq!(percent(1.0), "100%");
        assert_eq!(percent(0.99999), "99.9%");
    }

    #[test]
    fn invisible_differences_become_visible() {
        assert_eq!(shown(Some("abc ")), "\"abc \"");
        assert_eq!(shown(Some("abc")), "abc");
        assert_eq!(shown(None), "(missing)");
    }
}
