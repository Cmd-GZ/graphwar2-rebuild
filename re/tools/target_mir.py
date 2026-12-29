#!/usr/bin/env python3
"""Audit the four retired target-manager projections in rustc 1.99.1 player MIR.

The general player_mir check must still reject this pair. Only the four
specified definitions, one shortened display name, allocation identifiers
and the unchanged source spans may differ in this experiment.
"""

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from player_mir import compare

REMOVED = {
    b"const ENTITY_REMOVED_TAG:": "02b44c11d0ab7bf07b770a264a606d6c26c1f949da53aef69846aeb133d6e1a1",
    b"const graphwar_target_manager::NEW_CONNECTION_EVENT_TAG:": "469d79c2344c9bee2af7d601090dd83a50c50bcd571bb17ba30e7bd96a65de40",
    b"const TARGET_INFO_TAG:": "04b9543fb14b674bf3266ad60afd31ecf3f9e96065d6c253b06f0f9a4f32b442",
    b"fn should_reset_targets(": "09ea3ac6e0704afdfc9e61989a3b506c4843df98fd29dfc42c4366fe24838e6f",
}
LONG = b"\nconst graphwar_life_manager::NEW_CONNECTION_EVENT_TAG: u16 = {"
SHORT = b"\nconst NEW_CONNECTION_EVENT_TAG: u16 = {"
ALLOC = re.compile(rb'"(?:[^"\\\n]|\\.)*"|\balloc(\d+)\b')


def retire(data):
    for key, digest in REMOVED.items():
        if data.count(b"\n" + key) != 1:
            raise ValueError(f"expected exactly one {key!r}")
        start = data.index(b"\n" + key) + 1
        end = data.index(b"\n}\n\n", start) + 4
        if sha256(data[start:end]).hexdigest() != digest:
            raise ValueError(f"changed definition: {key!r}")
        data = data[:start] + data[end:]
    if data.count(LONG) != 1 or SHORT in data:
        raise ValueError("unexpected life manager tag")
    return data.replace(LONG, SHORT)


def allocations(data):
    """Rename by first appearance, preserving aliasing and quoted data."""
    order = {}

    def rename(token):
        if token[1] is None:
            return token[0]
        return b"alloc%d" % order.setdefault(token[1], len(order))

    return ALLOC.sub(rename, data), list(order)


def audit(before, after):
    with TemporaryDirectory() as tmp:
        prev, curr = Path(tmp) / "previous", Path(tmp) / "current"
        old, a = allocations(retire(before[1].read_bytes()))
        new, b = allocations(after[1].read_bytes())
        if len(a) != len(b) or not a:
            raise ValueError("allocation identity count changed or empty")
        prev.write_bytes(old)
        curr.write_bytes(new)
        result = compare((before[0], prev), (after[0], curr))
        print("Removed definitions:", len(REMOVED))
        print(
            "Allocation number shifts:",
            dict(Counter(int(y) - int(x) for x, y in zip(a, b))),
        )
        print("Remaining MIR after mapping source spans:", dict(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    for name in ("before", "after"):
        parser.add_argument(
            f"--{name}", required=True, nargs=2, type=Path, metavar=("ROOT", "MIR")
        )
    args = parser.parse_args()
    try:
        audit(args.before, args.after)
    except (ValueError, OSError) as error:
        parser.error(str(error))
