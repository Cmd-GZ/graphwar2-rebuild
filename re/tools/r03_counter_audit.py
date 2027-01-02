#!/usr/bin/env python3
"""Audit effect_id monotonicity, adjacent pairs, skips, and unreadable fields (R03).

Shared -O-safe validator for replay_attrib / batch_conv JSONL `counter_diag` payloads
and direct auditor for frozen replay corpora. Never uses bare `assert`, so all checks
remain active under `python -O -B`.
"""

import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
import sys


def require(condition, message):
    if not condition:
        raise ValueError(message)


class _NegZero:
    """Sentinel distinguishing JSON `-0` from valid integer tokens (matches replaydiff.rs)."""


def _parse_int_strict(token):
    if token == "-0":
        return _NegZero()
    return int(token)


def parse_json_line(text):
    """Parse a JSON event/row line while preserving `-0` as an unreadable integer token."""
    return json.loads(text, parse_int=_parse_int_strict)


def _is_int(value):
    return type(value) is int


def _check_pair_list(value, label, predicate):
    require(isinstance(value, list), f"{label} must be a list")
    for item in value:
        require(
            isinstance(item, list)
            and len(item) == 2
            and _is_int(item[0])
            and _is_int(item[1]),
            f"{label} entry must be [int, int]",
        )
        require(predicate(item[0], item[1]), f"{label} entry violates relation: {item}")


def validate_side_diag(side, label):
    """Validate one side (`ours` or `observed`) of a `counter_diag` object."""
    require(isinstance(side, dict), f"{label} counter_diag must be an object")
    int_fields = (
        "effect_slots",
        "readable_count",
        "valid_adjacent_pairs",
        "contiguous_pairs",
        "skip_count",
        "non_monotonic_count",
        "unreadable_fields",
    )
    for key in int_fields:
        val = side.get(key)
        require(_is_int(val) and val >= 0, f"{label}.{key} must be a non-negative int")

    _check_pair_list(side.get("skips"), f"{label}.skips", lambda a, b: b - a > 1)
    _check_pair_list(
        side.get("non_monotonic_pairs"),
        f"{label}.non_monotonic_pairs",
        lambda a, b: b <= a,
    )
    _check_pair_list(side.get("gap_skips"), f"{label}.gap_skips", lambda a, b: b - a > 1)
    _check_pair_list(
        side.get("gap_non_monotonic"),
        f"{label}.gap_non_monotonic",
        lambda a, b: b <= a,
    )
    indices = side.get("unreadable_indices")
    require(
        isinstance(indices, list) and all(_is_int(i) and i >= 0 for i in indices),
        f"{label}.unreadable_indices must be a list of non-negative ints",
    )
    require(
        indices == sorted(set(indices)),
        f"{label}.unreadable_indices must be strictly sorted and unique",
    )
    require(
        len(indices) == side["unreadable_fields"],
        f"{label}.unreadable_fields disagrees with unreadable_indices length",
    )
    require(
        side["readable_count"] + side["unreadable_fields"] == side["effect_slots"],
        f"{label}: readable_count + unreadable_fields != effect_slots",
    )
    require(
        len(side["skips"]) == side["skip_count"],
        f"{label}: skip_count disagrees with skips length",
    )
    require(
        len(side["non_monotonic_pairs"]) == side["non_monotonic_count"],
        f"{label}: non_monotonic_count disagrees with non_monotonic_pairs length",
    )
    require(
        side["contiguous_pairs"] + side["skip_count"] + side["non_monotonic_count"]
        == side["valid_adjacent_pairs"],
        f"{label}: contiguous + skips + non_monotonic != valid_adjacent_pairs",
    )
    max_pairs = max(0, side["readable_count"] - 1)
    require(
        side["valid_adjacent_pairs"] <= max_pairs,
        f"{label}: valid_adjacent_pairs exceeds readable_count - 1",
    )
    if side["unreadable_fields"] == 0:
        require(
            side["valid_adjacent_pairs"] == max_pairs,
            f"{label}: zero unreadable fields must yield readable_count - 1 adjacent pairs",
        )
        require(
            not side["gap_skips"] and not side["gap_non_monotonic"],
            f"{label}: gap diagnostics must be empty when unreadable_fields == 0",
        )
    side_ok = (
        side["unreadable_fields"] == 0
        and side["non_monotonic_count"] == 0
        and not side["gap_non_monotonic"]
    )
    return side_ok


