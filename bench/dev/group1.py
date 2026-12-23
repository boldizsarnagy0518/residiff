"""Planted columns for time_shift, rounding, scaling, truncation and whitespace_case."""

import datetime as dt
import random
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from common import CASES, build_column, number, number_range, person, phrase, side, time_between

UTC = dt.timezone.utc
ZONES = [
    "Europe/Budapest", "Europe/London", "Europe/Helsinki", "America/New_York",
    "America/Los_Angeles", "America/Sao_Paulo", "Australia/Sydney", "Pacific/Auckland",
]
DST_ZONES = [z for z in ZONES if z != "America/Sao_Paulo"]
FACTORS = [10, 100, 1000, 0.1, 0.01, 0.001, 1.27, 0.27, 1.1, 1.05, 0.9, 0.85, 2.54, 0.3937, 1.609344, 0.45359237, 60, 1 / 60, 1.0837, 1.8]


def cut(value: float, decimals: int, mode) -> float:
    return float(Decimal(repr(value)).quantize(Decimal(1).scaleb(-decimals), rounding=mode))


# --- Each rule returns (planted label, function) ---

def time_shift(rng, zone=None):
    if zone is None and rng.random() < 0.5 or zone == "constant":
        if rng.random() < 0.2:
            seconds = rng.choice([-1, 1]) * rng.randint(1, 3) * 86_400
        else:
            seconds = rng.choice([-1, 1]) * rng.randint(1, 56) * 900
        planted = {"type": "constant", "seconds": seconds}
        return {"rule": "time_shift", "params": planted}, lambda t: t + dt.timedelta(seconds=seconds)

    zone = ZoneInfo(zone or rng.choice(DST_ZONES))
    offsets = [int(dt.datetime(2025, m, 15, tzinfo=zone).utcoffset().total_seconds()) for m in (1, 7)]
    standard, summer = sorted(offsets)
    direction = rng.choice(["to_local", "to_utc", "summer_hour"])
    if direction == "to_local":
        convert = lambda t: t.replace(tzinfo=UTC).astimezone(zone).replace(tzinfo=None)
    elif direction == "to_utc":
        convert = lambda t: t.replace(tzinfo=zone).astimezone(UTC).replace(tzinfo=None)
        standard, summer = -standard, -summer
    else:
        convert = lambda t: t + (t.replace(tzinfo=zone).dst() or dt.timedelta())
        standard, summer = 0, 3600
    planted = {"type": "daylight_saving", "standard_seconds": standard, "dst_seconds": summer}
    return {"rule": "time_shift", "params": planted}, convert


def rounding(rng, applied_to, decimals=None):
    decimals = rng.choice([0, 1, 2, 2, 3, -1, -2]) if decimals is None else decimals
    mode = rng.choice([ROUND_HALF_UP, ROUND_HALF_EVEN])
    planted = {"decimals": decimals, "applied_to": applied_to}
    return {"rule": "rounding", "params": planted}, lambda x: cut(x, decimals, mode)


def scaling(rng, applied_to, decimals=None, factor=None):
    factor = factor or rng.choice(FACTORS)
    shown = 1 / factor if applied_to == "old" else factor
    stored = None if rng.random() < 0.5 else max(decimals or 2, 2)
    planted = {"rule": "scaling", "params": {"factor": shown}}
    return planted, lambda x: x * factor if stored is None else round(x * factor, stored)


def truncation(rng, applied_to, kind, size=None):
    if kind == "text":
        length = size or rng.choice([8, 10, 12, 15, 20])
        params, apply = {"kind": "text", "length": length}, lambda s: s[:length]
    elif kind == "number":
        decimals = rng.choice([0, 1, 2]) if size is None else size
        params, apply = {"kind": "number", "decimals": decimals}, lambda x: cut(x, decimals, ROUND_DOWN)
    else:
        unit = size or rng.choice(["second", "minute", "hour", "day"])
        replace = {"microsecond": 0}
        for name in ("second", "minute", "hour", "day")[: ("second", "minute", "hour", "day").index(unit)]:
            replace[name] = 0
        params, apply = {"kind": "time", "unit": unit}, lambda t: t.replace(**replace)
    return {"rule": "truncation", "params": {**params, "applied_to": applied_to}}, apply


