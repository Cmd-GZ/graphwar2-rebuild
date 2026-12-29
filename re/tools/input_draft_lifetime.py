"""Trace the lifetime of LineEdit text across draft delivery and font updates.

Run the installed callbacks on synthetic clients. Model deferred execution
explicitly, without claiming a real frame schedule or starting a bot.
"""

import argparse
import json
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (
    UC_ARM64_REG_X2 as X2,
    UC_ARM64_REG_X8 as X8,
    UC_ARM64_REG_X29 as FP,
)

from input_signal_lifetime import (
    DI,
    DX,
    FORCE,
    PROCESS,
    Q,
    SI,
    SIZE,
    SP,
    SUBMIT,
    Input,
    Player,
    check,
    observed,
    registrations,
    state,
)
from input_size_peer import Android, X0, X1
from input_turn_transitions import actor, change, formula, trace


def expected(text, old):
    events = ["get", "format", "gstring", "width", "viewport", "font"]
    if text:
        events.insert(6 if old else 2, "string")
    return events


def verify(events, text, old=False):
    check(events == expected(text, old), ("input sizing", events, text[:20], old))


def arm():
    """Observe the Android callsites, before the mocked engine callees."""
    a = Android()
    events = []
    ptr = 0

    def hit(u, pc, *_):
        nonlocal ptr
        if pc == 0x44A5D4:
            n, ptr, size = struct.unpack("<3Q", a.rd(u.reg_read(FP) - 0x50, 24))
            check(
                n == size == len(a.text.encode()) and a.rd(ptr, size) == a.text.encode()
            )
        elif pc == 0x44A5E8:
            check(
                ptr and u.reg_read(X0) == ptr and u.reg_read(X1) == len(a.text.encode())
            )
            check(u.reg_read(X2) == 1)
        elif pc == 0x44A60C:
            check(
                a.rq(u.reg_read(X0)) == 0x311
                and u.reg_read(X8) == a.rq(a.rq(0x8AED10) + 0x11E0)
            )
        events.append(calls[pc])

    calls = {
        0x44A594: "get",
        0x44A5D4: "format",
        0x44A5E8: "string",
        0x44A60C: "gstring",
        0x44A640: "width",
        0x44A674: "viewport",
        0x44A8B8: "font",
    }
    for pc in calls:
        a.uc.hook_add(UC_HOOK_CODE, hit, begin=pc, end=pc)
    check(
        a.rd(0x44A5E8, 4) == struct.pack("<I", 0x94000000 | (0x4D93F4 - 0x44A5E8) >> 2)
    )
    result = []
    for text in TEXTS:
        events.clear()
        result.append(a.run_font(text, 120, 996))
        verify(events, text)
    print("Android original", len(result), "font lifetimes")
    return result


class Sizes:
    """Identify each String by the allocation emitted from Display::fmt."""

    def __init__(self, m, old):
        self.old = old
        self.active = None
        self.observed = []
        self.drops = set()
        orig = isinstance(m, Input)
        hooks = m.hook_funcs if orig else m.hooks
        table = m.rq(0x9BA6B0) if orig else m.layout.binding
        log = m.log

        def add(*op):
            if op[0] == "size":
                check(self.active is None or "font" in self.active)
                self.active = []
                self.observed.append((self.active, m.text))
            if self.active is not None and op[0] in ("get", "font"):
                if op[0] == "get" and "font" in self.active:
                    self.active = None
                else:
                    self.active.append(op[0])
            return log(*op)

        m.log = add

        def wrap(pc, name):
            old_hook = hooks[pc]

            def call(u):
                result = old_hook(u)
                if self.active is not None and "font" not in self.active:
                    if name == "format":
                        cap, p, n = struct.unpack("<3Q", m.rd(m.rq(u.reg_read(SI)), 24))
                        check(
                            cap == n == len(m.text.encode())
                            and m.rd(p, n) == m.text.encode()
                        )
                        if n:
                            check(p not in self.reads)
                            self.reads[p] = (n, self.active)
                    elif name == "gstring" and m.rq(u.reg_read(DI)) != 0x31416:
                        return result
                    self.active.append(name)
                return result

            hooks[pc] = call

        self.reads = {}
        self.released = set()

        def freed(u):
            p = u.reg_read(DI)
            check(p not in self.released, "duplicate drop of tracked text")
            if p not in self.reads:
                return
            n, events = self.reads.pop(p)
            check(u.reg_read(SI) == n and u.reg_read(DX) == 1)
            self.released.add(p)
            events.append("string")
            self.drops.add(m.rq(u.reg_read(SP)))

        if orig:
            check(m.rq(0x9BA5A0) == 0x528070)
            trace(m, 0x528070, freed)
        else:
            drop = m.pick("__rustc::__rust_dealloc")
            dealloc = hooks[drop]

            def release(u):
                freed(u)
                return dealloc(u)

            hooks[drop] = release
        wrap(m.rq(table + 0x11E0), "gstring")
        wrap(0x8925F0 if orig else m.pick("::Control>::get_size"), "width")
        wrap(
            0x8ACD90 if orig else m.pick("::CanvasItem>::get_viewport_rect"), "viewport"
        )
        display = "<godot_core::builtin::strings::gstring::GString as core::fmt::Display>::fmt"
        wrap(0x89D700 if orig else m.pick(display), "format")
        m.uc.ctl_flush_tb()

    def finish(self, count):
        check(not self.reads and len(self.observed) == count, self.observed)
        for events, text in self.observed:
            verify(events, text, self.old)
        self.active = None
        self.observed.clear()


