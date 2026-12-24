//! Special files: quoting, missing values, repeated keys, mixed formats, little memory.

use std::fs::File;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use arrow::array::{
    ArrayRef, Decimal128Array, Float32Array, Float64Array, Int32Array, RecordBatch,
};
use arrow::array::{Int64Array, ListArray, StringArray, TimestampMillisecondArray};
use arrow::datatypes::Int32Type;
use parquet::arrow::ArrowWriter;
use residiff::{Error, Options, Report, compare};
use tempfile::TempDir;

fn write(folder: &TempDir, name: &str, content: &str) -> PathBuf {
    let path = folder.path().join(name);
    std::fs::write(&path, content).unwrap();
    path
}

fn write_parquet(folder: &TempDir, name: &str, columns: Vec<(&str, ArrayRef)>) -> PathBuf {
    let path = folder.path().join(name);
    let batch = RecordBatch::try_from_iter(columns).unwrap();
    let mut writer =
        ArrowWriter::try_new(File::create(&path).unwrap(), batch.schema(), None).unwrap();
    writer.write(&batch).unwrap();
    writer.close().unwrap();
    path
}

fn diff(old: &Path, new: &Path) -> Report {
    compare(old, new, &["id".to_string()], &Options::default()).unwrap()
}

fn diff_text(old: &str, new: &str) -> Report {
    let folder = TempDir::new().unwrap();
    diff(
        &write(&folder, "old.csv", old),
        &write(&folder, "new.csv", new),
    )
}

#[test]
fn quotes_line_breaks_and_byte_order_mark() {
    let report = diff_text(
        "\u{feff}id,note\n1,\"a, \"\"b\"\"\nc\"\n2,x\n",
        "id,note\r\n2,x\r\n1,\"a, \"\"b\"\"\nc\"\r\n",
    );
    assert!(report.is_equal(), "{}", report.to_text());
}

#[test]
fn numbers_are_compared_as_numbers_but_codes_as_text() {
    let report = diff_text(
        "id,n,code\n1,1.50,007\n2,2,008\n",
        "id,n,code\n1,1.5,7\n2,2.0,008\n",
    );
    assert_eq!(report.rows.changed, 1);
    assert_eq!(report.columns.len(), 1);
    assert_eq!(report.columns[0].name, "code");
}

#[test]
fn empty_tables() {
    assert!(diff_text("id,a\n", "id,a\n").is_equal());
    let report = diff_text("id,a\n", "id,a\n1,2\n");
    assert_eq!((report.rows.added, report.rows.changed), (1, 0));
}

#[test]
fn schema_differences_alone_are_differences() {
    let report = diff_text("id,a,b\n1,2,3\n", "id,b,c\n1,3,4\n");
    assert_eq!(report.schema.only_in_old, ["a"]);
    assert_eq!(report.schema.only_in_new, ["c"]);
    assert!(!report.is_equal());
    assert_eq!(report.rows.changed, 0);
}

#[test]
fn repeated_keys_are_counted_and_compared_as_sets() {
    let old = "id,a\n1,x\n1,y\n2,x\n3,x\n3,x\n4,a\n";
    // Key 1: same rows in another order. Key 2: one more row. Key 3: gone.
    let report = diff_text(old, "id,a\n1,y\n1,x\n2,x\n2,x\n4,b\n");
    let repeated = &report.repeated_keys;
    assert_eq!(
        (repeated.in_old, repeated.in_new, repeated.different),
        (2, 2, 2)
    );
    assert_eq!((report.rows.old, report.rows.new), (6, 5));
    assert_eq!(
        (report.rows.changed, report.rows.added, report.rows.removed),
        (1, 0, 0)
    );
}

#[test]
fn missing_keys_match_each_other() {
    assert!(diff_text("id,a\n,1\n2,2\n", "id,a\n2,2\n,1\n").is_equal());
}

