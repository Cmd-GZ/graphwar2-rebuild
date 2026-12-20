#!/usr/bin/env python3
"""Run both turn queries against identical tables in five supplied 2.0.60 builds."""
import argparse
from hashlib import sha256
from pathlib import Path
import struct

COLLECT = 0x3c03b0
DIGEST = '55117cbc0af8557cb7bb08223375b1bf2277bdc71e71a58485a0af6d1d9d6b0c'
TYPE = 'graphwarrust::graphwar_turn_manager::GraphwarTurnData'
METHODS = ('get_current_turn_players', 'get_current_turn_soldiers')


def validate(ctx):
    calls, refs, _ = ctx.index()
    if (ctx.rel.get(0x9bac98) != 0x3c2530 or 0x3c30c1 not in refs.get(0x9bac98, ())
            or 0x3c262f not in calls.get(0x4eb9d0, ())):
        raise ValueError('lost GOT or direct call control')
    if (ctx.fde_extent(COLLECT) != (COLLECT, 0x3c05be)
            or sha256(ctx.read(COLLECT, 0x20e)).hexdigest() != DIGEST
            or sorted(calls.get(COLLECT, ())) != [0x46282c] or COLLECT in ctx.rel.values()
            or ctx.fde_extent(0x46282c)[0] != 0x4627c0
            or ctx.rel.get(0x9bbec8) != 0x4627c0 or 0x46338b not in refs.get(0x9bbec8, ())
            or ctx.rel.get(0x9bacb8) != 0x4628d0 or 0x4634ab not in refs.get(0x9bacb8, ())):
        raise ValueError('turn getters, collector or call sites changed')
    return COLLECT


