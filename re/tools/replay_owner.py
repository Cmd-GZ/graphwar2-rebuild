#!/usr/bin/env python3
"""Probe the 2.0.60 replay list controller's constructor and synthetic tree.

Both controllers execute their real recursive lookups, class checks and
channel construction, with the Godot boundaries supplied by a simulated tree.
Only fixed sample data. No real replays, file system scans or Godot sessions.
"""

import argparse
import struct
from functools import cached_property
from pathlib import Path

from gdext_layout import linux_player_layout
from graphwar_nodes_oracle import CHILDREN, Oracle
from player_machine import DI, DX, SI, SP
from screen_lifetime import PlayerNodes, ignore

CONTAINER = "ReplaysContainer"
CASES = {
    "valid": ({2, 7}, 2),
    "no-match": (set(), 0),
    "bad-class": (set(), 0),
    "nested-good": ({7}, 7),
    "sibling-good": ({3}, 3),
}


def eq(got, expected):
    if got != expected:
        raise ValueError((got, expected))


def words(*values):
    return struct.pack(f"<{len(values)}Q", *values)


class NoContainer(Exception):
    pass


def prepare(m, case):
    m.names = {i: "other" for i in range(1, 8)}
    m.names[1] = CONTAINER
    if case != "no-match":
        m.names.update(dict.fromkeys((2, 3, 7), CONTAINER))
    m.compatible = CASES[case][0]
    m.visits, m.casts, m.entries = [], [], []
    m.events = []
    m.wr(m.out, b"\xaa" * 32)


def verify_constructed(m, node):
    rc = m.rq(m.out)
    eq(m.rd(rc, 24), words(1, 2, 0))
    eq(m.rd(rc + 24, 16), m.rd(m.out + 8, 16))
    eq(m.rq(rc + 24 + 72), rc)
    eq(m.rd(rc + 24 + 128, 32), words(1, 1001, node, node + 1000))


class Original(Oracle):
    def __init__(self):
        super().__init__()
        tls = self.alloc(24)
        self.wr(tls, words(1234, 5678, 1))
        self.hook(0x94ECD0, lambda _: tls)
        self.trace(0x523410, lambda *_: self.events.append("cyclic"))
        self.trace(0x523566, lambda *_: self.events.append("lookup"))

    def check_node(self, uc):
        if self.rq(uc.reg_read(SP)) in (0x523481, 0x5234D6):
            eq(self.rd(uc.reg_read(SI), uc.reg_read(DX)), b"clone")
            self.events.append("clone")
        return super().check_node(uc)

    def unwrap_failed(self, u):
        loc = u.reg_read(DI)
        eq(self.rd(self.rq(loc), self.rq(loc + 8)), b"src/graphwar_replay_control.rs")
        eq((self.u32(loc + 16), self.u32(loc + 20)), (65, 107))
        eq(self.rq(u.reg_read(SP)), 0x52366B)
        raise NoContainer

    def probe_case(self, case):
        prepare(self, case)
        want = CASES[case][1]
        try:
            self.invoke_sparse(0x4C6B40, self.out, 1, 1001)
        except NoContainer:
            eq(want, 0)
            result = "unwrap:65:107"
        else:
            if not want:
                raise ValueError("missing unwrap")
            verify_constructed(self, want)
            result = f"ok:{want}"
        eq(self.events, ["cyclic", "clone", "clone", "lookup"])
        eq({pc for pc, _ in self.entries}, {0x3AB990})
        eq([t for _, t in self.casts], ["VBoxContainer"] * len(self.casts))
        eq(
            self.visits,
            {"valid": [2], "nested-good": [2, 4, 7], "sibling-good": [2, 4, 7, 3]}.get(
                case, [2, 4, 7, 3, 5, 6]
            ),
        )
        print("original", case, self.events, self.visits, self.casts, result)


