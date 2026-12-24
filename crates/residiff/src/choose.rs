//! Deciding which rules to report for a column.
//!
//! By now every suggested rule has been tested on every row. For the decision, the rows themselves are no
//! longer needed: rows that agree on all tests are counted together in [`TestCounts`].
//!
//! The question asked for each rule is: "How surprising would these files be if this rule were
//! true?" That gives one number per rule, its surprise. The least surprising rule wins, and rules
//! that are practically as good are reported next to it.

use std::collections::{HashMap, HashSet};

use crate::value::Value;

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
/// How unlikely a coincidence must be, see [`strength`]. 10 is less than 1 in 20,000.
const MIN_STRENGTH: f64 = 10.0;
/// If fewer than this share of the rows with a value got the same new one, that is not worth a mention.
const NEARLY_REPLACED: f64 = 0.9;

/// What a rule has to bring and what it costs, see the methods with these names in [`crate::rules::Rule`].
#[derive(Clone, Copy)]
pub struct Needs {
    pub distinct: usize,
    pub cost: f64,
    pub chance: f64,
    /// True for the rule about one value that was replaced everywhere. It cannot show different changes,
    /// so it does not compete with the others. See [`add_replaced_values`].
    pub one_value: bool,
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
    /// Hashes of different changes that each rule explains, no more than the rule needs.
    pub distinct: Vec<HashSet<u64>>,
    /// Only for the rule about one value.
    pub values: Vec<ValueCounts>,
}

/// Rows that hold one of the two values of a replacement A → B in the old file.
#[derive(Clone, Default)]
pub struct ValueCounts {
    pub with_a: u64,
    pub with_b: u64,
    pub changed_from_b: u64,
    pub from_b_to_a: u64,
}

impl ValueCounts {
    pub fn add(&mut self, (a, b): (&Value, &Value), old: &Value, new: &Value) {
        if a.same_as(old) {
            self.with_a += 1;
        } else if b.same_as(old) {
            self.with_b += 1;
            self.changed_from_b += u64::from(!old.same_as(new));
            self.from_b_to_a += u64::from(a.same_as(new));
        }
    }

    fn merge(&mut self, other: &ValueCounts) {
        self.with_a += other.with_a;
        self.with_b += other.with_b;
        self.changed_from_b += other.changed_from_b;
        self.from_b_to_a += other.from_b_to_a;
    }
}

