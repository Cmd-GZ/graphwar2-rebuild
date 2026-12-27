#!/usr/bin/env python3
"""Run recorder destructors and the EventInfo vector landing pad.

Only publication uses the real Linux recorder constructor and event body.
Reference counts at the last owner are synthetic. Linux transfers to landing
pads model an exceptional return, without actually unwinding the host stack.
"""

import argparse
from hashlib import sha256
from pathlib import Path

from unicorn import arm64_const as arm

from crossarch_emu import A64
from history_drop import at, guest, watch
from linux_oracle import _require as check
from macos_machine import MachMachine
from macos_symbols import images
from player_machine import AX, DI, IP, SP
from replay_storage_pair import REF, TAG, Recorder, words
from v3_gap_b6_backend_drop import (
    EXPECTED_SHA256,
    GenericElf64,
    disasm_arm64,
    disasm_x64,
    parse_lsda,
    resolve_x64_call,
)

DROP, VECTOR = 0x47BFC0, 0x47D820
CELL = "core::cell::RefCell<gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder>"
MAC_CELL = "core::ptr::drop_glue::<" + CELL.replace("gw2_rebuild", "graphwarrust") + ">"
MAC_VECTOR = "core::ptr::drop_glue::<alloc::vec::Vec<graphwarrust::graphwar_game_recorder::EventInfo>>"


class Android(A64):
    pc = arm.UC_ARM64_REG_PC
    args = (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2)
    arm = True

    def invoke(self, pc, arg):
        self.call(pc, [arg], max_steps=100000)


def linux_sites(m):
    check(m.rd(0x958518, 32) == words(DROP, 64, 8, 0x47AB80), "Any")
    obj = GenericElf64(REF, "linux_x64")
    all_ins = {}
    for start, stop, lsda, expected in [
        (
            DROP,
            0x47C113,
            0xA84C0,
            [
                (0x47BFED, 0x47BFF8, 0x47C0A2, 0),
                (0x47C05D, 0x47C062, 0x47C0C1, 0),
                (0x47C0B1, 0x47C0B9, 0x47C0BB, 1),
                (0x47C0D5, 0x47C0E2, 0x47C10D, 1),
                (0x47C0E2, 0x47C113, 0, 0),
            ],
        ),
        (
            VECTOR,
            0x47D8E3,
            0xA86CC,
            [
                (0x47D84D, 0x47D852, 0x47D892, 0),
                (0x47D8A5, 0x47D8B2, 0x47D8DD, 1),
                (0x47D8B2, 0x47D8E3, 0, 0),
            ],
        ),
    ]:
        check(obj.fdes[start] == (start, stop, lsda), "bounds")
        rows = parse_lsda(obj.read_va(lsda, 128), start, lsda)
        check(rows == expected, rows)
        for i in disasm_x64(obj.read_va(start, stop - start), start):
            all_ins[i.address] = i
    for pc, dst in [
        (0x47C05D, 0x3C9950),
        (0x47C0AC, 0x527E80),
        (0x47C0B4, VECTOR),
        (0x47C0DD, 0x3C9950),
        (0x47D84D, 0x3C9950),
        (0x47D8AD, 0x3C9950),
        (0x47C108, 0x94B340),
        (0x47D8D8, 0x94B340),
    ]:
        i = all_ins[pc]
        check(i.mnemonic == "call" and i.operands[0].imm == dst, hex(pc))
    ctrl = disasm_x64(obj.read_va(0x3C30C1, 6), 0x3C30C1)[0]
    check(resolve_x64_call(ctrl, m.relative_slots) == (0x3C2530, 0x9BAC98), "control")
    check(
        resolve_x64_call(all_ins[0x47BFF2], m.relative_slots) == (0x5248A0, 0x9BAB38),
        "last queue",
    )
    check(m.rq(0x9BA5A0) == 0x528070, "free")


def sites(m):
    if m.ref:
        linux_sites(m)
        return DROP
    names = {
        f"core::ptr::{verb}<{CELL}>"
        for verb in ("drop_in_place", "drop_in_place::", "drop_glue::")
    }
    [drop] = {pc for pc, label in m.symbols if label in names}
    return drop


