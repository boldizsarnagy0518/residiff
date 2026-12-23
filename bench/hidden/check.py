"""Checks generated test data against bench/SPEC.md, from the files on disk alone.

    python check.py DIR

It shares no code with the generator: every rule is tested again here, in another way
where there is one. Prints each problem found and ends with PASS or FAIL.
"""

import csv
import json
import math
import os
import re
import struct
import sys
import unicodedata
from bisect import bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, available_timezones

import pyarrow.parquet as pq

GROUPS = {
    1: {"time_shift", "rounding", "scaling", "truncation", "whitespace_case"},
    2: {"day_month_swap", "float32_cast", "sign_flip", "unicode", "wrong_encoding",
        "null_equivalent", "value_mapping", "swapped_columns"},
}
CASES = {"easy": 150, "few_rows": 20, "partial": 20, "two_causes": 20, "missing_values": 20, "lookalike": 20}
CASES_WITHOUT_LOOKALIKE = {"easy": 150, "few_rows": 30, "partial": 30, "two_causes": 20, "missing_values": 20}
# Rule -> how many of its 20 lookalikes are separable.
SEPARABLE = {"time_shift": 10, "rounding": 10, "scaling": 20, "truncation": 10, "whitespace_case": 10,
             "day_month_swap": 10, "value_mapping": 20}
WITHOUT_20_VALUES = {"null_equivalent", "value_mapping"}


# ---------------------------------------------------------------- reading files


def read_table(folder, side):
    """({column: values}, {column: type} or None for CSV). CSV values stay text; empty is None."""
    path = folder / f"{side}.csv"
    if path.exists():
        with open(path, encoding="utf-8", newline="") as file:
            header, *rows = csv.reader(file)
        columns = {name: [cell if cell != "" else None for cell in cells] for name, cells in zip(header, zip(*rows))}
        types = None
    else:
        table = pq.read_table(folder / f"{side}.parquet")
        columns = {name: table[name].to_pylist() for name in table.column_names}
        types = {name: str(table.schema.field(name).type) for name in table.column_names}
    return columns, types


def as_number_text(value):
    text = value if isinstance(value, str) else repr(value)
    return format(Decimal(text), "f") if "e" in text else text


def as_decimal(value):
    return Decimal(as_number_text(value))


def as_float(value):
    return float(value)


def as_time(value):
    if isinstance(value, datetime) or not isinstance(value, str):
        return value if isinstance(value, datetime) else datetime(value.year, value.month, value.day)
    return datetime.fromisoformat(value)


def as_is(value):
    return value


ISO = re.compile(r"\d{4}-\d\d-\d\d( \d\d:\d\d:\d\d(\.\d{1,6})?)?")
NUMBER = re.compile(r"-?\d+(\.\d+)?")
EXPONENT = re.compile(r"-?\d+(\.\d+)?[eE][-+]?\d+")


def content_type(values):
    """time, number or text, judged from the values."""
    present = [value for value in values if value is not None]
    if all(isinstance(value, date) for value in present):
        return "time"
    if all(isinstance(value, (int, float)) for value in present):
        return "number"
    if all(ISO.fullmatch(value) for value in present):
        return "time"
    return "number" if all(NUMBER.fullmatch(value) for value in present) else "text"


# ---------------------------------------------------------------- zones


@lru_cache(maxsize=None)
def regular_zones():
    """Real zones with exactly two offsets and two clock changes in every year from 2010 to 2027.

    Each is (standard, summer, first offset, times of the clock changes in UTC).
    """
    months = [datetime(y, m, 15, tzinfo=timezone.utc) for y in range(2009, 2029) for m in range(1, 13)]
    zones = {}
    for name in sorted(available_timezones()):
        zone = ZoneInfo(name)
        offsets = tuple(int(m.astimezone(zone).utcoffset().total_seconds()) for m in months)
        jumps = [i for i in range(1, len(months)) if offsets[i] != offsets[i - 1]]
        per_year = Counter(months[i].year for i in jumps)
        if len(set(offsets)) != 2 or any(per_year[year] != 2 for year in range(2010, 2028)):
            continue
        changes = []
        for i in jumps:
            low, high = int(months[i - 1].timestamp()), int(months[i].timestamp())
            while high - low > 1:
                middle = (low + high) // 2
                moment = datetime.fromtimestamp(middle, zone)
                if moment.utcoffset().total_seconds() == offsets[i - 1]:
                    low = middle
                else:
                    high = middle
            changes.append(high)
        # Many names share one set of clock changes.
        zones[(min(offsets), max(offsets), offsets[0], tuple(changes))] = None
    return list(zones)


