//! Numbers multiplied by one factor, such as a unit conversion or a percentage.
//!
//! The result is often stored with few decimals. Then `new / old` is a little different in every row, and
//! a single row only says that the factor lies in some interval: 9.99 × f = 12.69, rounded to 2
//! decimals, holds for every f from 1.26977 to 1.27077. The true factor is where most of these intervals overlap.

use serde_json::{Value as Json, json};

use super::{Change, Rule, Side, worth_testing};
use crate::value::Value;

/// Results with more decimals than this count as stored in full.
const MAX_STORED_DECIMALS: u32 = 8;
/// How exact a result is that was stored in full, relative to its size.
const FULL_PRECISION: f64 = 1e-9;
/// A typical change must be at least this many times larger than the rounding of the result. Without this,
/// random changes in the last digit would look like multiplying by 1.001.
const MIN_CHANGE_TO_ROUNDING: f64 = 5.0;
/// Different factors to try, for columns where two factors were used.
const MAX_FACTORS: usize = 3;
/// Two candidates count as fitting equally well if one explains at least this share of what the other
/// explains. Then the more exact or the simpler one is taken.
const NEARLY_ALL_ROWS: f64 = 0.9;
const NEARLY_ALL_ROWS_FOR_DIGITS: f64 = 0.998;

pub fn propose(changes: &[Change]) -> Vec<Box<dyn Rule>> {
    let mut left: Vec<&Change> = changes.iter().collect();
    let mut rules = Vec::new();
    for _ in 0..MAX_FACTORS {
        let Some(rule) = best_factor(&left) else {
            break;
        };
        let explained = changes.iter().filter(|(a, b)| rule.explains(a, b)).count();
        let before = left.len();
        left.retain(|(old, new)| !rule.explains(old, new));
        let newly_explained = before - left.len();
        // With results in whole numbers, 0.382 can fit nearly every row that 0.3937 fits. Such a loose
        // copy of an earlier factor is not a second cause.
        if explained > 2 * newly_explained {
            break;
        }
        rules.push(rule);
    }
    worth_testing(rules, changes)
}

/// Tries both directions and every number of stored decimals, and keeps one factor.
///
/// Old prices 3, 4 and 7 became 3.81, 5.08 and 8.89. "new = old × 1.27" is right to the last digit. "old =
/// new × 0.785, rounded to whole numbers" is also true, but only because it allows so much. So among
/// candidates that explain about the same number of rows, the one with the smallest rounding wins.
fn best_factor(changes: &[&Change]) -> Option<Scaling> {
    let mut candidates = Vec::new();
    for side in Side::BOTH {
        let pairs: Vec<(f64, f64)> = changes
            .iter()
            .filter_map(|(old, new)| {
                let (before, after) = side.before_and_after(old, new);
                Some((before.as_f64()?, after.as_f64()?))
            })
            .filter(|(before, after)| before * after > 0.0)
            .collect();
        for decimals in stored_decimals(changes, side) {
            candidates.extend(Scaling::fit(&pairs, decimals, side));
        }
    }
    let most = candidates.iter().map(|c| c.rows).max()?;
    candidates
        .into_iter()
        .filter(|c| c.rows as f64 >= NEARLY_ALL_ROWS * most as f64)
        // `min_by` keeps the first of equal candidates, which is the direction old to new.
        .min_by(|a, b| a.relative_rounding.total_cmp(&b.relative_rounding))
        .map(|c| c.rule)
}

/// A factor together with how well it did on the sample.
struct Candidate {
    rule: Scaling,
    rows: usize,
    /// The rounding compared to the size of a typical result.
    relative_rounding: f64,
}

/// The numbers of decimals that occur in the results. `None` stands for "stored in full".
fn stored_decimals(changes: &[&Change], side: Side) -> Vec<Option<u32>> {
    let mut found: Vec<Option<u32>> = changes
        .iter()
        .map(|(old, new)| decimals_of(side.before_and_after(old, new).1))
        .map(|decimals| (decimals <= MAX_STORED_DECIMALS).then_some(decimals))
        .collect();
    found.sort();
    found.dedup();
    found
}

fn decimals_of(value: &Value) -> u32 {
    match value {
        Value::Decimal(d) => d.scale,
        Value::Float(f) => {
            let text = f.to_string();
            text.split_once('.').map_or(0, |(_, d)| d.len() as u32)
        }
        _ => 0,
    }
}

struct Scaling {
    /// The result divided by the original.
    factor: f64,
    /// Half of the last stored digit of the result.
    rounding: f64,
    /// Which file holds the results. The report always shows new / old.
    side: Side,
}

