#!/usr/bin/env python3
"""Carry one injected animation through button and draw calls in a Linux guest.

The button and animation objects share memory across calls. The optional handle
is a test input, not a claim about the installed FireButton scene. No scheduler
is emulated. Every order here is an explicit sequence at a fixed clock.
"""

import argparse
from collections import Counter
from hashlib import sha256
from itertools import permutations
import json
from pathlib import Path
from struct import pack, unpack

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from button_subscription import MUT, eq, q
from graphwar_button_oracle import METHODS
from long_press_handles import ANIM, OWNER, Draw, target
from player_machine import CX, DI, DX, SI, XMM0, player_elf_machines

NS = 10**9
LIMIT = NS // 2
GAP = 17


class Press(Draw):
    def __init__(self, path):
        super().__init__(path)
        self.ref = path is None
        self.button, self.base, self.lock, self.args = [self.alloc(n) for n in (152, 24, 32, 24)]
        self.wr(self.lock + 24, q(31))
        self.wr(self.anim + 24, q(0, self.none))
        self.guard = self.bound = None
        self.row = dict(parents=[2, 2], p=[10, 20], s=[60, 90], global_x=499.75, window_width=1001)

        def resolve(pc, suffix):
            return pc if self.ref else self.pick(suffix)

        self.down = resolve(METHODS["down"], "::GraphwarButton>::button_down")
        self.up = resolve(METHODS["up"], "::GraphwarButton>::button_up")
        self.process = resolve(METHODS["process"], "::IButton>::process")
        redraw = resolve(0x8AB760, "::CanvasItem>::queue_redraw")
        self.tick = self.virtual_tick(redraw)
        self.hook(redraw, self.redraw)
        self.hook(resolve(0x896310, "::GString as core::convert::From<&str>>::from"), lambda u: 1)
        self.hook(resolve(0x8F3A10, "<std::time::Instant>::now"), self.now)
        self.hook(resolve(0x8999F0, "::GString>::is_empty"), self.empty)
        self.hook(
            resolve(0x89D700, "<godot_core::builtin::strings::gstring::GString as core::fmt::Display>::fmt"),
            self.fmt,
        )
        self.hook(resolve(0x409D70, "::GraphwarLongPressAnimation>>::bind_mut"), self.bind)
        # Sample the linked Result encoding before replacing the synthetic guard's release.
        release = resolve(0x8CA920, "::BorrowState>::decrement_mut")
        out, state = self.alloc(32), self.alloc(32)
        self.wr(state, q(0, 1, 0, 0))
        eq(self.invoke(release, out, state), out)
        eq(self.rd(state, 32), bytes(32))
        self.release_tag = self.rq(out)
        eq(self.release_tag in (3, MUT), True)
        self.uc.ctl_flush_tb()
        self.hook(release, self.unbind)
        if self.ref:
            get = 0x4B0F20
        else:
            dis = Cs(CS_ARCH_X86, CS_MODE_64)
            [get] = [
                target(self, i) for i in dis.disasm_lite(self.rd(self.tick, 48), self.tick) if i[2] == "call"
            ]
        # Some images inline Storage::get_mut. Check which callee survives before
        # preparing either the direct storage pointer or the extra indirection.
        cell = self.ref or any(
            a == get and n.endswith("::GraphwarLongPressAnimation>>::borrow_mut") for a, n in self.symbols
        )
        if not cell:
            assert any(
                a == get and "GraphwarLongPressAnimation" in n and n.endswith("::Storage>::get_mut")
                for a, n in self.symbols
            )
        self.wr(self.args, q(self.args + (8 if cell else 16), self.args + 16, self.anim))
        self.hook(get, self.bind)
        # LLVM can split identical RTTI helpers between different callers.
        if not self.ref:
            for pc in self.sites(
                "<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::control::re_export::Control>>::check_rtti"
            ):
                if pc not in self.hooks:
                    self.hook(pc, self.control)
        init = resolve(METHODS["init"], "::IButton>::init")
        self.invoke(init, self.button, self.base)
        eq(self.u32(self.button + 0x68), self.none)
        eq(self.rq(self.button + 24), 0)
        self.tap = self.alloc(32)
        vt, sink = self.alloc(40), self.alloc(16)
        self.hook(sink, self.callback)
        self.wr(vt + 32, q(sink))
        self.wr(self.tap, q(1, vt, 2, vt))
        self.wr(self.button + 0x38, q(2, self.tap, 2))
        self.wr(self.button + 24, q(1, *ANIM, self.anim))
        print(
            "down up button-process animation-process draw",
            *(hex(x) for x in (self.down, self.up, self.process, self.tick, self.draw)),
        )

    def virtual_tick(self, redraw):
        if self.ref:
            eq(self.rq(0x9BAA60), redraw)
            return 0x430BF0
        dis = Cs(CS_ARCH_X86, CS_MODE_64)
        handlers = {
            pc
            for pc, n in self.symbols
            if n.startswith("godot_core::private::handle_fallible_call::")
            and OWNER in n
            and "::__virtual_call::virtual_fn::" in n
        }
        eq(len(handlers), 3)
        [tick] = [
            pc
            for pc in handlers
            if any(target(self, i) == redraw for i in dis.disasm_lite(self.rd(pc, 192), pc))
        ]
        return tick

    def stamps(self):
        def stamp(offset):
            ns = self.u32(offset + 8)
            if ns != self.none:
                assert ns < NS
                return self.rq(offset) * NS + ns

        return stamp(self.button + 0x60), stamp(self.anim + 24)

    def now(self, u):
        value = self.t + self.clocks * GAP
        self.clocks += 1
        self.events.append(("clock", value))
        u.reg_write(DX, value % NS)
        return value // NS

    def bind(self, u):
        eq(self.bound, None)
        eq(u.reg_read(SI), self.anim if self.op == "A" else self.button + 32)
        self.bound = self.lock
        self.wr(u.reg_read(DI), q(self.lock, self.anim, 31))
        self.events.append(("bind", self.stamps()))

    def unbind(self, u):
        eq((self.bound, self.guard, u.reg_read(SI)), (self.lock, None, self.lock + 16))
        self.wr(u.reg_read(DI), q(self.release_tag))
        self.bound = None
        self.events.append(("unbind", self.stamps()))

    def redraw(self, u):
        eq((self.bound, u.reg_read(DI)), (self.lock, self.guard + 24))
        self.events.append(("redraw", self.stamps()))

    def empty(self, u):
        eq(u.reg_read(DI), self.button + 0x90)
        self.events.append("is_empty")
        return 0

    def fmt(self, u):
        eq(u.reg_read(DI), self.button + 0x90)
        ptr = self.new(4, 1)
        self.wr(ptr, b"fire")
        self.wr(self.rq(u.reg_read(SI)), q(4, ptr, 4))
        self.events.append("format")
        return 0

    def callback(self, u):
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"fire")
        self.events.append(("hold", u.reg_read(DI), self.stamps()))

    def clock(self, u):
        start = self.stamps()[1]
        eq(self.rd(u.reg_read(DI), 12), pack("<QI", *divmod(start, NS)))
        elapsed = self.t - start
        assert elapsed >= 0
        self.events.append(("elapsed", elapsed))
        u.reg_write(DX, elapsed % NS)
        return elapsed // NS

    def draw_arc(self, u):
        eq((u.reg_read(DI), u.reg_read(SI), u.reg_read(CX)), (self.guard + 24, 30, 0))
        args = [u.reg_read(XMM0 + i) & 0xFFFFFFFF for i in range(6)]
        rgba = unpack("<4I", self.rd(u.reg_read(DX), 16))
        self.events.append(("arc", self.stamps(), *args, *rgba))

    def step(self, op, t):
        self.op, self.t, self.events = op, t, []
        self.clocks = self.parents = 0
        self.handle = None
        self.uc.reg_write(XMM0, 0)
        if op == "A":
            self.invoke(self.tick, 0, self.args)
        elif op == "D":
            self.invoke(self.draw, self.anim)
        else:
            self.invoke({"P": self.process, "+": self.down, "-": self.up}[op], self.button)
        eq((self.clocks, self.guard, self.bound, len(self.blocks)), (2 if op == "+" else 0, None, None, 0))
        return (op, self.stamps(), self.events)


