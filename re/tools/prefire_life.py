"""Reproduce 1783428358's extra LifeInfo under controlled delivery times.

Drive each candidate through an original Linux room. Deliver the selected
event stream to real Linux clients with Guest/Unicorn I/O. Grade against
the normalized historical suffix only after all eight experiments finish.
This is a compatibility witness with a post hoc schedule, not a prediction.
"""

import argparse
import gc
import gzip
import json
import os
import re
from hashlib import sha256
from pathlib import Path
from struct import pack

from function_fire_batches import install
from game_client_oracle import DI, DX, SI, SP
from linux_oracle import LinuxOracle
from player_machine import player_elf_machines
from prefire_continuous import StreamRoom, plan, sender
from prefire_math import HOST_SHA, IMPORTS, TWO, Math, frame, ph, team
from result_authority import frames
from room_recorder_pair import RecorderPeer
from result_authority_player import OriginalPeer, subscriber_maps
from room_recorder_pair import files
from unicorn import UC_HOOK_CODE
from unicorn import x86_const as x


def kind(w):
    (a,) = w
    return a


class Room(StreamRoom):
    """Keep three more tags than the regular six-field experiment."""

    def __init__(self, lib, right, ode, wall, height, start):
        # Arrange for the original request and confirmation phases to span
        # 33 ticks. As in the continuous experiment, activation lands at 160.
        assert start == 100
        super().__init__(lib, right, ode, wall, height, start - 33)
        self.times = []

    def turn_cycle(self, right, text, timeout=None):
        assert right and text is not None and timeout is None
        self.client_request(12, 34, self.string(text) + pack("<I", 73))
        self.client_request(12, 32, pack("<I", 73))
        assert self.steps[-1]["after"]["sync"]
        for now in range(68, 101):
            self.advance(now)
        assert self.steps[-1]["after"]["sync"]
        self.finish_cycle(12)
        assert self.times == [67] * 6 + [100] * 7 + [196, 273, 349, 349], self.times

    def record(self, event, stream, conn=None):
        start = len(self.chunk) if hasattr(self, "chunk") else None
        super().record(event, stream, conn)
        if not stream or start is None:
            return
        # Each emitted message has been serialized by 0x504500. Preserve
        # the original wire bytes (including decimal spellings) and order.
        previous = self.chunk[start:]
        exposed = {"LifeQueuedDeath", "FunctionFire", "FunctionInfo"}
        bodies = self.sent[-len(stream) :]
        self.chunk[start:] = [
            b for b, m in zip(bodies, stream, strict=True) if b in previous or kind(m) in exposed
        ]
        assert [b for b in self.chunk[start:] if b in previous] == previous
        self.times.extend([self.u32(self.tick + 64)] * (len(self.chunk) - start))
        for k in stream:
            if kind(k) == "LifeInfo" and not k["LifeInfo"]["alive"]:
                assert (self.u32(self.tick + 64), k["LifeInfo"]["entity_id"]) in (
                    (196, 71),
                    (273, 72),
                )


def framed(b):
    return len(b).to_bytes(2, "big") + b


def setup(obstacles):
    rows = [frame("NewConnection", connection_id=90), frame("GameStateInfo", game_state="Setup")]
    for sid in (71, 72, 74, 75):
        rows.extend(
            [
                frame("SoldierInfo", soldier_id=sid, player_id=70 if sid < 74 else 73),
                team(1 if sid < 74 else 2, sid),
                frame("LifeInfo", entity_id=sid, alive=True),
            ]
        )
    rows.extend(
        [
            frame("FunctionModeInfo", function_mode="DiffEqFunction"),
            frame("TimeModeInfo", time_mode="Timer2m"),
        ]
    )
    return b"".join(rows + list(map(framed, obstacles)))


