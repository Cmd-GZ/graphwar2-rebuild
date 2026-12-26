#!/usr/bin/env python3
"""Vary only the live AxisMode byte before terrain generation in 2.0.60 Linux.

The first mode event comes from an immediate. The subsequent replay reads the
manager, which is the intervention target. Compare paths and settlement within
each map and function. A separate positive control inserts one real obstacle.
"""

import argparse
import gc
import struct

from unicorn import UC_HOOK_MEM_READ
from unicorn.x86_const import UC_X86_REG_R12 as R12, UC_X86_REG_RIP as RIP

from axis_drawer_oracle import Drawer
from campaign_function_rules import FirstTurn, requests
from campaign_open_oracle import callbacks
from level_manager_oracle import inspect
from linux_oracle import LinuxOracle, _require as check
from room_cycle_oracle import RoomSnapshot
from server_connection_oracle import DI, SI, frame

NAMES = ("NoAxis", "OnlyMain", "EveryFive", "EveryUnit")
# First instruction after the write to GraphwarModeManager.axis_mode.
AFTER_STORE = {15: 0x4A7D5B, 20: 0x4AC8EE}
# Horizontal, friendly and wall, friendly and enemy.
CASES = {
    15: ("0", "1.4*x", "-10.15*exp(-0.28*(x+21.72))"),
    20: ("0", "1.4", "2.842*exp(-0.28*(x+21.72))"),
}


def points(g, vec):
    cap, buf, count = struct.unpack("<3Q", g.rd(vec, 24))
    check(0 < count <= cap and count <= 20001)
    return g.rd(buf, count * 16)


