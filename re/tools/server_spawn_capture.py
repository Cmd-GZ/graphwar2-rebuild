#!/usr/bin/env python3
"""Measure the thread closure passed to spawn, not just its channel fields.

Requires a Linux x86_64 developer or player library built with debuginfo.
"""
import argparse
from functools import cache
from pathlib import Path
import re
import subprocess

SERVER = "<gw2_rebuild::graphwar_game_server::GraphwarGameServer>"
CHANNELS = "gw2_rebuild::graphwar_game_server::ServerThreadChannels"
FIELDS = dict(port_tx=0, inbound=16, outbound=32, room_info=48,
              room_state=56, requested_port=64, check_single_connection=68)


@cache
def dwarf(lib, *args):
    return subprocess.check_output(["llvm-dwarfdump", *args, str(lib)], text=True)


def blocks(data, name):
    return [text for text in data.split("\n\n") if f"DW_TAG_{name}" in text.split("\n", 1)[0]]


def number(text, attr):
    value, = re.findall(r"DW_AT_" + attr + r"\s+\((0x[0-9a-f]+)\)", text)
    return int(value, 16)


def title(text):
    key, = re.findall(r'DW_AT_name\s+\("([^"]+)"\)', text)
    return key


def structures(text):
    for body in re.split(r'(?m)(?=^0x[0-9a-f]+: DW_TAG_structure_type)', text):
        if "DW_TAG_structure_type" not in body:
            continue
        fields = {}
        for row in blocks(body, "member"):
            name = title(row)
            assert name not in fields
            ref, label = re.search(r'DW_AT_type\s+\((0x[0-9a-f]+) "([^"]+)"\)', row).groups()
            fields[name] = (number(row, "data_member_location"), ref, label)
        yield number(body, "byte_size"), fields


def original():
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    from capstone.x86 import X86_OP_MEM, X86_REG_RDX, X86_REG_RSP
    from linux_oracle import LinuxOracle

    image = LinuxOracle()
    code = Cs(CS_ARCH_X86, CS_MODE_64)
    code.detail = True
    call, = code.disasm(image.rd(0x44fe9e, 5), 0x44fe9e)
    assert call.mnemonic == "call" and call.operands[0].imm == 0x43a460
    # Seventh spawn argument at rsp+8 before the 0x158-byte prologue.
    pc = 0x43a6e7
    load, *copy = code.disasm(image.rd(pc, 0x43a71e - pc), pc)
    dest, src = load.operands
    assert dest.reg == X86_REG_RDX and src.mem.base == X86_REG_RSP and src.mem.disp == 0x160
    regs, transfers = {}, []
    for ins in copy:
        assert ins.mnemonic in ("mov", "movups")
        dest, src = ins.operands
        if src.type == X86_OP_MEM:
            assert src.mem.base == X86_REG_RDX and not src.mem.index and dest.reg not in regs
            regs[dest.reg] = (src.mem.disp, src.size)
        else:
            assert dest.type == X86_OP_MEM and dest.mem.base == X86_REG_RSP and not dest.mem.index
            position, size = regs.pop(src.reg)
            assert dest.size == size and dest.mem.disp == 0x48 + position
            transfers.append((position, size))
    assert not regs and sorted(transfers) == [(0, 16), (16, 16), (32, 16), (48, 16), (64, 8)]
    print("Linux 2.0.60 spawn input", sorted(transfers))


def closure(lib, old, player):
    symbols = subprocess.check_output(["nm", "-S", "-C", lib], text=True)
    seen = []
    for line in symbols.splitlines():
        entry = line.split(None, 3)
        if len(entry) == 4 and entry[2] in ("t", "T"):
            n = entry[3]
            if n.startswith(SERVER + "::start_on::<") and n.endswith(">::{closure#0}"):
                seen.append((entry[0], n))
    assert seen, lib
    roles = set()
    for addr, n in seen:
        block, = blocks(dwarf(lib, "--lookup=0x" + addr), "subprogram")
        key = title(block).replace("{closure#0}", "{closure_env#0}", 1)
        text = dwarf(lib, "--name=" + key, "--show-children")
        rows = list(structures(text))
        assert rows
        if "::start_with_config::" in key:
            role = "configured"
        else:
            assert "::graphwar_game_server::" in key and "::start::" in key, n
            role = "normal"
        assert role not in roles
        roles.add(role)
        expected = 176 if old or role == "configured" else 72
        for size, fields in rows:
            assert size == expected, size
            offset, die, kind = fields["channels"]
            assert offset == 0 and kind == CHANNELS
            assert fields.keys() == {"channels", "run"}
        data = dwarf(lib, "--debug-info=" + fields["run"][1], "--show-children")
        (extra, captured), = structures(data)
        assert extra == expected-72
        if extra:
            assert captured.keys() == {"config"} and captured["config"][2].endswith("::ServerThreadConfig")
        else:
            assert not captured
        data = dwarf(lib, "--debug-info=" + die, "--show-children")
        (size, fields), = structures(data)
        assert size == 72 and {name: f[0] for name, f in fields.items()} == FIELDS
        print(role, expected, "B, channels", size, "B, extra", extra, "B")
    assert roles == ({"normal"} if old or player else {"normal", "configured"}), roles


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lib", default="client/libgw2_rebuild.so", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--baseline", action="store_true", help="developer build at 78bde203")
    mode.add_argument("--check", action="store_true")
    parser.add_argument("--player", action="store_true", help="expect only the normal closure")
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable assertions")
    original()
    closure(args.lib.resolve(), args.baseline, args.player)


if __name__ == "__main__":
    main()
