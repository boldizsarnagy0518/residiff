//! Deciding which rules to report for a column.
//!
//! By now every suggested rule has been tested on every row. For the decision, the rows themselves are no
//! longer needed: rows that agree on all tests are counted together in [`TestCounts`].
//!
//! The question asked for each rule is: "How surprising would these files be if this rule were
//! true?" That gives one number per rule, its surprise. The least surprising rule wins, and rules
//! that are practically as good are reported next to it.

use std::collections::{HashMap, HashSet};

/// A rule must explain at least this many changed rows.
pub const MIN_ROWS: u64 = 20;
/// The reported rules together must explain at least this share of the column's changes.
pub const MIN_SHARE: f64 = 0.8;
/// A rule must be seen on at least this many different changes. A thousand rows that all go
/// from A to B are one observation, not a thousand.
pub const MIN_DISTINCT: usize = 5;
/// The surprise of one change that no rule explains, about 1 in 1,000 (-ln 0.001).
const UNEXPLAINED: f64 = 7.0;
/// The surprise added for every rule used. It stops two rules from winning where one is enough.
const COST_PER_RULE: f64 = 10.0;
/// Rules within this distance of the best one are reported as fitting equally well. 3 means
/// that the data favours the best rule by less than 20 to 1.
const TIE: f64 = 3.0;
/// A partial pattern must fit at least this share of the column's changes. See bench/SPEC.md for how
/// this limit was tested.
pub const PARTIAL_SHARE: f64 = 0.3;

/// What a rule has to bring and what it costs, see the methods with these names in [`crate::rules::Rule`].
#[derive(Clone, Copy)]
pub struct Needs {
    pub distinct: usize,
    pub cost: f64,
}

/// A set of rules, one bit per rule.
pub type RuleSet = u64;
pub const MAX_RULES: usize = 64;

/// How many rows gave each combination of test results.
#[derive(Default)]
pub struct TestCounts {
    /// Changed rows, by the set of rules that explain them.
    pub changed: HashMap<RuleSet, u64>,
    /// Unchanged rows, by the set of rules that expected a change.
    pub unchanged: HashMap<RuleSet, u64>,
    /// Hashes of different changes that each rule explains, up to [`MIN_DISTINCT`].
    pub distinct: Vec<HashSet<u64>>,
}

impl TestCounts {
    pub fn new(rules: usize) -> Self {
        TestCounts {
            distinct: vec![HashSet::new(); rules],
            ..TestCounts::default()
        }
    }

    pub fn merge(&mut self, other: TestCounts) {
        for (rules, count) in other.changed {
            *self.changed.entry(rules).or_default() += count;
        }
        for (rules, count) in other.unchanged {
            *self.unchanged.entry(rules).or_default() += count;
        }
        for (mine, theirs) in self.distinct.iter_mut().zip(other.distinct) {
            mine.extend(theirs);
        }
    }

    /// Changed rows explained by at least one rule in `rules`.
    pub fn explained_by(&self, rules: RuleSet) -> u64 {
        sum_where(&self.changed, |set| set & rules != 0)
    }

    /// Unchanged rows that `rule` expected to change.
    pub fn unchanged_against(&self, rule: usize) -> u64 {
        sum_where(&self.unchanged, |set| set & bit(rule) != 0)
    }
}

fn sum_where(counts: &HashMap<RuleSet, u64>, accept: impl Fn(RuleSet) -> bool) -> u64 {
    counts
        .iter()
        .filter(|(set, _)| accept(**set))
        .map(|(_, count)| count)
        .sum()
}

pub fn bit(rule: usize) -> RuleSet {
    1 << rule
}

/// One explanation: rules that fit equally well, best first. Usually just one.
pub type Tied = Vec<usize>;

/// Chooses one rule, or two rules for a column with two causes, or none.
pub fn choose(counts: &TestCounts, needs: &[Needs]) -> Vec<Tied> {
    let total: u64 = counts.changed.values().sum();
    let eligible: Vec<usize> = (0..needs.len())
        .filter(|&r| counts.explained_by(bit(r)) >= MIN_ROWS)
        .filter(|&r| counts.distinct[r].len() >= needs[r].distinct)
        .collect();

    // Every single rule and every pair of rules is compared. With at most 64 rules, that is cheap.
    let mut options: Vec<Vec<usize>> = eligible.iter().map(|&r| vec![r]).collect();
    for (i, &first) in eligible.iter().enumerate() {
        for &second in &eligible[i + 1..] {
            options.push(vec![first, second]);
        }
    }
    let scored: Vec<(f64, Vec<usize>)> = options
        .into_iter()
        .filter(|rules| {
            let together = counts.explained_by(rules.iter().fold(0, |set, &r| set | bit(r)));
            together as f64 >= MIN_SHARE * total as f64 && each_is_needed(counts, rules)
        })
        .map(|rules| (surprise(counts, &rules, needs, total), rules))
        .collect();

    // `min_by` keeps the first of several equal options, and options are in a fixed order.
    let Some((best_score, best)) = scored
        .iter()
        .min_by(|(a, _), (b, _)| a.total_cmp(b))
        .cloned()
    else {
        return Vec::new();
    };

    // For each rule of the best option: which other rules could take its place?
    let mut explanations = Vec::new();
    for (slot, &rule) in best.iter().enumerate() {
        let others: Vec<usize> = without(&best, slot);
        let mut tied: Vec<(f64, usize)> = scored
            .iter()
            .filter(|(score, _)| *score <= best_score + TIE)
            .filter_map(|(score, rules)| {
                let replacement = rules.iter().find(|r| !others.contains(r))?;
                let same_others = others.iter().all(|r| rules.contains(r));
                (rules.len() == best.len() && same_others && *replacement != rule)
                    .then_some((*score, *replacement))
            })
            .collect();
        tied.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.1.cmp(&b.1)));
        let mut explanation = vec![rule];
        explanation.extend(tied.into_iter().map(|(_, r)| r));
        explanations.push(explanation);
    }
    // The rule that explains most comes first.
    explanations.sort_by_key(|tied| std::cmp::Reverse(counts.explained_by(bit(tied[0]))));
    explanations
}