def selected(step, which):
    return [ev for ev in step[2] if isinstance(ev, tuple) and ev[0] == which]


def run(vm):
    """Cross release with redraw, then interrupt and restart a pending redraw."""
    cases = {}
    totals = Counter()
    t = 12 * NS
    pairs = {}
    for delay in (LIMIT - 1, LIMIT, LIMIT + 1):
        for order in map("".join, permutations("PAD-")):
            assert vm.stamps() == (None, None)
            down = vm.step("+", t - GAP)
            eq(down[1], (t - GAP, t))
            eq(selected(down, "redraw"), [("redraw", down[1])])
            steps = {op: vm.step(op, t + delay) for op in order}
            later = [vm.step(op, t + delay) for op in "PAD"]
            eq(vm.stamps(), (None, None))
            eq([selected(s, k) for s, k in zip(later, ("hold", "redraw", "arc"), strict=True)], [[], [], []])

            def first(x, y):
                return order.index(x) < order.index(y)

            # Dispatch and redraw use different timestamps. Drawing can expire
            # only the second one, and releasing the button clears both.
            def live(op):
                return first(op, "-") and (first(op, "D") or delay <= LIMIT)

            eq(
                selected(steps["P"], "hold"),
                [("hold", i, (None, t if live("P") else None)) for i in (1, 2)] if first("P", "-") else [],
            )
            eq(selected(steps["-"], "redraw"), [("redraw", (None, None))])
            eq(selected(steps["A"], "redraw"), [("redraw", steps["A"][1])] if live("A") else [])
            arcs = selected(steps["D"], "arc")
            eq(len(arcs), 2 * first("D", "-"))
            eq(selected(steps["D"], "elapsed"), [("elapsed", delay)] if arcs else [])
            for arc in arcs:
                eq(arc[1], (t - GAP if first("D", "P") else None, t))
            eq(steps["D"][1][1], t if arcs and delay <= LIMIT else None)
            if order == "DAP-":
                pairs[delay] = (
                    arcs,
                    steps["D"][1],
                    len(selected(steps["A"], "redraw")),
                    len(selected(steps["P"], "hold")),
                )
            cases[delay, order] = [down, *steps.values(), *later]
            totals["holds"] += bool(selected(steps["P"], "hold"))
            totals["tick requests"] += bool(selected(steps["A"], "redraw"))
            totals["active draws"] += bool(arcs)
    eq((len(cases), dict(totals)), (72, {"holds": 36, "active draws": 36, "tick requests": 32}))
    eq(pairs[LIMIT][0], pairs[LIMIT + 1][0])
    eq(pairs[LIMIT][1:], ((t - GAP, t), 1, 2))
    eq(pairs[LIMIT + 1][1:], ((t - GAP, None), 0, 2))
    print("orders", len(cases), dict(totals), "identical arcs at 500ms and 500ms+1ns")

    for middle in ("", "-", "+", "-+"):
        latched = t + LIMIT // 2
        draw_at = t + LIMIT + 1
        seq = [vm.step("+", t - GAP), vm.step("A", t)]
        seq.extend(vm.step(k, latched - GAP) for k in middle)
        tail = [vm.step(k, draw_at) for k in "DAP-PAD"]
        draw, tick, process = tail[:3]
        reset = "+" in middle
        eq(
            selected(draw, "elapsed"),
            [] if middle == "-" else [("elapsed", draw_at - (latched if reset else t))],
        )
        eq(len(selected(draw, "arc")), 0 if middle == "-" else 2)
        eq(len(selected(tick, "redraw")), int(reset))
        eq(len(selected(process, "hold")), 0 if middle == "-" else 2)
        eq(vm.stamps(), (None, None))
        cases["restart", middle] = seq + tail
    count = sum(map(len, cases.values()))
    eq((len(cases), count), (76, 616))
    print("restarts", 4, "calls", count)
    data = [(key, val) for key, val in cases.items()]
    print("normalized trace", sha256(json.dumps(data, separators=(",", ":")).encode()).hexdigest())
    return cases


