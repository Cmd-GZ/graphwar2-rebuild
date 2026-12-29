#!/usr/bin/env python3
"""Compare two same-compiler player MIR dumps across research-only edits.

Inputs must be generated with the same profile, source path and toolchain.
Only translate impl and closure locations in unchanged source blocks. This
does not compare machine code, panic locations at runtime or the original game.
"""

import argparse
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import zip_longest
from pathlib import Path
import re

# Quoted values may contain literal strings that look like MIR locations.
TOKEN = re.compile(
    rb'"(?:[^"\\]|\\.)*"|'
    rb"(<impl at |\{closure@)(src/\w+\.rs):(\d+):(\d+): (\d+):(\d+)([>}])"
)


def line_map(old, new):
    """Map both ends of each new span into the same unchanged block."""
    lines = {}
    diff = SequenceMatcher(
        None,
        old.splitlines(keepends=True),
        new.splitlines(keepends=True),
        autojunk=False,
    )
    for i, j, size in diff.get_matching_blocks():
        for line in range(j + 1, j + size + 1):
            lines[line] = (i - j, j + size)
    return lines


def compare(before, after):
    base, original = map(Path, before)
    current, candidate = map(Path, after)
    for root in (base, current):
        if not (root / "src/lib.rs").is_file():
            raise ValueError(f"missing player source tree: {root}")
    if original.samefile(candidate):
        raise ValueError("expected two separately produced MIR files")

    @lru_cache(maxsize=None)
    def mapping(name):
        return line_map((base / name).read_bytes(), (current / name).read_bytes())

    stats = Counter()
    changed_files = set()

    def translate(m):
        if m[1] is None:
            return m[0]
        name = m[2].decode("ascii")
        start, end = int(m[3]), int(m[5])
        pair = mapping(name).get(start)
        if not pair or not start <= end <= pair[1]:
            raise ValueError(f"span not in a shared source block: {m[0]!r}")
        delta = pair[0]
        if not delta:
            return m[0]
        changed_files.add(name)
        stats["impl" if m[1] == b"<impl at " else "closure"] += 1
        return b"%s%s:%d:%s: %d:%s%s" % (
            m[1],
            m[2],
            start + delta,
            m[4],
            end + delta,
            m[6],
            m[7],
        )

    methods = set()
    with original.open("rb") as prev, candidate.open("rb") as curr:
        for i, (a, b) in enumerate(zip_longest(prev, curr), 1):
            if a is None or b is None:
                raise ValueError(f"unequal MIR lengths at line {i}")
            stats["lines"] += 1
            if a.startswith(b"fn "):
                stats["functions"] += 1
                methods.add(a.partition(b"(")[0].rsplit(b"::", 1)[-1])
            if a != b:
                if TOKEN.sub(translate, b) != a:
                    raise ValueError(f"MIR differs at line {i} outside mapped spans")
                stats["changed_lines"] += 1
    if not {b"request_add_soldier", b"request_change_team"} <= methods:
        raise ValueError("missing player request functions")
    stats["files"] = len(changed_files)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    for name in ("before", "after"):
        parser.add_argument(
            f"--{name}", required=True, nargs=2, metavar=("ROOT", "MIR")
        )
    args = parser.parse_args()
    try:
        stats = compare(args.before, args.after)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print("MIR matched after mapping source spans:", dict(stats))


if __name__ == "__main__":
    main()
