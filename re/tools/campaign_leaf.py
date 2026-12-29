#!/usr/bin/env python3
"""Probe valid setup_level routes and the effects of each opening in a Linux room.

Five original images and optional Linux player libraries run to the first
registry read or a standalone leaf. Only Linux runs the complete dispatch.
The cut cases mask a successful request's return after its effects. No caller
is assumed to use the result of setup_level or its individual leaves.
"""

import argparse
import gc
import hashlib
import json
import re
from pathlib import Path

import capstone as cs
from campaign_callbacks import LEVEL
from campaign_layout_edges import originals
from campaign_setup_order import BOTS, build
from campaign_setup_return import LINUX_SP, SITES
from id_maker_oracle import LINUX
from linux_oracle import SHA256, _require as check
from macos_history import tsv
from player_machine import AX, DX, IP, SP, Machine, player_elf_machines
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.arm64_const import UC_ARM64_REG_LR as LR, UC_ARM64_REG_SP as ARMSP

LEVELS = range(21)
LEAVES = set(range(4, 10)) | set(range(14, 21))
FIRST = {"empty": 90, "full": 120, "cut": 93, "present": 93}
# Original Linux ID increments: human or bot soldier, bot player, target, sync.
STORES = {"s": 0x474B55, "b": 0x473A54, "t": 0x46F389, "c": 0x46F6A6}


def anchors():
    rows = [r for r in tsv("level_setup_anchors.tsv") if r["level"].isdigit()]
    check([int(r["level"]) for r in rows] == list(LEVELS), "level anchors")
    check(tuple(i for i in LEVELS if rows[i]["bot"] != "-") == BOTS, "bot levels")
    for i, r in enumerate(rows):
        check(r["kind"] == ("standalone" if i in LEAVES else "inline"), (i, r["kind"]))
    return rows


def expected(i, mode, row):
    """Predict pumps, request/return, generator, start and ID sites independently."""
    n, t = int(row["soldiers"]), int(row["targets"])
    first = FIRST[mode]
    tags = []
    steps = ""
    if mode != "empty":
        extra = max(n - 2, 0)
        steps = "PP" + "s" * extra + "P"
        if i in BOTS:
            tags.append((0, None) if mode == "full" else (1, first + extra))
            steps += "RrP" if mode == "full" else "RbrP"
            if mode == "present":
                steps += "PP" + "s" * n + "P"
        else:
            check(mode == "present" and t > 0, (i, mode))
            steps += "t" * t + "P"
        if mode == "present":
            steps += "GSc"
    trace, sites = [], []
    for step in steps:
        trace.append(("I" if step in STORES else step, first + len(sites)))
        if step in STORES:
            sites.append(STORES[step])
    return trace, tags, sites


def opening(path, i, mode, row):
    vm, _, setup, (pump, generate, start) = build(
        path, "present" if mode == "cut" else mode
    )
    req = 0x4739C0
    if path:
        suffix = "::GraphwarGameStateManager>::request_new_player"
        req = vm.pick(suffix.replace(">::", "::") if vm._legacy else suffix)
    addr = vm.ident if path else LINUX
    case = (path, i, mode)
    first = vm.u32(addr)
    check(
        first == FIRST[mode] and vm.rd(vm.gsm + 288, 1) == b"\x01",
        (*case, "initial state", first),
    )
    trace, tags, stores = [], [], []

    def at(uc, pc, size, label):
        cursor = vm.u32(addr)
        trace.append((label, cursor))
        if label != "R":
            return
        ret = vm.rq(uc.reg_read(SP))

        def returned(u, a, n, data):
            tag = u.reg_read(AX) & 0xFFFFFFFF
            value = u.reg_read(DX) & 0xFFFFFFFF if tag else None
            tags.append((tag, value))
            if mode == "cut":
                check((tag, value) == (1, cursor), (*case, "before masking", tags))
                u.reg_write(AX, 0)
            trace.append(("r", vm.u32(addr)))

        uc.hook_add(UC_HOOK_CODE, returned, begin=ret, end=ret)

    def write(uc, access, a, n, value, data):
        check(a == addr and n == 4, (*case, "ID store", a, n))
        stores.append(uc.reg_read(IP))
        trace.append(("I", value - 1))

    vm.uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=addr, end=addr + 3)
    for label, pc in (("P", pump), ("R", req), ("G", generate), ("S", start)):
        vm.uc.hook_add(UC_HOOK_CODE, at, label, begin=pc, end=pc)
    vm.uc.ctl_flush_tb()
    key = f"level_{i}".encode()
    p = vm.alloc(32)
    vm.wr(p, key)
    invoke = vm.invoke if path else vm.invoke_sparse
    invoke(
        setup,
        p,
        len(key),
        89,
        vm.server + 88,
        vm.server + 24,
        vm.handler,
        timeout_us=120_000_000,
        **({} if path else {"stack": LINUX_SP}),
    )
    steps, pairs, sites = expected(i, mode, row)
    check(trace == steps and tags == pairs, (*case, trace, tags, steps, pairs))
    check(vm.u32(addr) == first + len(sites), (*case, "final ID"))
    if not path:
        check(stores == sites, (*case, "Linux stores", stores, sites))
    state = vm.rd(vm.gsm + 288, 1)[0]
    check(state == (2 if mode == "present" else 1), (*case, "final state", state))
    wires = {fd: bytes(b) for fd, b in vm.writes.items()}
    events = [
        json.loads(vm.serialize(ev)) if path else vm.wire(ev) for ev in vm.delivered
    ]
    check(
        bool(events) == (mode != "empty") and set(wires) == ({8} if events else set()),
        (*case, "delivery"),
    )
    return len(stores), events, wires