#[test]
fn csv_and_parquet_with_the_same_content_are_equal() {
    let folder = TempDir::new().unwrap();
    let csv = write(
        &folder,
        "old.csv",
        "id,price,at,name\n1,1.50,2026-03-05 14:20:00,\n2,,2026-03-06,b\n",
    );
    let parquet = write_parquet(
        &folder,
        "new.parquet",
        vec![
            ("id", Arc::new(Int32Array::from(vec![2, 1]))),
            (
                "price",
                Arc::new(
                    Decimal128Array::from(vec![None, Some(1500)])
                        .with_precision_and_scale(10, 3)
                        .unwrap(),
                ),
            ),
            (
                "at",
                Arc::new(
                    TimestampMillisecondArray::from(vec![1_772_755_200_000, 1_772_720_400_000])
                        .with_timezone("Europe/Budapest"),
                ),
            ),
            ("name", Arc::new(StringArray::from(vec![Some("b"), None]))),
        ],
    );
    let report = diff(&csv, &parquet);
    assert_eq!(report.rows.changed, 0, "{}", report.to_text());
    assert_eq!((report.rows.added, report.rows.removed), (0, 0));
}

#[test]
fn a_smaller_number_type_is_a_schema_change() {
    let folder = TempDir::new().unwrap();
    let id: ArrayRef = Arc::new(Int64Array::from(vec![1, 2]));
    let old = write_parquet(
        &folder,
        "old.parquet",
        vec![
            ("id", id.clone()),
            ("x", Arc::new(Float64Array::from(vec![0.1, 0.5]))),
        ],
    );
    let new = write_parquet(
        &folder,
        "new.parquet",
        vec![
            ("id", id),
            ("x", Arc::new(Float32Array::from(vec![0.1, 0.5]))),
        ],
    );
    let report = diff(&old, &new);
    assert_eq!(report.schema.type_changes[0].new, "float32");
    assert_eq!(report.rows.changed, 1);
}

#[test]
fn lists_are_reported_as_not_compared() {
    let folder = TempDir::new().unwrap();
    let list = ListArray::from_iter_primitive::<Int32Type, _, _>(vec![Some(vec![Some(1)])]);
    let path = write_parquet(
        &folder,
        "a.parquet",
        vec![
            ("id", Arc::new(Int64Array::from(vec![1])) as ArrayRef),
            ("tags", Arc::new(list)),
        ],
    );
    let report = diff(&path, &path);
    assert_eq!(report.schema.not_compared, ["tags"]);
    assert!(report.to_text().contains("Not compared"));
}

/// The only explanation of a column, as (rule, parameters).
fn only_reading(report: &Report, column: &str) -> (&'static str, serde_json::Value) {
    let column = report.columns.iter().find(|c| c.name == column).unwrap();
    assert_eq!(column.explanations.len(), 1, "{}", report.to_text());
    let readings = &column.explanations[0].readings;
    assert_eq!(readings.len(), 1, "{}", report.to_text());
    (readings[0].rule, readings[0].params.clone())
}

#[test]
fn words_for_missing_values_do_not_turn_numbers_into_text() {
    let (mut old, mut new) = (String::from("id,n\n"), String::from("id,n\n"));
    for i in 1..=100 {
        let missing = i % 4 == 0;
        old += &if missing {
            format!("{i},\n")
        } else {
            format!("{i},{i}.50\n")
        };
        new += &if missing {
            format!("{i},N/A\n")
        } else {
            format!("{i},{i}.5\n")
        };
    }
    let report = diff_text(&old, &new);
    assert_eq!(report.rows.changed, 25);
    assert_eq!(report.rows.unexplained, 0);
    assert!(report.schema.type_changes.is_empty());
    let token = serde_json::json!({"token": "N/A", "applied_to": "new"});
    assert_eq!(only_reading(&report, "n"), ("null_equivalent", token));
}

#[test]
fn swapped_columns_name_each_other() {
    let (mut old, mut new) = (String::from("id,a,b\n"), String::from("id,a,b\n"));
    for i in 1..=100 {
        // Not simply a multiple of `i`, because then a factor would explain the change as well.
        let b = i * 37 % 101 + 500;
        old += &format!("{i},{i},{b}\n");
        new += &format!("{i},{b},{i}\n");
    }
    // One row where only column a changed, to a value of its own.
    old += "101,5,6\n";
    new += "101,9,6\n";
    let report = diff_text(&old, &new);
    assert_eq!(report.rows.unexplained, 1);
    let with = |name: &str| ("swapped_columns", serde_json::json!({"with": name}));
    assert_eq!(only_reading(&report, "b"), with("a"));
}

