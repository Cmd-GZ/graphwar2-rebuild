#!/usr/bin/env python3
"""Race a prepared player's edit against the other player's final submission.

Run each Linux server in Unicorn with two framed in-memory byte streams. Use
one soldier per player to distinguish deferred edits from the same soldier's
saved text on the following turn. The next turn's fire-only requests are
deliberate controls, not a recording of the client's keyboard behavior.
"""

import argparse
import gc
import hashlib
import json
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE

from game_client_oracle import HIGH
from linux_oracle import REF_DIR, SHA256, _require as check, emu
from player_machine import DI, SI
from result_authority import frames
from result_authority_player import BuiltRoom, OriginalRoom, subscriber_maps
from room_cycle_oracle import RoomSnapshot
from server_connection_oracle import V4, V6, frame

# The two initial hash keys (4, 78901) are the control in result_authority_player.
# Assert the guest's actual poll order, player assignments and surviving soldiers.
PLAYERS = {89: 94, 90: 91}
SOLDIERS = {89: 95, 90: 93}
FD = {89: 8, 90: 9}
SITES = {
    "dispatch": (
        0x3DEE00,
        "::GraphwarRemoteEventHandler>::handle_client_remote_event::<std::net::tcp::TcpStream>",
    ),
    "edit": (0x475F50, "::GraphwarGameStateManager>::request_update_function"),
    "submit": (0x4754C0, "::GraphwarGameStateManager>::request_fire_function"),
    "write": (0x455E30, "::GraphwarFunctionManager>::set_function"),
    "fire": (0x470EB0, "::GraphwarGameStateManager>::fire_functions"),
    "solve": (0x3C2BC0, "::GraphwarShotCalculator>::calculate_shot_results"),
}


def values(events, key):
    return [e[key] for e in events if key in e]


def edit(cid, text):
    return frame("FunctionUpdateRequest", player_id=PLAYERS[cid], function=text)


def submit(cid):
    return frame("FunctionFireRequest", player_id=PLAYERS[cid])


def phase(m):
    return m.rd(m.gsm + 288, 1)[0]


def pending(m):
    p, n = m.rq(m.gsm + 80), m.rq(m.gsm + 88)
    check(n <= 2)
    return [m.u32(p + 4 * i) for i in range(n)]


def paths(m):
    p, n = m.rq(m.gsm + 56), m.rq(m.gsm + 64)
    check(2 <= n < 80)
    rows = []
    for pos in range(p, p + n * 32, 32):
        cap, data, count, sid, flip = struct.unpack("<3QIB", m.rd(pos, 29))
        if cap < HIGH:
            check(0 < count <= cap and count <= 20001 and flip in (0, 1))
            rows.append((sid, flip, m.rd(data, count * 16)))
    check(sorted(sid for sid, _, _ in rows) == [93, 95])
    return rows