impl TestCounts {
    pub fn new(rules: usize) -> Self {
        TestCounts {
            distinct: vec![HashSet::new(); rules],
            values: vec![ValueCounts::default(); rules],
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
        for (mine, theirs) in self.values.iter_mut().zip(&other.values) {
            mine.merge(theirs);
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

    /// Does the rule fit too many changes for a coincidence?
    fn beats_chance(&self, rule: usize, needs: &Needs) -> bool {
        let changed = self.changed.values().sum();
        strength(self.explained_by(bit(rule)), changed, needs.chance) >= MIN_STRENGTH
    }

    /// The same question for the rule about one value A → B. In a column where nearly every value changed,
    /// it means nothing that A is gone. So the other rows show how likely a change is.
    fn replacement_beats_chance(&self, rule: usize) -> bool {
        let share = |part: u64, all: u64| part as f64 / all.max(1) as f64;
        let values = &self.values[rule];
        let changed: u64 = self.changed.values().sum();
        let unchanged: u64 = self.unchanged.values().sum();

        // Rows without A.
        let rows = changed + unchanged - values.with_a;
        let changes = changed - (values.with_a - self.unchanged_against(rule));
        // Rows without A and B. If B is very common and cells are drawn again at random, then most B stay B,
        // and only these rows show how much really changed.
        let other_rows = rows - values.with_b;
        let second = if other_rows >= MIN_ROWS {
            share(changes - values.changed_from_b, other_rows)
        } else {
            // Values that were mixed at random go from B to A as often as from A to B.
            share(values.from_b_to_a, values.with_a).min(1.0)
        };
        let chance = share(changes, rows).max(second);
        strength(self.explained_by(bit(rule)), values.with_a, chance) >= MIN_STRENGTH
    }
}

/// How surprising it is that something holds in `hits` of `rows` rows, if it would hold in the share
/// `chance` of them by accident. The probability of that is at most e^-strength (Chernoff bound).
fn strength(hits: u64, rows: u64, chance: f64) -> f64 {
    let share = hits as f64 / rows.max(1) as f64;
    if share <= chance {
        return 0.0;
    }
    // 0 * ln(0) counts as 0. If `chance` is 0, the first part is infinite, as it should be.
    let part = |share: f64, expected: f64| {
        if share == 0.0 {
            0.0
        } else {
            share * (share / expected).ln()
        }
    };
    rows as f64 * (part(share, chance) + part(1.0 - share, 1.0 - chance))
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
        .filter(|&r| !needs[r].one_value)
        .filter(|&r| counts.explained_by(bit(r)) >= MIN_ROWS)
        .filter(|&r| counts.distinct[r].len() >= needs[r].distinct)
        .filter(|&r| counts.beats_chance(r, &needs[r]))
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

/// Adds values that were replaced everywhere to what [`choose`] found. Not a single row may have kept the
/// value or got a third one. In return, such an explanation does not have to cover most of the changes.
pub fn add_replaced_values(counts: &TestCounts, needs: &[Needs], explanations: &mut Vec<Tied>) {
    let mut replaced: Vec<usize> = (0..needs.len())
        .filter(|&r| needs[r].one_value)
        .filter(|&r| counts.explained_by(bit(r)) == counts.values[r].with_a)
        .filter(|&r| counts.replacement_beats_chance(r))
        .collect();

    // The rule with a cost is a list of renamed codes. If only one of its pairs matters, then the simpler
    // statement about this one value takes its place.
    let without_rule = |codes: usize, r: usize| {
        sum_where(&counts.changed, |set| {
            set & bit(codes) != 0 && set & bit(r) == 0
        })
    };
    explanations.retain(|tied| {
        let is_codes = tied.len() == 1 && needs[tied[0]].cost > 0.0;
        !(is_codes
            && replaced
                .iter()
                .any(|&r| without_rule(tied[0], r) < MIN_ROWS))
    });

    let others = explanations.iter().fold(0, |set, tied| set | bit(tied[0]));
    replaced.retain(|&r| {
        let own = sum_where(&counts.changed, |set| {
            set & bit(r) != 0 && set & others == 0
        });
        own >= MIN_ROWS
    });
    replaced.sort_by_key(|&r| std::cmp::Reverse(counts.explained_by(bit(r))));
    explanations.extend(replaced.into_iter().map(|r| vec![r]));
}

/// True if a value was replaced nearly everywhere, but not everywhere.
fn nearly_replaced(counts: &TestCounts, rule: usize) -> bool {
    let rows = counts.values[rule].with_a;
    let hits = counts.explained_by(bit(rule));
    hits < rows
        && hits as f64 >= NEARLY_REPLACED * rows as f64
        && counts.replacement_beats_chance(rule)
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
            .filter(|&r| {
                if needs[r].one_value {
                    return nearly_replaced(counts, r);
                }
                needs[r].cost == 0.0
                    && counts.distinct[r].len() >= needs[r].distinct
                    && counts.beats_chance(r, &needs[r])
            })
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
            values: vec![ValueCounts::default(); 3],
        }
    }

    /// What most rules need.
    const USUAL: Needs = Needs {
        distinct: MIN_DISTINCT,
        cost: 0.0,
        chance: 0.0,
        one_value: false,
    };

    fn choose(counts: &TestCounts, rules: usize) -> Vec<Tied> {
        super::choose(counts, &vec![USUAL; rules])
    }

    #[test]
    fn a_costly_rule_loses_against_a_simple_one_that_fits_as_well() {
        let costly = Needs {
            cost: 50.0,
            ..USUAL
        };
        let c = counts(&[(0b11, 1000)], &[]);
        assert_eq!(super::choose(&c, &[costly, USUAL]), vec![vec![1]]);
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
        partial_patterns(counts, &vec![USUAL; rules])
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
        let costly = Needs { cost: 1.0, ..USUAL };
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

    #[test]
    fn strength_grows_with_rows_and_falls_with_chance() {
        assert_eq!(strength(20, 20, 0.0), f64::INFINITY);
        assert_eq!(strength(20, 20, 1.0), 0.0);
        assert_eq!(strength(10, 100, 0.1), 0.0);
        // Twenty heads in twenty throws of a coin: 1 in 2^20.
        assert!((strength(20, 20, 0.5) - 20.0 * 2f64.ln()).abs() < 1e-9);
        assert!((strength(90, 100, 0.5) - 36.8).abs() < 0.1);
    }

    #[test]
    fn a_fit_that_chance_explains_is_no_explanation() {
        let c = counts(&[(1, 850), (0, 150)], &[]);
        let by_chance = |chance| [Needs { chance, ..USUAL }];
        assert_eq!(super::choose(&c, &by_chance(0.5)), [[0]]);
        assert!(super::choose(&c, &by_chance(0.84)).is_empty());
        let c = counts(&[(1, 400), (0, 600)], &[]);
        assert_eq!(partial_patterns(&c, &by_chance(0.2)), [[0]]);
        assert!(partial_patterns(&c, &by_chance(0.4)).is_empty());
    }

    /// Rule 0 is a list of renamed codes, rule 1 an ordinary rule, rule 2 is about one value.
    fn with_one_value(counts: &TestCounts) -> Vec<Tied> {
        let codes = Needs {
            distinct: 2,
            cost: 14.0,
            ..USUAL
        };
        let one = Needs {
            distinct: 1,
            one_value: true,
            ..USUAL
        };
        let needs = [codes, USUAL, one];
        let mut explanations = super::choose(counts, &needs);
        add_replaced_values(counts, &needs, &mut explanations);
        explanations
    }

    /// `with_a` rows had the value of rule 2.
    fn one_value_counts(
        changed: &[(RuleSet, u64)],
        unchanged: &[(RuleSet, u64)],
        with_a: u64,
    ) -> TestCounts {
        let mut result = counts(changed, unchanged);
        result.values[2].with_a = with_a;
        result
    }

    #[test]
    fn a_value_replaced_everywhere_needs_no_majority() {
        let unchanged = [(0, 1000)];
        let c = one_value_counts(&[(0b100, 20), (0, 200)], &unchanged, 20);
        assert_eq!(with_one_value(&c), [[2]]);
        let c = one_value_counts(&[(0b100, 19), (0, 200)], &unchanged, 19);
        assert!(with_one_value(&c).is_empty());
    }

    #[test]
    fn one_row_that_kept_the_value_makes_it_a_partial_pattern() {
        let needs = [Needs {
            distinct: 1,
            one_value: true,
            ..USUAL
        }; 3];
        // One row kept the value, or one got a third value.
        for c in [
            one_value_counts(&[(0b100, 90)], &[(0b100, 1), (0, 900)], 91),
            one_value_counts(&[(0b100, 90), (0, 1)], &[(0, 900)], 91),
        ] {
            assert!(with_one_value(&c).is_empty());
            assert_eq!(partial_patterns(&c, &needs), [[2]]);
        }
        let c = one_value_counts(&[(0b100, 89)], &[(0b100, 10), (0, 900)], 99);
        assert!(partial_patterns(&c, &needs).is_empty());
    }

    #[test]
    fn a_replaced_value_means_nothing_if_all_values_changed() {
        let c = one_value_counts(&[(0b100, 100), (0, 900)], &[], 100);
        assert!(with_one_value(&c).is_empty());
        let c = one_value_counts(&[(0b100, 100), (0, 450)], &[(0, 450)], 100);
        assert_eq!(with_one_value(&c), [[2]]);
    }

    #[test]
    fn a_replaced_value_means_nothing_if_values_were_mixed_at_random() {
        // 25 of 25 rows went from A to B. B is so common that most of its 1,900 rows drew B again.
        let mut c = one_value_counts(&[(0b100, 25), (0, 100)], &[(0, 1850)], 25);
        c.values[2].with_b = 1900;
        c.values[2].changed_from_b = 50;
        assert!(with_one_value(&c).is_empty());
        // The same without any other value: about as many rows went from B to A.
        let mut c = one_value_counts(&[(0b100, 25), (0, 23)], &[(0, 1900)], 25);
        c.values[2].with_b = 1923;
        c.values[2].changed_from_b = 23;
        c.values[2].from_b_to_a = 23;
        assert!(with_one_value(&c).is_empty());
        c.values[2].from_b_to_a = 0;
        assert_eq!(with_one_value(&c), [[2]]);
    }

    #[test]
    fn other_rules_go_before_a_replaced_value() {
        let unchanged = [(0, 1000)];
        let c = one_value_counts(&[(0b110, 500), (0b010, 500)], &unchanged, 500);
        assert_eq!(with_one_value(&c), [[1]]);
        let c = one_value_counts(&[(0b100, 100), (0b010, 500)], &unchanged, 100);
        assert_eq!(with_one_value(&c), [[1], [2]]);
    }

    #[test]
    fn a_list_of_codes_with_one_frequent_pair_is_one_replaced_value() {
        let unchanged = [(0, 1000)];
        let c = one_value_counts(&[(0b101, 500), (0b001, 19)], &unchanged, 500);
        assert_eq!(with_one_value(&c), [[2]]);
        let c = one_value_counts(&[(0b101, 500), (0b001, 20)], &unchanged, 500);
        assert_eq!(with_one_value(&c), [[0]]);
    }
}