def counts(m, own, q, mods, log):
    return watch(m, {own + 8: "self", q: "queue", mods + 8: "container"}, log)


def published(m, drop, old):
    for tick, op in [(2, "甲\x00"), (3, 1), (4, "a")]:
        row = m.step(op, tick)
        check(row["outcome"] == "return")
    cell = m.me + 16
    cap, buf, n, own, q, mods = (m.rq(m.body + i) for i in range(0, 48, 8))
    check((cap, n, own) == (4, 3, m.me), "published layout")
    check(row["entries"] == [(60, "甲\x00", 2), (30, 1, 3), (60, "a", 4)])
    m.wr(own, words(0, 2))
    m.wr(q, words(2, 1))
    m.wr(mods, words(1, 2))
    log = []
    hook = counts(m, own, q, mods, log)
    guest(m, m.one("__rustc::__rust_dealloc"), log)
    m.invoke(drop, cell)
    m.uc.hook_del(hook)
    counters = ["self", "queue", "container"]
    frees = [(m.rq(buf + 16), 4, 1), (m.rq(buf + 2 * 80 + 16), 1, 1), (buf, 320, 8)]
    check(log == (frees + counters if old else counters + frees), ("published", log))
    print(
        "published",
        hex(drop),
        "4/1/320-byte frees",
        "before counts" if old else "after counts",
    )


def landing(m, route, log, cell, buf):
    def jump(u, *_):
        ptr = cell + 40 if route == "queue" else buf
        check(u.reg_read(DI) == ptr, "injection argument")
        u.reg_write(AX, 0xFACE1234)
        u.reg_write(IP, pad)

    def cleanup(u, *_):
        check(
            u.reg_read(DI) == cell + 8 and m.rq(u.reg_read(SP)) == 0x47C0B9,
            "cleanup argument",
        )
        log.append("vec")

    def resume(u, *_):
        check(u.reg_read(DI) == 0xFACE1234, "resume")
        log.append("resume")
        u.reg_write(IP, m.RET_SENTINEL)

    call, pad, end = {
        "queue": (0x47BFF2, 0x47C0A2, 0x47C108),
        "event": (0x47C05D, 0x47C0C1, 0x47C108),
        "inside": (0x47D84D, 0x47D892, 0x47D8D8),
    }[route]
    hooks = [at(m, call, jump), at(m, end, resume)]
    if route == "queue":
        hooks.append(at(m, VECTOR, cleanup))
    return hooks


def run(m, entry, log, cap, n, old=False, last=False, route="normal"):
    log.clear()
    own, q, mods = m.alloc(80), m.alloc(88), m.alloc(72)
    cell = own + 16
    buf = m.alloc(cap * 80) if cap else 8
    frees = []
    for i in range(n):
        size = (7, 0, 13)[i]
        if size:
            ptr = m.alloc(size)
            m.wr(ptr, b"x")
            frees.append((ptr, size, 1))
            data = words(TAG + 60, size, ptr, 1, 9 + i) + bytes(32)
        else:
            data = words(TAG + 30, 2) + bytes(56)
        m.wr(buf + 80 * i, data + words(10 + i))
    if cap:
        frees.append((buf, cap * 80, 8))
    # Dropping the last owner leaves the implicit weak reference alive.
    m.wr(own, words(0, 2, 0, cap, buf, n, own, q, mods, 2))
    m.wr(q, words(1 if last else 2, 1, 0, 0, 8, 0, 0, 0, 8, 0, 0))
    m.wr(mods, words(0 if last else 1, 1 if last else 2))
    hooks = [counts(m, own, q, mods, log)]
    refs = ["self", "queue"]
    if last and route != "queue":
        refs.append((q, 88, 8))
    refs.append("container")
    if last:
        refs.append((mods, 72, 8))
    if route in ("queue", "event", "inside"):
        hooks.extend(landing(m, route, log, cell, buf))
    expected = {
        "normal": frees + refs if old else refs + frees,
        "vector": frees,
        "queue": refs + ["vec"] + frees + ["resume"],
        "event": refs + frees[1:] + ["resume"],
        "inside": frees[1:] + ["resume"],
    }[route]
    m.uc.ctl_flush_tb()
    m.invoke(entry, cell + (8 if route in ("vector", "inside") else 0))
    for hook in hooks:
        m.uc.hook_del(hook)
    check(log == expected, (hex(entry), route, cap, n, last, log, expected))


