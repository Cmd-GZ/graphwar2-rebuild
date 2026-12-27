#!/usr/bin/env python3
"""Pair the seven historical N1 get_node_by_name types with an optimized Linux player.

The same synthetic Godot boundary and eight cases as node_query_pair.py.
Static links to helpers and cyclic constructors do not execute entire callers.
Run the real campaign loop separately to get each side's dynamic input strings.
"""

import argparse
from collections import Counter, defaultdict
import gc
from hashlib import sha256
import json
from pathlib import Path
import re

from node_query_pair import CASES, Tree
from campaign_dispatch import calls
from campaign_lifetime import Campaign
from check_status import rows as table
from cyclic_sites import TYPED
from graphwar_nodes_oracle import OUT
from linux_oracle import REF_DIR, ROOT
from loc_xrefs import Elf
from node_query_sites import N1_COUNTS as TYPES
from node_query_sites import Query, edges, literal, owner_name, typed
from node_query_units import cyclic
from player_machine import CX, DI, DX, IP, R8, SI, SP
from replay_owner import eq, words
from v2_task_d12_calls import LinuxElf

CAMPAIGN = "graphwar_campaign_control::GraphwarCampaignControl::show_hide_campaign_levels"
SETUP = "graphwar_setup_control::GraphwarSetupControl::process"
BOX = "HBoxContainer"


class Levels(Campaign):
    def node(self, u):
        eq(self.vm.rq(u.reg_read(SP)), self.branch + 5)
        self.names.append(self.plain(u, CX, R8))
        super().node(u)


def levels(m, path, e):
    game = Levels(path)
    eq(game.show, e.owner)
    game.branch, game.names = e.site, []
    game.run("show", 0)
    eq(game.names, [f"level_{i}" for i in range(21)])
    print("Campaign names", hex(e.site), game.names[0], "through", game.names[-1])
    for name in game.names:
        ptr = m.alloc(len(name))
        m.wr(ptr, name.encode())
        yield name, ptr


def original(m):
    rows = [
        r
        for r in map(json.loads, OUT.read_text().splitlines())
        if "entry" in r and r["target"] in TYPES
    ]
    entries = {int(r["entry"], 16): r["target"] for r in rows}
    rec = {int(r["rec"], 16): r["target"] for r in rows}
    eq(Counter(entries.values()), Counter(TYPES.keys()))
    eq(Counter(rec.values()), Counter(TYPES.keys()))
    elf = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    names = {int(r["addr"], 16): r["name"].replace(".rs::", "::") for r in table("global_triage")}
    names.update(cyclic("linux"))
    sec = elf.secs[".text"]
    base = sec["addr"]
    direct = []
    controls = []
    eq(m.relative_slots[0x9BAC98], 0x3C2530)
    for e in edges(
        m.rd(base, sec["size"]), base, elf.fde_lo, entries.keys() | {0x3C2530}, m.relative_slots
    ):
        eq(elf.fde_of(e.site)[0], e.owner)
        if e.target == 0x3C2530:
            if elf.rip_target(next(elf.md.disasm(elf.rd(e.site, 6), e.site))) == 0x9BAC98:
                controls.append(e.site)
        else:
            direct.append(e)
    eq(controls, [0x3C30C1, 0x3E2D35])
    observed = Counter(
        (
            hex(e.site),
            hex(e.owner),
            None if names[e.owner] == CAMPAIGN else next(literal(m, e))[0],
            hex(e.target),
        )
        for e in direct
    )
    eq(observed, Counter((s, o, n, r["entry"]) for r in rows for s, o, n in r["callsites"]))
    return entries, rec, names, direct


def player(m, path):
    # The observed video build inlines just the HBoxContainer lookup among these types.
    symbols = dict(m.symbols)
    inline = not any(
        "::GraphwarNodes>::get_node_by_name::<" in n and n.endswith("::HBoxContainer>")
        for n in symbols.values()
    )
    types = {t: count for t, count in TYPES.items() if not inline or t != BOX}
    entries = typed(m.symbols, "get_node_by_name", types)
    rec = typed(m.symbols, "get_node_by_name_rec", TYPES)
    helpers = {
        m.pick("::CommandBusHost>::on_join_address"): "process_button_pressed",
        m.pick("::GameStateTransitionHost>::on_set_disconnected_label"): "process",
    }
    sec = Elf(path).sec(".text")
    base = sec["addr"]
    targets = entries.keys() | helpers.keys()
    if inline:
        (body,) = [a for a, ty in rec.items() if ty == BOX]
        targets.add(body)
    direct, aliases = [], {}
    for e in edges(m.rd(base, sec["size"]), base, sorted(symbols), targets, m.relative_slots):
        if e.target in helpers:
            eq(e.op, "call")
            eq(e.target in aliases, False)
            aliases[e.target] = owner_name(symbols[e.owner])
            eq(aliases[e.target], "graphwar_root_node::GraphwarRootNode::" + helpers[e.target])
        elif e.target in entries:
            direct.append(e)
        elif (
            "GraphwarSetupControl as " in symbols[e.owner] and owner_name(symbols[e.owner]) == SETUP
        ):
            eq(e.op, "call")
            eq(rec[e.target], BOX)
            eq(m.inline, None)
            start, offset = inline_lookup(m, e, symbols)
            m.inline = start, offset, e.site
            entries[start] = BOX
            direct.append(e._replace(target=start))
    eq(aliases.keys(), helpers.keys())
    eq(m.inline is not None, inline)
    names = {}
    for e in direct:
        if e.owner in aliases:
            names[e.owner] = aliases[e.owner]
        elif match := TYPED.fullmatch(symbols[e.owner].replace("gw2_rebuild::", "graphwarrust::")):
            names[e.owner] = match.groups()
        else:
            names[e.owner] = owner_name(symbols[e.owner])
    return entries, rec, names, direct


