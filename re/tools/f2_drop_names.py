#!/usr/bin/env python3
"""Identify three off-denominator library destructors and their named callers.

validate(starts) checks the Linux original against the signatures of six
previously matched Rust 1.96 v0 bodies. --check --player also replays the
named Linux comparison and both original macOS slices.
No system allocator, sockets or thread scheduler are invoked by guest code.
"""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64
from capstone.arm64 import ARM64_OP_IMM
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm64_const import UC_ARM64_REG_LR

from addr_probe import ghidra_starts
from linux_oracle import REF_DIR, _require as check
from low_fde_sites import DENOM
from macos_symbols import Mach, slices
from macos_machine import END, STACK, MachMachine
from player_machine import DI, SI, DX, Machine, rustc_196
from v3_gap_b6_backend_drop import parse_elf_eh_frame, parse_lsda
from v3_task_f1_hrest_2hop import LinuxBinary
from v3_task_f2_hrest_rest import SimpleElf64

REF = REF_DIR / "game/libgraphwarrust.so"
STATE, POOL, CMD, CHILD = 0x53B7F0, 0x550260, 0x838E80, 0x83E840
PARTS, NEW, BUILD, SUB, ABOUT = 0x52DA20, 0x54E050, 0x830430, 0x8340B0, 0x837DD0
C = "clap_builder::builder::command::Command"
H = "hyper_util::client::legacy::"
K = (
    H
    + "client::PoolClient<reqwest::async_impl::body::Body>, (http::uri::scheme::Scheme, http::uri::authority::Authority)"
)
PN = f"<{H}pool::Pool<{K}>>::new::<hyper_util::common::exec::Exec, hyper_util::common::timer::Timer>"
TYPES = {
    STATE: "hyper::proto::h1::conn::State",
    POOL: f"alloc::sync::ArcInner<std::sync::poison::mutex::Mutex<{H}pool::PoolInner<{K}>>>",
    CMD: C,
    CHILD: C,
}
METHODS = {
    NEW: PN,
    BUILD: f"<{C}>::_build_self",
    SUB: f"<{C}>::subcommands::<{C}, core::iter::adapters::map::Map<core::slice::iter::Iter<{C}>, <{C}>::_copy_subtree_for_help>>",
    ABOUT: f"<{C}>::about::<&str>",
}
ARGS = (STATE, POOL, CMD, CHILD, NEW, BUILD, SUB, ABOUT)
MAC = {
    "x86_64": (
        0x1E0A10,
        0x1B6750,
        0x4B3B30,
        0x493680,
        0x1B56B0,
        0x4B43A0,
        0x4B1800,
        0x5A3D00,
    ),
    "arm64": (
        0x1D1D80,
        0x197D18,
        0x408E48,
        0x3EEB48,
        0x196B70,
        0x409608,
        0x407228,
        0x4D73EC,
    ),
}
EXTENTS = dict(zip(ARGS, (566, 625, 1182, 1173, 880, 15475, 1225, 306), strict=True))
EDGES = {
    NEW: {POOL: 1},
    BUILD: {SUB: 1, CMD: 8, CHILD: 2},
    SUB: {CMD: 4},
    ABOUT: {CMD: 1},
    CMD: {CHILD: 2},
    CHILD: {CHILD: 2},
}
# SHA-256 over the six names and normalized bodies verified by --player.
# State and Pool destructors have changed between dependency versions.
NAMED = (NEW, BUILD, SUB, ABOUT, CMD, CHILD)
V0_PROOF = "0870dd1df82f56d0e9a0ec85089dc66de20c4684fb5b9d0e7b92cd9652ccef82"
X86, ARM = Cs(CS_ARCH_X86, CS_MODE_64), Cs(CS_ARCH_ARM64, CS_MODE_ARM)
X86.detail = ARM.detail = True


