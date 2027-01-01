#!/usr/bin/env python3
"""Check spectator selection with an unmodified frozen replay, varying only the empty turn map's keys.

Call the actual replay and input methods on Linux. Keep paused-checkpoint
samples separate from diagnostic event cuts and stale UI text. Godot calls
are intercepted. Deferred callbacks, raster output and real process entropy
are not part of this comparison.
"""

import argparse
import gc
import gzip
from hashlib import sha256
import json
from pathlib import Path
import struct

from eval_oracle import linux_math_symbol
from input_signal_lifetime import Input, Player, Q, registrations
from input_turn_transitions import Frames, instruction, selection, trace
from player_machine import DX
from linux_oracle import REF_DIR, SHA256, _require as check
from replay_openings import turn_texts

REPLAY = REF_DIR / "replays/gw2-replays-snapshot/replays/1783413739"
PIN = "5ec7233c790be737122abd942553815d98254c2353ec2accd05a49011d749cb3"
CHECKPOINTS = (510842, 510992, 511070, 511121)
PAIRS = ((114, 122), (125, 125), (128, 128), (128, 130))
CUTS = (81, 91, 92, 94, 95, 97, 98, 99, 100, 102, 104, 105, 106, 114)
A, B = 180469, 180454
ORDERS = {1: (A, B), 2: (B, A)}


def source():
    data = REPLAY.read_bytes()
    check(sha256(data).hexdigest() == PIN, "frozen replay digest")
    events, turns, owners, texts = [], [], {}, {}
    expected = {}
    mode = []
    for n, line in enumerate(gzip.decompress(data).splitlines(), 1):
        row = json.loads(line)
        tick = row["tick"]
        pre, suf = b'{"event":', b',"tick":' + str(tick).encode() + b"}"
        check(line.startswith(pre) and line.endswith(suf), ("row wrapper", n))
        raw = line[len(pre) : -len(suf)]
        check(json.loads(raw) == row["event"], ("raw event", n))
        events.append((tick, raw))
        ((kind, fields),) = row["event"].items()
        check(kind not in ("NewConnection", "EntityRemoved"), ("unexpected membership", n))
        if kind == "TurnInfo":
            turns.append((n, fields["soldier_id"], fields["player_id"]))
        elif kind == "TurnModeInfo":
            mode.append((n, fields["turn_mode"]))
        elif kind == "SoldierInfo":
            owners[fields["soldier_id"]] = fields["player_id"]
        elif kind == "FunctionInfo":
            texts[fields["owner_id"]] = fields["function"]
        if n in CUTS or n >= 114:
            expected[n] = {sid: texts[sid] for _, sid, pid in turns if owners.get(sid) == pid}
            check(set(expected[n]) == {A, B}, ("owners", n))
    check(mode == [(42, "SimultaneousTurns")])
    check(len(events) == 130 and [(n, sid) for n, sid, _ in turns] == [(34, A), (35, B)])
    check(all(x <= y for (x, _), (y, _) in zip(events, events[1:])), "tick order")
    check([i for i in CUTS if expected[i][B] == expected[114][B]] == [106, 114])
    check([i for i in CUTS if expected[i][A] == expected[114][A]] == [102, 104, 105, 106, 114])
    check(all(expected[i] == expected[114] for i in range(114, 131)), "post-load text")
    check(len(set(expected[114].values())) == 2, "indistinguishable texts")
    hashes = {k: sha256(v.encode()).hexdigest() for k, v in expected[122].items()}
    check(hashes == turn_texts(REPLAY), "opening projection")
    return events, expected


class Spectator(Input):
    def prepare(self, *args):
        self.run("open")

    def remote_event(self, key, **kwargs):
        # Skip Input.__init__'s two synthetic events, just as prepare skips
        # the synthetic connection and turn. Only the replay supplies state.
        check(key in ("SoldierInfo", "GameStateInfo"), key)


