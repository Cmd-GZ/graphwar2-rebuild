#!/usr/bin/env python3
"""Compare Linux 2.0.60 join_join_ip lookup, root guard and mandatory LineEdit.

Use the synthetic seven-node hierarchy from replay_setup_nodes. Run the actual
command dispatcher, casts, traversal and Option branches. Stop at get_text or
unwrap_failed, before reading a value or unwinding. An intact scene contains
the named control. The missing and ill-typed variants are stress inputs.
"""

import argparse
from pathlib import Path

from campaign_dispatch import empty_level
from linux_oracle import ROOT, SHA256
from player_machine import CX, DI, DX, R8, SI, SP
from replay_setup_nodes import End, PlayerSetup, SetupOracle, eq, words
from setup_pair import WRITER

KEY = b"join_join_ip"
NAME = b"JoinIpIpLineEdit"
CASES = ("ok", "later_match", "wrong_name", "wrong_type", "no_window")


def names(case):
    text = NAME.decode()
    if case == "wrong_name":
        return {i: "Other" for i in range(1, 8)}
    return {
        1: "Window",
        2: text,
        3: text,
        4: text[:-1] + "x",
        5: text + "!",
        6: "GraphwarRootNode",
        7: text,
    }


def query(vm, u):
    eq((u.reg_read(SI), u.reg_read(DX)), (6, 1006))
    eq(vm.rd(u.reg_read(CX), u.reg_read(R8)), NAME)


class Original(SetupOracle):
    def __init__(self):
        super().__init__()
        eq(self.rq(0x9BAAA8), 0x8B8D30)
        self.trace(0x3AB490, self.lookup)
        self.hook(0x406840, lambda u: None)
        self.hook(self.rq(0x9BAAA8), self.read_text)
        self.hook(self.rq(0x9BAAB0), forbidden)

    def lookup(self, u, *_):
        query(self, u)
        eq(self.rq(u.reg_read(SP)), 0x3B321D)
        self.names = names(self.case)
        self.record("get_node_by_name", u)

    def get_tree(self, u):
        self.record("tree", u)
        return super().get_tree(u)

    def get_root(self, u):
        self.record("window", u)
        return super().get_root(u)

    def read_text(self, u):
        eq(self.rq(u.reg_read(SP)), 0x3B3266)
        self.record("text", u, node=self.rq(u.reg_read(DI)))
        raise End

    def run(self, case):
        self.case = case
        row = self.run_case(KEY.decode(), 2, case)
        events = row["events"]
        eq([e["name"] for e in events[:3]], ["base_mut", "clone", "cast_node"])
        eq([e["base_depth"] for e in events[:3]], [0, 1, 1])
        for e in events:
            if e["name"] == "unwrap_failed":
                if case == "no_window":
                    eq((e["loc"], e["ret"]), ("src/graphwar_nodes.rs:8:62", "0x3ab55a"))
                else:
                    eq((e["loc"], e["ret"]), ("src/graphwar_root_node.rs:393:136", "0x3b44f4"))
        return (
            [
                (e["name"], e["base_depth"], e.get("node"))
                for e in events
                if e["name"] not in ("clone", "cast_node")
            ],
            self.visits,
            self.casts,
        )


def forbidden(u):
    raise AssertionError("unexpected connection attempt")