def project(starts, *, controls=False):
    ordered = sorted(starts)
    check(
        len(ordered) == 13263
        and hashlib.sha256(struct.pack("<13263Q", *ordered)).hexdigest() == DENOM
        and set(ordered).intersection(ARGS) == {*METHODS, CHILD},
        "main denominator",
    )
    m = image(REF, True)
    bodies = original(m)
    check(
        pool_slots(m, NEW)
        == [0x550540, 0x599500, 0x550570, 0x66A4B0, 0x66A490, 0x5988C0],
        "original executor and timer",
    )
    verify_proof({pc: v0_name(pc) for pc in NAMED}, bodies)
    run(m, STATE, POOL, CMD, CHILD)
    if controls:
        negative(m, ordered, bodies)
    details = {
        NEW: "0x54e344 在 232 B 分配错误的清理路径调用 0x550260。Mac 具名 common，复原依赖改用 legacy。",
        BUILD: "调用 0x8340b0 一次，0x838e80 八次，0x83e840 两次。两种 Mac 具名入口同样计数。",
        SUB: "0x834398 自调用，四处清理 Command。Mac 两架构具名 subcommands 和 _copy_subtree_for_help，修正原 _propagate 推断。",
        ABOUT: "0x837eef 调 0x838e80，Linux 1.96 v0 与 Mac 双架构均具名 about::<&str>。",
        CHILD: "递归步长 712 字节。实跑嵌套 Command 的子项和向量按序释放，修正旧排序推断。",
    }
    roles = {**METHODS, CHILD: f"core::ptr::drop_in_place::<{C}>"}
    rows = {
        pc: ("na:other", "third-party", name, "观测 " + details[pc])
        for pc, name in roles.items()
    }
    return rows, bodies


def validate(starts):
    """Require the pinned original, its calls, cleanup paths and synthetic drops."""
    return project(starts)[0]


def incoming():
    elf = LinuxBinary(REF)
    expected = {STATE: {PARTS}, POOL: {NEW}, CMD: {BUILD, SUB, ABOUT}}
    calls, loads = elf.scan_incoming(set(expected) | {0x3C2530})
    check(calls.pop(0x3C2530), "no GOT control")
    check(calls == expected, ("incoming", calls))
    check(
        not any(loads[p] or elf.target_to_relocs.get(p) for p in expected),
        "address taken",
    )
    print(len(elf.text_fdes), ".text FDEs checked for the three caller sets")


def image(path, original):
    check(rustc_196(path), "requires Rust 1.96.0")
    m = Machine(path, reference=original)
    elf = SimpleElf64(path)
    versions = (
        ("hyper-1.4.1", "hyper-util-0.1.6", "bytes-1.6.1")
        if original
        else ("hyper-1.13.1", "hyper-util-0.1.22", "bytes-1.12.2")
    )
    for dep in (*versions, "clap_builder-4.5.11"):
        check(f"/{dep}/src/".encode() in elf.data, dep)
    s = elf.secs[".eh_frame"]
    m.fde = parse_elf_eh_frame(elf.data, s["offset"], s["size"], s["addr"])
    return m


def body(m, pc):
    if isinstance(m, MachMachine):
        return list((ARM if m.arm else X86).disasm(m.image.span(pc), pc))
    start, end, _ = m.fde[pc]
    code = list(X86.disasm(m.rd(pc, end - pc), pc))
    check(
        start == pc and code[-1].address + code[-1].size == end,
        ("truncated FDE", hex(pc)),
    )
    return code


def shape(m, pc):
    # Only mask relative displacements outside this function. Keep internal
    # branches, register allocation, immediates and repeated target identities.
    code = body(m, pc)
    end = m.fde[pc][1]
    data = bytearray(m.rd(pc, end - pc))
    anchors = {}
    changes = []
    for i in code:
        if i.mnemonic.startswith("j") or i.mnemonic == "call":
            op = i.operands[0]
            if op.type == X86_OP_IMM:
                if pc <= op.imm < end:
                    continue
                target, off, size, kind = op.imm, i.imm_offset, i.imm_size, "direct"
            elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                target, off, size, kind = (
                    i.address + i.size + op.mem.disp,
                    i.disp_offset,
                    i.disp_size,
                    "slot",
                )
            else:
                continue
        elif i.disp_offset and any(
            o.type == X86_OP_MEM and o.mem.base == X86_REG_RIP for o in i.operands
        ):
            target, off, size, kind = (
                i.address + i.size + i.disp,
                i.disp_offset,
                i.disp_size,
                "data",
            )
        else:
            continue
        if pc <= target < end:
            continue
        pos = i.address - pc + off
        check(off > 0 and size == 4 and off + size <= i.size, "expected rel32")
        check(
            int.from_bytes(data[pos : pos + size], "little", signed=True)
            + i.address
            + i.size
            == target,
            "relocation field",
        )
        data[pos : pos + size] = bytes(size)
        changes.append((pos, kind, anchors.setdefault(target, len(anchors))))
    return bytes(data), changes


