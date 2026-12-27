#!/usr/bin/env python3
"""Compare obstacle queues in Linux 2.0.60 and unstripped x86-64 player builds.

Run both clients' constructors, remote dispatch, event pumps, subscribed weak
callbacks and drops in Unicorn. Supply allocation, clock, entropy and TLS services
without starting the game or using sockets. Panic probes stop before unwinding.
Player entries come from symbols, the subscription vtable and disassembly.
Both clients must have the expected optimized Rust data layouts.
"""

import argparse
import json
import math
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP, X86_REG_RSP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, x86_const

from linux_oracle import REF_DIR, LinuxOracle, _require as check
from manager_sync_oracle import words
from player_client_machine import PLAYER_CLIENT_CTOR, PlayerRoom
from player_machine import DI, DX, SI, SP, Machine, rustc_196

ORIGINAL = REF_DIR / "game/libgraphwarrust.so"
OLD_MESSAGE = "GraphwarObstacleManager expected TickEvent"
LINUX_LOCATIONS = {
    "manager": (17, 28),
    "queue": (269, 26),
    "dig": (264, 26),
    "event": (295, 18),
}
HIGH = 1 << 63
BORROW = 2 * HIGH - 1
CELLS = 600_000
LENGTHS = {0: 4, 39: 0, 40: 24, 41: 24, 42: 28}
C = pack("<3d", 0.0, -0.0, 0.5)
A = pack("<3d", 1.0, 1.0, 0.25)
B = pack("<3d", -1.0, 1.0, 0.375)
WALL = pack("<3d", 0.0, 0.0, 5.0)


class Boundary(Exception):
    """The first panic entry, with the guest's message and source location."""


