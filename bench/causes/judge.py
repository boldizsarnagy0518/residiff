"""Writes the material of the judge: true cause and both statements, in random order.

    python bench/causes/judge.py 01 02 03

The judge gets judge/cases.txt. Which statement came from which reader is in order.txt, outside
of that folder, and is only opened after the judge has finished.
"""

import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent
CASES = HERE.parent / "data" / "causes"
REPLACED = {"07": "R1"}  # old and new were equal in case 7

RULES = """YOUR TASK

The code of a data pipeline was changed by one commit. Two people who did not know the commit
saw some information about the difference between the old and the new output table. Each wrote
down what probably changed in the code. Compare each statement with the true cause.

Give each statement exactly one of these marks:

{marks}

RULES
  - Judge what the statement says, not how it is written or how long it is.
  - Judge each statement on its own against the true cause, not against the other statement.
    Both can get the same mark.
  - Read only this file. Open, list, search or run nothing else.
"""


def section(text, start, end):
    return text[text.index(start) : text.index(end)].strip("\n")


protocol = (HERE / "PROTOCOL.txt").read_text(encoding="utf-8")
marks = section(protocol, "yes          The statement", '"Helps" means')
cases = (HERE / "CASES.txt").read_text(encoding="utf-8")

out, order = [RULES.format(marks=marks)], []
pick = random.Random(sum(map(int, sys.argv[1:])) * 1000 + 2026)
for case in sys.argv[1:]:
    number = REPLACED.get(case, str(int(case)))
    entry = re.search(rf"^{number}\. (.+?)(?=^R?\d+\. |^RESERVES|\Z)", cases, re.M | re.S).group(1)
    table = re.search(r"^   table +(.+?)(?=^   cause)", entry, re.M | re.S).group(1)
    cause = re.search(r"^   cause +(.+?)(?=^   on paper)", entry, re.M | re.S).group(1)
    arms = ["report", "rows"]
    pick.shuffle(arms)
    order.append(f"{case} A={arms[0]} B={arms[1]}")
    out.append(f"\n{'=' * 80}\nCASE {case}\n\nTable: {' '.join(table.split())}\nTrue cause: {' '.join(cause.split())}")
    for letter, arm in zip("AB", arms):
        statement = (CASES / "readers" / arm / f"answer{case}.txt").read_text(encoding="utf-8").strip()
        out.append(f"\nStatement {letter}\n{statement}")
(CASES / "judge").mkdir(exist_ok=True)
(CASES / "judge" / "cases.txt").write_text("\n".join(out) + "\n", encoding="utf-8")
(CASES / f"order-{sys.argv[1]}.txt").write_text("\n".join(order) + "\n", encoding="utf-8")
