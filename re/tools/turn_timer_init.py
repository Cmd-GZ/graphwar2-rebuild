#!/usr/bin/env python3
"""Check the inactive timer storage in 2.0.60 turn-manager construction.

Execute the cyclic helper on all targets and GraphwarTurnData::new on Windows.
Heap and stack are synthetic.
Do not interpret the inactive payload as a valid source-level value.
"""

from argparse import ArgumentParser
from struct import pack, unpack
import capstone as cs
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn import arm64_const as a
from unicorn import x86_const as x

from linux_oracle import LinuxOracle, _require as check
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from windows_machine import WindowsMachine


# new, Rc::new_cyclic_in, entry SP to frame base distance, scratch,
# discriminant in the temporary ArcInner, discriminant in the final Arc.
SITES = {
    "linux": (0x463790, 0x5242F0, 0xD8, 0x94, 0x50, 56),
    "android": (0x49ADF8, 0x418F08, 0xF0, 0x1C, 0x78, 56),
    "windows": (0x18004B380, 0x180140380, 0xF8, 0xB4, 0x70, 56),
    "x86_64": (0x194170, 0x73CA0, 0xE8, 0x94, 0x40, 64),
    "arm64": (0x97D04, 0x2855C, 0xF0, 0x1C, 0x80, 64),
}
# PCs touching each word, in order: scratch read, flag write, payload
# write, payload+flag read into copy, payload+flag write to ArcInner.
STEPS = {
    "linux": (0x5243B8, 0x5243B0, 0x5243C0, 0x52443F, 0x524444),
    "android": (0x418F98, 0x418FA8, 0x418FB4, 0x419000, 0x419008),
    "windows": (0x18014043F, 0x180140437, 0x180140447, 0x1801404D3, 0x1801404D8),
    "x86_64": (0x73D93, 0x73D89, 0x73D97, 0x73DF5, 0x73DF5),
    "arm64": (0x285E0, 0x28608, 0x285E8, 0x2862C, 0x28630),
}


def specimens():
    yield "linux", LinuxOracle()
    yield "android", AndroidOracle()
    yield "windows", WindowsMachine()
    for arch, m in images().items():
        ctor, cyclic, *_ = SITES[arch]
        check(ctor == m.one("<graphwarrust::graphwar_turn_manager::GraphwarTurnManager>::new"))
        check(
            any(
                "GraphwarTurnManager" in k and "new_cyclic_in" in k and cyclic in s
                for k, s in m.names.items()
            )
        )
        yield arch, MachMachine(m, lse=True)


def instructions(m, arm, start):
    d = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM) if arm else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    d.detail = True
    for ins in d.disasm(m.rd(start, 1100), start):
        yield ins
        if ins.mnemonic == "ret":
            return