class VM(PlayerRoom):
    def __init__(self, path, seed):
        self.ref = path is None
        self.seed = seed
        # Reuse PlayerRoom's host services and event layout. Bootstrap both
        # guests here so the reference runs the same sequence as the player.
        Machine.__init__(self, ORIGINAL if self.ref else path, reference=self.ref)
        if self.ref:
            # Same absent campaign profile as the reference client probes.
            def level(u):
                u.reg_write(DX, 0xFFFFFFFF)
                return 0

            self.hooks[0x418170] = level
            self.watch(0x418170, self._dispatch)

        def site(linux, suffix):
            return linux if self.ref else self.pick(suffix)

        om = "::GraphwarObstacleManager>::"
        gsm = "::GraphwarGameStateManager>::"
        self.remote = site(
            0x3E2830, "::GraphwarRemoteEventHandler>::handle_server_remote_event"
        )
        self.qadd = site(0x3D3530, "::GraphwarEventQueue>::add_event")
        self.pump = site(0x3D3630, "::GraphwarEventHandler>::process_events")
        drop = "drop_in_place" if not self.ref and rustc_196(path) else "drop_glue"
        self.release = site(
            0x5215A0,
            f"core::ptr::{drop}::<gw2_rebuild::graphwar_game_client::GraphwarGameClient>",
        )
        self.slow = site(
            0x525830,
            "::graphwar_obstacle_manager::GraphwarObstacleManager>>>::drop_slow",
        )
        self.start = site(0x46F690, gsm + "start_game")
        self.execute = site(0x472470, gsm + "execute_results")
        self.constructor = site(
            0x517690,
            PLAYER_CLIENT_CTOR,
        )
        self.client = self.alloc(72)
        self.handler, self.modules = self.client + 8, self.client + 64
        addr = self.alloc(64)
        if not self.ref:
            self.wr(addr, words(2))  # optional address None
        self.invoke(self.constructor, self.client, addr, 0, 0, 0)
        self.queue = self.rq(self.client)
        self.invoke(self.pump, self.handler)
        check(
            self.rq(self.handler) == self.queue and self.rq(self.queue) == 24,
            "queue references",
        )
        check(self.rq(self.rq(self.modules) + 48) == 22, "client module count")
        check(
            self.u32(site(0x9C10C0, "::GraphwarIdMaker>::get_unique_id::CURRENT_ID"))
            == 70
        )

        def lookup(addr, slug):
            name = "Graphwar" + "".join(w.title() for w in slug.split("_"))
            pc = site(addr, f"::get_module_wk::<gw2_rebuild::graphwar_{slug}::{name}>")
            rc = self.invoke(pc, self.modules)
            check(self.rq(rc) == 2)
            self.wr(rc, pack("<Q", 1))  # release the temporary probe clone
            return rc + 24, pc

        self.m, self.get_obstacles = lookup(0x46EBE0, "obstacle_manager")
        self.gsm, _ = lookup(0x46C7C0, "game_state_manager")
        self.tick, _ = lookup(0x46D040, "tick_handler")
        self.arc = self.rq(self.m + 24)
        self.cells = self.rq(self.arc + 32)
        check(self.rq(self.m) == self.m - 24 and self.rq(self.m + 8) == self.queue)
        check(self.rq(self.arc + 40) == CELLS and self.mask() == b"\xff" * CELLS)
        check(self.rq(self.m - 16) == 3 and self.rq(self.arc) == 1)
        self.keys = unpack("<2Q", self.rd(self.m + 64, 16))
        # Locate the actual subscribed closure rather than passing a fabricated Weak.
        subs = [
            (self.rq(outer), self.rq(sub + 8), self.rq(self.rq(sub + 16) + 32))
            for outer in LinuxOracle.buckets(self, self.handler + 8, 56)
            for sub in LinuxOracle.buckets(self, outer + 8, 24)
            if self.rq(self.rq(sub + 8)) == self.m - 24
        ]
        [(tag, self.weak, self.cb)] = subs
        check(tag == 0 and self.cb == site(0x3F2460, om + "new::{closure#1}"))
        self.entries = {
            "callback": self.cb,
            "tick": site(0x3F1D30, om + "handle_tick_event"),
            "queue": site(0x3F20F0, om + "queue_destroy_obstacle"),
            "dig": site(0x3F1B30, om + "destroy_obstacle"),
            "add": site(0x3F17A0, om + "add_obstacle"),
            "clear": site(0x3F19A0, om + "clear_obstacles"),
            "draw": site(0x3F11E0, "::GraphwarObstacleData>::draw_circle"),
            "publish": self.qadd,
        }
        # is_destruction_queued is inlined in the remote 41 branch in each ELF.
        end = (
            0x3E3000
            if self.ref
            else min(pc for pc, _ in self.symbols if pc > self.remote)
        )
        code = list(
            Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(
                self.rd(self.remote, end - self.remote), self.remote
            )
        )
        eq = [i for i, x in enumerate(code) if x[2] == "ucomisd"]
        check(len(eq) == 3, eq)
        for i, name in zip(eq, ("x", "y", "r"), strict=True):
            check([code[i + j][2] for j in (1, 2)] == ["jne", "jp"])
            self.entries[name] = code[i][0]
        self.entries["hit"] = code[eq[-1] + 3][0]
        if self.ref:
            check(
                [self.entries[k] for k in ("x", "y", "r", "hit")]
                == [0x3E2F6F, 0x3E2F7E, 0x3E2F8D, 0x3E2F95]
            )
            check(self.rq(0x9BAC80) == self.qadd and self.rq(0x9BA5A0) == 0x528070)
        self.inline = {}
        if not self.ref:
            for tag, name in enumerate(("clear", "add", "dig", "queue"), 39):
                self.locate_publish(name, tag)
        for name, pc in self.entries.items():
            self.watch(pc, self.observe, name)
        self.watch(
            site(0x9252F0, "core::cell::panic_already_borrowed"), self.stop, "borrow"
        )
        self.watch(site(0x925660, "core::panicking::panic_fmt"), self.stop, "message")
        if not self.ref:
            self.watch(self.one("core::panicking::panic"), self.stop, "plain")
        for p, name in (
            (self.m - 8, "manager"),
            (self.arc + 16, "lock"),
            (self.queue + 16, "queue"),
        ):
            self.uc.hook_add(
                UC_HOOK_MEM_WRITE, self.change, user_data=name, begin=p, end=p
            )
        self.delivered = []
        if self.ref:
            self.watch(
                0x3D3841,
                lambda u, *_: self.delivered.append(self.rd(u.reg_read(SP) + 0x50, 72)),
            )
        else:
            self.uc.hook_add(
                UC_HOOK_MEM_WRITE,
                self.dequeue,
                begin=self.queue + 48,
                end=self.queue + 48,
            )
        self.uc.ctl_flush_tb()
        self.reset()

    def watch(self, pc, fn, name=None):
        self.uc.hook_add(UC_HOOK_CODE, fn, user_data=name, begin=pc, end=pc)

    def locate_publish(self, name, tag):
        """Find one add_event call or its inlined buffering test per producer."""
        start = self.entries[name]
        end = min(pc for pc, _ in self.symbols if pc > start)
        cs = Cs(CS_ARCH_X86, CS_MODE_64)
        cs.detail = True
        code = list(cs.disasm(self.rd(start, end - start), start))
        sites = []
        for i, ins in enumerate(code):
            if ins.mnemonic == "call":
                op = ins.operands[0]
                if op.type == X86_OP_IMM and op.imm == self.qadd:
                    sites.append(ins.address)
                elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    if self.rq(ins.address + ins.size + op.mem.disp) == self.qadd:
                        sites.append(ins.address)
            elif ins.mnemonic == "cmp":
                field, val = ins.operands
                if not (
                    field.type == X86_OP_MEM and field.size == 1
                    and field.mem.disp == 80 and not field.mem.index
                    and val.type == X86_OP_IMM and val.imm == 0
                ):
                    continue
                # The tag is the last stack write before testing buffering.
                # Sample the actual event before either queue branch runs.
                prev = code[i - 1]
                dst = prev.operands[0]
                check(
                    prev.mnemonic == "mov" and dst.type == X86_OP_MEM
                    and dst.size == 8 and dst.mem.base == X86_REG_RSP
                    and not dst.mem.index and code[i + 1].mnemonic == "je",
                    ("inline add_event", name, hex(ins.address)),
                )
                reg = getattr(x86_const, "UC_X86_REG_" + ins.reg_name(field.mem.base).upper())
                self.inline[ins.address] = (tag, reg, dst.mem.disp)
                self.entries["inline_" + name] = ins.address
                sites.append(ins.address)
        check(len(sites) == 1, ("add_event sites", name, sites))

    def stop(self, u, pc, size, name):
        a, n, loc = (u.reg_read(r) for r in (DI, SI, DX))
        if name == "borrow":
            loc, message = a, "borrow"
        else:
            if not self.ref and name == "message":
                # The player's panic_fmt encodes a static string length as
                # 2*n + 1. Plain panic takes a slice with the unencoded length.
                check(n & 1)
                n >>= 1
            check(0 < n < 256)
            message = self.rd(a, n).decode()
        p, n, line, column = unpack("<QQII", self.rd(loc, 24))
        check(
            0 < n < 256 and line > 0 and column > 0, ("panic Location", n, line, column)
        )
        raise Boundary(message, self.rd(p, n).decode(), line, column)

    def reset(self):
        self.delivered.clear()
        self.calls, self.changes, self.published, self.edits = [], [], [], []
        self.due, self.vec = None, None

    def mask(self):
        return self.rd(self.cells, CELLS)

    def pending(self):
        rows = {}
        for s in LinuxOracle.buckets(self, self.m + 32, 32):
            t, cap, p, n = unpack("<I4xQQQ", self.rd(s, 32))
            check(0 < n <= cap and self.blocks[p] == (cap * 24, 8))
            check(t not in rows)
            rows[t] = (p, cap, [self.rd(p + i * 24, 24) for i in range(n)])
        check(len(rows) == self.rq(self.m + 56))
        return rows

    def state(self):
        return {t: (cap, entries) for t, (_, cap, entries) in self.pending().items()}

    def change(self, u, kind, addr, width, value, label):
        if label == "queue" and self.rq(self.m - 8) != BORROW:
            return
        if label == "manager" and value == 0 and self.vec is not None:
            check(
                self.vec not in self.blocks,
                "detached Vec still live at manager release",
            )
        check(width == (4 if label == "lock" else 8), (label, width))
        self.changes.append((label, value if value != BORROW else -1))

    def observe(self, u, pc, size, name):
        a, b = u.reg_read(DI), u.reg_read(SI)
        if pc in self.inline:
            expected, reg, offset = self.inline[pc]
            a, b = u.reg_read(reg) + 24, u.reg_read(SP) + offset
            check(self.rq(b) == HIGH + expected, ("inline tag", name, hex(pc)))
            name = "publish"
        lock, queue = self.u32(self.arc + 16), self.rq(self.queue + 16)
        if name == "publish":
            tag = self.rq(b) - HIGH
            if tag not in (39, 40, 41, 42):
                return
            check(a == self.queue + 24 and queue == BORROW and lock == int(tag == 39))
            data = self.rd(b + 8, LENGTHS[tag])
            self.published.append((tag, data))
            if tag == 42:
                t = self.u32(b + 32)
                check(
                    self.pending()[t][2][-1] == data[:24], "published before insertion"
                )
            else:
                if tag == 41 and self.due is not None:
                    check(self.vec in self.blocks and self.due not in self.pending())
                self.edits.append(self.mask())
            name += str(tag)
        elif name == "callback":
            check(
                a == self.weak
                and self.rq(self.m - 8) == getattr(self, "busy", 0)
                and not lock
            )
            self.calls.append(name)
            return
        elif name == "draw":
            check(a == self.cells and b == CELLS and lock == 1)
        elif name in ("x", "y", "r", "hit"):
            check(not lock and not queue)
        else:
            check(a == self.m and not lock)
            if name == "tick":
                self.due = self.u32(b + 8)
                row = self.pending().get(self.due)
                self.vec = row[0] if row else None
            if name == "dig" and self.due is not None:
                check(
                    self.due not in self.pending() and self.vec in self.blocks,
                    "must detach the bucket before digging and keep its vector live",
                )
        check(self.rq(self.m - 8) == BORROW and self.rq(self.m - 24) == 2, name)
        self.calls.append(name)

    def run(self, commands):
        self.reset()
        for tag, data in commands:
            if tag in ("start", "execute"):
                self.invoke(getattr(self, tag), self.gsm)
            elif tag == 0:
                self.invoke(self.qadd, self.queue + 24, self.event(0, data))
            else:
                self.invoke(
                    self.remote, self.event(tag, data), self.client, self.modules
                )
        self.invoke(self.pump, self.handler)
        check(self.rq(self.queue + 48) == self.rq(self.queue + 72) == 0)
        check(
            self.rq(self.m - 8)
            == self.rq(self.queue + 16)
            == self.u32(self.arc + 16)
            == 0
        )
        check(
            self.rq(self.m - 24) == self.rq(self.arc) == 1 and self.rq(self.m - 16) == 3
        )
        check(self.rq(self.m + 24) == self.arc and self.rq(self.arc + 32) == self.cells)
        if self.vec:
            check(self.vec not in self.blocks)
        events = []
        for raw in self.delivered:
            t = unpack("<Q", raw[:8])[0] - HIGH
            if t in LENGTHS:
                events.append((t, raw[8 : 8 + LENGTHS[t]]))
        check([e for e in events if e[0]] == self.published)
        check(self.calls.count("draw") == sum(e[0] in (40, 41) for e in events))
        return (
            events,
            self.state(),
            self.calls,
            self.changes,
            self.mask(),
            self.edits,
            self.rd(self.gsm + 288, 1)[0],
            self.u32(self.gsm + 280),
        )

    def finish(self, retained):
        pending = self.pending()
        ctrl, mask = self.rq(self.m + 32), self.rq(self.m + 40)
        check(mask > 0 and pending)
        table = ctrl - 32 * (mask + 1)
        watched = {
            self.cells: "cells",
            self.arc: "arc",
            table: "table",
            self.m - 24: "manager",
        }
        watched.update({p: "vec" + str(t) for t, (p, _, _) in pending.items()})
        check(watched.keys() <= self.blocks.keys())
        if retained:
            clone = self.invoke(self.get_obstacles, self.modules)
            check(clone == self.m - 24 and self.rq(clone) == 2)
        k = len(self.frees)
        self.invoke(self.release, self.client)
        if retained:
            check(
                self.rq(clone) == 1
                and self.pending() == pending
                and watched.keys() <= self.blocks.keys()
            )
            check(self.rq(self.queue) == 1 and self.rq(self.rq(self.modules)) == 0)
            # Model the last external Rc decrement, then run its actual slow drop path.
            ptr = self.alloc(8)
            self.wr(ptr, pack("<Q", clone))
            self.wr(clone, pack("<Q", 0))
            self.invoke(self.slow, ptr)
        order = [watched[p] for p in self.frees[k:] if p in watched]
        check(len(order) == len(watched) and not watched.keys() & self.blocks.keys())
        check(
            order[:2] == ["cells", "arc"] and order[-2:] == ["table", "manager"], order
        )
        return order


