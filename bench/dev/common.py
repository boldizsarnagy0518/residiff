"""Shared parts of the development generators: values, cases, noise and file writing."""

import csv
import datetime as dt
import math
import random
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

ROWS_PER_TABLE = 2_000
CASES = {"easy": 150, "few_rows": 20, "partial": 20, "two_causes": 20, "missing_values": 20, "lookalike": 20}

FIRST = "Anna Béla Csilla Dávid Éva Ferenc Gábor Hanna István Judit Kristóf Lívia Márton Nóra Örs Petra Réka Sándor Tünde Zoltán John Mary Søren Zoë".split()
LAST = "Nagy Kovács Tóth Szabó Horváth Varga Kiss Molnár Németh Farkas Smith Müller García Dvořák Łukasz O'Brien Lefèvre".split()
WORDS = "red blue steel wooden small large paper cable lamp chair table screw bottle cover spare original light heavy front rear left right pack single double kitchen garden office".split()


# --- Random values ---

def number(rng: random.Random, low: float, high: float, decimals: int) -> float:
    return round(rng.uniform(low, high), decimals)


def number_range(rng: random.Random) -> tuple[float, float]:
    high = rng.choice([10, 100, 500, 1_000, 20_000])
    return rng.choice([(0.1, high), (high / 10, high), (-high, high)])


def time_between(rng: random.Random, start: dt.datetime, end: dt.datetime) -> dt.datetime:
    return start + dt.timedelta(seconds=rng.randrange(int((end - start).total_seconds())))


def person(rng: random.Random) -> str:
    return f"{rng.choice(FIRST)} {rng.choice(LAST)}"


def phrase(rng: random.Random, low: int = 2, high: int = 6) -> str:
    return " ".join(rng.choice(WORDS) for _ in range(rng.randint(low, high)))


def random_like(rng: random.Random, value):
    """A random value of the same type, for changes that follow no rule."""
    if isinstance(value, dt.datetime):
        return value + dt.timedelta(seconds=rng.randint(-10**7, 10**7))
    if isinstance(value, dt.date):
        return value + dt.timedelta(days=rng.randint(-200, 200))
    if isinstance(value, int):
        return value + rng.choice([-1, 1]) * rng.randint(1, 50)
    if isinstance(value, float):
        return round(value * rng.uniform(0.2, 3) + rng.uniform(1, 5), 3)
    return phrase(rng, 1, 5) + str(rng.randint(0, 99))


# --- From a rule to a column ---

def label(case: str, planted: list[dict], separable=None) -> dict:
    return {"case": case, "separable": separable, "planted": planted}


def build_column(rng, case, base, causes, applied_to_old=False, separable=None):
    """Applies one or two causes to `base`.

    `causes` is a list of (planted label, function). The function returns the value after the rule.
    """
    before = list(base)
    after = list(base)
    rows = [i for i in range(len(before)) if before[i] is not None]
    if case == "missing_values":
        share = rng.uniform(0.1, 0.4)
        for i in rng.sample(range(len(before)), int(share * len(before))):
            before[i] = after[i] = None
        rows = [i for i in rows if before[i] is not None]

    second_share = rng.uniform(0.25, 0.5) if len(causes) == 2 else 0
    by_cause = [[] for _ in causes]
    for i in rows:
        cause = 1 if rng.random() < second_share else 0
        if causes[cause][1](before[i]) != before[i]:
            by_cause[cause].append(i)
    if len(causes) == 2:
        # Some rules can change only part of the rows. Trim the larger group so that the smaller one is
        # 25 to 50% of all changes.
        small, large = sorted(by_cause, key=len)
        limit = int(len(small) / rng.uniform(0.27, 0.49))
        rng.shuffle(large)
        del large[max(limit - len(small), len(small)):]
    eligible = [(i, cause) for cause, group in enumerate(by_cause) for i in group]

    if case in ("few_rows", "too_few", "partial"):
        count = {
            "few_rows": rng.randint(25, 60),
            "too_few": rng.randint(3, 15),
            "partial": int(len(eligible) * rng.uniform(0.1, 0.6)),
        }[case]
        eligible = rng.sample(eligible, min(count, len(eligible)))
    for i, cause in eligible:
        after[i] = causes[cause][1](before[i])
    if case == "easy":
        for i, _ in rng.sample(eligible, int(len(eligible) * rng.uniform(0, 0.03))):
            after[i] = random_like(rng, before[i])
    if case == "missing_values":
        for i in rng.sample(range(len(before)), int(rng.uniform(0.01, 0.03) * len(before))):
            if before[i] is None:
                after[i] = rng.choice([v for v in base if v is not None])
            else:
                after[i] = None
    if applied_to_old:
        before, after = after, before
    return (label(case, [planted for planted, _ in causes], separable), before, after)