def targets(library):
    from crossarch_emu import SO_ANDROID
    from function_collectors import symbols
    from linux_oracle import LinuxOracle
    from macos_closures import direct_calls
    from macos_machine import MachMachine, mac_imports
    from macos_symbols import images
    from module_container_oracle import AndroidOracle
    from windows_machine import WindowsMachine

    yield 'Linux', LinuxOracle(), False, (0x4627c0, 0x4628d0)
    android = symbols(SO_ANDROID)
    getters = (0x499c74, 0x499d7c)
    assert [android[pc] for pc in getters] == [f'{TYPE}::{name}' for name in METHODS]
    arm = AndroidOracle()
    assert int.from_bytes(arm.rd(0x499cd8, 4), 'little') == 0x94000000 | (((0x3b4df4 - 0x499cd8) // 4) & 0x3ffffff)
    assert android[0x3b4df4].endswith('SpecFromIterNested<T,I>>::from_iter')
    yield 'Android', arm, True, getters

    windows = WindowsMachine()
    windows.memory_imports()
    owner = ('graphwar_turn_manager', 'GraphwarTurnData')
    yield 'Windows', windows, False, [
        windows.method(owner, name, addr) for name, addr in zip(METHODS, (0x4a350, 0x4a470), strict=True)
    ]

    rebuilt = set(symbols(library).values()) if library else None
    slices = images()
    assert set(slices) == {'x86_64', 'arm64'}
    for arch, image in slices.items():
        getter = image.one(f'<{TYPE}>::{METHODS[0]}')
        closure = f'<{TYPE}>::{METHODS[0]}::{{closure#0}}'
        signature, = (s for s in image.names if closure in s and 'SpecFromIterNested' in s)
        assert 'Map<std::collections::hash::map::Keys<u32, graphwarrust::graphwar_turn_manager::TurnHolder>' in signature
        assert image.one(signature) in {dst for _, dst in direct_calls(image, getter)}
        if rebuilt is not None and signature.replace('graphwarrust::', 'gw2_rebuild::') not in rebuilt:
            raise ValueError(f'{library}: missing the player-key collector for simultaneous turns')
        vm = MachMachine(image)
        mac_imports(vm)
        yield 'Mac ' + arch, vm, vm.arm, [image.one(f'<{TYPE}>::{name}') for name in METHODS]


def vector(vm, values):
    n = len(values)
    ptr = 4
    if n:
        ptr = vm.alloc(4 * n)
        vm.wr(ptr, struct.pack(f'<{n}I', *values))
    return struct.pack('<3Q', n, ptr, n)


def probe(linux, vm, arm, methods, order, current, roster):
    from entity_setup_platforms import buckets
    from manager_callbacks import seed_map
    from turn_initialization_oracle import returning

    data, out = vm.alloc(96), vm.alloc(24)
    vm.wr(data, vector(vm, order))
    vm.wq(data + 24, current)
    entries = {k: struct.pack('<II', k, 0) + vector(vm, values) + struct.pack('<Q', index)
               for k, (values, index) in roster.items()}
    seed_map(linux, vm, data + 40, 40, entries)
    keys = list(buckets(vm, data + 40, 40))
    result = []
    assert len(keys) == len(roster)
    for mode in (0, 1):
        vm.wq(data + 88, mode)
        initial = vm.rd(data, 96)
        for method in methods:
            vm.wr(out, b'\xaa' * 24)
            returning(vm, method, arm, out, data)
            assert vm.rd(data, 96) == initial
            cap, body, n = struct.unpack('<3Q', vm.rd(out, 24))
            assert n <= cap < 64, (cap, n)
            ids = list(struct.unpack(f'<{n}I', vm.rd(body, 4 * n))) if n else []
            result.append([cap, ids])
    return keys, result


def cases():
    yield [], 0, {}
    yield [32], 0, {}
    yield [], 0, {0xffffffff: ([44, 55], 1)}
    yield [2, 8], 1, {2: ([100], 0)}
    yield [1, 2], 0, {1: ([], 0), 2: ([], 0)}
    yield [3, 9, 5], 1, {3: ([0], 0), 9: ([], 0), 5: ([100, 0xffffffff], 1)}
    for count in (1, 2, 3, 4, 5, 7, 8, 9, 16, 17, 26):
        roster = {i: ([30 + i, 0xffffffff, 50 + i], i % 3) for i in range(count)}
        yield list(reversed(roster)), 0, roster
        yield list(roster), count - 1, {**roster, count - 1: ([], 0)}


def rows(library):
    from linux_oracle import LinuxOracle

    linux = LinuxOracle()
    baseline = None
    for name, vm, arm, methods in targets(library):
        actual = []
        for order, current, roster in cases():
            keys, result = probe(linux, vm, arm, methods, order, current, roster)
            entries = [[key, *roster[key]] for key in keys]
            results = [dict(players=p, soldiers=s) for p, s in (result[:2], result[2:])]
            actual.append(dict(state=dict(order=order, current=current, entries=entries), results=results))
        if baseline is None:
            baseline = actual
        assert baseline == actual, name
        print(name, len(actual), 'tables x 2 modes x 2 calls')
    return baseline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    parser.add_argument('--library', type=Path, help='Also check a local unstripped debug build')
    args = parser.parse_args()
    if not __debug__:
        parser.error('verification requires Python assertions')
    from addr_probe import Ctx, SO_DEFAULT
    from linux_oracle import ROOT, jsonl
    from turn_manager_oracle import Oracle

    validate(Ctx(SO_DEFAULT))
    jsonl(ROOT / 'fixtures/turn_lists_truth.jsonl', rows(args.library), args.write)
    # Call start_game directly. No claim that a lobby can start with this roster.
    openings = [Oracle().start_game([(4, 0), (7, 1)], [], [0] * 64, mode) for mode in (0, 1)]
    assert [r['steps'][0]['current'] for r in openings] == [[[4], []], [[], []]]
    jsonl(ROOT / 'fixtures/turn_empty_start_truth.jsonl', openings, args.write)


if __name__ == '__main__':
    main()