EPOCH = datetime(1970, 1, 1)


def seconds_since_epoch(moment):
    return (moment - EPOCH).total_seconds()


def is_summer(zone, utc_seconds):
    standard, summer, first, changes = zone
    starts_in_summer = first == summer
    return starts_in_summer == (bisect_right(changes, utc_seconds) % 2 == 0)


# ---------------------------------------------------------------- rules


class Reading:
    """One planted rule. holds(row, base, value): does the rule turn base into value?"""

    def __init__(self, side, parse, holds, count_missing=False):
        self.side, self.parse, self.holds, self.count_missing = side, parse, holds, count_missing


def make_reading(rule, params, column):
    side = params.get("applied_to", "new")
    if rule == "time_shift" and params["type"] == "constant":
        moved = timedelta(seconds=params["seconds"])
        return Reading("new", as_time, lambda i, base, value: value - base == moved)
    if rule == "time_shift":
        return daylight_reading(params, column)
    if rule == "rounding":
        return Reading(side, as_decimal, rounding_holds(params["decimals"]))
    if rule == "scaling":
        return scaling_reading(params["factor"], column)
    if rule == "truncation" and params["kind"] == "number":
        return Reading(side, as_number_text, lambda i, base, value: cut_digits(base, params["decimals"]) == Decimal(value))
    if rule == "truncation" and params["kind"] == "text":
        return Reading(side, as_is, lambda i, base, value: base[: params["length"]] == value)
    if rule == "truncation":
        return Reading(side, as_time, lambda i, base, value: start_of(base, params["unit"]) == value)
    if rule == "whitespace_case":
        change = {"edges": lambda s: s.strip(" "), "inner": lambda s: re.sub(" {2,}", " ", s),
                  "upper": str.upper, "lower": str.lower}[params["kind"]]
        return Reading(side, as_is, lambda i, base, value: change(base) == value)
    if rule == "day_month_swap":
        return Reading("new", as_time, lambda i, base, value: swap_day_month(base) == value)
    if rule == "float32_cast":
        return Reading(side, as_float, lambda i, base, value: struct.unpack("f", struct.pack("f", base))[0] == value)
    if rule == "sign_flip":
        return Reading("new", as_decimal, lambda i, base, value: base + value == 0)
    if rule == "unicode":
        return Reading(side, as_is, lambda i, base, value: unicode_change(base, params["kind"]) == value)
    if rule == "wrong_encoding":
        return Reading(side, as_is, lambda i, base, value: read_back(value, params["encoding"]) == base)
    if rule == "null_equivalent":
        token = params["token"]
        return Reading(side, as_is, lambda i, base, value: is_token(value, token) if base is None else base == value, True)
    if rule == "value_mapping":
        mapping = observed_mapping(column)
        return Reading("new", as_is, lambda i, base, value: mapping.get(base) == value)
    if rule == "swapped_columns":
        other = column["partner_old"]
        return Reading("new", as_is, lambda i, base, value: other[i] == value)
    raise ValueError(rule)


def rounding_holds(decimals):
    """Any way to round halves is fine."""
    unit = Decimal(1).scaleb(-decimals)
    return lambda i, base, value: value % unit == 0 and abs(value - base) <= unit / 2


def cut_digits(text, decimals):
    whole, _, digits = text.partition(".")
    return Decimal(f"{whole}.{digits[:decimals]}")


def decimals_of(text):
    return len(text.partition(".")[2].rstrip("0"))


