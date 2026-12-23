//! A fixed time shift, or one that follows daylight-saving time.

use std::collections::HashMap;
use std::sync::OnceLock;

use jiff::Timestamp;
use jiff::tz::TimeZone;
use serde_json::{Value as Json, json};

use super::{Change, Rule};
use crate::value::{MICROS_PER_SECOND, Value};

const HOUR: i64 = 3600 * MICROS_PER_SECOND;
const QUARTER_HOUR: i64 = HOUR / 4;

/// Clocks change at different moments in each zone, and a file may hold local time or UTC. Within
/// this distance of a clock change, both offsets are accepted and nothing is expected.
const CHANGEOVER_MARGIN: i64 = 15 * HOUR;

/// Which offsets are worth testing: at least this share of the sampled changes.
const MIN_SAMPLE_SHARE: f64 = 0.05;

/// Fewer equal shifts than this do not show what is usual in a season.
const MIN_PER_SEASON: usize = 5;

/// Regions with different clock-change dates, each with one zone that follows them.
const CALENDARS: [(&str, &str); 7] = [
    ("EU", "Europe/Berlin"),
    ("US", "America/New_York"),
    ("Australia", "Australia/Sydney"),
    ("New Zealand", "Pacific/Auckland"),
    ("Chile", "America/Santiago"),
    ("Israel", "Asia/Jerusalem"),
    ("Egypt", "Africa/Cairo"),
];

pub fn propose(changes: &[Change]) -> Vec<Box<dyn Rule>> {
    let mut rules: Vec<Box<dyn Rule>> = Vec::new();
    // Old time and the difference to the new time, both in microseconds.
    let shifts: Vec<(i64, i64)> = changes
        .iter()
        .filter_map(|(old, new)| Some((old.as_micros()?, shift_between(old, new)?)))
        .collect();
    if shifts.is_empty() {
        return rules;
    }

    let min_count = (shifts.len() as f64 * MIN_SAMPLE_SHARE).max(2.0) as usize;
    for (offset, count) in most_common(shifts.iter().map(|(_, shift)| *shift))
        .into_iter()
        .take(5)
    {
        if count >= min_count {
            rules.push(Box::new(ConstantShift { offset }));
        }
    }
    let has_times = changes
        .iter()
        .any(|(old, _)| matches!(old, Value::Timestamp(_)));
    if has_times {
        for calendar in calendars() {
            propose_daylight_saving(calendar, &shifts, &mut rules);
        }
    }
    rules
}

/// Compares the usual shift in summer time with the usual shift in standard time.
fn propose_daylight_saving(
    calendar: &'static Calendar,
    shifts: &[(i64, i64)],
    rules: &mut Vec<Box<dyn Rule>>,
) {
    let in_season = |wanted: Season| {
        shifts
            .iter()
            .filter(move |(old, _)| calendar.season(*old) == wanted)
            .map(|(_, shift)| *shift)
    };
    let summer = usual_shift(in_season(Season::Summer));
    let standard = usual_shift(in_season(Season::Standard));
    let mut push = |standard, summer| {
        rules.push(Box::new(DaylightSaving {
            calendar,
            standard,
            summer,
        }));
    };

    // Different shifts in both seasons, such as UTC converted to local time.
    if let (Usual::Shift(standard), Usual::Shift(summer)) = (standard, summer)
        && (summer - standard).abs() == HOUR
        && is_zone_offset(standard)
    {
        push(Some(standard), Some(summer));
    }
    // One hour in one season and nothing in the other. If the other season has a few changes of its own,
    // they stay unexplained; that is no reason not to test the rule.
    if let Usual::Shift(summer) = summer
        && summer.abs() == HOUR
    {
        push(Some(0), Some(summer));
    }
    if let Usual::Shift(standard) = standard
        && standard.abs() == HOUR
    {
        push(Some(standard), Some(0));
    }
    // All changes in one season, and perhaps no rows at all in the other: its shift is unknown.
    match (standard, summer) {
        (Usual::NoChanges, Usual::Shift(summer)) if is_zone_offset(summer) => {
            push(None, Some(summer));
        }
        (Usual::Shift(standard), Usual::NoChanges) if is_zone_offset(standard) => {
            push(Some(standard), None);
        }
        _ => {}
    }
}

/// Real zones differ from UTC by quarter hours, and by at most 14 hours.
fn is_zone_offset(shift: i64) -> bool {
    shift % QUARTER_HOUR == 0 && shift.abs() <= 14 * HOUR
}

#[derive(PartialEq, Clone, Copy)]
enum Usual {
    NoChanges,
    /// There are changes, but too few, or no shift accounts for half of them.
    Unclear,
    Shift(i64),
}