def whitespace_case(rng, applied_to, kind=None):
    kind = kind or rng.choice(["edges", "inner", "upper", "lower"])
    apply = {
        "edges": str.strip,
        "inner": lambda s: s[: len(s) - len(s.lstrip())] + " ".join(s.split()) + s[len(s.rstrip()):],
        "upper": str.upper,
        "lower": str.lower,
    }[kind]
    return {"rule": "whitespace_case", "params": {"kind": kind, "applied_to": applied_to}}, apply


# --- Columns to apply them to ---

def times(rng, rows, micros=False):
    # A wide range of years, because the rules for summer time changed: Egypt had none from 2015 to 2022.
    start = dt.datetime(2010, 1, 1) + dt.timedelta(days=rng.randrange(14 * 365))
    end = start + dt.timedelta(days=rng.randint(370, 900))
    values = [time_between(rng, start, end) for _ in range(rows)]
    return [t.replace(microsecond=rng.randrange(1, 10**6)) for t in values] if micros else values


def numbers(rng, rows, decimals, low_high=None):
    low, high = low_high or number_range(rng)
    return [number(rng, low, high, decimals) for _ in range(rows)]


def messy_texts(rng, rows):
    """Texts with mixed case, some spaces at the edges and some double spaces."""
    make = rng.choice([person, phrase])
    out = []
    for _ in range(rows):
        words = make(rng).split()
        words = [w.capitalize() if rng.random() < 0.5 else w for w in words]
        text = "".join(w + ("  " if rng.random() < 0.3 else " ") for w in words).strip()
        spot = rng.random()
        out.append(" " * (spot < 0.25) + text + " " * rng.randint(1, 3) * (spot > 0.6))
    return out


def long_texts(rng, rows):
    return [phrase(rng, 3, 8) for _ in range(rows)]


def single(rng, rows, rule, case):
    """One planted cause in one column."""
    applied_to = side(rng)
    old_side = applied_to == "old"
    if rule == "time_shift":
        return build_column(rng, case, times(rng, rows), [time_shift(rng)])
    if rule == "rounding":
        cause = rounding(rng, applied_to)
        decimals = cause[0]["params"]["decimals"]
        base = numbers(rng, rows, max(decimals, 0) + rng.randint(1, 4), (1, 20_000) if decimals < 0 else None)
    elif rule == "scaling":
        decimals = rng.choice([0, 1, 2, 3])
        cause = scaling(rng, applied_to, decimals)
        base = numbers(rng, rows, decimals)
        if cause[0]["params"]["factor"] < 0.05 or cause[0]["params"]["factor"] > 20:
            base = numbers(rng, rows, decimals, (1, 20_000))
    elif rule == "truncation":
        kind = rng.choice(["text", "number", "time"])
        cause = truncation(rng, applied_to, kind)
        if kind == "text":
            base = long_texts(rng, rows)
        elif kind == "number":
            base = numbers(rng, rows, cause[0]["params"]["decimals"] + rng.randint(1, 4))
        else:
            base = times(rng, rows, micros=cause[0]["params"]["unit"] == "second")
    else:
        cause, base = whitespace_case(rng, applied_to), messy_texts(rng, rows)
    return build_column(rng, case, base, [cause], old_side)


def two_causes(rng, rows, first, second):
    applied_to = side(rng)
    rules = {first, second}
    if rules <= {"rounding", "scaling", "truncation"}:
        base = numbers(rng, rows, 4)
        sizes = rng.sample([0, 1, 2], 2)
        factors = rng.sample(FACTORS, 2)
        make = {
            "rounding": lambda i: rounding(rng, applied_to, sizes[i]),
            "scaling": lambda i: scaling(rng, applied_to, 4, factors[i]),
            "truncation": lambda i: truncation(rng, applied_to, "number", sizes[i]),
        }
    elif "time_shift" in rules:
        applied_to = "new"  # a shift has no direction of its own, so keep the other cause simple
        base = times(rng, rows)
        make = {
            "time_shift": lambda i: time_shift(rng, "constant" if i else None),
            "truncation": lambda i: truncation(rng, applied_to, "time", rng.choice(["minute", "hour", "day"])),
        }
    else:
        base = messy_texts(rng, rows)
        kinds = rng.sample(["edges", "inner", "upper", "lower"], 2)
        make = {
            "whitespace_case": lambda i: whitespace_case(rng, applied_to, kinds[i]),
            "truncation": lambda i: truncation(rng, applied_to, "text", rng.choice([6, 8, 10])),
        }
    causes = [make[first](0), make[second](1)]
    return build_column(rng, "two_causes", base, causes, applied_to == "old")


