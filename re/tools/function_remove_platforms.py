#!/usr/bin/env python3
"""Check remove_function in the five 2.0.60 images. Fake only RTTI and queue_free."""

import argparse
import hashlib
import struct

from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86
from crossarch_emu import A64
from linux_oracle import LinuxOracle
from macos_symbols import Mach, slices
from macos_machine import MachMachine
from naming_android import Elf64
from windows_machine import WindowsMachine

# Method, hash_one, check_rtti, queue_free, remove_entry. Windows uses preferred VA.
PINS = {
    "Linux": (0x498B70, 0x47DEC0, 0x407840, 0x8AEA80, 0x486740),
    "Android": (0x390A2C, 0x3EC7F0, 0x382D10, 0x7C9338, 0x3C62A0),
    "Windows": (0x18015B6F0, 0x1800664F0, 0x180148BA0, 0x18079C6C0, 0x180088C80),
    "x86_64": (0x169030, 0x137410, 0x69C00, 0x4F9930, 0xA5930),
    "arm64": (0x15EB38, 0x114300, 0x5AA68, 0x4656B0, 0x797E8),
}
LABELS = ("remove_function", "hash_one", "check_rtti", "queue_free", "remove_entry")


def machines():
    m = LinuxOracle()
    assert m.rq(0x9BAD70) == PINS["Linux"][3]
    yield "Linux", m
    m = A64()
    assert (
        hashlib.sha256(m.data).hexdigest()
        == "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
    )
    symbols = Elf64(m.so).symtab()
    for addr, name in zip(PINS["Android"], LABELS):
        assert any(s["value"] == addr and name in s["name"] for s in symbols)
    yield "Android", m
    m = WindowsMachine()
    for addr, name in zip(PINS["Windows"], LABELS):
        assert any(name in s for s in m.text[addr])
    yield "Windows", m
    for arch, data in slices().items():
        im = Mach(arch, data, extra_crates=(b"godot_core",))
        for addr, name in zip(PINS[arch], LABELS):
            assert any(name in s and addr in a for s, a in im.names.items())
        assert (
            im.one("<graphwarrust::function_drawer::FunctionDrawer>::remove_function")
            == PINS[arch][0]
        )
        assert (
            im.one(
                "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&u32>"
            )
            == PINS[arch][1]
        )
        assert any(
            "RawTable<(u32, graphwarrust::function_drawer::FunctionData)>>::remove_entry"
            in s
            and PINS[arch][4] in a
            for s, a in im.names.items()
        )
        yield arch, MachMachine(im)


def verify(name, m):
    entry, hash_one, rtti, queue, remove = PINS[name]
    is_arm = name in ("Android", "arm64")
    args = (
        [arm.UC_ARM64_REG_X0 + i for i in range(3)]
        if is_arm
        else WindowsMachine.ARGS
        if name == "Windows"
        else [x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX]
    )

    def invoke(pc, *values):
        if name == "Android":
            return m.call(pc, values, max_steps=5000)
        rv = m.invoke(pc, *values)
        return rv[0] if name == "Windows" else rv

    # Synthetic one-entry SwissTable. Compute the tag using the image's own hasher.
    drawer, key, ctrl = m.alloc(72), m.alloc(8), m.alloc(48 * 16 + 32) + 48 * 16
    m.wr(drawer, struct.pack("<8Qi", ctrl, 15, 13, 1, 1234, 5678, 19, 20, 7))
    ident = 0x800000D2
    m.wq(key, ident)
    h = invoke(hash_one, drawer + 32, key)
    slot, tag = h & 15, h >> 57
    bucket = ctrl - (slot + 1) * 48
    m.wr(bucket, struct.pack("<I4xQQ16xQ", ident, 101, 102, 7))
    m.wr(ctrl, b"\xff" * 32)
    for offset in (slot, slot + 16):
        m.wr(ctrl + offset, bytes([tag]))
    trace, outs = [], []

    def observe(uc, pc, *_):
        a, b, c = [uc.reg_read(r) for r in args[:3]]
        trace.append((LABELS[PINS[name].index(pc)], m.rq(drawer + 24)))
        if pc == hash_one:
            assert a == drawer + 32 and m.rd(b, 4) == struct.pack("<I", target)
            return
        if pc == remove:
            assert (a if is_arm else b) == drawer
            outs.append(uc.reg_read(arm.UC_ARM64_REG_X8) if is_arm else a)
            return
        assert pc in (rtti, queue) and a == bucket + 8 and m.rq(a) == 101
        assert m.rd(ctrl + slot, 1) == bytes([tag]) and m.rq(drawer + 24) == 1
        if pc == rtti:
            assert c == 10 and m.rd(b, c) == b"upcast_ref"
        if is_arm:
            uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            uc.reg_write(x86.UC_X86_REG_RIP, m.rq(sp))
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)

    for addr in PINS[name][1:]:
        m.uc.hook_add(UC_HOOK_CODE, observe, begin=addr, end=addr)
    m.uc.ctl_flush_tb()  # hash_one ran before the observer was attached.
    for case, target, before, after in [
        ("miss", 210, 1, 1),
        ("hit", ident, 1, 0),
        ("again", ident, 0, 0),
    ]:
        trace.clear()
        outs.clear()
        invoke(entry, drawer, target)
        expected = (["hash_one"] if before else []) + (
            ["check_rtti", "queue_free"] if before != after else []
        )
        assert trace == [
            (kind, before) for kind in expected + ["hash_one", "remove_entry"]
        ], trace
        assert m.rq(drawer + 24) == after
        (out,) = outs
        assert m.rq(out) == before - after
        assert m.rd(ctrl + slot, 1) == bytes([tag if after else 255])
        print(
            name, case, " ".join(f"{fn}({count})" for fn, count in trace), "=>", after
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O")
    checked = set()
    for label, machine in machines():
        verify(label, machine)
        checked.add(label)
    assert checked == PINS.keys(), checked
