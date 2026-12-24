//! One cell of a table, and the rules for deciding which type a column has.
//!
//! CSV files carry no types. Their cells are kept as raw text while reading; the type of a column
//! is known only after its last row has been seen. [`convert`] then turns the raw text
//! into a typed value.

use std::cmp::Ordering;
use std::fmt;

use jiff::civil::DateTime;
use jiff::tz::TimeZone;
use jiff::{SignedDuration, Timestamp};

pub const MICROS_PER_SECOND: i64 = 1_000_000;
pub const MICROS_PER_DAY: i64 = 86_400 * MICROS_PER_SECOND;

/// Numbers with more digits than this are treated as floating point.
const MAX_DECIMAL_DIGITS: usize = 36;

#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    Null,
    Bool(bool),
    Int(i64),
    Decimal(Decimal),
    Float(f64),
    /// Days since 1970-01-01.
    Date(i32),
    /// Microseconds since 1970-01-01 00:00:00, without a time zone.
    Timestamp(i64),
    Text(String),
}

/// An exact decimal number: `digits / 10^scale`, always without trailing zeros, so that
/// 1.50 and 1.5 are the same value.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Decimal {
    pub digits: i128,
    pub scale: u32,
}

impl Decimal {
    pub fn new(mut digits: i128, mut scale: u32) -> Self {
        while scale > 0 && digits % 10 == 0 {
            digits /= 10;
            scale -= 1;
        }
        Decimal { digits, scale }
    }

    fn parse(text: &str) -> Option<Self> {
        let (whole, fraction) = text.split_once('.')?;
        let digits: i128 = format!("{whole}{fraction}").parse().ok()?;
        Some(Decimal::new(digits, fraction.len() as u32))
    }

    pub fn to_f64(self) -> f64 {
        // Both numbers are exact in f64 up to these sizes, so dividing them gives the closest f64.
        if self.digits.unsigned_abs() < 1 << 53 && self.scale <= 22 {
            return self.digits as f64 / 10f64.powi(self.scale as i32);
        }
        // For larger numbers, going through text is slower but still gives the closest f64.
        self.to_string().parse().unwrap_or(f64::NAN)
    }
}

impl fmt::Display for Decimal {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if self.scale == 0 {
            return write!(f, "{}", self.digits);
        }
        let sign = if self.digits < 0 { "-" } else { "" };
        let width = self.scale as usize + 1;
        let digits = format!("{:0width$}", self.digits.unsigned_abs());
        let (whole, fraction) = digits.split_at(digits.len() - self.scale as usize);
        write!(f, "{sign}{whole}.{fraction}")
    }
}

/// The type of a whole column.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ColumnType {
    /// No value seen: every cell is missing.
    Empty,
    Bool,
    Int,
    Decimal,
    Float,
    Date,
    Timestamp,
    Text,
}

impl ColumnType {
    pub fn name(self) -> &'static str {
        match self {
            ColumnType::Empty => "empty",
            ColumnType::Bool => "boolean",
            ColumnType::Int => "integer",
            ColumnType::Decimal => "decimal",
            ColumnType::Float => "float",
            ColumnType::Date => "date",
            ColumnType::Timestamp => "timestamp",
            ColumnType::Text => "text",
        }
    }

    /// The narrowest type that can hold values of both types. Used for the cells of one CSV column
    /// and for the two sides of a comparison.
    pub fn combine(self, other: ColumnType) -> ColumnType {
        use ColumnType::{Date, Decimal, Empty, Float, Int, Text, Timestamp};
        match (self, other) {
            (a, b) if a == b => a,
            (Empty, x) | (x, Empty) => x,
            (Int, Decimal) | (Decimal, Int) => Decimal,
            (Float, Int | Decimal) | (Int | Decimal, Float) => Float,
            (Date, Timestamp) | (Timestamp, Date) => Timestamp,
            _ => Text,
        }
    }
}

