#!/usr/bin/env python3
"""Run campaign input and settlement in two unmodified Linux servers in Unicorn.

Use the same in-memory connection on each, deterministic clocks and entropy,
and directly issue one campaign setup command at the server's normal call
boundary. Submit x/, attempt an x/2 replacement during sync, then submit x/2
on the next human turn if any. Continue capped levels with x/ until game end.
The client normally runs bot search. Here its connection submits x/ for bots.
"""

import argparse
import gc
import hashlib
import json
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from campaign_function_rules import requests
from game_client_oracle import HIGH
from history_recording_pair import arm_owner
from legacy_room import HANDLER, called
from linux_oracle import REPO_ROOT, SHA256, LinuxOracle, _require as check, emu
from player_machine import AX, DI, DX, SI
from result_authority import frames
from result_authority_player import OriginalRoom, subscriber_maps
from room_cycle_oracle import RoomSnapshot
from room_recorder_pair import RecorderRoom
from server_connection_oracle import V4, frame

HASH_KEYS = (77, 45678)
HUMAN, FD, CONNECTION = 90, 8, 89
INFINITE = {"end_of_turn_tick": 0, "time_mode": "TimerInf"}
CAPS = {1: 5, 2: 5, 3: 10, 4: 10, 6: 6, 7: 1, 8: 6, 10: 6, 12: 5, 13: 5, 17: 6}
# Entry points from function_request_oracle. 0x4780c0 is not called for every
# state write. Both rooms' actual phase bytes and state events are checked.
SITES = {
    0x3DEE00: "dispatch",
    0x475F50: "update",
    0x4754C0: "submit",
    0x3CAA20: "retain",
    0x470EB0: "fire",
    0x3C2BC0: "solve",
    0x3C2530: "sample",
    0x4780C0: "state",
    0x472470: "execute",
    0x4759F0: "end",
    0x475A77: "test",
    0x475DB5: "next",
    0x475DC6: "wait",
    0x475BAC: "ending",
    0x475BE8: "publish",
    0x475C14: "winner",
}
PLAYER_NAMES = {
    "dispatch": HANDLER,
    "update": "::GraphwarGameStateManager>::request_update_function",
    "submit": "::GraphwarGameStateManager>::request_fire_function",
    "retain": "::GraphwarGameStateManager>::request_fire_function::{closure#0}>",
    "fire": "::GraphwarGameStateManager>::fire_functions",
    "solve": "::GraphwarShotCalculator>::calculate_shot_results",
    "sample": "::GraphwarShotCalculator>::calculate_function",
    "execute": "::GraphwarGameStateManager>::execute_results",
    "end": "::GraphwarGameStateManager>::queue_end_turn_trigger::{closure#0}",
}


def values(events, key):
    return [e[key] for e in events if key in e]


def turn(events):
    return {v["player_id"]: v["soldier_id"] for v in values(events, "TurnInfo")}


def phase(m):
    return m.rd(m.gsm + 288, 1)[0]


def paths(m):
    """Compare the actual post-collision f64 pairs, not an endpoint or hash."""
    n, ptr = m.rq(m.gsm + 64), m.rq(m.gsm + 56)
    check(0 < n < 80, n)
    result = []
    for p in range(ptr, ptr + 32 * n, 32):
        capacity, data, count, sid, flip = struct.unpack("<3QIB", m.rd(p, 29))
        if capacity < HIGH:
            check(0 < count <= capacity and count <= 20001 and flip in (0, 1))
            result.append((sid, flip, m.rd(data, 16 * count)))
    return result


def player_sites(room):
    if not room._legacy:
        sites = {name: room.pick(suffix) for name, suffix in PLAYER_NAMES.items()}
        return sites, room.pick("::GraphwarLevelManager>::setup_level")

    # The room already resolves the TCP dispatch from the server tick. Rust 1.96
    # also erases Vec::retain's predicate, so identify the call from its owner.
    sites = {"dispatch": room.pick(HANDLER)}
    for name, suffix in PLAYER_NAMES.items():
        if name not in ("dispatch", "retain"):
            owner, method = suffix[2:].split(">::", 1)
            method = method.replace("{closure#0}", "{{closure}}")
            sites[name] = room.one(arm_owner(owner) + "::" + method)
    sites["retain"] = called(room, sites["submit"], "alloc::vec::Vec<T,A>::retain", 1)
    return sites, room.one(arm_owner("GraphwarLevelManager") + "::setup_level")