#[test]
fn little_memory_gives_the_same_report() {
    let folder = TempDir::new().unwrap();
    let mut old = String::from("id,a,b\n");
    let mut new = old.clone();
    for i in 0..30_000 {
        old += &format!("{i},{},text {i}\n", i * 7);
        let shift = i32::from(i % 10 == 0);
        new += &format!("{i},{},text {i}\n", i * 7 + shift);
    }
    // One key repeated so often that no split can make its part small.
    for _ in 0..30_000 {
        old += "-1,1,repeated\n";
        new += "-1,1,repeated\n";
    }
    let old = write(&folder, "old.csv", &old);
    let new = write(&folder, "new.csv", &new);
    let run = |memory_mb| {
        let options = Options {
            memory_mb,
            ..Options::default()
        };
        compare(&old, &new, &["id".to_string()], &options).unwrap()
    };
    let little = run(1);
    assert_eq!(little.rows.changed, 3_000);
    assert_eq!(little.repeated_keys.different, 0);
    assert_eq!(little.to_json(), run(1024).to_json());
}

#[test]
fn errors_name_the_file_and_the_column() {
    let folder = TempDir::new().unwrap();
    let good = write(&folder, "good.csv", "id,a\n1,2\n");
    let key = |name: &str| vec![name.to_string()];
    let options = Options::default();

    let error = compare(&good, &good, &key("nope"), &options).unwrap_err();
    assert!(matches!(error, Error::MissingKey { .. }));
    assert!(error.to_string().contains("nope") && error.to_string().contains("id, a"));

    let absent = folder.path().join("absent.csv");
    let error = compare(&good, &absent, &key("id"), &options).unwrap_err();
    assert!(matches!(error, Error::Open { .. }));

    let broken = write(&folder, "broken.csv", "id,a\n1,2\n1,2,3\n");
    let error = compare(&good, &broken, &key("id"), &options).unwrap_err();
    assert!(matches!(error, Error::Read { .. }), "{error}");

    let twice = write(&folder, "twice.csv", "id,a,a\n1,2,3\n");
    let error = compare(&twice, &good, &key("id"), &options).unwrap_err();
    assert!(matches!(error, Error::RepeatedColumn { .. }));

    let other = write(&folder, "data.xlsx", "");
    let error = compare(&other, &good, &key("id"), &options).unwrap_err();
    assert!(matches!(error, Error::UnknownFileType { .. }));
}

const WITH_COMMAS: [&str; 2] = [
    "id,price,note\n1,2.50,a\n2,3.75,\"b; c\"\n3,1,d\n",
    "id,price,note\n1,2.5,a\n2,3.8,\"b; c\"\n4,1,d\n",
];
const WITH_SEMICOLONS: [&str; 2] = [
    "\u{feff}id;price;note\r\n1;2.50;a\r\n2;3.75;\"b; c\"\r\n3;1;d\r\n",
    "\u{feff}id;price;note\r\n1;2.5;a\r\n2;3.8;\"b; c\"\r\n4;1;d\r\n",
];

/// The report without the file names, which are different in each test folder.
fn result_of(report: Report) -> Report {
    Report {
        old: String::new(),
        new: String::new(),
        ..report
    }
}

#[test]
fn semicolons_give_the_same_report_as_commas() {
    let commas = result_of(diff_text(WITH_COMMAS[0], WITH_COMMAS[1])).to_json();
    let semicolons = diff_text(WITH_SEMICOLONS[0], WITH_SEMICOLONS[1]);
    assert_eq!(semicolons.rows.changed, 1);
    assert_eq!((semicolons.rows.added, semicolons.rows.removed), (1, 1));
    assert_eq!(result_of(semicolons).to_json(), commas);
    // Each file is looked at on its own.
    assert!(diff_text(WITH_COMMAS[0], WITH_SEMICOLONS[0]).is_equal());
}

#[test]
fn rows_decide_if_the_header_has_commas_and_semicolons() {
    let semicolon = "id;price, net\n1;5\n2;6\n";
    assert_eq!(
        diff_text(semicolon, "id;price, net\n1;5\n2;7\n").columns[0].name,
        "price, net"
    );
    let comma = "id,size; cm\n1,5\n2,6\n";
    assert_eq!(
        diff_text(comma, "id,size; cm\n1,5\n2,7\n").columns[0].name,
        "size; cm"
    );
    // A semicolon in a text cell does not make the file unclear.
    assert!(diff_text("id,a\n1,x;y\n", "id,a\n1,x;y\n").is_equal());
    // Neither does a decimal comma. Such a number is compared as text.
    let report = diff_text("id;a\n1;2,50\n", "id;a\n1;2,5\n");
    assert_eq!((report.columns.len(), report.rows.changed), (1, 1));
}

