"""Lists every result that differs between version 0.1.0 and a newer program.

    python compare_versions.py DIR... --before PATH --residiff PATH
    python compare_versions.py --table OLD NEW KEY --before PATH --residiff PATH

DIR holds table pairs written by a generator. --table compares one pair of real files. bench/SPEC.md allows a difference only in columns where a new
rule explains something or is shown as a partial pattern, or where decimal commas were read. Everything
else is counted as "not allowed", and then the script ends with exit code 1.
"""

import argparse
import json
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

NEW_RULES = {"value_replaced", "copied_column"}


def files_in(folder: Path) -> tuple[Path, Path, str]:
    return next(folder.glob("old.*")), next(folder.glob("new.*")), "id"


def run(program: Path, old: Path, new: Path, key: str) -> dict:
    result = subprocess.run(
        [program, old, new, "--key", key, "--json"], capture_output=True, encoding="utf-8", check=False
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(f"{old}: exit code {result.returncode}: {result.stderr}")
    return json.loads(result.stdout) | {"exit_code": result.returncode}


def in_short(found: list[dict]) -> str:
    """The rules of a list of explanations or partial patterns, with their share of the changes."""
    texts = []
    for item in found:
        share = item.get("coverage", item.get("share"))
        names = " or ".join(f"{r['rule']} {json.dumps(r['params'], ensure_ascii=False)}" for r in item["readings"])
        texts.append(f"{names} ({share:.1%})")
    return "; ".join(texts) or "nothing"


def is_new(column: dict) -> bool:
    found = column["explanations"] + column["partial_patterns"]
    return any(reading["rule"] in NEW_RULES for item in found for reading in item["readings"])


def compare(files: tuple[Path, Path, str], before: Path, after: Path) -> tuple[list[tuple[str, str]], list[str]]:
    """Returns the allowed differences as (column, text), and the ones that are not allowed."""
    old, new = run(before, *files), run(after, *files)
    commas = {c["column"] for c in new["schema"].pop("decimal_commas")}
    old_columns = {c["name"]: c for c in old.pop("columns")}
    new_columns = {c["name"]: c for c in new.pop("columns")}
    allowed, forbidden = [], []
    for name in sorted(old_columns.keys() | new_columns.keys()):
        a, b = old_columns.get(name), new_columns.get(name)
        if json.dumps(a) == json.dumps(b):
            continue
        texts = []
        for part in ("explanations", "partial_patterns"):
            before_text, after_text = (in_short(c[part]) if c else "no change" for c in (a, b))
            if before_text != after_text:
                texts.append(f"{part}: {before_text} -> {after_text}")
        text = f"{name}: {'; '.join(texts) or 'other fields differ'}"
        if name in commas or (b and is_new(b)):
            allowed.append((name, text))
        else:
            forbidden.append(text)
    if allowed:
        # Fewer rows may remain unexplained, and with decimal commas fewer may be changed at all.
        for report in (old, new):
            for field in ("unexplained", "changed") if commas else ("unexplained",):
                report["rows"].pop(field)
            report.pop("unexplained_examples")
            if commas:
                report["schema"].pop("type_changes")
                report.pop("exit_code")
    if json.dumps(old) != json.dumps(new):
        forbidden.append("something outside the columns differs")
    return allowed, forbidden


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="*")
    parser.add_argument("--table", nargs=3, metavar=("OLD", "NEW", "KEY"))
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--residiff", type=Path, required=True)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    any_forbidden = False
    if args.table:
        old, new, key = args.table
        files = (Path(old), Path(new), key)
        allowed, forbidden = compare(files, args.before.resolve(), args.residiff.resolve())
        print(f"{files[0].name}, {files[1].name}: {len(allowed)} columns differ")
        print("\n".join([f"  {text}" for _, text in allowed] + [f"  NOT ALLOWED {text}" for text in forbidden]))
        any_forbidden = bool(forbidden)
    for folder in args.folders:
        labels = json.loads((folder / "labels.json").read_text(encoding="utf-8"))
        cases = {(label["pair"], label["column"]): label for label in labels}
        pairs = sorted({label["pair"] for label in labels})
        with ThreadPoolExecutor(max_workers=6) as pool:
            jobs = pool.map(
                lambda pair: compare(files_in(folder / pair), args.before.resolve(), args.residiff.resolve()), pairs
            )
            results = dict(zip(pairs, jobs))
        same = sum(not allowed and not forbidden for allowed, forbidden in results.values())
        kinds = Counter()
        lines = []
        for pair, (allowed, forbidden) in results.items():
            for column, text in allowed:
                label = cases[pair, column]
                planted = "+".join(p["rule"] for p in label["planted"]) or "nothing"
                kinds[label["case"]] += 1
                lines.append(f"  {pair}/{text}\n    planted: {planted} ({label['case']})")
            lines += [f"  NOT ALLOWED {pair}/{text}" for text in forbidden]
            any_forbidden |= bool(forbidden)
        print(f"{folder.name}: {same} of {len(pairs)} pairs the same; changed columns by case: {dict(kinds)}")
        print("\n".join(lines))
    sys.exit(any_forbidden)


if __name__ == "__main__":
    main()