/// Rules that fit only a part of the changes, the most frequent first. Meant for columns for which
/// [`choose`] found nothing: a partial pattern is a hint for the reader and explains no row.
///
/// A rule with a cost can adapt to almost anything, so a partial fit of such a rule says nothing. In
/// practice this is the renaming of codes, which fits a part of any column of small random numbers.
pub fn partial_patterns(counts: &TestCounts, needs: &[Needs]) -> Vec<Tied> {
    let total: u64 = counts.changed.values().sum();
    let mut patterns: Vec<Tied> = Vec::new();
    let mut seen: RuleSet = 0;
    loop {
        // Only changes that no earlier pattern fits count for the next one.
        let new_changes = |rule: usize| {
            sum_where(&counts.changed, |set| {
                set & bit(rule) != 0 && set & seen == 0
            })
        };
        let next = (0..needs.len())
            .filter(|&r| needs[r].cost == 0.0)
            .filter(|&r| counts.distinct[r].len() >= needs[r].distinct)
            .map(|r| (new_changes(r), r))
            .filter(|&(n, _)| n >= MIN_ROWS && n as f64 >= PARTIAL_SHARE * total as f64)
            // Most changes first, then fewest unchanged rows against it, then the order of the rules.
            .min_by_key(|&(n, r)| (std::cmp::Reverse(n), counts.unchanged_against(r), r));
        let Some((_, best)) = next else {
            return patterns;
        };
        let mut pattern = vec![best];
        pattern.extend((0..needs.len()).filter(|&r| r != best && same_rows(counts, best, r)));
        seen |= pattern.iter().fold(0, |set, &r| set | bit(r));
        patterns.push(pattern);
    }
}

/// True if both rules fit exactly the same changes and as many unchanged rows speak against them.
fn same_rows(counts: &TestCounts, a: usize, b: usize) -> bool {
    counts
        .changed
        .keys()
        .all(|set| (set & bit(a) != 0) == (set & bit(b) != 0))
        && counts.unchanged_against(a) == counts.unchanged_against(b)
}

fn without(rules: &[usize], slot: usize) -> Vec<usize> {
    let mut others = rules.to_vec();
    others.remove(slot);
    others
}

/// Every rule in a pair must explain enough rows that the other one does not.
fn each_is_needed(counts: &TestCounts, rules: &[usize]) -> bool {
    rules.iter().enumerate().all(|(slot, &rule)| {
        let others = without(rules, slot).iter().fold(0, |set, &r| set | bit(r));
        let own = sum_where(&counts.changed, |set| {
            set & bit(rule) != 0 && set & others == 0
        });
        own >= MIN_ROWS
    })
}

fn surprise(counts: &TestCounts, rules: &[usize], needs: &[Needs], total: u64) -> f64 {
    let all = rules.iter().fold(0, |set, &r| set | bit(r));
    let unexplained = total - counts.explained_by(all);
    let mut surprise = UNEXPLAINED * unexplained as f64;
    let mut claimed = 0;
    for &rule in rules {
        // A row explained by both rules counts for the first one only.
        let hits = sum_where(&counts.changed, |set| {
            set & bit(rule) != 0 && set & claimed == 0
        });
        surprise += patchiness(hits, counts.unchanged_against(rule));
        surprise += COST_PER_RULE + needs[rule].cost;
        claimed |= bit(rule);
    }
    surprise
}