def scaling_reading(factor, column):
    """The product in full, or rounded to the decimals of the old column (at least 2)."""
    decimals = max([2] + [decimals_of(as_number_text(x)) for x in column["old"] if x is not None])

    def full(i, base, value):
        return math.isclose(value, base * factor, rel_tol=1e-12)

    def rounded(i, base, value):
        near = abs(value - base * factor) <= 0.5 * 10.0**-decimals + 1e-11 * abs(value)
        return near and decimals_of(as_number_text(value)) <= decimals

    pairs = [(float(a), float(b)) for a, b in zip(column["old"], column["new"]) if a != b and None not in (a, b)]
    fits = [sum(way(0, a, b) for a, b in pairs) for way in (full, rounded)]
    column["stored"] = "either" if fits[0] == fits[1] else "full" if fits[0] > fits[1] else "rounded"
    return Reading("new", as_float, full if fits[0] >= fits[1] else rounded)


def start_of(moment, unit):
    zeros = {"microsecond": 0}
    for name in ("second", "minute", "hour"):
        if unit == name:
            break
        zeros[name] = 0
    return moment.replace(**zeros)


def swap_day_month(moment):
    return moment.replace(day=moment.month, month=moment.day) if moment.day <= 12 else moment


def unicode_change(text, kind):
    if kind != "accents_removed":
        return unicodedata.normalize(kind.upper(), text)
    letters = [c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)]
    return "".join(letters)


def read_back(text, encoding):
    """Undoes the wrong reading: write in the wrong encoding, read as UTF-8."""
    try:
        return text.encode(encoding).decode("utf-8")
    except UnicodeError:
        return None


def is_token(value, token):
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return token in ("0", "-999") and value == int(token)
    text = str(value)
    if token in ("0", "-999"):
        return NUMBER.fullmatch(text) is not None and float(text) == int(token)
    return text in (token, f"{token} 00:00:00")


def observed_mapping(column):
    seen = defaultdict(Counter)
    for a, b in zip(column["old"], column["new"]):
        if a is not None and b is not None and a != b:
            seen[a][b] += 1
    return {a: counts.most_common(1)[0][0] for a, counts in seen.items()}


def daylight_reading(params, column):
    """Looks for a real zone whose clock changes explain the rows best."""
    standard, summer = params["standard_seconds"], params["dst_seconds"]
    old = [None if x is None else as_time(x) for x in column["old"]]
    new = [None if x is None else as_time(x) for x in column["new"]]
    changed = [i for i in range(len(old)) if None not in (old[i], new[i]) and old[i] != new[i]]
    best = None
    for zone in regular_zones():
        low, high = zone[0], zone[1]
        # (matches the label?, side with UTC or standard time, its offset from UTC)
        ways = [
            ((low, high) == (standard, summer), "new", 0),
            ((-low, -high) == (standard, summer), "old", 0),
            ((0, high - low) == (standard, summer), "new", low),
            ((0, low - high) == (standard, summer), "old", low),
        ]
        for possible, side, offset in ways:
            if not possible:
                continue
            base = old if side == "new" else new
            expected = [
                None if moment is None
                else summer if is_summer(zone, seconds_since_epoch(moment) - offset) else standard
                for moment in base
            ]
            good = sum((new[i] - old[i]).total_seconds() == expected[i] for i in changed)
            if best is None or good > best[0]:
                best = (good, side, expected)
    if best is None:
        return Reading("new", as_time, lambda i, base, value: False)
    _, side, expected = best
    sign = 1 if side == "new" else -1
    return Reading(side, as_time, lambda i, base, value: sign * (value - base).total_seconds() == expected[i])


# ---------------------------------------------------------------- one column