class Player(PlayerSetup):
    def __init__(self, path):
        super().__init__(path)
        self.command = self.pick("::GraphwarRootNode>::process_button_pressed")
        self.bias = 0x1500 if any(n == WRITER for _, n in self.symbols) else 0
        self.none = empty_level(self)
        self.sites = set()
        self.hook("::LineEdit>::get_text", self.read_text)
        getter = self.pick(
            "::GraphwarNodes>::get_node_by_name::<godot_core::gen::classes::line_edit::re_export::LineEdit>"
        )
        self.watch(getter, self.lookup)
        for pc, n in self.symbols:
            if n.endswith("::Node>::is_inside_tree"):
                self.hook(pc, self.inside)
            if n.endswith("::GraphwarRootNode>>::is_dynamic_class"):
                self.hook(pc, self.cast)
            if n.endswith("::GraphwarBackend>::start_client_to_remote_server"):
                self.hook(pc, forbidden)

    def inside(self, u):
        eq(self.rq(u.reg_read(DI)), 6)
        self.sites.add(("inside-return", hex(self.rq(u.reg_read(SP)))))
        self.record("is_inside_tree")
        return 1

    def lookup(self, u, *_):
        query(self, u)
        self.sites.add(("lookup-return", hex(self.rq(u.reg_read(SP)))))
        self.record("get_node_by_name")

    def scene_tree(self, u):
        self.record("tree")
        return super().scene_tree(u)

    def window(self, u):
        self.record("window")
        return super().window(u)

    def read_text(self, u):
        self.sites.add(("text-return", hex(self.rq(u.reg_read(SP)))))
        self.record("text", self.rq(u.reg_read(DI)))
        raise End

    def run(self, case):
        self.names, self.no_root = names(case), case == "no_window"
        self.compatible = {"wrong_type": set(), "later_match": {3}}.get(case, {3, 7})
        self.visits, self.casts, self.seen = [], [], []

        def make(*fields, n=48):
            p = self.alloc(n)
            self.wr(p, words(*fields).ljust(n, b"\0"))
            return p

        self.root = r = make(n=0x210 + self.bias)
        self.root_cell = make(0, r, 0, 1, 0, 0)
        self.root_ptr = make(self.root_cell)
        self.wr(r + self.bias + 0x120, words(make(0, 0, 1), 6, 1006))
        self.setup, self.loader = make(n=0x260), make(1, 1)
        self.wq(r + 0xB0, self.none)
        self.wr(r + self.bias + 0x204, b"\x02\x01")
        p = self.alloc(len(KEY))
        self.wr(p, KEY)
        try:
            self.invoke(self.command, r, p, len(KEY))
        except End:
            pass
        else:
            self.record("return")
        return ([(e[0], e[1], e[-1]) for e in self.seen], self.visits, self.casts)


def expected(case, previous):
    if previous:
        events = [("is_inside_tree", 0, None), ("get_node_by_name", 0, None)]
    else:
        events = [("base_mut", 0, None), ("get_node_by_name", 1, None)]
    events.extend((kind, int(not previous), None) for kind in ("tree", "window"))
    if case in ("ok", "later_match"):
        if not previous:
            events.append(("release_base", 1, None))
        events.append(("text", 0, 7 if case == "ok" else 3))
    elif previous and case != "no_window":
        events.append(("return", 0, None))
    else:
        events.append(("unwrap_failed", int(not previous), None))
    if case == "no_window":
        return events, [], []
    visits = [2, 4, 7, 3, 5, 6]
    if case == "ok":
        visits = visits[:3]
    elif case == "later_match":
        visits = visits[:4]
    casts = [] if case == "wrong_name" else [[i, "LineEdit"] for i in visits if i in (2, 7, 3)]
    return events, visits, casts


def verify(vm, label, trace=False):
    result = {}
    for case in CASES:
        result[case] = vm.run(case)
        if trace:
            print(label, case, *result[case])
        eq((label, case, result[case]), (label, case, expected(case, label == "previous")))
    if isinstance(vm, Player):
        print("entry", hex(vm.command), "join_join_ip sites", sorted(vm.sites))
    print(label, len(result), "cases checked")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--previous", type=Path, help="expect the unguarded lookup and silent misses")
    p.add_argument("--player", type=Path, help="require the reference guard and failure paths")
    p.add_argument("--trace", action="store_true")
    a = p.parse_args()
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    scene = (ROOT / "recovered-src/join_ip_pop_up.tscn").read_bytes()
    eq(scene.count(b'[node name="' + NAME + b'" type="LineEdit" '), 1)
    eq(scene.count(b'input_text = "' + KEY + b'"'), 1)
    print("Linux reference", SHA256)
    ref = verify(Original(), "original", a.trace)
    if a.previous:
        old = verify(Player(a.previous), "previous", a.trace)
        for case in CASES:
            eq(old[case][1:], ref[case][1:])
            eq(old[case][0] != ref[case][0], True)
        print("previous same search, unguarded lookup, silent wrong_name and wrong_type")
    if a.player:
        eq(verify(Player(a.player), "player", a.trace), ref)
        print("player matches join_join_ip through get_text or unwrap_failed")


if __name__ == "__main__":
    main()