class Round(RoomSnapshot, FirstTurn):
    def open(self, level, axis):
        self.prepare_math(level)
        self.mask = self.rq(self.managers[12] + 24)
        self.slot = self.managers[15] + 25
        marks = []
        self.reads = []

        # Include wide loads beginning below the byte. Emulator-side
        # inspections are not guest memory reads.
        def watch(u, _, address, size, _value, _data):
            if address <= self.slot < address + size:
                self.reads.append(u.reg_read(RIP))

        self.uc.hook_add(UC_HOOK_MEM_READ, watch, begin=self.slot - 64, end=self.slot)

        def set_mode(u, pc):
            check(u.reg_read(R12) + 0x31 == self.slot)
            check(self.rd(self.slot, 1) == b"\x00")
            if axis:
                self.wr(self.slot, bytes([axis]))
            marks.append(pc)

        def generated(u, pc):
            check(self.rd(self.slot, 1) == bytes([axis]))
            marks.append(pc)

        _, generate, _, _ = callbacks()[level]
        self.trace(AFTER_STORE[level], set_mode)
        self.trace(generate, generated)
        self.dispatch(f"level_{level}")
        events = self.step()["stream"]
        check(marks == [AFTER_STORE[level], generate], marks)
        self.check_modes(level, axis)
        modes = [e["AxisModeInfo"]["axis_mode"] for e in events if "AxisModeInfo" in e]
        check(modes == ["NoAxis", NAMES[axis]], modes)
        check(
            [e["TurnInfo"] for e in events if "TurnInfo" in e]
            == [{"player_id": 90, "soldier_id": 93}]
        )
        teams = {v["entity_id"]: v["team"] for e in events if (v := e.get("TeamInfo"))}
        check(teams[92] == teams[93] != teams[99])
        check(any("AddObstacle" in e for e in events))
        return [e if "AxisModeInfo" not in e else "AxisModeInfo" for e in events]

    def check_modes(self, level, axis):
        check(self.rd(self.slot - 1, 3) == bytes((5, axis, int(level == 20))))

    def play(self, level, text, axis, extra=False):
        events = self.open(level, axis)
        check(self.mask == self.rq(self.managers[12] + 24))
        before = self.grid(self.mask)
        if extra:
            obstacle = {"AddObstacle": {"pos_x": -19.32, "pos_y": -5.4, "radius": 0.6}}
            xy = self.alloc(16)
            self.wr(xy, struct.pack("<2d", -19.32, -5.4))
            self.invoke(0x3F17A0, self.managers[12], xy, xmm=[0.6])
            check(self.step()["stream"] == [obstacle])
        terrain = self.grid(self.mask)
        check((before != terrain) == extra)

        inputs, samples, outputs = [], [], []

        def config(u, _):
            addr = u.reg_read(SI)
            check(self.rd(addr, 8) == struct.pack("<d", 0.01))
            check(self.rd(addr + 56, 4) == bytes((1, int(level == 20), 1, 0)))
            copy = self.rq(addr + 8)
            check(copy != self.mask and self.grid(copy) == terrain)
            inputs.append(addr)

        self.trace(0x3C2BC0, config)
        self.trace(0x3C2530, lambda u, _: outputs.append(u.reg_read(DI)))
        self.trace(0x3C30C7, lambda *_: samples.append(points(self, outputs[-1])))
        packets = requests(90, text)
        submission = self.step(3, receive=[(8, packets)])
        check(submission["dispatch"] == [[89, 34], [89, 32]])
        check(len(inputs) == len(outputs) == len(samples) == 1)
        shots = self.results()
        check(shots[-1][:2] == ["path", 93])
        path = points(self, self.rq(self.gsm + 56) + 32 * (len(shots) - 1))
        check(len(path) == shots[-1][2] * 16 and samples[0].startswith(path))
        hits = [(i, k) for tag, i, k, *_ in shots if tag == "hit"]
        walls = [s[2] for s in shots if s[0] == "obstacle"]
        check(walls == ([len(path) // 16 - 1] if len(path) < len(samples[0]) else []))
        active = self.step(4, receive=[(8, frame("FunctionsCalculated"))])
        ((end, count),) = self.triggers(self.gsm + 232)
        check(count == 1 and active["dispatch"] == [[89, 38]], active["dispatch"])
        ticks = {end}
        for event in active["stream"]:
            (body,) = event.values()
            ticks.update(body[k] for k in ("tick", "active_tick", "start_tick") if k in body)
        later = [self.step(t) for t in sorted(ticks) if 4 < t <= end]
        dead = []
        digs = 0
        for step in later:
            for ev in step["stream"]:
                if (v := ev.get("LifeInfo")) and not v["alive"]:
                    dead.append(v["entity_id"])
                digs += int("DestroyObstacle" in ev)
        check(dead == [sid for sid, _ in hits] and digs == len(walls), (dead, hits, digs, walls))
        check((self.grid(self.mask) != terrain) == bool(walls))
        check(any("TurnInfo" in e for e in later[-1]["stream"]))
        self.check_modes(level, axis)
        # Positive controls: room metadata and new-connection mode replay.
        check(set(self.reads) == {0x44EAE0, 0x5185D3}, list(map(hex, self.reads)))
        check(self.reads.count(0x5185D3) == 1)
        return dict(
            reads=self.reads,
            opening=events,
            terrain=terrain,
            samples=samples[0],
            path=path,
            shots=shots,
            hits=hits,
            walls=walls,
            steps=[submission, active, *later],
            final=self.grid(self.mask),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O for upstream assertions")
    records = inspect(LinuxOracle())
    check({k for k, v in records.items() if v[-1] >> 16 & 255 == 0} == {b"level_15", b"level_20"})
    drawer = Drawer("linux", LinuxOracle())
    lines = [len(drawer.draw(mode, (1702, 914))) - 2 for mode in range(4)]
    check(lines == [0, 2, 20, 102])
    print("Linux axis lines", dict(zip(NAMES, lines)))
    start = None
    for level, expressions in sorted(CASES.items()):
        for index, text in enumerate(expressions):
            baseline = Round().play(level, text, 0)
            gc.collect()
            for mode in (1, 2, 3):
                other = Round().play(level, text, mode)
                check(
                    other == baseline,
                    (level, mode, text, [k for k in baseline if baseline[k] != other[k]]),
                )
                gc.collect()
            if index == 0:
                y0, y1 = [struct.unpack_from("<d", baseline["path"], offset)[0] for offset in (8, 24)]
                if level == 15:
                    start = y0
                    check(y1 == -10.335 and y1 != y0)
                else:
                    check(y0 == y1 == start)
                print(level, "y at indices 0 and 1", [y0, y1])
            check(len(baseline["path"]) == 16 * (185, 1303, 5415)[index])
            check(baseline["hits"] == ([], [(92, 892)], [(92, 987), (99, 2872)])[index])
            check(baseline["walls"] == ([184], [1302], [])[index])
            print(
                level,
                text,
                "x4",
                len(baseline["samples"]) // 16,
                "->",
                len(baseline["path"]) // 16,
                "hits",
                baseline["hits"],
                "wall",
                baseline["walls"],
                "room reads",
                baseline["reads"].count(0x44EAE0),
            )
        # Change just the mask via the original obstacle manager.
        blocked = Round().play(level, expressions[-1], 0, extra=True)
        check(blocked["opening"] == baseline["opening"] and blocked["samples"] == baseline["samples"])
        check(blocked["terrain"] != baseline["terrain"] and not blocked["hits"])
        check(blocked["walls"] == [490] and len(blocked["path"]) == 491 * 16)
        print(
            level,
            "extra obstacle",
            len(blocked["path"]) // 16,
            "hits",
            blocked["hits"],
            "wall",
            blocked["walls"],
        )
        gc.collect()


if __name__ == "__main__":
    main()
