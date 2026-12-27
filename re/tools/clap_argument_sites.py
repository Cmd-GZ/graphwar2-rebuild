#!/usr/bin/env python3
"""Recheck Linux 2.0.60 clap argument extraction against three named slices."""
import argparse
import csv
import struct
import subprocess
from collections import defaultdict

from addr_probe import Ctx, dis_list
from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64
from itch_reference import REF, ROOT, expected, fingerprint, require

STRING = 'alloc::string::String'
COMMAND = 'clap_builder::builder::command::Command'
MATCHES = 'clap_builder::parser::matches::arg_matches::ArgMatches'
MATCHED = 'clap_builder::parser::matches::matched_arg::MatchedArg'
VALUE = 'clap_builder::util::any_value::AnyValue'
ARC = '<alloc::sync::Arc<dyn core::any::Any + core::marker::Send + core::marker::Sync>>::drop_slow'
ARGS = f'::<alloc::vec::Vec<{STRING}>, {STRING}>'
DEBUG = f'<{VALUE} as core::fmt::Debug>::fmt'

# Linux FDE end, class, subtype, inferred source name, observed anchors.
SITES = {
    0x3c0d00: (0x3c10f5, 'na:other', 'third-party', COMMAND + '::try_get_matches_from' + ARGS,
               'Parser 0x3aab8c，双解析槽 0x9bac70，清理 Command。Mac arm64 0x37d78、Android 0x3b4fcc'),
    0x437270: (0x4377a4, 'na:other', 'third-party', MATCHES + f'::try_remove_one::<{STRING}>',
               '首末两个地址参数，0x4375b7 调 0x3ee030。Mac x64 0xc6000、Android 0x45b528'),
    0x4377b0: (0x437cd4, 'na:other', 'third-party', MATCHES + '::try_remove_one::<u16>',
               '中间三个端口参数，0x437af9 调 0x3edf30。Mac x64 0xc6550、Android 0x45b8c4'),
    0x3edf30: (0x3ee028, 'na:other', 'clap-anstream', VALUE + '::downcast_into::<u16>',
               '0x3edf95 读半字，Mac x64 0x217e0、Android 0x42226c'),
    0x3ee030: (0x3ee186, 'na:other', 'clap-anstream', VALUE + f'::downcast_into::<{STRING}>',
               '0x3ee096 起读三字，Mac x64 0x21690、Android 0x4223c8 调 String::clone'),
    0x3c9e20: (0x3c9fd0, 'na:other', 'drop-glue', f'core::ptr::drop_in_place<{MATCHED}>',
               'FlatMap 步长 0x68，区别于 Arg 的 0x228。Mac x64 0xdd800、Android 0x3bb664'),
    0x43c9c0: (0x43cb70, 'na:other', 'drop-glue', f'core::ptr::drop_in_place<{MATCHED}>',
               '两种 try_remove_one 各调两次，归一与 0x3c9e20 相同。upcast_ref 位于后续 FDE'),
    0x858ae0: (0x858b38, 'na:other', 'third-party', DEBUG,
               '0x955a58 虚表，AnyValue 与 inner 长 8、5。Mac x64 0x4c8c30、Android 0x7a0618'),
    0x8623f0: (0x862474, 'na:std-mono', 'spec-rc', ARC,
               '0x43c733 减强引用后尾跳，0x862418 动态析构，0x862420 减弱引用。Mac x64 0x4d8fd0'),
}


