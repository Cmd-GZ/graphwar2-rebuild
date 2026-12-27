#!/usr/bin/env python3
"""Compare the six Linux media branches with optimized player holder queries.

Synthetic engine objects allow a sibling to shadow a real child. The player
runs from the helper through guard release. The original runs from each
recursive call to its return. See album_oracle.py for the enclosing code.
"""

import argparse
from pathlib import Path
from collections import Counter
from bisect import bisect_right

from player_machine import DI, SI, DX, SP, IP, CX, R8, R9

import node_query_pair as pair
import node_query_sites as sites
from replay_owner import eq, words

HOLDERS = ("IOS_album_holder", "Android_mediastore_holder")
ROOT = "graphwar_root_node::GraphwarRootNode::process"
# Each pair is iOS and Android, respectively, for clip, summary and screenshot.
SITE = (0x3A824C, 0x3A833D, 0x3A8BDB, 0x3A8D06, 0x3A8E31, 0x3A8F5A)


class HolderTree(pair.Tree):
    def cast(self, u):
        if not self.original and self.rq(u.reg_read(DI)) == 6:
            (kind,) = (n for n, idx in self.classes.items() if idx == u.reg_read(SI))
            if kind in ("Node", "GraphwarRootNode"):
                return 1
        return super().cast(u)


def original_queries(vm):
    from v2_task_d12_calls import LinuxElf

    elf = LinuxElf(pair.REF_DIR / "game/libgraphwarrust.so")
    base, end = elf.fde_of(SITE[0])[:2]
    branches = list(
        sites.edges(
            vm.rd(base, end - base),
            base,
            [base, end],
            {0x3ACB00, 0x3AB190},
            vm.relative_slots,
        )
    )
    eq([e.site for e in branches], list(SITE))
    for edge, expected in zip(branches, HOLDERS * 3):
        eq((edge.op, edge.target), ("call", 0x3ACB00))
        ((name, ptr),) = sites.literal(vm, edge)
        eq(name, expected)
        ops = iter(sites.X86.disasm_lite(vm.rd(edge.site + 5, 180), edge.site + 5))
        (_, _, op, dest) = next(i for i in ops if i[2] == "call")
        eq((op, dest), ("call", "0x47fb90"))
        following = [i for i in ops if i[2] == "call" and i[3] == "0x39fe10"]
        eq(len(following), 1)
        yield sites.Query(edge.site, False, "Control", name, ptr)


def player_queries(vm, legacy):
    old = [q for name in HOLDERS for q in vm.queries.get((ROOT, "Control", name), ())]
    if legacy:
        assert old
        assert len({q.site for q in old}) == 1
        print("expanded", len(old), "physical query x holder", len(set(old)))
        yield from sorted(set(old))
        return
    eq(old, [])
    helper = vm.pick("::MediaCaptureHost>::call_album_holder")
    starts = sorted({a for a, _ in vm.symbols})
    end = starts[bisect_right(starts, helper)]
    target = sites.typed(vm.symbols, "get_node_by_name_rec", {"Control": 1})
    (edge,) = sites.edges(
        vm.rd(helper, end - helper), helper, [helper, end], target, vm.relative_slots
    )
    eq(edge.op, "call")
    vm.invoke_query = holder_caller(vm, helper, edge, end)
    for name, ptr in sorted(set(vm.holder_names)):
        yield sites.Query(edge.site, False, "Control", name, ptr)


