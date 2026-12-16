#!/usr/bin/env python3
"""Compare local GW2_WINDOWS_POINT_TRACE exports, in the frozen fixture order.

Keep the raw vectors local. A difference between
environments is a measurement, not a candidate mismatch. The associated
replay_function_truth test must pass in each environment before using a trace.
"""
import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import re
import struct
import zlib

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/replay_function_truth.jsonl"
HEADER = re.compile(rb"(\d+) (\d+) (\d+) (0[23]7f) (\d+)\n")


def read_path(src, replay, index):
    match = HEADER.fullmatch(src.readline(128))
    if not match:
        raise ValueError(f"{replay}:{index}: missing or malformed trace header")
    ident, event, sid, control, count = match.groups()
    if (ident.decode(), int(event)) != (replay, index):
        raise ValueError(f"{replay}:{index}: different replay or event order")
    size = int(count) * 16
    if size > 64 << 20:
        raise ValueError(f"{replay}:{index}: excessive point count")
    data = src.read(size)
    if len(data) != size:
        raise ValueError(f"{replay}:{index}: truncated point vector")
    return int(sid), control.decode(), data


def compare(left, right, manifest, verbose=False, replays=None):
    words = None
    totals = Counter()
    keys = hashlib.sha256()
    for line in manifest:
        row = json.loads(line)
        replay = row["replay"]
        events = None
        for _, _, info, index, n, crc, _ in row["paths"]:
            sid, wa, a = read_path(left, replay, index)
            other, wb, b = read_path(right, replay, index)
            if sid != other:
                raise ValueError(f"{replay}:{index}: different owners")
            if words is None:
                words = (wa, wb)
            if words != (wa, wb):
                raise ValueError(f"{replay}:{index}: control word changed during export")
            totals["paths"] += 1
            totals["left_points"] += len(a) // 16
            totals["right_points"] += len(b) // 16
            # Only the Linux control uses archived lengths and CRCs. Compare
            # original PE outputs directly, including signed zero and NaN bits.
            da = len(a) != n * 16 or zlib.crc32(a) != crc
            db = len(b) != n * 16 or zlib.crc32(b) != crc
            totals["left_vs_linux"] += da
            totals["right_vs_linux"] += db
            totals["changed_length"] += len(a) != len(b)
            if a == b:
                continue
            totals["changed_paths"] += 1
            keys.update(f"{replay}:{index}\n".encode("ascii"))
            if replays is not None:
                if events is None:
                    with gzip.open(replays / replay) as src:
                        events = [line for line in src if line.strip()]
                    totals["changed_replays"] += 1
                body = json.loads(events[info])["event"]["FunctionInfo"]
                if body["owner_id"] != sid:
                    raise ValueError(f"{replay}:{index}: FunctionInfo owner mismatch")
                text = body["corrected_function"].lower()
                # Substrings give leads only. No assumption about parsed tokens.
                names = [name for name in ("tan", "log") if name in text]
                totals["text_" + ("_".join(names) or "other")] += 1
            totals["both_differ_from_linux"] += da and db
            totals["left_only"] += da and not db
            totals["right_only"] += db and not da
            first = min(len(a), len(b)) // 8
            for i, (x, y) in enumerate(zip(struct.iter_unpack("<Q", a), struct.iter_unpack("<Q", b))):
                if x != y:
                    totals["y" if i % 2 else "x"] += 1
                    first = min(first, i)
            if verbose:
                print(f"{replay}:{index} owner={sid} first={first//2}/{first%2} "
                      f"points={len(a)//16}/{len(b)//16} vsLinux={int(da)}/{int(db)}")
    if not words or left.read(1) or right.read(1):
        raise ValueError("empty manifest or unexpected trailing bytes")
    return dict(control=words, key_digest=keys.hexdigest(), **totals)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("left", type=Path)
    parser.add_argument("right", type=Path)
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--replays", type=Path, help="classify changed paths by corrected_function text")
    args = parser.parse_args()
    with args.left.open("rb") as left, args.right.open("rb") as right, FIXTURE.open(encoding="utf-8") as manifest:
        result = compare(left, right, manifest, args.verbose, args.replays)
    for fields in (("control", "paths", "left_points", "right_points"),
                   ("changed_paths", "changed_length", "x", "y"),
                   ("left_vs_linux", "right_vs_linux", "both_differ_from_linux",
                    "left_only", "right_only")):
        print(" ".join(f"{key}={result.get(key, 0)}" for key in fields))
    print("SHA256 of differing replay:event keys", result["key_digest"])
    if args.replays:
        for key in ("changed_replays", "text_tan", "text_log", "text_tan_log", "text_other"):
            print(f"{key}={result.get(key, 0)}")


if __name__ == "__main__":
    main()
