#!/usr/bin/env python3
"""Check bounded format strings and the Linux std::error::Error method tables."""
import argparse
from collections import Counter, defaultdict
import struct

from addr_probe import Ctx, SO_DEFAULT

DEPRECATED = b'description() is deprecated; use Display'
ROLES = ('source', 'type_id', 'description', 'cause', 'provide')
BORROW = (0x957840, 0x95e1e0)


def pointer(ctx, slot):
    if slot in ctx.rel:
        return ctx.rel[slot]
    return int.from_bytes(ctx.read(slot, 8), 'little')


def data_ref(ctx, pc, size):
    return pc + size + struct.unpack('<i', ctx.read(pc + size - 4, 4))[0]


def error_tables(ctx):
    """Find only tables with a complete description method and matching Display upcast."""
    candidates = set()
    for target in set(ctx.rel.values()):
        if not any(lo <= target < hi for lo, hi in ctx.exec_ranges):
            continue
        code = ctx.read(target, 13)
        if (code[:3] == b'\x48\x8d\x05' and code[7:] == b'\xba\x28\0\0\0\xc3'
                and ctx.read(data_ref(ctx, target, 7), 40) == DEPRECATED):
            candidates.add(target)
    tables = {}
    for slot, target in ctx.rel.items():
        if target not in candidates:
            continue
        base = slot - 8 * 8
        row = tuple(pointer(ctx, base + 8 * i) for i in range(11))
        if row[5] != base - 32:
            continue
        display = tuple(pointer(ctx, row[5] + 8 * i) for i in range(4))
        if display != (*row[:3], row[4]):
            continue
        if row[2] not in (1, 2, 4, 8, 16) or row[1] % row[2]:
            raise ValueError(f'{base:#x}: object layout')
        tables[base] = row
    if len(tables) != 57:
        raise ValueError('unexpected number of Linux error tables')
    return tables


def error_slots(ctx, tables):
    """Require exact FDE extents and opcodes. Skip nontrivial causes, e.g. nested errors."""
    slots = {}
    for base, row in sorted(tables.items()):
        for index, (role, pc) in enumerate(zip(ROLES, row[6:]), 6):
            if role in ('source', 'cause') and ctx.read(pc, 3) != b'\x31\xc0\xc3':
                continue
            size = (3, 14, 13, 3, 1)[index - 6]
            if ctx.fde_extent(pc) != (pc, pc + size):
                raise ValueError(f'{base:#x}: {role} FDE at {pc:#x}')
            if role == 'type_id':
                code = ctx.read(pc, size)
                if code[:6] != bytes.fromhex('4889f80f1005') or code[10:] != bytes.fromhex('0f1107c3'):
                    raise ValueError(f'{pc:#x}: unexpected TypeId copy')
            if role == 'provide' and ctx.read(pc, size) != b'\xc3':
                raise ValueError(f'{pc:#x}: not a bare return')
            slots[base + 8 * index] = (pc, role)
    if len(slots) != 263:
        raise ValueError('unexpected number of verified method slots')
    return slots


def exclusive(ctx, slots):
    """Do not infer ownership when a folded entry has uses outside the verified slots."""
    calls, rips, _ = ctx.index()
    if ctx.rel.get(0x9bac98) != 0x3c2530 or 0x3c30c1 not in rips[0x9bac98]:
        raise ValueError('RIP positive control')
    uses = defaultdict(list)
    for slot, pc in ctx.rel.items():
        uses[pc].append(slot)
    rows = {}
    for pc in sorted({pc for pc, _ in slots.values()}):
        if calls.get(pc) or rips.get(pc) or not set(uses[pc]) <= slots.keys():
            continue
        roles = sorted({slots[slot][1] for slot in uses[pc]})
        refs = ', '.join(f'{slot:#x}' for slot in sorted(uses[pc]))
        rows[pc] = ('/'.join(roles), refs)
    if len(rows) != 164:
        raise ValueError('unexpected number of exclusive entries')
    return rows