class Pair:
    def __init__(self, library, level):
        self.level = level
        self.r = OriginalRoom(HASH_KEYS[1], first=HASH_KEYS[0])
        self.b = RecorderRoom(library, HASH_KEYS[1], first=HASH_KEYS[0])
        check(self.r.rq(0x9BB0B8) == 0x4780C0 and self.r.rq(0x9BAC80) == 0x3D3530)
        check(subscriber_maps(self.r) == subscriber_maps(self.b))
        self.wire = hashlib.sha256()
        self.totals = dict(steps=0, events=0, frames=0, bytes=0)
        self.ref, self.built = [], []
        for pc in SITES:
            self.r.trace(pc, self.ref_trace)
        self.sites, self.setup = player_sites(self.b)
        self.undecided = self.b.rd(self.b.gsm + 287, 1)[0]
        check(self.undecided in (3, 255))
        for name, pc in self.sites.items():
            self.b.uc.hook_add(UC_HOOK_CODE, self.built_trace, name, begin=pc, end=pc)
        self.b.uc.ctl_flush_tb()

    def ref_trace(self, u, pc):
        self.ref.append((SITES[pc], phase(self.r)))
        if pc == 0x475A77:
            check((u.reg_read(AX) & 1, u.reg_read(DX) & 1) == (1, 1))
        elif pc == 0x475DC6:
            check(u.reg_read(DI) == self.r.gsm and u.reg_read(SI) & 255 == 2)
        elif pc == 0x475BE8:
            event = u.reg_read(SI)
            check(self.r.rq(event) == HIGH + 30 and self.r.rd(event + 8, 1) == b"\x06")
        elif pc == 0x475C14:
            check(u.reg_read(AX) & 255 == 1)

    def built_trace(self, u, pc, size, name):
        if name == "dispatch":
            self.b.incoming.append([u.reg_read(DI), self.b.rq(u.reg_read(SI)) - HIGH])
        self.built.append((name, phase(self.b)))

    def compare(self, label, events, built):
        r, b = self.r, self.b
        check(events == built, (self.level, label, "events", str(events)[:500], str(built)[:500]))
        check(r.writes == b.writes and set(r.writes).issubset({FD}), (self.level, label, "wire"))
        x, y = r.rd(r.gsm + 280, 9), b.rd(b.gsm + 280, 9)
        # Compare the undecided marker with each image's initial value.
        check(x[:7] + x[8:] == y[:7] + y[8:], (self.level, label, x.hex(), y.hex()))
        check(x[7] == y[7] if x[8] == 6 else (x[7], y[7]) == (3, self.undecided), (x, y))
        check(r.waiting() == b.waiting(), (self.level, label, "waiting"))
        data = r.writes.get(FD, b"")
        self.wire.update(struct.pack("<I", len(data)) + data)
        self.totals["events"] += len(events)
        self.totals["frames"] += len(frames(data))
        self.totals["bytes"] += len(data)
        self.totals["steps"] += 1

    def step(self, now, raw=b"", dispatch=(), expect=None):
        self.ref.clear()
        self.built.clear()
        r, b = self.r, self.b
        accept = [(FD, V4)] if now == 1 else []
        up = {FD: raw} if raw else {}
        original = r.step(now, accept=accept, receive=list(up.items()))
        replica = b.step_wire(now, accept, up) if now is not None else b.drain(up)
        check(not original["closed"] and original["connections"] == [[CONNECTION, FD]])
        check(
            original["dispatch"] == b.incoming == [[CONNECTION, k] for k in dispatch],
            (now, original["dispatch"], b.incoming, dispatch),
        )
        check(original["ids"] == b.u32(b.ident))
        self.compare(now, original["stream"], replica)
        if expect is not None:
            check(self.ref == expect, (self.level, now, "reference", self.ref, expect))
            # Some transitions are inlined. Compare all other named entries.
            check(
                self.built == [row for row in expect if row[0] in PLAYER_NAMES],
                (self.level, now, "built", self.built, expect),
            )
        return replica

    def grid(self):
        mask = RoomSnapshot.grid(self.r, self.r.rq(self.r.managers[12] + 24))
        check(mask == self.b.mask(), (self.level, "terrain"))
        return mask

    def open(self):
        self.step(1, frame("NewConnectionRequest", major_version="2.0", minor_version="60"), [4])
        self.step(2, frame("NewPlayerRequest", connection_id=CONNECTION), [8])
        key = f"level_{self.level}".encode()
        for m in (self.r, self.b):
            m.writes.clear()
            m.delivered.clear()
            buf = m.alloc(len(key) + 1)
            m.wr(buf, key)
            args = (buf, len(key), CONNECTION, m.server + 88, m.server + 24, m.handler)
            check(phase(m) == 1, "expected Setup")
            if m is self.r:
                m.invoke_sparse(0x499740, *args, timeout_us=120_000_000)
            else:
                m.invoke(self.setup, *args)
            check(phase(m) == 2, "campaign did not reach WaitingForFunctions")
        # Include the events processed by setup_level's intermediate pumps.
        a = [self.r.wire(e) for e in self.r.delivered]
        b = [json.loads(self.b.serialize(e)) for e in self.b.delivered]
        self.compare("setup", a, b)
        events = a + self.step(None)
        check(phase(self.r) == 2 and turn(events))
        limit = values(events, "TurnLimitInfo")
        cap = CAPS.get(self.level)
        check(limit == ([{"turn_limit": cap}] if cap else []), (self.level, limit))
        check(values(events, "TurnCountInfo") == [{"turn_count": 0}])
        check(values(events, "EndOfTurnInfo") == [INFINITE])
        self.positions = {
            p["entity_id"]: struct.pack("<2d", p["pos_x"], p["pos_y"]) for p in values(events, "PosInfo")
        }
        self.grid()
        return turn(events)

    def submit(self, tick, current, inputs, late):
        count = len(current)
        raw = b"".join(requests(pid, text) for pid, text in inputs.items())
        req = [("dispatch", 2), ("update", 2), ("dispatch", 2), ("submit", 2), ("retain", 2)]
        order = req * count + [("fire", 2), ("solve", 3)] + [("sample", 3)] * count + [("state", 3)]
        events = self.step(tick, raw, [34, 32] * count, order)
        check(phase(self.r) == 4 and self.r.waiting() == [CONNECTION])
        ids = sorted(current.values())
        check(sorted(v["soldier_id"] for v in values(events, "FunctionFire")) == ids)
        check(sorted(v["owner_id"] for v in values(events, "FunctionPoints")) == ids)
        result = paths(self.r)
        check(result == paths(self.b) and sorted(s for s, _, _ in result) == ids)
        per_owner = {s: data for s, _, data in result}
        shots = []
        for pid, sid in current.items():
            text = inputs[pid]
            info = [f for f in values(events, "FunctionInfo") if f["owner_id"] == sid]
            check([f["function"] for f in info] == [text, text])
            corrected = info[1]["corrected_function"]
            check(info[0]["corrected_function"] is None and corrected is not None)
            points = per_owner[sid]
            check(points[:16] == self.positions[sid] and (len(points) == 16) == (text == "x/"))
            shots.append([pid, sid, text, corrected, len(points) // 16])
        if late:
            ignored = self.step(
                tick + 1,
                requests(HUMAN, "x/2"),
                [34, 32],
                [("dispatch", 4), ("update", 4), ("dispatch", 4), ("submit", 4)],
            )
            check(ignored == [{"Tick": {"current_tick": tick + 1}}] and not self.r.writes)
            check(phase(self.r) == 4 and paths(self.r) == result == paths(self.b))
        return per_owner, shots

    def execute(self, ack, per_owner, all_short):
        execution = self.step(ack, frame("FunctionsCalculated"), [38], [("dispatch", 4), ("execute", 4)])
        check(phase(self.r) == 5 and not self.r.waiting())
        ((end, n),) = RoomSnapshot.triggers(self.r, self.r.gsm + 232)
        check(n == 1 and end == ack + 120 + max(len(data) // 16 // 30 for data in per_owner.values()))
        [bucket] = LinuxOracle.buckets(self.b, self.b.gsm + 232, 32)
        check((self.b.u32(bucket), self.b.rq(bucket + 24)) == (end, 1))
        ticks = {end - 1}
        for event in execution:
            (body,) = event.values()
            ticks.update(
                body[k] for k in ("tick", "active_tick", "start_tick", "death_tick") if k in body
            )
        if all_short:
            actual = values(execution, "EffectInfo")
            check(
                all(
                    v["effect_type"] == "ExplosionEffect" and v["start_tick"] == ack + 60 for v in actual
                )
            )
            check(
                sorted(struct.pack("<2d", v["pos_x"], v["pos_y"]) for v in actual)
                == sorted(per_owner.values())
            )
            check(
                not values(execution, "LifeQueuedDeath")
                and not values(execution, "QueueDestroyObstacle")
            )
        for t in sorted(ticks):
            if ack < t < end:
                prior = self.step(t, expect=[])
                check(not values(prior, "TurnCountInfo") and phase(self.r) == 5)
                if all_short:
                    check(not values(prior, "DestroyObstacle") and not values(prior, "LifeInfo"))
        return end

    def settle(self, end, index, final, all_short):
        expected = [("end", 5), ("test", 5)] + (
            [("ending", 5), ("publish", 6), ("winner", 6)]
            if final
            else [("next", 5), ("wait", 5), ("state", 5)]
        )
        events = self.step(end, expect=expected)
        check(values(events, "TurnCountInfo") == [{"turn_count": index}])
        state = "EndingGame" if final else "WaitingForFunctions"
        check(values(events, "GameStateInfo") == [{"game_state": state}])
        check(self.r.u32(self.r.gsm + 280) == index)
        check(phase(self.r) == (6 if final else 2))
        if final:
            check(self.r.rd(self.r.gsm + 287, 1) == b"\x01" and not values(events, "EndOfTurnInfo"))
        else:
            check(values(events, "EndOfTurnInfo") == [INFINITE])
        if all_short:
            check(all(v["alive"] for v in values(events, "LifeInfo")))
        check(bool(turn(events)) == (not final))
        return turn(events)

    def play(self):
        current = self.open()
        cap = CAPS.get(self.level)
        now, human, turns = 2, 0, []
        while current and (len(turns) < cap if cap else human < 2):
            index = len(turns) + 1
            check(index <= 10 and len(current) == 1 + int(self.level in (11, 14)))
            human += int(HUMAN in current)
            inputs = {pid: "x/2" if pid == HUMAN and human == 2 else "x/" for pid in current}
            late = HUMAN in current and human == 1
            all_short = all(v == "x/" for v in inputs.values())
            before = self.grid()
            per_owner, shots = self.submit(now + 1, current, inputs, late)
            ack = now + 2 + int(late)
            end = self.execute(ack, per_owner, all_short)
            current = self.settle(end, index, cap == index, all_short)
            changed = before != self.grid()
            check(not all_short or not changed)
            turns.append(
                dict(
                    turn=index,
                    fire=now + 1,
                    late=late,
                    ack=ack,
                    end=end,
                    shots=shots,
                    mask_changed=changed,
                    phase=phase(self.r),
                )
            )
            now = end
        check(human >= (1 if self.level == 7 else 2))
        check(len(turns) == cap if cap else bool(current))
        return dict(
            level=self.level, cap=cap, turns=turns, wire_sha256=self.wire.hexdigest(), **self.totals
        )


def summary(rows):
    turns = [t for r in rows for t in r["turns"]]
    shots = [s for t in turns for s in t["shots"]]
    total = dict(
        levels=len(rows),
        turns=len(turns),
        shots=len(shots),
        scripted_bot_shots=sum(s[0] != HUMAN for s in shots),
        late=sum(t["late"] for t in turns),
        short=sum(s[2] == "x/" for s in shots),
        all_short_turns=sum(all(s[2] == "x/" for s in t["shots"]) for t in turns),
        changed_masks=sum(t["mask_changed"] for t in turns),
        points=sum(s[-1] for s in shots),
        ends=sum(t["phase"] == 6 for t in turns),
        **{k: sum(r[k] for r in rows) for k in ("steps", "events", "frames", "bytes")},
    )
    check(total["late"] == len(rows))
    check(total["shots"] - total["short"] == sum(r["level"] != 7 for r in rows))
    print("SUMMARY", json.dumps(total, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", required=True, type=Path)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--levels", nargs="+", type=int, choices=range(21), default=list(range(21)))
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Do not disable upstream assertions")
    check(len(set(args.levels)) == len(args.levels))
    emu.SO = str(REPO_ROOT / ".reference/game/libgraphwarrust.so")
    print("Linux reference", SHA256, flush=True)
    rows = []
    for level in args.levels:
        probe = Pair(args.player, level)
        if not rows:
            entries = dict(probe.sites, setup=probe.setup)
            print("Linux player entries", {k: hex(v) for k, v in entries.items()})
            print("Undecided winner marker (reference, player)", 3, probe.undecided)
        row = probe.play()
        print("PASS", json.dumps(row, separators=(",", ":")), flush=True)
        rows.append(row)
        del probe
        gc.collect()
    summary(rows)


if __name__ == "__main__":
    main()