def suite(m, drop, free, vec=None, old=False, linux=False, negative=False):
    log = []
    guest(m, free, log)
    for cap, n in ((0, 0), (4, 0), (1, 1), (5, 3)):
        for last in (False, True):
            run(m, drop, log, cap, n, old, last)
        if vec:
            run(m, vec, log, cap, n, route="vector")
        if linux:
            run(m, drop, log, cap, n, last=True, route="queue")
            if n:
                run(m, drop, log, cap, n, last=True, route="event")
                run(m, vec, log, cap, n, route="inside")
    if negative:
        try:
            run(m, drop, log, 5, 3, not old)
        except AssertionError as exc:
            [r] = exc.args
            check(r[:5] == (hex(drop), "normal", 5, 3, False) and r[5] != r[6], exc)
        else:
            raise AssertionError("reversed release order accepted")
        if linux:
            # Force the loop to repeat its first destructor, without touching a host allocator.
            for call, pc, mode in [
                (drop, 0x47C059, "normal"),
                (vec, 0x47D849, "vector"),
                (drop, 0x47D849, "queue"),
            ]:
                check(m.rd(pc, 1) == b"\x50", "stride")
                m.wr(pc, b"\0")
                try:
                    run(m, call, log, 5, 3, last=(mode == "queue"), route=mode)
                except AssertionError as exc:
                    [r] = exc.args
                    check(r[:4] == (hex(call), mode, 5, 3), exc)
                    repeated = [
                        v for v in log if isinstance(v, tuple) and v[1:] == (7, 1)
                    ]
                    check(len(repeated) == 3 and len(set(repeated)) == 1, log)
                else:
                    raise AssertionError(("zero stride accepted", mode))
                finally:
                    m.wr(pc, b"\x50")
                    m.uc.ctl_flush_tb()
    print(
        hex(drop),
        "8 normal",
        ("4 isolated Vec" if vec else ""),
        ("8 pad transfers" if linux else ""),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--previous", action="append", type=Path, default=[])
    p.add_argument("--player", action="append", type=Path, default=[])
    a = p.parse_args()
    for old, paths in [(False, [None]), (True, a.previous), (False, a.player)]:
        for path in paths:
            m = Recorder(path)
            drop = sites(m)
            published(m, drop, old)
            suite(
                m,
                drop,
                m.one("__rustc::__rust_dealloc"),
                VECTOR if m.ref else None,
                old,
                m.ref,
                a.negative,
            )
    machs = images()
    check(set(machs) == {"x86_64", "arm64"})
    for arch, image in machs.items():
        arm64 = arch == "arm64"
        check(
            sha256(image.data).hexdigest()
            == EXPECTED_SHA256["macos_arm64" if arm64 else "macos_x64"]
        )
        drop = image.one(MAC_CELL)
        pc, vec, free = (
            (0x2A8B4, 0x2C7C0, 0x174074) if arm64 else (0x76662, 0x788C0, 0x1963D0)
        )
        code = disasm_arm64 if arm64 else disasm_x64
        call = next(i for i in code(image.span(drop), drop) if i.address == pc)
        check(
            call.mnemonic == ("bl" if arm64 else "call")
            and call.operands[0].imm == vec
            and vec in image.names[MAC_VECTOR],
            "recorder cleanup Vec",
        )
        print("macOS", arch, hex(pc), "->", hex(vec))
        suite(MachMachine(image, lse=True), drop, free, vec, negative=a.negative)
    m = Android()
    check(sha256(m.data).hexdigest() == EXPECTED_SHA256["android_arm64"], "android")
    drop, pc, vec = 0x4B2864, 0x4B2978, 0x4B40F4
    [call] = disasm_arm64(m.rd(pc, 4), pc)
    check(call.mnemonic == "bl" and call.operands[0].imm == vec, "android cleanup Vec")
    print("Android", hex(pc), "->", hex(vec))
    suite(m, drop, 0x4D93F4, vec, negative=a.negative)
    print("PASS recorder ownership")


if __name__ == "__main__":
    main()