def check_planted(label, column, say):
    """Tests one planted column and returns facts for the totals."""
    case, planted = label["case"], label["planted"]
    old, new = column["old"], column["new"]
    size = len(old)
    has_null_rule = any(p["rule"] == "null_equivalent" for p in planted)
    readings = [make_reading(p["rule"], p["params"], column) for p in planted]

    one_sided = [i for i in range(size) if (old[i] is None) != (new[i] is None)]
    both_missing = [i for i in range(size) if old[i] is None and new[i] is None]
    present = [i for i in range(size) if old[i] is not None and new[i] is not None]
    changed = [i for i in present if old[i] != new[i]]

    fits, would_change = [], []
    for reading in readings:
        base_raw, value_raw = (old, new) if reading.side == "new" else (new, old)
        base = [None if x is None else reading.parse(x) for x in base_raw]
        value = [None if x is None else reading.parse(x) for x in value_raw]
        if any(base[i] == value[i] for i in changed):
            say("equal values are written in different ways")
        rows = changed + one_sided if reading.count_missing else changed
        fits.append({i for i in rows if value[i] is not None and reading.holds(i, base[i], value[i])})
        still = [i for i in range(size) if old[i] == new[i] and (old[i] is not None or reading.count_missing)]
        would_change.append([i for i in still if not reading.holds(i, base[i], base[i])])
    fitting = set().union(*fits)

    if has_null_rule:
        tokens = [i for i in one_sided if i in fitting]
        others = [i for i in one_sided if i not in fitting]
        changed = changed + tokens
        if case != "missing_values":
            changed, others = changed + others, []
        one_sided = others
    wrong = [i for i in changed if i not in fitting]

    check_case(case, size, changed, wrong, would_change, both_missing, one_sided, has_null_rule, say)
    if case == "two_causes":
        check_two_causes(planted, fits, len(changed), say)
    if case != "too_few" and not WITHOUT_20_VALUES & {p["rule"] for p in planted}:
        for p, rows in zip(planted, fits):
            values = len({old[i] for i in rows})
            if values < 20:
                say(f"{p['rule']} has only {values} different old values")

    for p, rows in zip(planted, fits):
        if not rows:
            say(f"{p['rule']} with these params fits no row")
            continue
        params_in_spec(p, case, column, sorted(rows), say)
        if case != "too_few":
            judge_separability(label, p, column, present, sorted(rows), say)
    if len(planted) == 1 and case != "too_few":
        check_direction(planted[0], old, new, present, say)
    return {"stored": column.get("stored")}


def check_case(case, size, changed, wrong, would_change, both_missing, one_sided, has_null_rule, say):
    count = len(changed)
    if case == "easy":
        if len(wrong) > 0.03 * count:
            say(f"{len(wrong)} of {count} changes do not follow the rule")
    elif wrong:
        say(f"{len(wrong)} of {count} changes follow no planted rule")
    if case in ("easy", "lookalike") and would_change[0]:
        say(f"{len(would_change[0])} eligible rows are not affected")
    if case == "missing_values" and would_change[0] and not has_null_rule:
        say(f"{len(would_change[0])} eligible rows are not affected")
    if case == "few_rows" and not 25 <= count <= 60:
        say(f"{count} affected rows, not 25 to 60")
    if case == "too_few" and not 3 <= count <= 15:
        say(f"{count} affected rows, not 3 to 15")
    if case == "partial":
        share = count / (count + len(would_change[0]))
        if not 0.10 <= share <= 0.60:
            say(f"{share:.1%} of eligible rows affected, not 10 to 60%")
    if case == "missing_values":
        if not 0.10 <= len(both_missing) / size <= 0.40:
            say(f"{len(both_missing) / size:.1%} missing on both sides, not 10 to 40%")
        if not 0.01 <= len(one_sided) / size <= 0.03:
            say(f"{len(one_sided) / size:.1%} become or stop being missing, not 1 to 3%")
    elif one_sided:
        say(f"{len(one_sided)} rows are missing on one side only")
    if count == 0:
        say("nothing changed")


def check_two_causes(planted, fits, count, say):
    first, second = planted
    if first == second:
        say("both causes are the same")
    # Rows that fit both causes may belong to either.
    least, most = len(fits[0] - fits[1]), len(fits[0])
    if most < 0.25 * count or least > 0.75 * count:
        say(f"smaller cause is below 25%: {len(fits[0])} and {len(fits[1])} of {count}")
    if min(len(fits[0] - fits[1]), len(fits[1] - fits[0])) == 0:
        say("one cause explains everything")


