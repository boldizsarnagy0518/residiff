//! Statements that must hold for any two tables, checked on many random small ones.

use std::collections::{BTreeMap, BTreeSet};
use std::path::PathBuf;

use proptest::prelude::*;
use residiff::{Options, Report, compare};
use tempfile::TempDir;

/// One row: a key from a small range, so that repeated keys are common, and three cells.
type Row = (u8, Option<i16>, Option<String>, Option<u32>);

fn row() -> impl Strategy<Value = Row> {
    (
        0..40u8,
        proptest::option::of(-3..3i16),
        proptest::option::of("[ab ,\"\n]{1,3}"),
        // Seconds in one year, to be written as a timestamp.
        proptest::option::of(0..31_536_000u32),
    )
}

fn rows() -> impl Strategy<Value = Vec<Row>> {
    proptest::collection::vec(row(), 0..60)
}

fn write_csv(folder: &TempDir, name: &str, rows: &[Row]) -> PathBuf {
    let path = folder.path().join(name);
    let mut writer = csv::Writer::from_path(&path).unwrap();
    writer.write_record(["id", "n", "t", "at"]).unwrap();
    for (id, n, t, at) in rows {
        let at = at.map(|s| {
            let day = 1 + (s / 86_400) % 28;
            let month = 1 + (s / 86_400) / 28 % 12;
            format!(
                "2026-{month:02}-{day:02} {:02}:{:02}:00",
                s / 3600 % 24,
                s / 60 % 60
            )
        });
        writer
            .write_record([
                id.to_string(),
                n.map(|n| n.to_string()).unwrap_or_default(),
                t.clone().unwrap_or_default(),
                at.unwrap_or_default(),
            ])
            .unwrap();
    }
    writer.flush().unwrap();
    path
}

fn diff(old: &[Row], new: &[Row]) -> Report {
    let folder = TempDir::new().unwrap();
    let old = write_csv(&folder, "old.csv", old);
    let new = write_csv(&folder, "new.csv", new);
    compare(&old, &new, &["id".to_string()], &Options::default()).unwrap()
}

/// The report without the file names, which differ from run to run.
fn content(mut report: Report) -> String {
    report.old.clear();
    report.new.clear();
    report.to_json()
}

/// The same numbers, calculated in the most obvious way.
fn simple_counts(old: &[Row], new: &[Row]) -> (u64, u64, u64, u64) {
    let group = |rows: &[Row]| {
        let mut groups: BTreeMap<u8, Vec<Row>> = BTreeMap::new();
        for row in rows {
            groups.entry(row.0).or_default().push(row.clone());
        }
        for group in groups.values_mut() {
            group.sort();
        }
        groups
    };
    let (old, new) = (group(old), group(new));
    let (mut changed, mut added, mut removed, mut repeated) = (0, 0, 0, 0);
    let keys: BTreeSet<&u8> = old.keys().chain(new.keys()).collect();
    for key in keys {
        match (
            old.get(key).map(Vec::as_slice),
            new.get(key).map(Vec::as_slice),
        ) {
            (Some([a]), Some([b])) => changed += u64::from(a != b),
            (Some([_]), None) => removed += 1,
            (None, Some([_])) => added += 1,
            (a, b) => repeated += u64::from(a != b),
        }
    }
    (changed, added, removed, repeated)
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(200))]

    #[test]
    fn a_table_equals_itself(a in rows()) {
        let report = diff(&a, &a);
        prop_assert!(report.is_equal(), "{}", report.to_text());
        prop_assert_eq!(report.rows.old, a.len() as u64);
    }

    #[test]
    fn counts_match_a_simple_calculation(a in rows(), b in rows()) {
        let report = diff(&a, &b);
        let found = (
            report.rows.changed, report.rows.added, report.rows.removed,
            report.repeated_keys.different,
        );
        prop_assert_eq!(found, simple_counts(&a, &b));
        prop_assert_eq!((report.rows.old, report.rows.new), (a.len() as u64, b.len() as u64));
    }

    #[test]
    fn swapping_the_files_mirrors_the_report(a in rows(), b in rows()) {
        let forward = diff(&a, &b);
        let backward = diff(&b, &a);
        prop_assert_eq!(forward.rows.added, backward.rows.removed);
        prop_assert_eq!(forward.rows.removed, backward.rows.added);
        prop_assert_eq!(forward.rows.changed, backward.rows.changed);
        prop_assert_eq!(&forward.added_examples, &backward.removed_examples);
        prop_assert_eq!(forward.repeated_keys.in_old, backward.repeated_keys.in_new);
        for (f, b) in forward.columns.iter().zip(&backward.columns) {
            prop_assert_eq!((&f.name, f.changed), (&b.name, b.changed));
        }
    }

    #[test]
    fn row_order_does_not_matter(
        (a, shuffled) in rows().prop_flat_map(|r| (Just(r.clone()), Just(r).prop_shuffle())),
        b in rows(),
    ) {
        prop_assert_eq!(content(diff(&a, &b)), content(diff(&shuffled, &b)));
        prop_assert_eq!(content(diff(&b, &a)), content(diff(&b, &shuffled)));
    }
}