/// The surprise of a rule that applied to `hits` rows but skipped `misses` others.
///
/// If a rule holds for a share p of its rows, each hit has probability p and each miss 1-p. The
/// result is -ln of the probability of the whole pattern. It is 0 if the rule held everywhere, and
/// largest if it held for a random half.
fn patchiness(hits: u64, misses: u64) -> f64 {
    let total = (hits + misses) as f64;
    let part = |count: u64| {
        if count == 0 {
            0.0
        } else {
            -(count as f64) * (count as f64 / total).ln()
        }
    };
    part(hits) + part(misses)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn counts(changed: &[(RuleSet, u64)], unchanged: &[(RuleSet, u64)]) -> TestCounts {
        TestCounts {
            changed: changed.iter().copied().collect(),
            unchanged: unchanged.iter().copied().collect(),
            distinct: vec![(0..MIN_DISTINCT as u64).collect(); 3],
        }
    }

    fn choose(counts: &TestCounts, rules: usize) -> Vec<Tied> {
        let needs = Needs {
            distinct: MIN_DISTINCT,
            cost: 0.0,
        };
        super::choose(counts, &vec![needs; rules])
    }

    #[test]
    fn a_costly_rule_loses_against_a_simple_one_that_fits_as_well() {
        let simple = Needs {
            distinct: MIN_DISTINCT,
            cost: 0.0,
        };
        let costly = Needs {
            cost: 50.0,
            ..simple
        };
        let c = counts(&[(0b11, 1000)], &[]);
        assert_eq!(super::choose(&c, &[costly, simple]), vec![vec![1]]);
    }

    #[test]
    fn a_few_rows_are_never_enough() {
        assert!(choose(&counts(&[(0b1, 19)], &[]), 1).is_empty());
        assert_eq!(choose(&counts(&[(0b1, 20)], &[]), 1), vec![vec![0]]);
    }

    #[test]
    fn many_rows_with_one_and_the_same_change_are_not_enough() {
        let mut c = counts(&[(0b1, 5000)], &[]);
        c.distinct[0] = HashSet::from([1]);
        assert!(choose(&c, 1).is_empty());
    }

    #[test]
    fn unchanged_rows_decide_between_rules_that_explain_the_same_changes() {
        // Rule 0 expected 800 more rows to change, rule 1 did not.
        let c = counts(&[(0b11, 1000)], &[(0b01, 800)]);
        assert_eq!(choose(&c, 2), vec![vec![1]]);
    }

    #[test]
    fn equal_rules_are_both_reported() {
        let c = counts(&[(0b11, 1000)], &[(0b11, 10)]);
        assert_eq!(choose(&c, 2), vec![vec![0, 1]]);
    }

    #[test]
    fn two_causes_are_found_but_one_rule_is_preferred() {
        let c = counts(&[(0b01, 600), (0b10, 400)], &[]);
        assert_eq!(choose(&c, 2), vec![vec![0], vec![1]]);
        let c = counts(&[(0b101, 600), (0b110, 400)], &[]);
        assert_eq!(choose(&c, 3), vec![vec![2]]);
    }

    fn partial(counts: &TestCounts, rules: usize) -> Vec<Tied> {
        let needs = Needs {
            distinct: MIN_DISTINCT,
            cost: 0.0,
        };
        partial_patterns(counts, &vec![needs; rules])
    }

    #[test]
    fn a_partial_pattern_needs_30_percent_of_the_changes_and_20_rows() {
        assert_eq!(partial(&counts(&[(1, 300), (0, 700)], &[]), 1), [[0]]);
        assert!(partial(&counts(&[(1, 299), (0, 701)], &[]), 1).is_empty());
        assert_eq!(partial(&counts(&[(1, 20), (0, 30)], &[]), 1), [[0]]);
        assert!(partial(&counts(&[(1, 19), (0, 30)], &[]), 1).is_empty());
    }

    #[test]
    fn a_costly_rule_is_never_a_partial_pattern() {
        let costly = Needs {
            distinct: MIN_DISTINCT,
            cost: 1.0,
        };
        let c = counts(&[(1, 700), (0, 300)], &[]);
        assert!(partial_patterns(&c, &[costly]).is_empty());
    }

    #[test]
    fn a_partial_pattern_needs_different_changes() {
        let mut c = counts(&[(0b1, 400), (0, 600)], &[]);
        c.distinct[0] = HashSet::from([1]);
        assert!(partial(&c, 1).is_empty());
    }

    #[test]
    fn a_second_partial_pattern_needs_changes_of_its_own() {
        let c = counts(&[(0b01, 400), (0b10, 300), (0, 300)], &[]);
        assert_eq!(partial(&c, 2), [[0], [1]]);
        let c = counts(&[(0b11, 300), (0b01, 100), (0b10, 50), (0, 550)], &[]);
        assert_eq!(partial(&c, 2), [[0]]);
    }

    #[test]
    fn partial_patterns_that_fit_the_same_rows_are_shown_together() {
        let changed = [(0b11, 400), (0, 600)];
        assert_eq!(partial(&counts(&changed, &[(0b11, 9)]), 2), [[0, 1]]);
        assert_eq!(partial(&counts(&changed, &[(0b01, 9)]), 2), [[1]]);
    }

    #[test]
    fn mostly_unexplained_means_no_explanation() {
        let c = counts(&[(0b1, 700), (0, 300)], &[]);
        assert!(choose(&c, 1).is_empty());
    }
}
