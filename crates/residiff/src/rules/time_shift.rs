//! A fixed time shift, or one that follows daylight-saving time.

use std::collections::HashMap;
use std::sync::OnceLock;

use jiff::Timestamp;
use jiff::tz::TimeZone;
use serde_json::{Value as Json, json};

use super::{Change, Rule};
use crate::value::{MICROS_PER_DAY, MICROS_PER_SECOND, Value};

const HOUR: i64 = 3600 * MICROS_PER_SECOND;
const QUARTER_HOUR: i64 = HOUR / 4;

/// Clocks change at different moments in each zone, and a file may hold local time or UTC. Within
/// this distance of a clock change, both offsets are accepted and nothing is expected.
const CHANGEOVER_MARGIN: i64 = 15 * HOUR;

/// Which offsets are worth testing: at least this share of the sampled changes.
const MIN_SAMPLE_SHARE: f64 = 0.05;

/// Fewer equal shifts than this do not show what is usual in a season.
const MIN_PER_SEASON: usize = 5;

/// Chile had nine months of summer time in some years, which is the longest period without a clock change
/// in a region that has them.
const LONGEST_SEASON: i64 = 300 * MICROS_PER_DAY;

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

/// Combines the common shifts in summer time with those in standard time.
fn propose_daylight_saving(
    calendar: &'static Calendar,
    shifts: &[(i64, i64)],
    rules: &mut Vec<Box<dyn Rule>>,
) {
    let in_season = |wanted: Season| {
        let shifts = shifts
            .iter()
            .filter(|(old, _)| calendar.season(*old) == wanted)
            .map(|(_, shift)| *shift);
        most_common(shifts)
    };
    let all_in_summer = in_season(Season::Summer);
    let all_in_standard = in_season(Season::Standard);
    let summer = common_shifts(&all_in_summer);
    let standard = common_shifts(&all_in_standard);
    let mut push = |standard, summer| {
        rules.push(Box::new(DaylightSaving {
            calendar,
            standard,
            summer,
        }));
    };

    // Different shifts in both seasons, such as UTC converted to local time.
    for &standard in &standard {
        for &summer in &summer {
            if (summer - standard).abs() == HOUR && is_zone_offset(standard) {
                push(Some(standard), Some(summer));
            }
        }
    }
    // One hour in one season and nothing in the other. If the other season has a few changes of its own,
    // they stay unexplained; that is no reason not to test the rule.
    for &summer in summer.iter().filter(|shift| shift.abs() == HOUR) {
        push(Some(0), Some(summer));
    }
    for &standard in standard.iter().filter(|shift| shift.abs() == HOUR) {
        push(Some(standard), Some(0));
    }
    // All changes in one season, so the shift in the other one is unknown. That says something only about
    // a region that had both seasons in the years of the data.
    if had_no_seasons(calendar, shifts) {
        return;
    }
    if all_in_standard.is_empty() {
        for &summer in summer.iter().filter(|shift| is_zone_offset(**shift)) {
            push(None, Some(summer));
        }
    }
    if all_in_summer.is_empty() {
        for &standard in standard.iter().filter(|shift| is_zone_offset(**shift)) {
            push(Some(standard), None);
        }
    }
}

/// Did the clocks of this region stay the same for longer than any summer or winter time, somewhere
/// between the first and the last change? Egypt, for example, had no summer time from 2015 to 2022.
fn had_no_seasons(calendar: &Calendar, shifts: &[(i64, i64)]) -> bool {
    let mut times: Vec<i64> = shifts.iter().map(|(old, _)| *old).collect();
    times.sort_unstable();
    // A few odd dates at either end do not count.
    let odd = times.len() / 100;
    let (Some(&first), Some(&last)) = (times.get(odd), times.get(times.len() - 1 - odd)) else {
        return false;
    };
    let mut start = first;
    for (moment, _) in &calendar.changes {
        if (first..last).contains(moment) {
            if moment - start > LONGEST_SEASON {
                return true;
            }
            start = *moment;
        }
    }
    last - start > LONGEST_SEASON
}

/// Real zones differ from UTC by quarter hours, and by at most 14 hours.
fn is_zone_offset(shift: i64) -> bool {
    shift % QUARTER_HOUR == 0 && shift.abs() <= 14 * HOUR
}

/// The shifts that are common enough in one season to be tested: two, because a column can have two causes.
fn common_shifts(sorted: &[(i64, usize)]) -> Vec<i64> {
    let total: usize = sorted.iter().map(|(_, count)| count).sum();
    sorted
        .iter()
        .take(2)
        .filter(|(_, count)| *count >= MIN_PER_SEASON && count * 10 >= total)
        .map(|(shift, _)| *shift)
        .collect()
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
        convert(Value::Text(text.into()), ColumnType::Timestamp)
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

    /// One row every ten days, from 2016 to 2018, with the shift that `shift` gives for the row number.
    fn three_years(shift: impl Fn(i64) -> i64) -> Vec<Change> {
        let start = time("2016-01-01 12:00").as_micros().unwrap();
        (0..100)
            .map(|i| {
                let old = start + i * 10 * MICROS_PER_DAY;
                (Value::Timestamp(old), Value::Timestamp(old + shift(i)))
            })
            .collect()
    }

    #[test]
    fn a_region_without_summer_time_in_those_years_adds_nothing() {
        let rules = propose(&three_years(|_| 2 * HOUR));
        let types: Vec<Json> = rules.iter().map(|r| r.params()["type"].clone()).collect();
        assert_eq!(types, ["constant"]);
    }

    #[test]
    fn rows_from_one_season_of_several_years_leave_daylight_saving_open() {
        let eu = calendars().iter().find(|c| c.region == "EU").unwrap();
        let mut changes = three_years(|_| 2 * HOUR);
        changes.retain(|(old, _)| eu.season(old.as_micros().unwrap()) == Season::Summer);
        let rules = propose(&changes);
        let open = json!({
            "type": "daylight_saving", "standard_seconds": null, "dst_seconds": 7200
        });
        let regions: Vec<_> = rules.iter().filter(|r| r.params() == open).collect();
        assert!(regions.iter().any(|r| r.variant() == Some("EU")));
        assert!(!regions.iter().any(|r| r.variant() == Some("Egypt")));
    }

    #[test]
    fn a_rarer_cause_next_to_a_common_shift_is_proposed() {
        let eu = calendars().iter().find(|c| c.region == "EU").unwrap();
        let start = time("2016-01-01 12:00").as_micros().unwrap();
        let changes = three_years(|i| {
            let summer = eu.season(start + i * 10 * MICROS_PER_DAY) == Season::Summer;
            match (i % 3, summer) {
                (0, true) => 2 * HOUR,
                (0, false) => HOUR,
                _ => 72 * HOUR,
            }
        });
        let wanted = json!({
            "type": "daylight_saving", "standard_seconds": 3600, "dst_seconds": 7200
        });
        assert!(propose(&changes).iter().any(|r| r.params() == wanted));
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
