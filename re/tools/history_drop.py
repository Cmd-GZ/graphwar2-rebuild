#!/usr/bin/env python3
"""Observe the FunctionHistoryRecorder destructor and a Linux cleanup-only Vec.

The publication case feeds Linux FunctionInfo through the subscriber. All
destructor cases supply synthetic reference counts. The exceptional edge
injects a landing-pad transfer without unwinding the OS stack.
"""

import argparse
from hashlib import sha256
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm64_const import UC_ARM64_REG_LR

from function_manager_oracle import Oracle, PID, SID
from linux_oracle import REF_DIR, _require as check
from macos_machine import MachMachine
from macos_symbols import images
from player_machine import AX, DI, DX, IP, SI, SP, Machine
from v3_gap_b6_backend_drop import (
    EXPECTED_SHA256,
    GenericElf64,
    disasm_arm64,
    disasm_x64,
    parse_lsda,
    resolve_x64_call,
)

LINUX = REF_DIR / "game" / "libgraphwarrust.so"
DROP, CLEANUP, PAD = 0x47C310, 0x47D970, 0x47C3EF
HISTORY = "function_history_recorder::FunctionHistoryRecorder"
CELL = f"core::cell::RefCell<gw2_rebuild::{HISTORY}>"
MAC_CELL = "core::ptr::drop_glue::<" + CELL.replace("gw2_rebuild", "graphwarrust") + ">"
MAC_VEC = "core::ptr::drop_glue::<alloc::vec::Vec<graphwarrust::function_history_recorder::FunctionData>>"


def words(*xs):
    return struct.pack(f"<{len(xs)}Q", *xs)


def watch(m, counters, log):
    def write(u, op, a, n, v, _):
        if a in counters:
            check((n, v) == (8, m.rq(a) - 1), ("counter", a, n, v))
            log.append(counters[a])

    return m.uc.hook_add(UC_HOOK_MEM_WRITE, write)


def published():
    m = Oracle()
    for i, text in enumerate(["x", "", "x+y", None]):
        m.step("set", SID, 20 + i, "x", text)
        check(
            m.step("pump")["appended"] == ([] if text is None else [[text, PID, SID]])
        )
    h = m.history
    own, queue, modules = (m.rq(h + b) for b in (24, 32, 40))
    check(own == h - 24 and queue == m.queue and modules != queue)
    check(m.rq(h) == 4 and m.rq(h + 16) == 3)
    buf = m.rq(h + 8)
    # Model the last strong owner while keeping the shared module table.
    m.wq(own, 0)
    m.wq(modules + 8, 2)
    check(m.rq(queue) > 1 and m.rq(own + 8) > 1)
    log = []
    watch(m, {own + 8: "self", queue: "queue", modules + 8: "container"}, log)
    m.trace(
        0x528070, lambda u, _: log.append(tuple(u.reg_read(r) for r in (DI, SI, DX)))
    )
    check(m.rq(0x9584F8) == DROP)
    m.invoke(m.rq(0x9584F8), h - 8)
    check(
        log
        == [
            "self",
            "queue",
            "container",
            (m.rq(buf + 8), 1, 1),
            (m.rq(buf + 72), 3, 1),
            (buf, 128, 8),
        ],
        log,
    )
    print(
        "Linux publisher: 3 x (String, player, soldier), counters before 1/3/128-byte frees"
    )