fn usual_shift(shifts: impl Iterator<Item = i64>) -> Usual {
    let counts = most_common(shifts);
    let total: usize = counts.iter().map(|(_, count)| count).sum();
    match counts.first() {
        None => Usual::NoChanges,
        Some((shift, count)) if *count >= MIN_PER_SEASON && count * 2 >= total => {
            Usual::Shift(*shift)
        }
        Some(_) => Usual::Unclear,
    }
}

/// Values with their counts, most frequent first. Equal counts are sorted by value, so that the result
/// does not depend on the random order of a HashMap.
fn most_common(values: impl Iterator<Item = i64>) -> Vec<(i64, usize)> {
    let mut counts: HashMap<i64, usize> = HashMap::new();
    for value in values {
        *counts.entry(value).or_default() += 1;
    }
    let mut sorted: Vec<_> = counts.into_iter().collect();
    sorted.sort_by_key(|(value, count)| (std::cmp::Reverse(*count), *value));
    sorted
}

// --- The same shift for every row ---

struct ConstantShift {
    offset: i64,
}

impl Rule for ConstantShift {
    fn name(&self) -> &'static str {
        "time_shift"
    }

    fn params(&self) -> Json {
        json!({"type": "constant", "seconds": seconds(self.offset)})
    }

    fn describe(&self) -> String {
        format!("{}, at any time of the year", duration(self.offset))
    }

    fn explains(&self, old: &Value, new: &Value) -> bool {
        shift_between(old, new) == Some(self.offset)
    }

    fn expects_change(&self, value: &Value) -> bool {
        value.as_micros().is_some()
    }
}

fn shift_between(old: &Value, new: &Value) -> Option<i64> {
    // `checked_sub` returns None instead of overflowing for dates that are absurdly far apart.
    new.as_micros()?.checked_sub(old.as_micros()?)
}

// --- One shift in summer time, another in standard time ---

struct DaylightSaving {
    /// `'static`: calendars are created once and live until the program ends, so every rule
    /// can share them without copying or counting references.
    calendar: &'static Calendar,
    /// `None` if the data has no rows in that season.
    standard: Option<i64>,
    summer: Option<i64>,
}

impl Rule for DaylightSaving {
    fn name(&self) -> &'static str {
        "time_shift"
    }

    fn params(&self) -> Json {
        json!({
            "type": "daylight_saving",
            "standard_seconds": self.standard.map(seconds),
            "dst_seconds": self.summer.map(seconds),
        })
    }

    fn describe(&self) -> String {
        match (self.standard, self.summer) {
            (Some(0), Some(summer)) => format!("{}, only in summer time", duration(summer)),
            (Some(standard), Some(0)) => {
                format!("{}, only outside summer time", duration(standard))
            }
            (Some(standard), Some(summer)) => format!(
                "{} in summer time, {} otherwise",
                duration(summer),
                duration(standard)
            ),
            (None, Some(summer)) => format!(
                "{} in summer time; no rows show what happens otherwise",
                duration(summer)
            ),
            (Some(standard), None) => format!(
                "{} outside summer time; no rows show what happens in summer time",
                duration(standard)
            ),
            (None, None) => String::new(),
        }
    }

    fn variant(&self) -> Option<&str> {
        Some(self.calendar.region)
    }

    fn explains(&self, old: &Value, new: &Value) -> bool {
        let Some(time) = old.as_micros() else {
            return false;
        };
        let shift = shift_between(old, new);
        match self.calendar.season(time) {
            Season::Summer => shift.is_some() && shift == self.summer,
            Season::Standard => shift.is_some() && shift == self.standard,
            Season::Changeover => {
                shift.is_some() && (shift == self.summer || shift == self.standard)
            }
        }
    }

    fn expects_change(&self, value: &Value) -> bool {
        let Some(time) = value.as_micros() else {
            return false;
        };
        // An unknown shift counts as "expects a change": if there are unchanged rows in that season
        // after all, they speak against this rule.
        match self.calendar.season(time) {
            Season::Summer => self.summer != Some(0),
            Season::Standard => self.standard != Some(0),
            Season::Changeover => self.summer != Some(0) && self.standard != Some(0),
        }
    }
}

// --- Clock-change dates ---

#[derive(PartialEq, Clone, Copy)]
enum Season {
    Summer,
    Standard,
    Changeover,
}

struct Calendar {
    region: &'static str,
    /// Moments when clocks change, in order, and whether summer time starts there.
    changes: Vec<(i64, bool)>,
}

impl Calendar {
    fn season(&self, time: i64) -> Season {
        // The number of clock changes that happened up to `time`.
        let next = self.changes.partition_point(|(moment, _)| *moment <= time);
        let previous = next.checked_sub(1).map(|i| self.changes[i]);
        let near = |change: Option<&(i64, bool)>| {
            change.is_some_and(|(moment, _)| (time - moment).abs() <= CHANGEOVER_MARGIN)
        };
        if near(previous.as_ref()) || near(self.changes.get(next)) {
            Season::Changeover
        } else if previous.is_some_and(|(_, summer)| summer) {
            Season::Summer
        } else {
            Season::Standard
        }
    }
}