def player_error(ctx, rips):
    # All three overflow paths use the same Debug entry and source position.
    table, source = 0x9573d0, 0x956870
    name = b'src/graphwar_player_manager.rs'
    if (ctx.read(table, 24) != struct.pack('<QQQ', 0, 0, 1)
            or ctx.read(ctx.rel[source], len(name)) != name
            or ctx.read(source + 8, 16) != struct.pack('<QII', len(name), 74, 39)
            or ctx.rel[0x9ba678] != 0x925430):
        raise ValueError('player count unwrap')
    refs = {0x4530d2, 0x473c4a, 0x47739b}
    if (set(rips[table]) != refs or set(rips[source]) != {s + 7 for s in refs}
            or not {s + 24 for s in refs} <= set(rips[0x9ba678])):
        raise ValueError('player count error references')
    pc = ctx.rel[table + 24]
    if (pc != 0x447530 or ctx.fde_extent(pc) != (pc, 0x447559)
            or 0x447538 not in rips[0x1c0a34] or ctx.read(0x1c0a34, 15) != b'TryFromIntError'
            or ctx.read(0x447549, 5) != bytes.fromhex('ba 0f 00 00 00')
            or 0x44753f not in rips[0x955c88] or ctx.rel[0x955ca0] != 0x43ac80
            or 0x447551 not in rips[0x9ba650] or ctx.rel[0x9ba650] != 0x923430):
        raise ValueError('TryFromIntError formatter')
    return pc


def formatters(ctx):
    _, rips, _ = ctx.index()
    bodies = {0x47f4d0: (0x47f516, (0x3e010c, 0x3e428d)),
              0x47ffb0: (0x480182, (0x4eb9a6, 0x4ebbbb, 0x4ec0aa, 0x4ece7c)),
              0x4dc3f0: (0x4dc465, (0x3e3a75, 0x3e42ce)),
              0x461ca0: (0x461cc3, ())}
    for pc, (end, sites) in bodies.items():
        if ctx.fde_extent(pc) != (pc, end) or not set(sites) <= set(rips.get(pc, ())):
            raise ValueError(f'{pc:#x}: format call or extent')
    for slot, site, target in ((0x9bb9c0, 0x47f4ec, 0x922a10), (0x9bb9c8, 0x47f4ff, 0x921600),
                               (0x9bb9d0, 0x47f508, 0x921730), (0x9ba650, 0x4800e7, 0x923430)):
        if ctx.rel[slot] != target or site not in rips[slot]:
            raise ValueError(f'{site:#x}: formatter GOT')
    if (0x47f4da not in rips[0x1c1ae5] or ctx.read(0x1c1ae5, 12) != b'Discriminant'
            or ctx.read(0x47f4e4, 5) != b'\xb9\x0c\0\0\0'
            or 0x47f4f2 not in rips[0x95a0d0] or ctx.rel[0x95a0e8] != 0x461ca0):
        raise ValueError('Discriminant literal length or inner Debug slot')
    return {
        player_error(ctx, rips): ('std', '<core::num::error::TryFromIntError as core::fmt::Debug>::fmt',
                                  '玩家计数溢出三处共用 0x9573d0，槽 +24 读 15 字节类型名，调用 0x43ac80 显示 ()'),
        0x47f4d0: ('std', 'core::mem::Discriminant 的 Debug',
                   '0x3e010c、0x3e428d 引用，0x47f4da 只取 12 字节，0x95a0e8 分派内层整数'),
        0x461ca0: ('std', 'Discriminant 的有符号 64 位整数格式化',
                   '0x95a0e8，两个事件处理器的默认臂均执行，另测 i64 边界'),
        0x4dc3f0: ('third', 'chrono UTC 时间显示',
                   '0x3e3a75、0x3e42ce 设置时间格式化回调，原版按固定 UTC 输出'),
        0x47ffb0: ('derive', '<&FunctionToken as Debug>::fmt',
                   '数学函数的四处引用，Linux 与 Android 对拍 20 个判别值，Mac 具名。见 tools/function_token_oracle.py'),
    }


def check_slots(vm, ctx, tables, slots):
    from unicorn.x86_const import UC_X86_REG_RDX

    fingerprints = {}
    obj = vm.alloc(64)
    out = vm.alloc(32)
    for slot, (pc, role) in slots.items():
        assert vm.rq(slot) == pc
        vm.wr(out, b'\xa5' * 32)
        if role == 'description':
            text = vm.invoke(pc, obj)
            assert vm.uc.reg_read(UC_X86_REG_RDX) == 40
            assert vm.rd(text, 40) == DEPRECATED
        elif role == 'type_id':
            assert vm.invoke(pc, out, obj) == out
            assert vm.rd(out, 16) == ctx.read(data_ref(ctx, pc, 10), 16)
            assert vm.rd(out + 16, 16) == b'\xa5' * 16
            fingerprints[slot - 56] = vm.rd(out, 16)
        elif role == 'provide':
            vm.invoke(pc, obj, out)
            assert vm.rd(out, 32) == b'\xa5' * 32
        else:
            assert vm.invoke(pc, obj) == 0
    assert set(fingerprints) == tables.keys() and len(set(fingerprints.values())) == 32
    assert fingerprints[BORROW[0]] == fingerprints[BORROW[1]]


