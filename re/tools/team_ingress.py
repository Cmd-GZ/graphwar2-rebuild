#!/usr/bin/env python3
"""Exercise team dispatch, queuing and owner removal in real 22-module clients.

No socket, decoder or server thread. Issue 11 against the same module table
as the broadcasts. Once per image, change only an input id at the queue's
exclusive borrow to distinguish an early read from a later move. --previous
requires the old late read, --player the original early read. Verify the
subsequent callbacks against each client's actual subscription and owner order.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from unicorn import (
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    arm64_const as a,
    x86_const as x,
)

from history_recording_pair import ArmRoom, LinuxRoom, arm_targets
from linux_oracle import LinuxOracle
from macos_history import tsv
from player_machine import player_elf_machines, rustc_196

HIGH = 1 << 63
MASK = HIGH * 2 - 1
LARGE = 0xFFFFFFF1
SMALL = 3
BOTH = {100: LARGE, 200: SMALL}
SOLDIERS = {101: 100, 201: 200, 102: 100, 202: 200}
MANAGERS = ("Player", "Soldier", "Team", "Color", "GameState")


class Android(ArmRoom):
    def _do_import(self, name):
        if name == "syscall" and self.uc.reg_read(a.UC_ARM64_REG_X0) == 278:
            # Same deterministic getrandom input as PlayerRoom.
            p, n = (self.uc.reg_read(r) for r in (a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2))
            assert n <= 256
            self.wr(p, bytes(range(n)))
            return n
        return super()._do_import(name)


def check_pump(initial, actual, order, before, after, victim):
    """Compare each append/pop, accounting for the pending switch after 14."""
    players, soldiers, teams, colors = (d.copy() for d in before)
    expected = []
    pending = initial.copy()
    if victim:
        assert initial[0] == (14, victim)
        assert players == BOTH and soldiers == SOLDIERS
        assert teams == {100: 1, 101: 1, 102: 1, 200: 0, 201: 0, 202: 0}
        assert set(colors) == set(BOTH)
        assert initial[1:] == [(24, 100, 1), (61, 100, colors[100])] + [
            (24, sid, 1) for sid, owner in soldiers.items() if owner == 100
        ]

    def enqueue(row):
        pending.append(row)
        expected.append(("add", row))

    while pending:
        row = pending.pop(0)
        expected.append(("pop", row))
        if row[0] != 14:
            continue
        k = row[1]
        colors.pop(k, None)
        for owner in order:
            if owner == "Team" and k in teams:
                del teams[k]
                enqueue((25, k))
            elif owner == "Player" and k in players:
                cid = players.pop(k)
                if cid not in players.values():
                    enqueue((6, cid))
            elif owner == "Soldier":
                for sid, player in list(soldiers.items()):
                    if player == k:
                        enqueue((14, sid))
                    if player == k or sid == k:
                        del soldiers[sid]
    assert actual == expected, ("queue trace", actual, expected)
    assert after == (players, soldiers, teams, colors), ("post-pump tables", after)
    if victim:
        remaining = 300 - victim
        assert set(teams) == {remaining, remaining + 1, remaining + 2}
        assert set(players) == set(colors) == {remaining}


def reject_changes(initial, actual, order, before, after, victim):
    def reject(*args):
        try:
            check_pump(*args)
        except AssertionError:
            return
        raise AssertionError("accepted altered cascade")

    reject(initial, actual, order, before, after, 300 - victim)
    reject(initial, actual, order[::-1], before, after, victim)
    reject(initial, actual, order, before, before, victim)
    for i, (op, _) in enumerate(actual):
        if op == "add":
            reject(initial, actual[:i] + actual[i + 1 :], order, before, after, victim)
    assert sum(op == "add" for op, _ in actual) == 6


class Room:
    def __init__(self, arm, path, previous):
        self.previous = previous
        self.none = HIGH if not path or rustc_196(path) else MASK
        self.pc = a.UC_ARM64_REG_PC if arm else x.UC_X86_REG_RIP
        g = self.g = (Android if arm else LinuxRoom)(path)
        self.up = (
            g.pick(
                "::GraphwarRemoteEventHandler>::handle_client_remote_event::<std::net::tcp::TcpStream>"
            )
            if path
            else 0x3E3AD0
            if arm
            else 0x3DEE00
        )
        self.callbacks = {}
        for owner in MANAGERS:
            name = f"Graphwar{owner}Manager"
            if path:
                label = f"::{name}>::subscribe_to_events_event_handler::"
                # In legacy builds resolve the closure by the installed event.
                pcs = arm_targets(g.names, label + "{closure#0}")
                if owner == "GameState" and len(pcs) == 1:
                    pcs = arm_targets(g.names, label + "{closure#1}")
            else:
                (row,) = [
                    r
                    for r in tsv("manager_callbacks.tsv")
                    if r["owner"] == name and r["consumer"] == "new_connection_event"
                ]
                pcs = {int(row["android_body" if arm else "linux_body"], 16)}
            self.callbacks[owner] = pcs
        self.event, self.stream = g.alloc(72), g.alloc(16)
        self.in_remove = False
        self.count = self.adds = self.pops = 0
        self.sites = {}
        g.uc.hook_add(
            UC_HOOK_MEM_READ, self.read, begin=self.event, end=self.event + 71
        )
        self.open()

    def open(self):
        g = self.g
        g.open_client()

        def registered(tag):
            (b,) = [
                b for b in LinuxOracle.buckets(g, g.handler + 8, 56) if g.rq(b) == tag
            ]
            return [
                (g.rq(g.rq(v + 16) + 32), g.rq(g.rq(v + 8)))
                for v in LinuxOracle.buckets(g, b + 8, 24)
            ]

        rc = self.rc = {"Queue": g.queue}
        for owner, pcs in self.callbacks.items():
            (p,) = [r for pc, r in registered(5) if pc in pcs]
            rc[owner] = p
            offset = 208 if owner == "GameState" else 0
            assert unpack("<3Q", g.rd(p + 24 + offset, 24)) == (
                p,
                g.queue,
                g.rq(g.modules),
            )
            assert unpack("<3Q", g.rd(p, 24)) == (1, 9 if offset else 4, 0)
        assert len(set(rc.values())) == 6
        self.order = [
            k
            for _, p in registered(14)
            for k in ("Player", "Soldier", "Team")
            if rc[k] == p
        ]
        assert sorted(self.order) == ["Player", "Soldier", "Team"]
        self.table = g.rq(rc["Team"] + 48) + 24
        self.gsm = rc["GameState"] + 24
        assert g.rd(self.gsm + 284, 1) == g.rd(self.gsm + 288, 1) == b"\0"
        assert self.tables() == ({}, {}, {}, {}) and not self.queued()
        for k, p in rc.items():
            g.uc.hook_add(UC_HOOK_MEM_WRITE, self.changed, k, begin=p, end=p + 23)
        g.uc.hook_add(
            UC_HOOK_MEM_WRITE,
            self.changed,
            "Mutex",
            begin=self.table - 8,
            end=self.table - 5,
        )
        g.uc.ctl_flush_tb()

    def tables(self):
        g = self.g

        def rows(table, size):
            d = {
                g.u32(p): int.from_bytes(g.rd(p + 4, size), "little")
                for p in LinuxOracle.buckets(g, table, 8)
            }
            assert len(d) == g.rq(table + 24)
            return d

        return (
            rows(self.rc["Player"] + 48, 4),
            rows(self.rc["Soldier"] + 48, 4),
            rows(self.table, 1),
            rows(self.rc["Color"] + 48, 3),
        )

    def payload(self, p):
        g = self.g
        tag = g.rq(p) - HIGH
        if tag == 6:
            assert g.rq(p + 8) == self.none
            return tag, g.u32(p + 32)
        k = g.u32(p + 8)
        if tag in (14, 25):
            return tag, k
        if tag == 30:
            return tag, k & 255
        n = {13: 4, 15: 4, 24: 1, 61: 3}[tag]
        return tag, k, int.from_bytes(g.rd(p + 12, n), "little")

    def queued(self):
        g = self.g
        cap, b, h, n = unpack("<4Q", g.rd(g.queue + 24, 32))
        assert n <= cap and not g.rq(g.queue + 72) and not g.rd(g.queue + 80, 1)[0]
        return [self.payload(b + 72 * ((h + i) % cap)) for i in range(n)]

    def record(self, u, op):
        self.ops.append(op)
        self.locations.append(f"{op}={u.reg_read(self.pc):#x}")

    def read(self, u, op, p, n, v, _):
        if self.in_remove and p <= self.event + 8 < p + n:
            self.record(u, "id")
            self.key_pc = u.reg_read(self.pc)

    def changed(self, u, op, p, n, v, owner):
        val = v & MASK
        if owner == "Mutex":
            assert n == 4 and val < 2
            if not self.pumping:
                self.record(u, "M+" if val else "M-")
            return
        offset = p - self.rc[owner]
        if not self.pumping:
            effect = {
                (0, 2): "+",
                (0, 1): "-",
                (16, MASK): "W",
                (16, 1): "R",
                (16, 0): "/",
            }[offset, val]
            self.record(u, owner[0] + effect)
        if owner != "Queue":
            return
        assert n == 8 and offset == 16 and val in (MASK, 0)
        if val:
            self.prior = self.queued()
            if self.in_remove:
                self.lock_pc = u.reg_read(self.pc)
                if self.change is not None:
                    self.g.wr(self.event + 8, pack("<I", self.change))
                    self.change = None
        else:
            now = self.queued()
            if len(now) > len(self.prior):
                assert self.prior == now[:-1]
                row = now[-1]
                if row[0] in (24, 25):
                    assert (
                        self.g.u32(self.table - 8) == 1
                        and self.g.rq(self.rc["Team"] + 16) == MASK
                    )
                    team = self.tables()[2].get(row[1])
                    assert team == (row[2] if row[0] == 24 else None)
                self.trace.append(("add", row))
                self.adds += 1
            elif self.prior:
                assert self.prior[1:] == now
                self.trace.append(("pop", self.prior[0]))
                self.pops += 1
            else:
                assert now == []

    def invoke(self, tag, key, value=0, change=None):
        g = self.g
        self.ops, self.trace, self.locations = [], [], []
        self.change, self.pumping, self.in_remove = change, tag == 0, tag == 14
        if self.pumping:
            g.invoke(g.pump, g.handler)
        else:
            self.count += 1
            g.wr(
                self.event, pack("<QII56x", HIGH + tag, key, 0 if tag == 11 else value)
            )
            if tag == 11:
                g.invoke(self.up, value, self.event, self.stream, g.client, g.modules)
            else:
                g.invoke(g.remote, self.event, g.client, g.modules)
        assert self.change is None
        self.in_remove = False
        assert not g.u32(self.table - 8) and not g.rq(g.queue + 16)
        for owner in MANAGERS:
            p = self.rc[owner]
            assert g.rq(p) == 1 and not g.rq(p + 16)

    def pump(self, victim=None, negative=False):
        rows, before = self.queued(), self.tables()
        self.invoke(0, 0)
        assert not self.queued()
        args = rows, self.trace, self.order, before, self.tables(), victim
        check_pump(*args)
        if victim:
            print(
                "remove",
                victim,
                "read/lock",
                hex(self.key_pc),
                hex(self.lock_pc),
                "callback order",
                self.order,
                "remaining team",
                sorted(self.tables()[2]),
            )
            if negative:
                reject_changes(*args)

    def dispatch(self, tag, key, value=0, change=None):
        before = self.queued()
        players, soldiers, teams, colors = self.tables()
        setup = self.g.rd(self.gsm + 288, 1) == b"\x01"
        self.invoke(tag, key, value, change)
        # P(layer), G(ameState), T(eam), C(olor), S(oldier), Q(ueue).
        # +/- acquire/drop Rc, W/R borrow, / release, M+/- lock/unlock.
        ops = ""
        rows = []
        if tag == 11:
            ops = "P+ PR P/ P-"
            if players and min(players.values()) == value:
                ops += " G+ GW"
                if setup:
                    ops += " T+ TW M+ M- T/"
                    if key in teams:
                        ops += " TW M+ QW Q/ M- T/ C+ CW QW Q/ C/ S+ SR"
                        target = teams[key] ^ 1
                        teams[key] = target
                        self.paint(key, target, colors)
                        rows = [(24, key, target), (61, key, colors[key])]
                        for sid, owner in soldiers.items():
                            if owner == key:
                                teams[sid] = target
                                rows.append((24, sid, target))
                                ops += " TW M+ QW Q/ M- T/"
                        ops += " S/ S- C-"
                    ops += " T-"
                ops += " G/ G-"
        elif tag in (13, 15):
            k = "P" if tag == 13 else "S"
            ops = f"{k}+ {k}W QW Q/ {k}/ {k}-"
            (players if tag == 13 else soldiers)[key] = value
            rows = [(tag, key, value)]
        elif tag in (24, 25):
            ops = "T+ TW M+"
            if tag == 24:
                teams[key] = value
                rows = [(tag, key, value)]
            elif teams.pop(key, None) is not None:
                rows = [(tag, key)]
            if rows:
                ops += " QW Q/"
            ops += " M- T/ T-"
        elif tag == 14:
            ops = "QW id Q/" if self.previous else "id QW Q/"
            rows = [(tag, change if self.previous and change is not None else key)]
        else:
            assert tag == 30 and key == 1 and self.g.rd(self.gsm + 288, 1) == b"\1"
            ops = "G+ GW QW Q/ G/ G-"
            rows = [(tag, key)]
        assert self.ops == ops.split(), ("borrow sequence", tag, self.ops, ops)
        if tag in (11, 24, 25) and len(self.locations) > len(self.sites.get(tag, ())):
            self.sites[tag] = self.locations
        assert (
            self.trace == [("add", row) for row in rows]
            and self.queued() == before + rows
        ), (tag, rows, self.trace)
        assert self.tables() == (players, soldiers, teams, colors), (
            tag,
            self.tables(),
            rows,
        )

    def paint(self, key, target, colors):
        g = self.g
        (palette,) = [
            p
            for p in LinuxOracle.buckets(g, self.rc["Color"] + 96, 32)
            if g.rd(p, 1)[0] == target
        ]
        assert g.rq(palette + 24) == 6
        ptr = g.rq(palette + 16)
        choices = {int.from_bytes(g.rd(ptr + 3 * i, 3), "little") for i in range(6)}
        value = self.tables()[3][key]
        assert len(choices) == 6 and value in choices - set(colors.values())
        colors[key] = value

    def partial(self):
        s = self.dispatch
        k = 0xFFFFFFFF
        s(11, k, LARGE)
        s(13, 100, LARGE)
        s(24, k, 1)
        s(11, k, LARGE)  # Still connecting.
        s(30, 1)
        s(24, k, 1)
        s(11, k, LARGE)  # Team entry but no player entry for k.
        s(25, k)
        s(25, k)
        s(11, k, LARGE)  # No team entry.
        self.pump()

    def cascade(self, change, negative):
        s = self.dispatch
        s(30, 1)
        for key, conn in BOTH.items():
            s(13, key, conn)
            s(24, key, 1)
        for sid, key in SOLDIERS.items():
            s(15, sid, key)
            s(24, sid, 1)
        s(11, 100, LARGE)  # The second connection is already leader.
        s(11, 100, SMALL)
        s(11, 200, SMALL)
        self.pump()
        snapshot = (self.order, [tuple(t.items()) for t in self.tables()], self.trace)
        s(14, 100, change=change)
        # Pending 14 has not affected the roster yet.
        s(11, 100, SMALL)
        victim = 200 if change and self.previous else 100
        self.pump(victim, negative and change is not None)
        remaining = 300 - victim
        s(11, remaining, BOTH[victim])  # Departed connection.
        s(11, victim, BOTH[remaining])  # Missing team.
        s(11, remaining, BOTH[remaining])
        self.pump()
        return snapshot


def check_image(arm, path, previous, negative):
    calls = adds = pops = 0
    sites = {}
    for case in ("partial", "normal", "changed"):
        r = Room(arm, path, previous)
        if case == "partial":
            print(
                "Android" if arm else "Linux",
                sha256(path.read_bytes()).hexdigest() if path else "original",
                "previous" if previous else "early",
                hex(r.up),
                hex(r.g.remote),
            )
            r.partial()
        elif case == "normal":
            baseline = r.cascade(None, False)
        else:
            observed = r.cascade(200, negative)
            assert observed == baseline, "different starting subscriptions or roster"
        for tag, pcs in r.sites.items():
            if len(pcs) > len(sites.get(tag, ())):
                sites[tag] = pcs
        calls += r.count
        adds += r.adds
        pops += r.pops
        del r
        gc.collect()
    assert calls == 52 and adds == pops == 79
    if not path:
        for tag in (11, 24, 25):
            print(tag, *sites[tag])
    print(
        calls,
        "remote calls",
        adds,
        "adds",
        pops,
        "pops",
        9 if negative else 0,
        "rejected",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    machines = player_elf_machines(args.player, args.previous)
    for arm in (False, True):
        check_image(arm, None, False, args.negative)
    for group, previous in ((args.player, False), (args.previous, True)):
        for path in group:
            check_image(machines[path] == 183, path, previous, args.negative)


if __name__ == "__main__":
    main()
