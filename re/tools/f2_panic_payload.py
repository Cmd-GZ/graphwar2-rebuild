#!/usr/bin/env python3
"""Disambiguate a shared gdext cleanup by the context that calls it.

The guest executes the Linux formatter and the two landing pads with synthetic
payloads. No host panic or host stack unwinding. The Mac comparison exercises
the two named drops separately and checks the actual call target in the parent.
"""

import argparse
from hashlib import sha256
import low_fde_sites as low
from addr_probe import ghidra_starts
from itertools import product
from pathlib import Path
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_LR

from f2_packet import ARM, X86, call, code, fdes, pads, q, rip
from f2_tls import norm
from linux_oracle import REF_DIR, _require as check
from macos_machine import MachMachine
from macos_symbols import Mach, slices
from low_fde_groups import verify_subjects
from player_machine import (
    AX,
    DI,
    DX,
    IP,
    SI,
    SP,
    Machine,
    player_elf_machines,
    rustc_196,
)

CALLER = "<godot_core::meta::error::call_error::CallError>::failed_by_user_panic"
PAYLOAD = "godot_core::private::PanicPayload"
FUTURE = (
    "core::pin::Pin<alloc::boxed::Box<dyn core::future::future::Future<Output = ()>>>"
)
TASK = "godot_core::task::async_runtime::poll_future::{closure#2}"
OWNER, CHILD = 0x8A5030, 0x8C21E0
FLAG = 0x33445566


def tap(m, pc, fn):
    m.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)


def obj(m, data):
    addr = m.alloc(len(data))
    m.wr(addr, data)
    return addr


def reject(test, what):
    try:
        test()
    except AssertionError:
        return
    raise AssertionError(f"negative control accepted: {what}")


def linux(path, reference=None, negative=False):
    check(rustc_196(path), "requires Rust 1.96.0")
    m = Machine(path, reference=reference is None)
    fd = fdes(path)
    parent, drop = OWNER, CHILD
    if reference is not None:
        parent = m.one(CALLER)
        [ins] = [i for i in code(m, fd, parent) if i.address == parent + 0xFB]
        drop = call(m, ins)
        aliases = m.sites(f"core::ptr::drop_in_place::<{PAYLOAD}>")
        check(len(aliases) == 2 and drop in aliases, "payload aliases")
        check(m.one(f"core::ptr::drop_in_place::<{TASK}>") == drop, "missing alias")
        [other] = [pc for pc in aliases if pc != drop]
        check(fd[other][1] == other + 90 and norm(m, other, 90) == norm(m, drop, 90))
        if negative:
            reject(lambda: check(call(m, ins) == other), "alternate same-name drop")
    caller = {i.address - parent: i for i in code(m, fd, parent)}
    child = {i.address - drop: i for i in code(m, fd, drop)}
    check(fd[parent][1] == parent + 270 and fd[drop][1] == drop + 90, "FDE span")
    parts = (norm(m, parent, 270), norm(m, drop, 90))
    if reference is not None:
        check(reference == parts, "Linux body mismatch")
    free = m.one("__rustc::__rust_dealloc")
    check(call(m, caller[0xFB]) == drop and call(m, caller[0x42]) == free)
    check(m.rq(rip(child[0x2D])) == free == call(m, child[0x4C]))
    check(m.rd(rip(caller[0x58]), 22) == b"\x13function panicked: \xc0\0")
    resume = call(m, caller[0xED])
    check(resume == call(m, caller[0x103]) == call(m, child[0x55]))
    extract = call(m, caller[0x1F])
    typeid = rip(next(i for i in code(m, fd, extract) if i.mnemonic == "pcmpeqb"))
    if reference is None:
        check(
            (extract, resume, free, typeid) == (0x8BD7F0, 0x94B340, 0x528070, 0x19C370)
        )
    else:
        check(extract == m.one("godot_core::private::extract_panic_message"))

    def pad(entry, site):
        [dest] = [
            dest
            for lo, hi, dest, action in pads(m, fd, entry)
            if lo <= entry + site < hi and action == 0 and dest
        ]
        return dest

    first, regular, nested = pad(parent, 0x1F), pad(parent, 0x30), pad(drop, 0x16)
    check((first - parent, regular - parent, nested - drop) == (0xF2, 0xB8, 0x39))
    log = []
    event = None

    def unwind(u, landing):
        u.reg_write(SP, u.reg_read(SP) + 8)
        u.reg_write(AX, FLAG)
        u.reg_write(IP, landing)

    def enter(u, *_):
        check((u.reg_read(SI), u.reg_read(DX)) == (payload, vt))
        log.append("extract")
        if event == "extract":
            unwind(u, first)

    def enter_child(u, *_):
        check((u.reg_read(DI), u.reg_read(SI)) == (payload, vt))
        log.append("child")

    def type_of(u, *_):
        check(u.reg_read(SI) == payload)
        m.wr(u.reg_read(DI), m.rd(typeid, 16))
        u.reg_write(AX, u.reg_read(DI))

    def destroy(u, *_):
        check(u.reg_read(DI) == payload)
        log.append("destroy")
        if event in ("regular", "nested"):
            unwind(u, regular if event == "regular" else nested)

    def stop(u, *_):
        check(u.reg_read(DI) == FLAG)
        log.append("resume")
        u.reg_write(IP, m.RET_SENTINEL)

    discard = m.hooks[free]

    def dealloc(u):
        if u.reg_read(DI) == payload:
            check((u.reg_read(SI), u.reg_read(DX)) == (16, 8))
            log.append("free")
        return discard(u)

    m.hooks[free] = dealloc
    stub, ty = obj(m, b"\xc3"), obj(m, b"\xc3")
    for target, fn in (
        (stub, destroy),
        (ty, type_of),
        (extract, enter),
        (drop, enter_child),
        (resume, stop),
    ):
        tap(m, target, fn)
    ctx = obj(m, q(1 << 63, obj(m, b"probe"), 5, obj(m, b"Frame"), 5))
    tests = {
        None: "extract destroy free",
        "extract": "extract child destroy free resume",
        "regular": "extract destroy free resume",
        "nested": "child destroy free resume",
    }
    for event, expected in tests.items():
        log.clear()
        vt = obj(m, q(stub, 16, 8, ty))
        payload = m.new(16, 8)
        m.wr(payload, q(obj(m, b"floating"), 8))
        out = (
            m.invoke(drop, payload, vt)
            if event == "nested"
            else m.invoke(parent, ctx, payload, vt)
        )
        check(log == expected.split() and payload not in m.blocks, (event, log))
        if event is None:
            check(m.blocks[out] == (192, 8) and m.rd(out + 184, 1) == b"\x01")
            fields = [
                m.rd(m.rq(out + i + 8), m.rq(out + i + 16)) for i in (0, 24, 48, 72)
            ]
            check(
                fields
                == [
                    b"probe",
                    b"Frame",
                    b"probe::Frame()",
                    b"function panicked: floating",
                ]
            )
    print(
        f"Linux {parent:#x} -> {drop:#x}, 270/90 B, formatter + 3 synthetic LSDA paths"
    )
    if negative:
        reject(lambda: check(pad(parent, 0x1F) == regular), "drop after extract")
        reject(lambda: check(pad(parent, 0x30) == first), "extract after drop")
        before = m.rd(parent + 0xA8, 1)
        check(before == b"\x01")
        m.wr(parent + 0xA8, b"\0")
        try:
            reject(
                lambda: check(norm(m, parent, 270) == parts[0]),
                "changed caused_by_panic",
            )
        finally:
            m.wr(parent + 0xA8, before)
    return parts


