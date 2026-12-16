#!/usr/bin/env python3
"""Construct a room list with the game's own IVBoxContainer::init.

The Godot base is opaque. Supply an existing thread-local RandomState and,
on Mach-O, replace allocation and memcpy at their direct call sites.
"""
import struct
from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_X8

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from plane_state_oracle import GodotCalls
from room_lookup_oracle import V4, V6


def mac_init(g, seed, base, out):
    name, = [n for n in g.image.names
             if n.startswith('<graphwarrust::graphwar_lan_vbox::GraphwarLanVBox as ')
             and n.endswith('::IVBoxContainer>::init')]
    entry = g.image.one(name)
    dis = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if g.arm else Cs(CS_ARCH_X86, CS_MODE_64)
    calls = [i for i in dis.disasm(g.image.span(entry), entry) if i.mnemonic in ('call', 'bl', 'blr')]
    visited = []

    def stub(uc, pc, n, data):
        visited.append(pc)
        a, b, c = [uc.reg_read(r) for r in g.args[:3]]
        if pc == calls[1].address:
            assert (a, b) == (512, 128)
            uc.reg_write(g.result, (g.alloc(a+127) + 127) & -128)
        elif pc == calls[2].address:
            assert c == 512
            g.wr(a, g.rd(b, c))
            uc.reg_write(g.result, a)
        elif pc == calls[3].address:
            uc.reg_write(g.result, seed)
        uc.reg_write(g.pc, pc+n)

    for site in calls[:4]:
        g.uc.hook_add(UC_HOOK_CODE, stub, begin=site.address, end=site.address)
    if g.arm:
        g.uc.reg_write(UC_ARM64_REG_X8, out)
        g.invoke(entry, base)
    else:
        g.invoke(entry, out, base)
    assert visited == [i.address for i in calls[:4]]
    return entry


def construct(g):
    base, seed = g.alloc(24), g.alloc(24)
    g.wr(base, struct.pack('<3Q', 11, 12, 13))
    g.wr(seed, struct.pack('<3Q', 123, 456, 1))
    out = g.alloc(144)+16
    g.wr(out-16, b'\xcc'*144)
    if isinstance(g, MachMachine):
        entry = mac_init(g, seed, base, out)
    elif isinstance(g, AndroidOracle):
        entry = 0x450a90
        GodotCalls(g).hook(None, 0x4d4c10, lambda: seed)
        g.call(entry, [base], sret=out)
    else:
        entry = 0x4f8e80
        assert g.rq(0x9bb740) == entry
        g.hook(0x94ecd0, lambda _: seed)
        g.invoke_sparse(entry, out, base)
    assert g.rd(out-16, 16) == g.rd(out+112, 16) == b'\xcc'*16
    tx, channel, rx, shared = struct.unpack('<4Q', g.rd(out, 32))
    assert channel == shared and (tx, rx) == (1, 1)
    assert g.rd(out+32, 24) == g.rd(base, 24)
    assert g.rd(out+64, 24) == bytes(24)
    assert g.rd(out+88, 16) == struct.pack('<2Q', 123, 456)
    assert g.rq(seed) == 124 and g.rd(out+104, 1) == b'\0'
    assert g.rq(channel+0x180) == g.rq(channel+0x188) == 1
    return out, dict(entry=hex(entry), channel_tag=tx, same_channel=channel == shared,
                     base=list(struct.unpack('<3Q', g.rd(out+32, 24))),
                     table=list(struct.unpack('<5Q', g.rd(out+64, 40))),
                     show_global=bool(g.rd(out+104, 1)[0]))


def run():
    for platform, g in [('linux', LinuxOracle()), ('android', AndroidOracle()),
                        *((a, MachMachine(m)) for a, m in images().items())]:
        out, row = construct(g)
        if platform == 'linux':
            data, result = g.alloc(32), g.alloc(64)
            for address in (V4, V6):
                g.wr(data, address)
                g.invoke(0x3f4970, result, out, data)
            for address in (V4, V6):
                g.invoke(0x3fba00, result, out+16)
                assert g.rd(result, 32) == address
            # Empty with a live sender, then disconnected after dropping it.
            for state in ('empty', 'disconnected'):
                if state == 'disconnected':
                    g.invoke(0x403400, out)
                g.wr(result, b'\xcc'*32)
                g.invoke(0x3fba00, result, out+16)
                assert g.rd(result+3, 29) == b'\xcc'*29
                row[state] = g.rd(result, 3).hex()
            assert row['empty'] == '020000' and row['disconnected'] == '020001'
        yield dict(platform=platform, **row)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(ROOT / 'fixtures/room_init.jsonl', list(run()), write)