class Match:
    def __init__(self, player):
        self.r, self.b = OriginalRoom(78901), BuiltRoom(player, 78901)
        check(subscriber_maps(self.r) == subscriber_maps(self.b))
        self.calls = [[], []]
        self.wire = bytearray()
        self.stats = dict(steps=0, events=0, frames=0, bytes=0)
        self.entries = {}
        for name, (pc, suffix) in SITES.items():
            self.r.trace(pc, lambda u, addr, key=name: self.hit(0, u, key))
            entry = self.b.pick(suffix)
            self.entries[name] = hex(entry)
            self.b.uc.hook_add(
                UC_HOOK_CODE, self.built_hit, name, begin=entry, end=entry
            )
        self.b.uc.ctl_flush_tb()

    def built_hit(self, u, pc, size, key):
        self.hit(1, u, key)

    def hit(self, index, u, key):
        m = (self.r, self.b)[index]
        row = [key, phase(m), pending(m)]
        if key == "dispatch":
            pair = [u.reg_read(DI), m.rq(u.reg_read(SI)) - HIGH]
            row.extend(pair)
            if index:
                self.b.incoming.append(pair)
        self.calls[index].append(row)

    def step(self, now, up, expected):
        self.calls[0].clear()
        self.calls[1].clear()
        r, b = self.r, self.b
        accept = [(8, V4), (9, V6)] if now == 1 else []
        # Populate both independent streams before invoking Tick. The guest
        # chooses which connection to poll first, independent of dict order.
        packets = {FD[c]: up[c] for c in sorted(up)}
        a = r.step(now, accept=accept, receive=list(packets.items()))
        events = b.step_wire(now, accept, packets)
        check(not a["closed"] and a["connections"] == [[89, 8], [90, 9]])
        check(
            a["dispatch"] == b.incoming == expected,
            (now, a["dispatch"], b.incoming, expected),
        )
        check(self.calls[0] == self.calls[1], (now, self.calls))
        check(a["ids"] == b.u32(b.ident) and a["stream"] == events, (now, "events"))
        check(r.writes == b.writes and set(r.writes).issubset({8, 9}), (now, "wire"))
        check(r.waiting() == b.waiting() and pending(r) == pending(b), (now, "wait"))
        check(phase(r) == phase(b) and r.u32(r.gsm + 280) == b.u32(b.gsm + 280))
        check(not any(r.bufs.values()) and not any(b.bufs.values()))
        for fd in (8, 9):
            data = r.writes.get(fd, b"")
            self.wire.extend(struct.pack("<IBI", now, fd, len(data)) + data)
            self.stats["frames"] += len(frames(data))
            self.stats["bytes"] += len(data)
        self.stats["steps"] += 1
        self.stats["events"] += len(events)
        return events

    def open(self):
        hello = frame("NewConnectionRequest", major_version="2.0", minor_version="60")
        self.step(1, {89: hello, 90: hello}, [[90, 4], [89, 4]])
        ask = {c: frame("NewPlayerRequest", connection_id=c) for c in FD}
        players = self.step(2, ask, [[90, 8], [89, 8]])
        owners = {
            v["connection_id"]: v["player_id"] for v in values(players, "PlayerInfo")
        }
        check(owners == PLAYERS)
        remove = b"".join(frame("RemoveSoldierRequest", player_id=p) for p in (91, 94))
        mode = self.step(
            3,
            {89: frame("TurnModeChangeRequest") + remove},
            [[89, 20], [89, 17], [89, 17]],
        )
        check(values(mode, "TurnModeInfo") == [{"turn_mode": "SimultaneousTurns"}])
        start = self.step(4, {89: frame("GameStartRequest")}, [[89, 31]])
        self.check_turn(start)
        check(
            values(start, "FunctionModeInfo") == [{"function_mode": "NormalFunction"}]
        )

    def check_turn(self, events):
        check(phase(self.r) == 2 and sorted(pending(self.r)) == [93, 95])
        current = {v["player_id"]: v["soldier_id"] for v in values(events, "TurnInfo")}
        check(current == {PLAYERS[c]: SOLDIERS[c] for c in FD})
        check(
            RoomSnapshot.grid(self.r, self.r.rq(self.r.managers[12] + 24))
            == self.b.mask()
        )

    def result(self, events, actor, expected):
        check(
            phase(self.r) == 4 and not pending(self.r) and self.r.waiting() == [89, 90]
        )
        check(sum(row[0] == "solve" for row in self.calls[0]) == 1)
        shots = paths(self.r)
        check(shots == paths(self.b), "f64 trajectories or orientation")
        info = [
            v
            for v in values(events, "FunctionInfo")
            if v["corrected_function"] is not None
        ]
        check(len(info) == 2 and sorted(v["owner_id"] for v in info) == [93, 95])
        check(
            sorted(v["owner_id"] for v in values(events, "FunctionPoints")) == [93, 95]
        )
        rows = []
        for sid, flip, data in shots:
            [item] = [v for v in info if v["owner_id"] == sid]
            text = expected if sid == SOLDIERS[actor] else "x/"
            check(item["function"] == text and (len(data) == 16) == (text == "x/"))
            rows.append([sid, text, item["corrected_function"], len(data) // 16])
        return rows

    def trial(self, actor, replacement):
        self.open()
        (other,) = (c for c in FD if c != actor)
        prep = {actor: edit(actor, "x/") + submit(actor), other: edit(other, "x/")}
        expected = [
            [c, t] for c in (90, 89) for t in ([34, 32] if c == actor else [34])
        ]
        first = self.step(5, prep, expected)
        check(values(first, "FunctionFire") == [{"soldier_id": SOLDIERS[actor]}])
        check(phase(self.r) == 2 and pending(self.r) == [SOLDIERS[other]])
        check(not any(t[0] == "solve" for t in self.calls[0]))
        early = actor == 90
        order = [[90, 34], [89, 32]] if early else [[90, 32], [89, 34]]
        last = self.step(
            6, {actor: edit(actor, replacement), other: submit(other)}, order
        )
        race = list(self.calls[0])
        change = [
            [v["owner_id"], v["function"]]
            for v in values(last, "FunctionInfo")
            if v["corrected_function"] is None
        ]
        check(change == ([[SOLDIERS[actor], replacement]] if early else []))
        check(values(last, "FunctionFire") == [{"soldier_id": SOLDIERS[other]}])
        core = (
            [("dispatch", 2), ("submit", 2), ("fire", 2)]
            + [("write", 3)] * 2
            + [("solve", 3)]
        )
        wanted = (
            [("dispatch", 2), ("edit", 2), ("write", 2)] + core
            if early
            else core + [("dispatch", 4), ("edit", 4)]
        )
        check([(row[0], row[1]) for row in race] == wanted, race)
        check(next(row[2] for row in race if row[0] == "submit") == [SOLDIERS[other]])
        text = replacement if early else "x/"
        shots = self.result(last, actor, text)

        execute = self.step(
            7, {c: frame("FunctionsCalculated") for c in FD}, [[90, 38], [89, 38]]
        )
        check(phase(self.r) == 5 and not self.r.waiting())
        ((end, count),) = RoomSnapshot.triggers(self.r, self.r.gsm + 232)
        check(count == 1 and end == 127 + max(row[-1] for row in shots) // 30)
        ticks = {end - 1}
        for event in execute:
            (body,) = event.values()
            ticks.update(
                body[k]
                for k in ("tick", "start_tick", "active_tick", "death_tick")
                if k in body
            )
        for now in sorted(ticks):
            if 7 < now < end:
                self.step(now, {}, [])
                check(phase(self.r) == 5)
        start = self.step(end, {}, [])
        self.check_turn(start)
        check(values(start, "TurnCountInfo") == [{"turn_count": 1}])
        check(not values(start, "FunctionInfo"))
        # Both clients deliberately omit updates. A deferred replacement would
        # now be distinguishable from the text that actually survived turn one.
        again = self.step(end + 1, {c: submit(c) for c in FD}, [[90, 32], [89, 32]])
        check(len(values(again, "FunctionInfo")) == 2)
        next_shots = self.result(again, actor, text)
        check([s[:3] for s in next_shots] == [s[:3] for s in shots])
        return dict(
            actor=actor,
            replacement=replacement,
            race=race,
            shots=shots,
            next_turn=end,
            fire_only=next_shots,
            wire_sha256=hashlib.sha256(self.wire).hexdigest(),
            **self.stats,
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, required=True)
    args = p.parse_args()
    if not __debug__:
        raise SystemExit("Do not disable upstream assertions")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("Linux reference", SHA256, flush=True)
    rows, wires = [], []
    for actor in (90, 89):
        for replacement in ("x/2", ""):
            pair = Match(args.player)
            if not rows:
                print("Player entries", json.dumps(pair.entries))
            row = pair.trial(actor, replacement)
            print("PASS", json.dumps(row, separators=(",", ":")), flush=True)
            rows.append(row)
            wires.append(bytes(pair.wire))
            del pair
            gc.collect()
    check(wires[2] == wires[3] and len(set(wires)) == 3)
    totals = {
        k: sum(r[k] for r in rows) for k in ("steps", "events", "frames", "bytes")
    }
    totals["points"] = sum(
        s[-1] for row in rows for key in ("shots", "fire_only") for s in row[key]
    )
    print("SUMMARY", json.dumps(totals, sort_keys=True))


if __name__ == "__main__":
    main()
