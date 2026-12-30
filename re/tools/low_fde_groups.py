#!/usr/bin/env python3
"""Map low-tier unwind intervals to checks, without revising the historical verdicts.

An interval has one primary probe. Calls, matches in other images, and embedded
instruction labels do not make another subject. Each probe must independently
recover the same Linux keys as this index before it can report its observations.
"""

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
INDEX = HERE.parent / "fixtures/low_fde_probes.tsv"
DIGEST = "455f1d49f17b580f8ff45d31e09a5653cf359784bdc335823cd8243aa309f349"


def req(ok, message):
    if not ok:
        raise ValueError(message)


def index_bytes():
    data = INDEX.read_text(encoding="utf-8").encode()
    req(sha256(data).hexdigest() == DIGEST, "low FDE probe membership changed")
    return data


def verify_subjects(module, starts):
    """Reject a substituted, omitted or repeated subject, even at constant count."""
    name = Path(module).stem
    rows = index_bytes().decode().splitlines()[1:]
    expected = {
        int(row.split("\t", 1)[0], 16) for row in rows if row.endswith("\t" + name)
    }
    require_keys(name, starts, expected)
    print(f"subjects {name} {len(expected)}", file=sys.stderr)


def require_keys(name, starts, expected):
    keys = list(starts)
    req(
        bool(expected) and len(keys) == len(expected) and set(keys) == expected,
        name + " scope",
    )


def check_output(name, count, output):
    """Refuse a silent or skipped child and a missing group check."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    receipts = [line for line in lines if line.startswith(b"subjects ")]
    expected = [] if count is None else [f"subjects {name} {count}".encode()]
    req(receipts == expected, name + " subject check")
    req(len(lines) > len(receipts), name + " produced no observations")
    req(
        not any(line.upper().startswith((b"SKIP", b"NOT RUN")) for line in lines),
        name + " reported a skipped check",
    )


def payload(ctx, p):
    """Check the three relative targets before comparing 90-byte bodies."""
    data = bytearray(ctx.read(p, 90))
    for off, target in ((47, 0x9BA5A0), (78, 0x9BA5A0), (86, 0x94B340)):
        if (
            p + off + 4 + int.from_bytes(data[off : off + 4], "little", signed=True)
            != target
        ):
            return None
        data[off : off + 4] = bytes(4)
    return data


def category(row, ctx, pattern):
    p, end = (int(v, 16) for v in row[:2])
    n, tier = end - p, row[2]
    # The historical mention at 0x6d9eb0 also belongs to the checked panic family.
    if n == 90 and payload(ctx, p) == pattern:
        return "panic_payload"
    if tier == "mention":
        if p < 0x6D0000:
            return "early_mentions"
        if p < 0x830000:
            return "middle_mentions"
        if p < 0x890000:
            return "late_mentions"
        return "final_mentions"
    if tier != "screen":
        return {
            "role": "prior_roles",
            "stub": "stub_sites",
            "context": "context_sites",
        }[tier]
    # Size and reference shape only route to a probe. They do not determine a Rust type.
    if n == 24:
        return "byte_drops"
    if n in (71, 73):
        return "mid"
    if n in (126, 130):
        return "containers"
    if n == 208:
        return "header_group"
    refs, slots, interiors = map(int, row[3:6])
    if interiors:
        return "interior_cfg"
    if slots:
        return "mixed_refs" if refs else "slot_families"
    req(refs, f"missing incoming edge {p:#x}")
    if n < 65:
        return "short_refs"
    if n < 100:
        return "direct_small"
    if n < 150:
        return "release_sites"
    return "group_refs" if n < 256 else "long_calls"


def render(rows, ctx):
    pattern = payload(ctx, 0x8C21E0)
    req(pattern is not None, "panic reference")
    groups = {}
    lines = ["fde_start\tfde_end\thistory\tprobe"]
    for row in rows:
        key = int(row[0], 16)
        req(key not in groups, f"duplicate {key:#x}")
        probe = "f2_" + category(row, ctx, pattern)
        groups[key] = probe
        lines.append("\t".join((*row[:3], probe)))
    data = ("\n".join(lines) + "\n").encode()
    req(len(groups) == 682 and len(set(groups.values())) == 20, "partition")
    req(sha256(data).hexdigest() == DIGEST, "different subject or extent")
    for probe in set(groups.values()):
        req((HERE / (probe + ".py")).is_file(), "missing " + probe)
    return data, groups


def selected(scope, ctx, name):
    """Require the checked full index before projecting any one probe."""
    from low_fde_scope import SCOPE_DIGEST

    raw = scope.read_bytes()
    req(sha256(raw).hexdigest() == SCOPE_DIGEST, "wrong scope table")
    rows = [line.split("\t") for line in raw.decode().splitlines()[1:]]
    _, groups = render(rows, ctx)
    expected = Path(name).stem
    matches = [r for r in rows if groups[int(r[0], 16)] == expected]
    req(bool(matches), "empty sample")
    return matches


def controls(groups):
    probes = sorted(set(groups.values()))
    for name in probes:
        keys = sorted(p for p, assigned in groups.items() if assigned == name)
        other = next(p for p in groups if groups[p] != name)
        for wrong in [keys[:-1], keys[:-1] + [keys[0]], keys[:-1] + [other]]:
            try:
                require_keys(name, wrong, set(keys))
            except ValueError:
                continue
            raise AssertionError(f"accepted invalid keys for {name}")
    print("rejected missing, repeated and substituted keys for", len(probes), "groups")


def main():
    from addr_probe import Ctx, SO_DEFAULT
    import low_fde_scope as scope

    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--write", action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    rows = scope.check(args.negative)
    data, groups = render(rows, Ctx(SO_DEFAULT))
    if args.negative:
        controls(groups)
    if args.write:
        INDEX.write_bytes(data)
    req(data == index_bytes(), "stale index")
    print("Historical tiers", Counter(row[2] for row in rows))
    print("Probe index only", len(groups), sorted(Counter(groups.values()).items()))


if __name__ == "__main__":
    main()
