#!/usr/bin/env python3
"""C-37 root/backend/panel handoff on twelve pinned originals.

Run the two real root loan sequences around the actual backend. Keep the
client, replay and LAN absent. Return immediately at Global and play entry.
The account of room updates on Linux is in backend_poll_loan.py.
"""

from argparse import ArgumentParser
from dataclasses import dataclass
from itertools import product
from struct import pack

import capstone as cs
from unicorn import (
    UC_ARCH_X86,
    UC_ARCH_ARM64,
    UC_MODE_64,
    UC_MODE_ARM,
    Uc,
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_MEM_READ,
    arm64_const as a,
    x86_const as x,
)

from backend_network_history import POISON, STACK, U64, edges, frames
from itch_reference import require
from level_loan_history import PROC
from linux_oracle import REF_DIR
from macos_history import load
from module_container_oracle import ANDROID
from turn_type_history import OLD, named
from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256


PANEL = "graphwarrust::graphwar_play_screen_control::GraphwarPlayScreenControl"
ROOT, OWNER, SCREEN = 0x73300000, 0x73302000, 0x73303000
ALTERNATE = OWNER + 0x800
BASE = STACK + 0x3000


def sites():
    # Root starts at the observed Linux field load. Named images start at
    # INode::process and locate both callees by their qualified paths.
    out = {"Linux": (0x3A6A30, 0x3DCBB0)}
    for label, path, pin in (
        ("Android", REF_DIR / "steam/android-2.0.60/libgraphwarrust.so", ANDROID),
        ("Win-old", DEFAULT_DLL.with_name("graphwarrust-early2026.dll"), OLD),
        ("Win-60", DEFAULT_DLL, ORIGINAL_SHA256),
    ):
        table = named(path, pin)
        (entry,) = [p for p, n in table if n == PROC]
        (play,) = [p for p, n in table if n == PANEL + "::process"]
        out[label] = entry, play
    for version, imgs in load()[0].items():
        for arch, m in imgs.items():
            out[version + "." + arch] = m.one(PROC), m.one("<" + PANEL + ">::process")
    return out


@dataclass(frozen=True)
class Slice:
    start: int
    code: bytes
    back: int
    reload_pc: int
    root_reg: int
    panel_return: int | None
    prefix_end: int | None


def destination(f, op):
    arg = op.operands[0]
    if arg.type == cs.CS_OP_IMM:
        return arg.imm
    if (
        not f.arm
        and arg.type == cs.CS_OP_MEM
        and arg.mem.base == cs.x86_const.X86_REG_RIP
    ):
        return f.got.get(op.address + op.size + arg.mem.disp)


def section(f, entry, play):
    """From the first load of the backend owner to the no-panel join.

    The old inline candidates have no independent panel call. With a panel,
    stop just after the second loan, before executing any panel logic.
    """
    md = cs.Cs(cs.CS_ARCH_ARM64, 0) if f.arm else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md.detail = True
    if f.version:
        code = b"".join(f.read(entry + n * 0x1200) for n in range(3))
    else:
        code = f.read(entry)
        if f.win:
            code += f.read(entry + 0x1200)
    ops = []
    for op in md.disasm(code, entry):
        ops.append(op)
        if op.mnemonic in ("bl", "call") and destination(f, op) == f.methods["B"]:
            break
    else:
        raise ValueError((f.name, "backend call"))
    i = len(ops) - 1
    require(i >= (6 if f.arm else 5), (f.name, "short root"))
    next_pc = op.address + op.size
    ops += list(md.disasm(code[next_pc - entry :], next_pc, count=42))
    first = ops[i - (6 if f.arm else 5)]
    start = first.address
    load = "ldr" if f.arm else "mov"
    require(
        first.mnemonic == load and first.operands[-1].type == cs.CS_OP_MEM,
        (f.name, "root load"),
    )
    base = first.reg_name(first.operands[-1].mem.base)
    if f.arm:
        require(base == "x19", (f.name, "root base"))
        reg = a.UC_ARM64_REG_X19
    else:
        require(base in {"rcx", "rbp", "rbx", "rsi"}, (f.name, "root base"))
        reg = getattr(x, "UC_X86_REG_" + base.upper())
    field = first.operands[-1].mem.disp
    [join] = [
        p.operands[-1].imm for p in ops[i + 1 : i + 7] if p.mnemonic in ("je", "cbz")
    ]
    [again] = [
        j
        for j in range(i + 5, i + 13)
        if ops[j].mnemonic == load
        and ops[j].operands[-1].type == cs.CS_OP_MEM
        and ops[j].operands[-1].mem.disp == field
    ]
    panel_return = prefix_end = None
    if play is not None:
        [panel_return] = [
            p.address + p.size
            for p in ops[again:]
            if p.address < join
            and p.mnemonic in ("call", "bl")
            and destination(f, p) == play
        ]
        require(panel_return < join, (f.name, "panel return"))
    else:
        last = "str" if f.arm else "mov"
        [prefix_end] = [
            p.address + p.size
            for p in ops[again + 1 : again + 10]
            if p.mnemonic == last
            and any(
                arg.type == cs.CS_OP_MEM and arg.mem.disp == 16 for arg in p.operands
            )
            and (f.arm or p.operands[0].type == cs.CS_OP_MEM)
        ]
        require(prefix_end < join, (f.name, "panel prefix"))
    require(
        start < next_pc < ops[again].address < join <= entry + len(code),
        (f.name, "root span"),
    )
    return Slice(
        start,
        code[start - entry : join - entry],
        next_pc,
        ops[again].address,
        reg,
        panel_return,
        prefix_end,
    )