def queue(x, tick):
    return 42, x + words(tick)


def tick(t):
    return 0, words(t)


def exercise(path, seed, trace):
    a, b = VM(None, seed), VM(path, seed)
    check(a.keys == b.keys, ("map keys", a.keys, b.keys))
    if trace:
        print(
            "map keys",
            a.keys,
            "sites",
            *({k: hex(p) for k, p in v.entries.items()} for v in (a, b)),
        )
    total = Counter()
    serial = 0

    def step(*commands, events=None, phase=None):
        nonlocal serial
        serial += 1
        left, right = a.run(commands), b.run(commands)
        for key, x, y in zip(
            (
                "events",
                "buckets",
                "calls",
                "borrow/lock",
                "mask",
                "mask at emit",
                "phase",
                "turn",
            ),
            left,
            right,
            strict=True,
        ):
            check(x == y, (seed, serial, commands, key))
        out, pending, calls, changes, mask, edits, state, turn = left
        total.update(calls)
        total["edits"] += len(edits)
        if events is not None:
            check(out == events, (serial, commands, out, events))
        if phase is not None:
            check((state, turn) == phase, (serial, state, turn))
        if trace:
            print(
                json.dumps(
                    dict(
                        step=serial,
                        seed=seed,
                        commands=commands,
                        events=out,
                        calls=calls,
                        writes=changes,
                        pending={k: len(v[1]) for k, v in sorted(pending.items())},
                        mask=sha256(mask).hexdigest(),
                        edits=[sha256(e).hexdigest() for e in edits],
                        state=state,
                        turn=turn,
                    ),
                    default=bytes.hex,
                )
            )
        return left

    def echo(circle, suppressed):
        e = (41, circle)
        before = a.state()
        mask = a.mask()
        row = step(e, events=[] if suppressed else [e])
        check(row[1] == before, "remote 41 changed pending buckets")
        check(("hit" in row[2]) == suppressed)
        if suppressed:
            check(row[4] == mask and row[3] == [("manager", -1), ("manager", 0)])
        return row

    # Run #7's real end-turn closure twice on a 22-module client with just the
    # role byte set to server. No map generator, handshake or solver is assumed.
    for vm in (a, b):
        vm.wr(vm.gsm + 284, b"\1")
    step((30, words(1)))
    for i in range(2):
        step(
            (13, words(i + 1, i + 11)),
            (15, words(i + 21, i + 1)),
            (24, words(i + 1, i)),
            (24, words(i + 21, i)),
        )
    step((57, words(1, 2)), (40, WALL))
    step(("start", b""), phase=(2, 0))
    step(queue(A, 501))
    vec = [v.pending()[501][0] for v in (a, b)]
    step(("execute", b""), phase=(5, 0))
    for t, phase in ((1, (2, 1)), (2, (6, 2)), (302, (6, 2)), (303, (1, 2))):
        if t == 2:
            step(("execute", b""), phase=(5, 1))
        for v in (a, b):
            v.wr(v.tick + 64, words(t))
        step(tick(t), events=[tick(t)], phase=phase)
    clear, wall = (39, b""), (40, WALL)
    step(clear, wall, events=[clear, wall])
    step(("start", b""), phase=(2, 0))
    check([v.pending()[501][0] for v in (a, b)] == vec)
    check(echo(A, True)[4][320520] == 0)
    # The injected event intentionally disagrees with the #1 clock (303).
    row = step(tick(501), events=[tick(501), (41, A)])
    check(not row[1] and row[4][320520] == 255)
    echo(A, False)
    for vm in (a, b):
        vm.wr(vm.gsm + 284, b"\0")  # restore client role
    if trace:
        print(
            "turn boundary: 2 turns, EndingGame at 2, Setup at 303, clear/start, same Vec to 501"
        )

    # Test FIFO, duplicates, growth, stale keys, multiple matching ticks and
    # the exact instant at which a remote echo starts carving a second crater.
    step(clear, wall)
    same = [A, B, A, C, B, A, A, B, C]
    caps = []
    for circle in same:
        cmd = queue(circle, 77)
        caps.append(step(cmd, events=[cmd])[1][77][0])
    check(caps == [4] * 4 + [8] * 4 + [16], caps)
    step(queue(A, 78))
    step(tick(79), events=[tick(79)])
    echo(C, True)
    row = step(tick(77), events=[tick(77)] + [(41, p) for p in same])
    check(
        row[1] == {78: (4, [A])}
        and row[2] == ["callback", "tick"] + ["dig", "draw", "publish41"] * 9
    )
    check(
        row[3]
        == [("manager", -1)]
        + [("lock", 1), ("lock", 0), ("queue", -1), ("queue", 0)] * 9
        + [("manager", 0)]
    )
    # Compare each crater against the mask directly before it. A repeats
    # at index 2, the normal shot radius (C) at index 8.
    for name, j, size, sample in (
        ("A", 2, 28, (315517, 43, 78)),
        ("C", 8, 56, (290496, 58, 103)),
    ):
        before, after = row[5][j - 1], row[5][j]
        rim = [i for i, (x, y) in enumerate(zip(before, after, strict=True)) if x != y]
        check(
            len(rim) == size
            and (rim[0], before[rim[0]], after[rim[0]]) == sample
            and all(0 < before[i] < after[i] < 255 for i in rim),
            (name, "repeat must change blend bytes without flipping occupancy"),
        )
        if trace:
            print(
                "repeat",
                name,
                "rim",
                len(rim),
                "sample",
                rim[0],
                before[rim[0]],
                after[rim[0]],
            )
    if trace:
        print(
            "same tick: capacities",
            caps,
            "and 9 ordered digs, stale/late/wrap and pre-pump echoes checked",
        )
    step(tick(77), events=[tick(77)])
    echo(A, True)
    echo(C, False)
    step(tick(78), events=[tick(78), (41, A)])
    echo(A, False)
    row = step(
        tick(80), queue(B, 80), (41, B), events=[tick(80), queue(B, 80), (41, B)]
    )
    check(
        row[2]
        == [
            "queue",
            "publish42",
            "x",
            "y",
            "r",
            "hit",
            "callback",
            "tick",
            "dig",
            "draw",
            "publish41",
        ]
    )
    check(not row[1])
    step(queue(B, 80))
    step(tick(81), events=[tick(81)])
    echo(B, True)
    step(tick(80), events=[tick(80), (41, B)])
    step(queue(A, 0xFFFFFFFF), queue(C, 0))
    step(tick(0), events=[tick(0), (41, C)])
    step(tick(0xFFFFFFFF), events=[tick(0xFFFFFFFF), (41, A)])
    if trace:
        print(
            "same tick: capacities",
            caps,
            "and 9 ordered digs, stale/late/wrap and pre-pump echoes checked",
        )

    # Ordered f64 equality including signed zeros, one-ULP misses and synthetic
    # NaNs. Non-finite tests send guest events directly, never JSON packets.
    step(queue(C, 90), queue(A, 90))
    echo(pack("<3d", -0.0, 0.0, 0.5), True)
    for j in range(3):
        vals = list(unpack("<3d", A))
        vals[j] = math.nextafter(vals[j], math.inf)
        echo(pack("<3d", *vals), False)
        vals[j] = float("nan")
        nan = pack("<3d", *vals)
        step(queue(nan, 91 + j))
        echo(nan, False)
    step(tick(90), events=[tick(90), (41, C), (41, A)])
    if trace:
        print(
            "ordered equality: signed zero hit, 3 one-ULP misses, 3 synthetic NaN misses"
        )

    # At least 17 occupied, distinct keys force the scan past the first SIMD
    # control group. Probe every key, remove alternating buckets and try again.
    circles = [pack("<3d", -2.25 + i / 8.0, -1.5, 0.25) for i in range(20)]
    step(*(queue(p, 1000 + i) for i, p in enumerate(circles)))
    counts = [echo(p, True)[2].count("x") for p in circles]
    check(max(counts) > 16 and len(set(counts)) == len(circles), counts)
    for i in range(0, len(circles), 2):
        step(tick(1000 + i), events=[tick(1000 + i), (41, circles[i])])
    for i, p in enumerate(circles):
        echo(p, bool(i % 2))
    check(len(a.pending()) == len(b.pending()) == 13)
    if trace:
        print(
            "scan: 23 distinct keys, max x checks",
            max(counts),
            "then 10 removals and all 20 echoes repeated",
        )
    retained = seed == 77
    order = a.finish(retained)
    check(order == b.finish(retained))
    check(serial == 107 and total["edits"] == 51, (seed, serial, total))
    if trace:
        print(
            "last manager release",
            "held past client" if retained else "inside client",
            order,
        )
    print(
        "seed",
        seed,
        "paired",
        serial,
        "steps",
        serial * CELLS,
        "end-of-step mask bytes",
        dict(total),
    )
    return serial


