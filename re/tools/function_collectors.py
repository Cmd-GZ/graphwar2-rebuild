#!/usr/bin/env python3
"""Check the two trajectory ID collectors, their iterator types and their unsorted results."""
import argparse
from hashlib import sha256
from pathlib import Path
import struct
import subprocess

OUT = Path(__file__).resolve().parents[1] / 'fixtures/function_collectors.jsonl'
METHOD = 'get_active_functions_on_tick'
# Method, frontend call, Linux manager, call, collector, end, Android manager, call, collector, Mac Intel collector.
SITES = (
    (METHOD, 0x4b6339, 0x456df0, 0x456e8f, 0x3be540, 0x3be7c8, 0x489858, 0x4898e8, 0x3b4554, 0xe32e0),
    (METHOD + '_no_fade', 0x4bff08, 0x456f80, 0x45701f, 0x3bf620, 0x3bf891, 0x4899f8, 0x489a88, 0x3b4940, 0xe3550),
)
DIGESTS = {
    0x3be540: '098337dc094a5301339e02855364c3cd922a228028b83ca3aba2d19e63b80e46',
    0x3bf620: 'ad4a009561962b741d0416ee6593927e0f3749ac2b28c7a135fe2266b57b06b2',
}


def linux_sites(ctx):
    """Fail closed if the call graph, unwind boundaries, or collector code changes."""
    calls, rips = ctx.index()[:2]
    if (0x3c262f not in calls.get(0x4eb9d0, ()) or ctx.rel.get(0x9bac98) != 0x3c2530
            or 0x3c30c1 not in rips.get(0x9bac98, ())):
        raise ValueError('call index controls failed')
    for method, site, parent, call, start, end, *_ in SITES:
        if (set(calls.get(parent, ())) != {site} or set(calls.get(start, ())) != {call}
                or ctx.fde_extent(call)[0] != parent or ctx.fde_extent(start) != (start, end)
                or sha256(ctx.read(start, end - start)).hexdigest() != DIGESTS[start]):
            raise ValueError(f'collector evidence changed for {method}')
    return {row[4]: row[0] for row in SITES}


def signature(method, crate='graphwarrust'):
    module = f'{crate}::graphwar_function_manager'
    owner = f'<{module}::GraphwarFunctionManager>::{method}'
    return ('<alloc::vec::Vec<u32> as alloc::vec::spec_from_iter_nested::SpecFromIterNested<u32, '
            'core::iter::adapters::map::Map<core::iter::adapters::filter::Filter<'
            f'std::collections::hash::map::Iter<u32, {module}::FunctionState>, '
            f'{owner}::{{closure#0}}>, {owner}::{{closure#1}}>>>::from_iter')


def symbols(library):
    return {int(row[0], 16): row[2] for line in subprocess.check_output(
        ['nm', '-C', '--defined-only', library], text=True).splitlines()
        if len(row := line.split(None, 2)) == 3 and row[1] in ('t', 'T') and not row[2].startswith('$')}


def check_types(library=None):
    from crossarch_emu import SO_ANDROID
    from macos_closures import direct_calls
    from macos_symbols import images

    android = symbols(SO_ANDROID)
    mac = images()['x86_64']
    debug = set(symbols(library).values()) if library else set()
    for method, *_, parent, call, collector, intel in SITES:
        assert android[parent] == 'graphwarrust::graphwar_function_manager::GraphwarFunctionManager::' + method
        assert android[collector] == ('<alloc::vec::Vec<T> as alloc::vec::spec_from_iter_nested::'
                                      'SpecFromIterNested<T,I>>::from_iter')
        assert mac.one(signature(method)) == intel
        caller, site = (0x150560, 0x150b46) if method == METHOD else (0x13f9e0, 0x13fa80)
        assert (site, intel) in direct_calls(mac, caller)
        if library:
            assert signature(method, 'gw2_rebuild') in debug, f'{library}: wrong owner or adapters for {method}'
        print(f'{method}: Android {call:#x} -> {collector:#x}, Mac {site:#x} -> {intel:#x}')