/// The type a single piece of CSV text looks like. Text that would lose information as a
/// number, such as `007` or `+5`, stays text.
pub fn type_of_text(text: &str) -> ColumnType {
    let bytes = text.as_bytes();
    let unsigned = bytes.strip_prefix(b"-").unwrap_or(bytes);
    let Some(first) = unsigned.first() else {
        return ColumnType::Text;
    };
    if !first.is_ascii_digit() {
        return ColumnType::Text;
    }
    let whole_len = unsigned.iter().take_while(|b| b.is_ascii_digit()).count();
    let rest = &unsigned[whole_len..];
    let leading_zero = whole_len > 1 && *first == b'0';

    if rest.is_empty() && !leading_zero {
        return if text.parse::<i64>().is_ok() {
            ColumnType::Int
        } else {
            ColumnType::Text
        };
    }
    if let Some(fraction) = rest.strip_prefix(b".")
        && !leading_zero
        && !fraction.is_empty()
        && fraction.iter().all(u8::is_ascii_digit)
    {
        return if whole_len + fraction.len() <= MAX_DECIMAL_DIGITS {
            ColumnType::Decimal
        } else {
            ColumnType::Float
        };
    }
    if !leading_zero && rest.iter().any(|b| matches!(b, b'e' | b'E')) {
        return if text.parse::<f64>().is_ok_and(f64::is_finite) {
            ColumnType::Float
        } else {
            ColumnType::Text
        };
    }
    if whole_len == 4 && rest.first() == Some(&b'-') && bytes[0] != b'-' {
        if parse_date(text).is_some() {
            return ColumnType::Date;
        }
        if parse_timestamp(text).is_some() {
            return ColumnType::Timestamp;
        }
    }
    ColumnType::Text
}

/// Do the numbers of a CSV column use a decimal comma, as in `2,50`? `1,234` could be either a decimal
/// or a whole number with a thousands separator. The exact limits are in bench/SPEC.md.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DecimalComma {
    Yes,
    Unclear,
    No,
}

impl DecimalComma {
    pub fn name(self) -> &'static str {
        match self {
            DecimalComma::Yes => "yes",
            DecimalComma::Unclear => "unclear",
            DecimalComma::No => "no",
        }
    }
}

/// Counts the cells of one CSV column to find out if it uses decimal commas.
#[derive(Debug, Clone, Default)]
pub struct CommaCounts {
    cells: u64,
    integers: u64,
    comma_numbers: u64,
    /// Comma numbers whose comma cannot be a thousands separator.
    clear: u64,
}

impl CommaCounts {
    const MIN_NUMBERS: u64 = 3;

    /// Missing cells and words for missing values must be left out by the caller.
    pub fn add(&mut self, text: &str) {
        self.cells += 1;
        // Most cells of a text column start with a letter, so this check saves time.
        if !text.starts_with(|c: char| c == '-' || c.is_ascii_digit()) {
            return;
        }
        if let Some((whole, fraction)) = split_comma_number(text) {
            self.comma_numbers += 1;
            self.clear += u64::from(whole == "0" || whole.len() > 3 || fraction.len() != 3);
        } else if type_of_text(text) == ColumnType::Int {
            self.integers += 1;
        }
    }

    pub fn answer(&self) -> DecimalComma {
        let numbers = self.comma_numbers + self.integers;
        if self.comma_numbers < Self::MIN_NUMBERS || numbers * 10 < self.cells * 9 {
            DecimalComma::No
        } else if numbers == self.cells
            && self.clear >= Self::MIN_NUMBERS
            && self.clear * 10 >= self.comma_numbers
        {
            DecimalComma::Yes
        } else {
            DecimalComma::Unclear
        }
    }
}

/// The digits before and after the comma of a number such as `-1234,50`, without the sign.
fn split_comma_number(text: &str) -> Option<(&str, &str)> {
    let (whole, fraction) = text.strip_prefix('-').unwrap_or(text).split_once(',')?;
    let only_digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    let leading_zero = whole.len() > 1 && whole.starts_with('0');
    let valid = only_digits(whole)
        && only_digits(fraction)
        && !leading_zero
        && whole.len() + fraction.len() <= MAX_DECIMAL_DIGITS;
    valid.then_some((whole, fraction))
}

fn parse_date(text: &str) -> Option<i32> {
    if text.len() != 10 {
        return None;
    }
    let date: jiff::civil::Date = text.parse().ok()?;
    days_since_epoch(date)
}