def entries(ctx):
    """Validate the Linux projection without reading any other platform or ledger."""
    require(fingerprint(ctx.elf.data) == expected('linux')['libgraphwarrust.so'], 'Linux fingerprint')
    ins = {}
    for start in (*SITES, 0x3aab20, 0x3bd640, 0x3b8890, 0x3c07c0, 0x3c9280, 0x43c730,
                  0x43cc10, 0x3ca5a0, 0x43ce50):
        lo, hi = ctx.fde_extent(start)
        require(lo == start and (start not in SITES or SITES[start][0] == hi), f'FDE {start:#x}')
        ins.update((i.address, i) for i in dis_list(ctx, lo, hi))
    ins[0x3c30c1] = dis_list(ctx, 0x3c30c1, 0x3c30c7)[0]

    def check(pc, text):
        require(ins[pc].mnemonic + ' ' + ins[pc].op_str == text, f'{pc:#x} expected {text}')

    def rip(pc):
        i = ins[pc]
        require('[rip' in i.op_str, f'{pc:#x} not relative')
        return i.address + i.size + i.disp

    def slot(pc, addr, target, op='call'):
        require(ins[pc].mnemonic == op and rip(pc) == addr and ctx.rel.get(addr) == target,
                f'{pc:#x} expected {op} through {addr:#x} to {target:#x}')

    slot(0x3c30c1, 0x9bac98, 0x3c2530)
    check(0x3aab8c, 'call 0x3c0d00')
    slot(0x3aabda, 0x9baa00, 0x3bd640)
    for pc in (0x3c0e2e, 0x3c0fbb):
        slot(pc, 0x9bac70, 0x837f10)
    check(0x3c0f52, 'call 0x3ccb50')
    check(0x3c1046, 'call 0x3c9280')
    check(0x3c10da, 'call 0x3c8710')
    check(0x3c10e2, 'call 0x3c9280')

    for key, pc, call in ((b'broker_address', 0x3bd657, 0x3bd66b), (b'broadcast_port', 0x3bd69d, 0x3bd6b4),
                          (b'logger_port', 0x3bd6e4, 0x3bd6fb), (b'server_port', 0x3bd72f, 0x3bd746),
                          (b'crash_report_address', 0x3bd772, 0x3bd789)):
        require(ctx.read(rip(pc), len(key)) == key, f'argument {key!r}')
        check(pc + 12, f'mov ecx, {len(key):#x}')
        check(call, 'call 0x4377b0' if key.endswith(b'_port') else 'call 0x437270')
    check(0x4375b7, 'call 0x3ee030')
    check(0x437af9, 'call 0x3edf30')
    check(0x3edf95, 'movzx ebp, word ptr [r14 + 0x10]')
    check(0x437bfb, 'mov word ptr [rbx + 8], ax')
    check(0x437bff, 'mov word ptr [rbx + 0xa], cx')
    for n, reg in enumerate(('r12', 'r15', 'r13')):
        check(0x3ee096 + 4 * n, f'mov {reg}, qword ptr [r14 + {16 + 8 * n:#x}]')
    slot(0x3ee0da, 0x9ba8f0, 0x91e260)

    for pc in (0x437704, 0x437c34):
        require(ctx.read(rip(pc), 99).endswith(b'github.com/clap-rs/clap/issues')
                and rip(pc + 7) == 0x955a58, 'clap diagnostic and vtable')
        check(pc + 0x1d, 'mov esi, 0x63')
    require(ctx.rel[0x955a58] == 0x43c730 and ctx.read(0x955a60, 16) == struct.pack('<QQ', 32, 8)
            and ctx.rel[0x955a70] == 0x858ae0, 'AnyValue vtable')
    check(0x43c733, 'lock dec qword ptr [rax]')
    slot(0x43c739, 0x9bad80, 0x8623f0, 'jmp')
    check(0x862418, 'call rax')
    check(0x862420, 'lock dec qword ptr [rbx + 8]')
    require(ctx.read(rip(0x858aea), 8) == b'AnyValue' and ctx.read(rip(0x858b08), 5) == b'inner',
            'Debug slices')
    check(0x858af6, 'mov ecx, 8')
    check(0x858b04, 'add rbx, 0x10')
    check(0x858b16, 'mov edx, 5')

    check(0x3b88d6, 'lea r12, [rdi + 0x68]')
    check(0x3c0966, 'imul rcx, rbx, 0x68')
    check(0x3c94b6, 'lea r12, [rdi + 0x228]')
    check(0x3c94c0, 'call 0x3c88c0')
    for pc in (0x3b88dd, 0x3b893d, 0x3c09e6, 0x3c09fa, 0x3c0a0e):
        check(pc, 'call 0x3c9e20')
    for pc in (0x43766d, 0x43775c, 0x437ba3, 0x437c8c):
        check(pc, 'call 0x43c9c0')
    require(ctx.owner(0x43cc2e) == 0x43cc10 and ctx.read(rip(0x43cc2e), 10) == b'upcast_ref',
            'gdext marker owner')
    for pc, nested in ((0x3c9e20, 0x3ca5a0), (0x43c9c0, 0x43ce50)):
        check(pc + 0x4d, 'call 0x3ca2d0')
        check(pc + 0x16d, 'call 0x3ca2d0')
        check(pc + 0x199, 'add rdi, 0x48')
        check(pc + 0x19d, f'call {nested:#x}')

    def norm(start, alias=False):
        # Preserve intra-FDE displacements and the actual GOT slot, not just its current target.
        lo, hi = ctx.fde_extent(start)
        out = bytearray()
        while lo + len(out) < hi:
            i = ins[lo + len(out)]
            raw = bytearray(i.bytes)
            if '[rip' in i.op_str:
                require(i.disp_size == 4, 'disp32')
                struct.pack_into('<I', raw, i.disp_offset, rip(i.address))
            if i.mnemonic.startswith(('call', 'j')) and i.op_str.startswith('0x'):
                dst = int(i.op_str, 16)
                if not lo <= dst < hi:
                    require(i.imm_size == 4, 'rel32')
                    struct.pack_into('<I', raw, i.imm_offset, 0x3ca5a0 if alias and dst == 0x43ce50 else dst)
            out.extend(raw)
        require(len(out) == hi - lo, 'incomplete FDE')
        return out

    require(norm(0x3ca5a0) == norm(0x43ce50) and len(norm(0x3ca5a0)) == 242, 'nested drops')
    require(norm(0x3c9e20) != norm(0x43c9c0) and norm(0x3c9e20) == norm(0x43c9c0, True),
            'MatchedArg copies')
    return {pc: (cls, sub, name, '推断 ' + note + '。见 tools/clap_argument_sites.py')
            for pc, (_, cls, sub, name, note) in SITES.items()}