def verify_elf(client, seed):
    from function_data_oracle import Functions
    from unicorn import UC_HOOK_CODE
    from unicorn.arm64_const import UC_ARM64_REG_X0, UC_ARM64_REG_X8, UC_ARM64_REG_X30
    from unicorn.x86_const import UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RSP

    f = Functions(client)
    e, data = client, f.data
    assert e.rq(data + 24) == 0
    # Only seed the empty map, before any insertion. Preserve the real bucket and allocation code.
    e.wr(data + 32, struct.pack('<QQ', *seed))
    output = e.alloc(24)
    events = []

    def watch(uc, pc, _, pair):
        start, after = pair
        assert e.u32(data - 8) == 1
        events.append(pc)
        if pc == start:
            if f.arm:
                caller = uc.reg_read(UC_ARM64_REG_X30)
                iterator = uc.reg_read(UC_ARM64_REG_X0)
                dest = uc.reg_read(UC_ARM64_REG_X8)
            else:
                caller = e.rq(uc.reg_read(UC_X86_REG_RSP))
                iterator = uc.reg_read(UC_X86_REG_RSI)
                dest = uc.reg_read(UC_X86_REG_RDI)
            assert (caller, dest) == (after, output)
            assert e.rq(iterator) == e.rq(data)
            assert e.rq(iterator + 32) == len(table)
            assert e.u32(e.rq(iterator + 40)) == tick

    probes = []
    for _, _, linux, site, helper, _, android, arm_site, arm_helper, _ in SITES:
        pair = (arm_helper, arm_site + 4) if f.arm else (helper, site + 5)
        probes.append((linux, android, pair))
        for address in pair:
            e.uc.hook_add(UC_HOOK_CODE, watch, pair, begin=address, end=address)

    keys = [n**3 for n in range(7, 26)]
    rows = []
    for mode in ('empty', 'full', 'mixed'):
        if mode == 'full':
            for key in keys:
                f.update('set', key, 'x')
                f.update('points', key, 214)
                f.update('active', key, 100)
        if mode == 'mixed':
            for i, length in enumerate([None, 0, 1, 29, 30, 31, 59, 60, 61, 89, 90, 91]):
                f.update('points', keys[i], length)
            for i, active in enumerate([None, 0, 1, 99, 101, 0xfffffffe, 0xffffffff], 12):
                f.update('active', keys[i], active)
        table = {}
        for bucket in e.buckets(data, 120):
            key, state = e.u32(bucket), bucket + 8
            active = e.u32(state + 108) if e.u32(state + 104) else None
            length = None if e.rq(state + 72) == 1 << 63 else e.rq(state + 88)
            table[key] = (active, length)
        assert set(table) == (set() if mode == 'empty' else set(keys))
        if mode == 'full':
            assert set(table.values()) == {(100, 214)}
            assert list(table) != sorted(keys)
        samples = []
        for tick in (0, 1, 2, 99, 100, 101, 102, 103, 107, 108, 160, 161, 167, 168,
                     100 + (1 << 32) // 30, 101 + (1 << 32) // 30, 0xffffffff):
            sample = [tick]
            for (linux, android, pair), extra in zip(probes, (1800, 0), strict=True):
                events.clear()
                f.call(linux, android, f.manager, tick, out=output)
                assert events == list(pair)
                assert e.u32(data - 8) == 0
                capacity, ptr, size = struct.unpack('<3Q', e.rd(output, 24))
                assert size <= len(table) and capacity >= size
                ids = [e.u32(ptr + 4 * i) for i in range(size)]
                expected = [k for k, (a, n) in table.items() if a is not None and n is not None
                            and tick > a and (30 * (tick - a) & 0xffffffff) < n + extra]
                assert ids == expected, (mode, tick, ids, expected)
                sample.append([capacity, ids])
            samples.append(sample)
        rows.append(dict(mode=mode, entries=[[k, *v] for k, v in table.items()], samples=samples))
    return rows


def main():
    from addr_probe import Ctx, SO_DEFAULT
    from function_data_oracle import X86Client, ArmClient
    from linux_oracle import jsonl

    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    parser.add_argument('--library', type=Path, help='also verify the unstripped debug build')
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit('enable Python assertions')
    linux_sites(Ctx(SO_DEFAULT))
    check_types(args.library)
    rows = []
    for seed in ([1234, 5678], [12345, 67890]):
        linux = verify_elf(X86Client(), seed)
        android = verify_elf(ArmClient(), seed)
        assert linux == android
        rows.append(dict(seed=seed, cases=linux))
    assert rows[0]['cases'][1]['entries'] != rows[1]['cases'][1]['entries']
    print('Linux/Android: two seeds, three layouts, 17 ticks, two paths per tick')
    jsonl(OUT, rows, args.write)


if __name__ == '__main__':
    main()