fn days_since_epoch(date: jiff::civil::Date) -> Option<i32> {
    let micros = micros_since_epoch(date.at(0, 0, 0, 0))?;
    i32::try_from(micros / MICROS_PER_DAY).ok()
}

fn micros_since_epoch(datetime: DateTime) -> Option<i64> {
    let timestamp = TimeZone::UTC.to_timestamp(datetime).ok()?;
    Some(timestamp.as_microsecond())
}

/// Accepts `2026-03-05 14:20`, optional seconds and fraction, `T` instead of the space, and an
/// optional `Z` or `+02:00` at the end. A time with an offset is converted to UTC.
fn parse_timestamp(text: &str) -> Option<i64> {
    if text.len() < 16 || !matches!(text.as_bytes()[10], b' ' | b'T') {
        return None;
    }
    // Everything after the date and hour can only contain a sign if there is an offset.
    let has_offset = text.ends_with('Z') || text[13..].contains(['+', '-']);
    if has_offset {
        let timestamp: Timestamp = text.parse().ok()?;
        Some(timestamp.as_microsecond())
    } else {
        micros_since_epoch(text.parse().ok()?)
    }
}

/// Words that programs write for a missing value.
const MISSING_WORDS: [&str; 12] = [
    "n/a", "na", "#n/a", "null", "none", "nil", "nan", "-", "--", "?", "missing", "unknown",
];

/// A number column with a few `N/A` cells is still a number column. So these words do not take part in
/// finding the type of a column. The cells themselves stay text and are compared as such.
pub fn is_missing_word(text: &str) -> bool {
    MISSING_WORDS
        .iter()
        .any(|word| text.eq_ignore_ascii_case(word))
}

/// Turns a value into the common type of its column. Text that is not of this type, such as `N/A` in a
/// number column, stays text.
pub fn convert(value: Value, to: ColumnType) -> Value {
    let text = match (value, to) {
        (Value::Text(text), _) => text,
        (Value::Int(i), ColumnType::Decimal) => return Value::Decimal(Decimal::new(i.into(), 0)),
        (Value::Int(i), ColumnType::Float) => return Value::Float(i as f64),
        (Value::Decimal(d), ColumnType::Float) => return Value::Float(d.to_f64()),
        (Value::Date(d), ColumnType::Timestamp) => {
            return Value::Timestamp(i64::from(d) * MICROS_PER_DAY);
        }
        (Value::Null, _) => return Value::Null,
        (other, ColumnType::Text) => return Value::Text(other.to_string()),
        (other, _) => return other,
    };
    let parsed = match to {
        ColumnType::Int => text.parse().ok().map(Value::Int),
        ColumnType::Decimal => Decimal::parse(&text)
            .or_else(|| Some(Decimal::new(text.parse().ok()?, 0)))
            .map(Value::Decimal),
        ColumnType::Float => text.parse().ok().map(Value::Float),
        ColumnType::Date => parse_date(&text).map(Value::Date),
        ColumnType::Timestamp => parse_date(&text)
            .map(|days| i64::from(days) * MICROS_PER_DAY)
            .or_else(|| parse_timestamp(&text))
            .map(Value::Timestamp),
        ColumnType::Text | ColumnType::Bool | ColumnType::Empty => None,
    };
    parsed.unwrap_or(Value::Text(text))
}

/// Like [`convert`], for a column with decimal commas. If the other file made it a text column, the text
/// stays as it is.
pub fn convert_decimal_comma(value: Value, to: ColumnType) -> Value {
    match value {
        Value::Text(text)
            if matches!(to, ColumnType::Decimal | ColumnType::Float)
                && split_comma_number(&text).is_some() =>
        {
            convert(Value::Text(text.replace(',', ".")), to)
        }
        other => convert(other, to),
    }
}

/// Brings a key value into one form, so that key `1` in a CSV file finds key `1` in a Parquet file.
///
/// This works on single values, because keys decide where a row is stored, and that happens before the
/// column type is known. The price: in a text key column, `1` and `1.0` count as the same key.
pub fn canonical_key(value: Value) -> Value {
    match value {
        Value::Text(text) => match type_of_text(&text) {
            ColumnType::Text => Value::Text(text),
            other => canonical_key(convert(Value::Text(text), other)),
        },
        Value::Decimal(d) if d.scale == 0 => match i64::try_from(d.digits) {
            Ok(i) => Value::Int(i),
            Err(_) => Value::Decimal(d),
        },
        Value::Float(f) if f.fract() == 0.0 && f.abs() < 9e15 => Value::Int(f as i64),
        Value::Date(d) => Value::Timestamp(i64::from(d) * MICROS_PER_DAY),
        other => other,
    }
}