def direct(m, pc):
    out = {}
    for i in body(m, pc):
        if (
            i.mnemonic == "call"
            and i.operands[0].type == X86_OP_IMM
            or i.mnemonic == "bl"
            and i.operands[0].type == ARM64_OP_IMM
        ):
            out[i.address] = i.operands[0].imm
    return out


def edges(m, map_):
    mac = isinstance(m, MachMachine)
    for caller, expected in EDGES.items():
        counts = Counter(direct(m, map_[caller]).values())
        for target, num in expected.items():
            check(
                counts[map_[target]] == num,
                ("edge", hex(caller), hex(target), counts[map_[target]], num),
            )
    if not mac:
        check(
            direct(m, map_[SUB]).get(map_[SUB] + 0x2E8) == map_[SUB],
            "subcommands recursion",
        )
        start, end, landing, action = 0x2B5, 0x2C5, 0x2EC, 0
        pc = map_[NEW]
        lsda = m.fde[pc][2]
        ranges = parse_lsda(m.rd(lsda, 512), pc, lsda)
        check((pc + start, pc + end, pc + landing, action) in ranges, "pool cleanup")
        check(direct(m, pc).get(pc + 0x2F4) == map_[POOL], "pool cleanup target")
        ins = {i.address - pc: i for i in body(m, pc)}
        check(
            ins[start].op_str == "edi, 8" and ins[start + 5].op_str == "esi, 0xe8",
            "pool allocation",
        )
        check(ins[landing + 3].op_str == "rdi, [rsp + 0x30]", "pool receiver")


def original(m):
    for pc, size in EXTENTS.items():
        check(m.fde[pc][1] - pc == size, ("extent", hex(pc)))
    check(m.rq(0x9BAC98) == 0x3C2530, "GOT control")
    check(
        m.rq(0x9BA5A0) == 0x528070 and m.rq(0x9BC4C8) == 0x697380,
        "deallocation and completion",
    )
    check(
        [p for p, q in direct(m, PARTS).items() if q == STATE] == [0x52DA8A, 0x52DC23],
        "state owners",
    )
    lsda = m.fde[PARTS][2]
    check(
        (0x52DA75, 0x52DA82, 0x52DC18, 0) in parse_lsda(m.rd(lsda, 512), PARTS, lsda),
        "state cleanup",
    )
    ins = {i.address: (i.mnemonic, i.op_str) for i in body(m, STATE) + body(m, CMD)}
    check(
        ins[0x53B8B9] == ins[0x53B9D8] == ("call", "qword ptr [rax + 0x18]"),
        "byte buffer drop",
    )
    check(ins[0x53B915] == ("call", "qword ptr [rax + 0x10]"), "wake")
    check(
        ins[0x8391C0] == ("call", "rax")
        and ins[0x8391B4] == ("mov", "rax, qword ptr [r12]"),
        "erased value",
    )
    edges(m, {p: p for p in ARGS})
    for caller, site, target in (
        (BUILD, 0x8326E3, SUB),
        (ABOUT, 0x837EEF, CMD),
        (CMD, 0x8390D0, CHILD),
        (CMD, 0x8392BB, CHILD),
    ):
        check(direct(m, caller).get(site) == target, ("typed edge", hex(site)))
    return {p: shape(m, p) for p in NAMED}


def v0_name(pc):
    if pc in METHODS:
        return METHODS[pc].replace("hyper_util::common::", H)
    return f"core::ptr::drop_in_place::<{TYPES[pc]}>"


def pool_slots(m, constructor, *, extra_now=False):
    """Recover the two trait tables before masking PC-relative displacements."""
    code = {i.address - constructor: i for i in body(m, constructor)}
    mac = isinstance(m, MachMachine)
    if mac and m.arm:

        def address(off):
            page, add = code[off], code[off + 4]
            check((page.mnemonic, add.mnemonic) == ("adrp", "add"), "table address")
            check(
                page.operands[0].reg == add.operands[0].reg == add.operands[1].reg
                and add.operands[2].type == ARM64_OP_IMM
                and not add.operands[2].shift.value,
                "table registers",
            )
            return page.operands[1].imm + add.operands[2].imm

        exec_table, timer = address(0x58), address(0x94)
    else:

        def address(off):
            i = code[off]
            op = i.operands[1]
            check(
                i.mnemonic == "lea"
                and op.type == X86_OP_MEM
                and op.mem.base == X86_REG_RIP,
                "table address",
            )
            return i.address + i.size + i.disp

        exec_table, timer = map(address, (0x96, 0x11A) if mac else (0x74, 0xD6))

    check(timer - exec_table == 32, "table distance")
    for base in (exec_table, timer):
        check((m.rq(base + 8), m.rq(base + 16)) == (16, 8), "size and alignment")
    slots = [m.rq(exec_table), m.rq(exec_table + 24), m.rq(timer)]
    slots += [m.rq(timer + offset) for offset in range(24, 56 if extra_now else 48, 8)]
    return slots


