"""Inspect Rust cleanup-only handlers in the supplied Linux libraries.

Transfer at panics and the typed worker launch to their actual cleanup pad.
Use a synthetic unwind marker. Never start a thread or unwind on the host.
"""

import argparse
import gc
from pathlib import Path
import subprocess

from unicorn import UC_HOOK_CODE

from player_machine import AX, DI, DX, SI, IP, SP, rustc_196, player_elf_machines
from bot_module_lookups import Case, BOT, ALL, pack
from linux_oracle import REF_DIR, _require as check
from v3_gap_b6_backend_drop import (
    Elf,
    parse_lsda,
    parse_elf_eh_frame,
    resolve_x64_call,
    disasm_x64,
)

MARKER = 0xAA55FFAA


class Unwound(Exception):
    pass


def unwind(elf, path):
    if not path:
        return 0x94B340
    relocs = subprocess.check_output(["readelf", "-rW", path], text=True)
    [slot] = [
        int(cols[0], 16)
        for cols in map(str.split, relocs.splitlines())
        if len(cols) >= 5
        and cols[2] == "R_X86_64_JUMP_SLOT"
        and cols[4].split("@")[0] == "_Unwind_Resume"
    ]
    plt = elf.sec(".plt")
    [resume] = [
        i.address
        for i in disasm_x64(elf.read(plt["addr"], plt["size"]), plt["addr"])
        if i.mnemonic == "jmp" and resolve_x64_call(i, {slot: slot}) == (slot, slot)
    ]
    return resume


def sites(c, path):
    elf = Elf(path or REF_DIR / "game/libgraphwarrust.so")
    eh = elf.sec(".eh_frame")
    start, stop, lsda = parse_elf_eh_frame(
        elf.data, eh["offset"], eh["size"], eh["addr"]
    )[c.turn]
    rows = parse_lsda(elf.read(lsda, 2048), start, lsda)
    code = disasm_x64(c.m.rd(start, stop - start), start)
    sites = {i.address for i in code}
    rel = {}
    for i in code:
        if i.mnemonic == "call" and "rip" in i.op_str:
            slot = i.address + i.size + i.disp
            rel[slot] = c.m.rq(slot)
    if path:

        def lookup(what):
            [target] = [
                pc
                for pc, name in c.m.symbols
                if name.startswith(
                    "<std::sync::mpmc::"
                    + what
                    + "<alloc::vec::Vec<gw2_rebuild::graphwar_function_evolutionator::FunctionResult>> as core::ops::drop::Drop>::drop"
                )
            ]
            return target

        receiver, sender = lookup("Receiver"), lookup("Sender")
        release = c.m.one("__rustc::__rust_dealloc")
    else:
        check(c.m.rq(0x9BAC98) == 0x3C2530)
        receiver, sender, release = 0x404DF0, 0x402C20, 0x528070
    select = {
        pc: name
        for pc, (name, _) in c.panics.items()
        if name in ("unwrap", "borrow", "result")
    }
    select.update(
        {
            c.spawn: "spawn",
            receiver: "rx",
            sender: "tx",
            unwind(elf, path): "resume",
            release: "free",
        }
    )
    for i in code:
        if i.mnemonic != "call":
            continue
        dest = resolve_x64_call(i, rel)
        if dest is None or dest[0] not in select:
            continue
        label = select[dest[0]]
        pad = 0
        if label in ("unwrap", "borrow", "result", "spawn"):
            [(lo, hi, pad, action)] = [
                row for row in rows if row[0] <= i.address < row[1]
            ]
            check(i.address + i.size <= hi and pad in sites and action == 0, "bad LSDA")
        yield i.address, label, pad


