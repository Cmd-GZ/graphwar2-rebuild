#!/usr/bin/env python3
"""C-13. Can opening PosInfo literals distinguish synthetic placements?

Compare synthetic native sender bytes with the original Linux receiver and
recorder, then with unmodified frozen event slices. Use only the prefix before
the first CalculatingResults. Do not infer the actual sender or RNG draws.
"""

import argparse
from collections import Counter
import ctypes as ct
from itertools import islice, product
import json
import math
from pathlib import Path
import struct

from event_codec_oracle import replay
from game_recorder_oracle import Recorder
from level_generator_oracle import Oracle
import prefire_corpus as pc
from prefire_history import snapshot
from prefire_native import generated
from recording_corpus import Native
from replay_function_oracle import Event, HIGH, Word

OUT = pc.ROOT / "fixtures/prefire_positions.json"
RADIUS = pc.as_u64(0.5)


def tokens(raw):
    pos = json.loads(raw, parse_float=str, parse_int=str)["PosInfo"]
    return pos["pos_x"], pos["pos_y"]


def histories(path, stop):
    """Keep original bytes, respecting removals and file order."""
    rows = {}
    for raw in islice(replay(path), stop):
        event = json.loads(raw)
        if "PosInfo" in event:
            rows.setdefault(event["PosInfo"]["entity_id"], []).append(raw)
        elif "EntityRemoved" in event:
            rows.pop(event["EntityRemoved"]["entity_id"], None)
    return rows


def encode(native, event):
    buf = (Word * 3)()
    native.serialize(buf, event)
    cap, ptr, size = buf
    assert 0 < size <= cap <= 1024
    try:
        return ct.string_at(ptr, size)
    finally:
        native.client.image.dealloc(ptr, cap, 1)


def transfer(native, sid, xy):
    """Synthetic PosInfo via Linux 0x504500, 0x5041b0 and 0x504500."""
    event = Event()
    event[0], event[4] = HIGH + 26, sid
    struct.pack_into("<QQQ", event, 8, *xy, RADIUS)
    body = encode(native, event)
    assert tuple(pc.as_u64(float(t)) for t in tokens(body)) == xy
    received = native.client.decode_event(body, 26)
    x, y, radius, owner = struct.unpack_from("<QQQI", received, 8)
    assert owner == sid and radius == RADIUS
    return body, (x, y), encode(native, received)


def record(packets):
    """Independently decode and send via the original event bus and gzip writer."""
    recorder = Recorder()
    for start in range(0, len(packets), 128):
        group = packets[start : start + 128]
        for body, _ in group:
            recorder.record("event", 1, body.decode())
        lines = recorder.record("root_a")["plain"].splitlines()
        actual = [s.encode() for s in lines if "PosInfo" in json.loads(s)["event"]]
        # Tick 1 belongs only to the synthetic recording. Compare event
        # slices from the frozen files without parsing or rendering floats.
        assert actual == [b'{"event":' + raw + b',"tick":1}' for _, raw in group]


def control(native, axes, dim):
    """Change one 53-bit draw by one step beyond the last supported word."""
    support = [generated(axis, i) for i, axis in enumerate(axes)]
    pair = [min(words) for words in support]
    pair[dim] = max(support[dim])
    observed = tuple(axis[0] for axis in axes)
    right = int(not (observed[0] >> 63))
    rows = []
    for delta in (0, 1):
        draws = pair.copy()
        draws[dim] += delta << 11
        assert draws[dim] < 1 << 64
        result = Oracle().place("control", right, [draws])
        assert not result["gave_up"]
        ((tag, sid, x, y, radius),) = result["events"]
        assert (tag, radius) == (26, RADIUS)
        if not delta:
            assert (x, y) == tuple(s[k] for s, k in zip(support, draws))
        body, received, restored = transfer(native, sid, (x, y))
        assert [i for i in range(2) if received[i] != observed[i]] == ([dim] if delta else [])
        rows.append((body, restored))
    for a, b in zip(*rows):
        assert [i for i in range(2) if tokens(a)[i] != tokens(b)[i]] == [dim]
    return rows


def analyze(binary):
    files = snapshot()
    jobs = []
    for path in files:
        first = next(pc.project(pc.read(path)), None)
        if first is not None:
            stop, request = first
            jobs.append((path, stop, request))
    profiles = pc.invoke(binary, "--predict", (req for _, _, req in jobs))
    native = Native()
    packets, controls = [], {}
    counts = Counter(
        files=len(files), openings=len(jobs), no_opening=len(files) - len(jobs), alternate_spellings=0
    )
    axes = Counter()
    for (path, stop, request), profile in zip(jobs, profiles, strict=True):
        positions, _, _ = pc.verify_profile(native, request["open"], profile, axes)
        raw = histories(path, stop)
        assert raw.keys() == positions.keys()
        for sid, pair in profile:
            final = raw[sid][-1]
            observed = tuple(axis[0] for axis in pair)
            assert tuple(pc.as_u64(float(t)) for t in tokens(final)) == observed
            choices = []
            for dim, (received, options, _) in enumerate(pair):
                choices.append([v for v, _ in options])
                if len(options) > 1:
                    assert len(options) == 2
                    counts["ambiguous_" + "xy"[dim]] += 1
                    same = [t[dim] for t in map(tokens, raw[sid]) if pc.as_u64(float(t[dim])) == received]
                    counts["repeated_axes"] += len(same) > 1
                    counts["alternate_spellings"] += len(set(same)) > 1
                    if len(pair[1 - dim][1]) == 1:
                        controls.setdefault(dim, pair)
            sent, reencoded = set(), set()
            for xy in product(*choices):
                body, received, restored = transfer(native, sid, xy)
                assert received == observed
                sent.add(tokens(body))
                reencoded.add(restored)
                counts["sender_bytes_different_from_replay"] += body != final
                packets.append((body, final))
            variants = math.prod(map(len, choices))
            assert len(sent) == variants and reencoded == {final}
            counts["two_ambiguous_axes"] += variants == 4
            counts["separable_then_collapsed_entities"] += len(sent) > len(reencoded)
    baseline = json.loads(pc.OUT.read_bytes())
    for key in ("files", "openings"):
        assert counts[key] == baseline["corpus"][key]
    assert axes == baseline["initial_coordinates"]
    counts["recorded_variants"] = len(packets)
    assert counts["ambiguous_x"] + counts["ambiguous_y"] == axes["ambiguous"]
    assert counts["separable_then_collapsed_entities"] + counts["two_ambiguous_axes"] == axes["ambiguous"]
    assert set(controls) == {0, 1}
    for dim in (0, 1):
        packets.extend(control(native, controls[dim], dim))
    record(packets)
    return dict(corpus=counts, initial_coordinates=axes, negative_controls=["x", "y"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="compiled prefire example")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires Python assertions")
    content = json.dumps(analyze(args.binary.resolve()), indent=2, sort_keys=True) + "\n"
    if args.write:
        OUT.write_text(content)
    elif args.check and OUT.read_text() != content:
        raise SystemExit(f"mismatch in {OUT.name}\n{content}")
    print(content, end="")


if __name__ == "__main__":
    main()
