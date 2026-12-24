"""Planted columns for version 0.2.0: replaced values, copied columns and decimal commas."""

import datetime as dt
import random
import unicodedata

from common import label, number, phrase, random_like
from group2 import CODES

CITIES = "Győr Pécs Szeged Budapest Debrecen Miskolc Sopron Eger Baja Vác Makó Tata Ajka Paks Orosháza Mohács".split()


def value_pool(rng: random.Random, kind: str, count: int) -> list:
    """`count` different values of one kind."""
    if kind == "int":
        return rng.sample(range(1, 100 * count), count)
    if kind == "date":
        return [dt.date(2020, 1, 1) + dt.timedelta(days=d) for d in rng.sample(range(2_000), count)]
    if kind == "number":
        return [x / 100 for x in rng.sample(range(100, 100_000), count)]
    if count <= 15:
        return rng.sample(rng.choice([CITIES, CODES["words"], CODES["letters"]]), count)
    return list({phrase(rng, 2, 4) + f" {i}" for i in range(count)})


def value_replaced(rng, rows, case):
    kind = "text" if case == "lookalike" else rng.choice(["text", "text", "int", "date"])
    pool = value_pool(rng, kind, rng.choice([4, 8, 15, 15, 300]))
    a, others = pool[0], pool[1:]
    if case == "lookalike":
        a = rng.choice(["Győr ", "Pécs", "Orosháza"])
        others = [v for v in others if v != a.strip()]
        plain = "".join(c for c in unicodedata.normalize("NFD", a) if not unicodedata.combining(c))
        b = a.strip() if a != a.strip() else rng.choice([a.upper(), plain])
    elif rng.random() < 0.5:
        b = rng.choice(others)
    else:
        b = {"text": "new value", "int": 987_654, "date": dt.date(2030, 5, 5)}[kind]
    count = rng.randint(25, 40) if case == "few_rows" else rng.randint(60, 1_500)
    old = [a] * count + [rng.choice(others) for _ in range(rows - count)]
    new = [b] * count + old[count:]
    rest = range(count, rows)
    if case == "other_changes":
        for i in rng.sample(rest, rng.randint(10, int(0.4 * len(rest)))):
            new[i] = rng.choice(others)
    if case == "missing_values":
        for i in rng.sample(range(rows), int(rng.uniform(0.1, 0.4) * rows)):
            old[i] = new[i] = None
        for i in rng.sample(rest, int(rng.uniform(0.01, 0.03) * len(rest))):
            old[i], new[i] = (None, rng.choice(others)) if old[i] is None else (old[i], None)
    if case == "near_miss":
        for i in rng.sample(range(count), rng.randint(1, 10)):
            new[i] = rng.choice([a, rng.choice([v for v in others if v != b])])
    planted = {"rule": "value_replaced", "params": {"old": str(a), "new": str(b)}}
    return [(label(case, [] if case == "near_miss" else [planted]), old, new)]


def copied_column(rng, rows, case, separable):
    kind = rng.choice(["text", "int", "number", "date"])
    pool = value_pool(rng, kind, rng.choice([80, 400, 1_500]))
    source = [rng.choice(pool) for _ in range(rows)]
    was_missing = rng.random() < 0.5
    old = [None if was_missing else rng.choice(pool) for _ in range(rows)]
    count = rng.randint(25, 60) if case == "few_rows" else rng.randint(60, 1_500)
    if case == "partial":
        count = int(rows * rng.uniform(0.1, 0.6))
    if was_missing and case != "partial":
        # Usually, only some cells are missing, and exactly these are filled.
        old = [None if i < count else rng.choice(pool) for i in range(rows)]
    new = source[:count] + old[count:]
    if case == "other_changes":
        for i in rng.sample(range(count), int(count * rng.uniform(0.05, 0.15))):
            new[i] = random_like(rng, source[i])
    planted = {"rule": "copied_column", "params": {"from": 1}}
    block = [(label(case, [planted], separable), old, new), (label("unchanged", []), source, source)]
    if case == "lookalike":
        second = list(source)
        for i in range(rows):
            if i >= count or (separable and rng.random() < 0.2):
                second[i] = rng.choice(pool)
        block.append((label("unchanged", []), second, second))
    return block


def chance_copy(rng, rows):
    """Two columns with few values, one of which may be very common."""
    pool = value_pool(rng, rng.choice(["text", "int"]), rng.randint(2, 8))
    top = rng.choice([1, 1, 5 * len(pool), 10 * len(pool)])
    weights = [top] + [1] * (len(pool) - 1)
    source, old, new = (rng.choices(pool, weights, k=rows) for _ in range(3))
    share = rng.choice([0.1, 0.5, 1])
    new = [n if rng.random() < share else o for o, n in zip(old, new)]
    return [(label("chance_copy", []), old, new), (label("unchanged", []), source, source)]