def validate_counter_diag(diag, counter_ok, *, require_ok=False):
    """Validate two-sided `counter_diag` against `counter_ok`."""
    require(type(counter_ok) is bool, "counter_ok must be bool")
    require(isinstance(diag, dict), "counter_diag must be an object")
    require(set(diag.keys()) == {"ours", "observed"}, "counter_diag must have ours and observed")
    ours_ok = validate_side_diag(diag["ours"], "ours")
    obs_ok = validate_side_diag(diag["observed"], "observed")
    expected_ok = ours_ok and obs_ok
    require(
        counter_ok is expected_ok,
        f"counter_ok={counter_ok} disagrees with counter_diag (expected {expected_ok})",
    )
    if require_ok:
        require(counter_ok is True, "counter_ok must be True")
    return diag


def analyze_projected_events(events):
    """Compute SideCounterDiag directly on a list of projected replay event dicts.

    Each element is an event mapping `{kind: body}` (or a replay row `{"event": {kind: body}, ...}`).
    """
    effect_slots = 0
    readable_count = 0
    valid_adjacent_pairs = 0
    contiguous_pairs = 0
    skips = []
    non_monotonic_pairs = []
    gap_skips = []
    gap_non_monotonic = []
    unreadable_indices = []

    prev_slot = None
    last_readable = None
    has_prev = False

    for idx, item in enumerate(events):
        ev = item.get("event", item) if isinstance(item, dict) else None
        if not isinstance(ev, dict) or len(ev) != 1:
            continue
        kind, body = next(iter(ev.items()))
        has_field = isinstance(body, dict) and "effect_id" in body
        if kind != "EffectInfo" and not has_field:
            continue
        effect_slots += 1
        val = None
        if isinstance(body, dict):
            raw = body.get("effect_id")
            if type(raw) is int:
                val = raw
        elif isinstance(body, list) and len(body) > 0:
            raw = body[0]
            if type(raw) is int:
                val = raw

        if val is not None:
            readable_count += 1
            if has_prev and prev_slot is not None:
                valid_adjacent_pairs += 1
                delta = val - prev_slot
                if delta == 1:
                    contiguous_pairs += 1
                elif delta > 1:
                    skips.append([prev_slot, val])
                else:
                    non_monotonic_pairs.append([prev_slot, val])
            elif has_prev and prev_slot is None and last_readable is not None:
                delta = val - last_readable
                if delta > 1:
                    gap_skips.append([last_readable, val])
                elif delta <= 0:
                    gap_non_monotonic.append([last_readable, val])
            last_readable = val
            prev_slot = val
        else:
            unreadable_indices.append(idx)
            prev_slot = None
        has_prev = True

    diag = {
        "effect_slots": effect_slots,
        "readable_count": readable_count,
        "valid_adjacent_pairs": valid_adjacent_pairs,
        "contiguous_pairs": contiguous_pairs,
        "skip_count": len(skips),
        "skips": skips,
        "non_monotonic_count": len(non_monotonic_pairs),
        "non_monotonic_pairs": non_monotonic_pairs,
        "gap_skips": gap_skips,
        "gap_non_monotonic": gap_non_monotonic,
        "unreadable_fields": len(unreadable_indices),
        "unreadable_indices": unreadable_indices,
    }
    validate_side_diag(diag, "analyzed")
    return diag