def routes(m):
    obj = GenericElf64(LINUX, "linux_x64")
    check(obj.fdes[DROP] == (DROP, 0x47C40F, 0xA8524))
    check(obj.fdes[CLEANUP][:2] == (CLEANUP, 0x47D9EE) and not obj.fdes[CLEANUP][2])
    lo, hi, lsda = obj.fdes[DROP]
    rows = parse_lsda(obj.read_va(lsda, 128), lo, lsda)
    check(rows == [(0x47C335, 0x47C33F, PAD, 0), (0x47C33F, hi, 0, 0)], rows)
    ins = {i.address: i for i in disasm_x64(obj.read_va(lo, hi - lo), lo)}
    pc = 0x3C30C1
    ctrl = disasm_x64(obj.read_va(pc, 6), pc)[0]
    check(resolve_x64_call(ctrl, m.relative_slots) == (0x3C2530, 0x9BAC98))
    check(resolve_x64_call(ins[0x47C339], m.relative_slots) == (0x5248A0, 0x9BAB38))
    for pc, target in [(0x47C3F6, 0x527E80), (0x47C402, CLEANUP), (0x47C40A, 0x94B340)]:
        check(ins[pc].mnemonic == "call" and ins[pc].operands[0].imm == target)
    check(m.rd(0x9584F8, 32) == words(DROP, 56, 8, 0x47ABE0))
    check(m.rq(0x9BA5A0) == 0x528070)


def at(m, pc, cb):
    return m.uc.hook_add(UC_HOOK_CODE, cb, begin=pc, end=pc)


def guest(m, free, log):
    if isinstance(m, Machine):
        m.hooks[free] = lambda u: log.append(tuple(u.reg_read(r) for r in (DI, SI, DX)))
        return

    def release(u, *_):
        log.append(tuple(u.reg_read(r) for r in m.args[:3]))
        if m.arm:
            u.reg_write(m.pc, u.reg_read(UC_ARM64_REG_LR))
        else:
            sp = u.reg_read(m.sp)
            u.reg_write(m.sp, sp + 8)
            u.reg_write(m.pc, m.rq(sp))

    at(m, free, release)


def landing(m, cell, log):
    def jump(u, *_):
        check(u.reg_read(DI) == cell + 40 and log == ["self", "queue"])
        u.reg_write(AX, 0x12345678)
        u.reg_write(IP, PAD)

    def clean(u, *_):
        check(u.reg_read(DI) == cell + 8 and m.rq(u.reg_read(SP)) == 0x47C407)
        log.append("vec")

    def resume(u, *_):
        check(u.reg_read(DI) == 0x12345678)
        log.append("resume")
        u.reg_write(IP, m.RET_SENTINEL)

    return [at(m, 0x47C339, jump), at(m, CLEANUP, clean), at(m, 0x47C40A, resume)]


def run(m, entry, log, cap, n, *, old=False, last=False, route="normal"):
    log.clear()
    own, queue, mods = m.alloc(72), m.alloc(88), m.alloc(72)
    cell = own + 16
    buf = m.alloc(32 * cap) if cap else 8
    # String capacity differs from its live length. The middle entry has no allocation.
    text = []
    for i in range(n):
        size = (6, 0, 9)[i]
        p = m.alloc(size) if size else 1
        if size:
            m.wr(p, b"x")
            text.append((p, size, 1))
        m.wr(
            buf + 32 * i,
            words(size, p, int(bool(size))) + struct.pack("<II", 7 + i, 101 + i),
        )
    if cap:
        text.append((buf, cap * 32, 8))
    m.wr(own, words(0, 3, 0, cap, buf, n, own, queue, mods))
    m.wr(queue, words(1 if last else 2, 1, 0, 0, 8, 0, 0, 0, 8, 0, 0))
    m.wr(mods, words(0 if last else 1, 1 if last else 2))
    hooks = [watch(m, {own + 8: "self", queue: "queue", mods + 8: "container"}, log)]
    refs = ["self", "queue"]
    if last and route == "normal":
        refs.append((queue, 88, 8))
    refs.append("container")
    if last:
        refs.append((mods, 72, 8))
    if route == "pad":
        hooks.extend(landing(m, cell, log))
        want = refs + ["vec"] + text + ["resume"]
    elif route == "vec":
        want = text
    else:
        want = text + refs if old else refs + text
    m.uc.ctl_flush_tb()
    m.invoke(entry, cell + (8 if route == "vec" else 0))
    for handle in hooks:
        m.uc.hook_del(handle)
    check(log == want, (hex(entry), route, cap, n, last, log, want))