def check_named(arch, names, span):
    """Resolve exact names *at* selected branch targets, including duplicate drops."""
    ix = ('x86_64', 'arm64', 'android').index(arch)
    android = arch == 'android'
    md = Cs(CS_ARCH_X86, CS_MODE_64) if ix == 0 else Cs(CS_ARCH_ARM64, 0)

    def site(addrs, name):
        pc = addrs[ix]
        require(name in names.get(pc, ()), f'{arch} {pc:#x} lacks {name}')
        return pc

    def edges(pc, *targets):
        found = []
        for _, _, op, arg in md.disasm_lite(span(pc), pc):
            if op in ('bl', 'b', 'call', 'jmp') and arg.startswith(('#0x', '0x')):
                dst = int(arg.removeprefix('#'), 16)
                if dst in targets:
                    found.append(dst)
        require(tuple(found) == targets, f'{arch} {pc:#x} edges {found} != {targets}')

    def method(owner, func, suffix=''):
        return f'{owner}::{func}' if android else f'<{owner}>::{func}{suffix}'

    def drop(ty):
        return ('core::ptr::drop_in_place<' if android else 'core::ptr::drop_glue::<') + ty + '>'

    root = 'graphwarrust::graphwar_root_node::Args as clap_builder::derive::'
    parser = site((0x119e60, 0x15e46c, 0x3a1854), 'clap_builder::derive::Parser::try_parse_from'
                  if android else f'<{root}Parser>::try_parse_from{ARGS}')
    derive = site((0x124da0, 0x167fac, 0x3b2250), f'<{root}FromArgMatches>::from_arg_matches_mut')
    parse = site((0x4b9ac0, 0x40d6d4, 0x76c9d4), method(COMMAND, '_do_parse'))
    if ix == 0:
        # No out-of-line try_get_matches_from on this path.
        edges(parser, parse, parse, derive)
    else:
        command = site((None, 0x37d78, 0x3b4fcc), method(COMMAND, 'try_get_matches_from', ARGS))
        edges(parser, command, derive)
        cmd = site((None, 0x49fe8, 0x3bac28), drop(COMMAND))
        raw = site((None, 0x49d1c, 0x3ba2e8), drop('clap_lex::RawArgs'))
        edges(command, parse, parse, cmd, raw, cmd)

    first = site((0xc7e70, 0xb580c, 0x45e0c4), drop(MATCHED))
    second = site((0xdd800, 0x9d054, 0x3bb664), drop(MATCHED))
    vals = site((0xdac70, 0x9a570, 0x3bbac8), drop(f'alloc::vec::Vec<{VALUE}>'))
    raw_vals = drop('alloc::vec::Vec<alloc::vec::Vec<std::ffi::os_str::OsString>>')
    edges(first, vals, vals, site((0xc75f0, 0xb3b7c, 0x45e518), raw_vals))
    edges(second, vals, vals, site((0xdaa50, 0x9a38c, 0x3bbd78), raw_vals))
    if not android:
        flat = f'clap_builder::util::flat_map::FlatMap<clap_builder::util::id::Id, {MATCHED}>'
        edges(site((0x1187b0, 0x15c91c), drop(flat)), second, second)
        edges(site((0xe22f0, 0xa02e4), method(flat, 'insert')), second, second, second)

    any_drop = site((0xc7e30, 0xb4b5c, 0x45dcd8), drop(VALUE))
    arc = site((0x4d8fd0, 0x427ab0, 0x79d11c),
               (ARC, ARC.replace('Send + core::marker::Sync', 'Sync + core::marker::Send'),
                'alloc::sync::Arc<T,A>::drop_slow')[ix])
    edges(any_drop, arc)
    site((0x4c8c30, 0x419474, 0x7a0618), DEBUG)
    receivers = []
    for ty, remove, down in ((STRING, (0xc6000, 0xb2cac, 0x45b528), (0x21690, 0x13b1e8, 0x4223c8)),
                             ('u16', (0xc6550, 0xb3024, 0x45b8c4), (0x217e0, 0x13b37c, 0x42226c))):
        receiver = site(remove, method(MATCHES, 'try_remove_one', f'::<{ty}>'))
        cast = site(down, method(VALUE, 'downcast_into', f'::<{ty}>'))
        edges(receiver, cast, first, first, arc)
        receivers.append(receiver)
    s, n = receivers
    edges(derive, s, n, n, n, s)
    if android:
        # Legacy Android demangling loses type arguments. Disambiguate independently.
        edges(0x4223c8, site((None, None, 0x82fda8), '<alloc::string::String as core::clone::Clone>::clone'))
        ops = {pc: (op, arg) for pc, _, op, arg in md.disasm_lite(span(0x42226c), 0x42226c)}
        require(ops[0x4222f8] == ('ldrh', 'w21, [x20, #0x10]'), 'Android halfword')
        fmt = {pc: f'{op} {arg}' for pc, _, op, arg in md.disasm_lite(span(0x7a0618), 0x7a0618)}
        require([fmt[pc] for pc in (0x7a0630, 0x7a0634, 0x7a0640, 0x7a0648, 0x7a064c, 0x7a065c, 0x7a0660)]
                == ['adrp x1, #0x179000', 'add x1, x1, #0xd8', 'mov w2, #8', 'adrp x1, #0x26b000',
                    'add x1, x1, #0xad9', 'add x3, x19, #0x10', 'mov w2, #5'], 'Android Debug slices')