TEXTS = ("", "x", "x + 4", "π" * 6, "汉" * 5, "𝑥" * 4, "a\0b", "x" * 4096)


def prepare(tables, path, local, *, player_cls=Player):
    if path is None:
        m = Input(tables, local)
        for name, off in (("edit", 0x58), ("submit", 0x68)):
            check(m.rq(m.editor + off + 8) == tables[name])
    else:
        m = player_cls(path)
        m.start(local)
        m.wr(m.backend + 0xE0, m.string(""))
        for i, (name, off) in enumerate((("edit", 0x58), ("submit", 0x68))):
            suffix = "::ready::{closure#" + str(i) + "}"
            (target,) = {
                a
                for a, s in m.symbols
                if "graphwar_root_node::GraphwarRootNode as " in s
                and s.endswith(suffix)
            }
            (vt,) = [a - 32 for a, b in m.relative_slots.items() if b == target]
            check(m.rd(vt + 8, 16) == Q(8, 8))
            box = m.alloc(8)
            m.wq(box, m.backend - 24)
            m.wq(m.backend - 24, m.rq(m.backend - 24) + 1)
            m.wr(m.editor + off, Q(box, vt))
            trace(m, target, lambda u, k=name: m.log(k, m.string_at(u, SI, DX)))
    m.missing = ["FxTextureButton"]
    return m


def queued(m):
    if isinstance(m, Input):
        return m.wires()
    cap, ptr, head, length = struct.unpack("<4Q", m.rd(m.queue + 24, 32))
    check(length <= cap)
    items = []
    for i in range(length):
        p = ptr + (head + i) % cap * 72
        items.append([m.rq(p) - (1 << 63), m.serialize(m.rd(p, 72)).decode()])
    return items


def step(m, sizes, entry, expected_sizes):
    before = state(m)
    if isinstance(m, Input) or entry != SUBMIT:
        ops = observed(m, entry)
    else:
        ops = m.run(m.pick("::GraphwarFunctionInput>::on_text_submitted"))
    sizes.finish(expected_sizes)
    check(before == state(m) and m.grab == 0)
    return [op for op in ops if op[0] != "calculate"]


