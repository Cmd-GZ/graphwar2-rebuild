"""Check gdext thread-local owners, registration and explicit guest destruction.

validate(starts) executes the Linux original and returns only the two reviewed
Ghidra starts. The CLI also runs both original Mac slices. An unstripped Linux
1.96 v0 player enables the independent named comparison; no OS thread exits.
"""

import argparse
import struct
import subprocess
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_LR
from addr_probe import ghidra_starts
from linux_oracle import REF_DIR, _require as check
from player_machine import Machine, DI, SI, DX, SP, rustc_196
from macos_symbols import Mach, slices
from macos_machine import MachMachine
from v3_task_f2_hrest_rest import SimpleElf64
from v3_gap_b6_backend_drop import parse_elf_eh_frame

MAP, TASK = 0x8A8450, 0x8A8560
BLOCK, MID = 0x8A84A0, 0x8A84E5
OWN = {MAP: 0x8A8180, TASK: 0x8A7FA0}
CXX, BRIDGE, REG = 0x4DC6D0, 0x8DBC80, 0x908BA0
NATIVE = "std::sys::thread_local::native::lazy::"
RELOAD = "godot_ffi::linux_reload_workaround::"
DTORS = "std::sys::thread_local::destructors::"
T = {
    MAP: "std::collections::hash::map::HashMap<alloc::string::String, godot_core::obj::gd::Gd<godot_core::gen::classes::node::re_export::Node>>",
    TASK: "core::option::Option<godot_core::task::async_runtime::AsyncRuntime>",
}
INIT = {
    MAP: "godot_core::tools::autoload::AUTOLOAD_CACHE",
    TASK: "godot_core::task::async_runtime::ASYNC_RUNTIME",
}
NAMES = {
    CXX: "__cxa_thread_atexit_impl",
    BRIDGE: RELOAD + "thread_atexit",
    REG: DTORS + "linux_like::register",
}
for p, t in T.items():
    NAMES[p] = NATIVE + "destroy::<core::cell::RefCell<" + t + ">>"
    NAMES[OWN[p]] = (
        "<"
        + NATIVE
        + "Storage<core::cell::RefCell<"
        + t
        + ">, ()>>::get_or_init_slow::<"
        + INIT[p]
        + "::__rust_std_internal_init_fn>"
    )
LEN = {
    MAP: 258,
    TASK: 121,
    OWN[MAP]: 504,
    OWN[TASK]: 346,
    CXX: 15,
    BRIDGE: 99,
    REG: 217,
}
MASK = Cs(CS_ARCH_X86, CS_MODE_64)
MASK.detail = True


def q(*v):
    return struct.pack("<" + "Q" * len(v), *v)


def norm(m, p, n):
    raw = bytearray(m.rd(p, n))
    masked = []
    edges = {}
    end = p
    for i in MASK.disasm(bytes(raw), p):
        check(i.address == end)
        end += i.size
        for op in i.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                offset, size, dest, kind = i.disp_offset, 4, end + op.mem.disp, "mem"
            elif op.type == X86_OP_IMM and (i.mnemonic.startswith("j") or i.mnemonic.endswith("call")):
                offset, size, dest, kind = i.imm_offset, i.imm_size, op.imm, "br"
            else:
                continue
            if p <= dest < p + n:
                continue
            start = i.address - p + offset
            check(
                offset > 0
                and size in (1, 2, 4)
                and offset + size <= i.size
                and end + int.from_bytes(raw[start : start + size], "little", signed=True) == dest,
                (hex(i.address), i.mnemonic),
            )
            raw[start : start + size] = bytes(size)
            masked.append((start, size, kind, edges.setdefault((kind, dest), len(edges))))
    check(end == p + n, hex(p))
    return bytes(raw), masked


def compare(ref, probe, player=True):
    for p in NAMES:
        raw, masks = ref[p]
        other, marks = probe[p]
        diff = [(i, x, y) for i, (x, y) in enumerate(zip(raw, other)) if x != y]
        check(
            masks == marks
            and len(raw) == len(other)
            and diff == ([(77, 0x58, 0x80), (87, 0x58, 0x80)] if p == REG and player else []),
            ("body", hex(p), diff[:20], masks == marks),
        )