def holder_caller(vm, helper, edge, end):
    """Run the caller through guard release using a synthetic engine binding."""
    from setup_pair import WRITER

    state = {}
    bias = 0x1500 if any(n == WRITER for _, n in vm.symbols) else 0
    owner = vm.alloc(0x210 + bias)
    cell, binding, live = vm.alloc(48), vm.alloc(8), vm.alloc(24)
    vm.wr(cell, words(0, owner, 0, 1, 0, 0))
    vm.wq(binding, cell)
    vm.wr(live, words(0, 0, 1))
    vm.wr(owner + bias + 0x120, words(live, 6, 1006))
    lookup = vm.alloc(8)
    vm.wq(vm.pick("::BindingStorage>::storage::BINDING") + 0x428, lookup)
    guard_drop = vm.base_guard_drop(helper)
    calls = [
        (pc, size, int(arg, 16))
        for pc, size, op, arg in sites.X86.disasm_lite(
            vm.rd(helper, end - helper), helper
        )
        if op == "call" and arg.startswith("0x")
    ]
    i = next(i for i, call in enumerate(calls) if call[0] == edge.site)
    release, size, target = calls[i + 1]
    eq(target, guard_drop)
    stop = release + size
    deferred = vm.pick("::Object>::call_deferred::<&str>")
    assert any(t == deferred for _, _, t in calls[i + 2 :])

    def borrow(depth):
        eq((vm.rq(cell), vm.rq(cell + 32)), (depth, depth))

    def base(u, *_):
        eq(u.reg_read(SI), owner)
        borrow(0)
        state["guard"] = u.reg_read(DI)

    def get_binding(u):
        eq(u.reg_read(DI), 6)
        return binding

    def begin(u, *_):
        borrow(1)
        eq(vm.rq(state["guard"]), cell)
        eq((u.reg_read(SI), u.reg_read(DX)), (6, 1006))
        eq(vm.rd(u.reg_read(CX), u.reg_read(R8)), state["wanted"])
        state["out"] = u.reg_read(DI)
        vm.wr(state["out"], b"\xaa" * 24)

    def drop(u, *_):
        assert state["out"]
        eq(u.reg_read(DI), state.pop("guard"))
        eq(vm.rq(u.reg_read(DI)), cell)
        borrow(1)
        state["dropped"] = True

    vm.watch(
        vm.pick(
            "::GraphwarRootNode as godot_core::obj::traits::WithBaseField>::base_mut"
        ),
        base,
    )
    vm.hook(lookup, get_binding)
    vm.watch(edge.site, begin)
    vm.watch(guard_drop, drop)

    def call(q):
        state.clear()
        state["wanted"] = q.name.encode()
        sp = vm.STACK_BASE + vm.STACK_SIZE - 0x2008
        vm.wr(sp, words(vm.RET_SENTINEL, 0))
        # No path or method is consumed before the holder has been selected.
        for reg, value in zip(
            (SP, DI, SI, DX, CX, R8, R9), (sp, owner, q.ptr, len(q.name), 0, 0, 0)
        ):
            vm.uc.reg_write(reg, value)
        vm.uc.emu_start(helper, stop, count=50000)
        eq(vm.uc.reg_read(IP), stop)
        assert state["dropped"] and "guard" not in state
        borrow(0)
        return vm.rd(state["out"], 24), b"\xaa" * 24

    return call


def run(vm, q, case, legacy):
    """1 window, 6 game root, 2 earlier sibling, 3 child, 4 grandchild."""
    pair.CHILDREN = {1: (2, 6), 6: (3,), 3: (4,)}
    vm.case, vm.log = case, []
    vm.names = {n: q.name for n in (1, 2, 3, 4, 6)}
    vm.compatible = {
        "collision": {2, 3},
        "sibling-only": {2},
        "self-only": {6},
        "nested": {4},
        "detached": {3},
        "window": {3},
    }[case]
    expected = {
        "collision": (3, 2),
        "sibling-only": (0, 2),
        "self-only": (0, 6),
        "nested": (4, 4),
        "detached": (3, None),
        "window": (3, None),
    }[case][int(legacy)]
    try:
        after, before = vm.invoke_query(q)
        assert expected is not None
        raw = words(1, expected, expected + 1000) if expected else words(0)
        eq(after, raw + before[len(raw) :])
        start = [("entry", "Control"), ("ptrcall", 6), ("ptrcall", 9)] if legacy else []
        start.append(("rec", "Control", 1 if legacy else 6))
        eq(vm.log[: len(start)], start)
    except pair.Panic:
        eq(expected, None)
        raw = b"panic"
    eq(vm.blocks, {})
    return raw, vm.log


