"""The planted errors from bench/SPEC.md, each as a `Cause`.

A cause turns base values into changed values. `side` names the file that receives the
changed values; the other file keeps the base values.
"""

import unicodedata
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
from typing import Callable
from zoneinfo import ZoneInfo

import numpy as np

from values import as_text


def unprepared(rng, base, rows):
    return base


@dataclass
class Cause:
    rule: str
    params: dict
    side: str
    change: Callable
    # Puts in what the rule will remove (extra spaces, decomposed letters) on `rows`.
    prepare: Callable = unprepared
    # Fixed rows to change. None means: every row that the change really alters.
    rows: np.ndarray | None = None


def _each(function):
    """Turns a function on one text value into a function on a column."""
    return lambda base: as_text([function(value) for value in base])


# ---------------------------------------------------------------- time

# Zones whose summer time rules have been regular since 2010.
ZONES = [
    "Europe/Budapest", "Europe/Berlin", "Europe/Paris", "Europe/Madrid", "Europe/Warsaw", "Europe/London",
    "Europe/Lisbon", "Europe/Helsinki", "Europe/Athens", "America/New_York", "America/Toronto", "America/Chicago",
    "America/Denver", "America/Los_Angeles", "America/Halifax", "America/St_Johns", "Australia/Sydney",
    "Australia/Adelaide", "Pacific/Auckland",
]
NO_STANDARD_OFFSET = {"Europe/London", "Europe/Lisbon"}


def utc_offsets(zone, times):
    """Offset from UTC in seconds, for times given in UTC."""
    zone = ZoneInfo(zone)
    moments = times.astype("datetime64[s]").tolist()
    return np.array([int(zone.fromutc(m.replace(tzinfo=zone)).utcoffset().total_seconds()) for m in moments])


def zone_offsets(zone):
    """(standard, summer) offset of a zone in seconds."""
    probe = np.array(["2019-01-15", "2019-07-15"], dtype="datetime64[us]")
    january, july = utc_offsets(zone, probe).tolist()
    return min(january, july), max(january, july)


def shift(base, seconds):
    """Adds seconds (one number or one per row) to timestamps or whole-day dates."""
    if base.dtype == np.dtype("datetime64[D]"):
        return base + np.asarray(seconds) // 86_400
    return base + np.asarray(seconds).astype("timedelta64[s]")


def constant_shift(seconds):
    params = {"type": "constant", "seconds": seconds}
    return Cause("time_shift", params, "new", lambda base: shift(base, seconds))


def daylight_shift(zone, summer_only, side):
    """Base values are UTC and the change makes them local time.

    With summer_only the base is local standard time, so only summer rows change.
    """
    standard, summer = zone_offsets(zone)
    base_offset = standard if summer_only else 0

    def change(base):
        utc = shift(base, -base_offset)
        return shift(utc, utc_offsets(zone, utc))

    sign = 1 if side == "new" else -1
    params = {
        "type": "daylight_saving",
        "standard_seconds": sign * (standard - base_offset),
        "dst_seconds": sign * (summer - base_offset),
    }
    return Cause("time_shift", params, side, change)


TIME_UNITS = {"second": "s", "minute": "m", "hour": "h", "day": "D"}


def cut_time(unit, side):
    def change(base):
        return base.astype(f"datetime64[{TIME_UNITS[unit]}]").astype(base.dtype)

    return Cause("truncation", {"kind": "time", "unit": unit, "applied_to": side}, side, change)


def day_month_swap():
    def change(base):
        days = base.astype("datetime64[D]")
        months = days.astype("datetime64[M]")
        years = days.astype("datetime64[Y]")
        day = (days - months).astype(int)  # both count from 0
        month = (months - years).astype(int)
        swapped = (years.astype("datetime64[M]") + day).astype("datetime64[D]") + month
        return np.where(day < 12, base + (swapped - days), base)

    return Cause("day_month_swap", {}, "new", change)


# ---------------------------------------------------------------- numbers


def _to_decimals(base, decimals, mode):
    """Works on the written form of each number, so 2.675 is exactly 2.675."""
    unit = Decimal(1).scaleb(-decimals)
    changed = [Decimal(repr(value)).quantize(unit, rounding=mode) for value in base.tolist()]
    return np.array(changed, dtype=float).astype(base.dtype) + 0  # + 0 turns -0.0 into 0.0


def rounding(decimals, side, half_up):
    mode = ROUND_HALF_UP if half_up else ROUND_HALF_EVEN
    params = {"decimals": decimals, "applied_to": side}
    return Cause("rounding", params, side, lambda base: _to_decimals(base, decimals, mode))


def cut_number(decimals, side):
    params = {"kind": "number", "decimals": decimals, "applied_to": side}
    return Cause("truncation", params, side, lambda base: _to_decimals(base, decimals, ROUND_DOWN))


def scaling(factor, decimals=None):
    """decimals=None stores the product in full."""

    def change(base):
        product = base * factor
        return product if decimals is None else np.round(product, decimals) + 0.0

    return Cause("scaling", {"factor": factor}, "new", change)