fn calendars() -> &'static [Calendar] {
    static CELL: OnceLock<Vec<Calendar>> = OnceLock::new();
    CELL.get_or_init(|| {
        CALENDARS
            .iter()
            .filter_map(|(region, zone)| {
                // The zone data is built into the program, so this finds every zone in the list.
                let zone = TimeZone::get(zone).ok()?;
                let changes = zone
                    .following(Timestamp::UNIX_EPOCH)
                    .take_while(|change| change.timestamp().as_second() < 4_102_444_800) // year 2100
                    .map(|change| (change.timestamp().as_microsecond(), change.dst().is_dst()))
                    .collect();
                Some(Calendar { region, changes })
            })
            .collect()
    })
}

// --- Text for people ---

fn seconds(micros: i64) -> Json {
    if micros % MICROS_PER_SECOND == 0 {
        json!(micros / MICROS_PER_SECOND)
    } else {
        json!(micros as f64 / MICROS_PER_SECOND as f64)
    }
}

/// `+1 hour`, `-2 hours 30 minutes`, `+3 days`.
fn duration(micros: i64) -> String {
    let sign = if micros < 0 { '-' } else { '+' };
    let mut rest = micros.abs();
    let mut parts = Vec::new();
    for (name, size) in [
        ("day", 24 * HOUR),
        ("hour", HOUR),
        ("minute", 60 * MICROS_PER_SECOND),
    ] {
        let count = rest / size;
        rest %= size;
        if count > 0 {
            let plural = if count == 1 { "" } else { "s" };
            parts.push(format!("{count} {name}{plural}"));
        }
    }
    if rest > 0 {
        parts.push(format!(
            "{} seconds",
            rest as f64 / MICROS_PER_SECOND as f64
        ));
    }
    format!("{sign}{}", parts.join(" "))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::value::{ColumnType, convert};

    fn time(text: &str) -> Value {
        convert(Value::Text(text.into()), ColumnType::Timestamp).unwrap()
    }

    #[test]
    fn durations_in_words() {
        assert_eq!(duration(HOUR), "+1 hour");
        assert_eq!(duration(-HOUR * 5 / 2), "-2 hours 30 minutes");
        assert_eq!(duration(72 * HOUR), "+3 days");
        assert_eq!(duration(MICROS_PER_SECOND * 3 / 2), "+1.5 seconds");
    }

    #[test]
    fn seasons_follow_the_region() {
        let season = |region: &str, text: &str| {
            let calendar = calendars().iter().find(|c| c.region == region).unwrap();
            calendar.season(time(text).as_micros().unwrap())
        };
        assert!(season("EU", "2026-07-01 12:00") == Season::Summer);
        assert!(season("EU", "2026-01-01 12:00") == Season::Standard);
        assert!(season("EU", "2026-03-29 03:00") == Season::Changeover);
        // Between the second Sunday and the last Sunday of March, only the US has summer time.
        assert!(season("US", "2026-03-20 12:00") == Season::Summer);
        assert!(season("EU", "2026-03-20 12:00") == Season::Standard);
        assert!(season("Australia", "2026-01-01 12:00") == Season::Summer);
        assert_eq!(calendars().len(), CALENDARS.len());
    }

    #[test]
    fn one_random_change_in_winter_does_not_hide_the_summer_rule() {
        let mut changes = vec![(time("2026-01-05 10:00"), time("2026-01-09 12:34"))];
        for day in 10..30 {
            changes.push((
                time(&format!("2026-07-{day} 10:00")),
                time(&format!("2026-07-{day} 11:00")),
            ));
        }
        let summer_only = json!({
            "type": "daylight_saving", "standard_seconds": 0, "dst_seconds": 3600
        });
        assert!(propose(&changes).iter().any(|r| r.params() == summer_only));
    }

    #[test]
    fn summer_only_shift_is_proposed_and_checked() {
        let changes: Vec<Change> = (1..=9)
            .map(|day| {
                (
                    time(&format!("2026-07-0{day} 10:00")),
                    time(&format!("2026-07-0{day} 11:00")),
                )
            })
            .collect();
        let rules = propose(&changes);
        let rule = rules
            .iter()
            .find(|r| r.variant() == Some("EU") && r.params()["standard_seconds"] == json!(0))
            .unwrap();
        assert!(rule.explains(&changes[0].0, &changes[0].1));
        assert!(rule.expects_change(&time("2026-08-01 10:00")));
        assert!(!rule.expects_change(&time("2026-01-01 10:00")));
        assert!(!rule.explains(&time("2026-01-01 10:00"), &time("2026-01-01 11:00")));
    }
}
