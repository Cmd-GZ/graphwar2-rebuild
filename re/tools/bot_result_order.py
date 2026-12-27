#!/usr/bin/env python3
"""Compare Linux bot result ownership and event order at handle_tick.

Run client initialization, bot registration, TurnInfo, mpsc send/receive,
queue writes and receiver teardown in each ELF. Supply two synthetic results
instead of running a worker. Keep the sender alive to isolate receiver drop.
Stub spawn and join, stopping a forced join Err
at Rust's error handler before unwinding. No threads or networking are used.
"""

import argparse
import gc
import hashlib
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from bot_exit_receiver import Client, pack, rows
from game_client_oracle import HIGH
from linux_oracle import SHA256, _require as check
from player_machine import BotLaunch, BotResultPoll, BotResultSend, DI, SI, DX, IP, SP, R8
from state_callbacks_oracle import Probe

PREVIOUS = "b81a8fdd6026f10fb3c947fce666b3185b43fd9f4eb9b82ec833cd981e31d619"
U64 = (1 << 64) - 1
MANAGER = "::GraphwarComputerPlayerManager>::"
SOURCE = "src/graphwar_computer_player_manager.rs"
ERROR = "Failed to join computer player thread."
UNWRAP = "called `Result::unwrap()` on an `Err` value"


class JoinError(Exception):
    pass