def float32_cast(side):
    def change(base):
        return base.astype(np.float32).astype(np.float64)

    return Cause("float32_cast", {"applied_to": side}, side, change)


def sign_flip():
    return Cause("sign_flip", {}, "new", lambda base: -base + 0)


# ---------------------------------------------------------------- text


def cut_text(length, side):
    params = {"kind": "text", "length": length, "applied_to": side}
    return Cause("truncation", params, side, _each(lambda s: s[:length]))


def edges(side, share):
    """Removes spaces at the edges, which `prepare` puts on a share of the rows."""

    def prepare(rng, base, rows):
        where = rng.choice(["both", "left", "right"], p=[0.5, 0.2, 0.3])
        most = int(rng.integers(1, 6))
        left = rng.integers(0 if where == "both" else 1, most + 1, len(base)) * (where != "right")
        right = rng.integers(1, most + 1, len(base)) * (where != "left")
        padded = as_text([" " * a + s + " " * b for s, a, b in zip(base, left.tolist(), right.tolist())])
        return np.where(rows & (rng.random(len(base)) < share), padded, base)

    params = {"kind": "edges", "applied_to": side}
    return Cause("whitespace_case", params, side, _each(lambda s: s.strip(" ")), prepare)


def inner(side, share):
    """Reduces runs of inner spaces to one; `prepare` widens spaces on a share of the rows."""

    def widen(value, position, extra, everywhere):
        words = value.split(" ")
        if len(words) < 2:
            return value
        gap = " " * (1 + extra)
        if everywhere:
            return gap.join(words)
        cut = 1 + position % (len(words) - 1)
        return " ".join(words[:cut]) + gap + " ".join(words[cut:])

    def prepare(rng, base, rows):
        n = len(base)
        everywhere = bool(rng.random() < 0.3)
        extra = rng.integers(1, rng.integers(2, 6), n).tolist()
        position = rng.integers(0, 1000, n).tolist()
        wide = as_text([widen(s, p, e, everywhere) for s, p, e in zip(base, position, extra)])
        return np.where(rows & (rng.random(n) < share), wide, base)

    def squeeze(value):
        while "  " in value:
            value = value.replace("  ", " ")
        return value

    return Cause("whitespace_case", {"kind": "inner", "applied_to": side}, side, _each(squeeze), prepare)


def letter_case(kind, side):
    change = str.upper if kind == "upper" else str.lower
    return Cause("whitespace_case", {"kind": kind, "applied_to": side}, side, _each(change))


def remove_accents(value):
    parts = unicodedata.normalize("NFD", value)
    return unicodedata.normalize("NFC", "".join(c for c in parts if unicodedata.category(c) != "Mn"))


def unicode_form(kind, side, already=0.0):
    """For nfc and nfd, a share `already` of the rows has the target form from the start."""
    if kind == "accents_removed":
        return Cause("unicode", {"kind": kind, "applied_to": side}, side, _each(remove_accents))
    target = kind.upper()
    other = "NFD" if target == "NFC" else "NFC"

    def prepare(rng, base, rows):
        done = rng.random(len(base)) < already
        forms = [target if is_done else other for is_done in done]
        prepared = as_text([unicodedata.normalize(form, s) for form, s in zip(forms, base)])
        return np.where(rows, prepared, base)

    change = _each(lambda s: unicodedata.normalize(target, s))
    return Cause("unicode", {"kind": kind, "applied_to": side}, side, change, prepare)


ENCODINGS = {"windows-1252": "cp1252", "windows-1250": "cp1250", "latin-1": "latin-1"}


def misread(value, encoding):
    return value.encode("utf-8").decode(ENCODINGS[encoding])


def can_misread(value, encoding):
    """False if a byte has no meaning in the encoding, where tools differ."""
    try:
        misread(value, encoding)
        return True
    except UnicodeDecodeError:
        return False


def wrong_encoding(encoding, side):
    params = {"encoding": encoding, "applied_to": side}
    change = _each(lambda s: misread(s, encoding) if can_misread(s, encoding) else s)
    return Cause("wrong_encoding", params, side, change)


# ---------------------------------------------------------------- codes, missing values, columns


def value_mapping(mapping):
    """mapping: dict from every old code to its new code."""

    def change(base):
        changed = [mapping[value] for value in base.tolist()]
        return as_text(changed) if base.dtype == object else np.array(changed, dtype=base.dtype)

    return Cause("value_mapping", {}, "new", change)


def null_token(token, side, rows):
    def change(base):
        if base.dtype == object:
            return as_text([token] * len(base))
        if base.dtype.kind == "M":
            return np.full(len(base), np.datetime64(token), dtype=base.dtype)
        return np.full(len(base), int(token), dtype=base.dtype)

    return Cause("null_equivalent", {"token": token, "applied_to": side}, side, change, rows=rows)


def swapped_with(other_base, rows):
    """The name of the other column is filled in when the table is put together."""
    return Cause("swapped_columns", {"with": None}, "new", lambda base: other_base, rows=rows)