def check_formats(vm, tables):
    def text(pc, template, data):
        ptr, args, out = vm.alloc(len(data)), vm.alloc(16), vm.alloc(24)
        vm.wr(ptr, data)
        vm.wr(args, struct.pack('<QQ', ptr, pc))
        vm.invoke(0x91ded0, out, template, args)
        cap, p, n = struct.unpack('<QQQ', vm.rd(out, 24))
        assert 0 < n <= cap < 1024
        return vm.rd(p, n).decode()

    for value in (-(1 << 63), -1, 0, 62, (1 << 63) - 1):
        s = text(0x47f4d0, 0x1a0187, struct.pack('<q', value))
        assert s == f'Server event handler can\'t handle event "Discriminant({value})".'

    # Use this template only as a harness, never as the observed error message.
    result = text(0x447530, 0x1a0187, bytes(8))
    assert result == 'Server event handler can\'t handle event "TryFromIntError(())".'

    sample = b'fixture'
    p = vm.alloc(len(sample))
    vm.wr(p, sample)
    expected = [('Poisoned("fixture")', 'the borrow state was poisoned: fixture'),
                ('IsPoisoned', 'the borrow state is poisoned'), ('Custom("fixture")', 'fixture')]
    for base in BORROW:
        # Use a single-placeholder template from the original image.
        for tag, pair in enumerate(expected):
            raw = struct.pack('<4Q', tag, len(sample), p, len(sample))
            assert tuple(text(pc, 0x1a88ce, raw) for pc in tables[base][3:5]) == pair


def mac_tokens():
    """Check the named Debug body up to its write_str or debug_tuple_field1_finish call."""
    from unicorn import UC_HOOK_CODE, arm64_const as ac
    from macos_history import load
    from macos_machine import MachMachine
    from linux_oracle import ROOT
    import json

    rows = (ROOT / 'fixtures/function_token_truth.jsonl').read_text().splitlines()
    cases = [json.loads(s) for s in rows[:20]]
    assert [row['tag'] for row in cases] == list(range(20))
    versions, _ = load()
    runs = 0
    for images in versions.values():
        for g in images.values():
            pc = g.one('<&graphwarrust::function_token::FunctionToken as core::fmt::Debug>::fmt')
            end = pc + len(g.span(pc))
            vm = MachMachine(g)
            obj, indirect, formatter = vm.alloc(16), vm.alloc(8), vm.alloc(64)
            vm.wq(indirect, obj)
            dest = defaultdict(set)
            calls = []

            def capture(uc, address, *_):
                if pc <= address < end:
                    return
                f, buf, n, arg = [uc.reg_read(reg) for reg in vm.args[:4]]
                assert f == formatter and 0 < n < 32 and address in g.starts
                name = vm.rd(buf, n).decode()
                if name == 'CONST':
                    assert vm.rq(arg) == obj + 8
                calls.append(name)
                dest[name == 'CONST'].add(address)
                uc.reg_write(vm.result, 0)
                if vm.arm:
                    ret = uc.reg_read(ac.UC_ARM64_REG_LR)
                else:
                    sp = uc.reg_read(vm.sp)
                    ret = vm.rq(sp)
                    uc.reg_write(vm.sp, sp + 8)
                uc.reg_write(vm.pc, ret)

            vm.uc.hook_add(UC_HOOK_CODE, capture)
            for case in cases:
                vm.wr(obj, struct.pack('<2Q', case['tag'], int(case['payload'], 16)))
                assert vm.invoke(pc, indirect, formatter) == 0
                label = case['formatted'].removeprefix('Invalid token ').split('(')[0]
                assert calls == [label], (g.arch, pc, label, calls)
                calls.clear()
                runs += 1
            assert len(dest[False]) == len(dest[True]) == 1 and dest[False] != dest[True]
    assert runs == 160
    print(runs, 'Mac token labels across eight named formatters, CONST payload pointer checked')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--history', action='store_true', help='also check four Mac versions')
    args = parser.parse_args()
    from linux_oracle import LinuxOracle

    ctx = Ctx(SO_DEFAULT)
    tables = error_tables(ctx)
    slots = error_slots(ctx, tables)
    unique = exclusive(ctx, slots)
    vm = LinuxOracle()
    check_slots(vm, ctx, tables, slots)
    check_formats(vm, tables)
    print(len(tables), 'Error tables,', len(slots), 'simple slots,',
          len(set(pc for pc, _ in slots.values())), 'distinct,', len(unique), 'exclusive,',
          len(formatters(ctx)), 'formatters')
    print(dict(Counter(role for role, _ in unique.values())))
    if args.history:
        mac_tokens()


if __name__ == '__main__':
    main()