def conflict(path, mode):
    m = VM(path, 77)
    m.run([(40, WALL), queue(A, 1), queue(B, 1)])
    before = m.mask()
    m.reset()
    if mode == "manager":
        m.busy = 1
        m.wr(m.m - 8, pack("<Q", 1))
    if mode in ("queue", "dig"):
        m.wr(m.queue + 16, pack("<Q", 1))
    cmd = (41, A) if mode == "event" else tick(1)
    try:
        if mode == "queue":
            m.invoke(m.remote, m.event(*queue(C, 1)), m.client, m.modules)
        else:
            m.invoke(m.cb, m.weak, m.event(*cmd))
    except Boundary as e:
        message, file, line, column = e.args
    else:
        raise AssertionError(("missing panic boundary", mode))
    check(not m.published and m.u32(m.arc + 16) == 0)
    check(
        file
        == (
            "src/weak_caller.rs"
            if mode == "manager"
            else "src/graphwar_obstacle_manager.rs"
        )
    )
    if m.ref:
        check((line, column) == LINUX_LOCATIONS[mode], (mode, file, line, column))
    if mode != "event":
        check(message == "borrow", (mode, message))
    elif m.ref:
        check(message == "explicit panic", (mode, message))
    state = m.state()
    check(
        state
        == ({} if mode == "dig" else {1: (4, [A, B, C] if mode == "queue" else [A, B])})
    )
    check(
        m.calls
        == {
            "event": ["callback", "tick"],
            "manager": ["callback"],
            "queue": ["queue"],
            "dig": ["callback", "tick", "dig", "draw"],
        }[mode],
        m.calls,
    )
    check((before != m.mask()) == (mode == "dig"))
    if mode == "dig":
        check(
            m.mask()[320520] == 255 and m.mask()[320480] == 0,
            "only the first crater drawn",
        )
    print(mode, message, f"{file}:{line}:{column}", m.calls)
    return message, (state, m.mask(), m.calls, m.changes)