#[test]
fn an_unclear_delimiter_is_an_error_until_it_is_given() {
    let folder = TempDir::new().unwrap();
    // Two columns either way: `id` and `a;b`, or `id,a` and `b`.
    let old = write(&folder, "old.csv", "id,a;b\n1,2;3\n");
    let new = write(&folder, "new.csv", "id,a;b\n1,2;4\n");
    let with = |delimiter, key: &str| {
        let options = Options {
            delimiter,
            ..Options::default()
        };
        compare(&old, &new, &[key.to_string()], &options)
    };
    let error = with(None, "id").unwrap_err();
    assert!(matches!(&error, Error::UnclearDelimiter { path } if path.ends_with("old.csv")));
    assert_eq!(with(Some(','), "id").unwrap().columns[0].name, "a;b");
    assert_eq!(with(Some(';'), "id,a").unwrap().columns[0].name, "b");
}

#[test]
fn any_ascii_character_can_be_given_but_not_a_quote() {
    let folder = TempDir::new().unwrap();
    let old = write(&folder, "old.csv", "id|a\n1|2\n");
    let with = |delimiter| {
        let options = Options {
            delimiter: Some(delimiter),
            ..Options::default()
        };
        compare(&old, &old, &["id".to_string()], &options)
    };
    assert!(with('|').unwrap().is_equal());
    for wrong in ['"', '\n', 'é', '→'] {
        assert!(matches!(with(wrong), Err(Error::BadDelimiter { .. })));
    }
    // Without the option, the message lists what was read as a column.
    let error = compare(&old, &old, &["id".to_string()], &Options::default()).unwrap_err();
    assert!(error.to_string().contains("id|a"), "{error}");
}

/// 100 rows. In the first `rounded` ones, the new amount has 2 decimals instead of 4. The other amounts
/// change without a pattern.
fn partly_rounded(rounded: u32) -> Report {
    let (mut old, mut new) = ("id,amount\n".to_string(), "id,amount\n".to_string());
    for i in 0..100_u32 {
        let before = f64::from(i * 7919 % 1000) + 0.1234;
        let after = if i < rounded {
            format!("{before:.2}")
        } else {
            format!("{:.4}", before + f64::from(i * i % 97) + 0.3217)
        };
        old += &format!("{i},{before:.4}\n");
        new += &format!("{i},{after}\n");
    }
    diff_text(&old, &new)
}

#[test]
fn a_partial_pattern_is_shown_but_its_rows_stay_unexplained() {
    let report = partly_rounded(38);
    assert_eq!((report.rows.changed, report.rows.unexplained), (100, 100));
    let column = &report.columns[0];
    assert_eq!((column.changed, column.unexplained), (100, 100));
    assert!(column.explanations.is_empty());
    let [pattern] = column.partial_patterns.as_slice() else {
        panic!("{}", report.to_text());
    };
    assert_eq!((pattern.fits, pattern.share), (38, 0.38));
    assert_eq!(pattern.readings[0].rule, "rounding");
    let line = "amount: 38% of the changes (38 of 100) are consistent with: new values rounded to 2 decimals";
    assert!(report.to_text().contains(line), "{}", report.to_text());
}

#[test]
fn a_column_has_an_explanation_or_partial_patterns_but_not_both() {
    let few = partly_rounded(15);
    assert!(few.columns[0].partial_patterns.is_empty());
    assert!(!few.to_text().contains("Partial patterns"));

    let most = partly_rounded(85);
    assert_eq!(most.rows.unexplained, 15);
    assert_eq!(most.columns[0].explanations[0].explained, 85);
    assert!(most.columns[0].partial_patterns.is_empty());
}

/// The answers for the only column with commas: old file, new file.
fn commas(report: &Report) -> (&'static str, &'static str) {
    let [column] = report.schema.decimal_commas.as_slice() else {
        panic!("{}", report.to_text());
    };
    (column.old, column.new)
}