def family(reference, negative):
    """A match needs the 90 B body, both deallocator slots, the resume target and LSDA."""
    m = Machine(REF_DIR / "game/libgraphwarrust.so", reference=True)
    fd = fdes(m.binary_file)
    small = sorted(p for p, (_, end, _) in fd.items() if end - p == 90)
    group = [p for p in small if norm(m, p, 90) == reference]
    check(
        len(small) == 109
        and len(group) == 70
        and len({m.rd(p, 90) for p in group}) == 70
    )
    check(
        sha256(q(*group)).hexdigest()
        == "7314e4da89a0170d3b79bd470032ef96bbecbdab6dfc7ae8bee7ab068f6a6c9c"
    )
    selected = low.cohort(
        Path(low.__file__).resolve().parents[1]
        / "fixtures"
        / "v3_task_f2_hrest_rest.tsv"
    )
    primaries = set(ghidra_starts())
    overlap = set(group).intersection(selected)
    verify_subjects(__file__, overlap)
    check(
        len(primaries) == 13263
        and len(set(group) & primaries) == 37
        and len(overlap) == 25
    )
    check(
        not overlap.intersection(primaries)
        and all(fd[p][1] == int(selected[p]["fde_end"], 0) for p in overlap)
    )

    def targets(entry):
        ins = {i.address - entry: i for i in code(m, fd, entry)}
        check(rip(ins[0x2D]) == rip(ins[0x4C]) == 0x9BA5A0)
        check(m.rq(0x9BA5A0) == 0x528070 and call(m, ins[0x55]) == 0x94B340)
        check(
            pads(m, fd, entry)
            == [(entry + 19, entry + 24, entry + 57, 0), (entry + 24, entry + 90, 0, 0)]
        )

    def destructor(u, *_):
        check(u.reg_read(DI) == ptr)
        log.append("drop")
        if fail:
            check(m.rq(u.reg_read(SP)) == pc + 24)
            u.reg_write(SP, u.reg_read(SP) + 8)
            u.reg_write(AX, FLAG)
            u.reg_write(IP, pc + 57)

    def resume(u, *_):
        check(u.reg_read(DI) == FLAG)
        log.append("resume")
        u.reg_write(IP, m.RET_SENTINEL)

    def discard(u):
        check((u.reg_read(DI), u.reg_read(SI), u.reg_read(DX)) == (ptr, size, align))
        log.append("free")
        return free(u)

    free = m.hooks[0x528070]
    m.hooks[0x528070] = discard
    stub = obj(m, b"\xc3")
    tap(m, stub, destructor)
    tap(m, 0x94B340, resume)
    log = []
    cases = 0
    for pc in group:
        targets(pc)
        for (fn, fail), (size, align) in product(
            ((0, False), (stub, False), (stub, True)), ((0, 8), (12, 4), (32, 16))
        ):
            log.clear()
            ptr = m.new(size, align) if size else m.alloc(8)
            m.invoke(pc, ptr, obj(m, q(fn, size, align)))
            expected = ["drop"] * bool(fn) + ["free"] * bool(size) + ["resume"] * fail
            check(log == expected and ptr not in m.blocks, (hex(pc), expected, log))
            cases += 1
    if negative:
        # Changing only the slot leaves normalized code identical.
        saved = m.rd(0x9BA5A0, 8)
        m.wr(0x9BA5A0, q(0x3C2530))
        try:
            check(norm(m, CHILD, 90) == reference)
            reject(lambda: targets(CHILD), "deallocator slot replaced")
        finally:
            m.wr(0x9BA5A0, saved)
    print(
        "Linux 70 shared shapes (37 primary starts, 25 low, 8 other),",
        cases,
        "guest cases",
    )
    print("Low:", ",".join(hex(p) for p in sorted(overlap)))