def delivery(packets, first, second):
    terrain, emitted = packets
    payload = list(map(json.loads, emitted))
    assert list(map(kind, payload)) == [
        "FunctionInfo",
        "FunctionFire",
        "GameStateInfo",
        "FunctionInfo",
        "FunctionPoints",
        "GameStateInfo",
        "LifeQueuedDeath",
        "EffectInfo",
        "LifeQueuedDeath",
        "EffectInfo",
        "FunctionActive",
        "EffectInfo",
        "GameStateInfo",
        "LifeInfo",
        "LifeInfo",
        "TurnCountInfo",
        "GameStateInfo",
    ]
    assert [p["LifeQueuedDeath"] for p in payload if "LifeQueuedDeath" in p] == [
        dict(entity_id=71, tick=196),
        dict(entity_id=72, tick=273),
    ]
    assert [p["LifeInfo"] for p in payload if "LifeInfo" in p] == [
        dict(entity_id=71, alive=False),
        dict(entity_id=72, alive=False),
    ]
    assert payload[10]["FunctionActive"]["active_tick"] == 160
    times = {
        3: setup(terrain),
        66: b"".join(map(framed, emitted[:6])),
        99: b"".join(map(framed, emitted[6:13])),
        196 + first: framed(emitted[13]),
        273 + second: framed(emitted[14]),
        350: b"".join(map(framed, emitted[15:])),
    }
    assert b"".join(times[t] for t in sorted(times) if t != 3) == b"".join(map(framed, emitted))
    return times


def watch(vm, path):
    calls, suppressed = [], []
    if path:
        pc = vm.pick("::GraphwarLifeManager>::set_alive")
        assert pc not in vm.hooks
    else:
        pc = 0x454B40
        assert all(
            a not in vm.hook_funcs for a in [pc, 0x3E2830, 0x454020, 0x453DE0, 0x3D4FA0, 0x3D5740]
        )

        def compare(uc, *_):
            # JZ after the entity-ID comparison in the pending-death scan.
            if uc.reg_read(x.UC_X86_REG_EFLAGS) & 0x40:
                suppressed.append((vm.u32(vm.tick + 64), uc.reg_read(x.UC_X86_REG_EBP)))

        vm.uc.hook_add(UC_HOOK_CODE, compare, begin=0x3E39A4, end=0x3E39A4)

    def observe(uc, *_):
        sid = uc.reg_read(SI) & 0xFFFFFFFF
        if not (uc.reg_read(DX) & 0xFF):
            calls.append((vm.u32(vm.tick + 64), sid, vm.rq(uc.reg_read(SP))))

    vm.uc.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)
    return calls, suppressed


