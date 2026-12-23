"""Creates the two example files used in the README. All data is made up.

What is planted: created_at moves by +1 hour in EU summer time, with 6 rows left out and 3
winter rows changed at random. shipped_at moves by +1 hour in every row that has a value; all its
dates are in July and August. note changes at random in 39 rows. 5 rows are added, 20 removed.
"""

import csv
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

EU_SUMMER = (datetime(2026, 3, 29, 1), datetime(2026, 10, 25, 1))
WORDS = ["leave at door", "gift", "call first", "fragile", "second floor", "no contact"]


def main(folder: Path) -> None:
    rng = random.Random(7)
    folder.mkdir(parents=True, exist_ok=True)
    old, new = [], []
    winter, summer = [], []
    for order_id in range(1, 12_001):
        created = datetime(2026, 1, 1) + timedelta(seconds=rng.randrange(364 * 86_400))
        shipped = ""
        if order_id % 30 == 0:
            shipped = datetime(2026, 7, 1) + timedelta(seconds=rng.randrange(60 * 86_400))
        old.append([order_id, created, shipped, f"{rng.uniform(5, 900):.2f}", rng.choice(WORDS)])
        is_summer = EU_SUMMER[0] <= created < EU_SUMMER[1]
        (summer if is_summer else winter).append(order_id)

    skipped = set(rng.sample(summer, 6))
    odd = set(rng.sample(winter, 3))
    noted = set(rng.sample(range(1, 12_001), 39))
    removed = set(rng.sample(range(1, 12_001), 20))
    for order_id, created, shipped, amount, note in old:
        if order_id in removed:
            continue
        if EU_SUMMER[0] <= created < EU_SUMMER[1] and order_id not in skipped:
            created += timedelta(hours=1)
        if order_id in odd:
            created += timedelta(days=rng.randint(2, 9), minutes=rng.randint(1, 50))
        if shipped:
            shipped += timedelta(hours=1)
        if order_id in noted:
            note = f"{rng.choice(WORDS)} {rng.randint(10, 99)}"
        new.append([order_id, created, shipped, amount, note])
    for order_id in range(12_001, 12_006):
        new.append([order_id, datetime(2026, 12, 30, 9), "", "10.00", "gift"])
    rng.shuffle(new)

    for name, rows in [("orders_old.csv", old), ("orders_new.csv", new)]:
        with open(folder / name, "w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(["order_id", "created_at", "shipped_at", "amount", "note"])
            writer.writerows(rows)


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "."))
