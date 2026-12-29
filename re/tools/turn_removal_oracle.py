#!/usr/bin/env python3
"""Check EntityRemoved ID ownership and the turn table through the offline client queue."""

import argparse
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE

from linux_oracle import LinuxOracle, REF_DIR, SHA256, _require, emu
from player_machine import CX, DI, DX, IP, SI, SP
from player_machine import player_elf_machines
from turn_lifetime_oracle import EmptyClient, turn_room, read_roster, words

HASH = "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&u32>"
REMOVE = (
    "<hashbrown::raw::RawTable<(u32, gw2_rebuild::graphwar_turn_manager::TurnHolder)>>"
    "::remove_entry::<hashbrown::map::equivalent_key<u32, u32, "
    "gw2_rebuild::graphwar_turn_manager::TurnHolder>::{closure#0}>"
)
# The second and third players have one soldier each. Only 101 and 102 own turns.
NOTICES = ((1010,), (103, 1030), (101, 1011), (101,), (102, 1020))


def removal_sites(m):
    enter = m.pick("::GraphwarTurnManager>::handle_entity_removed_event")
    if getattr(m, "legacy", False):
        # Legacy symbols omit the TurnHolder type. Resolve both instantiations
        # from the event handler and check the receiver and key at each call.
        from legacy_room import called

        hasher = called(m, enter, "core::hash::BuildHasher::hash_one", 1)
        remove = called(m, enter, "hashbrown::raw::RawTable<T,A>::remove_entry", 1)
        return enter, hasher, remove
    return enter, m.one(HASH), m.one(REMOVE)


class Watch:
    def __init__(self, m, previous):
        self.m, self.previous = m, previous
        self.turn = m.managers[13]
        self.arc = m.rq(self.turn + 24)
        self.lock = self.arc + 16
        self.refs = m.rq(self.turn - 24)
        self.active = False
        self.rows = []
        if isinstance(m, EmptyClient):
            pcs = (0x463580, 0x47DEC0, 0x486F20, 0x528070)
        else:
            pcs = (
                *removal_sites(m),
                m.one("__rustc::__rust_dealloc"),
            )
        for role, pc in zip(("enter", "hash", "remove", "free"), pcs):
            m.uc.hook_add(UC_HOOK_CODE, self.call, role, begin=pc, end=pc)
        m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.access)
        m.uc.ctl_flush_tb()

    def call(self, u, pc, size, role):
        m, a = self.m, self.arc
        arg = u.reg_read(SI)
        if role == "enter":
            _require(not self.active and u.reg_read(DI) == self.turn, "turn instance")
            _require(
                m.rq(arg) == (1 << 63) + 14 and not m.u32(self.lock), "EntityRemoved"
            )
            _require(m.rq(self.turn - 8) == (1 << 64) - 1, "mutable turn borrow")
            self.active = True
            self.sp, self.event = u.reg_read(SP), arg + 8
            self.eid, self.copy = m.u32(self.event), None
            self.before = read_roster(m, a)
            self.steps = [(role, hex(pc))]
            self.vec = None
            for b in LinuxOracle.buckets(m, a + 64, 40):
                if m.u32(b) == self.eid:
                    self.vec = (m.rq(b + 16), 4 * m.rq(b + 8), 4)
            return
        if not self.active:
            return
        _require(m.u32(self.lock) == 1, ("unlocked", role))
        if role == "free":
            _require(
                (u.reg_read(DI), arg, u.reg_read(DX)) == self.vec, "soldier vector"
            )
        else:
            if role == "hash":
                _require(u.reg_read(DI) == a + 96, "turn hash state")
                key = arg
            else:
                _require(arg == a + 64, "turn table")
                key = u.reg_read(CX)
            expected = self.event if self.previous else self.copy
            _require(
                key == expected and m.u32(key) == self.eid,
                (
                    "ID source",
                    role,
                    "expected event" if self.previous else "expected stack copy",
                    self.eid,
                    self.steps,
                ),
            )
        self.steps.append((role, hex(pc)))

    def access(self, u, kind, addr, size, value, _):
        if not self.active:
            return
        m = self.m
        write = kind == UC_MEM_WRITE
        if addr == self.lock and write:
            _require(
                size == 4 and value in (0, 1) and value != m.u32(addr), "turn lock"
            )
            op = "lock" if value else "unlock"
        elif addr < self.event + 4 and self.event < addr + size:
            _require(not write and addr == self.event and size == 4, "event ID access")
            _require(
                m.u32(self.lock) == int(self.previous), ("event read order", self.steps)
            )
            op = "read"
        elif (
            write
            and size == 4
            and value == self.eid
            and not m.u32(self.lock)
            and u.reg_read(SP) <= addr < self.sp
        ):
            self.copy = addr
            op = "copy"
        elif not write and addr == self.sp and u.reg_read(SP) == self.sp and size == 8:
            # The return address is consumed after the guard has been released.
            self.active = False
            _require(
                not m.u32(self.lock) and m.u32(self.event) == self.eid,
                "callback return",
            )
            expected = (
                ["lock", "hash", "read", "remove", "read"]
                if self.previous
                else ["read", "copy", "lock", "hash", "remove"]
            )
            expected = (
                ["enter"] + expected + (["free"] if self.vec else []) + ["unlock"]
            )
            _require([s for s, _ in self.steps] == expected, (self.eid, self.steps))
            after = read_roster(m, self.arc)
            kept = [r for r in self.before["entries"] if r[0] != self.eid]
            _require(
                after == dict(self.before, entries=kept), ("turn data", self.eid, after)
            )
            if not self.rows or self.vec:
                print(self.eid, " ".join(f"{s}@{p}" for s, p in self.steps))
            self.rows.append((self.eid, self.before, after))
            return
        else:
            return
        self.steps.append((op, hex(u.reg_read(IP))))