def check_pool_names(m, slots, legacy):
    root = H if legacy else "hyper_util::common::"
    executor, timer = root + "exec::Exec", root + "timer::Timer"
    methods = ["sleep", "sleep_until", *(["now"] if legacy else []), "reset"]
    expect = [(executor, "drop_"), (executor, ">::execute"), (timer, "drop_")]
    expect += [(timer, ">::" + part) for part in methods]
    check(len(slots) == len(expect), "timer table length")
    for pc, (ty, method) in zip(slots, expect, strict=True):
        if isinstance(m, MachMachine):
            names = [s for s, addrs in m.image.names.items() if pc in addrs]
        else:
            names = [s for p, s in m.symbols if p == pc]
        check(
            any(
                ty in n and ("drop_" in n if method == "drop_" else n.endswith(method))
                for n in names
            ),
            ("table symbol", hex(pc), ty, method),
        )


def verify_proof(names, bodies):
    # Retain the label, every code byte except external displacements, and
    # the position, kind and target equivalence class of each masked field.
    rows = [(hex(pc), names[pc], bodies[pc][0].hex(), bodies[pc][1]) for pc in NAMED]
    proof = hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()
    check(proof == V0_PROOF, ("named body signature", proof))


def named(m):
    player = {pc: m.one(v0_name(pc)) for pc in METHODS}
    player[POOL] = m.one(v0_name(POOL))
    # Multiple Command instantiations have the same mangled name and shape.
    # Follow the exact call made by about, then that destructor's child loop.
    player[CMD] = direct(m, player[ABOUT])[player[ABOUT] + 0x11F]
    player[CHILD] = direct(m, player[CMD])[player[CMD] + 0x250]
    states = sorted(pc for pc, name in m.symbols if name == v0_name(STATE))
    check(states, "missing State")
    player[STATE] = states[0]
    return player


def mac(m):
    table = dict(zip(ARGS, MAC[m.image.arch], strict=True))
    for pc, a in table.items():
        wanted = (
            METHODS[pc] if pc in METHODS else f"core::ptr::drop_glue::<{TYPES[pc]}>"
        )
        check(a in m.image.names.get(wanted, set()), ("wrong symbol", hex(a), wanted))
    edges(m, table)
    names = {p: name for name, pcs in m.image.names.items() for p in pcs}
    shape = [names.get(p) for p in direct(m, table[STATE]).values()]
    for name in (
        "<tokio::sync::oneshot::State>::set_complete",
        "core::ptr::drop_glue::<http::header::map::HeaderMap>",
        "core::ptr::drop_glue::<hyper::proto::h1::conn::Reading>",
        "core::ptr::drop_glue::<hyper::proto::h1::conn::Writing>",
    ):
        check(name in shape, ("State component", name))
    return table


def q(*v):
    return struct.pack(f"<{len(v)}Q", *v)


def at(m, pc, cb):
    return m.uc.hook_add(UC_HOOK_CODE, cb, begin=pc, end=pc)


