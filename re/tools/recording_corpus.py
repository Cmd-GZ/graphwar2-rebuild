#!/usr/bin/env python3
"""Separate receiver controls, forward predictions, and post hoc compatibility.

Requires the frozen replays and the pinned Linux ELF. JSON inputs come from
replay_attrib --drive fire --policy default --recording and placement_envelope.
The receiver control uses *observed* explosion x and corrected text, and never
participates in the forward scores. See docs/06-verification.md §65.
"""
import argparse
from collections import Counter
import ctypes as ct
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import struct

import bit_exact_attrib as attrib
from event_codec_oracle import REPLAYS
from linux_oracle import ROOT
from removal_replays import read, windows
from replay_function_oracle import Client, Event, HIGH, Ptr, Word, projections

OUT = ROOT / "fixtures/recording_corpus.json"
DEN = 1 << 53


def bits(value):
    return struct.pack("<d", value)


class Native:
    def __init__(self, *, libm231=None):
        self.client = Client(libm231=libm231)
        self.serialize = ct.CFUNCTYPE(None, Ptr, Ptr)(self.client.image.base + 0x504500)

    @lru_cache(maxsize=16384)
    def receive(self, value, *, position_axis=None):
        """Round-trip FunctionPoints.start_x or one PosInfo coordinate."""
        assert position_axis in (None, 0, 1)
        tag = 37 if position_axis is None else 26
        offset = 8 if position_axis is None else 8 + position_axis * 8
        event, vec = Event(), (Word * 3)()
        event[0], event[4] = HIGH + tag, 7
        struct.pack_into("<d", event, offset, value)
        self.serialize(vec, event)
        cap, ptr, length = vec
        assert 0 < length <= cap <= 1024
        raw = ct.string_at(ptr, length)
        self.client.image.dealloc(ptr, cap, 1)
        out = self.client.decode_event(raw, tag)
        return struct.unpack_from("<d", out, offset)[0]

    @lru_cache(maxsize=None)
    def preimages(self, observed, vertical, *, check_position=False):
        """Recheck Rust's ±32 search with a wider window and the native codec."""
        center = round(((observed + 14) / 28 if vertical else (abs(observed) - 1) / 23) * DEN)
        values = {}
        for k in range(max(0, center - 128), min(DEN, center + 129)):
            t = k / DEN
            value = (t + t) * 14 - 14 if vertical else math.copysign(t * 23 + 1, observed)
            received = bits(self.receive(value))
            if check_position:
                pos = bits(self.receive(value, position_axis=int(vertical)))
                assert pos == received
            if received == bits(observed):
                key = bits(value)
                count = values[key][1] if key in values else 0
                values[key] = value, count + 1
        return tuple(values.values())

    def candidates(self, observed, vertical):
        return tuple(value for value, _ in self.preimages(observed, vertical))

    def counts(self, x, y):
        return [len(self.candidates(x, False)), len(self.candidates(y, True))]

    def clip(self, team, mode, info, sid, x, y, end):
        """Original 0x3e2830. Supply already received coordinates exactly once."""
        for raw, tag in ((team, 24), (mode, 46), (info, 35)):
            self.client.send(self.client.decode_event(raw, tag))
        assert self.client.points(sid) is None
        event = Event()
        event[0], event[4] = HIGH + 37, sid
        struct.pack_into("<ddd", event, 8, x, y, end)
        self.client.send(event)
        raw = self.client.points(sid)
        assert raw
        return len(raw) // 16, struct.unpack_from("<d", raw, len(raw) - 16)[0]


def checked_files():
    guard = json.loads((ROOT / "fixtures/guardrails.json").read_text())
    if attrib.check_corpus(guard, REPLAYS):
        raise ValueError("snapshot digest mismatch")
    return sorted(p for p in REPLAYS.iterdir() if p.name.isdigit())


def keyed(path, key):
    rows = {}
    for line in path.read_text().splitlines():
        row = json.loads(line)
        if "error" in row:
            if row["file"] not in ("SHA256SUMS", "MANIFEST.tsv") and row["error"] != "没有结算批":
                raise ValueError(row)
            continue
        index = key(row)
        if index in rows:
            raise ValueError(f"duplicate row {index}")
        rows[index] = row
    return rows


def verdicts(row):
    return {"server": row, **{k: row["recording"][k] for k in ("decoded", "recorded", "placement")}}


