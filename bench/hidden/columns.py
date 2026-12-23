"""Builds one column (or a swapped pair) for a unit of the plan.

Rows 0 .. common-1 exist in both files. The rows after them exist in one file only,
so every count from the spec is taken over the common rows.
"""

from collections import Counter
from dataclasses import dataclass, field

import numpy as np

import causes as c
import values as v
from files import csv_text


@dataclass
class Rows:
    common: int
    total: int


@dataclass
class Column:
    kind: str
    old: np.ndarray
    new: np.ndarray
    old_missing: np.ndarray
    new_missing: np.ndarray
    causes: list = field(default_factory=list)
    affected: list = field(default_factory=list)  # one row mask per cause
    partner: "Column | None" = None  # the other column of a swap


def build_unit(rng, unit, rows, is_csv):
    """Draws again until the affected rows meet the spec (enough rows and different values)."""
    build = pick_builder(unit)
    for _ in range(300):
        columns = build(rng, unit, rows, is_csv)
        if columns and all(acceptable(column, unit.case, rows) for column in columns):
            return columns
    raise RuntimeError(f"could not build {unit}")


def pick_builder(unit):
    if unit.case == "noise":
        return noise_column
    part = unit.parts[-1]  # for value_mapping + null_equivalent the second one decides
    if part.rule == "null_equivalent":
        return null_column
    if unit.width == 2:
        return swapped_pair
    if part.rule == "value_mapping":
        return lookalike_mapping if unit.case == "lookalike" else mapping_column
    if part.rule == "day_month_swap" and unit.case == "lookalike":
        return lookalike_day_month
    if part.rule in ("time_shift", "day_month_swap") or part.variant == "time":
        if unit.case == "lookalike":
            return lookalike_shift if part.rule == "time_shift" else lookalike_cut_time
        return time_column
    if part.rule in ("whitespace_case", "unicode", "wrong_encoding") or part.variant == "text":
        return lookalike_text if unit.case == "lookalike" else text_column
    if unit.case == "lookalike":
        return lookalike_scaling if part.rule == "scaling" else lookalike_rounding
    return number_column


def acceptable(column, case, rows):
    if case == "noise":
        return True
    exempt = {"value_mapping", "null_equivalent"} & {cause.rule for cause in column.causes}
    for cause, mask in zip(column.causes, column.affected):
        mask = mask[: rows.common]
        count = int(mask.sum())
        old = column.old[: rows.common][mask]
        if count < (3 if case == "too_few" else 25):
            return False
        if case == "too_few":
            continue
        # The spec asks for 20. With 21 the column can never pass for a mapping of 20 codes.
        if not exempt and len(set(old.tolist())) < 21:
            return False
        if cause.rule == "time_shift" and case != "lookalike" and not both_seasons(old):
            return False
    return True


def both_seasons(times):
    """At least 5 rows in deep winter and in summer, or constant and daylight saving look the same."""
    month = times.astype("datetime64[M]").astype(int) % 12 + 1
    winter = np.isin(month, [12, 1, 2]).sum()
    summer = np.isin(month, [5, 6, 7, 8, 9]).sum()
    return winter >= 5 and summer >= 5


# ---------------------------------------------------------------- planting


def plant(rng, kind, base, causes, case, rows, missing=None, gaps=None):
    """Applies one or two causes to the base values as the case asks.

    missing: rows without a value on both sides. gaps: rows without one on the old and on
    the new side only; drawn here if the case needs them and they are not given.
    """
    n = rows.total
    missing = np.zeros(n, bool) if missing is None else missing
    column = Column(kind, base, base, missing.copy(), missing.copy(), causes)

    owned = share_rows(rng, causes, n)
    for cause, own in zip(causes, owned):
        base = cause.prepare(rng, base, own)
    column.old, column.new = base.copy(), base.copy()

    changed = [cause.change(base) for cause in causes]
    for cause, own, value in zip(causes, owned, changed):
        if cause.rows is not None:
            column.affected.append(cause.rows)
        else:
            column.affected.append(own & ~missing & (value != base))
    if len(causes) == 2:
        limit_larger(rng, column.affected, rows)
    elif causes[0].rows is None:
        column.affected[0] = choose_rows(rng, column.affected[0], case, rows)

    for cause, mask, value in zip(causes, column.affected, changed):
        side, side_missing = sides(column, cause)
        side[mask] = value[mask]
        side_missing[mask] = False
    if case == "easy":
        replace_some(rng, column, rows)
    if case == "missing_values":
        gone_old, gone_new = gaps or draw_gaps(rng, missing, rows)
        column.old_missing[gone_old] = True
        column.new_missing[gone_new] = True
        for mask in column.affected:
            mask[gone_old] = mask[gone_new] = False
    return column


def sides(column, cause):
    if cause.side == "new":
        return column.new, column.new_missing
    return column.old, column.old_missing


