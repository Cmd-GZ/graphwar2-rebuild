#!/usr/bin/env python3
"""Exercise NewBotRequest through two Linux in-memory sockets and a real room.

--player requires early queue selection. --deferred requires the later read.
A separate control replaces only the caller's queue slot at is_leader entry.
It tests the selected destination, not reachability through safe Rust.
"""

import argparse
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

from player_machine import CX, IP, SI, player_elf_machines
from remote_server_lifetime import Trace, Room, duo, normalized
from result_authority import GUEST, LEADER, frames
from result_authority_player import OriginalRoom, subscriber_maps
from server_connection_oracle import HIGH, LINUX, frame

LEVELS = (0, 3, 10, 25, 100, 250, 1000, 0xFFFFFFFF)


def request(cid, level):
    return frame("NewBotRequest", connection_id=cid, level=level)


class Request(Trace):
    flip = False

    def __init__(self, m, names, deferred):
        super().__init__(m, names)
        self.deferred = deferred
        built = isinstance(m, Room)
        self.slot, self.counter = m.base + 104, m.ident if built else LINUX
        self.other = m.alloc(88)
        m.wr(self.other, struct.pack("<11Q", 1, 1, 0, 0, 8, 0, 0, 0, 8, 0, 0))
        for pc, method in (
            (0x3E5910, "is_leader"),
            (0x4739C0, "request_new_player"),
            (0x474A10, "add_soldier_to_player"),
        ):
            if built:
                owner = (
                    "GraphwarRemoteEventHandler"
                    if method == "is_leader"
                    else "GraphwarGameStateManager"
                )
                pc = m.pick(f"::{owner}>::{method}")
            m.uc.hook_add(UC_HOOK_CODE, self.call, user_data=method, begin=pc, end=pc)
        self.addr["Other"] = self.other
        m.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.write, user_data="Other", begin=self.other, end=self.other + 23
        )
        self.watch(self.slot, 8, "queue")
        self.watch(m.gsm + 288, 1, "state")
        m.uc.ctl_flush_tb()

    def watch(self, address, size, what):
        self.m.uc.hook_add(
            UC_HOOK_MEM_READ, self.read, user_data=what, begin=address, end=address + size - 1
        )

    def read(self, u, kind, addr, width, value, what):
        if self.active and self.tag == 9:
            if what == "packet":
                what = {0: "tag", 8: "owner", 12: "level"}[addr - self.msg]
            assert width == {"tag": 8, "owner": 4, "level": 4, "state": 1, "queue": 8}[what]
            self.actions.append((what, hex(u.reg_read(IP)), self.state()["GameState"][2]))

    def call(self, u, pc, size, method):
        if not self.active or self.tag != 9:
            return
        arg = u.reg_read(SI) & 0xFFFFFFFF
        head = self.m.u32(self.counter)
        if method == "is_leader":
            if self.flip:
                self.m.wr(self.slot, struct.pack("<Q", self.other))
        self.actions.append((method, hex(pc), self.state()["GameState"][2], arg, head))

    def gate(self, u, pc, size, enter):
        if not enter and self.tag == 9 and self.flip:
            assert self.m.rq(self.slot) == self.other
            self.m.wr(self.slot, struct.pack("<Q", self.m.queue))
        super().gate(u, pc, size, enter)
        if enter:
            self.msg = u.reg_read(SI)
            self.actions = []
            if self.tag == 9:
                assert self.msg == self.buffer and u.reg_read(CX) == self.slot
                assert self.m.rq(self.slot) == self.m.queue
                self.payload = struct.unpack("<II", self.m.rd(self.msg + 8, 8))

    def one(self, tick, fd, owner, level, case):
        self.flip = case == "replace"
        cid = {LEADER: 89, GUEST: 90}[fd]
        m = self.m
        pid = m.u32(self.counter)
        events, wires, _, (row,) = self.step(tick, [], {fd: request(owner, level)})
        assert (row["tag"], row["cid"], self.payload) == (9, cid, (owner, level))
        ok = case in ("ok", "replace")
        redirected = self.flip and self.deferred
        assert m.u32(self.counter) == pid + 3 * ok
        actions = [a[0] for a in self.actions]
        expected = ["tag", "owner", "level"]
        if not self.deferred:
            expected.append("queue")
        expected.append("is_leader")
        if ok or case in ("full", "started"):
            expected += ["request_new_player", "state"]
        if ok:
            expected += ["state", "add_soldier_to_player"] * 2
            if self.deferred:
                expected.append("queue")
        assert actions == expected, (case, self.actions)
        calls = [a[2:] for a in self.actions if len(a) == 5]
        assert calls[0] == (0, cid, pid)
        if len(calls) > 1:
            assert calls[1] == (-1, cid, pid)
        if ok:
            reads = [a[2] for a in self.actions if a[0] == "state"]
            assert reads[:2] == [-1, -1] and reads[2] in (-1, 0)
            if isinstance(m, OriginalRoom):
                assert reads[2] == -1
            assert calls[2:] == [(-1, pid, pid + 1), (-1, pid, pid + 2)]
        ops = normalized(row)
        assert (
            len(ops)
            == {
                "guest": 8,
                "empty": 8,
                "wrong": 9,
                "started": 16,
                "full": 24,
                "ok": 148,
                "replace": 148,
            }[case]
        ), (case, ops)
        assert sum(key == "Print" for key, *_ in ops) == int(case == "wrong")
        borrows = [delta for key, op, delta in ops if key == "GameState" and op == "borrow"]
        assert borrows == [-1, 1] * (3 if ok else int(case in ("full", "started")))
        assert m.rq(self.other + 48) == int(redirected)
        assert m.rq(self.other + 72) == m.rq(self.other + 16) == 0
        assert events[0] == {"Tick": {"current_tick": tick}}
        if not ok:
            assert len(events) == 1 and not wires
        else:
            packet = {"BotAdded": {"connection_id": cid, "player_id": pid, "level": level}}
            common = events[1:10]
            assert [next(iter(e)) for e in common] == (
                ["PlayerInfo", "TeamInfo", "ColorInfo"]
                + ["SoldierInfo", "TeamInfo", "EntityEffectInfo"] * 2
            )
            assert common[0] == {"PlayerInfo": {"player_id": pid, "connection_id": cid}}
            assert common[1]["TeamInfo"]["entity_id"] == common[2]["ColorInfo"]["entity_id"] == pid
            for i in (1, 2):
                soldier, team, effect = common[3 * i : 3 * i + 3]
                assert soldier == {"SoldierInfo": {"soldier_id": pid + i, "player_id": pid}}
                assert team == {
                    "TeamInfo": {"entity_id": pid + i, "team": common[1]["TeamInfo"]["team"]}
                }
                assert effect == {
                    "EntityEffectInfo": {"entity_id": pid + i, "effect_type": "DeathEffect"}
                }
            assert frames(wires[GUEST]) == common and frames(wires[LEADER]) == events[1:]
            if redirected:
                assert len(events) == 10
                queued = m.rq(self.other + 32) + m.rq(self.other + 40) * 72
                assert m.rd(queued, 20) == struct.pack("<QIII", HIGH + 10, cid, pid, level)

            else:
                assert events[10:] == [packet]
            dest = "Other" if redirected else "Queue"
            assert ops[-3:] == [(dest, "borrow", -1), (dest, "borrow", 1), ("GameState", "rc", -1)]
            if self.flip:
                print(case, "alternate" if redirected else "original", self.actions)
                return common, ops[:-3]
        return events, wires, ops


