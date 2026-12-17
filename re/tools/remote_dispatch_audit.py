#!/usr/bin/env python3
"""Decode bounded original remote-event jump tables and execute both dispatch prefixes.

Uses only the pinned original Linux ELF: serde VARIANTS relocations supply event
names; the two cmp index,0x45 guards bound each table to 70 entries. Unicorn stops
at the selected case entry, before any manager or diagnostic code executes.
This proves routing, not payload validation, side effects, or full restoration.
"""
import argparse
import hashlib
from pathlib import Path
import struct

from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RSP
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

from addr_probe import Ctx, dis_list

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
SO = REPO_ROOT / '.reference/upstream/libgraphwarrust.so'
OUT = ROOT / 'fixtures/remote_dispatch_entries.tsv'
SHA256 = '9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187'
BASE = 1 << 63
# (name, direction, function, table, index bias, default, event argument register)
HANDLERS = (
    ('handle_client_remote_event', 'client_to_server', 0x3dee00, 0x1bea60, 1, 0x3e00e1, UC_X86_REG_RSI),
    ('handle_server_remote_event', 'server_to_client', 0x3e2830, 0x1beda8, 2, 0x3e4267, UC_X86_REG_RDI),
)


def names(ctx):
    result = []
    for tag in range(74):
        slot = 0x961608 + tag * 16
        ptr = ctx.rel[slot]
        length = struct.unpack('<Q', ctx.read(slot + 8, 8))[0]
        assert 0 < length < 100
        result.append(ctx.read(ptr, length).decode('ascii'))
    assert len(set(result)) == 74
    assert result[1] == 'TickRequest' and result[26] == 'PosInfo' and result[62] == 'GameInfo'
    return result


def entries(ctx, table):
    # The instruction guard, rather than "target still lies in this function",
    # is the table boundary. Adjacent tables can point into the same function.
    return [table + struct.unpack('<i', ctx.read(table + i * 4, 4))[0] for i in range(70)]


def execute_prefix(ctx, config, raw):
    _, _, function, table, _, default, event_reg = config
    uc = Uc(UC_ARCH_X86, UC_MODE_64)
    uc.mem_map(0x3de000, 0x8000)
    uc.mem_write(0x3de000, ctx.read(0x3de000, 0x8000))
    uc.mem_map(0x1be000, 0x1000)
    uc.mem_write(0x1be000, ctx.read(0x1be000, 0x1000))
    uc.mem_map(0x20000000, 0x10000)
    uc.mem_map(0x21000000, 0x1000)
    uc.mem_write(0x21000000, struct.pack('<Q', raw))
    uc.reg_write(UC_X86_REG_RDI, 7)
    uc.reg_write(UC_X86_REG_RSP, 0x2000fff8)
    uc.reg_write(event_reg, 0x21000000)
    destinations = set(entries(ctx, table)) | {default}
    observed = []
    def hook(uc, address, size, _):
        if address in destinations:
            observed.append(address)
            uc.emu_stop()
    uc.hook_add(UC_HOOK_CODE, hook)
    uc.emu_start(function, 0, count=100)
    assert len(observed) == 1, 'dispatch prefix did not reach a case entry'
    return observed[0]


def first_block_call(ctx, entry):
    for ins in dis_list(ctx, entry, entry + 160):
        if ins.mnemonic == 'call':
            op = ins.operands[0]
            if op.type == X86_OP_IMM:
                return f'{ins.address:#x}', f'{op.imm:#x}'
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                slot = ins.address + ins.size + op.mem.disp
                return f'{ins.address:#x}', f'slot {slot:#x} -> {ctx.rel[slot]:#x}'
            return f'{ins.address:#x}', 'indirect/unresolved'
        if ins.mnemonic.startswith('j') or ins.mnemonic.startswith('ret'):
            break
    return '-', '-'


def render():
    assert hashlib.sha256(SO.read_bytes()).hexdigest() == SHA256, 'wrong original ELF'
    ctx = Ctx(str(SO))
    event_names = names(ctx)
    lines = ['# Original Linux ELF sha256=' + SHA256,
             '# Routing entries only; no claim about complete payload validation or manager side effects.',
             '# Event names from original serde VARIANTS @0x961608; each binary jump table has 70 entries (index 0..=69, cmp index,0x45), while this TSV lists all 74 tags (4 out-of-range per handler route to diagnostic-default).',
             'handler\tdirection\ttag\tevent\tindex\tcase_entry\troute\tfirst_block_call_site\tfirst_block_call_target\tgrade']
    counts = []
    for config in HANDLERS:
        name, direction, function, table, bias, default, _ = config
        decoded = entries(ctx, table)
        prefix = dis_list(ctx, function, function + 0x62)
        assert any(i.mnemonic == 'cmp' and i.operands[-1].type == X86_OP_IMM
                   and i.operands[-1].imm == 0x45 for i in prefix)
        explicit = 0
        for tag, event in enumerate(event_names):
            index = tag - bias
            expected = decoded[index] if 0 <= index < 70 else default
            observed = execute_prefix(ctx, config, BASE | tag)
            assert expected == observed, (name, tag, expected, observed)
            route = 'explicit' if expected != default else 'diagnostic-default'
            explicit += route == 'explicit'
            site, target = first_block_call(ctx, expected)
            lines.append('\t'.join([name, direction, str(tag), event, str(index),
                                    f'{expected:#x}', route, site, target, '观测']))
        # GameInfo's nonnegative niche encodings normalize to tag 62, not to
        # their raw numeric value. Test three raw lengths independently.
        for raw in (0, 1, (1 << 63) - 1):
            observed = execute_prefix(ctx, config, raw)
            index = 62 - bias
            assert observed == decoded[index] == default
        # Negative control: shifting the table index by one changes a known arm.
        tag = 1 if bias == 1 else 2
        good = execute_prefix(ctx, config, BASE | tag)
        assert good != decoded[tag - bias + 1], 'off-by-one negative control did not discriminate'
        counts.append(f'{direction}: {explicit}/74 explicit, {74-explicit}/74 diagnostic-default')
    return '\n'.join(lines) + '\n', counts


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()
    output, counts = render()
    if args.check:
        assert OUT.read_text() == output, 'routing ledger stale; rerun without --check'
    else:
        OUT.write_text(output)
    print('\n'.join(counts))
    print('154 original-machine-code prefix probes and 2 off-by-one negative controls passed')
    print('ledger ' + ('matches (read only)' if args.check else 'written'))