def check_sites(read):
    """Separate the loop header from the mid-instruction split in the same FDE."""
    code = {i.address: i for i in MASK.disasm(read(MAP, LEN[MAP]), MAP)}
    check(
        MID not in code and code[MID - 1].size == 4 and code[MID - 1].mnemonic == "lea",
        "unexpected second split",
    )
    check(
        [(i.mnemonic, i.op_str) for pc, i in code.items() if BLOCK <= pc < BLOCK + 12]
        == [
            ("lea", "eax, [rbp - 1]"),
            ("and", "eax, ebp"),
            ("mov", "ebp, eax"),
            ("dec", "r15"),
            ("je", "0x8a8507"),
        ],
        "map iteration",
    )
    back = [
        (pc, i.mnemonic)
        for pc, i in code.items()
        if i.mnemonic.startswith("j") and i.operands[0].type == X86_OP_IMM and i.operands[0].imm == BLOCK
    ]
    check(back == [(0x8A84F0, "je"), (0x8A8505, "jmp")], "map back edges")
    for entry, pc, op, slot in (
        (REG, 0x908BD8, "jmp", 0x9BA558),
        (CXX, 0x4DC6D1, "call", 0x9BC1D8),
    ):
        ins = {i.address: i for i in MASK.disasm(read(entry, LEN[entry]), entry)}[pc]
        arg = ins.operands[0]
        check(
            ins.mnemonic == op
            and arg.type == X86_OP_MEM
            and arg.mem.base == X86_REG_RIP
            and pc + ins.size + arg.mem.disp == slot,
            "thread exit edge",
        )


def at(m, p, fn):
    return m.uc.hook_add(UC_HOOK_CODE, fn, begin=p, end=p)


def cache(m, arm):
    group = 8 if arm else 16
    size = 32 * 41 + group
    base = m.alloc(size)
    ctrl = base + 32 * 40
    tags = bytearray(b"\xff" * 32)
    events = []
    for i, n in ((0, 0), (5, 7), (19, 3)):
        addr = m.alloc(n) if n else 1
        if n:
            events.append((addr, n, 1))
        tags[i] = 2
        m.wr(ctrl - 40 * (i + 1), q(n, addr, n, 0x1234, 0x5678))
    m.wr(ctrl, bytes(tags + tags[:group]))
    return q(0, ctrl, 31, 25, 3, 123, 456), events + [(base, size, group)]


def tasks(m, arm):
    slots = m.alloc(5 * 32)
    vt = m.alloc(24)
    data = m.alloc(24)
    m.wr(vt, q(0, 24, 8))
    for i, tag in enumerate((0, 1, 3, 2)):
        m.wr(slots + 32 * i, q(tag, data, vt, i))
    return q(0, 5, slots, 4, 4), [(data, 24, 8), (slots, 160, 8)]


def drops(m, pc, free, init=None):
    arm = getattr(m, "arm", False)
    log = []

    def take(u, *_):
        check(m.rd(flag, 1) == b"\x02", "free before terminal state")
        log.append(tuple(u.reg_read(r) for r in regs))
        if isinstance(m, Machine):
            return
        if arm:
            u.reg_write(m.pc, u.reg_read(UC_ARM64_REG_LR))
        else:
            sp = u.reg_read(m.sp)
            u.reg_write(m.sp, sp + 8)
            u.reg_write(m.pc, m.rq(sp))

    if isinstance(m, Machine):
        regs = (DI, SI, DX)
        m.hooks[free] = take
        niche = 1 << 63
    else:
        regs = m.args[:3]
        at(m, free, take)
        niche = (1 << 64) - 1
    for p, build in ((MAP, cache), (TASK, tasks)):
        payload, expect = build(m, arm)
        empty = q(0, 0, 0, 0, 0, 0, 0) if p == MAP else q(0, niche, 0, 0, 0)
        for state, value in ((1, payload), (0, payload), (2, payload), (1, empty)):
            log.clear()
            cell = m.alloc(64)
            flag = cell + len(value)
            if init and state == 1:
                init(p, cell, value)
            else:
                m.wr(cell, value + bytes([state]))
            m.invoke(pc[p], cell)
            check(
                m.rd(flag, 1) == b"\x02" and log == (expect if state == 1 and value == payload else []),
                (hex(p), state, log, expect),
            )
            log.clear()
            m.invoke(pc[p], cell)
            check(not log and m.rd(flag, 1) == b"\x02", "repeat drop")
            if init:
                check(m.invoke(pc[OWN[p]], cell, 0) == 0, "reinit")
    print("Drop controls: live + new + dead + empty/None, repeat each, state 2 before free")


