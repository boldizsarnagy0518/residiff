"""Scores residiff against a labelled data set, exactly as bench/SPEC.md defines it.

    python score.py DIR --residiff PATH [--json OUT] [--show-misses N]

DIR holds the table pairs and labels.json written by a generator.
"""

import argparse
import json
import math
import subprocess
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

GROUPS = {
    1: ["time_shift", "rounding", "scaling", "truncation", "whitespace_case"],
    2: [
        "day_month_swap", "float32_cast", "sign_flip", "unicode", "wrong_encoding",
        "null_equivalent", "value_mapping", "swapped_columns",
    ],
}
FACTOR_TOLERANCE = 1e-3
LIMITS = {"precision": 0.95, "recall": 0.90, "false_explanations": 0.01}


def wilson(successes: int, total: int) -> tuple[float, float]:
    """95% Wilson interval for a share."""
    if total == 0:
        return (0.0, 1.0)
    z = 1.959964
    share = successes / total
    centre = share + z * z / (2 * total)
    spread = z * math.sqrt(share * (1 - share) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return (max(0.0, (centre - spread) / scale), min(1.0, (centre + spread) / scale))


def with_one_name(params: dict) -> dict:
    """"The old text is composed" and "the new text is decomposed" are the same statement."""
    other = {"nfc": "nfd", "nfd": "nfc"}.get(params.get("kind"))
    if other and params["applied_to"] == "old":
        return {**params, "kind": other, "applied_to": "new"}
    return params


def matches(reading: dict, planted: dict, several_readings: bool) -> bool:
    """Does one reported reading name the planted rule with the planted numbers?"""
    if reading["rule"] != planted["rule"]:
        return False
    reported = with_one_name(reading["params"])
    for name, wanted in with_one_name(planted["params"]).items():
        if name == "encoding":
            # The report lists every encoding that fits as a variant of one reading.
            if wanted not in reading.get("variants", []):
                return False
            continue
        if name not in reported:
            return False
        found = reported[name]
        if found is None:
            # "Not observable" is an honest answer only if the report shows alternatives.
            if not several_readings:
                return False
        elif name == "factor":
            if abs(found / wanted - 1) > FACTOR_TOLERANCE:
                return False
        elif found != wanted:
            return False
    return True


def score_column(label: dict, explanations: list[dict]) -> tuple[list[str], list[str]]:
    """Returns the outcome of every planted instance, and the rule of every wrong explanation."""
    outcomes = []
    used = set()
    for planted in label["planted"]:
        outcome = "missed"
        for i, explanation in enumerate(explanations):
            readings = explanation["readings"]
            several = len(readings) > 1
            if i not in used and any(matches(r, planted, several) for r in readings):
                used.add(i)
                outcome = "ambiguous" if several else "correct"
                break
        outcomes.append(outcome)
    wrong = [e["readings"][0]["rule"] for i, e in enumerate(explanations) if i not in used]
    return outcomes, wrong


def run_pair(program: Path, folder: Path) -> dict[str, list[dict]]:
    """Runs residiff on one pair and returns the explanations per column."""
    old = next(folder.glob("old.*"))
    new = next(folder.glob("new.*"))
    result = subprocess.run(
        [program, str(old), str(new), "--key", "id", "--json", "--examples", "1"],
        capture_output=True, encoding="utf-8", check=False,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(f"{folder.name}: exit code {result.returncode}: {result.stderr}")
    return {c["name"]: c["explanations"] for c in json.loads(result.stdout)["columns"]}


def rate(successes: int, total: int) -> dict:
    low, high = wilson(successes, total)
    return {
        "successes": successes, "total": total,
        "rate": successes / total if total else None, "low": low, "high": high,
    }


def score(folder: Path, program: Path, show_misses: int) -> dict:
    labels = json.loads((folder / "labels.json").read_text(encoding="utf-8"))
    pairs = sorted({label["pair"] for label in labels})
    with ThreadPoolExecutor(max_workers=6) as pool:
        reports = dict(zip(pairs, pool.map(lambda p: run_pair(program, folder / p), pairs)))

    outcomes = defaultdict(lambda: defaultdict(int))  # (rule, case) -> outcome -> count
    wrong = defaultdict(lambda: defaultdict(int))  # rule -> kind of column -> count
    exact_type = [0, 0]
    noise = [0, 0]
    too_few = [0, 0]
    misses = []
    for label in labels:
        explanations = reports[label["pair"]].get(label["column"], [])
        case = label["case"]
        results, wrong_rules = score_column(label, explanations)
        for planted, outcome in zip(label["planted"], results):
            if case == "too_few":
                continue
            outcomes[planted["rule"], case][outcome] += 1
            separable = not (case == "lookalike" and not label["separable"])
            if planted["rule"] == "time_shift" and separable:
                exact_type[1] += 1
                exact_type[0] += outcome == "correct"
            if outcome == "missed" or (outcome == "ambiguous" and separable):
                misses.append((planted, outcome, label, explanations))
        if case == "noise":
            noise[1] += 1
            noise[0] += bool(explanations)
        if case == "too_few":
            # Any explanation is an error here, even the right one: the rows do not support it.
            too_few[1] += 1
            too_few[0] += bool(explanations)
            wrong_rules = [e["readings"][0]["rule"] for e in explanations]
        for rule in wrong_rules:
            kind = case if case in ("noise", "too_few", "easy", "unchanged") else "hard"
            wrong[rule][kind] += 1
            if not label["planted"] or case == "too_few":
                misses.append(({"rule": rule}, "false explanation", label, explanations))

    for planted, outcome, label, explanations in misses[:show_misses]:
        found = [[(r["rule"], r["params"]) for r in e["readings"]] for e in explanations]
        where = f"{label['pair']}/{label['column']}"
        print(f"  {outcome}: {where} {label['case']} planted {planted} found {found}", file=sys.stderr)

    result = {
        "false_explanations": rate(*noise),
        "too_few_rows_explained": rate(*too_few),
        "exact_type": rate(*exact_type),
        "rules": {},
    }
    rules = sorted({rule for rule, _ in outcomes} | set(wrong), key=lambda r: rule_order(r))
    for rule in rules:
        result["rules"][rule] = {
            part: summarise(rule, part, outcomes, wrong) for part in ("all", "easy", "hard")
        }
        result["rules"][rule]["cases"] = {
            case: dict(counts) for (r, case), counts in outcomes.items() if r == rule
        }
    return result


def rule_order(rule: str) -> int:
    every = GROUPS[1] + GROUPS[2]
    return every.index(rule) if rule in every else len(every)


def summarise(rule: str, part: str, outcomes: dict, wrong: dict) -> dict:
    count = defaultdict(int)
    for (r, case), counts in outcomes.items():
        if r == rule and (part == "all" or (case == "easy") == (part == "easy")):
            for outcome, n in counts.items():
                count[outcome] += n
    planted = sum(count.values())
    # Wrong explanations on noise and unchanged columns belong to neither easy nor hard cases.
    if part == "all":
        errors = sum(wrong[rule].values())
    else:
        errors = wrong[rule][part]
    return {
        "planted": planted, "correct": count["correct"], "ambiguous": count["ambiguous"],
        "missed": count["missed"], "wrong": errors,
        "precision": rate(count["correct"], count["correct"] + errors),
        "recall": rate(count["correct"], planted),
    }


def show(r: dict) -> str:
    if r["rate"] is None:
        return "–"
    return f"{100 * r['rate']:.1f}% ({100 * r['low']:.1f}–{100 * r['high']:.1f})"


def passes(result: dict, rule: str) -> bool:
    overall = result["rules"][rule]["all"]
    return all(
        overall[name]["rate"] is not None and overall[name]["rate"] >= LIMITS[name]
        for name in ("precision", "recall")
    )


def to_markdown(result: dict) -> str:
    lines = [
        "| rule | cases | planted | correct | ambiguous | missed | wrong | precision | recall | limits |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for rule, parts in result["rules"].items():
        for part in ("all", "easy", "hard"):
            p = parts[part]
            verdict = ("pass" if passes(result, rule) else "**fail**") if part == "all" else ""
            lines.append(
                f"| {'`' + rule + '`' if part == 'all' else ''} | {part} | {p['planted']} | {p['correct']} "
                f"| {p['ambiguous']} | {p['missed']} | {p['wrong']} | {show(p['precision'])} "
                f"| {show(p['recall'])} | {verdict} |"
            )
    noise = result["false_explanations"]
    verdict = "pass" if noise["rate"] <= LIMITS["false_explanations"] else "**fail**"
    lines += [
        "",
        f"- False explanations on noise: {noise['successes']} of {noise['total']}, {show(noise)}: {verdict}",
        f"- Explained despite too few rows: {result['too_few_rows_explained']['successes']} "
        f"of {result['too_few_rows_explained']['total']}",
    ]
    if result["exact_type"]["total"]:
        exact = result["exact_type"]
        lines.append(
            "- Exact type of time shift, where the data separates constant from daylight saving: "
            f"{exact['successes']} of {exact['total']}, {show(exact)}"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--residiff", type=Path, required=True)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--show-misses", type=int, default=0)
    arguments = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    result = score(arguments.folder, arguments.residiff.resolve(), arguments.show_misses)
    print(to_markdown(result))
    if arguments.json:
        arguments.json.write_text(json.dumps(result, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
