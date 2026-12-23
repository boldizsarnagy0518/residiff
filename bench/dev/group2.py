"""Planted columns for the second group of rules."""

import datetime as dt
import random
import struct
import unicodedata

from common import CASES, build_column, label, number, number_range, phrase, side, time_between

ACCENTED = "Árvíztűrő tükörfúrógép Kőszeg Pécs Győr Zoë Łódź São Müller Dvořák garçon crème naïve Málaga Ångström Čapek".split()
PLAIN = "city street house number order customer invoice Budapest Berlin Madrid old new".split()
CODES = {
    "words": "open closed pending shipped returned cancelled new used broken lost found paid due late early draft final sent held void".split(),
    "letters": [f"{a}{b}" for a in "ABCDE" for b in "XYZW"],
}
TOKENS = ["N/A", "NULL", "-", "0", "-999", "1900-01-01"]
WITHOUT_LOOKALIKE = ("float32_cast", "sign_flip", "unicode", "wrong_encoding", "null_equivalent", "swapped_columns")


# --- Each rule returns (planted label, function) ---

def day_month_swap():
    def swap(t):
        return t.replace(day=t.month, month=t.day) if t.day <= 12 else t
    return {"rule": "day_month_swap", "params": {}}, swap


def float32_cast(applied_to):
    return (
        {"rule": "float32_cast", "params": {"applied_to": applied_to}},
        lambda x: struct.unpack("f", struct.pack("f", x))[0],
    )


def sign_flip():
    return {"rule": "sign_flip", "params": {}}, lambda x: -x


def unicode_form(rng, applied_to, kind=None):
    kind = kind or rng.choice(["nfc", "nfd", "accents_removed"])

    def apply(text):
        if kind in ("nfc", "nfd"):
            return unicodedata.normalize(kind.upper(), text)
        letters = unicodedata.normalize("NFD", text)
        return "".join(c for c in letters if not unicodedata.combining(c))

    return {"rule": "unicode", "params": {"kind": kind, "applied_to": applied_to}}, apply


def wrong_encoding(rng, applied_to, encoding=None):
    encoding = encoding or rng.choice(["windows-1252", "windows-1250", "latin-1"])

    def apply(text):
        return text.encode("utf-8").decode(encoding, errors="replace")

    return {"rule": "wrong_encoding", "params": {"encoding": encoding, "applied_to": applied_to}}, apply


def value_mapping(rng, codes):
    if isinstance(codes[0], int):
        new = rng.sample(range(1, 200), len(codes))
    elif rng.random() < 0.5:
        new = [f"{rng.choice('KLMNP')}{i:02}" for i in rng.sample(range(100), len(codes))]
    else:
        new = list(codes)  # the same codes in another order
        rng.shuffle(new)
        if sum(a != b for a, b in zip(codes, new)) < 3:
            new = new[1:] + new[:1]
    table = dict(zip(codes, new))
    return {"rule": "value_mapping", "params": {}}, lambda c: table.get(c, c)


# --- Columns to apply them to ---

def accented_texts(rng, rows):
    return [
        " ".join(rng.choice(ACCENTED if rng.random() < 0.5 else PLAIN) for _ in range(rng.randint(1, 4)))
        for _ in range(rows)
    ]


def numbers(rng, rows):
    low, high = number_range(rng)
    decimals = rng.choice([1, 2, 2, 3, 5])
    return [number(rng, low, high, decimals) for _ in range(rows)]


def times(rng, rows, dates_only):
    start = dt.datetime(2023, 1, 1) + dt.timedelta(days=rng.randrange(300))
    values = [time_between(rng, start, start + dt.timedelta(days=rng.randint(370, 900))) for _ in range(rows)]
    return [t.date() for t in values] if dates_only else values


def code_column(rng, rows):
    count = rng.randint(3, 20)
    codes = rng.choice([list(range(1, count + 1)), CODES["words"][:count], CODES["letters"][:count]])
    # Real codes are not equally common.
    weights = [1 / (i + 1) ** rng.choice([0, 0.5, 1]) for i in range(count)]
    return codes, rng.choices(codes, weights, k=rows)