def share_rows(rng, causes, n):
    """Gives every row to one of the causes."""
    if len(causes) == 1:
        return [np.ones(n, bool)]
    fixed = next((cause.rows for cause in causes if cause.rows is not None), None)
    if fixed is None:
        first = rng.random(n) < rng.uniform(0.3, 0.7)
    else:
        first = fixed if causes[0].rows is not None else ~fixed
    return [first, ~first]


def limit_larger(rng, affected, rows):
    """Undoes changes of the larger cause until the smaller one has 27 to 50% of all."""
    counts = [int(mask[: rows.common].sum()) for mask in affected]
    small, large = sorted(counts)
    share = rng.uniform(0.27, 0.5)
    if small == 0 or small / (small + large) >= 0.27:
        return
    keep = int(small * (1 - share) / share)
    mask = affected[counts.index(large)]
    mask[rng.permutation(np.flatnonzero(mask[: rows.common]))[keep:]] = False


def choose_rows(rng, eligible, case, rows):
    """Which eligible rows are affected: all of them, or as many as the case allows."""
    common = np.flatnonzero(eligible[: rows.common])
    if case == "few_rows":
        count = int(rng.integers(25, 61))
    elif case == "too_few":
        count = int(rng.integers(3, 16))
    elif case == "partial":
        count = round(rng.uniform(0.11, 0.59) * len(common))
    else:
        return eligible.copy()
    if count > len(common):
        return np.zeros(rows.total, bool)  # not acceptable, so the column is drawn again
    chosen = eligible & (rng.random(rows.total) < count / max(len(common), 1))
    chosen[: rows.common] = False
    chosen[rng.choice(common, count, replace=False)] = True
    return chosen


def replace_some(rng, column, rows):
    """Replaces 0 to 3% of the changes by the value of another random row."""
    cause, mask = column.causes[0], column.affected[0]
    side, side_missing = sides(column, cause)
    other = column.old if cause.side == "new" else column.new
    changed = np.flatnonzero(mask[: rows.common])
    pool = side[~side_missing]
    for row in rng.choice(changed, int(rng.uniform(0, 0.03) * len(changed)), replace=False).tolist():
        for value in pool[rng.integers(0, len(pool), 200)]:
            if value != side[row] and value != other[row]:
                side[row] = value
                mask[row] = False
                break


def exact_share(rng, share, rows):
    """A random mask over exactly this share of the common rows (and about that of the others)."""
    mask = rng.random(rows.total) < share
    mask[: rows.common] = False
    mask[rng.choice(rows.common, round(share * rows.common), replace=False)] = True
    return mask


def both_missing(rng, case, rows):
    if case != "missing_values":
        return np.zeros(rows.total, bool)
    return exact_share(rng, rng.uniform(0.11, 0.39), rows)


def draw_gaps(rng, missing, rows):
    """1 to 3% of rows that stop being missing (no old value) or become missing (no new value)."""
    present = np.flatnonzero(~missing[: rows.common])
    chosen = rng.choice(present, round(rng.uniform(0.011, 0.029) * rows.common), replace=False)
    is_new = rng.random(len(chosen)) < rng.uniform(0.2, 0.8)
    return chosen[~is_new], chosen[is_new]


def odd_rows(rng, rows):
    """The 10 to 30 rows that tell two similar readings apart."""
    return rng.choice(rows.common, int(rng.integers(10, 31)), replace=False)


# ---------------------------------------------------------------- numbers

POWERS_OF_TEN = [0.001, 0.01, 0.1, 10, 100, 1000]
UNITS = [
    2.54, 1 / 2.54, 0.3048, 1 / 0.3048, 0.9144, 1.609344, 1 / 1.609344, 1.852, 0.45359237, 1 / 0.45359237,
    28.349523125, 3.785411784, 1 / 3.785411784, 4.184, 3.6, 1 / 3.6, 60, 1 / 60, 24, 1 / 24, 6.894757, 1.35962, 0.7457,
]
PERCENTAGES = [1.27, 1.2, 1.19, 1.21, 1.05, 1.1, 1.03, 1.025, 1.15, 1.5, 0.95, 0.9, 0.85, 0.8, 0.97, 0.75, 0.5, 1 / 1.27, 1 / 1.2]


def pick_factor(rng):
    options = [POWERS_OF_TEN, UNITS, PERCENTAGES][int(rng.integers(3))]
    return float(options[int(rng.integers(len(options)))])