impl Value {
    pub fn is_null(&self) -> bool {
        matches!(self, Value::Null)
    }

    /// The value as a number, for rules that calculate. Exact enough for comparing with a tolerance.
    pub fn as_f64(&self) -> Option<f64> {
        match self {
            Value::Int(i) => Some(*i as f64),
            Value::Decimal(d) => Some(d.to_f64()),
            Value::Float(f) if f.is_finite() => Some(*f),
            _ => None,
        }
    }

    pub fn as_text(&self) -> Option<&str> {
        match self {
            Value::Text(text) => Some(text),
            _ => None,
        }
    }

    /// Dates and timestamps in microseconds since 1970.
    pub fn as_micros(&self) -> Option<i64> {
        match self {
            Value::Date(d) => Some(i64::from(*d) * MICROS_PER_DAY),
            Value::Timestamp(t) => Some(*t),
            _ => None,
        }
    }

    /// Equality for finding changes. Two missing values are equal, and so are two NaN values;
    /// otherwise comparing a file with itself would report changes.
    pub fn same_as(&self, other: &Value) -> bool {
        match (self, other) {
            (Value::Float(a), Value::Float(b)) => a == b || (a.is_nan() && b.is_nan()),
            _ => self == other,
        }
    }

    /// A stable order, used only to pick the same example rows on every run.
    pub fn order(&self, other: &Value) -> Ordering {
        match (self, other) {
            (Value::Int(a), Value::Int(b)) => a.cmp(b),
            (Value::Timestamp(a), Value::Timestamp(b)) => a.cmp(b),
            (Value::Text(a), Value::Text(b)) => a.cmp(b),
            _ => match (self.as_f64(), other.as_f64()) {
                (Some(a), Some(b)) => a.total_cmp(&b),
                _ => self.to_string().cmp(&other.to_string()),
            },
        }
    }
}

impl fmt::Display for Value {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Value::Null => write!(f, "(missing)"),
            Value::Bool(b) => write!(f, "{b}"),
            Value::Int(i) => write!(f, "{i}"),
            Value::Decimal(d) => write!(f, "{d}"),
            Value::Float(x) => write!(f, "{x}"),
            Value::Date(d) => match to_datetime(i64::from(*d) * MICROS_PER_DAY) {
                Some(datetime) => write!(f, "{}", datetime.date()),
                None => write!(f, "day {d}"),
            },
            Value::Timestamp(t) => match to_datetime(*t) {
                Some(datetime) => write!(f, "{} {}", datetime.date(), datetime.time()),
                None => write!(f, "{t} µs"),
            },
            Value::Text(text) => write!(f, "{text}"),
        }
    }
}