def rooms(rows, path=None, baseline=None):
    print(
        "Linux rooms", hashlib.sha256(path.read_bytes()).hexdigest() if path else SHA256
    )
    observed = {}
    for mode in FIRST:
        levels = BOTS if mode in ("full", "cut") else LEVELS
        ids = delivered = sent = 0
        for i in levels:
            result = opening(path, i, mode, rows[i])
            if baseline is not None:
                check(
                    result == baseline[i, mode],
                    (path, i, mode, "ID count, delivered events or wire mismatch"),
                )
            observed[i, mode] = result
            count, events, wires = result
            ids += count
            delivered += len(events)
            sent += sum(map(len, wires.values()))
            gc.collect()
        print(mode, len(levels), "IDs", ids, "delivered", delivered, "bytes", sent)
    return observed


def leaf_table(tag, vm, rows):
    if tag == "linux":
        pairs = [(i, int(rows[i]["vaddr"], 16)) for i in LEAVES]
    elif tag in ("windows", "android"):
        win = tag == "windows"
        source = "windows_name_to_addr.tsv" if win else "denom_outside.tsv"
        pairs = [
            (int(match[1]), int(r["func_va" if win else "android_addr"], 16))
            for r in tsv(source)
            if r["type" if win else "owner"] == "GraphwarLevelManager"
            and ("closure" not in r["norm_name"] if win else r["form"] == "business")
            and (match := re.fullmatch(r"setup_level_(\d+)", r["method"]))
        ]
    elif tag.startswith("mac"):
        pairs = [(i, vm.image.one(LEVEL + "setup_level_" + str(i))) for i in LEAVES]
    else:
        pairs = [
            (int(match[1]), pc)
            for pc, name in vm.symbols
            if (
                match := re.search(
                    r"::GraphwarLevelManager>?::setup_level_(\d+)$", name
                )
            )
        ]
    table = dict(pairs)
    check(
        len(pairs) == len(set(table.values())) == len(LEAVES) and set(table) == LEAVES,
        (tag, pairs),
    )
    return table


class Stop(Exception):
    pass


def routes(tag, vm, rows):
    if tag == "player":
        (entry,) = [
            pc
            for pc, name in vm.symbols
            if re.search(r"::GraphwarLevelManager>?::setup_level$", name)
        ]
    else:
        entry = SITES[tag][1]
    table = leaf_table(tag, vm, rows)
    p, args, rc = vm.alloc(32), vm.alloc(1024), vm.alloc(88)
    vm.wr(args, rc.to_bytes(8, "little"))
    vm.wr(args + 0x88, vm.alloc(88).to_bytes(8, "little"))
    arm = tag in ("android", "mac_arm")
    md = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        if arm
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    md.detail = True
    trace = []

    def at(uc, pc, n, data):
        sp = uc.reg_read(ARMSP if arm else SP)
        ret = uc.reg_read(LR) if arm else vm.rq(sp)
        trace.append((pc, n, sp, ret))
        if pc in table.values():
            raise Stop(pc)

    def read(*unused):
        raise Stop(None)

    vm.uc.hook_add(UC_HOOK_CODE, at)
    vm.uc.hook_add(UC_HOOK_MEM_READ, read, begin=rc, end=rc + 87)
    branches = []
    for i in LEVELS:
        vm.uc.ctl_flush_tb()
        key = f"level_{i}".encode()
        vm.wr(p, key)
        trace.clear()
        params = (p, len(key), 89, args, args + 0x88, args + 0x200)
        try:
            if tag == "windows":
                vm.wq(vm.SP + 0x28, params[4])
                vm.wq(vm.SP + 0x30, params[5])
                vm.invoke(entry, *params[:4])
            elif tag == "linux":
                vm.invoke_sparse(entry, *params, stack=LINUX_SP)
            else:
                vm.invoke(entry, *params)
            raise AssertionError((tag, i, "returned before leaf or registry"))
        except Stop as e:
            check(e.args == (table.get(i),), (tag, i, e))
        check(trace[0][0] == entry, (tag, i, trace[0]))
        if i not in LEAVES:
            if tag == "linux":
                check(
                    int(rows[i]["vaddr"], 16) in {pc for pc, *_ in trace},
                    (tag, i, "inline arm"),
                )
            continue
        pc, n, _, _ = trace[-2]
        (ins,) = md.disasm(vm.rd(pc, n), pc)
        check(
            ins.mnemonic == ("b" if arm else "jmp")
            and ins.operands[0].type == cs.CS_OP_IMM
            and ins.operands[0].imm == table[i]
            and trace[0][2:] == trace[-1][2:],
            (tag, i, "tail transfer", ins),
        )
        branches.append(f"{i}@{pc:x}->{table[i]:x}")
    print(
        tag,
        hex(entry),
        "tails",
        len(branches),
        "registry first",
        len(LEVELS) - len(branches),
        *branches,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", action="append", type=Path, default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("keep guest assertions enabled")
    machines = player_elf_machines(args.player)
    check(all(v == 62 for v in machines.values()), "expected Linux x86_64 players")
    rows = anchors()
    seen = []
    for tag, vm, *_ in originals():
        routes(tag, vm, rows)
        seen.append(tag)
        del vm
    check(sorted(seen) == sorted(SITES), "missing or duplicate original")
    for path in args.player:
        routes("player", Machine(path), rows)
        gc.collect()
    baseline = rooms(rows)
    for path in args.player:
        rooms(rows, path, baseline)
    print(
        "PASS",
        len(seen),
        "original route prefixes, Linux openings, players compared",
        len(args.player),
    )


if __name__ == "__main__":
    main()