def number_column(rng, unit, rows, is_csv):
    # First decide the parameters, then draw base values that can show them.
    settings, decimals_needed, smallest = [], 0, 1.0
    for part in unit.parts:
        if part.rule == "scaling":
            setting = pick_factor(rng)
            if part.variant == "rounded":
                smallest = max(smallest, 20 / setting)
        elif part.rule in ("rounding", "truncation"):
            options = [3, 2, 1, 0, -1, -2] if part.rule == "rounding" else [3, 2, 1, 0]
            setting = part.variant if isinstance(part.variant, int) else int(rng.choice(options))
            decimals_needed = max(decimals_needed, setting + 1)
            smallest = max(smallest, 100 * 10.0**-setting)
        else:
            setting = None
        settings.append(setting)
    rules = [part.rule for part in unit.parts]
    if len(rules) == 2 and rules[0] == rules[1] and settings[0] == settings[1]:
        return None  # two causes of one rule must differ

    if "float32_cast" in rules:
        decimals_needed = 1
    rounded = any(part.variant == "rounded" for part in unit.parts)
    decimals = None
    if rounded or rng.random() < 0.65:
        decimals = decimals_needed + int(rng.integers(0, 4))
    whole = decimals_needed == 0 and "scaling" not in rules and rng.random() < 0.5
    if whole:
        decimals = 0
    if rules == ["float32_cast"] and rng.random() < 0.12:
        decimals, smallest = 0, 2e8  # whole numbers too large for 32 bits
    size = v.random_size(rng, smallest, decimals)
    base = v.numbers(rng, rows.total, decimals, size)
    if whole:
        base = base.astype(np.int64)

    causes = []
    for part, setting in zip(unit.parts, settings):
        if part.rule == "scaling":
            causes.append(c.scaling(setting, max(2, decimals) if part.variant == "rounded" else None))
        elif part.rule == "rounding":
            causes.append(c.rounding(setting, part.side, half_up=bool(rng.random() < 0.6)))
        elif part.rule == "truncation":
            causes.append(c.cut_number(setting, part.side))
        elif part.rule == "float32_cast":
            causes.append(c.float32_cast(part.side))
        else:
            causes.append(c.sign_flip())
    kind = "count" if whole else "number"
    return [plant(rng, kind, base, causes, unit.case, rows, both_missing(rng, unit.case, rows))]