def exercise(tables, path, old, local, fonts):
    m = prepare(tables, path, local)
    sizes = Sizes(m, old)
    for text, font in zip(TEXTS, fonts, strict=True):
        m.text = text
        ops = step(m, sizes, SIZE, 1)
        check(ops == [("size",), ("get", text), ("font", font)], ops)
    if path is None:
        check(sizes.drops == {0x4F1B25}, sizes.drops)
    check(len(sizes.drops) == 1, ("release sites", sizes.drops))
    print("String release return", sorted(map(hex, sizes.drops)))
    rows = []

    def run(label, entry, current, text, cached, n):
        check(m.text == text or entry == PROCESS, ("before", label, m.text))
        before = queued(m)
        ops = step(m, sizes, entry, n)
        check(m.text == text, ("after", label, m.text))
        cache = m.backend + 0xE0
        check(
            m.rd(m.rq(cache + 8), m.rq(cache + 16)) == cached.encode(), ("cache", label)
        )
        out = queued(m)
        check(out[: len(before)] == before)
        delta = out[len(before) :]
        calls = [a for a in ops if a[0] in ("edit", "submit", "defer")]
        want = {
            FORCE: ("edit", text),
            SUBMIT: ("submit", "fire"),
            PROCESS: ("defer", "force_update_cb"),
        }
        check(calls == [want[entry]], (label, calls))
        if current is not None and entry != PROCESS:
            update = {
                "FunctionUpdateRequest": {"player_id": current, "function": cached}
            }
            expected_packets = [[34, update]]
            if entry == SUBMIT:
                expected_packets += [
                    [32, {"FunctionFireRequest": {"player_id": current}}]
                ]
        else:
            expected_packets = []
        check(
            [[tag, json.loads(wire)] for tag, wire in delta] == expected_packets,
            (label, delta, expected_packets),
        )
        rows.append((label, ops, delta))

    # Submit first, while the widget is empty and its deferred refresh is pending.
    actor(m, 22, 18, 122)
    actor(m, 11, 27, 111)
    m.remote_event("FunctionModeInfo", function_mode="DiffEqFunction")
    m.text = draft = " x + π "
    first = 7 if local else None
    run("prime", FORCE, first, draft, draft, 2)
    run("clear", PROCESS, first, "", draft, 0)
    run("before refresh", SUBMIT, first, "", draft, 0)
    run("deferred clear", FORCE, first, "", "", 1)
    run("after refresh", SUBMIT, first, "", "", 0)

    # Switch the current player after the widget queued a refresh. The
    # callback sees the current owner and text, not the selected soldier.
    formula(m, 122, "x²")
    change(m, 22, 122)
    m.remote_event("TurnCountInfo", turn_count=2)
    run("select 22", PROCESS, 22, "x²", "", 0)
    change(m, 11, 111)
    run("refresh after switch", FORCE, None, "x²", "x²", 1)
    run("submit spectator", SUBMIT, None, "x²", "x²", 0)
    run("select 11", PROCESS, None, "", "x²", 0)
    change(m, 22, 122)
    run("submit before clear", SUBMIT, 22, "", "x²", 0)
    m.text = "e^x"
    run("refresh edited", FORCE, 22, "e^x", "e^x", 1)
    run("submit edited", SUBMIT, 22, "e^x", "e^x", 0)
    print(
        "local" if local else "spectator",
        len(rows),
        "steps",
        sum(len(x[-1]) for x in rows),
        "requests",
    )
    check(len(rows) == 12 and sum(len(x[-1]) for x in rows) == (11 if local else 5))
    return rows


def controls(tables, fonts):
    import sys
    from itertools import product
    from unittest.mock import patch

    module = sys.modules[__name__]
    count = 0

    def rejected(fn, target):
        nonlocal count
        try:
            fn()
        except AssertionError as e:
            if target not in str(e):
                raise AssertionError((target, e)) from e
            count += 1
            return
        raise AssertionError("unexpectedly accepted mutation")

    for old, text in product((False, True), ("", "𝑥")):
        a = expected(text, old)
        for i in range(len(a)):
            for b in (a[:i] + a[i + 1 :], a[:i] + a[i : i + 1] + a[i:]):
                rejected(lambda b=b: verify(b, text, old), "input sizing")
            if i:
                b = a.copy()
                b[i - 1], b[i] = b[i], b[i - 1]
                rejected(lambda b=b: verify(b, text, old), "input sizing")
        if text:
            rejected(lambda: verify(a, text, not old), "input sizing")

    print("mutated traces rejected", count)
    original = prepare

    def observe():
        exercise(tables, None, False, True, fonts)

    def no_edit(*args):
        m = original(*args)
        m.wq(m.editor + 0x58, 0)
        return m

    def no_drop(*args):
        m = original(*args)
        check(m.rd(0x4F1B1F, 6) == bytes.fromhex("ff157b8a4c00"))
        m.wr(0x4F1B1F, b"\x90" * 6)
        return m

    switch = change

    def no_switch(m, pid, sid):
        if pid != 11:
            switch(m, pid, sid)

    with patch.object(module, "prepare", no_edit):
        rejected(observe, "cache")
    with patch.object(module, "prepare", no_drop):
        rejected(observe, "format")
    with patch.object(module, "change", no_switch):
        rejected(observe, "refresh after switch")
    print("including guest mutations", count)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--previous", type=Path, action="append", default=[])
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    check(not set(args.player) & set(args.previous), "same file supplied twice")
    tables = registrations()
    fonts = arm()
    if args.negative:
        controls(tables, fonts)
    for local in (True, False):
        baseline = exercise(tables, None, False, local, fonts)
        for path in args.player + args.previous:
            rows = exercise(tables, path, path in args.previous, local, fonts)
            check(rows == baseline, (path, local, rows, baseline))


if __name__ == "__main__":
    main()