def null_column(rng, rows, applied_to, case):
    """Missing values replaced by a token. `build_column` never changes missing cells, so this is separate."""
    token = rng.choice(TOKENS)
    if token == "1900-01-01":
        dates_only = rng.random() < 0.5
        base = times(rng, rows, dates_only)
        value = dt.date(1900, 1, 1) if dates_only else dt.datetime(1900, 1, 1)
    elif token in ("0", "-999"):
        base = numbers(rng, rows)
        if rng.random() < 0.5:
            base = [int(x) + 1 for x in base]
        value = int(token)
        value = value if isinstance(base[0], int) else float(value)
    else:
        base = [phrase(rng, 1, 3) for _ in range(rows)]
        value = token
    missing = set(rng.sample(range(rows), int(rows * rng.uniform(0.05, 0.4))))
    before = [None if i in missing else v for i, v in enumerate(base)]
    after = list(before)
    affected = sorted(missing)
    if case in ("few_rows", "too_few"):
        affected = rng.sample(affected, rng.randint(25, 60) if case == "few_rows" else rng.randint(3, 15))
    elif case == "partial":
        affected = rng.sample(affected, max(25, int(len(affected) * rng.uniform(0.1, 0.6))))
    for i in affected:
        after[i] = value
    if case == "easy":
        for i in rng.sample(affected, int(len(affected) * rng.uniform(0, 0.03))):
            after[i] = base[i]
    if case == "missing_values":
        for i in rng.sample(range(rows), int(rows * rng.uniform(0.01, 0.03))):
            if i not in missing:
                after[i] = None
    if applied_to == "old":
        before, after = after, before
    planted = {"rule": "null_equivalent", "params": {"token": token, "applied_to": applied_to}}
    return (label(case, [planted]), before, after)


def swapped(rng, rows, case):
    make = rng.choice([
        lambda: numbers(rng, rows),
        lambda: accented_texts(rng, rows),
        lambda: times(rng, rows, False),
    ])
    first, second = make(), make()
    if isinstance(first[0], float):
        first, second = [round(x, 2) for x in first], [round(x, 2) for x in second]
    if case == "missing_values":
        for column in (first, second):
            for i in rng.sample(range(rows), int(rows * rng.uniform(0.1, 0.4))):
                column[i] = None
    affected = [i for i in range(rows) if first[i] != second[i]]
    if case in ("few_rows", "too_few"):
        affected = rng.sample(affected, rng.randint(25, 60) if case == "few_rows" else rng.randint(3, 15))
    elif case == "partial":
        affected = rng.sample(affected, int(len(affected) * rng.uniform(0.1, 0.6)))
    new_first, new_second = list(first), list(second)
    for i in affected:
        new_first[i], new_second[i] = second[i], first[i]
    if case == "easy":
        for i in rng.sample(affected, int(len(affected) * rng.uniform(0, 0.03))):
            new_first[i] = rng.choice(first)
    if case == "missing_values":
        for i in rng.sample(range(rows), int(rows * rng.uniform(0.01, 0.03))):
            new_first[i] = rng.choice(first) if new_first[i] is None else None
    planted = lambda offset: [{"rule": "swapped_columns", "params": {"with": offset}}]
    return [(label(case, planted(1)), first, new_first), (label(case, planted(-1)), second, new_second)]


def single(rng, rows, rule, case):
    applied_to = side(rng)
    old_side = applied_to == "old"
    if rule == "swapped_columns":
        return swapped(rng, rows, case)
    if rule == "null_equivalent":
        return [null_column(rng, rows, applied_to, case)]
    if rule == "day_month_swap":
        base, cause, old_side = times(rng, rows, rng.random() < 0.5), day_month_swap(), False
    elif rule == "float32_cast":
        base, cause = numbers(rng, rows), float32_cast(applied_to)
    elif rule == "sign_flip":
        base, cause, old_side = numbers(rng, rows), sign_flip(), False
        if rng.random() < 0.3:
            base = [int(x) for x in base]
    elif rule == "unicode":
        cause = unicode_form(rng, applied_to)
        base = accented_texts(rng, rows)
        if cause[0]["params"]["kind"] == "nfc":
            base = [unicodedata.normalize("NFD", t) for t in base]
    elif rule == "wrong_encoding":
        base, cause = accented_texts(rng, rows), wrong_encoding(rng, applied_to)
    else:
        codes, base = code_column(rng, rows)
        cause, old_side = value_mapping(rng, codes), False
    return [build_column(rng, case, base, [cause], old_side)]