def analyze(path_json, path_envelope):
    files = checked_files()
    records = keyed(path_json, lambda r: (r["file"], r["batch"]))
    bounds = keyed(path_envelope, lambda r: r["file"])
    native = Native()
    receiver = Counter()
    coverage = Counter()
    choices = Counter()
    scores = {key: Counter() for key in ("server", "decoded", "recorded", "placement")}
    identity = hashlib.sha256()
    unexplained = []
    single_misses = []
    for path in files:
        events = list(read(path))
        projected = {p[0]: (t[1], m[1], h[1], sid) for t, m, h, p, sid, _ in projections(path)}
        if not projected:
            continue
        # One capture ends at SynchronizingResults. The three guard axes
        # require an ExecutingResults boundary for a settled batch.
        completed = {n for a, b, _ in windows(events) for n in range(a, b) if n in projected}
        receiver["unsettled_shots"] += len(projected) - len(completed)
        projected = {n: projected[n] for n in completed}
        if not projected:
            continue
        envelope = bounds.pop(path.name)
        variants = envelope["variants"]
        assert variants > 0 and envelope["shots"] == len(projected)
        coverage["files"] += 1
        coverage["assignments"] += variants
        coverage["simulated_shots"] += variants * len(projected)
        joint, ordered = envelope["joint"]
        assert 0 <= ordered <= joint <= variants
        coverage["compatible_files"] += bool(joint)
        coverage["universal_files"] += joint == variants
        coverage["compatible_order_files"] += bool(ordered)
        if not joint:
            unexplained.append(path.name)
        positions = {}
        cursor, batch_count = 0, 0
        for i, (start, stop, _) in enumerate(windows(events)):
            for _, kind, data in events[cursor:start]:
                if kind == "PosInfo":
                    positions[data["entity_id"]] = (data["pos_x"], data["pos_y"])
                    receiver["position_events"] += 1
                elif kind == "EntityRemoved":
                    positions.pop(data["entity_id"], None)
            if i == 0:
                assert math.prod(math.prod(native.counts(*xy)) for xy in positions.values()) == variants
            cursor = start
            ends = [(n, d) for n, (_, k, d) in enumerate(events[start:stop], start) if k == "FunctionPoints"]
            if not ends:
                continue
            impacts = [d for _, k, d in events[start:stop]
                       if k == "EffectInfo" and d["effect_type"] == "ExplosionEffect"]
            assert envelope["batch"][batch_count] == i
            content, order = envelope["counts"][batch_count]
            batch_count += 1
            assert joint <= content <= variants and ordered <= order <= content
            coverage["batches"] += 1
            coverage["compatible_batches"] += bool(content)
            coverage["universal_batches"] += content == variants
            coverage["compatible_order_batches"] += bool(order)
            row = records.pop((path.name, i))
            assert row["shots"] == len(ends) and not row["invalid"]
            expected, different, significant = [], False, False
            for (n, data), impact in zip(ends, impacts, strict=True):
                team, mode, info, sid = projected.pop(n)
                x, y, end = (data[k] for k in ("start_x", "start_y", "end_x"))
                assert sid == data["owner_id"] == row["owners"][len(expected)]
                assert tuple(map(bits, positions[sid])) == (bits(x), bits(y))
                counts = native.counts(x, y)
                expected.append(counts)
                choices[f"{counts[0]}x{counts[1]}"] += 1
                ex = impact["pos_x"]
                size, last = native.clip(team, mode, info, sid, x, y, ex)
                assert bits(last) == bits(end), (path.name, i, sid, last, end)
                receiver["clipped_shots"] += 1
                receiver["points"] += size
                receiver["different_shots"] += bits(end) != bits(ex)
                different |= bits(end) != bits(ex)
                significant |= abs(end - ex) > 1e-9
            receiver["different_batches"] += different
            receiver["larger_than_1e-9_batches"] += significant
            if len(ends) == 1:
                receiver["different_single_batches"] += different
            assert row["recording"]["candidates"] == expected
            single = all(pair == [1, 1] for pair in expected)
            coverage["single_shooter_batches"] += single
            result = [path.name, i, variants, content, order, joint, ordered, expected]
            for label, v in verdicts(row).items():
                flags = [v[key] for key in ("content_ok", "order_ok", "kind_seq_ok", "counter_ok")]
                assert all(isinstance(flag, bool) for flag in flags) and flags[1] <= flags[0] <= flags[2]
                if "counter_diag" in v:
                    import r03_counter_audit as counter_audit

                    counter_audit.validate_counter_diag(v["counter_diag"], v["counter_ok"])
                for key, flag in zip(("content", "order", "kind", "counter"), flags):
                    scores[label][key] += flag
                result.append(flags)
            identity.update(json.dumps(result, separators=(",", ":")).encode() + b"\n")
            if single and not row["recording"]["placement"]["content_ok"]:
                single_misses.append([path.name, i])
        assert not projected and batch_count == len(envelope["batch"]) == len(envelope["counts"])
    assert not records and not bounds
    return dict(native_linux=receiver, shooter_preimages=choices, forward=scores, compatibility=coverage,
                incompatible_files=unexplained, single_shooter_misses=single_misses,
                verdict_sha256=identity.hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path, required=True)
    parser.add_argument("--envelope", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    args = parser.parse_args()
    summary = analyze(args.json, args.envelope)
    content = json.dumps(summary, indent=2, sort_keys=True) + "\n"
    if args.write:
        OUT.write_text(content)
    elif content != OUT.read_text():
        raise SystemExit(f"mismatch in {OUT.name}\n{content}")
    print(f"{OUT.name} matches", {k: v["content"] for k, v in summary["forward"].items()},
          summary["compatibility"]["compatible_files"], "compatible files")


if __name__ == "__main__":
    main()