#[test]
fn decimal_commas_in_one_file_only_are_no_difference() {
    let report = diff_text(
        "id;n\n1;2,50\n2;0,125\n3;-7,1\n4;8\n5;N/A\n6;\n",
        "id,n\n1,2.5\n2,0.125\n3,-7.10\n4,8\n5,N/A\n6,\n",
    );
    assert!(report.is_equal(), "{}", report.to_text());
    assert_eq!(commas(&report), ("yes", "no"));
    assert!(
        report
            .to_text()
            .contains("Decimal commas in the old file: n")
    );
}

#[test]
fn rules_for_numbers_work_with_decimal_commas() {
    let table = |factor: i64| {
        let rows = (1..=100).map(|i| format!("{i};{},{:02}\n", factor * i, i % 7 + 1));
        format!("id;n\n{}", rows.collect::<String>())
    };
    let report = diff_text(&table(1), &table(-1));
    assert_eq!(report.columns[0].column_type, "decimal");
    assert_eq!(only_reading(&report, "n").0, "sign_flip");
    assert_eq!(commas(&report), ("yes", "yes"));
}

#[test]
fn commas_that_may_separate_thousands_stay_text() {
    let report = diff_text(
        "id;n\n1;1,234\n2;5,678\n3;9,012\n",
        "id;n\n1;1,234\n2;5,678\n3;9,013\n",
    );
    assert_eq!(report.columns[0].column_type, "text");
    assert_eq!(report.rows.changed, 1);
    assert_eq!(commas(&report), ("unclear", "unclear"));
    assert!(report.to_text().contains("Compared as text: n."));
}

#[test]
fn repeated_keys_with_decimal_commas_are_compared_as_numbers() {
    let report = diff_text(
        "id;n\n1;2,50\n1;3,5\n2;0,1\n",
        "id;n\n1;3.5\n1;2.5\n2;0.1\n",
    );
    assert_eq!(report.repeated_keys.different, 0);
    assert!(report.is_equal(), "{}", report.to_text());
}

#[test]
fn a_value_replaced_everywhere_is_reported_with_its_number_of_rows() {
    let table = |kiev: &str, other: &str| {
        let zone = |i: u32| match i {
            0..40 => kiev.to_string(),
            40..45 => format!("{other}{i}"),
            _ => format!("Zone/{i}"),
        };
        let rows = (0..200).map(|i| format!("{i},{}\n", zone(i)));
        format!("id,zone\n{}", rows.collect::<String>())
    };
    let report = diff_text(&table("Europe/Kiev", "a"), &table("Europe/Kyiv", "b"));
    let column = &report.columns[0];
    assert_eq!((column.changed, column.unexplained), (45, 5));
    assert_eq!(column.explanations[0].rows_with_old_value, Some(40));
    let expected = serde_json::json!({"old": "Europe/Kiev", "new": "Europe/Kyiv"});
    assert_eq!(only_reading(&report, "zone"), ("value_replaced", expected));
    assert!(
        report
            .to_text()
            .contains("all 40 rows with the old value changed")
    );
}

/// `target` is empty in the old file and holds `copied(i)` in the new one. `source` never changes.
fn filled(source: impl Fn(u32) -> u32, copied: impl Fn(u32) -> u32) -> Report {
    let table = |new: bool| {
        let row = |i: u32| match new && i < 60 {
            true => format!("{i},{},{}\n", source(i), copied(i)),
            false => format!("{i},{},\n", source(i)),
        };
        format!(
            "id,source,target\n{}",
            (0..200).map(row).collect::<String>()
        )
    };
    diff_text(&table(false), &table(true))
}

#[test]
fn values_copied_from_an_unchanged_column_are_explained() {
    let report = filled(|i| i * 7, |i| i * 7);
    let expected = serde_json::json!({"from": "source"});
    assert_eq!(only_reading(&report, "target"), ("copied_column", expected));
    assert_eq!(report.rows.unexplained, 0);
    assert_eq!(report.columns[0].explanations[0].not_changed, 140);
}

#[test]
fn columns_with_few_values_agree_without_a_copy() {
    // Nine different values are too few, even if they all agree.
    let report = filled(|i| i % 9, |i| i % 9);
    assert!(report.columns[0].explanations.is_empty());
    assert!(report.columns[0].partial_patterns.is_empty());
}