def verify(label, read, proc, data, names, rec, wrapper, arm):
    ins = list((sites.ARM if arm else sites.X86).disasm_lite(data, proc))
    calls = [
        (i, int(arg.lstrip("#"), 16))
        for i, (_, _, op, arg) in enumerate(ins)
        if op == ("bl" if arm else "call") and arg.lstrip("#").startswith("0x")
    ]
    indices = [j for j, (_, t) in enumerate(calls) if t == rec]
    os_queries = [
        hex(ins[k][0])
        for k, t in calls
        if "os::re_export::Os" in names.get(t, "") and names[t].endswith("::get_name")
    ]
    eq((len(indices), len(os_queries)), (6, 6))
    assert all(t != wrapper for _, t in calls)
    print(label, "process", hex(proc), "rec", hex(rec), "wrapper", hex(wrapper))
    print("Os::get_name", *os_queries)
    assert names[rec].startswith(
        (
            "<graphwarrust::graphwar_nodes::GraphwarNodes>::get_node_by_name_rec",
            "graphwarrust::graphwar_nodes::GraphwarNodes::get_node_by_name_rec",
        )
    )
    for j, expected in zip(
        indices, ("IOS_album_holder", "Android_mediastore_holder") * 3
    ):
        k, _ = calls[j]
        prev = ins[k - 5 : k]
        if arm:
            page, add, _, n = prev[-4:]
            eq((page[2], add[2], n[2]), ("adrp", "add", "mov"))
            assert page[3].startswith("x2, #") and add[3].startswith("x2, x2, #")
            assert n[3].startswith("w3, #")
            ptr = sum(int(x[3].split("#")[1], 0) for x in (page, add))
            size = int(n[3].split("#")[1], 0)
        else:
            ((pc, width, _, addr),) = [
                x for x in prev if x[2] == "lea" and x[3].startswith("rcx, [rip + ")
            ]
            (length,) = [
                x[3] for x in prev if x[2] == "mov" and x[3].startswith("r8d, ")
            ]
            ptr = pc + width + int(addr.split(" + ")[-1][:-1], 0)
            size = int(length.split(", ")[1], 0)
        eq(read(ptr, size), expected.encode())
        after = [names.get(t, "") for _, t in calls[j + 1 : j + 6]]
        assert "InaccessibleGuard" in after[0] and after[0].endswith("::drop")
        assert "::call_deferred" in after[-1]
        print(
            hex(ins[k][0]),
            expected,
            "guard drop then conditional queue",
            hex(ins[calls[j + 5][0]][0]),
        )
    # Capture the non-inline clone/expect form. Other sites can inline either stage.
    j = indices[2]
    for off, marker in enumerate(
        ("::base_mut", "::clone", "::owned_cast", "::expect"), -4
    ):
        k, target = calls[j + off]
        assert marker in names[target]
        print(hex(ins[k][0]), hex(target), names[target])


def cross():
    import subprocess
    from macos_symbols import Mach, slices
    from module_container_oracle import AndroidOracle
    from media_drop_sites import ROOT, check_mac, check_android

    if not __debug__:
        raise AssertionError("disallow -O")
    for arch, data in slices().items():
        m = Mach(arch, data, extra_crates=(b"godot_core", b"godot_cell", b"core"))
        check_mac(m)
        proc = m.one(
            f"<{ROOT} as godot_core::gen::classes::node::re_export::INode>::process"
        )
        sym = (
            "<graphwarrust::graphwar_nodes::GraphwarNodes>::get_node_by_name_rec::"
            "<godot_core::gen::classes::control::re_export::Control>"
        )
        rec, wrapper = map(m.one, (sym, sym.replace("_rec", "")))
        names = {pc: n for n, addrs in m.names.items() for pc in addrs}
        verify(
            "Mac " + arch,
            lambda a, n: data[a : a + n],
            proc,
            m.span(proc),
            names,
            rec,
            wrapper,
            arch == "arm64",
        )
    check_android()
    a = AndroidOracle()
    nm = subprocess.check_output(["nm", "-nSC", a.so], text=True)
    syms = {
        int(p[0], 16): (int(p[1], 16), p[3])
        for row in nm.splitlines()
        if len(p := row.split(maxsplit=3)) == 4 and p[2] in ("t", "T")
    }
    proc = 0x39C8A0
    verify(
        "Android",
        a.rd,
        proc,
        a.rd(proc, syms[proc][0]),
        {p: s[1] for p, s in syms.items()},
        0x3A51A8,
        0x3A21DC,
        True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--cross", action="store_true", help="also check Android and macOS call sites"
    )
    parser.add_argument("--player", type=Path, action="append", required=True)
    parser.add_argument("--source", type=Path, help="Matching graphwar_nodes.rs for an older player")
    parser.add_argument(
        "--legacy-window",
        action="store_true",
        help="explicitly reproduce the pre-fix mismatch",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    cases = ("collision", "sibling-only", "self-only", "nested", "detached", "window")
    expected = {}
    before = pair.CHILDREN
    try:
        for path in [None, *args.player]:
            vm = HolderTree(path, source=args.source)
            legacy = path is not None and args.legacy_window
            queries = list(
                original_queries(vm) if path is None else player_queries(vm, legacy)
            )
            eq(
                Counter(q.name for q in queries),
                Counter({name: 3 if path is None else 1 for name in HOLDERS}),
            )
            for q in queries:
                for case in cases:
                    item = q.name, case
                    outcome = run(vm, q, case, legacy)
                    if not legacy:
                        eq(outcome, expected.setdefault(item, outcome))
                    else:
                        eq(outcome[0] == expected[item][0], case == "nested")
                print(
                    hex(q.site),
                    q.name,
                    "window mismatch reproduced" if legacy else "descendants verified",
                    len(cases),
                )
    finally:
        pair.CHILDREN = before
    if args.cross:
        cross()


if __name__ == "__main__":
    main()
