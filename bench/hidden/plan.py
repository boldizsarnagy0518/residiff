"""Which errors to plant, and how often: the case split of bench/SPEC.md."""

from dataclasses import dataclass

import numpy as np


@dataclass
class Part:
    """One planted rule. `variant` picks its kind, `side` the file that is changed."""

    rule: str
    variant: object
    side: str


@dataclass
class Unit:
    """One column to build, or two for swapped columns."""

    case: str
    parts: list
    separable: bool | None = None

    @property
    def width(self):
        return 2 if self.parts[0].rule == "swapped_columns" else 1


VARIANTS = {
    "time_shift": ["constant", "daylight_saving"],
    "rounding": [3, 2, 1, 0, -1, -2],
    "scaling": ["full", "rounded"],
    "truncation": ["text", "number", "time"],
    "whitespace_case": ["edges", "inner", "upper", "lower"],
    "day_month_swap": ["date", "timestamp"],
    "float32_cast": [None],
    "sign_flip": [None],
    "unicode": ["nfc", "nfd", "accents_removed"],
    "wrong_encoding": ["windows-1252", "windows-1250", "latin-1"],
    "null_equivalent": ["N/A", "NULL", "-", "0", "-999", "1900-01-01"],
    "value_mapping": [None],
    "swapped_columns": ["number", "count", "timestamp", "date", "text", "text"],
}
SIDES = ["new", "new", "new", "old"]
NO_SIDE = {"time_shift", "scaling", "day_month_swap", "sign_flip", "value_mapping", "swapped_columns"}

GROUPS = {
    1: ["time_shift", "rounding", "scaling", "truncation", "whitespace_case"],
    2: ["day_month_swap", "float32_cast", "sign_flip", "unicode", "wrong_encoding",
        "null_equivalent", "value_mapping", "swapped_columns"],
}

# Columns per rule: (variants of the separable ones, variants of the not separable ones).
LOOKALIKES = {
    "time_shift": (["constant", "daylight_saving"] * 5, ["constant", "daylight_saving"] * 5),
    "rounding": ([None] * 10, [None] * 10),
    "scaling": (["rounded"] * 20, []),
    "truncation": (["number"] * 4 + ["time"] * 3 + ["text"] * 3, ["number"] * 3 + ["time"] * 4 + ["text"] * 3),
    "whitespace_case": (["edges"] * 10, ["edges"] * 10),
    "day_month_swap": ([None] * 10, [None] * 10),
    "value_mapping": ([None] * 20, []),
}

# (columns, first cause, second cause). Every rule comes to 20 instances.
CONSTANT, DAYLIGHT = ("time_shift", "constant"), ("time_shift", "daylight_saving")
ROUND, CUT_NUMBER = ("rounding", None), ("truncation", "number")
CUT_TIME, CUT_TEXT = ("truncation", "time"), ("truncation", "text")
FULL, ROUNDED = ("scaling", "full"), ("scaling", "rounded")
EDGES, INNER, UPPER, LOWER = (("whitespace_case", kind) for kind in ["edges", "inner", "upper", "lower"])
NFC, NFD, NO_ACCENTS = (("unicode", kind) for kind in ["nfc", "nfd", "accents_removed"])
W1252, W1250, LATIN = (("wrong_encoding", name) for name in ["windows-1252", "windows-1250", "latin-1"])
MAPPING, SWAPPED = ("value_mapping", None), ("swapped_columns", "timestamp")
TWO_CAUSES = {
    1: [
        (2, CONSTANT, CONSTANT), (3, CONSTANT, DAYLIGHT), (1, DAYLIGHT, DAYLIGHT),
        (3, CONSTANT, CUT_TIME), (5, DAYLIGHT, CUT_TIME),
        (5, ROUND, FULL), (4, ROUND, ROUNDED), (4, ROUND, ROUND), (3, ROUND, CUT_NUMBER),
        (4, FULL, ROUNDED), (1, FULL, CUT_NUMBER), (2, ROUNDED, CUT_NUMBER),
        (2, CUT_TEXT, EDGES), (1, CUT_TEXT, INNER), (2, CUT_TEXT, UPPER), (1, CUT_TEXT, LOWER),
        (2, EDGES, INNER), (1, EDGES, UPPER), (1, EDGES, LOWER), (1, INNER, UPPER), (1, INNER, LOWER),
        (1, UPPER, LOWER),
    ],
    2: [
        (20, ("float32_cast", None), ("sign_flip", None)),
        (2, NFC, W1252), (1, NFC, W1250), (1, NFC, LATIN),
        (1, NFD, W1252), (2, NFD, W1250), (1, NFD, LATIN),
        (1, NO_ACCENTS, W1252), (1, NO_ACCENTS, W1250), (2, NO_ACCENTS, LATIN),
        (2, NO_ACCENTS, NFC), (2, NO_ACCENTS, NFD), (2, W1250, W1252), (2, W1250, LATIN),
        (4, MAPPING, ("null_equivalent", "N/A")), (4, MAPPING, ("null_equivalent", "NULL")),
        (4, MAPPING, ("null_equivalent", "-")), (4, MAPPING, ("null_equivalent", "0")),
        (4, MAPPING, ("null_equivalent", "-999")),
        # Two columns each: both are swapped and both have a second cause.
        (5, SWAPPED, ("day_month_swap", "timestamp")), (5, ("swapped_columns", "date"), ("day_month_swap", "date")),
    ],
}