def run(m, previous=False):
    m.step(30, words(1))
    for player, team, soldiers in (
        (101, 0, (1010, 1011)),
        (102, 1, (1020,)),
        (103, 1, (1030,)),
    ):
        m.step(13, words(player, player + 500))
        m.step(24, words(player, team))
        for sid in soldiers:
            m.step(15, words(sid, player))
            m.step(24, words(sid, team))
    for pair in ((101, 1010), (101, 1011), (102, 1020)):
        m.step(43, words(*pair))
    w = Watch(m, previous)
    initial = read_roster(m, w.arc)
    _require(initial["order"] == [101, 102] and initial["current"] == 1, initial)
    _require(
        sorted(initial["entries"]) == [[101, [1010, 1011], 1], [102, [1020], 0]],
        initial,
    )
    for ids in NOTICES:
        start = len(w.rows)
        m.step(14, words(ids[0]))
        actual = tuple(row[0] for row in w.rows[start:])
        _require(actual == ids and not w.active, ("turn callbacks", actual, ids))
        _require(
            m.rq(w.turn - 24) == w.refs and m.rq(w.turn - 8) == 0,
            "released turn borrow",
        )
        _require(read_roster(m, w.arc) == w.rows[-1][2], "turn table after queue drain")
    _require(w.rows[-1][2] == dict(initial, entries=[]), "final order and cursor")
    print(
        "event key" if previous else "stack key",
        len(NOTICES),
        "notices,",
        len(w.rows),
        "callbacks",
    )
    return w.rows, m.history


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", help="Run all checks (default)")
    p.add_argument(
        "--previous",
        type=Path,
        help="Unstripped player expected to borrow the event ID",
    )
    p.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="Unstripped player expected to copy the ID before locking",
    )
    args = p.parse_args()
    if not __debug__:
        p.error("Run with assertions enabled")
    previous = [args.previous] if args.previous else []
    subjects = [(p, True) for p in previous] + [(p, False) for p in args.player]
    if any(not path.is_file() for path, _ in subjects):
        p.error("Expected an existing unstripped Linux player library")
    if subjects:
        _require(
            set(player_elf_machines(args.player, previous).values()) == {62},
            "Linux x86-64 required",
        )
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("Linux reference", SHA256)
    expected = run(EmptyClient(77))
    for path, previous in subjects:
        result = run(turn_room(path, 77), previous)
        _require(result == expected, ("rosters or serialized queue", str(path)))
        print("matched turn tables, order, cursors and serialized queue", path)


if __name__ == "__main__":
    main()