def lookalike_rounding(rng, unit, rows, is_csv):
    """Almost every dropped part is below one half, so rounding and truncation agree."""
    part = unit.parts[0]
    decimals = int(rng.integers(0, 4))
    steps = 10 ** int(rng.integers(1, 4))  # the old column has 1 to 3 more decimals
    whole = np.floor(np.abs(v.numbers(rng, rows.total, None, v.random_size(rng, 100)))).astype(np.int64)
    dropped = rng.integers(1, steps // 2, rows.total)
    if unit.separable:
        odd = odd_rows(rng, rows)
        dropped[odd] = rng.integers(steps // 2 + 1, steps, len(odd))
    base = (whole * steps + dropped) / (steps * 10**decimals)
    if rng.random() < 0.3:
        base = np.where(rng.random(rows.total) < rng.uniform(0.05, 0.6), -base, base)
    if part.rule == "rounding":
        cause = c.rounding(decimals, part.side, half_up=bool(rng.random() < 0.6))
    else:
        cause = c.cut_number(decimals, part.side)
    return [plant(rng, "number", base, [cause], unit.case, rows)]


def lookalike_scaling(rng, unit, rows, is_csv):
    """Old values so close together that the difference is the same in all but a few rows."""
    factor = float(rng.choice([1.005, 1.01, 1.015, 1.02, 1.025, 1.03, 0.995, 0.99, 0.985, 0.98, 0.975, 0.97]))
    decimals = int(rng.integers(2, 4))
    step = 10.0**-decimals
    difference = int(rng.integers(20, 3000)) * step
    centre = difference / abs(factor - 1)
    half_width = 0.45 * step / abs(factor - 1)
    base = centre + rng.uniform(-half_width, half_width, rows.total)
    odd = odd_rows(rng, rows)
    # Far enough from the centre to change the difference by several steps.
    away = rng.uniform(0.15, 0.7, len(odd)) * rng.choice([-1, 1], len(odd))
    base[odd] = centre * (1 + away)
    base = np.round(base, decimals)
    return [plant(rng, "number", base, [c.scaling(factor, decimals)], unit.case, rows)]


# ---------------------------------------------------------------- time


def pick_offset(rng):
    """Mostly whole hours, sometimes other quarter-hour steps, sometimes whole days."""
    kind = rng.random()
    if kind < 0.6:
        seconds = int(rng.integers(1, 15)) * 3600
    elif kind < 0.85:
        seconds = int(rng.integers(1, 57)) * 900
    else:
        seconds = int(rng.integers(1, 4)) * v.DAY
    return seconds if rng.random() < 0.5 else -seconds


def pick_daylight(rng, summer_only):
    zones = c.ZONES if summer_only else [zone for zone in c.ZONES if zone not in c.NO_STANDARD_OFFSET]
    zone = str(rng.choice(zones))
    side = "old" if rng.random() < (0.25 if summer_only else 0.5) else "new"
    return c.daylight_shift(zone, summer_only, side)


def time_column(rng, unit, rows, is_csv):
    causes, finest = [], "min"
    for part in unit.parts:
        if part.rule == "day_month_swap":
            causes.append(c.day_month_swap())
        elif part.variant == "constant":
            causes.append(c.constant_shift(pick_offset(rng)))
        elif part.variant == "daylight_saving":
            # Where only some rows change, both seasons must be among them (see NOTES.txt).
            summer_only = unit.case in ("easy", "missing_values") and rng.random() < 0.3
            causes.append(pick_daylight(rng, summer_only))
        else:
            cut = str(rng.choice(["second", "minute", "hour", "day"]))
            finest = {"second": "ms", "minute": "s"}.get(cut, finest)
            causes.append(c.cut_time(cut, part.side))
    if len(causes) == 2 and not clearly_different(causes):
        return None

    options = {"min": ["min", "s", "s", "s", "us"], "s": ["s", "s", "s", "us"], "ms": ["ms", "us"]}[finest]
    base = v.times(rng, rows.total, str(rng.choice(options)))
    kind = "timestamp"
    whole_days = [cause.params.get("seconds", 1) % v.DAY == 0 for cause in causes]
    if unit.parts[0].variant == "date" or (all(whole_days) and rng.random() < 0.5):
        base, kind = base.astype("datetime64[D]"), "date"
    return [plant(rng, kind, base, causes, unit.case, rows, both_missing(rng, unit.case, rows))]


def clearly_different(causes):
    """Two shifts in one column must not share an offset."""
    offsets = []
    for cause in causes:
        if cause.rule == "time_shift":
            offsets += [value for key, value in cause.params.items() if key != "type"]
    return len(set(offsets)) == len(offsets)


def season_times(rng, n, zone, summer, start, years):
    """Timestamps that all lie in one season of a zone, at least a day from the clock change."""
    found = []
    while sum(map(len, found)) < n:
        days = rng.integers(0, 365 * years, 2 * n)
        times = start + days.astype("timedelta64[D]") + rng.integers(0, v.DAY, 2 * n).astype("timedelta64[s]")
        times = times.astype("datetime64[us]")
        offsets = [c.utc_offsets(zone, times + np.timedelta64(d, "D")) for d in (-1, 0, 1)]
        in_season = [offset == c.zone_offsets(zone)[int(summer)] for offset in offsets]
        found.append(times[np.logical_and.reduce(in_season)])
    return np.concatenate(found)[:n]


def lookalike_shift(rng, unit, rows, is_csv):
    """All rows in one season; if separable, 10 to 30 rows lie in the other one."""
    zone = str(rng.choice(c.ZONES))
    standard, summer_offset = c.zone_offsets(zone)
    summer = True if standard == 0 else bool(rng.random() < 0.5)
    if unit.parts[0].variant == "constant":
        # An offset that a real zone has in this season, so that daylight saving is believable.
        offset = (standard, summer_offset)[int(summer)]
        if rng.random() < 0.25 and summer:
            offset = 3600
        cause = c.constant_shift(offset if rng.random() < 0.5 else -offset)
    else:
        summer_only = standard == 0 or (summer and rng.random() < 0.4)
        side = "old" if rng.random() < (0.25 if summer_only else 0.5) else "new"
        cause = c.daylight_shift(zone, summer_only, side)

    # Only the case with one season may cover less than a full year.
    years = int(rng.integers(2 if unit.separable else 1, 5))
    start = np.datetime64(f"{rng.integers(2010, 2022)}-01-01")
    base = season_times(rng, rows.total, zone, summer, start, years)
    if unit.separable:
        odd = odd_rows(rng, rows)
        base[odd] = season_times(rng, len(odd), zone, not summer, start, years)
    return [plant(rng, "timestamp", base, [cause], unit.case, rows)]


def lookalike_cut_time(rng, unit, rows, is_csv):
    """The dropped part is the same in all rows, or in all but 10 to 30."""
    base = v.times(rng, rows.total)
    if rng.random() < 0.5:
        cut, part = "hour", int(rng.choice([15, 30, 45])) * 60
        others = rng.integers(1, 60, rows.total) * 60
    else:
        cut, part = "day", int(rng.integers(1, 57)) * 900
        others = rng.integers(1, 96, rows.total) * 900
    start = base.astype(f"datetime64[{c.TIME_UNITS[cut]}]").astype(base.dtype)
    seconds = np.full(rows.total, part)
    if unit.separable:
        odd = odd_rows(rng, rows)
        seconds[odd] = np.where(others[odd] == part, part + 60, others[odd])
    base = c.shift(start, seconds)
    return [plant(rng, "timestamp", base, [c.cut_time(cut, unit.parts[0].side)], unit.case, rows)]


def lookalike_day_month(rng, unit, rows, is_csv):
    """All rows that can be swapped have one day and month, so the swap moves them equally far."""
    n = rows.total
    base = v.times(rng, n)
    day_part = base - base.astype("datetime64[D]").astype(base.dtype)

    def swappable(times):
        days = times.astype("datetime64[D]")
        day = (days - days.astype("datetime64[M]")).astype(int)
        month = days.astype("datetime64[M]").astype(int) % 12
        return (day < 12) & (day != month)

    # Replace every swappable date by one that is not.
    dates = base.astype("datetime64[D]")
    late = dates.astype("datetime64[M]").astype("datetime64[D]") + rng.integers(12, 28, n)
    dates = np.where(swappable(base), late, dates)
    # Then put many rows on one busy day.
    year = int(rng.choice(np.unique(dates.astype("datetime64[Y]").astype(int)))) + 1970
    day, month = (int(x) for x in rng.choice(np.arange(1, 13), 2, replace=False))
    busy = rng.random(n) < rng.uniform(0.15, 0.6)
    dates[busy] = np.datetime64(f"{year}-{month:02d}-{day:02d}")
    if unit.separable:
        odd = odd_rows(rng, rows)
        others = rng.choice(np.arange(dates.min(), dates.max()), 4 * n)
        others = others[swappable(others)]
        moved = np.abs((c.day_month_swap().change(others) - others).astype(int))
        main = abs((np.datetime64(f"{year}-{day:02d}-{month:02d}") - np.datetime64(f"{year}-{month:02d}-{day:02d}")).astype(int))
        dates[odd] = rng.choice(others[np.abs(moved - main) > 3], len(odd))
    base = dates.astype(base.dtype) + day_part
    return [plant(rng, "timestamp", base, [c.day_month_swap()], unit.case, rows)]


# ---------------------------------------------------------------- text

MIXED_CASE = ["person", "last, first", "city", "address", "company", "product", "note"]
SEVERAL_WORDS = ["person", "address", "company", "product", "note"]
ANY_LENGTH = MIXED_CASE + ["email", "path"]
CUT_LENGTHS = [4, 5, 6, 8, 10, 12, 15, 16, 20, 24, 25, 30, 32, 40, 50]


def text_column(rng, unit, rows, is_csv):
    rules = [part.rule for part in unit.parts]
    if "unicode" in rules or "wrong_encoding" in rules:
        return accented_column(rng, unit, rows)

    variants = [part.variant for part in unit.parts]
    if "inner" in variants:
        styles = SEVERAL_WORDS
    elif "upper" in variants or "lower" in variants:
        styles = MIXED_CASE
    else:
        styles = ANY_LENGTH
    languages = ["en"]
    if rng.random() < 0.5:
        languages = rng.choice(list(v.LANGUAGES), int(rng.integers(1, 4)), replace=False).tolist()
    style = str(rng.choice(styles))
    base = v.text(rng, rows.total, style, languages)

    # With two causes every row of a cause has something to remove.
    share = 1.0 if len(variants) == 2 or rng.random() < 0.25 else rng.uniform(0.4, 1)
    causes = []
    for part in unit.parts:
        if part.variant == "text":
            causes.append(c.cut_text(pick_length(rng, base), part.side))
        elif part.variant == "edges":
            causes.append(c.edges(part.side, share))
        elif part.variant == "inner":
            causes.append(c.inner(part.side, share))
        else:
            causes.append(c.letter_case(part.variant, part.side))
    return [plant(rng, style, base, causes, unit.case, rows, both_missing(rng, unit.case, rows))]


def pick_length(rng, base):
    """A round length that cuts about a third or more of the values."""
    lengths = np.array([len(s) for s in base])
    low, high = np.quantile(lengths, [0.02, 0.65])
    options = [n for n in CUT_LENGTHS if low <= n < high]
    return int(rng.choice(options)) if options else max(3, int(high) - 1)


def accented_column(rng, unit, rows):
    kinds = [part.variant for part in unit.parts]
    known = v.SPLITTABLE if "accents_removed" in kinds else v.ACCENTED
    languages = rng.choice(known, int(rng.integers(1, 4)), replace=False).tolist()
    if rng.random() < 0.3:
        languages.append("en")
    style = str(rng.choice(["person", "last, first", "city", "address", "company", "note"]))
    encodings = [part.variant for part in unit.parts if part.rule == "wrong_encoding"]
    base = v.text(rng, rows.total, style, languages)
    for _ in range(5):  # replace the values that have no fixed reading in the wrong encoding
        bad = [i for i, s in enumerate(base) if not all(c.can_misread(s, name) for name in encodings)]
        if not bad:
            break
        base[bad] = v.text(rng, len(bad), style, languages)
    else:
        return None

    # Rows that had the target form from the start show which file was converted (see NOTES.txt).
    if len(unit.parts) == 2:
        already = 0.35
    elif unit.case in ("easy", "missing_values"):
        already = rng.uniform(0.15, 0.6)
    else:
        already = rng.uniform(0.65, 0.85)
    causes = []
    for part in unit.parts:
        if part.rule == "unicode":
            causes.append(c.unicode_form(part.variant, part.side, already))
        else:
            causes.append(c.wrong_encoding(part.variant, part.side))
    return [plant(rng, style, base, causes, unit.case, rows, both_missing(rng, unit.case, rows))]


def lookalike_text(rng, unit, rows, is_csv):
    """Codes of one length with spaces after them, so cutting and trimming agree."""
    n = rows.total
    part = unit.parts[0]
    length = int(rng.integers(4, 13))
    letters = np.array(list("ABCDEFGHJKLMNPRSTUVWXYZ"))
    digits = np.array(list("0123456789"))
    head = int(rng.integers(0, 4))

    def code(size):
        return "".join(rng.choice(letters, head)) + "".join(rng.choice(digits, size - head))

    pool = [code(length) for _ in range(int(rng.integers(60, 1500)))]
    codes = [pool[i] for i in rng.integers(0, len(pool), n)]
    if unit.separable:
        for row in odd_rows(rng, rows).tolist():
            longer = rng.random() < 0.6 or length - 1 <= head
            codes[row] = code(length + int(rng.integers(1, 4)) if longer else length - 1)
    if rng.random() < 0.5:
        width = length + int(rng.integers(4, 9))  # a fixed-width field
        padded = [s.ljust(width) for s in codes]
    else:
        padded = [s + " " * k for s, k in zip(codes, rng.integers(1, 6, n).tolist())]
    base = v.as_text(padded)
    cause = c.cut_text(length, part.side) if part.rule == "truncation" else c.edges(part.side, 0.0)
    return [plant(rng, "sku", base, [cause], unit.case, rows)]


# ---------------------------------------------------------------- codes


def draw_mapping(rng, k):
    """k codes and their new names: from a known code system, numbers, or made-up codes."""
    while True:
        source = rng.choice(["table", "numbers", "made up"], p=[0.55, 0.2, 0.25])
        if source == "table":
            tables = [table for table in v.CODE_TABLES.values() if len(table) >= k]
            if not tables:
                continue
            table = tables[int(rng.integers(len(tables)))]
            before, after = rng.choice(4, 2, replace=False)
            chosen = rng.choice(len(table), k, replace=False)
            mapping = {table[i][before]: table[i][after] for i in chosen}
        elif source == "numbers":
            top = int(rng.choice([30, 99, 999]))
            old, new = (rng.choice(np.arange(1, top + 1), k, replace=False).tolist() for _ in range(2))
            mapping = dict(zip(old, new))
        else:
            patterns = rng.choice(["A9", "AA", "A99", "9A", "AAA"], 2)
            old, new = ([made_up_code(rng, pattern) for _ in range(k)] for pattern in patterns)
            mapping = dict(zip(old, new))
        if len(mapping) == k and len(set(mapping.values())) == k and only_a_mapping(mapping):
            return mapping


def made_up_code(rng, pattern):
    letters, digits = "ABCDEFGHJKLMNPRSTUVWXYZ", "0123456789"
    return "".join(letters[int(rng.integers(23))] if p == "A" else digits[int(rng.integers(10))] for p in pattern)


def only_a_mapping(mapping):
    """No simpler reading (case, cut, fixed difference or factor) fits more than a few codes."""
    if any(old == new for old, new in mapping.items()):
        return False
    allowed = max(1, len(mapping) // 5)
    if isinstance(next(iter(mapping)), int):
        differences = Counter(new - old for old, new in mapping.items())
        factors = Counter(new / old for old, new in mapping.items())
        return max(differences.values()) <= allowed and max(factors.values()) <= allowed
    same_letters = sum(old.lower() == new.lower() for old, new in mapping.items())
    cuts = sum(old.startswith(new) or new.startswith(old) for old, new in mapping.items())
    return same_letters <= allowed and cuts <= allowed


def code_base(rng, mapping, n):
    codes = list(mapping)
    chosen = [codes[i] for i in v.spread_codes(rng, n, len(codes))]
    return np.array(chosen, dtype=np.int64) if isinstance(codes[0], int) else v.as_text(chosen)


def mapping_column(rng, unit, rows, is_csv):
    # A handful of affected rows cannot show 20 codes.
    most = 8 if unit.case in ("few_rows", "too_few") else 20
    mapping = draw_mapping(rng, int(rng.integers(3, most + 1)))
    base = code_base(rng, mapping, rows.total)
    column = plant(rng, "code", base, [c.value_mapping(mapping)], unit.case, rows, both_missing(rng, unit.case, rows))
    changed = column.old[: rows.common][column.affected[0][: rows.common]]
    if unit.case != "too_few" and len(set(changed.tolist())) < len(mapping):
        return None  # every code must be among the affected rows
    return [column]


def lookalike_mapping(rng, unit, rows, is_csv):
    """Most codes only change case; one or two rare ones get another name."""
    k = int(rng.integers(5, 15))
    words = rng.choice(v.CODE_WORDS, k + 2, replace=False).tolist()
    before, after = [(str.lower, str.upper), (str.upper, str.lower), (str.capitalize, str.upper),
                     (str.capitalize, str.lower)][int(rng.integers(4))]
    mapping = {before(word): after(word) for word in words[:k]}
    rare = [before(word) for word in words[: int(rng.integers(1, 3))]]
    for word, other in zip(rare, words[k:]):
        mapping[word] = after(other)
    usual = [code for code in mapping if code not in rare]
    base = v.as_text([usual[i] for i in v.spread_codes(rng, rows.total, len(usual))])
    odd = odd_rows(rng, rows)
    base[odd] = [rare[i % len(rare)] for i in range(len(odd))]
    return [plant(rng, "code", base, [c.value_mapping(mapping)], unit.case, rows)]


# ---------------------------------------------------------------- missing values and swapped columns


def null_column(rng, unit, rows, is_csv):
    part = unit.parts[-1]
    token = part.variant
    kind, base, other_causes = null_base(rng, unit, token, rows, is_csv)
    missing, chosen = null_rows(rng, unit.case, rows)
    causes = other_causes + [c.null_token(token, part.side, chosen)]
    return [plant(rng, kind, base, causes, unit.case, rows, missing)]


def null_base(rng, unit, token, rows, is_csv):
    n = rows.total
    number_token = token in ("0", "-999")
    if len(unit.parts) == 2:
        while True:
            mapping = draw_mapping(rng, int(rng.integers(3, 21)))
            if isinstance(next(iter(mapping)), int) == number_token:
                return "code", code_base(rng, mapping, n), [c.value_mapping(mapping)]
    if token == "1900-01-01":
        if rng.random() < 0.6:
            return "date", v.dates(rng, n), []
        return "timestamp", v.times(rng, n), []
    if not number_token and not (is_csv and rng.random() < 0.35):
        style = str(rng.choice(["person", "city", "address", "company", "note", "email", "sku", "product"]))
        return style, v.text(rng, n, style, rng.choice(list(v.LANGUAGES), 2, replace=False).tolist()), []
    if number_token or rng.random() < 0.6:
        decimals = int(rng.integers(0, 5))
        base = v.numbers(rng, n, decimals, v.random_size(rng, 5, decimals))
        kind = "number"
        if decimals == 0:
            base, kind = base.astype(np.int64), "count"
    else:
        base, kind = (v.dates(rng, n), "date") if rng.random() < 0.5 else (v.times(rng, n), "timestamp")
    # In a CSV file a text such as N/A can stand in a column of numbers or dates.
    return kind, base if number_token else v.as_text(csv_text(base)), []


def null_rows(rng, case, rows):
    """(missing rows, those of them that get the token)."""
    if case == "missing_values":
        stay = rng.uniform(0.11, 0.39)
        missing = exact_share(rng, stay + rng.uniform(0.05, 0.3), rows)
        order = rng.permutation(np.flatnonzero(missing[: rows.common]))
        chosen = missing.copy()
        chosen[order[: round(stay * rows.common)]] = False
        return missing, chosen
    low, high = {
        "easy": (0.03, 0.45), "partial": (0.15, 0.6), "few_rows": (0.032, 0.25), "too_few": (0.008, 0.1),
        "two_causes": (0.27, 0.5),
    }[case]
    missing = exact_share(rng, rng.uniform(low, high), rows)
    return missing, choose_rows(rng, missing, case, rows)


TEXT_PAIRS = [
    ("first name", "last name"), ("city", "city"), ("person", "company"), ("person", "person"),
    ("address", "address"), ("sku", "sku"), ("company", "company"), ("product", "note"),
]


def swapped_pair(rng, unit, rows, is_csv):
    kinds, first, second = pair_of_columns(rng, unit.parts[0].variant, rows.total)
    missing = both_missing(rng, unit.case, rows)  # the same rows in both columns
    different = ~missing & (first != second)
    if unit.case == "two_causes":
        chosen = different & (rng.random(rows.total) < rng.uniform(0.18, 0.42))
    else:
        chosen = choose_rows(rng, different, unit.case, rows)
    # The same gaps in both columns, so that every swapped value can be found in the other one.
    gaps = draw_gaps(rng, missing, rows)
    columns = []
    for kind, base, other in [(kinds[0], first, second), (kinds[1], second, first)]:
        causes = [c.swapped_with(other, chosen.copy())]
        if unit.case == "two_causes":
            causes.append(c.day_month_swap())
        columns.append(plant(rng, kind, base, causes, unit.case, rows, missing, gaps))
    columns[0].partner, columns[1].partner = columns[1], columns[0]
    return columns


def pair_of_columns(rng, variant, n):
    """Two columns of the same type that somebody could mix up."""
    if variant == "text":
        kinds = TEXT_PAIRS[int(rng.integers(len(TEXT_PAIRS)))]
        languages = rng.choice(list(v.LANGUAGES), 3, replace=False).tolist()
        return kinds, *(v.text(rng, n, kind, languages) for kind in kinds)
    if variant in ("timestamp", "date"):
        first = v.times(rng, n)
        if rng.random() < 0.6:  # start and end
            second = c.shift(first, rng.integers(60, int(rng.integers(2, 120)) * v.DAY, n))
        else:
            second = v.times(rng, n)
        if variant == "date":
            first, second = first.astype("datetime64[D]"), second.astype("datetime64[D]")
        return (variant, variant), first, second
    decimals = 0 if variant == "count" else [1, 2, 3, 6, None][int(rng.integers(5))]
    size = v.random_size(rng, 50, 6)
    first = v.numbers(rng, n, decimals, size)
    second = v.numbers(rng, n, decimals, size * 10 ** rng.uniform(-0.6, 0.6))
    if variant == "count":
        first, second = first.astype(np.int64), second.astype(np.int64)
    return (variant, variant), first, second


# ---------------------------------------------------------------- noise and unchanged columns


def noise_column(rng, unit, rows, is_csv):
    """Random changes that follow no rule, on 1 to 100% of the rows."""
    n = rows.total
    family, way = unit.parts[0].rule, unit.parts[0].variant
    kind, base, fresh = noise_base(rng, family, way, n)
    pick = rng.random()
    if pick < 0.1:
        share = 1.0
    elif pick < 0.55:
        share = 0.015 * (1 / 0.015) ** rng.random()
    else:
        share = rng.uniform(0.015, 1)
    chosen = np.flatnonzero(exact_share(rng, share, rows))
    new = base.copy()
    if way == "replace":
        new[chosen] = fresh[chosen]
    elif way == "shuffle":
        new[chosen] = base[rng.permutation(chosen)]
    elif way == "edit":
        new[chosen] = v.as_text([edit(rng, s) for s in base[chosen]])
    elif way == "add":
        new[chosen] = add_amounts(rng, base, chosen, family)
    else:
        new[chosen] = c.shift(base[chosen], random_seconds(rng, way, len(chosen)))
    if (new != base)[: rows.common].sum() < 0.0105 * rows.common:
        return None
    none = np.zeros(n, bool)
    return [Column(kind, base, new, none, none)]


def noise_base(rng, family, way, n):
    """(kind, base values, other values of the same sort for replacements)."""
    if family == "number":
        decimals = [None, 0, 1, 2, 2, 3, 4][int(rng.integers(7))]
        both = v.numbers(rng, 2 * n, decimals, v.random_size(rng, 20, decimals))
        kind = "number"
        if decimals == 0 and rng.random() < 0.7:
            both, kind = both.astype(np.int64), "count"
    elif family == "time":
        both, kind = v.times(rng, 2 * n, str(rng.choice(["s", "s", "us"]))), "timestamp"
        if way in ("replace", "shuffle") and rng.random() < 0.35:
            both, kind = both.astype("datetime64[D]"), "date"
    elif family == "text":
        kind = str(rng.choice(ANY_LENGTH + ["sku", "first name"]))
        both = v.text(rng, 2 * n, kind, rng.choice(list(v.LANGUAGES), int(rng.integers(1, 4)), replace=False).tolist())
    elif way == "add" or rng.random() < 0.5:
        low = int(rng.integers(0, 3))
        high = low + int(rng.choice([4, 5, 9, 12, 20, 60]))
        kind = "small"
        both = (low + v.spread_codes(rng, 2 * n, high - low + 1)).astype(np.int64)
    else:
        table = list(v.CODE_TABLES.values())[int(rng.integers(len(v.CODE_TABLES)))]
        system = int(rng.integers(4))
        codes = [row[system] for row in table]
        kind = "code"
        both = v.as_text([codes[i] for i in v.spread_codes(rng, 2 * n, len(codes))])
    return kind, both[:n], both[n:]


def add_amounts(rng, base, chosen, family):
    old = base[chosen]
    if family == "small":
        most = int(rng.integers(1, 4))
        return np.maximum(old + rng.integers(-most, most + 1, len(old)), 0)
    typical = float(np.median(np.abs(base))) or 1.0
    amounts = typical * rng.uniform(0.05, 0.8) * rng.normal(0, 1, len(old))
    if base.dtype.kind == "i":
        return old + np.round(amounts).astype(np.int64)
    decimals = max(len(repr(x).partition(".")[2].rstrip("0")) for x in base[:200].tolist())
    return old + amounts if decimals > 6 else np.round(old + amounts, decimals) + 0.0


def random_seconds(rng, way, n):
    if way == "hours":
        return rng.integers(-12, 13, n) * 3600
    if way == "minutes":
        most = int(rng.choice([59, 240, 720]))
        return rng.integers(-most, most + 1, n) * 60
    most = int(rng.choice([59, 900, 40_000]))
    return rng.integers(-most, most + 1, n)


def edit(rng, value):
    """One to three typing mistakes."""
    letters = "abcdefghijklmnopqrstuvwxyz0123456789"
    for _ in range(int(rng.integers(1, 4))):
        i = int(rng.integers(len(value)))
        letter = letters[int(rng.integers(len(letters)))]
        action = int(rng.integers(4))
        if action == 0:
            value = value[:i] + letter + value[i + 1:]
        elif action == 1:
            value = value[:i] + letter + value[i:]
        elif action == 2 and len(value) > 3:
            value = value[:i] + value[i + 1:]
        else:
            value = value[:i] + value[i + 1: i + 2] + value[i: i + 1] + value[i + 2:]
    return value


def unchanged_column(rng, rows):
    n = rows.total
    family = str(rng.choice(["number", "time", "text", "small"]))
    kind, base, _ = noise_base(rng, family, "replace", n)
    missing = np.zeros(n, bool)
    if rng.random() < 0.4:
        missing = exact_share(rng, rng.uniform(0.01, 0.4), rows)
    return Column(kind, base, base, missing, missing)