def hard_noise(rng, rows, kind):
    """Codes changed at random, in the forms that look most like a replaced value."""
    pool = value_pool(rng, rng.choice(["text", "int"]), 2 if kind == "two codes" else rng.randint(2, 12))
    top = 0
    if kind == "one common value" or rng.random() < 0.5:
        share = rng.uniform(0.5, 0.95)
        top = share * (len(pool) - 1) / (1 - share)
    weights = [max(top, 1)] + [1] * (len(pool) - 1)
    old = rng.choices(pool, weights, k=rows)
    if kind == "every row changes":
        return [(label("noise", []), old, [rng.choice([v for v in pool if v != o]) for o in old])]
    share = rng.choice([0.05, 0.3, 0.7, 1, 1])
    chosen = [i for i in range(rows) if rng.random() < share]
    new = list(old)
    drawn = [old[i] for i in chosen]
    rng.shuffle(drawn)
    if rng.random() < 0.5:
        drawn = rng.choices(pool, weights, k=len(chosen))
    for i, value in zip(chosen, drawn):
        new[i] = value
    return [(label("noise", []), old, new)]


def with_comma(rng, x: float, decimals: int) -> str:
    return f"{x:.{decimals}f}".replace(".", ",")


def comma_column(rng, rows, case):
    if case == "comma_clear":
        choice = rng.choice([1, 2, 3, 4, None])
        low = rng.choice([0, 0, -500])
        old = []
        for _ in range(rows):
            high = 0.99 if rng.random() < 0.3 else rng.choice([500, 5_000])
            decimals = choice or rng.randint(1, 4)
            old.append((number(rng, max(low, -high), high, decimals), decimals))
        flip = rng.random() < 0.25
        both = flip or rng.random() < 0.33
        filler = rng.choice([None, "N/A", "7"])
        texts = [[], []]
        for x, decimals in old:
            if filler != "7" and rng.random() < 0.1:
                cells = [filler, filler]
            elif filler == "7" and rng.random() < 0.1:
                cells = ["7", "-7" if flip else "7"]
            else:
                second = -x if flip else x
                cells = [with_comma(rng, x, decimals)]
                cells.append(with_comma(rng, second, decimals) if both else f"{second:.{decimals}f}")
            for side, cell in zip(texts, cells):
                side.append(cell)
        answers = {"old": "yes", "new": "yes" if both else "no"}
        if not both and rng.random() < 0.5:
            texts.reverse()
            answers = {"old": "no", "new": "yes"}
        planted = [{"rule": "sign_flip", "params": {}}] if flip else []
        entry = label(case, planted)
    else:
        if case == "comma_unclear":
            texts = [[f"{rng.randint(1, 999)},{rng.randint(0, 999):03}" for _ in range(rows)]] * 2
            answers = {"old": "unclear", "new": "unclear"}
        else:
            make = rng.choice([
                lambda: ",".join(str(rng.randint(1, 30)) for _ in range(rng.randint(1, 5))),
                lambda: f"{rng.randint(1, 30)},{rng.randint(0, 9)} kg",
                lambda: f"{rng.randint(1, 30)}{rng.choice('.,')}{rng.randint(10, 99)}",
                lambda: f"{rng.randint(1, 28):02},{rng.randint(1, 12):02},2026",
            ])
            texts = [[make() for _ in range(rows)]] * 2
            answers = {"old": "no", "new": "no"}
        entry = label(case, [])
    return [(entry | {"decimal_comma": answers}, *texts)]


def builders(rng: random.Random) -> list:
    """Each entry builds one block of columns for a table with the given number of matched rows."""
    result = []
    replaced = {"easy": 130, "few_rows": 30, "other_changes": 50, "missing_values": 20, "lookalike": 20, "near_miss": 100}
    for case, count in replaced.items():
        result += [lambda rows, case=case: value_replaced(rng, rows, case)] * count
    copied = {"easy": 130, "few_rows": 30, "partial": 30, "other_changes": 40, "lookalike": 20}
    for case, count in copied.items():
        for i in range(count):
            separable = i % 2 == 0 if case == "lookalike" else None
            result.append(lambda rows, case=case, s=separable: copied_column(rng, rows, case, s))
    result += [lambda rows: chance_copy(rng, rows)] * 100
    for kind in ("two codes", "one common value", "every row changes"):
        result += [lambda rows, kind=kind: hard_noise(rng, rows, kind)] * 200
    return result


def comma_builders(rng: random.Random) -> list:
    """Kept apart, because these columns belong into CSV files."""
    counts = {"comma_clear": 200, "comma_unclear": 75, "comma_no": 75}
    return [lambda rows, case=case: comma_column(rng, rows, case) for case, n in counts.items() for _ in range(n)]