def params_in_spec(planted, case, column, rows, say):
    rule, params = planted["rule"], planted["params"]
    good = True
    if rule == "time_shift" and params["type"] == "constant":
        seconds = abs(params["seconds"])
        good = (900 <= seconds <= 14 * 3600 and seconds % 900 == 0) or seconds in (86400, 172800, 259200)
    elif rule == "rounding":
        good = params["decimals"] in (-2, -1, 0, 1, 2, 3)
    elif rule == "scaling":
        good = params["factor"] > 0 and abs(params["factor"] - 1) > 0.001
        old, new = column["old"], column["new"]
        ratios = sorted(float(new[i]) / float(old[i]) for i in rows if float(old[i]))
        if abs(ratios[len(ratios) // 2] / params["factor"] - 1) > 0.001:
            say("the median ratio is not within 0.1% of the factor")
    elif rule == "truncation":
        good = {
            "text": lambda: params["length"] >= 1,
            "number": lambda: params["decimals"] in (0, 1, 2, 3),
            "time": lambda: params["unit"] in ("second", "minute", "hour", "day"),
        }[params["kind"]]()
    elif rule == "null_equivalent":
        good = params["token"] in ("N/A", "NULL", "-", "0", "-999", "1900-01-01")
    elif rule == "wrong_encoding":
        good = params["encoding"] in ("windows-1252", "windows-1250", "latin-1")
    elif rule == "value_mapping":
        mapping = observed_mapping({name: [column[name][i] for i in rows] for name in ("old", "new")})
        if len(set(mapping.values())) != len(mapping):
            say("the mapping is not one to one")
        if case != "too_few" and not 3 <= len(mapping) <= 20:
            say(f"the mapping has {len(mapping)} codes")
        codes = {a for a, b in zip(column["old"], column["new"]) if a is not None and b is not None}
        if case != "too_few" and codes - set(mapping) - set(mapping.values()):
            say("some codes are never renamed")
    if "applied_to" in params and params["applied_to"] not in ("old", "new"):
        good = False
    if not good:
        say(f"params outside the spec: {params}")


def judge_separability(label, planted, column, present, affected, say):
    """Counts the rows on which the second natural reading disagrees with the planted one."""
    rule, params, case = planted["rule"], planted["params"], label["case"]
    if rule not in SEPARABLE:
        return
    if case != "lookalike" and rule != "time_shift":
        return
    # The rest of the column says something only if every eligible row was changed.
    rows = present if case in ("easy", "missing_values", "lookalike") else affected
    if rule == "day_month_swap":
        rows = affected
    if case == "easy":
        rows = [i for i in present if i in set(affected) or column["old"][i] == column["new"][i]]
    old, new = [column["old"][i] for i in rows], [column["new"][i] for i in rows]
    base, value = (old, new) if params.get("applied_to", "new") == "new" else (new, old)
    count = disagreements(rule, params, base, value)
    separable = label["separable"] if case == "lookalike" else True
    if separable and count < 5:
        say(f"{rule} should be separable but only {count} rows tell the readings apart")
    if separable and case == "lookalike" and count > 60:
        say(f"{rule} is no lookalike: {count} rows disagree")
    if not separable and count:
        say(f"{rule} should not be separable but {count} rows tell the readings apart")


def disagreements(rule, params, base, value):
    pairs = list(zip(base, value))
    if rule == "time_shift" and params["type"] == "constant":
        # Daylight saving fits too if all rows lie in one season of some zone.
        moments = [seconds_since_epoch(as_time(x)) for x in base]
        summers = [sum(is_summer(zone, m) for m in moments) for zone in regular_zones()]
        return min(min(n, len(moments) - n) for n in summers)
    if rule in ("time_shift", "day_month_swap") or params.get("kind") == "time":
        return len(pairs) - most_common_count(as_time(b) - as_time(a) for a, b in pairs)
    if rule == "scaling":
        return len(pairs) - most_common_count(as_decimal(b) - as_decimal(a) for a, b in pairs)
    if rule == "rounding":
        return sum(cut_digits(as_number_text(a), params["decimals"]) != as_decimal(b) for a, b in pairs)
    if rule == "truncation" and params["kind"] == "number":
        holds = rounding_holds(params["decimals"])
        return sum(not holds(0, as_decimal(a), as_decimal(b)) for a, b in pairs)
    if rule == "truncation":
        return sum(a.strip(" ") != b for a, b in pairs)
    if rule == "whitespace_case":
        return min(sum(a[:n] != b for a, b in pairs) for n in range(1, max(map(len, base)) + 1))
    if rule == "value_mapping":
        return min(sum(a.upper() != b for a, b in pairs), sum(a.lower() != b for a, b in pairs))
    raise ValueError(rule)


def most_common_count(items):
    return Counter(items).most_common(1)[0][1]


OPPOSITE = {"upper": "lower", "lower": "upper", "nfc": "nfd", "nfd": "nfc"}


def check_direction(planted, old, new, present, say):
    """`upper` on one file must not look as good as `lower` on the other; the same for nfc and nfd."""
    kind = planted["params"].get("kind")
    if kind not in OPPOSITE:
        return
    side = planted["params"]["applied_to"]
    base, value = (old, new) if side == "new" else (new, old)

    def change(text, name):
        return unicode_change(text, name) if name.startswith("nf") else getattr(text, name)()

    as_labelled = sum(change(base[i], kind) != value[i] for i in present)
    opposite = sum(change(value[i], OPPOSITE[kind]) != base[i] for i in present)
    if opposite < as_labelled + 5:
        say(f"{OPPOSITE[kind]} on the other file fits as well as {kind} ({opposite} and {as_labelled} exceptions)")


def check_noise(label, column, say):
    old, new = column["old"], column["new"]
    if label["planted"]:
        say("noise has a planted rule")
    if None in old or None in new:
        say("noise column with missing values")
        return
    changed = [i for i in range(len(old)) if old[i] != new[i]]
    if not len(changed) >= 0.01 * len(old):
        say(f"only {len(changed)} rows changed in a noise column")
        return
    pairs = [(old[i], new[i]) for i in changed]
    if content_type(old) == "time":
        top = most_common_count(as_time(b) - as_time(a) for a, b in pairs)
        if top > max(0.25 * len(pairs), 5):
            say(f"noise follows a constant shift in {top} of {len(pairs)} rows")
    if isinstance(old[0], str) and content_type(old) == "text":
        top = max(sum(a.lower() == b.lower() for a, b in pairs), sum(a.strip() == b.strip() for a, b in pairs))
        if top > max(0.2 * len(pairs), 5):
            say(f"noise looks like whitespace or case in {top} of {len(pairs)} rows")


# ---------------------------------------------------------------- one table pair


def check_pair(folder, labels):
    """(problems, facts per label) for one pair of files."""
    problems, facts = [], []
    pair = folder.name

    def say_for(name):
        return lambda text: problems.append(f"{pair} {name}: {text}")

    say = say_for("table")
    names = sorted(path.name for path in folder.iterdir())
    if names not in (["new.csv", "old.csv"], ["new.parquet", "old.parquet"]):
        say(f"unexpected files {names}")
        return problems, facts
    is_csv = names[0].endswith("csv")
    (old, old_types), (new, new_types) = read_table(folder, "old"), read_table(folder, "new")
    if old_types != new_types:
        say("column types differ between the files")
    if list(old) != list(new):
        say("the files have different columns")
    if sorted(label["column"] for label in labels) != sorted(set(old) - {"id"}):
        say("labels and columns do not match one to one")
    if not 1 <= len(old) - 1 <= 20:
        say(f"{len(old) - 1} value columns")

    old_at, new_at = check_ids(old["id"], new["id"], say)
    common = sorted(old_at.keys() & new_at.keys())
    old_rows, new_rows = [old_at[key] for key in common], [new_at[key] for key in common]
    old_common = {name: [values[r] for r in old_rows] for name, values in old.items()}
    new_common = {name: [values[r] for r in new_rows] for name, values in new.items()}

    by_name = {label["column"]: label for label in labels}
    for label in labels:
        name = label["column"]
        say = say_for(f"{name} ({label['case']})")
        column = {"old": old_common[name], "new": new_common[name]}
        fact = {"csv": is_csv, "type": content_type(old[name] + new[name])}
        if (label["separable"] is None) == (label["case"] == "lookalike"):
            say(f"separable is {label['separable']}")
        if len(label["planted"]) != {"noise": 0, "unchanged": 0, "two_causes": 2}.get(label["case"], 1):
            say(f"{len(label['planted'])} planted rules")
        if label["case"] == "unchanged":
            if column["old"] != column["new"]:
                say("changed")
        elif label["case"] == "noise":
            check_noise(label, column, say)
        else:
            for planted in label["planted"]:
                if planted["rule"] == "swapped_columns":
                    check_partner(label, planted, by_name, say)
                    column["partner_old"] = old_common[planted["params"]["with"]]
            fact |= check_planted(label, column, say)
        for values in (old[name], new[name]):
            check_values(label, values, is_csv, say)
        facts.append((label, fact))
    return problems, facts


def check_ids(old_ids, new_ids, say):
    for ids in (old_ids, new_ids):
        if len(ids) != 2000 or len(set(ids)) != 2000 or not all(re.fullmatch(r"\d+", str(x)) for x in ids):
            say("id is not 2,000 unique integers")
    old_at = {int(x): row for row, x in enumerate(old_ids)}
    new_at = {int(x): row for row, x in enumerate(new_ids)}
    alone = len(old_at.keys() ^ new_at.keys())
    # 1 to 3%, seen from one table or from all rows together.
    if not (20 <= alone / 2 <= 60 and 0.01 <= alone / len(old_at.keys() | new_at.keys()) <= 0.03):
        say(f"{alone} rows exist on one side only")
    order_old = [int(x) for x in old_ids if int(x) in new_at]
    order_new = [int(x) for x in new_ids if int(x) in old_at]
    for ids in (order_old, order_new):
        rising = sum(a < b for a, b in zip(ids, ids[1:])) / len(ids)
        if not 0.4 < rising < 0.6:
            say("rows are not shuffled")
    if sum(a == b for a, b in zip(order_old, order_new)) > 20:
        say("both files have the same row order")
    return old_at, new_at


def check_partner(label, planted, by_name, say):
    partner = by_name.get(planted["params"]["with"])
    back = [p["params"]["with"] for p in partner["planted"] if p["rule"] == "swapped_columns"] if partner else []
    if back != [label["column"]] or partner["case"] != label["case"]:
        say("the other column of the swap has no matching label")


def check_values(label, values, is_csv, say):
    """Form of the values in one file: no empty text, plain numbers, a full year of time."""
    present = [value for value in values if value is not None]
    if "" in present:
        say("empty text")
    if is_csv:
        # Only in columns of numbers: a typing mistake can turn a short name into "2e5".
        short = sum(EXPONENT.fullmatch(value) is not None for value in present)
        full = sum(NUMBER.fullmatch(value) is not None for value in present)
        if short and short + full > len(present) / 2:
            say(f"{short} numbers are not written in full")
    if content_type(present) != "time":
        return
    moments = [as_time(value) for value in present if not str(value).startswith("1900-01-01")]
    one_season = label["separable"] is False and label["planted"][0]["rule"] == "time_shift"
    if (max(moments) - min(moments)).days < 365 and not one_season:
        say("covers less than a full year")


# ---------------------------------------------------------------- totals


def check_totals(facts, say):
    rules = {p["rule"] for label, _ in facts for p in label["planted"]}
    group = next((number for number, names in GROUPS.items() if names == rules), None)
    if group is None:
        say(f"the planted rules are no group of the spec: {sorted(rules)}")
        return
    cases = Counter(label["case"] for label, _ in facts)
    if cases["noise"] != 1000 or cases["too_few"] != 100:
        say(f"{cases['noise']} noise and {cases['too_few']} too_few columns")

    by_rule = defaultdict(list)
    for label, fact in facts:
        if label["case"] != "too_few":
            for planted in label["planted"]:
                by_rule[planted["rule"]].append((label, planted["params"], fact))
    for rule, items in by_rule.items():
        check_rule_totals(rule, items, say)
    too_few = Counter(p["rule"] for label, _ in facts if label["case"] == "too_few" for p in label["planted"])
    if set(too_few) != rules:
        say(f"too_few does not use every rule: {dict(too_few)}")

    noise_types = Counter(fact["type"] for label, fact in facts if label["case"] == "noise")
    # Codes may look like text or like numbers, so only their sum is certain.
    if noise_types["time"] != 250 or not 250 <= noise_types["number"] <= 500 or noise_types["text"] < 250:
        say(f"noise columns by type: {dict(noise_types)}")
    pairs = {label["pair"]: fact["csv"] for label, fact in facts}
    if not 0.45 <= sum(pairs.values()) / len(pairs) <= 0.55:
        say(f"{sum(pairs.values())} of {len(pairs)} pairs are CSV")


def check_rule_totals(rule, items, say):
    expected = CASES if rule in SEPARABLE else CASES_WITHOUT_LOOKALIKE
    cases = Counter(label["case"] for label, _, _ in items)
    if cases != Counter(expected):
        say(f"{rule}: instances per case are {dict(cases)}")
    separable = sum(label["separable"] is True for label, _, _ in items)
    if separable != SEPARABLE.get(rule, 0):
        say(f"{rule}: {separable} separable lookalikes")
    sides = Counter(params.get("applied_to") for _, params, _ in items)
    if None not in sides and not 0.18 <= sides["old"] / len(items) <= 0.32:
        say(f"{rule}: applied to {dict(sides)}")
    kinds = Counter(params.get("kind") or params.get("encoding") or params.get("token") or params.get("type")
                    for _, params, _ in items)
    if rule == "time_shift" and kinds != Counter(constant=125, daylight_saving=125):
        say(f"time_shift types: {dict(kinds)}")
    all_kinds = {"truncation": 3, "whitespace_case": 4, "unicode": 3, "wrong_encoding": 3, "null_equivalent": 6}
    if len(kinds) != all_kinds.get(rule, len(kinds)):
        say(f"{rule}: kinds are {dict(kinds)}")
    if not any(fact["csv"] for *_, fact in items) or all(fact["csv"] for *_, fact in items):
        say(f"{rule}: only one file format")
    if rule == "scaling":
        stored = Counter(fact["stored"] for *_, fact in items)
        # A product such as 1.25 * 100 is the same in full and rounded.
        if not stored["rounded"] <= 125 <= stored["rounded"] + stored["either"]:
            say(f"scaling: stored {dict(stored)}")


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    folder = Path(sys.argv[1])
    labels = json.loads((folder / "labels.json").read_text(encoding="utf-8"))
    by_pair = defaultdict(list)
    for label in labels:
        by_pair[label["pair"]].append(label)
    problems = []
    if {path.name for path in folder.iterdir() if path.is_dir()} != set(by_pair):
        problems.append("folders and labels do not match")

    facts = []
    with ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        for found, pair_facts in pool.map(check_pair, [folder / pair for pair in by_pair], by_pair.values(), chunksize=4):
            problems += found
            facts += pair_facts
    check_totals(facts, lambda text: problems.append(f"totals: {text}"))

    for problem in problems:
        print(problem.encode("ascii", "backslashreplace").decode())
    print(f"{len(by_pair)} pairs, {len(labels)} columns, {len(problems)} problems")
    print("FAIL" if problems else "PASS")
    sys.exit(bool(problems))


if __name__ == "__main__":
    main()