def run(m, state, pool, command, inner, *, modern=False):
    mac = isinstance(m, MachMachine)
    ptr = m.args[:3] if mac else (DI, SI, DX)
    free = (
        m.image.one("__rustc::__rust_dealloc")
        if mac
        else m.one("__rustc::__rust_dealloc")
    )
    releases = []

    def hook(u, *_):
        releases.append(tuple(u.reg_read(r) for r in ptr))
        if mac:
            if m.arm:
                u.reg_write(m.pc, u.reg_read(UC_ARM64_REG_LR))
            else:
                sp = u.reg_read(m.sp)
                u.reg_write(m.sp, sp + 8)
                u.reg_write(m.pc, m.rq(sp))

    if mac:
        at(m, free, hook)
    else:
        m.hooks[free] = hook

    def invoke(pc, obj):
        m.invoke(pc, obj)
        if mac:
            check(
                m.uc.reg_read(m.pc) == END and m.uc.reg_read(m.sp) == STACK,
                ("guest return", hex(pc)),
            )

    def mem(n):
        p = m.alloc(n)
        m.wr(p, bytes(n))
        return p

    # Observe erased calls at the ABI boundary; the stubs never invoke
    # imported code. Preserve their actual order relative to deallocation.
    def callback(label, argc):
        stub = mem(8)
        m.wr(stub, bytes.fromhex("c0035fd6" if mac and m.arm else "c3"))

        def record(u, *_):
            releases.append((label, *(u.reg_read(r) for r in ptr[:argc])))

        at(m, stub, record)
        return stub

    erase, buffer, waker = (
        callback("erase", 1),
        callback("buffer", 3),
        callback("wake", 1),
    )
    # The nested vector has spare capacity. A zero length must free only
    # the vector; an occupied first child has its own one-element vector.

    for drop in (command, inner):
        for n in (0, 1, 2):
            p = mem(712)
            own = mem(9)
            m.wr(p + 0x110, q(9, own, 1))
            children = mem(3 * 712)
            grandchild = mem(712)
            m.wr(p + 0xB0, q(3, children, n))
            m.wr(children + 0xB0, q(1, grandchild, 1))
            erased = mem(16)
            vt = mem(24)
            m.wr(vt, q(erase, 16, 8))
            m.wr(p + 0x20, q(4, erased, vt))
            expected = [(own, 9, 1)]
            for i, row in enumerate([children, grandchild, children + 712]):
                s = mem(11 + i)
                m.wr(row + 0x110, q(11 + i, s, 2))
                if n and (i < 2 or n == 2):
                    expected.append((s, 11 + i, 1))
                    if i == 1:
                        expected.append((grandchild, 712, 8))
            expected.append((children, 3 * 712, 8))
            expected.extend([("erase", erased), (erased, 16, 8)])
            releases.clear()
            invoke(drop, p)
            check(releases == expected, (releases, expected))
    # Empty pool tables and non-final strong counts avoid real resources.
    # The inline mutex shifts the contained object by 8 bytes on Linux.
    base = 0x20 if mac else 0x18
    for opt in (False, True):
        p = mem(0xF0)
        a = mem(16)
        b = mem(16)
        m.wr(p, q(1, 1))
        m.wr(p + base, q(a if opt else 0))
        m.wr(p + base + 0xA0, q(b))
        m.wr(a, q(4, 1))
        m.wr(b, q(3, 1))
        releases.clear()
        seq = []

        def counter(u, op, addr, size, v, ctxt):
            if addr in (a, b):
                seq.append((addr, size, v))

        h = m.uc.hook_add(UC_HOOK_MEM_WRITE, counter)
        invoke(pool, p)
        m.uc.hook_del(h)
        check(
            seq == [(b, 8, 2)] + ([(a, 8, 3)] if opt else []) and not releases,
            (seq, releases),
        )
    # The newer bytes representation passes the data pointer directly.
    # 2.0.60 instead passes the location of the data pointer.

    for count in (0, 1, 3):
        for flags in (0, 1, 4, 5):
            st = mem(0x160)
            fields = 0xE8 if not modern else 0xC8
            stride = 40 if not modern else 32
            off = 0x18 if not modern else 0x20
            m.wr(
                st + (0x98 if modern else 0x20),
                q(1 << 63 if modern else (2**64 - 1 if mac else 3)),
            )
            method = mem(14)
            entries = mem(stride * 4)
            m.wr(st + fields + 32, q(11 if modern else 10, method, 14))
            m.wr(st + fields, q(4, entries, count))
            expected = [(method, 14, 1)]
            vt = mem(0x28)
            m.wr(vt + off, q(buffer))
            for i in range(count):
                data = mem(8 + i)
                m.wr(entries + i * stride, q(vt, data, 8 + i, data, 0)[:stride])
                expected.append(
                    (
                        "buffer",
                        data if modern else entries + i * stride + 24,
                        data,
                        8 + i,
                    )
                )
            expected.append((entries, stride * 4, 8))
            arc = mem(0x50)
            wake = mem(1)
            m.wr(st + (0x20 if modern else 0x10), q(1, arc))
            m.wr(arc, q(3, 1, 0, 0, vt, wake, flags))
            m.wr(vt + 16, q(waker))
            releases.clear()
            invoke(state, st)
            if flags == 1:
                expected.append(("wake", wake))
            check(releases == expected, (releases, expected))
            check(
                m.rq(arc) == 2
                and m.rq(arc + 48) == (flags if flags & 4 else flags | 2),
                (m.rq(arc), m.rq(arc + 48)),
            )
    print(
        "6 nested Command, 2 Pool, 12 State cases",
        *[hex(pc) for pc in (command, inner, pool, state)],
    )