def receive(path, seed, when):
    gc.collect()
    if path:
        m = RecorderPeer(path, seed)
        m.pc, m.remote_pc = m.next_tick, m.remote

        def observe(u, *_):
            m.incoming.append(m.rd(u.reg_read(DI), 72))

        m.uc.hook_add(UC_HOOK_CODE, observe, begin=m.remote, end=m.remote)
    else:
        m = OriginalPeer(seed)
        m.pc, m.remote_pc = 0x518240, 0x3E2830
        m.invoke = m.invoke_sparse
    rec, cb, _ = install(m, path)
    output, counts = files(m, path, rec)
    calls, suppressed = watch(m, path)
    m.uc.ctl_flush_tb()
    if not path:
        assert cb == 0x3D4FA0
    reg = m.rq(m.client + 64)
    before = subscriber_maps(m)[0]
    assert before[0] == (seed + 4, 45678)
    (tick,) = [e for e in LinuxOracle.buckets(m, m.handler + 8, 56) if m.rq(e) == 0]
    life = m.managers[11] if path else m.registry[10][3] + 24
    owners = {m.conn: 3, life: 50}
    subs = []
    for slot in LinuxOracle.buckets(m, tick + 8, 24):
        receiver = m.rq(m.rq(slot + 8)) + 24
        if receiver in owners:
            assert m.u32(slot) == owners[receiver]
            subs.append(m.u32(slot))
    assert subs == ([3, 50] if seed == 77 else [50, 3])
    print("tick", before[0], subs)
    received = []
    queued = []
    acks = []
    traces = []
    for t in range(3, 351):
        data = when.get(t, b"")
        row = m.step_wire(data, None) if path else m.step(data=data)
        assert row["tick"] == t and row["connected"] and row["id"] == 90
        assert m.rq(m.client + 64) == reg and m.rq(reg + 48) == 23 and m.rq(rec - 8) == 0
        assert list(map(kind, row["remote"])) == list(map(kind, frames(data)))
        for event in row["remote"]:
            if "LifeInfo" in event and not event["LifeInfo"]["alive"]:
                received.append((t, event["LifeInfo"]["entity_id"]))
        for item in frames(bytes.fromhex(row["writes"])):
            if "FunctionsCalculated" in item:
                acks.append(t)
        for event in row["events"]:
            if "LifeQueuedDeath" in event:
                v = event["LifeQueuedDeath"]
                queued.append((t, v["entity_id"], v["tick"]))
            if "LifeInfo" in event and not event["LifeInfo"]["alive"]:
                traces.append((t, event["LifeInfo"]["entity_id"]))
        if t < 350:
            assert not output
    assert received == [
        (t, d["LifeInfo"]["entity_id"])
        for t in sorted(when)
        for d in frames(when[t])
        if "LifeInfo" in d and not d["LifeInfo"]["alive"]
    ]
    assert queued == [(99, 71, 196), (99, 72, 273)] and acks == [66], (queued, acks)
    assert before == subscriber_maps(m)[0]
    (saved,) = output
    recorded = [json.loads(line) for line in gzip.decompress(saved).splitlines()]
    assert counts == [len(recorded)]
    assert not any("LifeQueuedDeath" in v["event"] for v in recorded)
    deaths = [
        (v["tick"], v["event"]["LifeInfo"]["entity_id"])
        for v in recorded
        if "LifeInfo" in v["event"] and not v["event"]["LifeInfo"]["alive"]
    ]
    print(
        "deaths",
        [(t, s, hex(c)) for t, s, c in calls],
        "events",
        len(recorded),
        "gzip",
        len(saved),
        sha256(saved).hexdigest()[:12],
    )
    assert [(t, s) for t, s, _ in calls] == traces == deaths
    if not path:
        accepted = [(t, s) for t, s, pc in calls if pc == 0x3E443A]
        assert sorted(accepted + suppressed) == received
        print("pending hits", suppressed)
    return saved, calls, before


def normalize(raw, ids):
    # Replace only typed numeric fields outside JSON strings. Leave every
    # decimal token, expression, key order, and separator byte unmodified.
    lines = gzip.decompress(raw).split(b"\n")
    assert lines.pop() == b""
    docs = [json.loads(r) for r in lines]
    (i,) = [
        j
        for j, d in enumerate(docs)
        if d["event"].get("GameStateInfo", {}).get("game_state") == "CalculatingResults"
    ]
    start = i - 2
    docs = docs[start:]
    assert [kind(d["event"]) for d in docs[:3]] == ["FunctionInfo", "FunctionFire", "GameStateInfo"]
    assert docs[-1]["event"] == {"GameStateInfo": {"game_state": "EndingGame"}}
    (base,) = [
        v["event"]["FunctionActive"]["active_tick"] for v in docs if "FunctionActive" in v["event"]
    ]
    fx = [v["event"]["EffectInfo"]["effect_id"] for v in docs if "EffectInfo" in v["event"]]
    assert fx == list(range(fx[0], fx[0] + 3))

    def field(match):
        key, val = match.groups()
        if key is None:
            return match[0]
        number = int(val)
        if key in (b"tick", b"active_tick", b"start_tick"):
            number -= base
        elif key == b"effect_id":
            number -= fx[0]
        else:
            number = ids[number]
        return b'"' + key + b'":' + str(number).encode()

    token = re.compile(
        rb'"(tick|active_tick|start_tick|owner_id|entity_id|soldier_id|effect_id)":([0-9]+)|"(?:[^"\\]|\\.)*"'
    )
    raw_tail = tuple(token.sub(field, line) for line in lines[start:])
    return raw_tail, start


# Relative to each death deadline, not to the room's clock. At default
# assembly all clients are one tick behind the room at zero wire delay.
# Varying delivery times here is explicitly a post hoc experiment.
CASES = (
    # entropy, arrival offsets, expected local/remote publish order
    (2, -1, 0, "LLR"),
    (77, -1, 0, "LL"),
    (2, -1, -1, "LL"),
    (2, 0, -1, "LRL"),
    (77, -1, 1, "LLR"),
    (3, -1, 0, "LLR"),
)