def lookalike(rng, rows, rule, separable):
    applied_to = side(rng)
    odd = set(rng.sample(range(rows), rng.randint(10, 30))) if separable else set()
    if rule == "time_shift":
        summer = (dt.datetime(2025, 5, 1), dt.datetime(2025, 9, 1))
        winter = (dt.datetime(2025, 11, 20), dt.datetime(2026, 2, 20))
        constant = rng.random() < 0.5
        while True:
            # Chosen again in every round: some pairs never work, such as London in winter.
            zone = rng.choice(DST_ZONES)
            main, other = rng.choice([(summer, winter), (winter, summer)])
            planted, apply = time_shift(rng, "constant" if constant else zone)
            # The same season, but in one to four different years.
            years = rng.randint(1, 4)
            base = [
                time_between(rng, *(other if i in odd else main)) - dt.timedelta(days=364 * rng.randrange(years))
                for i in range(rows)
            ]
            changed = sum(apply(t) != t for t in base)
            # "+1 hour in summer" has nothing to change in winter, and whole days are no zone offset.
            if changed > rows / 2 and planted["params"].get("seconds", 0) % 86_400 or not constant and changed > rows / 2:
                break
        return build_column(rng, "lookalike", base, [(planted, apply)], False, separable)
    if rule in ("rounding", "truncation") and (rule == "rounding" or rng.random() < 0.4):
        decimals = rng.choice([0, 1, 2])
        unit = 10.0**-decimals
        base = []
        for i in range(rows):
            whole = number(rng, 1, 500, decimals)
            part = rng.uniform(0.55, 0.95) if i in odd else rng.uniform(0.05, 0.45)
            base.append(round(whole + part * unit, decimals + 3))
        make = rounding if rule == "rounding" else lambda r, a, d: truncation(r, a, "number", d)
        cause = make(rng, applied_to, decimals)
    elif rule == "truncation" and rng.random() < 0.5:
        # Every time ends in the same minutes, so cutting them off is the same as a fixed shift.
        minutes = rng.randint(5, 55)
        base = [t.replace(minute=rng.randint(1, 59) if i in odd else minutes, second=0) for i, t in enumerate(times(rng, rows))]
        cause = truncation(rng, applied_to, "time", "hour")
    elif rule in ("truncation", "whitespace_case"):
        length = rng.choice([5, 8, 12])
        base = []
        for i in range(rows):
            size = rng.randint(length + 1, length + 4) if i in odd else length
            text = "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(size))
            base.append(text + " " * rng.randint(1, 3))
        cause = whitespace_case(rng, applied_to, "edges") if rule == "whitespace_case" else truncation(rng, applied_to, "text", length)
    else:
        separable = True
        low = rng.choice([50, 200, 1000])
        base = [number(rng, low, low * 1.02, 1) for _ in range(rows)]
        cause = scaling(rng, applied_to, 1, rng.choice([1.05, 1.1, 0.9, 1.27]))
    return build_column(rng, "lookalike", base, [cause], applied_to == "old", separable)


PAIRS = [
    ("rounding", "scaling", 8), ("rounding", "truncation", 6), ("rounding", "rounding", 3),
    ("scaling", "scaling", 4), ("scaling", "truncation", 4), ("truncation", "whitespace_case", 6),
    ("truncation", "time_shift", 4), ("whitespace_case", "whitespace_case", 7), ("time_shift", "time_shift", 8),
]


def builders(rng: random.Random) -> list:
    jobs = []
    for rule in ("time_shift", "rounding", "scaling", "truncation", "whitespace_case"):
        for case in ("easy", "few_rows", "partial", "missing_values"):
            jobs += [lambda rows, r=rule, c=case: [single(rng, rows, r, c)]] * CASES[case]
        for separable in (True, False):
            jobs += [lambda rows, r=rule, s=separable: [lookalike(rng, rows, r, s)]] * 10
        jobs += [lambda rows, r=rule: [single(rng, rows, r, "too_few")]] * 20
    for first, second, count in PAIRS:
        jobs += [lambda rows, a=first, b=second: [two_causes(rng, rows, a, b)]] * count
    return jobs
