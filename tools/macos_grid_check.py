#!/usr/bin/env python3
"""Compare the *referenced* item tables and direct player-grid calls in Apple slices.

Use --history for all four verified distributions. This is a static check. The
reference order is the actual traversal in the Linux player_grid_oracle fixture.
"""
import argparse
import json
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from capstone.arm64_const import ARM64_OP_IMM
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

from itch_reference import ROOT, require
from macos_history import TARGET, load
from macos_symbols import images

PREFIX = '<graphwarrust::graphwar_player_screen_control::GraphwarPlayerScreenControl>::'


def references(code, arm):
    """Local PC-relative addresses, in instruction order. No raw data scan."""
    prev = None
    for ins in code:
        ops = ins.operands
        if arm:
            if (ins.mnemonic == 'add' and prev and prev.mnemonic == 'adrp'
                    and ops[1].reg == prev.operands[0].reg and ops[2].type == ARM64_OP_IMM
                    and not ops[2].shift.value):
                yield prev.operands[1].imm + ops[2].imm
            prev = ins
        elif ins.mnemonic == 'lea' and ops[1].type == X86_OP_MEM and ops[1].mem.base == X86_REG_RIP:
            yield ins.address + ins.size + ops[1].mem.disp


def matches(data, address, items):
    if not 0 <= address <= len(data) - 16 * len(items):
        return False
    for i, text in enumerate(items):
        start, n = struct.unpack_from('<2Q', data, address + i * 16)
        if n != len(text) or data[start:start + n] != text:
            return False
    return True


def check(mach, items):
    arm = mach.arch == 'arm64'
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    addresses = [mach.one(PREFIX + name) for name in
                 ('load_items', 'insert_button_in_vbox', 'update_buttons_background',
                  'update_buttons_background_in_vbox')]
    entry, insert, update, paint = addresses

    def calls(code):
        opcode, kind = ('bl', ARM64_OP_IMM) if arm else ('call', X86_OP_IMM)
        return [ins.operands[0].imm for ins in code if ins.mnemonic == opcode
                and ins.operands[0].type == kind and ins.operands[0].imm in addresses]

    code = list(md.disasm(mach.span(entry), entry))
    require(calls(code) == [insert, insert, insert, update], 'load_items call sites differ')
    require(calls(md.disasm(mach.span(update), update)) == [paint, paint], 'refresh call sites differ')
    found = [(group, p) for p in references(code, arm) for group, names in enumerate(items)
             if matches(mach.data, p, names)]
    require([i for i, _ in found] == [0, 1, 2], f'expected three ordered tables, got {found}')
    return ' '.join(f'{p:#x}' for _, p in found)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', action='store_true')
    args = parser.parse_args()
    rows = (ROOT / 'fixtures/player_grid_truth.jsonl').read_text().splitlines()
    items, = [row['items'] for row in map(json.loads, rows) if 'items' in row]
    require(list(map(len, items)) == [15, 15, 27], 'unexpected Linux item counts')
    items = [[text.encode() for text in group] for group in items]
    versions = load()[0] if args.history else {TARGET: images()}
    for version, slices in versions.items():
        for arch, mach in slices.items():
            print(f'{version} {arch}: tables {check(mach, items)}, 57 items, 6 call sites')


if __name__ == '__main__':
    main()