def exercise(path, fail, mod):
    c = Case(path, False)
    m = c.m
    logs = []
    channels = []

    def at(u, pc, n, record):
        label, pad = record
        sp = u.reg_read(SP)
        if label == "resume":
            check(u.reg_read(DI) == MARKER)
            raise Unwound
        if label in ("unwrap", "borrow", "result", "spawn"):
            check(label == fail, (label, fail))
            c.note("fault", label)
            logs.append((label, pc, pad))
            u.reg_write(AX, MARKER)
            u.reg_write(DX, 0)
            u.reg_write(IP, pad)
            return
        if label in ("tx", "rx"):
            slot = u.reg_read(DI)
            check(m.rq(slot) == 1)
            channel = m.rq(slot + 8)
            check(
                m.rq(channel + 0x180) == 1
                and m.rq(channel + 0x188) == int(label == "rx"),
                ("channel", hex(channel), m.rq(channel + 0x180), m.rq(channel + 0x188)),
            )
            channels.append(channel)
            logs.append((label, pc, slot - sp))
            c.note(label, slot - sp)
        if label == "free":
            check(u.reg_read(SI) == 600000 and u.reg_read(DX) == 1)
            c.note("free", 600000)

    for pc, label, pad in sites(c, path):
        m.uc.hook_add(UC_HOOK_CODE, at, (label, pad), begin=pc, end=pc)
    m.uc.ctl_flush_tb()
    if fail == "unwrap":
        m.wr(c.slots[c.r[mod]], pack(m.rq(c.slots[c.bot])))
    elif fail == "borrow":
        m.wr(c.r[mod] + 16, pack(ALL))
    elif fail == "result":
        m.wr(c.obstacle_lock + 4, b"\1")
    try:
        c.once("bot")
    except Unwound:
        pass
    else:
        raise AssertionError("no unwind")
    steps = [(k, v) for k, v, _ in c.timeline]
    i = steps.index(("fault", fail))
    check(steps[0] == ("mpsc", 1) and steps.count(("mpsc", 1)) == 1)
    seq = BOT if fail == "spawn" else BOT[: BOT.index(mod) + 1]
    check([name for name, _, _ in c.calls] == list(seq))
    check(m.u32(c.slot + 8) == c.idle and m.rq(c.c) == 1 and not m.rq(c.c + 16))
    check(all(m.rq(rc) == 1 for rc in c.r.values()))
    check(len(set(channels)) == 1)
    check([k for k, _, _ in logs] == [fail, "rx"] + ([] if fail == "spawn" else ["tx"]))
    cleanup = steps[i + 1 :]
    expected = [(mod + ".rc", 1)] if fail == "borrow" else []
    if fail == "spawn":
        expected.append(("Obstacle.arc", 1))
    else:
        if fail == "result":
            expected.extend([("obstacle.lock", 0), ("Obstacle.arc", 1)])
        elif mod != "Obstacle":
            expected.extend((k + ".arc", 1) for k in seq[-2:0:-1])
            expected.extend([("free", 600000), ("Obstacle.arc", 1)])
        check(all(m.rq(p) == 1 for p in c.arcs.values()), "retained Arc")
    expected.extend((k, offset) for k, _, offset in logs[1:])
    check(cleanup == expected, (fail, mod, cleanup, expected))
    print(
        fail,
        mod,
        " ".join(f"{what}({pc:x}/{info:x})" for what, pc, info in logs),
        " ".join(f"{k}={v}" for k, v in cleanup),
    )
    return logs


def common(rows, split):
    check(len(rows) == 16)
    [rx] = {r[1] for r in rows[:-1]}
    [tx] = {r[2] for r in rows[:-1]}
    check(rx[1] != tx[1] and rx[2] != tx[2])
    launch = rows[-1][1]
    check(
        (rx[1] != launch[1]) == split and (rx[2] != launch[2]) == split,
        "receiver site or slot",
    )
    return rx, tx, launch


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    for name in ["player", "split"]:
        ap.add_argument("--" + name, type=Path, action="append", default=[])
    a = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    check(
        set(player_elf_machines(a.player, a.split).values()) == {62},
        "expected Linux x86-64 image",
    )
    for p in [None, *a.player, *a.split]:
        print(p or "Reference")
        if p:
            check(rustc_196(p), "requires rustc 1.96 v0")
        rows = []
        for fail in ("unwrap", "borrow", "result", "spawn"):
            for mod in BOT if fail in ("unwrap", "borrow") else [BOT[0]]:
                rows.append(exercise(p, fail, mod))
                gc.collect()
        rx, tx, spawn = common(rows, p in a.split)
        if not p:
            check(rx == ("rx", 0x47A2D2, 0xA8) and tx == ("tx", 0x47A2E3, 0xF0))
            check(rows[-1][0] == ("spawn", 0x479DA4, 0x47A08E))
        print(
            "receiver before and at launch",
            *(f"{pc:#x}/rsp+{off:#x}" for _, pc, off in [rx, spawn]),
        )
        try:
            common(rows, p not in a.split)
        except AssertionError as error:
            check(str(error) == "receiver site or slot")
        else:
            raise AssertionError("accepted swapped receiver role")
        print(
            "PASS",
            "split" if p in a.split else "player" if p else "reference",
            "16 cleanup paths, opposite role rejected",
        )
    if not a.player:
        print("SKIP no common-slot player")
    if not a.split:
        print("SKIP no split-slot player")


if __name__ == "__main__":
    main()