def observe(f, window, play, global_return, panel, change, rotate):
    start, code = window.start, window.code
    back, end_panel = window.back, window.panel_return
    u = Uc(UC_ARCH_ARM64, UC_MODE_ARM) if f.arm else Uc(UC_ARCH_X86, UC_MODE_64)
    pages = set()

    def write(addr, data):
        for page in range(addr & ~4095, addr + len(data), 4096):
            if page not in pages:
                u.mem_map(page, 4096)
                pages.add(page)
        u.mem_write(addr, data)

    def put(addr, n):
        write(addr, pack("<Q", n))

    def get(addr):
        return int.from_bytes(u.mem_read(addr, 8), "little")

    b, g = f.methods["B"], f.methods["G"]
    write(start, code + bytes(4))
    write(b, f.read(b))
    write(STACK, bytes(0x4000))
    write(ROOT, bytes(0x4000))
    stubs = (g,) if play is None else (g, play)
    for target in stubs:
        write(target, b"\xc0\x03\x5f\xd6" if f.arm else b"\xc3")
    for addr, value in f.got.items():
        put(addr, value)
    old = f.early
    middle = f.version in (53, 54) if f.version else f.ordinary
    field = ROOT + (0x15E8 if old else 0x1638 if middle else 0x1668)
    put(field, OWNER)
    put(field + (0x70 if old else 0x60), SCREEN if panel else 0)
    for rc in (OWNER, SCREEN, ALTERNATE):
        put(rc, 1)
        put(rc + 8, 1)
    backend = OWNER + 24
    selected = ALTERNATE if rotate else OWNER
    put(ALTERNATE + 24, 2)
    put(backend, 2)
    put(backend + f.addresses()["L"], f.absent_lan)
    put(backend + f.addresses()["G"], 1)
    if f.arm:
        sp, pc = a.UC_ARM64_REG_SP, a.UC_ARM64_REG_PC
        args = outs = a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1
    else:
        sp, pc = x.UC_X86_REG_RSP, x.UC_X86_REG_RIP
        args = (
            (x.UC_X86_REG_RCX, x.UC_X86_REG_RDX)
            if f.win
            else (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI)
        )
        outs = x.UC_X86_REG_RAX, x.UC_X86_REG_RDX
        if f.win:
            u.reg_write(x.UC_X86_REG_RBP, (1 << 63) - old)
        if f.mac:
            u.reg_write(x.UC_X86_REG_R13, U64 >> 1)
            u.reg_write(x.UC_X86_REG_RBP, BASE + 0x400)
            put(BASE + 0x400 - 0x40, ROOT)
            put(BASE + 0x400 - 0x38, ROOT)
            if old:
                put(BASE + 0x400 - 0x30, ROOT)
        if f.name == "Linux" or f.slots is not None:
            if f.version == 45:
                put(BASE + 8, ROOT)
            elif f.version in (53, 54):
                u.reg_write(x.UC_X86_REG_RBP, 1 << 63)
            elif f.name == "Linux" or f.version >= 56:
                put(BASE + 0xA8, ROOT)
    u.reg_write(sp, BASE)
    u.reg_write(window.root_reg, ROOT)
    order = []

    def memory(u, op, addr, size, value, _):
        require(size == 8, "access width")
        if op == UC_MEM_READ:
            require(
                addr == field and get(addr) == (selected if order else OWNER),
                "root read",
            )
            order.append(("read", u.reg_read(pc)))
        else:
            owner = {OWNER + 16: "B", SCREEN + 16: "P", ALTERNATE + 16: "A"}.get(addr)
            require(owner is not None, "changed owner or counter")
            order.append((owner, value & U64))

    def returned(u, addr, size, _):
        # The substitution is private to this straight-line observation.
        require(get(field) == OWNER and get(OWNER + 16) == U64, "owner before release")
        if rotate:
            put(field, selected)

    def at(u, addr, size, _):
        here = u.reg_read(sp)
        ret = u.reg_read(a.UC_ARM64_REG_LR) if f.arm else get(here)
        first, second = map(u.reg_read, args)
        if addr == b:
            require(first == backend and ret == back, "backend argument or return")
            order.append(("pump", get(OWNER + 16)))
        elif addr == g:
            require(
                first == backend + f.addresses()["G"] and ret == global_return,
                "Global call",
            )
            order.append(("global", get(OWNER + 16)))
            if change:
                for i, r in enumerate(outs):
                    u.reg_write(r, POISON ^ i)
        elif addr == play:
            require(
                (first, second, ret) == (SCREEN + 24, selected + 24, end_panel),
                "panel arguments",
            )
            order.append(("panel", get(selected + 16), get(SCREEN + 16)))
            require(
                get((OWNER if rotate else ALTERNATE) + 16) == 0,
                "other backend borrowed",
            )

    u.hook_add(UC_HOOK_MEM_READ, memory, begin=field, end=field + 7)
    for rc in (OWNER, SCREEN, ALTERNATE):
        u.hook_add(UC_HOOK_MEM_WRITE, memory, begin=rc, end=rc + 23)
    u.hook_add(UC_HOOK_MEM_WRITE, memory, begin=field, end=field + 7)
    u.hook_add(UC_HOOK_CODE, returned, begin=back, end=back)
    for target in (b, *stubs):
        u.hook_add(UC_HOOK_CODE, at, begin=target, end=target)
    partial = panel and window.prefix_end is not None
    stop = window.prefix_end if partial else start + len(code)
    u.emu_start(start, stop, count=256)
    require(u.reg_read(pc) == stop and u.reg_read(sp) == BASE, (f.name, "root return"))
    require(get(field) == selected, "field at panel join")
    for rc in (OWNER, SCREEN, ALTERNATE):
        wanted = {selected: 1, SCREEN: U64}.get(rc, 0) if partial else 0
        require((get(rc), get(rc + 8), get(rc + 16)) == (1, 1, wanted), "loan at stop")
    return order