def side(rng: random.Random) -> str:
    return "old" if rng.random() < 0.25 else "new"


# --- Noise ---

def noise_column(rng: random.Random, rows: int, kind: str):
    share = rng.choice([rng.uniform(0.01, 0.1), rng.uniform(0.1, 1), 1.0])
    if kind == "number":
        low, high = number_range(rng)
        decimals = rng.choice([0, 1, 2, 2, 3, 6])
        old = [number(rng, low, high, decimals) for _ in range(rows)]
        spread = (high - low) * rng.choice([0.001, 0.01, 0.1])
        change = rng.choice([
            lambda x: round(x + rng.gauss(0, spread), decimals),
            lambda x: round(x * math.exp(rng.gauss(0, 0.1)), decimals),
            lambda x: number(rng, low, high, decimals),
            "shuffle",
        ])
    elif kind == "time":
        start = dt.datetime(2024, 1, 1) + dt.timedelta(days=rng.randrange(500))
        end = start + dt.timedelta(days=rng.choice([20, 200, 500]))
        old = [time_between(rng, start, end) for _ in range(rows)]
        hours = [h for h in range(-12, 13) if h]
        change = rng.choice([
            lambda x: x + dt.timedelta(seconds=rng.randint(-600, 600)),
            lambda x: x + dt.timedelta(minutes=rng.randint(-300, 300)),
            lambda x: x + dt.timedelta(hours=rng.choice(hours)),
            lambda x: time_between(rng, start, end),
            "shuffle",
        ])
    elif kind == "text":
        make = rng.choice([lambda: person(rng), lambda: phrase(rng), lambda: phrase(rng, 1, 1)])
        old = [make() for _ in range(rows)]
        change = rng.choice([lambda x: edit(rng, x), lambda x: make(), "shuffle"])
    else:
        codes = rng.choice([
            list(range(1, rng.choice([3, 5, 10, 50]))),
            rng.sample(WORDS, rng.randint(2, 12)),
            [w.upper()[:3] for w in rng.sample(WORDS, rng.randint(2, 12))],
        ])
        old = [rng.choice(codes) for _ in range(rows)]
        if isinstance(codes[0], int) and rng.random() < 0.6:
            size = rng.choice([1, 2, 3, 10])
            change = lambda x: x + rng.choice([d for d in range(-size, size + 1) if d])
        else:
            change = rng.choice([lambda x: rng.choice(codes), "shuffle"])

    new = list(old)
    if change == "shuffle":
        chosen = [i for i in range(rows) if rng.random() < share]
        moved = [old[i] for i in chosen]
        rng.shuffle(moved)
        for i, value in zip(chosen, moved):
            new[i] = value
    else:
        for i in range(rows):
            if rng.random() < share:
                new[i] = change(old[i])
    return (label("noise", []), old, new)


def edit(rng: random.Random, text: str) -> str:
    """Changes, removes or adds one character."""
    i = rng.randrange(len(text))
    letter = rng.choice("abcdefghijklmnopqrstuvwxyz")
    return rng.choice([text[:i] + letter + text[i + 1:], text[:i] + text[i + 1:], text[:i] + letter + text[i:]])


# --- Files ---

def write_pair(rng, folder: Path, file_type: str, matched: int, columns) -> None:
    """Adds rows that exist on one side only, shuffles both sides and writes the files."""
    folder.mkdir(parents=True, exist_ok=True)
    extra = ROWS_PER_TABLE - matched
    ids = rng.sample(range(1, 10 * ROWS_PER_TABLE), matched + 2 * extra)
    sides = [("old", ids[: matched + extra], 0), ("new", ids[:matched] + ids[matched + extra:], 1)]
    for name, side_ids, position in sides:
        order = list(range(ROWS_PER_TABLE))
        rng.shuffle(order)
        table = {"id": [side_ids[i] for i in order]}
        for c, column in enumerate(columns):
            values = column[position]
            present = [v for v in values if v is not None] or [None]
            values = values + [rng.choice(present) for _ in range(extra)]
            table[f"c{c:02}"] = [values[i] for i in order]
        if file_type == "csv":
            with open(folder / f"{name}.csv", "w", newline="", encoding="utf-8") as file:
                writer = csv.writer(file)
                writer.writerow(table)
                writer.writerows(zip(*[[csv_text(v) for v in values] for values in table.values()]))
        else:
            arrays = {key: pa.array(values, type=arrow_type(values)) for key, values in table.items()}
            pq.write_table(pa.table(arrays), folder / f"{name}.parquet")


def csv_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        text = repr(value)
        return format(value, "f") if "e" in text else text
    return str(value)


def arrow_type(values):
    kinds = {type(v) for v in values if v is not None}
    if kinds == {int, float}:
        return pa.float64()
    if dt.datetime in kinds:
        return pa.timestamp("us")
    return None
