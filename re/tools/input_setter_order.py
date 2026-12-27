#!/usr/bin/env python3
"""Run Linux function input setters with synthetic Godot handles.

Check the query result, source bytes, argument types and actual release sites.
Use --previous for players that made GString temporaries before all setters.
The engine's conversion inside each setter is outside this measurement.
"""

import argparse
import gc
from pathlib import Path
from struct import unpack

from input_signal_lifetime import FORCE, PROCESS, Input, observed, registrations, world
from input_turn_transitions import trace
from linux_oracle import _require as check
from player_machine import DI, SI, DX, SP

TEXT = "y+π"
OFFSET = " + 7.000 "


def expected(kind, previous):
    if kind == "changed":
        old, value = (
            "query read drop_text drop_original ",
            " redraw drop_function disable",
        )
        return (
            old
            + ("convert set_GString drop_temporary" if previous else "set_str")
            + value
        )
    if kind == "missing":
        return (
            "query "
            + ("convert set_GString drop_temporary" if previous else "set_str")
            + " disable"
        )
    if kind == "offset":
        if previous:
            return "drop_cleaned convert label_GString drop_temporary drop_offset"
        return "label_String drop_cleaned drop_offset"
    check(kind == "blank")
    return (
        "convert label_GString drop_temporary drop_offset" if previous else "label_str"
    )


class Observe:
    def __init__(self, m, show):
        self.m, self.show = m, show
        self.active = False
        orig = isinstance(m, Input)
        hooks = m.hook_funcs if orig else m.hooks
        table = m.rq(0x9BA6B0) if orig else m.layout.binding

        def before(pc, step):
            previous = hooks[pc]

            def observe(u):
                if self.active:
                    step(u)
                return previous(u)

            hooks[pc] = observe

        before(m.rq(table + 0x11E0), self.gdrop)
        if orig:
            trace(m, 0x528070, lambda u: self.active and self.release(u))
        else:
            before(m.pick("__rustc::__rust_dealloc"), self.release)
            before(
                m.pick("::GString as core::convert::From<&str>>::from"), self.convert
            )
        log = m.log

        def record(tag, *args):
            if self.active:
                self.record(tag, args)
            return log(tag, *args)

        m.log = record
        m.uc.ctl_flush_tb()

    def emit(self, event):
        self.events.append(event)
        if self.show:
            print(f"{self.kind} {event} return={self.m.rq(self.m.uc.reg_read(SP)):#x}")

    def record(self, tag, items):
        m, u = self.m, self.m.uc
        if tag == "query":
            self.result = u.reg_read(DI)
            self.emit(tag)
        elif tag == "get" and self.kind == "changed":
            check(items == ("stay",))
            cap, self.function, size = unpack("<QQQ", m.rd(self.result, 24))
            check(
                cap == size == len(self.value)
                and m.rd(self.function, size) == self.value
            )
            self.emit("read")
        elif tag in ("set", "label"):
            owner, form = m.forms[-1]
            check(owner == tag and items == (self.value.decode(),), (owner, tag, items))
            p = u.reg_read(SI)
            if form == "&str":
                check(u.reg_read(DX) == len(self.value))
                if tag == "set" and self.value:
                    check(p == self.function, "setter must use the queried buffer")
            elif form == "&String":
                check(tag == "label" and m.rq(p + 16) == len(self.value))
                self.offset = m.rq(p + 8)
            else:
                check(form == "&GString")
                self.temporary = m.rq(p)
            self.emit(f"{tag}_{form[1:]}")
        elif tag == "redraw":
            self.emit(tag)
        elif tag == "editable":
            check(items == (False,))
            self.emit("disable")
            # Later calls include focus, caret movement and a second redraw.
            self.active = False

    def convert(self, u):
        p, size = u.reg_read(DI), u.reg_read(SI)
        check(
            size == len(self.value) and (not size or self.m.rd(p, size) == self.value)
        )
        if self.kind == "changed":
            check(p == self.function)
        elif self.kind in ("offset", "blank"):
            self.offset = p
        self.emit("convert")

    def gdrop(self, u):
        token = self.m.rq(u.reg_read(DI))
        if token == 0x31416:
            if self.kind == "changed":
                self.emit("drop_original")
            return
        check(token == self.temporary, ("wrong GString", token))
        self.emit("drop_temporary")

    def release(self, u):
        p, size = u.reg_read(DI), u.reg_read(SI)
        if u.reg_read(DX) != 1:
            return
        if p == self.function:
            check(size == len(self.value) and self.m.rd(p, size) == self.value)
            self.emit("drop_function")
        elif p == self.offset:
            check(
                size >= len(self.value) and self.m.rd(p, len(self.value)) == self.value
            )
            self.emit("drop_offset")
        elif self.kind == "changed" and size == 4 and self.m.rd(p, size) == b"stay":
            self.emit("drop_text")
        elif self.kind == "offset" and size >= 6 and self.m.rd(p, 6) == b"+7.000":
            self.emit("drop_cleaned")

    def check(self, entry, kind, value, previous):
        self.kind, self.value = kind, value.encode()
        self.events = []
        self.offset = self.function = self.temporary = None
        self.active = True
        observed(self.m, entry)
        self.active = False
        check(" ".join(self.events) == expected(kind, previous), (kind, self.events))
        if self.show:
            print(kind, *self.events)


def run(tables, path, previous, show):
    for local in (True, False):
        for value in (TEXT, None):
            m = world(tables, path, local)
            if value:
                m.remote_event(
                    "FunctionInfo",
                    owner_id=107,
                    function=value,
                    corrected_function=None,
                )
            m.text = "stay"
            check_set = Observe(m, show)
            check_set.check(
                PROCESS, "changed" if value else "missing", value or "", previous
            )
            if local and value:
                m.remote_event("TeamInfo", entity_id=107, team="Team2")
                m.remote_event(
                    "PosInfo", entity_id=107, pos_x=2.0, pos_y=5.0, radius=0.5
                )
                m.text = "x"
                check_set.check(FORCE, "offset", OFFSET, previous)
                m.remote_event("FunctionModeInfo", function_mode="DiffEqFunction")
                check_set.check(FORCE, "blank", " ", previous)
            del m, check_set
            gc.collect()
    print(
        "previous" if previous else "current" if path else "original",
        "4 turn and 2 offset cases",
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--trace", action="store_true")
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument("--previous", type=Path, action="append", default=[])
    opts = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    tables = registrations()
    run(tables, None, False, opts.trace)
    for role, paths in [(False, opts.player), (True, opts.previous)]:
        for path in paths:
            run(tables, path, role, opts.trace)


if __name__ == "__main__":
    main()