def linux(path, ref=None):
    original = ref is None
    m = Machine(path, reference=original)
    check(rustc_196(path), "1.96.0 required")
    pc = {p: p if original else m.one(name) for p, name in NAMES.items()}
    elf = SimpleElf64(path)
    sec = elf.secs[".eh_frame"]
    fde = parse_elf_eh_frame(elf.data, sec["offset"], sec["size"], sec["addr"])
    for p, v in pc.items():
        check(fde[v][1] == v + LEN[p], ("extent", hex(v)))
    bodies = {p: norm(m, v, LEN[p]) for p, v in pc.items()}
    if original:
        check([pc for pc in fde if MAP <= pc < MAP + LEN[MAP]] == [MAP], "split FDE")
        check_sites(m.rd)
    else:
        compare(ref, bodies)
    cols = [s.split() for s in subprocess.check_output(["readelf", "-rW", path], text=True).splitlines()]
    [(slot, cxx)] = [
        (int(x[0], 16), int(x[3], 16))
        for x in cols
        if len(x) > 4 and x[2] == "R_X86_64_GLOB_DAT" and x[4] == "__cxa_thread_atexit_impl"
    ]
    check(cxx == pc[CXX])
    system, hot, dso, offset, guard = (
        (0x9C2E50, 0x9C2E60, 0x9C2EB0, 0x58, 0x908C80)
        if original
        else (
            m.one(RELOAD + "SYSTEM_THREAD_ATEXIT"),
            m.one(RELOAD + "HOT_RELOADING_ENABLED"),
            m.pick("___dso_handle"),
            m.one(DTORS + "list::DTORS"),
            m.one("std::sys::thread_local::guard::key::enable"),
        )
    )
    check(
        m.rd(elf.secs[".tdata"]["addr"] + offset, 32) == q(0, 0, 8, 0),
        "DTORS initial value",
    )
    out = []
    stub = m.rq(slot)
    m.hooks[stub] = lambda u: out.append(tuple(u.reg_read(r) for r in (DI, SI, DX)))
    m.wr(slot, q(cxx))
    m.wr(system, q(stub, 0))
    m.wr(hot, q(0))
    seen = []
    for v in (pc[REG], cxx, pc[BRIDGE]):
        at(
            m,
            v,
            lambda u, p, *_: seen.append(
                (
                    p,
                    u.reg_read(DI),
                    u.reg_read(SI),
                    u.reg_read(DX),
                    m.rq(u.reg_read(SP)),
                )
            ),
        )

    def initialize(p, cell, value):
        out.clear()
        seen.clear()
        option = m.alloc(64)
        m.wr(option, q(1) + value)
        for _ in range(2):
            check(m.invoke(pc[OWN[p]], cell, option) == cell, "init")
        check(
            m.rq(option) == 0 and m.rd(cell, len(value) + 1) == value + b"\x01",
            "init payload",
        )
        check(
            len(seen) == 3
            and seen[0][:3] == (pc[REG], cell, pc[p])
            and seen[0][-1] == pc[OWN[p]] + (0x1AF if p == MAP else 0xFF),
            ("site", seen),
        )
        check(
            [k[:4] for k in seen[1:]] == [(v, pc[p], cell, dso) for v in (cxx, pc[BRIDGE])],
            ("wrap", seen),
        )
        check(out == [(pc[p], cell, dso)], out)

    branches = []
    if original:
        check(
            slot == 0x9BA558
            and m.rq(0x9BC1C0) == REG
            and m.rq(0x9BC1D8) == BRIDGE
            and m.rq(0x9BA5A0) == 0x528070
            and m.rq(0x9BAC98) == 0x3C2530
        )
        for v in (0x8A84F0, 0x8A8505, BLOCK, 0x8A84C0):
            at(m, v, lambda u, p, *_: branches.append(p))
    drops(m, pc, m.one("__rustc::__rust_dealloc"), initialize)
    if original:
        check(
            branches
            == [
                0x8A84F0,
                BLOCK,
                0x8A84F0,
                0x8A8505,
                BLOCK,
                0x8A84C0,
                0x8A84F0,
                0x8A8505,
                BLOCK,
            ],
            branches,
        )
    for hot_flag, target in ((1, stub), (0, 0)):
        seen.clear()
        out.clear()
        m.wr(hot, q(hot_flag << 32))
        m.wr(system, q(target, 0))
        m.invoke(pc[REG], m.alloc(64), pc[TASK])
        check(
            [k[0] for k in seen] == [pc[REG], cxx, pc[BRIDGE]] and not out,
            "hot or missing",
        )
    m.wr(slot, q(0))
    lst = m.tls + offset
    vec = m.alloc(64)
    m.wr(lst, q(0, 4, vec, 0))
    guards = []
    m.hooks[guard] = lambda u: guards.append(m.rq(lst))
    at(m, guard, m._dispatch)
    for i, p in enumerate((MAP, TASK)):
        cell = m.alloc(64)
        m.invoke(pc[REG], cell, pc[p])
        check(
            m.rd(vec + i * 16, 16) == q(cell, pc[p]) and m.rd(lst, 32) == q(0, 4, vec, i + 1),
            "fallback",
        )
    check(guards == [(1 << 64) - 1] * 2)
    print(
        "Linux: owner -> register -> local export -> thread_atexit, hot/missing, simulated null slot list at TLS+"
        + hex(offset)
    )
    return bodies