NOISE = {
    "number": ["add", "replace", "shuffle"],
    "time": ["replace", "shuffle", "seconds", "minutes", "hours"],
    "text": ["replace", "shuffle", "edit"],
    "small": ["add", "replace", "shuffle"],
}
NOISE_PER_FAMILY = 250
TOO_FEW = 100


def plan(group, rng):
    """All planted and noise columns of a group, in no particular order."""
    units = []
    for rule in GROUPS[group]:
        units += single_cause_units(rng, rule)
        units += lookalike_units(rng, rule)
    for count, *pair in TWO_CAUSES[group]:
        for _ in range(count):
            parts = [Part(rule, variant, pick_sides(rng, rule, 1)[0]) for rule, variant in pair]
            units.append(Unit("two_causes", parts))
    units += too_few_units(rng, group)
    for family, ways in NOISE.items():
        units += [Unit("noise", [Part(family, way, "new")]) for way in spread(rng, ways, NOISE_PER_FAMILY)]
    return units


def single_cause_units(rng, rule):
    counts = {"easy": 150, "few_rows": 20, "partial": 20, "missing_values": 20}
    if rule not in LOOKALIKES:
        counts["few_rows"] += 10
        counts["partial"] += 10
    units = []
    for case, count in counts.items():
        variants = VARIANTS[rule]
        if rule == "scaling" and case == "easy":
            # All lookalikes of scaling are rounded, so more easy ones are stored in full.
            variants = ["full"] * 85 + ["rounded"] * 65
        units += make_units(rng, case, rule, variants, count)
    return units


def make_units(rng, case, rule, variants, count, separable=None):
    if rule == "swapped_columns":
        count //= 2  # one swap gives a planted label on two columns
    sides = pick_sides(rng, rule, count)
    chosen = spread(rng, variants, count)
    return [Unit(case, [Part(rule, variant, side)], separable) for variant, side in zip(chosen, sides)]


def lookalike_units(rng, rule):
    if rule not in LOOKALIKES:
        return []
    separable, not_separable = LOOKALIKES[rule]
    return (make_units(rng, "lookalike", rule, separable, len(separable), True)
            + make_units(rng, "lookalike", rule, not_separable, len(not_separable), False))


def too_few_units(rng, group):
    """100 columns, spread evenly over the rules of the group."""
    rules = GROUPS[group]
    counts = {rule: TOO_FEW // len(rules) for rule in rules}
    left = TOO_FEW - sum(counts.values())
    for rule in rng.permutation([rule for rule in rules if rule != "swapped_columns"])[:left].tolist():
        counts[rule] += 1
    return [unit for rule, count in counts.items() for unit in make_units(rng, "too_few", rule, VARIANTS[rule], count)]


def pick_sides(rng, rule, count):
    """About 75% new and 25% old; symmetric rules always change the new file."""
    if rule in NO_SIDE:
        return ["new"] * count
    if count < len(SIDES):
        return [str(rng.choice(SIDES)) for _ in range(count)]
    return spread(rng, SIDES, count)


def spread(rng, options, count):
    """`count` items that use the options equally often, in random order."""
    if not count:
        return []
    return [options[i % len(options)] for i in rng.permutation(count)]