def run(path, names, deferred, scenario):
    m = OriginalRoom(78901) if path is None else Room(path, 78901)
    if path is None:
        names[:] = [m.types[a][0] for _, a, _, _ in m.registry]
    t = Request(m, names, deferred)
    hello, join, *_ = duo()
    t.step(1, *hello)
    t.buffer = t.msg
    t.watch(t.buffer, 72, "packet")
    m.uc.ctl_flush_tb()
    result = [subscriber_maps(m), t.one(2, LEADER, 89, 3, "empty")]
    t.step(3, *join)
    if scenario == "swap":
        result.append(t.one(4, LEADER, 89, 0xFFFFFFFF, "replace"))
    elif scenario == "play":
        t.step(4, [], {LEADER: frame("GameStartRequest")})
        assert m.rd(m.gsm + 288, 1) == b"\x02"
        result.append(t.one(5, LEADER, 89, 3, "started"))
    else:
        result += [
            t.one(4, GUEST, 90, 3, "guest"),
            t.one(5, GUEST, 89, 3, "guest"),
            t.one(6, LEADER, 90, 3, "wrong"),
        ]
        for tick, level in enumerate(LEVELS, 7):
            result.append(t.one(tick, LEADER, 89, level, "ok"))
        result.append(t.one(15, LEADER, 89, 3, "full"))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    for key in ("player", "deferred"):
        parser.add_argument("--" + key, type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O to retain assertions")
    machines = player_elf_machines(args.player, args.deferred)
    if any(arch != 62 for arch in machines.values()):
        parser.error("expected Linux x86-64 players")
    names = []
    for scenario in ("setup", "play", "swap"):
        ref = run(None, names, False, scenario)
        for path in args.player + args.deferred:
            assert run(path, names, path in args.deferred, scenario) == ref, path
    print(
        f"PASS: original + {len(machines)} players. Each ran 3 Linux rooms, "
        "8 normal additions, 8 refusals and one selection control"
    )


if __name__ == "__main__":
    main()