def compare(path, *, previous, trace):
    """Allow only the known wrong-event diagnostic to differ on the old build."""
    label = "previous" if previous else "player"
    print(label, path)
    total = sum(exercise(path, seed, trace) for seed in (77, 12345))
    for mode in LINUX_LOCATIONS:
        original, left = conflict(None, mode)
        actual, right = conflict(path, mode)
        check(left == right, (label, mode, "pre-unwind state mismatch"))
        expected = OLD_MESSAGE if previous and mode == "event" else original
        check(actual == expected, (label, mode, "expected", expected, "got", actual))
    print(
        "PASS",
        label,
        total,
        "paired steps, 4 pre-unwind states,",
        "legacy non-Tick diagnostic confirmed"
        if previous
        else "non-Tick diagnostic matches",
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument(
        "--player",
        type=Path,
        help="require the original explicit panic on a non-Tick event",
    )
    ap.add_argument(
        "--previous",
        type=Path,
        help="require the exact pre-fix diagnostic as a negative control",
    )
    ap.add_argument(
        "--trace",
        action="store_true",
        help="print hook sites, per-step JSON and drop order",
    )
    args = ap.parse_args()
    if not __debug__ or not (args.player or args.previous):
        ap.error("provide --player and/or --previous with assertions enabled")
    for path in (args.player, args.previous):
        if path and (not path.is_file() or path.samefile(ORIGINAL)):
            ap.error(f"expected a separate unstripped Linux player library, got {path}")
    if args.player and args.previous and args.player.samefile(args.previous):
        ap.error("--player and --previous must be different builds")
    if args.previous:
        compare(args.previous, previous=True, trace=args.trace)
    if args.player:
        compare(args.player, previous=False, trace=args.trace)


if __name__ == "__main__":
    main()
