#!/usr/bin/env python3
"""Check Linux game-state handle lifetimes against 2.0.60 and an optional old player.

Run unstripped x86-64 player ELFs in Unicorn. Use the real client registry,
Weak callbacks, lookups, event queue, fire_functions and execute_results.
Inject the server flag, clock and minimal vectors. Invoke only the selected
subscriber and inspect its queue before other subscribers consume it. The
timeout has a pending ID but no active shooter, so the solver returns no paths.
For each role, construct a second manager with and without an outstanding
queue reader. In separate guests also inject Weak::new() for states 2 and 4.
Stop the four controlled failures at panic entry, without unwinding or resuming.
Compare the ordering and distinctness of Location sites, not line numbers
across builds. Use --trace for the addresses in each particular build.
"""

import argparse
import gc
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from game_client_oracle import HIGH
from linux_oracle import LinuxOracle, SHA256, _require as check
from manager_sync_oracle import words
from player_client_machine import PlayerRoom
from player_machine import DI, SI, DX, IP, rustc_196
from state_callbacks_oracle import Probe
from state_slot_oracle import GET, TAGS, TRANSITIONS

GSM = "::GraphwarGameStateManager>::"
MAX = 2**64 - 1
NAMES = (
    "tick",
    "new_connection",
    "entity_removed",
    "connection_removed",
    "function_points",
    "skin_graphics_info",
    "chat_message",
)


class Panic(Exception):
    """Stop the guest at the first Rust error entry."""


def slots(m):
    return sorted(
        (m.u32(s), m.rq(e), m.rq(s + 8), m.rq(m.rq(s + 16) + 32))
        for e in LinuxOracle.buckets(m, m.handler + 8, 56)
        for s in LinuxOracle.buckets(m, e + 8, 24)
    )