def two_causes(rng, rows, first, second):
    applied_to = side(rng)
    rules = {first, second}
    if rules <= {"sign_flip", "float32_cast"}:
        applied_to, base = "new", numbers(rng, rows)
        make = {"sign_flip": lambda i: sign_flip(), "float32_cast": lambda i: float32_cast(applied_to)}
    elif rules <= {"unicode", "wrong_encoding"}:
        base = accented_texts(rng, rows)
        kinds = rng.sample(["nfd", "accents_removed"], 2)
        encodings = rng.sample(["windows-1252", "windows-1250"], 2)
        make = {
            "unicode": lambda i: unicode_form(rng, applied_to, kinds[i]),
            "wrong_encoding": lambda i: wrong_encoding(rng, applied_to, encodings[i]),
        }
    else:
        return with_nulls(rng, rows, first)
    return [build_column(rng, "two_causes", base, [make[first](0), make[second](1)], applied_to == "old")]


def with_nulls(rng, rows, rule):
    """One rule on some rows, and missing values replaced by a token on others."""
    [(planted, before, after)] = single(rng, rows, rule, "easy")
    token = {"day_month_swap": "1900-01-01", "sign_flip": "-999", "float32_cast": "-999"}.get(rule, "N/A")
    if rule == "value_mapping" and isinstance(before[0], int):
        token = "-999"
    changed = sum(b != a for b, a in zip(before, after))
    # Rows are taken from the whole column, so some of them had been changed by the first rule.
    share = rng.uniform(0.27, 0.45)
    chosen = rng.sample(range(rows), int(rows * share * changed / (rows * (1 - share) + share * changed)))
    like = before[0]
    if token == "1900-01-01":
        value = dt.datetime(1900, 1, 1) if isinstance(like, dt.datetime) else dt.date(1900, 1, 1)
    elif token == "-999":
        value = -999 if isinstance(like, int) else -999.0
    else:
        value = token
    for i in chosen:
        before[i], after[i] = None, value
    nulls = {"rule": "null_equivalent", "params": {"token": token, "applied_to": "new"}}
    return [(label("two_causes", planted["planted"] + [nulls]), before, after)]


def lookalike(rng, rows, rule, separable):
    if rule == "value_mapping":
        # The new codes are the old ones in lower case, except for a few codes with another name.
        count = rng.randint(6, 15)
        codes = [w.upper() for w in rng.sample(CODES["words"], count)]
        renamed = set(rng.sample(codes, rng.randint(1, 2)))
        table = {c: f"x{i}" if c in renamed else c.lower() for i, c in enumerate(codes)}
        base = rng.choices(codes, k=rows)
        cause = {"rule": "value_mapping", "params": {}}, lambda c: table[c]
        return [build_column(rng, "lookalike", base, [cause], False, True)]
    day, month = rng.sample(range(1, 13), 2)
    odd = set(rng.sample(range(rows), rng.randint(10, 30))) if separable else set()
    base = []
    for i, t in enumerate(times(rng, rows, False)):
        base.append(t.replace(day=rng.randint(1, 12)) if i in odd else t.replace(year=2025, day=day, month=month))
    return [build_column(rng, "lookalike", base, [day_month_swap()], False, separable)]


RULES = (
    "day_month_swap", "float32_cast", "sign_flip", "unicode", "wrong_encoding",
    "null_equivalent", "value_mapping", "swapped_columns",
)
PAIRS = [
    ("sign_flip", "float32_cast", 14), ("unicode", "wrong_encoding", 16), ("unicode", "unicode", 2),
    ("wrong_encoding", "wrong_encoding", 2), ("day_month_swap", "null_equivalent", 10),
    ("value_mapping", "null_equivalent", 10),
]


def builders(rng: random.Random) -> list:
    jobs = []
    for rule in RULES:
        # One pair of swapped columns holds two instances.
        per_block = 2 if rule == "swapped_columns" else 1
        extra = 10 if rule in WITHOUT_LOOKALIKE else 0
        for case in ("easy", "few_rows", "partial", "missing_values"):
            count = CASES[case] + (extra if case in ("few_rows", "partial") else 0)
            jobs += [lambda rows, r=rule, c=case: single(rng, rows, r, c)] * (count // per_block)
        if not extra:
            for separable in (True, False):
                jobs += [lambda rows, r=rule, s=separable: lookalike(rng, rows, r, s)] * 10
        jobs += [lambda rows, r=rule: single(rng, rows, r, "too_few")] * (12 // per_block)
    for first, second, count in PAIRS:
        jobs += [lambda rows, a=first, b=second: two_causes(rng, rows, a, b)] * count
    return jobs