def negatives(vm):
    # Intervene on a timer only. Do not change the guest code or its clock.
    t = 12 * NS
    vm.step("+", t - GAP)
    vm.wr(vm.anim + 24, vm.rd(vm.button + 0x60, 12))
    drawn = vm.step("D", t + LIMIT)
    eq(selected(drawn, "elapsed"), [("elapsed", LIMIT + GAP)])
    eq(drawn[1], (t - GAP, None))
    eq(selected(vm.step("A", t + LIMIT), "redraw"), [])
    vm.step("-", t + LIMIT)

    vm.step("+", t - GAP)
    saved = vm.rd(vm.anim + 24, 12)
    vm.step("-", t)
    vm.wr(vm.anim + 24, saved)
    eq(len(selected(vm.step("D", t), "arc")), 2)
    eq(selected(vm.step("P", t), "hold"), [])
    vm.step("-", t)

    vm.step("+", t - GAP)
    saved = vm.rd(vm.button + 0x60, 12)
    vm.step("-", t)
    vm.wr(vm.button + 0x60, saved)
    eq(selected(vm.step("D", t), "arc"), [])
    eq(len(selected(vm.step("P", t), "hold")), 2)
    eq(vm.stamps(), (None, None))
    print("guest timer interventions distinguished", 3)


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--player", type=Path, default=[], action="append")
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    if set(player_elf_machines(args.player).values()) - {62}:
        ap.error("Linux x86_64 required")
    expected = None
    for path in [None, *args.player]:
        vm = Press(path)
        trace = run(vm)
        if expected is None:
            expected = trace
        else:
            eq(trace.keys(), expected.keys())
            for k, rows in trace.items():
                eq(rows, expected[k])
        if args.negative:
            negatives(vm)
    print("PASS Linux reference 1 players", len(args.player), "negative", args.negative)


if __name__ == "__main__":
    main()