class Run:
    def __init__(self, path, verbose):
        m = self.m = Probe() if path is None else PlayerRoom(path, 77)
        self.ref = path is None
        self.verbose = verbose
        self.g = m.gsm
        self.q = m.queue
        self.log = []
        self.pending = None
        self.location = None
        self.ptr = dict(
            Turn=m.managers[13],
            Tick=m.tick,
            Player=m.managers[4] if self.ref else m.manager("player_manager"),
        )
        self.new = self.pc(GSM + "new", 0x477BC0)
        self.set = self.pc(GSM + "set_state", 0x4780C0)
        self.hook(self.set, "set")
        self.hook(self.pc("::GraphwarEventQueue>::add_event", 0x3D3530), "push")
        self.hook(
            self.pc("::GraphwarEventHandler>::subscribe_to_event", 0x3D38F0),
            "subscribe",
        )
        self.hook(self.pc("core::cell::panic_already_borrowed", 0x9252F0), "borrow_mut")
        self.hook(self.pc("core::option::unwrap_failed", 0x925410), "unwrap")
        if not self.ref and any(
            n == "core::option::expect_failed" for _, n in m.symbols
        ):
            self.hook(m.one("core::option::expect_failed"), "expect")
        self.hook(
            self.pc(
                "::get_module_wk::<gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager>",
                GET["Turn"][0],
            ),
            "Turn",
        )
        self.hook(
            self.pc(
                "::get_module_wk::<gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager>",
                GET["Player"][0],
            ),
            "Player",
        )
        for method in ("fire_functions", "execute_results"):
            self.hook(self.pc(GSM + method, TRANSITIONS[method][0]), method)
        self.hook(self.pc("__rustc::__rust_dealloc", 0x528070), "free")
        self.callbacks = {
            tag: (fn, env) for _, tag, env, fn in slots(m) if m.rq(env) == self.g - 24
        }
        check(tuple(self.callbacks) == TAGS, self.callbacks)
        check(m.rq(self.g + 216) == self.q and m.rq(self.g + 208) == self.g - 24)
        self.none = m.rq(self.g + 168)
        # The disconnect reason is Option<String>. Check its discriminant
        # against the compiler before using it to construct a guest event.
        want = HIGH if self.ref or rustc_196(path) else MAX
        check(self.none == want, ("disconnect reason", hex(self.none), hex(want)))
        self.focus = None
        self.active = False
        for kind, data in self.ptr.items():
            self.watch(data - 24, kind)
        for field, offset in (
            ("state", 288),
            ("pending", 88),
            ("players", 40),
            ("back", 192),
        ):
            self.watch(self.g + offset, field)
        m.uc.ctl_flush_tb()

    def pc(self, suffix, original):
        return original if self.ref else self.m.pick(suffix)

    def hook(self, pc, kind):
        self.m.uc.hook_add(UC_HOOK_CODE, self.enter, kind, begin=pc, end=pc)

    def watch(self, p, kind):
        self.m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, kind, begin=p, end=p + 7)

    def record(self, event):
        if self.focus:
            p = self.ptr[self.focus]
            event += f"@{self.m.rq(p - 24)}/{self.m.rq(p - 8)}"
        if self.verbose:
            print(f"  {self.m.uc.reg_read(IP):#x} {event}")
        self.log.append(event)

    def write(self, u, access, p, size, value, kind):
        if not self.active:
            return
        if kind in self.ptr:
            if kind == self.focus:
                check(size == 8 and p == self.ptr[kind] - 24)
                self.record(f"rc={value}")
        elif kind == "state":
            check(size == 1 and p == self.g + 288)
            self.record(f"state={value}")
        elif kind == "back" and self.focus == "Tick":
            # Sample the deadline payload, independent of a combined Option store.
            if p <= self.g + 196 and p + size >= self.g + 200:
                self.record(f"back={value >> (8 * (self.g + 196 - p)) & 0xFFFFFFFF}")
        elif (kind == "pending" and self.pending) or (kind == "players" and value == 1):
            self.record(f"{kind}={value}")

    def enter(self, u, pc, size, kind):
        if not self.active:
            return
        m = self.m
        d, s, x = map(u.reg_read, (DI, SI, DX))
        if kind in ("borrow_mut", "unwrap", "expect"):
            f, n, line, col = struct.unpack(
                "<QQII", m.rd(x if kind == "expect" else d, 24)
            )
            check(
                0 < n < 1024
                and m.rd(f, n).endswith(b"src/graphwar_game_state_manager.rs")
            )
            self.location = (line, col)
            self.record(kind)
            raise Panic()
        if kind == "free":
            if d != self.pending:
                return
            check((s, x) == (4 * m.rq(self.g + 72), 4))
        elif kind == "set":
            if d != self.g:  # A second instance constructed on this handler.
                check(m.rq(d - 8) == MAX)
                self.record(f"initial={s & 255},weak={m.rq(d - 16)}")
            return
        elif kind == "subscribe":
            check(d == m.handler and 0 < x < 64)
            kind = m.rd(s, x).decode()
        elif kind == "push":
            check(d == self.q + 24 and m.rq(self.q + 16) == MAX)
            tag = m.rq(s) - HIGH
            self.published.append(tag)
            kind = f"push={tag}"
            if tag == 30:
                kind += f"/{m.rd(s + 8, 1)[0]}"
            elif tag == 33:
                check(m.u32(s + 8) == 100)
        elif kind in self.ptr:
            check(d == self.g + 224 and m.rq(self.q + 16) == 0)
        else:
            check(d == self.g and m.rq(self.g - 8) == MAX)
        self.record(kind)

    def call(self, label, focus, fn, *args, error=False):
        m = self.m
        self.focus, self.log, self.published = focus, [], []
        self.active = True
        check(m.rq(self.q + 48) == 0)
        try:
            result = m.invoke(fn, *args)
        except Panic:
            check(error, (label, self.location))
            result = None
        else:
            check(not error, (label, "expected a panic"))
        finally:
            self.active = False
        check(
            all(
                m.rq(d - 24) == 1 and m.rq(d - 8) == 0
                for d in (*self.ptr.values(), self.g)
            )
        )
        cap, buf, head, count = struct.unpack("<4Q", m.rd(self.q + 24, 32))
        check(count <= cap and count <= 8)
        rows = [buf + 72 * ((head + i) % cap) for i in range(count)]
        tags = [m.rq(b) - HIGH for b in rows]
        check(tags == self.published, (label, self.log, tags))
        if 14 in tags:
            check(
                sorted(m.u32(b + 8) for b in rows if m.rq(b) == HIGH + 14) == [80, 81]
            )
        # Only scalar events are queued here. Isolate the next subscriber call.
        if not error:
            check(m.rq(self.q + 16) == 0)
            m.wr(self.q + 48, bytes(8))
        print(label, *self.log, *([self.location] if self.location else []))
        return result

    def ids(self, offset, *values):
        m = self.m
        n = len(values)
        check(m.rq(self.g + offset) == 0)
        p = m.alloc(n * 4) if self.ref else m.new(n * 4, 4)
        m.wr(p, words(*values))
        m.wr(self.g + offset, struct.pack("<3Q", n, p, n))

    def event(self, tag, value):
        body = words(value)
        if tag == 6:
            body = struct.pack("<3Q", self.none, 0, 0) + body
        ptr = self.m.alloc(72)
        self.m.wr(ptr, (struct.pack("<Q", HIGH + tag) + body).ljust(72, b"\0"))
        return (*self.callbacks[tag], ptr)

    def ctor(self, role, conflict):
        m = self.m
        before = slots(m)
        c = m.rq(self.g + 224)
        for p in (self.q, c + 8):  # Supply owned queue Rc and container Weak.
            m.wr(p, struct.pack("<Q", m.rq(p) + 1))
        if conflict:
            m.wr(self.q + 16, struct.pack("<Q", 1))
        rc = self.call(
            f"new({role}, reader={int(conflict)})",
            None,
            self.new,
            m.handler,
            self.q,
            c,
            role,
            error=conflict,
        )
        after = slots(m)
        check(after[: len(before)] == before)
        added = after[len(before) :]
        check(len(added) == sum(k.endswith("_event") for k in self.log))
        if conflict:
            check(m.rq(self.q + 16) == 1 and self.log[-1] == "borrow_mut")
            if self.ref:
                check(self.location == (256, 26))
        else:
            check(
                m.rq(rc + 8) == 9
                and m.rq(rc + 16) == 0
                and m.rd(rc + 312, 1)[0] == role
            )
            check(tuple(tag for _, tag, env, _ in added if m.rq(env) == rc) == TAGS)
        return self.log

    def normal(self):
        m, g = self.m, self.g
        for k in range(3):
            m.step(13, words(80 + k, 7 + k // 2))
        result = {}
        m.wr(g + 288, b"\2")
        m.wr(m.tick + 64, words(1200))
        m.wr(m.rq(self.ptr["Turn"] + 24) + 56, words(1, 1200))
        self.ids(72, 100)
        for role, now in ((0, 1200), (1, 1199), (1, 1200)):
            m.wr(g + 284, bytes([role]))
            name = f"tick({role},{now})"
            self.call(name, "Turn", *self.event(0, now))
            result[name] = self.log
        check(m.rd(g + 288, 1) == b"\5" and m.rq(g + 88) == 0)
        self.call("end_turn", "Tick", *self.event(0, 1201))
        result["end_turn"] = self.log
        check(m.rd(g + 288, 1) == b"\6" and m.rd(g + 192, 8) == words(1, 1500))
        m.wr(g + 192, bytes(8))
        m.wr(g + 288, b"\4")
        self.ids(24, 7, 8, 7)
        self.ids(96, 7, 7)
        self.call("disconnect", "Player", *self.event(6, 7))
        result["disconnect"] = self.log
        check(m.rq(g + 40) == 1 and m.u32(m.rq(g + 32)) == 8 and m.rq(g + 112) == 0)
        check(m.rd(g + 288, 1) == b"\5" and m.rq(g + 160) == 2)
        # Replace the pending vector twice, using actual TurnInfo and set_state.
        for state, sid in ((2, 27), (4, 28)):
            m.invoke(
                self.pc("::GraphwarTurnManager>::set_turn", 0x4638F0),
                self.ptr["Turn"],
                7,
                sid,
            )
            check(m.rq(self.q + 48) == 1)
            m.wr(self.q + 48, bytes(8))
            self.pending = m.rq(g + 80)
            name = f"set_state({state})"
            self.call(name, "Turn", self.set, g, state)
            result[name] = self.log
            check(m.rq(g + 88) == 1 and m.u32(m.rq(g + 80)) == sid)
        return result

    def missing(self, state):
        m = self.m
        m.wr(self.g + 224, struct.pack("<Q", MAX))  # Weak::new() sentinel.
        self.call(f"empty_weak({state})", "Turn", self.set, self.g, state, error=True)
        check(
            self.log[:-1] == [f"state={state}@1/0", f"push=30/{state}@1/0", "Turn@1/0"]
        )
        check(m.rd(self.g + 288, 1)[0] == state and m.rq(self.q + 16) == 0)
        check(self.log[-1] in ("unwrap@1/0", "expect@1/0"))
        if self.ref:
            check(self.location == {2: (223, 113), 4: (230, 113)}[state])
        return self.log, self.location


def exercise(path, previous, verbose):
    print("reference " + SHA256 if path is None else str(path))
    print("event@strong/borrow before operation, rc=N is the incoming strong count")
    run = Run(path, verbose)
    cases = run.normal()
    for role in (0, 1):
        cases[f"new{role}"] = run.ctor(role, False)
    del run
    gc.collect()
    # Fresh guests isolate the deliberately interrupted calls.
    for role in (0, 1):
        cases[f"reader{role}"] = Run(path, verbose).ctor(role, True)
        gc.collect()
    locations = []
    for state in (2, 4):
        log, where = Run(path, verbose).missing(state)
        cases[f"missing{state}"] = log
        locations.append(where)
        gc.collect()
    check((locations[0] == locations[1]) == previous, locations)
    for role in (0, 1):
        initial = f"initial={role},weak={9 if previous else 2}"
        subs = [name + "_event" for name in NAMES]
        pushed = f"push=30/{role}"
        check(
            cases[f"new{role}"]
            == (subs + [initial, pushed] if previous else [initial, pushed] + subs)
        )
        check(
            cases[f"reader{role}"]
            == (subs if previous else []) + [initial, "borrow_mut"]
        )
    for state in (2, 4):
        check(
            cases[f"missing{state}"][-1] == ("expect@1/0" if previous else "unwrap@1/0")
        )
        check(
            cases[f"set_state({state})"]
            == [
                f"state={state}@1/0",
                f"push=30/{state}@1/0",
                "Turn@1/0",
                "rc=2@1/0",
                "free@2/1",
                "pending=1@2/1",
                "rc=1@2/0",
            ]
        )
    check(
        cases["tick(0,1200)"]
        == cases["tick(1,1199)"]
        == ["Turn@1/0", "rc=2@1/0", "rc=1@2/0"]
    )
    turn = 1 if previous else 2
    players = 3 if previous else 2
    for event in ("fire_functions", "push=33", "execute_results"):
        check(f"{event}@{turn}/0" in cases["tick(1,1200)"], event)
    check(f"back=1500@{turn}/0" in cases["end_turn"])
    check(cases["disconnect"].count("push=14@3/0") == 2)
    for event in ("players=1", "execute_results", "push=73"):
        check(f"{event}@{players}/0" in cases["disconnect"], event)
    return cases


def main():
    if not __debug__:
        raise SystemExit("Run without -O so the client layout checks are enabled")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--player", required=True, type=Path)
    p.add_argument(
        "--previous", type=Path, help="also require the pre-fix lifetime differences"
    )
    p.add_argument(
        "--trace", action="store_true", help="include each observed instruction address"
    )
    args = p.parse_args()
    truth = exercise(None, False, args.trace)
    if args.previous:
        old = exercise(args.previous, True, args.trace)
        delta = {name for name in truth if old[name] != truth[name]}
        check(
            delta
            == {
                "tick(1,1200)",
                "end_turn",
                "disconnect",
                "new0",
                "new1",
                "reader0",
                "reader1",
                "missing2",
                "missing4",
            },
            delta,
        )
        print("previous differs:", *sorted(delta))
    actual = exercise(args.player, False, args.trace)
    for name, expected in truth.items():
        check(actual[name] == expected, (name, expected, actual[name]))
    print(
        f"{len(truth)} Linux state cases match, including four controlled panic entries"
    )


if __name__ == "__main__":
    main()