def reference(starts):
    starts = set(starts)
    check(
        len(starts) == 13263 and starts.intersection(NAMES) == {REG, CXX, BRIDGE, *OWN.values()},
        "Linux denominator",
    )
    check(
        {p for p in starts if MAP <= p < TASK + LEN[TASK]} == {BLOCK, MID},
        "cache splits",
    )
    ref = linux(REF_DIR / "game/libgraphwarrust.so")
    rows = {
        BLOCK: (
            "na:other",
            "dup:ghidra-split",
            f"block({MAP:#x}..{MAP + LEN[MAP]:#x}, 0x8a84f0→{BLOCK:#x})",
            "观测 0x8a84f0 和 0x8a8505 分别回到该块一次和两次。清除最低的置位，递减剩余项数。推断父入口析构 godot_core 自动加载缓存。",
        ),
        BRIDGE: (
            "na:gdext-glue",
            "godot-ffi",
            NAMES[BRIDGE],
            "观测 0x4dc6d1 经槽 0x9bc1d8 传入析构函数、对象与 DSO。模拟热重载开或系统函数为空时不转发。Linux 名称按具名复原库推断。",
        ),
    }
    return ref, rows


def validate(starts):
    """Run the original, excluding the two parent destructors outside the denominator."""
    return reference(starts)[1]


def mac():
    images = slices()
    check(set(images) == {"arm64", "x86_64"})
    for arch, raw in images.items():
        arm = arch == "arm64"
        image = Mach(arch, raw, extra_crates=(b"_R",))
        pc = {p: image.one(NAMES[p]) for p in T}
        check(pc == ({MAP: 0x44B20C, TASK: 0x44B0BC} if arm else {MAP: 0x503570, TASK: 0x503420}))
        print("Mac", arch)
        drops(MachMachine(image, lse=True), pc, 0x174074 if arm else 0x1963D0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player96", type=Path, action="append", default=[])
    opt = parser.parse_args()
    check(__debug__, "run without -O")
    ref, rows = reference(ghidra_starts())
    for pc, row in rows.items():
        print(hex(pc), *row[:3])
    mac()
    compare(ref, ref, False)
    # Flip actual state writes, DTORS displacement, and the reload branch.
    for p, i in ((MAP, 0x12), (TASK, 0xB), (REG, 77), (BRIDGE, 0x11)):
        raw, mask = ref[p]
        edit = bytearray(raw)
        edit[i] ^= 1
        try:
            compare(ref, {**ref, p: (bytes(edit), mask)}, False)
        except AssertionError:
            continue
        raise ValueError("mutation accepted")
    print("Four normalized-body mutations rejected")
    if not opt.player96:
        print("SKIP optional 1.96 comparison: no --player96")
    for path in opt.player96:
        linux(path, ref)
        print("Normalized Linux 1.96: 6 exact, register 2 TLS offset bytes differ")


if __name__ == "__main__":
    main()