def summarize_jsonl_rows(rows, *, require_diag=False, require_ok=False):
    """Validate and aggregate `counter_diag` across scored JSONL batch rows."""
    stats = Counter()
    for row in rows:
        if "error" in row or row.get("batch", -1) < 0:
            continue
        stats["batches"] += 1
        cok = row.get("counter_ok")
        require(type(cok) is bool, "counter_ok must be bool")
        if cok:
            stats["counter_ok"] += 1
        elif require_ok:
            raise ValueError(f"counter_ok is False on {row.get('file')}#{row.get('batch')}")
        diag = row.get("counter_diag")
        if diag is None:
            require(not require_diag, "missing counter_diag on scored batch row")
            continue
        validate_counter_diag(diag, cok, require_ok=require_ok)
        stats["with_diag"] += 1
        for side in ("ours", "observed"):
            s = diag[side]
            stats[f"{side}_effect_slots"] += s["effect_slots"]
            stats[f"{side}_readable"] += s["readable_count"]
            stats[f"{side}_valid_adjacent_pairs"] += s["valid_adjacent_pairs"]
            stats[f"{side}_contiguous_pairs"] += s["contiguous_pairs"]
            stats[f"{side}_skips"] += s["skip_count"]
            stats[f"{side}_non_monotonic"] += s["non_monotonic_count"]
            stats[f"{side}_unreadable_fields"] += s["unreadable_fields"]
            if s["valid_adjacent_pairs"] == 0:
                stats[f"{side}_zero_pair_batches"] += 1
        if (
            diag["ours"]["valid_adjacent_pairs"] == 0
            or diag["observed"]["valid_adjacent_pairs"] == 0
        ):
            stats["either_zero_pair_batches"] += 1
    return dict(stats)


def audit_snapshot(snapshot_dir):
    """Audit observed EffectInfo counter sequences across all scored windows in a snapshot."""
    snap = Path(snapshot_dir)
    files = sorted(p for p in snap.iterdir() if p.name.isdigit() and p.is_file())
    require(bool(files), f"no numeric replay files found in {snap}")
    stats = Counter()
    by_readable_count = Counter()
    for path in files:
        raw = gzip.decompress(path.read_bytes()).decode("utf-8").splitlines()
        msgs = [parse_json_line(line) for line in raw if line.strip()]
        start = None
        for i, row in enumerate(msgs):
            ev = row["event"]
            kind = next(iter(ev))
            body = ev[kind]
            if kind == "GameStateInfo" and body.get("game_state") == "CalculatingResults":
                start = i
            elif (
                kind == "GameStateInfo"
                and body.get("game_state") == "ExecutingResults"
                and start is not None
            ):
                win = msgs[start : i + 1]
                start = None
                stats["closed_windows"] += 1
                if not any("FunctionPoints" in r["event"] for r in win):
                    stats["empty_windows"] += 1
                    continue
                stats["scored_batches"] += 1
                projected = []
                for r in win:
                    if projected and projected[-1] == r:
                        stats["collapsed_exact_dups"] += 1
                        continue
                    projected.append(r)
                diag = analyze_projected_events(projected)
                by_readable_count[diag["readable_count"]] += 1
                stats["effect_slots"] += diag["effect_slots"]
                stats["readable_count"] += diag["readable_count"]
                stats["valid_adjacent_pairs"] += diag["valid_adjacent_pairs"]
                stats["contiguous_pairs"] += diag["contiguous_pairs"]
                stats["skips"] += diag["skip_count"]
                stats["non_monotonic"] += diag["non_monotonic_count"]
                stats["unreadable_fields"] += diag["unreadable_fields"]
                if diag["valid_adjacent_pairs"] == 0:
                    stats["zero_pair_batches"] += 1
                else:
                    stats["checked_pair_batches"] += 1
    return {
        "files": len(files),
        "stats": dict(stats),
        "by_readable_count": dict(sorted(by_readable_count.items())),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--jsonl", type=Path, help="replay_attrib or batch_conv JSONL output")
    ap.add_argument("--snapshot", type=Path, help="frozen replay snapshot directory")
    ap.add_argument("--require-diag", action="store_true")
    ap.add_argument("--require-ok", action="store_true")
    args = ap.parse_args(argv)
    if not args.jsonl and not args.snapshot:
        ap.error("provide at least one of --jsonl or --snapshot")
    out = {}
    if args.jsonl:
        rows = [
            json.loads(line)
            for line in args.jsonl.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        out["jsonl"] = summarize_jsonl_rows(
            rows, require_diag=args.require_diag, require_ok=args.require_ok
        )
    if args.snapshot:
        out["snapshot"] = audit_snapshot(args.snapshot)
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