class PlayerTree(PlayerNodes):
    """Use the same seven-node tree at the optimized player's engine boundary."""

    def __init__(self, path):
        super().__init__(path)
        self.out = self.alloc(32)
        self.log = []
        self.entries = []
        self.classes = {}
        self.hook("core::option::unwrap_failed", self.unwrap_failed)
        for pc, n in self.symbols:
            if n.endswith("::Node>>::check_rtti"):
                self.hook(pc, self.check_node)
        layout = linux_player_layout(self, path)
        table = layout.binding
        self.wr(table + layout.live, b"\1")
        for offset, hook in [(0x3D8, self.element), (0x1228, ignore), (0xC10, ignore)]:
            stub = self.alloc(16)
            self.wq(table + offset, stub)
            self.hook(stub, hook)

    def record_visit(self, u, *args):
        if not self.entries:
            self.events.append("lookup")
        self.entries.append(u.reg_read(SI))

    def check_node(self, u):
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)).decode() in ("clone", "cast", "upcast_ref"), True)

    def children(self, u):
        eq(u.reg_read(DX), 0)
        self.wq(u.reg_read(DI) + 16, self.rq(u.reg_read(SI)))

    def count(self, u):
        return len(CHILDREN.get(self.rq(u.reg_read(DI) + 16), []))

    def element(self, u):
        child = CHILDREN[self.rq(u.reg_read(DI))][u.reg_read(SI)]
        self.visits.append(child)
        return child

    def cast(self, u):
        obj = self.rq(u.reg_read(DI))
        (ty,) = [n for n, i in self.classes.items() if u.reg_read(SI) == i]
        self.casts.append([obj, ty])
        return int(obj in self.compatible)

    def unwrap_failed(self, u):
        loc = u.reg_read(DI)
        eq(self.rd(self.rq(loc), self.rq(loc + 8)), b"src/graphwar_replay_control.rs")
        raise NoContainer


class Player(PlayerTree):
    @cached_property
    def legacy(self):
        if any(n.endswith("::GraphwarReplayScreenControl::new") for _, n in self.symbols):
            from replay_row_legacy import LegacyReplay

            return LegacyReplay(self, row=self.observe_row)

    def pick(self, suffix):
        if self.legacy:
            method = suffix.partition("::<")[0]
            if method in self.legacy.methods:
                return self.legacy.methods[method]
            if suffix.startswith("::") and " as " not in suffix and suffix != "::GString>::is_empty":
                suffix = suffix.replace(">::", "::", 1)
        return super().pick(suffix)

    def __init__(self, path, *, observe_row=False):
        self.observe_row = observe_row
        super().__init__(path)
        self.ctor = self.pick("::GraphwarReplayScreenControl>::new")
        cyclic, self.lookup = self.constructor_sites()
        self.watch(cyclic, lambda *_: self.events.append("cyclic"))
        self.watch(self.lookup, self.record_visit)

    def constructor_sites(self):
        if self.legacy:
            self.hook(self.legacy.node, self.check_node)
            return self.legacy.cyclic, self.legacy.lookup
        (cyclic,) = {
            pc for pc, n in self.symbols if "::GraphwarReplayScreenControl>>>::new_cyclic_in::" in n
        }
        (lookup,) = {
            pc
            for pc, n in self.symbols
            if "::get_node_by_name_rec::<" in n and n.endswith("::VBoxContainer>")
        }
        return cyclic, lookup

    def check_node(self, u):
        op = self.rd(u.reg_read(SI), u.reg_read(DX)).decode()
        if not self.entries:
            eq(op, "clone")
            self.events.append("clone")

    def probe_case(self, case, *, verbose=True):
        prepare(self, case)
        want = CASES[case][1]
        try:
            self.invoke(self.ctor, self.out, 1, 1001)
        except NoContainer:
            eq(want, 0)
        else:
            if not want:
                raise ValueError("missing unwrap")
            verify_constructed(self, want)
        if verbose:
            print("player", case, self.events, self.visits, self.casts, want or "unwrap")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--player", type=Path)
    ap.add_argument("--check", action="store_true", required=True)
    args = ap.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O to retain the imported oracle checks")
    original = Original()
    player = Player(args.player) if args.player else None
    for case in CASES:
        original.probe_case(case)
        if player:
            player.probe_case(case)
            eq(
                (player.events, player.visits, player.casts),
                (original.events, original.visits, original.casts),
            )


if __name__ == "__main__":
    main()