def suite(m, drop, free, vec=None, *, old=False, linux=False):
    log = []
    guest(m, free, log)
    for cap, n in ((0, 0), (4, 0), (1, 1), (5, 3)):
        for last in (False, True):
            run(m, drop, log, cap, n, last=last, old=old)
        if vec:
            run(m, vec, log, cap, n, route="vec")
        if linux:
            run(m, drop, log, cap, n, last=True, route="pad")
    print(
        hex(drop),
        "8 normal",
        "entries first" if old else "entries last",
        "4 isolated Vec" if vec else "",
        "4 pad transfers" if linux else "",
    )


def reject_wrong_order(m, drop, free, old=False):
    log = []
    guest(m, free, log)
    try:
        run(m, drop, log, 5, 3, old=not old)
    except AssertionError as exc:
        (detail,) = exc.args
        check(detail[:5] == (hex(drop), "normal", 5, 3, False), exc)
        check(detail[5] != detail[6], "rejected for a different reason")
    else:
        raise AssertionError("wrong declaration order accepted")


def bad_stride(m):
    # Change only the addend of add r12, 0x20 to the String stride (24 bytes).
    for pc, route in ((0x47C3A3, "normal"), (0x47D9A3, "vec"), (0x47D9A3, "pad")):
        log = []
        guest(m, 0x528070, log)
        entry = CLEANUP if route == "vec" else DROP
        check(m.rd(pc, 1) == b"\x20")
        m.wr(pc, b"\x18")
        try:
            run(m, entry, log, 5, 3, route=route, last=route == "pad")
        except AssertionError as exc:
            (detail,) = exc.args
            check(detail[:4] == (hex(entry), route, 5, 3), exc)
            # With a 24-byte step, the packed IDs become a purported capacity.
            check((0, 7 + (101 << 32), 1) in log, (route, log))
        else:
            raise AssertionError(("String stride accepted", route))
        finally:
            m.wr(pc, b"\x20")
            m.uc.ctl_flush_tb()
    print("rejected String stride in normal, isolated and injected paths")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--previous", type=Path, action="append", default=[])
    p.add_argument("--player", type=Path, action="append", default=[])
    args = p.parse_args()
    published()
    linux = Machine(LINUX, reference=True)
    routes(linux)
    suite(linux, DROP, 0x528070, CLEANUP, linux=True)
    if args.negative:
        reject_wrong_order(linux, DROP, 0x528070)
        bad_stride(linux)
    machos = images()
    check(set(machos) == {"x86_64", "arm64"})
    for arch, image in machos.items():
        arm = arch == "arm64"
        check(
            sha256(image.data).hexdigest()
            == EXPECTED_SHA256["macos_arm64" if arm else "macos_x64"]
        )
        drop, vec = image.one(MAC_CELL), image.one(MAC_VEC)
        check((drop, vec) == ((0x2AB04, 0x2C908) if arm else (0x76870, 0x78A20)))
        disasm = disasm_arm64 if arm else disasm_x64
        code = {i.address: i for i in disasm(image.span(drop), drop)}
        call = code[0x2AC18 if arm else 0x76951]
        check(
            call.mnemonic == ("bl" if arm else "call") and call.operands[0].imm == vec
        )
        print("macOS", arch, hex(call.address), "->", hex(vec))
        suite(MachMachine(image, lse=True), drop, 0x174074 if arm else 0x1963D0, vec)
    for old, paths in [(True, args.previous), (False, args.player)]:
        for path in paths:
            m = Machine(path)
            names = {
                f"core::ptr::{verb}<{CELL}>"
                for verb in ("drop_in_place", "drop_in_place::", "drop_glue::")
            }
            (drop,) = {pc for pc, label in m.symbols if label in names}
            free = m.one("__rustc::__rust_dealloc")
            suite(m, drop, free, old=old)
            if args.negative:
                reject_wrong_order(m, drop, free, old)
    if args.negative:
        print(
            "rejected reversed release order in",
            1 + len(args.player) + len(args.previous),
            "Linux images",
        )


if __name__ == "__main__":
    main()