def check_one(label, m, marker, shift=0):
    ctor, cyclic, frame_size, source, tag, offset = SITES[label]
    arm = label in ("android", "arm64")
    pc = a.UC_ARM64_REG_PC if arm else x.UC_X86_REG_RIP
    sp = a.UC_ARM64_REG_SP if arm else x.UC_X86_REG_RSP
    result = a.UC_ARM64_REG_X0 if arm else x.UC_X86_REG_RAX
    if arm:
        arg, second = a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1
    elif label == "windows":
        arg, second = x.UC_X86_REG_RCX, x.UC_X86_REG_RDX
    else:
        arg, second = x.UC_X86_REG_RDI, x.UC_X86_REG_RSI

    first = next(i for i in instructions(m, arm, ctor) if i.mnemonic in ("bl", "call"))
    check(first.operands[0].type == cs.CS_OP_IMM and first.operands[0].imm == cyclic)
    ins = list(instructions(m, arm, cyclic))
    check(ins[-1].mnemonic == "ret")
    calls = [i for i in ins if i.mnemonic in ("bl", "call")]
    targets = []
    for i in calls:
        op = i.operands[0]
        if op.type == cs.CS_OP_IMM:
            targets.append(op.imm)
        else:
            check(not arm and op.type == cs.CS_OP_MEM and op.mem.base == cs.x86.X86_REG_RIP)
            targets.append(m.rq(i.address + i.size + op.mem.disp))
    check(len(calls) == 5 and targets[:2] == targets[-2:] and len(set(targets)) == 3)

    stack, keys, rc, arc = (m.alloc(n) for n in (2048, 16, 56, 128))
    entry = stack + 1024 + (0 if arm else 8)
    frame = entry - frame_size
    check(frame % 16 == 0)
    u = m.uc
    m.wr(stack, bytes([0xA5]) * 2048)
    m.wr(frame + source + shift, pack("<I", marker))
    m.wr(keys, pack("<2Q", 12345, 67890))
    m.wr(arc, bytes([0x5C]) * 128)
    u.reg_write(sp, entry)
    u.reg_write(arg, 0x9000)
    u.reg_write(second, 0xA000)
    accesses = []

    def memory(uc, op, addr, size, *_):
        for field in (frame + source, frame + tag, frame + tag + 4, arc + offset, arc + offset + 4):
            if max(addr, field) < min(addr + size, field + 4):
                check(addr <= field and addr + size >= field + 4)
                accesses.append((field, op == UC_MEM_READ, uc.reg_read(pc)))

    hook = u.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, memory)
    start = cyclic
    try:
        for i, ret, alloc_size in zip(
            calls, (0, rc, keys, 0, arc), (0, 56, 0, 0, offset + 64), strict=True
        ):
            u.emu_start(start, i.address, count=128)
            check(u.reg_read(pc) == i.address and u.reg_read(sp) == frame)
            if alloc_size:
                check((u.reg_read(arg), u.reg_read(second)) == (alloc_size, 8))
            elif ret == keys:
                check(u.reg_read(arg) == 0)
            u.reg_write(result, ret)
            start = i.address + i.size
        u.emu_start(start, ins[-1].address, count=128)
        check(u.reg_read(pc) == ins[-1].address and u.reg_read(sp) == entry)
    finally:
        u.hook_del(hook)
    check(u.reg_read(result) == rc and m.rq(rc + 48) == arc)
    check((m.rq(rc + 32), m.rq(rc + 40)) == (0x9000, 0xA000))
    check(unpack("<QQ", m.rd(arc, 16)) == (1, 1))
    load, zero, store, copy_in, copy_out = STEPS[label]
    expect = {
        frame + source: [(True, load)],
        frame + tag: [(False, zero), (True, copy_in)],
        frame + tag + 4: [(False, store), (True, copy_in)],
        arc + offset: [(False, copy_out)],
        arc + offset + 4: [(False, copy_out)],
    }
    for field, wanted in expect.items():
        got = [(op, at) for f, op, at in accesses if f == field]
        check(got == wanted, (label, hex(field), got, wanted))
    observed = unpack("<II", m.rd(arc + offset, 8))
    check(observed == (0, marker if not shift else 0xA5A5A5A5), observed)
    return observed


def check_windows_direct(m):
    """The retained, non-inlined Windows GraphwarTurnData::new writes directly into sret."""
    entry = m.method(("graphwar_turn_manager", "GraphwarTurnData"), "new", 0x4A6F0)
    check(
        m.method(("graphwar_turn_manager", "GraphwarTurnManager"), "new", 0x4B380)
        == SITES["windows"][0]
    )
    ins = list(instructions(m, False, entry))
    (tls,) = [i for i in ins if i.mnemonic == "call"]
    check(tls.address == 0x18004A701 and tls.operands[0].imm == 0x1800E2700)
    keys = m.alloc(16)
    m.hook(tls.operands[0].imm, lambda *args: keys)
    for n in (0, 0x12345678, 0x98ABCDEF, 0xFFFFFFFF):
        area = m.alloc(128)
        data = area + 16
        m.wr(area, bytes([0xA5]) * 128)
        m.wr(data + 36, pack("<I", n))
        m.wr(keys, pack("<QQ", 12345, 67890))
        trace = []

        def observe(uc, op, addr, size, *_):
            trace.append((op == UC_MEM_READ, addr - data, size, uc.reg_read(x.UC_X86_REG_RIP)))

        hook = m.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, observe, begin=area, end=area + 127
        )
        try:
            check(m.invoke(entry, data)[0] == data)
        finally:
            m.uc.hook_del(hook)
        check(all(not read for read, *_ in trace))
        writes = sorted(byte for _, pos, size, _ in trace for byte in range(pos, pos + size))
        check(writes == [*range(36), *range(40, 89)], trace)
        check(trace[-1] == (False, 32, 4, 0x18004A745))
        check(unpack("<4QII", m.rd(data, 40)) == (0, 4, 0, 0, 0, n))
        check(unpack("<QQB", m.rd(data + 72, 17)) == (12345, 67890, 0))
        check(m.rq(keys) == 12346)
    print("windows GraphwarTurnData::new: writes [0,36) and [40,89), preserves 4 payloads")


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.parse_args()
    if not __debug__:
        p.error("run without -O")
    names = []
    for label, machine in specimens():
        names.append(label)
        if label == "windows":
            check_windows_direct(machine)
        results = [check_one(label, machine, n) for n in (0, 0x12345678, 0x98ABCDEF, 0xFFFFFFFF)]
        for delta in (-4, 4):
            check_one(label, machine, 0x12345678, delta)
        print(label, [tuple(map(hex, x)) for x in results], "adjacent controls 2")
    check(len(names) == len(SITES) and set(names) == set(SITES))


if __name__ == "__main__":
    main()