def compare(paths, packets, n):
    plans = CASES if n == 0 else CASES[:2]
    # All schedules preserve the entire room payload and packet order.
    # Only the two delivery times and the client entropy vary between runs.
    wire = None
    outcomes = []
    sites = {}
    for seed, first, second, label in plans:
        when = delivery(packets, first, second)
        stream = b"".join(when[t] for t in sorted(when))
        if wire is None:
            wire = stream
        assert stream == wire
        print("case", n, seed, first, second, label)
        ref = None
        wanted = [(196, 71)]
        if label == "LRL":
            wanted.append((196, 71))
        wanted.append((273, 72))
        if label == "LLR":
            wanted.append((273 + second, 72))
        for path in [None, *paths]:
            blob, calls, subs = receive(path, seed, when)
            assert [(t, sid) for t, sid, _ in calls] == wanted
            if path is None:
                ref = blob, subs
                assert [pc for _, _, pc in calls] == [
                    {"L": 0x4540AF, "R": 0x3E443A}[c] for c in label
                ]
            else:
                assert ref == (blob, subs)
            pcs = sites.setdefault(path, {})
            for (_, _, pc), k in zip(calls, label, strict=True):
                assert pcs.setdefault(k, pc) == pc
            assert pcs["L"] != pcs["R"]
        outcomes.append((seed, first, second, ref[0]))
    return outcomes


def grade(outcomes, ids):
    expected, start = normalize((ph.SNAPSHOT / TWO[0]).read_bytes(), ids)
    assert start == 94 and len(expected) == 16 and expected[12] == expected[13]
    print("stored suffix", start, len(expected), sha256(b"\n".join(expected)).hexdigest())
    for n, schedule in enumerate(outcomes):
        for seed, first, second, blob in schedule:
            tail, i = normalize(blob, {sid: sid for sid in ids.values()})
            assert i == 32
            matches = tail == expected
            assert matches == ((seed, first, second) in {(2, -1, 0), (3, -1, 0)})
            if second == 1:  # only the duplicate's outer tick moved
                assert [
                    j for j, (a, b) in enumerate(zip(tail, expected, strict=True)) if a != b
                ] == [13]
                assert json.loads(tail[13])["event"] == json.loads(expected[13])["event"]
                assert json.loads(tail[13])["tick"] == json.loads(expected[13])["tick"] + 1
            if (second == -1 and first == -1) or (seed == 77 and second == 0):
                assert tail == expected[:13] + expected[14:]
            if first == 0:
                assert tail == expected[:11] + (expected[11],) + expected[11:13] + expected[14:]
            print("matched full normalized suffix", n, seed, first, second, matches)
    assert outcomes[0][0][-1] == outcomes[0][-1][-1] == outcomes[1][0][-1]
    assert outcomes[0][1][-1] == outcomes[0][2][-1] == outcomes[1][1][-1]
    print("PASS two original openings, server, receiver, scheduler, writer, controls")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--binary", type=Path, required=True)
    p.add_argument("--player", action="append", required=True, type=Path)
    p.add_argument("--libm231", type=Path, required=True)
    args = p.parse_args()
    if not __debug__ or os.environ.get("LD_PRELOAD") or os.environ.get("GW2_SETTLE_ORDER"):
        p.error("need assertions and unset LD_PRELOAD, GW2_SETTLE_ORDER")
    ph.snapshot()
    host = Path("/usr/lib/libm.so.6").resolve(strict=True)
    assert sha256(host.read_bytes()).hexdigest() == HOST_SHA
    assert set(player_elf_machines(args.player).values()) == {62}
    print("prefire", sha256(args.binary.read_bytes()).hexdigest())
    choices, ids = plan(args.binary, TWO[0])
    steam = dict.fromkeys(IMPORTS, Math(libm231=args.libm231).lib)
    results = []
    for n, inputs in enumerate(choices):
        gc.collect()
        packets, details = sender(steam, *inputs, room_type=Room)
        assert details[0]["pts"] == 3884 and details[0]["deaths"] == [71, 72]
        results.append(compare(args.player, packets, n))
    grade(results, ids)


if __name__ == "__main__":
    main()
