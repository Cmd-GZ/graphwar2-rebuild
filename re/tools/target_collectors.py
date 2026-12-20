#!/usr/bin/env python3
"""Check the lifetime of three campaign borrows and the five target-list collectors."""
import argparse
from collections import Counter
import csv
import gc
from hashlib import sha256
import json
from pathlib import Path
import struct

SITES = {6: 0x4a1d93, 8: 0x4a3eb5, 10: 0x4a5455, 13: 0x4a6495, 17: 0x4a9fc3}
COLLECT = 0x3bec50
DIGEST = '5b1f07de42fcadc5faf739eb5654f5167801ca88bf6aec794600860301379444'
FIX = Path(__file__).resolve().parents[1] / 'fixtures'


def callbacks():
    with (FIX / 'campaign_callbacks.tsv').open() as f:
        return {int(r['level']): r for r in csv.DictReader(f, delimiter='\t')
                if r['level'].isdigit() and r['role'] == 'layout' and (r['level'] == '3' or 'targets' in r['captures'])}


def validate(ctx):
    calls, refs, _ = ctx.index()
    rows = callbacks()
    if (ctx.rel.get(0x9bac98) != 0x3c2530 or 0x3c30c1 not in refs.get(0x9bac98, ())
            or 0x3c262f not in calls.get(0x4eb9d0, ())):
        raise ValueError('lost GOT or direct call control')
    if (ctx.fde_extent(COLLECT) != (COLLECT, 0x3bee58)
            or sha256(ctx.read(COLLECT, 0x208)).hexdigest() != DIGEST
            or sorted(calls.get(COLLECT, ())) != sorted(SITES.values())):
        raise ValueError('changed target collector or direct calls')
    if rows[3]['captures'] != '-' or int(rows[3]['linux'], 16) != 0x49f360 or ctx.read(0x49f360, 3) != b'\xb0\x01\xc3':
        raise ValueError('lost unconditional layout control')
    for level, site in SITES.items():
        if ctx.fde_extent(site)[0] != int(rows[level]['linux'], 16):
            raise ValueError(f'wrong target collector caller in level {level}')
    return COLLECT


def signature(level, crate='graphwarrust'):
    return ('<alloc::vec::Vec<u32> as alloc::vec::spec_from_iter_nested::SpecFromIterNested<u32, '
            'core::iter::adapters::map::Map<std::collections::hash::set::Iter<u32>, '
            f'<{crate}::graphwar_level_manager::GraphwarLevelManager>::setup_level_{level}'
            '::{closure#1}::{closure#0}>>>::from_iter')