impl Scaling {
    /// Finds the factor that fits most pairs, if the results have this many decimals.
    fn fit(pairs: &[(f64, f64)], decimals: Option<u32>, side: Side) -> Option<Candidate> {
        let rounding = decimals.map_or(0.0, |d| 0.5 * 10f64.powi(-(d as i32)));
        // Every pair allows an interval of factors. Its start counts +1, its end -1; the running sum
        // is the number of intervals that overlap at that point.
        let mut edges = Vec::with_capacity(pairs.len() * 2);
        for (before, after) in pairs {
            let ratio = after / before;
            let width = (rounding + after.abs() * FULL_PRECISION) / before.abs();
            edges.push((ratio - width, 1));
            edges.push((ratio + width, -1));
        }
        edges.sort_by(|a, b| a.0.total_cmp(&b.0).then(b.1.cmp(&a.1)));
        let mut overlap = 0;
        let mut best = (0, 0.0, 0.0);
        for (i, (position, step)) in edges.iter().enumerate() {
            overlap += step;
            if overlap > best.0 {
                let end = edges.get(i + 1).map_or(*position, |(next, _)| *next);
                best = (overlap, *position, end);
            }
        }
        let (_, low, high) = best;
        if low <= 0.0 {
            return None;
        }
        let with_factor = |factor| Scaling {
            factor,
            rounding,
            side,
        };
        let count = |factor| {
            let rule = with_factor(factor);
            pairs.iter().filter(|(b, a)| rule.fits(*b, *a)).count()
        };
        let rule = with_factor(simplest_factor(f64::midpoint(low, high), count));

        let mut fitting: Vec<(f64, f64)> = pairs
            .iter()
            .copied()
            .filter(|(before, after)| rule.fits(*before, *after))
            .collect();
        fitting.sort_by(|a, b| a.1.abs().total_cmp(&b.1.abs()));
        let (before, after) = *fitting.get(fitting.len() / 2)?;
        let typical_change = before.abs() * (rule.factor - 1.0).abs();
        let too_small = typical_change <= MIN_CHANGE_TO_ROUNDING * rounding
            || typical_change <= before.abs() * FULL_PRECISION * MIN_CHANGE_TO_ROUNDING;
        (!too_small).then(|| Candidate {
            rows: fitting.len(),
            relative_rounding: rounding / after.abs(),
            rule,
        })
    }

    fn fits(&self, before: f64, after: f64) -> bool {
        let expected = before * self.factor;
        (after - expected).abs() <= self.rounding * (1.0 + 1e-6) + expected.abs() * FULL_PRECISION
    }

    fn new_per_old(&self) -> f64 {
        match self.side {
            Side::New => self.factor,
            Side::Old => 1.0 / self.factor,
        }
    }
}

/// The factor with the fewest digits that explains practically as many rows as `exact` does: 1.27 rather
/// than 1.2700031. Also tries numbers of the form 1/x, because "divided by 60" is simpler than "times
/// 0.016666667".
fn simplest_factor(exact: f64, count: impl Fn(f64) -> usize) -> f64 {
    let enough = count(exact) as f64 * NEARLY_ALL_ROWS_FOR_DIGITS;
    for digits in 0..12 {
        let direct = with_digits(exact, digits);
        let inverse = 1.0 / with_digits(1.0 / exact, digits);
        let best = if count(direct) >= count(inverse) {
            direct
        } else {
            inverse
        };
        if count(best) as f64 >= enough {
            return best;
        }
    }
    exact
}

fn with_digits(value: f64, digits_after_first: usize) -> f64 {
    format!("{value:.digits_after_first$e}")
        .parse()
        .unwrap_or(value)
}

impl Rule for Scaling {
    fn name(&self) -> &'static str {
        "scaling"
    }

    fn params(&self) -> Json {
        json!({"factor": self.new_per_old()})
    }

    fn describe(&self) -> String {
        let factor = self.new_per_old();
        // Shows whichever of the two forms is shorter.
        let (times, divided) = (short(factor), short(1.0 / factor));
        if divided.len() < times.len() {
            format!("divided by {divided}")
        } else {
            format!("multiplied by {times}")
        }
    }

    fn explains(&self, old: &Value, new: &Value) -> bool {
        let (before, after) = self.side.before_and_after(old, new);
        match (before.as_f64(), after.as_f64()) {
            (Some(before), Some(after)) => self.fits(before, after),
            _ => false,
        }
    }

    fn expects_change(&self, value: &Value) -> bool {
        value.as_f64().is_some_and(|v| !self.fits(v, v))
    }
}

fn short(value: f64) -> String {
    with_digits(value, 8).to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn changes(factor: f64, decimals: i32) -> Vec<Change> {
        let unit = 10f64.powi(decimals);
        (1..200)
            .map(|i| {
                let old = f64::from(i) * 1.37;
                let new = (old * factor * unit).round() / unit;
                (Value::Float(old), Value::Float(new))
            })
            .collect()
    }

    #[test]
    fn finds_a_factor_behind_rounded_results() {
        let rules = propose(&changes(1.27, 2));
        assert_eq!(rules[0].describe(), "multiplied by 1.27");
        assert!(
            changes(1.27, 2)
                .iter()
                .all(|(a, b)| rules[0].explains(a, b))
        );
    }

    #[test]
    fn reports_one_factor_even_if_the_other_direction_fits_loosely() {
        let changes: Vec<Change> = (1..100)
            .map(|i| {
                (
                    Value::Int(i),
                    Value::Float((i as f64 * 127.0).round() / 100.0),
                )
            })
            .collect();
        let rules = propose(&changes);
        assert_eq!(rules.len(), 1);
        assert_eq!(rules[0].describe(), "multiplied by 1.27");
    }

    #[test]
    fn a_loose_copy_of_the_first_factor_is_not_a_second_one() {
        let mut changes: Vec<Change> = (0..200)
            .map(|i| f64::from(i % 10 + 1))
            .map(|new| {
                (
                    Value::Float((new * 254.0).round() / 100.0),
                    Value::Float(new),
                )
            })
            .collect();
        for i in 0..5 {
            changes.push((Value::Float(7.62), Value::Float(2.8 + f64::from(i) / 100.0)));
        }
        assert_eq!(propose(&changes).len(), 1);
    }

    #[test]
    fn prefers_the_shorter_description() {
        let rules = propose(&changes(1.0 / 60.0, 12));
        assert_eq!(rules[0].describe(), "divided by 60");
    }

    #[test]
    fn changes_in_the_last_digit_are_not_a_factor() {
        let changes: Vec<Change> = (100..300)
            .map(|i| (Value::Int(i), Value::Int(i + 1)))
            .collect();
        assert!(propose(&changes).is_empty());
    }
}
