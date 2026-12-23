//! Day and month in the wrong order: 5 March read as 3 May. Only possible up to day 12.

use jiff::civil::DateTime;
use serde_json::{Value as Json, json};

use super::{Change, Rule, worth_testing};
use crate::value::{Value, to_datetime};

pub fn propose(changes: &[Change]) -> Vec<Box<dyn Rule>> {
    worth_testing(vec![DayMonthSwap], changes)
}

struct DayMonthSwap;

fn swap(value: &Value) -> Option<DateTime> {
    let time = to_datetime(value.as_micros()?)?;
    let date = jiff::civil::Date::new(time.year(), time.day(), time.month()).ok()?;
    Some(date.to_datetime(time.time()))
}

impl Rule for DayMonthSwap {
    fn name(&self) -> &'static str {
        "day_month_swap"
    }

    fn params(&self) -> Json {
        json!({})
    }

    fn describe(&self) -> String {
        "day and month swapped".to_string()
    }

    fn explains(&self, old: &Value, new: &Value) -> bool {
        match (swap(old), new.as_micros().and_then(to_datetime)) {
            (Some(swapped), Some(new)) => swapped == new,
            _ => false,
        }
    }

    fn expects_change(&self, value: &Value) -> bool {
        // `swap` gives nothing for the 13th to the 31st, because there is no 13th month.
        swap(value).is_some_and(|swapped| swapped.day() != swapped.month())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::value::{ColumnType, convert};

    fn time(text: &str) -> Value {
        convert(Value::Text(text.into()), ColumnType::Timestamp)
    }

    #[test]
    fn swaps_only_possible_dates_and_keeps_the_time() {
        let rule = DayMonthSwap;
        assert!(rule.explains(&time("2026-03-05 10:20"), &time("2026-05-03 10:20")));
        assert!(!rule.explains(&time("2026-03-05 10:20"), &time("2026-05-03 10:21")));
        assert!(!rule.expects_change(&time("2026-03-13")));
        assert!(!rule.expects_change(&time("2026-03-03")));
    }
}