def check_shapes(m, entries, reference):
    bodies = {}
    for pc, expected in reference.items():
        bodies[pc] = shape(m, entries[pc])
        check(expected == bodies[pc], ("different .text", hex(pc)))
    return bodies


def check_v0(m, entries, bodies):
    names = {}
    for pc in NAMED:
        hits = {name for q, name in m.symbols if q == entries[pc]}
        check(hits == {v0_name(pc)}, ("v0 symbol", hex(pc), hits))
        names[pc] = hits.pop()
    verify_proof(names, bodies)


def reject(fn, label):
    try:
        fn()
    except AssertionError as e:
        check(label in str(e), ("wrong failure", label, str(e)))
        return
    raise AssertionError("accepted " + label)


def negative(m, starts, reference):
    # Each mutation affects the local emulator only, never the supplied files.
    reject(lambda: validate((set(starts) - {NEW}) | {POOL}), "main denominator")
    reject(lambda: edges(m, {p: (CHILD if p == CMD else p) for p in ARGS}), "edge")
    for pc, label in (
        (0x9BAC98, "GOT control"),
        (0x52DA8B, "state owners"),
        (0x53B8BB, "byte buffer drop"),
        (0x53B917, "wake"),
        (0x8391C1, "erased value"),
        (0x834399, "subcommands recursion"),
        (0x54E306, "pool allocation"),
        (0x54E347, "edge"),
        (CMD + 0x20, "different .text"),
    ):
        initial = m.rd(pc, 1)
        m.wr(pc, bytes([initial[0] ^ 1]))
        try:
            if label == "different .text":
                reject(lambda: check_shapes(m, {p: p for p in ARGS}, reference), label)
            else:
                reject(lambda: original(m), label)
        finally:
            m.wr(pc, initial)
    names = {pc: v0_name(pc) for pc in NAMED}
    names[SUB] = f"<{C}>::_propagate"
    reject(lambda: verify_proof(names, reference), "named body signature")
    print("12 negative controls rejected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--player", type=Path, required=True, action="append")
    args = parser.parse_args()
    check(__debug__, "run without -O for Mac guest checks")
    starts = ghidra_starts()
    records, reference = project(starts, controls=args.negative)
    incoming()
    for arch, data in slices().items():
        m = MachMachine(Mach(arch, data, extra_crates=(b"",)), lse=True)
        entries = mac(m)
        check_pool_names(m, pool_slots(m, entries[NEW]), False)
        print(arch, "matched named callers")
        run(m, *(entries[p] for p in TYPES))
    original_image = image(REF, True)
    old = pool_slots(original_image, NEW)
    for path in args.player:
        m = image(path, False)
        entries = named(m)
        current = pool_slots(m, entries[NEW], extra_now=True)
        check_pool_names(m, current, True)
        # hyper-util 0.1.22 has an additional now method before reset.
        for a, b in zip(old, current[:5] + current[6:], strict=True):
            check(
                shape(original_image, a) == shape(m, b), ("pool method", hex(a), hex(b))
            )
        if args.negative:
            reject(lambda: check_pool_names(m, current[:-1], False), "table symbol")
            reject(
                lambda: check_pool_names(m, current[:5] + current[6:], True),
                "timer table length",
            )
            reject(
                lambda: check_pool_names(m, current[:-1] + [current[-2]], True),
                "table symbol",
            )
            reject(
                lambda: check_pool_names(
                    m, current[:3] + current[3:5][::-1] + current[5:], True
                ),
                "table symbol",
            )
        print("Six normalized pool methods agree. The player table adds now before reset.")
        check_v0(m, entries, check_shapes(m, entries, reference))
        edges(m, entries)
        print("6 normalized bodies", *(f"{p:#x}->{entries[p]:#x}" for p in reference))
        run(m, *(entries[p] for p in TYPES), modern=True)
    print(len(records), "main entries,", len(set(TYPES) - {CHILD}), "separate FDEs")


if __name__ == "__main__":
    main()
