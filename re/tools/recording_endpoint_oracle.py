#!/usr/bin/env python3
"""Forward original Linux shot payloads into the original receiver and gzip recorder.

The two rooms run in separate ELF instances. The sender really calculates a
shot, the receiver gets the three relevant packets over its scripted socket.
Serialize from the native event bytes without formatting any float in Python.
Use synthetic identities only. Retain the plain output, not the gzip bytes.
"""
import gc
import json
import struct
import sys

from client_function_oracle import frame, team
from game_recorder_oracle import Recorder
from level_generator_oracle import Oracle
from linux_oracle import ROOT, fixture_mode, jsonl
from room_cycle_oracle import Room, digest, words

OUT = ROOT / "fixtures/recording_endpoints.jsonl"
# A 20,001-point ODE can make hundreds of thousands of native math calls.
SHOT_TIMEOUT_US = 180_000_000


class Source(Room):
    def invoke(self, addr, *args, xmm=None, max_steps=1_000_000):
        # Long submitted expressions can exceed the instruction-count limit
        # during sampling. Keep the same import/trace callbacks and return check.
        if addr in (0x3dee00, 0x3d3630) and not xmm:
            return self.invoke_sparse(addr, *args, timeout_us=SHOT_TIMEOUT_US)
        return super().invoke(addr, *args, xmm=xmm, max_steps=max_steps)

    def wire(self, data):
        # Same 72-byte input as Sync.wire; keep the actual serialization too.
        raw, out = self.alloc(72), self.alloc(24)
        self.wr(raw, data)
        self.invoke(0x504500, out, raw)
        capacity, address, length = struct.unpack("<3Q", self.rd(out, 24))
        assert 0 < length <= capacity < (1 << 16)
        body = self.rd(address, length)
        event = json.loads(body)
        if hasattr(self, "packets") and (
            ("FunctionInfo" in event and event["FunctionInfo"]["corrected_function"] is not None)
            or "FunctionPoints" in event
            or event.get("EffectInfo", {}).get("effect_type") == "ExplosionEffect"
        ):
            self.packets.append(body)
        return event

    def submit(self, conn, sid, x, y, text):
        self.step(26, struct.pack("<dddI", x, y, .5, sid))
        self.packets = []
        self.client_request(conn, 34, self.string(text) + words(sid - 1))
        self.client_request(conn, 32, words(sid - 1))
        path, = (item for item in self.results() if item[0] == "path")
        assert path[1] == sid
        for connection in (conn, conn, 23 - conn):
            self.client_request(connection, 38)
        _, points, explosion = map(json.loads, self.packets)
        assert points["FunctionPoints"]["end_x"] == explosion["EffectInfo"]["pos_x"]
        return path[2:]


class Destination(Recorder):
    def __init__(self):
        super().__init__()
        self.bind_function_math()

    def process_events(self):
        self.invoke_sparse(0x3d3630, self.handler, timeout_us=SHOT_TIMEOUT_US)

    def receive(self, packets):
        for op in ("tick", "start", "success", "tick"):
            self.step(op)
        row = self.step(data=b"".join(packets))
        assert not row["pending"] and len(row["remote"]) == len(packets)
        # Save with the original gzip writer, replacing only the file and clock boundary.
        result = self.record("root_a")
        recorded = [json.loads(line)["event"] for line in result["plain"].splitlines()]
        assert recorded[-3:] == row["events"][-3:]
        _, points, explosion = row["remote"][-3:]
        assert points["FunctionPoints"]["end_x"] == explosion["EffectInfo"]["pos_x"]
        assert recorded[-1] == explosion
        return row["remote"], result["plain"], digest(self.files[-1])


def exercise(name, x, text="0", *, y=0., ode=False, wall=0., obstacles=(), holes=()):
    right = x > 0.
    sid = 74 if right else 71
    room = Source(right, ode, wall, 5., 100)
    for cx, cy, radius in obstacles:
        room.step(40, struct.pack("<ddd", cx, cy, radius))
    for cx, cy, radius in holes:
        room.step(41, struct.pack("<ddd", cx, cy, radius))
    path = room.submit(12 if right else 11, sid, x, y, text)
    setup = [
        frame("GameStateInfo", game_state="Setup"),
        frame("SoldierInfo", soldier_id=sid, player_id=sid-1),
        team(2 if right else 1, sid),
        frame("FunctionModeInfo", function_mode="DiffEqFunction" if ode else "NormalFunction"),
    ]
    packets = setup + [len(body).to_bytes(2, "big") + body for body in room.packets]
    destination = Destination()
    for address in (0x5041b0, 0x3e2830, 0x3c2530, 0x456810, 0x3d4fa0, 0x3d5740):
        assert address not in destination.hook_funcs
    decoded, plain, compressed = destination.receive(packets)
    requests = [[step["conn"], step["event"]] for step in room.steps]
    if sys.argv[1:] == ["--gzip"]:
        sys.stdout.buffer.write(destination.files[-1])
    return dict(name=name, start=100, height=5., right=right, ode=ode, wall=wall,
                position=[sid, x, y], requests=requests, path=path,
                packets=[packet[2:].decode() for packet in packets], decoded=decoded,
                plain=plain, compressed=compressed)


def cases():
    for sign, suffix in [(-1, "right"), (1, "left")]:
        for start, name in [(4., "same"), (.75, "inward"), (3.75, "outward")]:
            yield exercise(f"{name}-{suffix}", sign * start)
            gc.collect()
    yield exercise("rounded-input", -24.993749999997554, y=2.339)
    gc.collect()
    yield exercise("wall", -4., wall=1.)
    gc.collect()
    yield exercise("curve", -4., "x^2")
    gc.collect()
    yield exercise("ode", -4., "1", ode=True)
    gc.collect()
    yield exercise("ode-reverse", 4., "y", ode=True, y=1.)
    gc.collect()
    yield exercise("empty", -3.75, "")
    # Controlled integer draws that give the recorded starts of two
    # singularity probes. No claim about the original generator state.
    for name, a, b, literal in [
        ("single-nan", 5204781407458620, 5210336073957748, "14.29047676041342374"),
        ("single-regular", 5204781407458620, 5210336073957748, "14.290476760413424"),
        ("ambiguous-a", 8898766044818667, 4514040553549421, "23.72311439353351"),
        ("ambiguous-b", 8898766044818668, 4514040553549421, "23.72311439353351"),
    ]:
        gc.collect()
        placed = Oracle().place(name, 0, [(a << 11, b << 11)])
        assert not placed["gave_up"]
        ((tag, _, xb, yb, rb),) = placed["events"]
        x, y, radius = struct.unpack("<3d", struct.pack("<3Q", xb, yb, rb))
        assert tag == 26 and radius == .5
        row = exercise(name, x, f"sin(x+{literal})/(x+{literal})", y=y)
        row["draws"] = [a, b]
        yield row


if __name__ == "__main__":
    if sys.argv[1:] == ["--gzip"]:
        for _ in cases():
            pass
    else:
        write = fixture_mode(__doc__)
        jsonl(OUT, list(cases()), write)
