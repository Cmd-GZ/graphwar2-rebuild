#!/usr/bin/env python3
"""Compare complete probe_slice.exe --all-diffs logs without assuming CPU identity.

Read each log as a sparse delta from the same immutable archive. A per-op
mismatch count is insufficient: the same line can differ on both machines
with a different value. Always verify the per-op row counts before filling
in the rows which the probe did not print.
"""
from collections import Counter
import argparse
import hashlib
from pathlib import Path
import re

from windows_math_probe import ORIGINAL_SHA256, REPO

FIXTURE_HASH = "62a533bf802691fdecdadbd5eaab72b4a040c3571248dc97d7500a66879e514b"
WORDS = ("027f", "037f")


def archive():
    raw = (REPO / "fixtures/windows_math_truth.tsv").read_bytes()
    if hashlib.sha256(raw).hexdigest() != FIXTURE_HASH:
        raise ValueError("unexpected math fixture")
    return {i: row.split("\t") for i, row in enumerate(raw.decode().splitlines(), 1) if i > 5}


def parse(lines, source):
    totals = Counter(row[0] for row in source.values())
    totals["ALL"] = len(source)
    updates, mids, counts = {}, {}, {}
    header = f"IMAGE variant=slice original_sha256={ORIGINAL_SHA256} fixture_sha256={FIXTURE_HASH}"
    if len(lines) < 3 or lines[0] != header:
        raise ValueError("expected a single slice log and matching fingerprints")
    initial = re.fullmatch(r"CONTROL variant=slice incoming=(027f|037f) after_load=(027f|037f)", lines[1])
    if not initial or lines[-1] != f"DONE variant=slice restored={initial[1]} candidate_diff=0 pass=true":
        raise ValueError("incomplete log, control word not restored or candidate mismatch")
    for line in lines[2:-1]:
        kind, *cols = line.split()
        fields = dict(x.split("=", 1) for x in cols)
        cw = fields["cw"]
        if cw not in WORDS or len(fields) != len(cols):
            raise ValueError(line)
        if kind == "LOG80":
            if cw in mids or not re.fullmatch("[0-9a-f]{20}", fields["ext"]):
                raise ValueError(line)
            mids[cw] = fields
            continue
        op = fields["op"]
        if fields["variant"] != "slice" or op not in totals:
            raise ValueError(line)
        if kind == "DETAIL":
            i = int(fields["line"])
            value = fields["original"]
            if ((cw, i) in updates or source.get(i) != [op, fields["x"], fields["archive"], fields["y"]]
                    or not re.fullmatch("[0-9a-f]{16}", value)
                    or value == fields["archive"] or value != fields["candidate"]):
                raise ValueError(line)
            updates[cw, i] = value
        elif kind == "SUMMARY":
            if ((cw, op) in counts or totals[op] != int(fields["n"])
                    or fields["candidate_diff"] != "0" or fields["both_finite_diff"] != "0"):
                raise ValueError(line)
            counts[cw, op] = int(fields["original_vs_archive"])
        else:
            raise ValueError(line)
    drift = Counter((cw, source[i][0]) for cw, i in updates)
    drift.update((cw, "ALL") for cw, _ in updates)
    if counts != {(cw, op): drift[cw, op] for cw in WORDS for op in totals}:
        raise ValueError("summary and detail counts disagree; use --all-diffs")
    for cw in WORDS:
        m = mids[cw]
        v = int(m["ext"], 16)
        # For this input the log is positive, exponent -4, with 11 low
        # bits in the extended significand lost on rounding to binary64.
        delta = v - 0x3FFBD988AC7125D69C00
        high, low = divmod(v & ((1 << 64) - 1), 2048)
        rounded = (0x3fa << 52) + high + (low > 1024 or (low == 1024 and high & 1))
        saved = source[17729][2]
        if (v >> 63 != 0x7ff7 or int(m["delta"]) != delta or m["archive"] != saved
                or f"{rounded:016x}" != m["f64"] or updates.get((cw, 17729), saved) != m["f64"]):
            raise ValueError(f"bad log intermediate for {cw}")
    return updates, mids


def differences(left, right, source):
    for cw, i in sorted(left.keys() | right.keys()):
        saved = source[i][2]
        a, b = left.get((cw, i), saved), right.get((cw, i), saved)
        if a != b:
            yield cw, i, a, b


def cpu_trace(lines, source, values, mids):
    """Check every per-thread log and pow output against its DLL result."""
    probes = (17729, 27992, 28523, 28677)
    by_cpu = {}
    for line in lines:
        fields = dict(col.split("=", 1) for col in line.split() if col != "FYL2XP1")
        thread = (int(fields.pop("cpu")), fields.pop("type"))
        cw = fields.pop("cw")
        i = int(fields.pop("line", "17729"))
        if cw not in WORDS or i not in probes:
            raise ValueError(line)
        if i == 17729:
            if (fields.pop("x") != source[i][1] or fields.pop("repeats") != "256"
                    or fields.get("ext") != mids[cw]["ext"] or "FYL2XP1" not in line):
                raise ValueError(line)
            names = ["ext"]
        else:
            names = ["log2", "product", "fraction", "expm1", "scaled"]
        if (fields.pop("f64") != values.get((cw, i), source[i][2])
                or set(fields) != set(names)
                or not all(re.fullmatch("[0-9a-f]{20}", v) for v in fields.values())):
            raise ValueError(line)
        rows = by_cpu.setdefault(thread, {})
        if (cw, i) in rows:
            raise ValueError(line)
        rows[cw, i] = {name: fields[name] for name in names}
    if not by_cpu:
        raise ValueError("no CPU samples")
    first = next(iter(by_cpu.values()))
    if len(first) != len(probes) * len(WORDS) or any(rows != first for rows in by_cpu.values()):
        raise ValueError("incomplete or heterogeneous CPU traces")
    return by_cpu, first


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("left", type=Path)
    cli.add_argument("right", type=Path)
    cli.add_argument("--cpu", type=Path, nargs=2, metavar=("LEFT", "RIGHT"),
                     help="also check two x87_log_cpu outputs in the same order")
    args = cli.parse_args()
    source = archive()
    sides = []
    traces = []
    for index, path in enumerate((args.left, args.right)):
        raw = path.read_bytes()
        values, mids = parse(raw.decode().splitlines(), source)
        print(path, hashlib.sha256(raw).hexdigest(), "archive differences", len(values))
        for cw in WORDS:
            print(cw, mids[cw]["ext"], mids[cw]["f64"])
        sides.append(values)
        if args.cpu:
            by_cpu, trace = cpu_trace(args.cpu[index].read_text().splitlines(), source, values, mids)
            traces.append(trace)
            print("CPU threads by type", dict(Counter(t for _, t in by_cpu)))
    if traces:
        for key, stages in sorted(traces[0].items()):
            other = traces[1][key]
            print(*key, "different intermediate fields", [n for n in stages if stages[n] != other[n]])
    stats = Counter()
    for cw, i, a, b in differences(*sides, source):
        print(cw, source[i][0], i, a, b, "archive", source[i][2])
        stats[cw] += 1
    for cw in WORDS:
        print(cw, f"{len(source) - stats[cw]}/{len(source)} identical")


if __name__ == "__main__":
    main()