def verify(order, start, reload_pc, panel, rotate, *, partial=False):
    expect = [("read", start), ("B", U64), ("pump", U64), ("global", U64), ("B", 0)]
    if panel:
        owner = "A" if rotate else "B"
        expect += [("P", U64), ("read", reload_pc), (owner, 1)]
        if not partial:
            expect += [("panel", 1, U64), (owner, 0), ("P", 0)]
    require(order == expect, ("root loan", order))


def check_root(f, entry, play, negative):
    window = section(f, entry, play)
    start, back, reload_pc = window.start, window.back, window.reload_pc
    partial = window.prefix_end is not None
    edge = edges(f)["G"]
    after = edge.address + edge.size if f.ordinary else back
    bad = 0
    for rotate, panel, change in product((False, True), repeat=3):
        order = observe(f, window, play, after, panel, change, rotate)
        verify(order, start, reload_pc, panel, rotate, partial=partial)
        if not change:
            baseline = order
        require(baseline == order, "changed by return")
        if negative and panel and change:
            damaged = [(order[:i] + order[i + 1 :], rotate) for i in range(len(order))]
            damaged.append((order, not rotate))
            for pc in (back, reload_pc + 1, window.panel_return or window.prefix_end):
                damaged.append((order[:6] + [("read", pc)] + order[7:], rotate))
            for i, (record, receiver) in enumerate(damaged):
                try:
                    verify(record, start, reload_pc, panel, receiver, partial=partial)
                except ValueError:
                    bad += 1
                else:
                    raise AssertionError((f.name, "altered order accepted", i))
    return window, edge, bad


def main():
    ap = ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    pending = sites()
    bad = 0
    for f in frames():
        entry, play = pending.pop(f.name)
        window, e, count = check_root(f, entry, play, args.negative)
        bad += count
        print(
            f"{f.name} {e.mnemonic} load {window.start:#x} return {window.back:#x} reload {window.reload_pc:#x}"
            f" panel return {window.panel_return:#x}"
        )
    require(not pending and bad == (360 if args.negative else 0), "root coverage")
    print("12 originals, 96 root slices, rejected", bad)


if __name__ == "__main__":
    main()