def mac(arch, raw, negative):
    image = Mach(arch, raw, extra_crates=(b"_R",))
    m = MachMachine(image, lse=True)
    dec = ARM if m.arm else X86
    a, b = [image.one(f"core::ptr::drop_glue::<{s}>") for s in (PAYLOAD, FUTURE)]
    p = image.one(CALLER)
    check(
        (p, a, b)
        == ((0x442780, 0xE3A6C, 0x43EEDC) if m.arm else (0x50D810, 0x41870, 0x509090))
    )
    free = image.one("__rustc::__rust_dealloc")
    direct = [
        i.operands[0].imm
        for i in dec.disasm(image.span(p), p)
        if i.mnemonic in ("call", "bl") and i.op_str.startswith(("0x", "#0x"))
    ]
    check(
        len(direct) == 10
        and direct[0] == image.one("godot_core::private::extract_panic_message")
    )
    check(
        direct.count(free) == 3
        and direct[6] == direct[8]
        and direct[7] == b
        and a not in direct
    )

    def shape(addr, buf):
        check(len(buf) == (120 if m.arm else 112))
        parts = []
        targets = []
        for ins in dec.disasm(buf, addr):
            if ins.mnemonic in ("b", "bl", "call", "jmp") and ins.op_str.startswith(
                ("0x", "#0x")
            ):
                dest = ins.operands[0].imm
                targets.append(dest)
                parts.append((ins.mnemonic, dest))
            else:
                parts.append(bytes(ins.bytes))
        check(ins.address + ins.size == addr + len(buf))
        check(targets == [free, free, direct[6]])
        return parts

    same = shape(a, image.span(a))
    check(same == shape(b, image.span(b)))
    log = []
    stub = obj(m, b"\xc0\x03\x5f\xd6" if m.arm else b"\xc3")

    def destroy(u, *_):
        check(u.reg_read(m.args[0]) == ptr)
        log.append("destroy")

    def dealloc(u, *_):
        check(tuple(u.reg_read(r) for r in m.args[:3]) == (ptr, size, align))
        log.append("free")
        if m.arm:
            u.reg_write(m.pc, u.reg_read(UC_ARM64_REG_LR))
        else:
            sp = u.reg_read(m.sp)
            u.reg_write(m.sp, sp + 8)
            u.reg_write(m.pc, m.rq(sp))

    tap(m, stub, destroy)
    tap(m, free, dealloc)
    for pc, fn, (size, align) in product(
        (a, b), (0, stub), ((0, 8), (12, 4), (32, 16))
    ):
        log.clear()
        ptr = m.alloc(max(size, 8))
        vt = obj(m, q(fn, size, align))
        m.invoke(pc, ptr, vt)
        check(log == ["destroy"] * bool(fn) + ["free"] * bool(size), log)
    if negative:
        reject(lambda: check(direct[7] == a), "Mac name-only assignment")
        missing = bytearray(image.span(b))
        missing[0] ^= 1
        reject(lambda: check(shape(b, bytes(missing)) == same), "changed body")
    print(f"Mac {arch} {p:#x} -> {b:#x}, not {a:#x}. 12 named cleanup cases")


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player96", action="append", type=Path, required=True)
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    check(
        all(t == 62 for t in player_elf_machines(args.player96).values()),
        "Linux x64 only",
    )
    ref = linux(REF_DIR / "game/libgraphwarrust.so", negative=args.negative)
    family(ref[1], args.negative)
    for player in args.player96:
        linux(player, ref, args.negative)
    images = slices()
    check(set(images) == {"arm64", "x86_64"})
    for arch, raw in images.items():
        mac(arch, raw, args.negative)
    if args.negative:
        print("Negative controls rejected")


if __name__ == "__main__":
    main()
