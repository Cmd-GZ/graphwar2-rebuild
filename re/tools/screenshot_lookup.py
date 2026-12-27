#!/usr/bin/env python3
"""Run the screenshot gate with and without a synthetic PlayScreen under Unicorn.

Only a binary explicitly querying the display can see the synthetic name.
The image getters still succeed if called. No live headless renderer is run.
Use --previous for the extra player display guard. Strict --player requires
the same map access, Godot calls, flags and log as the original in all cases.
"""

import argparse
from pathlib import Path

from unicorn import UC_HOOK_MEM_READ

from player_machine import DI, IP, SI, SP
from screenshot_access import FRAMES, Watch, compare, equal


class DisplayTrace:
    """Observe the display query and map-length read for a root probe."""

    def __init__(self, path=None):
        super().__init__(path)
        m = self.m
        length = self.hi + 0x150
        m.uc.hook_add(UC_HOOK_MEM_READ, self.length, begin=length, end=length)
        if self.original:
            equal(m.rq(0x9BC1A8), 0x89EDA0, "DisplayServer::singleton")
            self.hook(0x89EDA0, self.unexpected_display)
        else:
            pc = m.pick("::DisplayServer as godot_core::obj::traits::Singleton>::singleton")
            [get] = [
                address
                for address, name in m.symbols
                if name.endswith(("::DisplayServer::get_name", "::DisplayServer>::get_name"))
            ]
            eq = m.pick("::GString as core::cmp::PartialEq<&str>>::eq")
            singleton = m.hooks[pc]

            def server(u):
                self.record_site("display", m.rq(u.reg_read(SP)))
                return singleton(u)

            def get_name(u):
                self.record_site("name", m.rq(u.reg_read(SP)))
                return self.token(self.display)

            def equals(u):
                self.record_site("equals", m.rq(u.reg_read(SP)))
                value = self.strings[m.rq(u.reg_read(DI)) - 1]
                equal(value, self.display, "queried display")
                ptr = u.reg_read(SI)
                literal = m.rd(m.rq(ptr), m.rq(ptr + 8))
                equal(literal, b"headless", "display guard literal")
                return int(value.encode() == literal)

            for site, fn in ((pc, server), (get, get_name), (eq, equals)):
                assert site in m.hooks, hex(site)
                m.hooks[site] = fn
        m.uc.ctl_flush_tb()

    def length(self, u, kind, addr, size, *_):
        equal((addr, size), (self.hi + 0x150, 8), "map length read")
        self.record_site("map", u.reg_read(IP))

    def unexpected_display(self, u):
        raise AssertionError(("unexpected original DisplayServer", hex(self.m.rq(u.reg_read(SP)))))


class Lookup(DisplayTrace, Watch):
    def __init__(self, path=None):
        super().__init__(path)
        self.events = []
        self.locations = []

    def reset(self):
        super().reset(screen=self.screen)
        self.events.clear()
        self.locations.clear()

    def record_site(self, name, pc):
        self.events.append(name)
        self.locations.append((name, hex(pc)))


def run(probe, truth=None, previous=False):
    rows = {}
    for display in ("X11", "headless"):
        for screen in (False, True):
            probe.display, probe.screen = display, screen
            for case in FRAMES:
                if case.name not in ("idle", "countdown", "waiting", "summary-gate", "save"):
                    continue
                key = display, screen, case.name
                row = rows[key] = probe.sample(case)
                desired = []
                skip = previous and display == "headless"
                if case.name == "save":
                    if previous:
                        desired += ["display", "name", "equals"]
                    if not skip:
                        desired += ["map"]
                    print(key, probe.locations, "after", row.after)
                equal(probe.events, desired, key)
                png = sum(v[0] == "png" for v, _ in row.calls)
                equal(png, int(case.name == "save" and screen and not skip), (key, "PNG"))
                if truth is not None:
                    compare(row, truth[display, screen and not skip, case.name], key)
    equal(len(rows), 20, "case count")
    if probe.original:
        for screen in (False, True):
            compare(rows["headless", screen, "save"], rows["X11", screen, "save"], screen)
    print("original" if probe.original else "previous guard" if previous else "player", len(rows))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--previous", action="append", type=Path, default=[])
    parser.add_argument("--player", action="append", type=Path, default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("asserts required")
    truth = run(Lookup())
    for path in args.previous:
        run(Lookup(path), truth, previous=True)
    for path in args.player:
        run(Lookup(path), truth)


if __name__ == "__main__":
    main()