def check_types(rows, library):
    from crossarch_emu import A64, SO_ANDROID
    from function_collectors import symbols
    from macos_closures import direct_calls
    from macos_symbols import images

    android = symbols(SO_ANDROID)
    vm = A64()
    assert android[0x3b3150] == ('<alloc::vec::Vec<T> as alloc::vec::spec_from_iter_nested::'
                                 'SpecFromIterNested<T,I>>::from_iter')
    mac = images()
    debug = set(symbols(library).values()) if library else set()
    for level in SITES:
        row = rows[level]
        caller = int(row['android'], 16)
        assert android[caller] == ('graphwarrust::graphwar_level_manager::GraphwarLevelManager::'
                                   f'setup_level_{level}' + '::{{closure}}')
        site = caller + 0xc0
        assert int.from_bytes(vm.rd(site, 4), 'little') == 0x94000000 | (((0x3b3150 - site) // 4) & 0x3ffffff)
        for arch, key, addr in [('x86_64', 'mac_x86', 0xe4410), ('arm64', 'mac_arm', 0xa3420)]:
            image = mac[arch]
            assert image.one(signature(level)) == addr
            assert sum(dest == addr for _, dest in direct_calls(image, int(row[key], 16))) == 1
        if library and signature(level, 'gw2_rebuild') not in debug:
            raise ValueError(f'{library}: missing target iterator in setup_level_{level}')


def observe(level, seed, accept):
    from campaign_open_oracle import Predicate
    from unicorn import UC_HOOK_MEM_WRITE
    from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RDX as DX, UC_X86_REG_RSP as SP

    p = Predicate(level, accept, seed)
    flags = {p.managers[n] - 8: name for n, name in zip((9, 5, 6, 12), 'tspo')}
    rows = []
    current = None
    dst = None

    def enter(uc, pc):
        nonlocal current
        assert current is None and all(p.rq(v) == 0 for v in flags)
        current = dict(order='', samples=0, positions=[], paths=0, targets=None)
        rows.append(current)

    def change(uc, access, address, size, value, user):
        nonlocal current
        if current is None:
            return
        name = flags[address]
        assert size == 8 and value in (0, 1) and p.rq(address) == 1 - value
        if name == 'o':
            assert current['order'] == 'tsp'
            current['samples'] += value
        else:
            current['order'] += name if value else name.upper()
            assert 'tspPST'.startswith(current['order'])
            if current['order'] == 'tspPST':
                current = None

    def call(uc, pc):
        nonlocal dst
        assert current['order'] == 'tsp' and [p.rq(k) for k in flags] == [1, 1, 1, 0]
        if pc == 0x3c62b0:
            current['positions'].append(uc.reg_read(DX) & 0xffffffff)
        elif pc == 0x467530:
            current['paths'] += 1
        elif pc == COLLECT:
            assert level in SITES and not current['positions'] and dst is None
            assert p.rq(uc.reg_read(SP)) == SITES[level] + 5
            dst = uc.reg_read(DI)
        else:
            assert pc == SITES[level] + 5 and dst and current['targets'] is None
            cap, data, n = struct.unpack('<3Q', p.rd(dst, 24))
            assert cap == max(n, 4) and n == len(p.targets)
            current['targets'] = list(struct.unpack(f'<{n}I', p.rd(data, n * 4)))
            dst = None

    p.trace(accept, enter)
    for addr in flags:
        p.uc.hook_add(UC_HOOK_MEM_WRITE, change, begin=addr, end=addr + 7)
    for pc in (COLLECT, 0x3c62b0, 0x467530):
        p.trace(pc, call)
    if level in SITES:
        p.trace(SITES[level] + 5, call)
    value = p.result()
    if level == 3:
        assert rows == [dict(order='', samples=0, positions=[], paths=0, targets=None)]
        assert len(value['targets']) == 3 and value['cases'][0]['accept']
        return value, []
    assert current is None and dst is None and all(p.rq(v) == 0 for v in flags)
    # Predicate.result() additionally checks a foreign soldier outside its saved cases.
    assert len(rows) == len(value['cases']) + 1
    for row, case in zip(rows[:-1], value['cases'], strict=True):
        assert row['order'] == 'tspPST'
        assert row['positions'] == case['positions'] and row['paths'] == case['calls']
        assert row['samples'] == case['samples'][0], (level, row, case['name'])
    assert all(row['targets'] == (p.targets if level in SITES else None) for row in rows)
    return value, rows


def main():
    from addr_probe import Ctx, SO_DEFAULT
    from campaign_open_oracle import LAYOUTS, SEED

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--library', help='Also check the developer build with unstripped symbols')
    args = parser.parse_args()
    validate(Ctx(SO_DEFAULT))
    tables = callbacks()
    assert set(tables) == {0, 1, 2, 3, 4, 6, 7, 8, 10, 12, 13, 16, 17}
    check_types(tables, args.library)
    truth = [row for row in map(json.loads, LAYOUTS.read_text().splitlines()) if row['targets']]
    observed = []
    totals = Counter()
    for level, table in sorted(tables.items()):
        orders = set()
        for seed in ((SEED, 1) if level in SITES else (SEED,)):
            value, rows = observe(level, seed, int(table['linux'], 16))
            observed.append(json.loads(json.dumps(value)))
            orders.add(tuple(value['targets']))
            for row in rows:
                totals.update(calls=1, positions=len(row['positions']), samples=row['samples'], paths=row['paths'],
                              lists=int(row['targets'] is not None), targets=len(row['targets'] or []))
            gc.collect()
        assert len(orders) == 1 + (level in SITES)
    assert observed == truth
    assert totals == dict(calls=363, positions=662, samples=45112, paths=303, lists=240, targets=544)
    print(len(tables), 'target levels, including level_3 control. Other levels:', dict(totals))


if __name__ == '__main__':
    main()
