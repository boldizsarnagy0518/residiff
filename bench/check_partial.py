"""Checks partial patterns on the hidden data sets, as bench/SPEC.md defines it.

    python check_partial.py DIR... --residiff PATH [--before PATH]

1. Counts partial patterns by kind of column. On a noise column, every partial pattern is false.
2. With --before: runs an older program too (commit 2e6abae, the last one without partial patterns).
   Apart from the partial patterns, both must give the same JSON, the same text and the same exit code.
"""

import argparse
import json
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

POINTER = "  no rule fits, but see the partial patterns below"


def run(program: Path, folder: Path, *options: str) -> tuple[int, str]:
    old, new = next(folder.glob("old.*")).name, next(folder.glob("new.*")).name
    result = subprocess.run(
        [program.resolve(), old, new, "--key", "id", *options],
        capture_output=True, encoding="utf-8", check=False, cwd=folder,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(f"{folder}: exit code {result.returncode}: {result.stderr}")
    return result.returncode, result.stdout


def without_partial_text(text: str) -> str:
    """Removes the section, which is a paragraph of its own, and the lines that point to it."""
    paragraphs = [p for p in text.split("\n\n") if not p.startswith("Partial patterns.")]
    return "\n\n".join(paragraphs).rstrip("\n").replace(POINTER, "  no rule fits")


def check_pair(args: tuple[Path, Path, Path | None]) -> tuple[dict, bool]:
    """Returns the partial patterns per column, and whether everything else is as before."""
    folder, program, before = args
    code, text = run(program, folder, "--json")
    report = json.loads(text)
    partial = {c["name"]: c.pop("partial_patterns") for c in report["columns"]}
    if before is None:
        return partial, True
    # Dumped again, so that the order of the fields and every digit count too.
    old_code, old_text = run(before, folder, "--json")
    same = code == old_code and json.dumps(report) == json.dumps(json.loads(old_text))
    code, text = run(program, folder)
    old_code, old_text = run(before, folder)
    return partial, same and code == old_code and without_partial_text(text) == old_text.rstrip("\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    parser.add_argument("--residiff", type=Path, required=True)
    parser.add_argument("--before", type=Path)
    args = parser.parse_args()

    for folder in args.folders:
        labels = json.loads((folder / "labels.json").read_text(encoding="utf-8"))
        pairs = sorted({label["pair"] for label in labels})
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [(folder / pair, args.residiff, args.before) for pair in pairs]
            results = dict(zip(pairs, pool.map(check_pair, jobs)))
        if args.before:
            print(f"{folder.name}: same as before: {sum(r[1] for r in results.values())} of {len(pairs)}")
        total, found, rules = Counter(), Counter(), Counter()
        for label in labels:
            kind = label["case"] if label["case"] in ("noise", "too_few", "unchanged") else "planted"
            patterns = results[label["pair"]][0].get(label["column"], [])
            total[kind] += 1
            found[kind] += bool(patterns)
            for pattern in patterns:
                rules[kind, pattern["readings"][0]["rule"]] += 1
        for kind in sorted(total):
            print(f"{folder.name}: {kind} columns with a partial pattern: {found[kind]} of {total[kind]}")
        for (kind, rule), count in sorted(rules.items()):
            print(f"  {kind}, {rule}: {count} patterns")


if __name__ == "__main__":
    main()