def inline_lookup(m, e, symbols):
    # In the video build the copied receiver is on the stack in setup.process.
    # Enter before the RTTI check and stop on return from the recursive search.
    before = [(pc, symbols.get(dst, "")) for pc, _, dst in calls(m, e.owner) if pc < e.site]
    check, tree, scene, root, cast = before[-5:]
    assert scene[1].endswith("::SceneTree>>::check_rtti"), before[-5:]
    assert check[1].endswith("::Node>>::check_rtti")
    assert tree[1].endswith("::Node>::get_tree")
    assert root[1].endswith("::SceneTree>::get_root")
    assert "::Window>>::owned_cast::<" in cast[1] and cast[1].endswith("::Node>")
    (j,) = [k for k, op in enumerate(e.prior) if op[0] == check[0]]
    load, dest, n = e.prior[j - 3 : j]
    assert load[2] == "lea" and load[3].startswith("rsi, [rip ")
    eq(n[2:], ("mov", "edx, 0xa"))
    eq(dest[2], "lea")
    offset = int(re.fullmatch(r"rdi, \[rsp \+ (0x[0-9a-f]+)\]", dest[3])[1], 0)
    assert 0 < offset < 0x1000
    return load[0], offset


class Extra(Tree):
    counts = TYPES

    def lookup_sites(self, path):
        self.inline = None
        entries, rec, names, direct = original(self) if self.original else player(self, path)
        eq(Counter(entries[e.target] for e in direct), TYPES)
        eq(len({e.site for e in direct}), 29)
        queries = defaultdict(list)
        for e in direct:
            eq(e.op, "call")
            ty, owner = entries[e.target], names[e.owner]
            values = levels(self, path, e) if owner == CAMPAIGN else literal(self, e)
            for name, ptr in values:
                queries[owner, ty, name].append(Query(e.site, False, ty, name, ptr))
        eq(sum(map(len, queries.values())), 49)
        if self.inline:
            self.watch(self.inline[2], self.capture)
            print("Inline", BOX, hex(self.inline[0]), "->", hex(self.inline[2]))
        return entries, rec, queries

    def capture(self, u, *_):
        eq(self.captured, None)
        eq((u.reg_read(SI), u.reg_read(DX)), (1, 1001))
        eq(self.rd(u.reg_read(CX), u.reg_read(R8)), b"PlayerListContainer")
        out = u.reg_read(DI)
        self.captured = out, self.rd(out, 40)

    def invoke_query(self, q):
        if not self.inline or q.ty != BOX:
            return super().invoke_query(q)
        start, offset, site = self.inline
        eq(q.site, site)
        eq(self.rd(site, 1), b"\xe8")
        self.captured = None
        sp = self.STACK_BASE + self.STACK_SIZE - 0x2000
        self.wr(sp - 0x2000, b"\xcc" * 0x3000)
        self.wr(sp + offset, words(6, 1006))
        u = self.uc
        u.reg_write(SP, sp)
        u.emu_start(start, site + 5, count=50000)
        eq((u.reg_read(IP), u.reg_read(SP)), (site + 5, sp))
        out, before = self.captured
        assert sp <= out <= sp + 0x1000 - 40
        return self.rd(out, 40), before


def compare(linux, left, path, source):
    digest = sha256(path.read_bytes()).digest()
    candidate = Extra(path, source=source)
    eq(
        {k: len(v) for k, v in linux.queries.items()},
        {k: len(v) for k, v in candidate.queries.items()},
    )
    right = candidate.execute()
    eq((len(left), len(right)), (49, 49))
    # The two PlayerNameLineEdit sites share a key. Check both without assuming their order.
    for key, group in linux.queries.items():
        for q in group:
            for other in candidate.queries[key]:
                eq(left[q], right[other])
    eq(sha256(path.read_bytes()).digest(), digest)
    print(
        "Matched 29 branches, 28 literal sites + 21 observed level names at one site,",
        len(right) * len(CASES),
        "paired cases",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True, action="append")
    parser.add_argument("--source", type=Path, default=ROOT.parent / "src/graphwar_nodes.rs")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    linux = Extra()
    left = linux.execute()
    for path in args.player:
        compare(linux, left, path, args.source)
        gc.collect()


if __name__ == "__main__":
    main()
