#!/usr/bin/env python3
"""Follow GraphwarButton create/recreate through registered free, in Linux guest memory.

The engine, callback environments and optional scene handles are synthetic.
No real Godot process is started. Only unborrowed normal destruction is tested.
"""

import argparse
import hashlib
from pathlib import Path
from struct import pack
from unittest.mock import patch

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_MEM
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ, UC_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP as IP
from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX

import gdext_registration as gd
from gdext_layout import linux_player_layout
from linux_oracle import REF_DIR, emu, _require as check
from player_machine import player_elf_machines, rustc_196


def q(*values):
    return pack(f"<{len(values)}Q", *values)


def verify(trace, expected):
    check(trace == expected, ("drop order", trace, expected))


def run(player=None, negative=False, location=None):
    if player is None:
        with patch.object(emu, "SO", str(REF_DIR / "game/libgraphwarrust.so")):
            t = next(gd.targets(None, []))
        v = t.vm
        binding, live = v.rq(0x9BA6B0), 0x14F0
        ensure, naming, construct, validity, free = (
            v.rq(p) for p in (0x9BA6A8, 0x9BB698, 0x9BB6A0, 0x9BAD68, 0x9BA5A0)
        )
        check(free == 0x528070)
        drop_methods = {0x3BA1A0, 0x419BD0, 0x4DB0A0}
    else:
        t = gd.player(player)
        v = t.vm

        def one(part):
            pcs = {pc for name, labels in t.symbols.items() if name.endswith(part) for pc in labels}
            check(len(pcs) == 1, (part, pcs))
            return pcs.pop()

        layout = linux_player_layout(v, player, one("::BindingStorage>::storage::BINDING"))
        binding, live = layout.binding, layout.live
        ensure = one("::BindingStorage>::ensure_main_thread")
        naming = one("::ClassId>::string_sys")
        construct = one("godot_ffi::classdb_construct_object")
        validity = one("::InstanceId>::lookup_validity")
        free = one("__rustc::__rust_dealloc")
        owner_type = "::<gw2_rebuild::graphwar_button::GraphwarButton>"
        drop_methods = set().union(*(
            t.symbols.get("core::ptr::" + fn + owner_type, set()) for fn in ("drop_in_place", "drop_glue")
        ))

    rows, _ = gd.initialize(t, t.initializers())
    row = rows["GraphwarButton"]
    sites = tuple(row[k] for k in ("create", "recreate", "free"))
    check(len(set(sites)) == 3 and all(sites))
    if not player:
        check(sites == (0x40F820, 0x415E80, 0x40E800))
        storage = {0x3A1BF0}
    else:
        check({row["free"]} == t.symbols["godot_core::registry::callbacks::free" + owner_type])
        storage = t.symbols.get("godot_core::storage::instance_storage::destroy_storage" + owner_type, set())
        check(len(storage) <= 1, storage)
    print(hashlib.sha256(v.data).hexdigest(), "create/recreate/free", *map(hex, sites))

    def text(u):
        check((u.reg_read(SI), u.reg_read(DX)) == (1, 0))
        strings.append(0xA1101 + len(strings))
        v.wq(u.reg_read(DI), strings[-1])

    def bind(u, entry):
        check(u.reg_read(DI) == obj)
        bound.append((entry, u.reg_read(DX)))

    def identify(u):
        check(u.reg_read(DI) == obj)
        return iid

    def discard(u):
        ptr = u.reg_read(DI)
        seq.append(("text", ptr, v.rq(ptr)))

    def release(u):
        seq.append(("free", u.reg_read(DI), u.reg_read(SI), u.reg_read(DX)))

    def trap(u, pc):
        drops.append((pc, u.reg_read(DI)))

    v.wr(binding + live, b"\1")
    for slot, fn in [(0x250, text), (0x460, identify), (0x440, lambda u: bind(u, 0x440)),
                     (0x430, lambda u: bind(u, 0x430)), (0x11E0, discard)]:
        addr = v.alloc(16)
        v.hook(addr, fn)
        v.wq(binding + slot, addr)
    v.hook(ensure, lambda u: 0)
    v.hook(naming, lambda u: u.reg_read(DI))
    v.hook(construct, lambda u: obj)
    v.hook(validity, lambda u: int(u.reg_read(DI) == iid))
    v.hook(free, release)
    for pc in drop_methods | storage:
        v.trace(pc, trap)
    vt, drop, invoke = v.alloc(40), v.alloc(8), v.alloc(8)
    v.wr(vt, q(drop, 24, 8, invoke, invoke))
    v.hook(drop, lambda u: seq.append(("drop", u.reg_read(DI))))
    v.hook(invoke, lambda u: seq.append(("unexpected call", u.reg_read(DI))))

    targets, routes = set(), set()
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    decoder.detail = True
    tag = 10**9 if player is None or rustc_196(player) else 0xFFFFFFFF
    obj = iid = strings = bound = drops = seq = None

    def case(mode, flags, callbacks, index, mutation=None):
        nonlocal obj, iid, strings, bound, drops, seq
        obj, iid = v.alloc(256), 0xABCD00 + index
        strings, bound, drops, seq = [], [], [], []
        result = v.invoke(row[mode], 0, 0 if mode == "create" else obj)
        check(len(bound) == 2)
        p = bound[0][1]
        check(bound == [(0x440, p), (0x430, p)])
        check(result == (obj if mode == "create" else p))
        cell = v.rq(p)
        st = cell + 0x30
        check(v.rq(cell + 8) == st)
        rc = v.rq(p + 8)
        check(v.rd(st + 0x70, 24) == v.rd(p + 8, 24) == q(rc, obj, iid))
        check(v.rd(rc, 16) == q(2, 1), v.rd(rc, 16).hex())
        check(v.rq(st) == v.rq(st + 24) == 0)
        check(v.rd(st + 0x38, 24) == q(0, 8, 0))
        check(v.rd(st + 0x50, 12) == pack("<QI", 0, 500_000_000))
        check(v.rd(st + 0x68, 4) == pack("<I", tag))
        check(v.rd(st + 0x88, 16) == q(*strings) == q(0xA1101, 0xA1102))
        nodes = [v.alloc(64) for _ in range(3)]
        if flags & 1:
            v.wr(st, q(1, nodes[0], 0x1234))
        if flags & 2:
            v.wr(st + 0x18, q(1, nodes[1], 0x1235, nodes[2]))
        seq.clear()
        wanted = [("button", st), ("rc", 1)]
        if callbacks:
            vec = v.alloc(48)
            a, b = v.alloc(24), v.alloc(24)
            v.wr(st + 0x38, q(3, vec, 2))
            v.wr(vec, q(a, vt, b, vt))
            wanted += [("drop", a), ("free", a, 24, 8), ("drop", b), ("free", b, 24, 8),
                       ("free", vec, 48, 8)]
        wanted += [("text", st + 0x88, strings[0]), ("text", st + 0x90, strings[1]),
                   ("free", cell, 200, 8), ("rc", 0), ("free", rc, 24, 8), ("free", p, 40, 8)]

        def access(u, kind, addr, width, value, _):
            end = addr + width
            if addr == st + 0x70:
                check(kind == UC_MEM_READ and width == 8)
                seq.append(("button", st))
                targets.add(u.reg_read(IP))
            if (addr < st + 0x38 and st < end) or (addr < st + 0x70 and st + 0x50 < end):
                seq.append(("field", addr - st, width))
            if any(addr < node + 64 and node < end for node in nodes):
                seq.append(("node", addr, width))
            if kind == UC_MEM_WRITE and addr == rc and width == 8:
                seq.append(("rc", value))

        if mutation == "swap":
            v.wr(st + 0x88, q(*strings[::-1]))
            i = wanted.index(("text", st + 0x88, strings[0]))
            control = wanted[:i] + [("text", st + 0x88, strings[1]), ("text", st + 0x90, strings[0])] + wanted[i + 2:]
        elif mutation == "omit":
            v.wq(st + 0x48, 1)
            i = wanted.index(("drop", b))
            control = wanted[:i] + wanted[i + 2:]
        token = v.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access)
        try:
            v.invoke(row["free"], 0, p)
        finally:
            v.uc.hook_del(token)
        check(v.rd(p + 32, 1) == b"\1")
        path = [pc for pc, _ in drops]
        for pc, ptr in drops:
            check(ptr == (p if pc in storage else st), (pc, ptr))
        routes.add(tuple(path))
        if mutation is None:
            verify(seq, wanted)
            if negative and index == 15:
                # Feed the same observer synthetic extra accesses to both fields and one target.
                for addr, typ in ((st, "field"), (st + 24, "field"), (nodes[2], "node")):
                    injected = len(seq)
                    access(None, UC_MEM_READ, addr, 8, 0, None)
                    check(len(seq) == injected + 1 and seq[-1][0] == typ, seq)
                    check(seq != wanted, typ)
                    seq.pop()
            return
        check(seq == control and control != wanted, (mutation, seq, control))
        try:
            verify(seq, wanted)
        except AssertionError as e:
            check(e.args[0][0] == "drop order")
        else:
            raise AssertionError(("accepted", mutation))

    for idx in range(16):
        case("create" if idx < 8 else "recreate", idx // 2 % 4, idx % 2 * 2, idx)
    if negative:
        case("create", 3, 2, 16, "omit")
        case("recreate", 3, 2, 17, "swap")
    check(len(targets) == len(routes) == 1, (targets, routes))
    route, = routes
    pc, = targets
    if player is None:
        check(route == (0x3A1BF0, 0x3BA1A0) and pc == 0x3BA1A8)
    else:
        # Layout is determined independently by the receiver of the first Rc load.
        near = max(p for labels in t.symbols.values() for p in labels if p <= pc)
        check(route and route[-1] == near, (route, near))
        check((route[0] in storage and len(route) == 1)
              or (route[-1] in drop_methods and (len(route) == 1 or (len(route) == 2 and route[0] in storage))), route)
    kind = "storage" if route[-1] in storage else "value"
    check(location is None or location == kind, ("Rc owner", location, kind))
    ins = next(decoder.disasm(v.rd(pc, 15), pc))
    check(ins.mnemonic == "mov" and ins.operands[1].type == X86_OP_MEM)
    check(ins.operands[1].mem.disp == (0xA0 if route[-1] in storage else 0x70), ins.op_str)
    print("PASS 16 registered drops", kind, *map(hex, route), "Rc read", hex(pc),
          "mutations", 2 if negative else 0, "observer controls", 3 if negative else 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    for role in ("player", "storage", "value"):
        parser.add_argument("--" + role, type=Path, action="append", default=[],
                            help="compare a player ELF" + ("" if role == "player" else f", require Rc read in {role} drop"))
    args = parser.parse_args()
    groups = {None: args.player, "storage": args.storage, "value": args.value}
    check(all(m == 62 for m in player_elf_machines(*groups.values()).values()))
    run(None, args.negative, "value")
    for role, paths in groups.items():
        for path in paths:
            run(path, args.negative, role)


if __name__ == "__main__":
    main()