def run(tables, path, seed, cuts, rows, expected):
    if path is None:
        m = Spectator(tables)
        m.bind_function_math()
        m.wq(m.editor + 0x58, 0)
        call = m.invoke_sparse
        call(0x3D3630, m.client + 8)
    else:
        m = Player(path)
        for name in ("sin", "cos"):
            m.rounding[name] = linux_math_symbol(m.libm, name)
        call = m.invoke
    m.text = ""
    frames = Frames(m, "cuts" if cuts else "checkpoints")
    callers = []
    if path is None:
        for pc in (0x4FDB9C, 0x4FDC25):  # spectator, local new turn
            trace(
                m,
                pc,
                lambda u, pc=pc: callers.append((pc, u.reg_read(DX) & 0xFFFFFFFF, selection(m))),
            )
    table = m.rq(m.refs["turn"] + 48)
    check(not m.rq(table + 88) and not m.u32(table + 16), "turn table in use")
    keys = Q(seed, 78901)
    m.wr(table + 96, keys)
    rp, client = m.backend, m.client
    check(client == rp + 0x1E0 and not m.rq(rp + 32), "replay slot")
    check(not m.rq(m.queue + 48) and not m.rq(m.queue + 72), "opening events")
    vec, size = m.alloc(24), len(rows) * 80
    buf = m.alloc(size) if path is None else m.new(size, 8)
    m.wr(vec, Q(len(rows), buf, len(rows)))
    decode = instruction(m, 0x5041B0, "::GraphwarEvent>::deserialize")
    for i, (tick, raw) in enumerate(rows):
        payload, dst = m.alloc(len(raw)), buf + 80 * i
        m.wr(payload, raw)
        call(decode, dst, payload, len(raw))
        check(0 <= m.rq(dst) - (1 << 63) < 74, ("event decode", i + 1))
        m.wr(dst + 72, struct.pack("<I", tick))

    def invoke(pc, name, *args):
        return call(instruction(m, pc, "::GraphwarReplayPlayer>::" + name), rp, *args)

    invoke(0x3D6D70, "new", vec)
    check(m.rq(rp + 56) == 4 and m.rd(m.rq(rp + 48), 16) == struct.pack("<4I", *CHECKPOINTS))
    gsm = m.refs["state"] + 24

    def step(label, tick, n):
        check(m.u32(rp + 88) == tick and m.rq(rp + 8) + 1 == n, ("cursor", label))
        check(not m.rq(m.queue + 48) and not m.rq(m.queue + 72), ("pending", label))
        check(m.rq(table + 88) == 2 and m.rd(table + 96, 16) == keys, ("turn map", label))
        state = 2 if n < 109 else 4 if n < 122 else 5 if n < 130 else 6
        check(m.rd(gsm + 288, 1) == bytes([state]), ("game state", label))
        if not cuts:
            check(invoke(0x3D7630, "is_paused", client) & 255 == 1, ("not paused", label))
        callers.clear()
        order = frames.step(label, int(n == 130), (A, B), set(), expected[n], state == 2)
        check(order == ORDERS[seed], ("unexpected vector", seed, order))
        target = order[-1]
        check(selection(m) == (target, None) and frames.editable is False, ("spectator", label))
        if path is None:
            check(callers == [(0x4FDB9C, target, (target, None))], ("caller", label, callers))
        ops = [op for op, _ in frames.timeline]
        check([op[1] for op in ops if op[0] == "query"] == [target], ("read", label))
        check(m.text == expected[n][target], ("text", label))

    if cuts:
        # Expose intermediate drafts by stopping before each new source tick.
        start = 0
        for n in CUTS:
            stop = rows[n][0]
            check(rows[n - 1][0] < stop, ("split tick", n))
            invoke(0x3D61A0, "inject_events", start, stop, client)
            step(f"cut-{n}", stop, n)
            start = n
    else:
        for i, (tick, (before, after)) in enumerate(zip(CHECKPOINTS, PAIRS, strict=True)):
            invoke(0x3D68B0, "go_to_next_checkpoint", client)
            step(f"before-{i}", tick, before)
            # Repeat the paused frame at the first checkpoint.
            for j in range(2 if i == 0 else 1):
                invoke(0x3D7380, "process", client)
                call(instruction(m, 0x3D3630, "::GraphwarEventHandler>::process_events"), client + 8)
                step(f"at-{i}-{j}", tick, after)
            if i == 0:
                # Simulate a stale editor without changing any guest manager.
                m.text = expected[after][ORDERS[seed][0]]
                step("stale-text-control", tick, after)
    return frames.rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    check(sha256((REF_DIR / "game/libgraphwarrust.so").read_bytes()).hexdigest() == SHA256)
    check(sha256(args.player.read_bytes()).hexdigest() != SHA256, "reference supplied as player")
    rows, expected = source()
    tables = registrations()
    for seed, vector in ORDERS.items():
        print("turn keys", (seed, 78901), "vector", vector, "selected", vector[-1])
        for cuts in (False, True):
            original = run(tables, None, seed, cuts, rows, expected)
            gc.collect()
            player = run(tables, args.player, seed, cuts, rows, expected)
            gc.collect()
            check(len(original) == (len(CUTS) if cuts else 10))
            for x, y in zip(original, player, strict=True):
                check(x == y, ("trace difference", seed, x["frame"]))
                if args.trace:
                    print(
                        x["frame"],
                        x["writes"],
                        "formula SHA-256",
                        sha256(x["text"].encode()).hexdigest(),
                    )
    print("PASS 18 paired checkpoint samples, 28 diagnostic prefix samples, 2 stale text controls")


if __name__ == "__main__":
    main()