/// Calendar date and time for microseconds since 1970, or `None` outside the supported years.
pub fn to_datetime(micros: i64) -> Option<DateTime> {
    let epoch = DateTime::constant(1970, 1, 1, 0, 0, 0, 0);
    epoch.checked_add(SignedDuration::from_micros(micros)).ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn text_types() {
        let cases = [
            ("5", ColumnType::Int),
            ("-5", ColumnType::Int),
            ("0", ColumnType::Int),
            ("007", ColumnType::Text),
            ("+5", ColumnType::Text),
            ("1.50", ColumnType::Decimal),
            ("0.5", ColumnType::Decimal),
            ("00.5", ColumnType::Text),
            ("1.", ColumnType::Text),
            ("1e5", ColumnType::Float),
            ("99999999999999999999", ColumnType::Text),
            ("2026-03-05", ColumnType::Date),
            ("2026-13-05", ColumnType::Text),
            ("2026-03-05 14:20:00", ColumnType::Timestamp),
            ("2026-03-05T14:20:00.123456", ColumnType::Timestamp),
            ("2026-03-05T14:20:00Z", ColumnType::Timestamp),
            ("2026-03-05 14:20", ColumnType::Timestamp),
            ("-", ColumnType::Text),
            ("", ColumnType::Text),
            ("12 apples", ColumnType::Text),
            ("árvíztűrő", ColumnType::Text),
            ("2026-é3-05 14:20", ColumnType::Text),
        ];
        for (text, expected) in cases {
            assert_eq!(type_of_text(text), expected, "{text}");
        }
    }

    fn comma_answer(cells: &[&str]) -> DecimalComma {
        let mut counts = CommaCounts::default();
        cells.iter().for_each(|cell| counts.add(cell));
        counts.answer()
    }

    #[test]
    fn decimal_commas_need_three_clear_numbers() {
        assert_eq!(
            comma_answer(&["2,50", "0,125", "1234,567"]),
            DecimalComma::Yes
        );
        assert_eq!(
            comma_answer(&["-2,50", "7", "-3,1", "0,5"]),
            DecimalComma::Yes
        );
        assert_eq!(comma_answer(&["2,50", "0,125", "7"]), DecimalComma::No);
    }

    #[test]
    fn a_comma_that_could_separate_thousands_is_unclear() {
        assert_eq!(
            comma_answer(&["1,234", "12,500", "999,000"]),
            DecimalComma::Unclear
        );
        // Three clear numbers are not enough if they are less than 10% of all.
        let mut cells = vec!["1,234"; 28];
        cells.extend(["0,5", "0,5", "0,5"]);
        assert_eq!(comma_answer(&cells), DecimalComma::Unclear);
        cells.truncate(30);
        cells[..2].fill("0,5");
        assert_eq!(comma_answer(&cells), DecimalComma::Yes);
    }

    #[test]
    fn one_cell_that_does_not_fit_makes_decimal_commas_unclear() {
        let mut cells = vec!["2,50"; 9];
        cells.push("2.50");
        assert_eq!(comma_answer(&cells), DecimalComma::Unclear);
        cells.push("about 3");
        assert_eq!(comma_answer(&cells), DecimalComma::No);
        for other in ["4,17,3", "1.234,50", "02,50", "2,", ",5", "2,5 kg", "+2,5"] {
            assert_eq!(comma_answer(&[other; 5]), DecimalComma::No, "{other}");
        }
    }

    #[test]
    fn a_decimal_comma_is_read_as_a_number() {
        let read = |to| convert_decimal_comma(Value::Text("-2,50".into()), to);
        assert_eq!(
            read(ColumnType::Decimal),
            Value::Decimal(Decimal::new(-25, 1))
        );
        assert_eq!(read(ColumnType::Float), Value::Float(-2.5));
        assert_eq!(read(ColumnType::Text), Value::Text("-2,50".into()));
    }

    #[test]
    fn decimals_ignore_trailing_zeros_and_print_exactly() {
        let parse = |s: &str| Decimal::parse(s).unwrap();
        assert_eq!(parse("1.50"), parse("1.5"));
        assert_eq!(parse("-0.05").to_string(), "-0.05");
        assert_eq!(parse("12.340").to_string(), "12.34");
        assert_eq!(parse("3.0").to_string(), "3");
    }

    #[test]
    fn a_missing_word_stays_text_in_a_number_column() {
        let word = Value::Text("N/A".into());
        assert_eq!(convert(word.clone(), ColumnType::Int), word);
        assert_eq!(convert(word.clone(), ColumnType::Timestamp), word);
    }

    #[test]
    fn times_with_offsets_are_compared_in_utc() {
        let parse = |s: &str| convert(Value::Text(s.into()), ColumnType::Timestamp);
        assert_eq!(
            parse("2026-03-05T14:20:00+02:00"),
            parse("2026-03-05 12:20:00")
        );
        assert_eq!(parse("2026-03-05"), parse("2026-03-05 00:00:00"));
        assert_eq!(parse("2026-03-05 14:20").to_string(), "2026-03-05 14:20:00");
    }

    #[test]
    fn keys_match_across_file_types() {
        assert_eq!(canonical_key(Value::Text("1".into())), Value::Int(1));
        assert_eq!(canonical_key(Value::Float(1.0)), Value::Int(1));
        let text = Value::Text("007".into());
        assert_eq!(canonical_key(text.clone()), text);
    }
}