def check_images():
    from macos_symbols import Mach, slices
    from v3_gap_b6_backend_drop import GenericElf64

    images = slices()
    for arch in ('x86_64', 'arm64'):
        mac = Mach(arch, images[arch], extra_crates=(b'',))
        names = defaultdict(set)
        for name, pcs in mac.names.items():
            for pc in pcs:
                names[pc].add(name)
        check_named(arch, names, mac.span)

    elf = GenericElf64(REF / 'steam/android-2.0.60/libgraphwarrust.so', 'android_arm64')
    names, sizes = defaultdict(set), {}
    for line in subprocess.check_output(['nm', '-nSC', '--defined-only', str(elf.path)], text=True).splitlines():
        t = line.split(maxsplit=3)
        if len(t) == 4 and t[2] in ('t', 'T') and int(t[1], 16):
            pc = int(t[0], 16)
            names[pc].add(t[3])
            sizes[pc] = int(t[1], 16)
    require(elf.path.read_bytes() == elf.data, 'Android image changed')
    check_named('android', names, lambda pc: elf.read_va(pc, sizes[pc]))
    require(elf.read_va(0x1790d8, 8) == b'AnyValue' and elf.read_va(0x26bad9, 5) == b'inner',
            'Android Debug literals')


def check_ledger(rows, path=ROOT / 'fixtures/global_triage.tsv'):
    with path.open(encoding='utf-8') as f:
        table = csv.DictReader((s for s in f if not s.startswith('#')), delimiter='\t')
        hits = [(int(r['addr'], 16), (r['cls'], r['sub'], r['name'])) for r in table if int(r['addr'], 16) in rows]
    require(len(hits) == len(rows) and dict(hits) == {pc: row[:3] for pc, row in rows.items()},
            'global_triage.tsv clap attribution missing, duplicate or stale')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='require all four images (default)')
    parser.add_argument('--check-ledger', action='store_true', help='also check the current triage table')
    args = parser.parse_args()
    rows = entries(Ctx(REF / 'game/libgraphwarrust.so'))
    check_images()
    if args.check_ledger:
        check_ledger(rows)
    print(f'OK: {len(rows)} Linux FDEs, macOS x86_64 + arm64, Android arm64'
          + (', global_triage.tsv' if args.check_ledger else ''))