class Run:
    def __init__(self, path):
        self.player = bool(path)
        m = self.m = Client(path, 77) if path else Probe(77)
        self.tracking = False
        self.sent = {}
        if path:
            self.invoke, self.queue, self.pump = m.invoke, m.qadd, m.pump
            self.manager = m.manager("computer_player_manager")
            add = m.pick(MANAGER + "add_computer_player")
            self.launcher = BotLaunch(m)
            spawn = self.launcher.entry
            self.tick = m.pick(MANAGER + "handle_tick")
            self.send = BotResultSend(m)
            self.mailbox = BotResultPoll(m, self.tick)
            recv = self.mailbox.call
            joins = m.sites("<std::thread::lifecycle::JoinInner<()>>::join")
            panic = m.one("core::result::unwrap_failed")
            free = m.one("__rustc::__rust_dealloc")
            discard = m.hooks[free]

            def observe(u):
                self.free(u)
                return discard(u)

            m.hooks[free] = observe
        else:
            self.invoke, self.queue, self.pump = m.invoke_sparse, 0x3D3530, 0x3D3630
            self.manager = m.managers[18]
            add, spawn, self.tick = 0x478FC0, 0x438D20, 0x4785F0
            self.send, recv, joins = 0x3F27D0, 0x3F99E0, [0x43AA80]
            panic = m.rq(0x9BA678)
            check(panic == 0x925430 and m.rq(0x9BA5A0) == 0x528070)
            m.trace(0x528070, lambda u, _: self.free(u))
        for pc, fn in [(spawn, self.spawn), *((p, self.join) for p in joins)]:
            if path:
                m.hooks[pc] = fn
                m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)
            else:
                m.hook(pc, fn)
        self.invoke(add, self.manager, 7, 3, 10, 5, 5)
        self.invoke(self.pump, m.handler)
        [self.bot] = rows(m, self.manager + 24, 120)
        self.slot = self.bot + 8
        self.idle = self.send.idle if path else 3
        check(m.u32(self.bot) == 7 and m.rq(self.slot) == self.idle, "bot idle receiver")
        self.ev = m.alloc(72)
        observe_sites = [(self.queue, "push"), (recv, "poll"), (panic, "panic")]
        if path:
            observe_sites.append((m.pick("::bot_workers::Registry>::retire"), "retire"))
        for pc, label in observe_sites:
            m.uc.hook_add(UC_HOOK_CODE, self.visit, begin=pc, end=pc, user_data=label)
        for addr, name in [(self.slot, "clear"), (self.slot + 16, "take"), (m.queue + 16, "borrow")]:
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=addr, end=addr, user_data=name)
        m.uc.ctl_flush_tb()

    def spawn(self, u):
        m = self.m
        p = self.launcher.job(m, u) if self.player else m.rq(u.reg_read(SP) + 8)
        check(struct.unpack("<6I", m.rd(p + 104, 24)) == (7, self.soldier, 3, 10, 5, 5))
        check(m.rq(p + 32) == 600000 and m.rq(p + 56) == 0)
        check(self.sender is None and m.rq(p) == 1)
        self.sender = m.alloc(16)
        m.wr(self.sender, m.rd(p, 16))
        self.channel = m.rq(p + 8)
        m.wr(u.reg_read(DI), pack(7, 0, 0))
        return u.reg_read(DI)

    def turn(self, soldier):
        m = self.m
        self.soldier, self.sender = soldier, None
        m.wr(self.ev, struct.pack("<QII", HIGH + 43, 7, soldier))
        self.invoke(self.queue, m.queue + 24, self.ev)
        self.invoke(self.pump, m.handler)
        check(self.sender and m.rd(self.slot, 40) == pack(1, self.channel, 7, 0, 0))
        self.rx = self.channel + 0x188
        check(m.rq(self.rx) == 1 and m.u32(self.bot + 48) == soldier)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=self.rx, end=self.rx, user_data="rx")
        m.uc.ctl_flush_tb()

    def deliver(self, value):
        m = self.m
        self.sent = {}

        def block(name, data):
            p = m.new(len(data), 8) if self.player else m.alloc(len(data))
            m.wr(p, data)
            self.sent[p] = (name, len(data))
            return p

        # As in computer_player_oracle, index zero wins despite a higher second score.
        self.token = struct.pack("<Qd", 17, value)
        t0 = block("tokens0", self.token)
        t1 = block("tokens1", struct.pack("<Qd", 0, 0.0))
        self.data = (
            pack(1, t0, 1)
            + struct.pack("<ddII", 12.5, 10.0, 1, 0)
            + pack(1, t1, 1)
            + struct.pack("<ddII", 500.0, 3.0, 0, 0)
        )
        self.vec = pack(2, block("population", self.data), 2)
        arg = m.alloc(24)
        m.wr(arg, self.vec)
        if self.player:
            self.send.inject(m, self.sender, self.channel, arg)
        else:
            out = m.alloc(24)
            self.invoke(self.send, out, self.sender, arg)
            check(m.rq(out) == HIGH, "channel send")

    def saved(self, occupied):
        m = self.m
        [s] = [p for p in rows(m, self.bot + 56, 88) if m.u32(p) == self.soldier]
        # The winner must be a deep copy even on the first delivery.
        winner = m.rq(s + 16)
        check(winner not in self.sent and m.rd(winner, 16) == self.token)
        check(m.rd(s + 24, 32) == self.data[16:48])
        if occupied:
            check(m.rd(s + 56, 24) == self.vec and m.rd(m.rq(s + 64), 96) == self.data)
        else:
            check(m.rq(s + 72) == 0)

    def record(self, event, pc):
        m = self.m
        state = m.rq(self.slot)
        check(state in (1, self.idle), hex(state))
        self.events.append((event, pc, state == 1))

    def free(self, u):
        if self.tracking and u.reg_read(DI) in self.sent:
            name, size = self.sent[u.reg_read(DI)]
            check((u.reg_read(SI), u.reg_read(DX)) == (size, 8))
            self.record(name, self.m.rq(u.reg_read(SP)))

    def join(self, u):
        m = self.m
        check(self.tracking and m.rd(u.reg_read(DI), 24) == pack(7, 0, 0))
        check(m.rq(m.queue + 16) == 0 and m.rq(m.queue + 48) == 2 and m.rq(self.rx) == 1)
        if m.rq(self.slot) == 1:
            check(m.rq(self.slot + 16) == 0, "join before taking handle")
        self.record("join", u.reg_read(IP))
        u.reg_write(DX, 0)
        return int(self.fail)

    def write(self, u, access, addr, size, value, label):
        if not self.tracking:
            return
        check(size == 8, (label, size))
        if label == "borrow":
            check((self.m.rq(addr), value) in ((0, -1), (U64, 0)))
            label = "borrow" if value else "release"
        else:
            check(value & U64 == (self.idle if label == "clear" else 0), (label, value))
        if label == "take":
            # ThreadData::drop in the player may take an already empty handle.
            if any(e == "take" for e, _, _ in self.events):
                check(self.player and self.m.rq(addr) == 0)
                label = "reset-empty"
            else:
                check(self.m.rq(addr) == (0 if self.no_handle else 7))
        self.record(label, u.reg_read(IP))

    def visit(self, u, pc, size, label):
        if not self.tracking:
            return
        m = self.m
        check(label != "retire", "completed job sent to detached worker registry")
        if label == "panic":
            p, n, line, column = struct.unpack("<QQII", m.rd(u.reg_read(R8), 24))
            check(n < 256 and u.reg_read(SI) < 256)
            path = m.rd(p, n).decode()
            message = m.rd(u.reg_read(DI), u.reg_read(SI)).decode()
            self.panic = (message, path, line, column)
            self.record(label, m.rq(u.reg_read(SP)))
            raise JoinError()
        if label == "push":
            check(u.reg_read(DI) == m.queue + 24 and m.rq(m.queue + 16) == U64)
            label += str(m.rq(u.reg_read(SI)) - HIGH)
            pc = m.rq(u.reg_read(SP))
            self.saved(self.occupied)
        elif self.player:
            self.mailbox.check_args(m, u, self.slot, self.channel)
        else:
            check(u.reg_read(SI) == self.slot)
        self.record(label, pc)

    def requests(self):
        m = self.m
        cap, buf, head, n = struct.unpack("<4Q", m.rd(m.queue + 24, 32))
        check(n <= 2 and n <= cap and m.rq(m.queue + 72) == 0)
        out = []
        for i in range(n):
            p = buf + 72 * ((head + i) % cap)
            tag = m.rq(p) - HIGH
            check(tag in (34, 32))
            if tag == 34:
                check(m.rq(p + 24) < 64)
                out.append((tag, m.u32(p + 32), m.rd(m.rq(p + 16), m.rq(p + 24)).decode()))
            else:
                out.append((tag, m.u32(p + 8)))
        return out

    def describe(self, event, pc, active):
        # "ret" is the caller's saved return PC, not the call instruction.
        poll = "call" if self.player else "entry"
        site = {"poll": poll, "join": "entry", "return": "tick"}.get(event, "write")
        if event in ("push34", "push32", "tokens0", "tokens1", "population", "panic"):
            site = "ret"
        return f"{event}@{site}:{pc:x}/{'Some' if active else 'None'}"

    def run(self, case, previous, trace):
        m = self.m
        self.fail, self.occupied = case == "join-err", case == "occupied"
        self.no_handle = case == "no-handle"
        ready = case not in ("idle", "pending")
        if case in ("pending", "occupied", "no-handle", "join-err"):
            self.turn({"pending": 101, "occupied": 101, "no-handle": 102, "join-err": 103}[case])
        if self.no_handle:
            m.wr(self.slot + 16, pack(0))
        if ready:
            self.deliver(3.0001 if self.occupied else 3.0)
        self.events, self.panic = [], None
        m.wr(self.ev, pack(HIGH, 1))
        self.tracking = True
        try:
            self.invoke(self.tick, self.manager, self.ev)
            self.record("return", self.tick)
        except JoinError:
            check(self.fail)
        finally:
            self.tracking = False
        requests = self.requests()
        names = [event for event, _, _ in self.events]
        if trace:
            print(case, " ".join(self.describe(*item) for item in self.events))
        print(case, requests, self.panic or "")
        check(requests == ([(34, 7, "3.00"), (32, 7)] if ready else []))
        check(m.rq(m.queue + 16) == 0)
        if not ready:
            check(names == (["poll", "return"] if case == "pending" else ["return"]))
            if case == "pending":
                check(m.rd(self.slot, 40) == pack(1, self.channel, 7, 0, 0))
            return
        self.saved(self.occupied)
        drops = [] if self.occupied else ["tokens0", "tokens1", "population"]
        join = [] if self.no_handle else ["join"]
        if previous:
            expected = ["poll", *drops, "borrow", "push34", "push32", "release", "clear", *join]
            expected += ["panic"] if self.fail else ["rx", "return"]
        else:
            expected = [
                "poll",
                "borrow",
                "push34",
                "release",
                "borrow",
                "push32",
                "release",
                "take",
                *join,
            ]
            reset = ["reset-empty"] if "reset-empty" in names else []
            expected += ["panic"] if self.fail else [*drops, *reset, "rx", "clear", "return"]
        check(names == expected, (case, names, expected))
        for i, (_, _, active) in enumerate(self.events):
            check(active == ("clear" not in names[:i]), (case, i))
        if self.fail:
            message, path, line, column = self.panic
            check(path == SOURCE and message == (UNWRAP if previous else ERROR))
            if previous or not self.player:
                check((line, column) == ((652, 31) if previous else (248, 48)))
            check(line > 0 and column > 0 and m.rq(self.rx) == 1)
            check(m.rq(self.slot) == (self.idle if previous else 1))
            if not previous:
                check(m.rq(self.slot + 16) == 0)
        else:
            check(m.rq(self.slot) == self.idle and m.rq(self.rx) == 0)
            self.invoke(self.pump, m.handler)


def suite(path, previous, trace):
    if previous:
        check(hashlib.sha256(path.read_bytes()).hexdigest() == PREVIOUS, "old player digest")
    print("previous" if previous else "player" if path else "Linux " + SHA256)
    run = Run(path)
    for name in ("idle", "pending", "vacant", "occupied", "no-handle", "join-err"):
        run.run(name, previous, trace)
    del run
    gc.collect()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--trace", action="store_true")
    p.add_argument("--previous", type=Path, help="also verify the pinned pre-fix behavior")
    p.add_argument("--player", type=Path, help="verify an unstripped Linux player")
    args = p.parse_args()
    check(__debug__, "assertions required by imported oracles")
    suite(None, False, args.trace)
    if args.previous:
        suite(args.previous, True, args.trace)
    if args.player:
        suite(args.player, False, args.trace)


if __name__ == "__main__":
    main()
