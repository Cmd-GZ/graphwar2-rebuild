#!/usr/bin/env python3
"""Compare the original obstacle generator, supplying each ThreadRng window.

Run generate_terrain with a controlled module lookup. Intercept clear/add at
their entry and compare all position/radius bits and consumed words. Keep the
guest's normal distribution, conversions, count floor and sampling loop. All
platforms use host exp/log here, independently of their system math libraries.
"""
import argparse
import math
import re
import struct
import subprocess
from collections import Counter
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86

from linux_oracle import LinuxOracle, ROOT, jsonl
from macos_closures import direct_calls
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from normal_oracle import crate_tables
from windows_machine import WindowsMachine

OUT = ROOT / 'fixtures/scatter_truth.jsonl'
OBS = ('graphwar_obstacle_manager', 'GraphwarObstacleManager')
GEN = ('graphwar_level_generator', 'GraphwarLevelGenerator')
MAX = (1 << 64) - 1
HALF = 1 << 63


def linux_sites():
    import addr_probe
    ctx = addr_probe.Ctx(addr_probe.SO_DEFAULT)
    calls, rips, _ = ctx.index()
    assert ctx.rel[0x9bac98] == 0x3c2530 and 0x3c30c1 in rips[0x9bac98]
    assert (0x3f1e50, 0x298) in ctx.fde_ranges
    assert calls[0x3f1e50] == [0x466c80] and 0x3f1e50 not in ctx.rel.values()


def platforms(history):
    vm = LinuxOracle()
    assert vm.rq(0x9bb290) == 0x750180
    yield 'Linux', vm, 0x466c40, 0x46ebe0, 0x3f1e50, 0x3f19a0, 0x3f17a0, 0x750180, 0x4625b0
    vm = AndroidOracle()
    assert struct.unpack('<2d', vm.rd(0x1961f0, 16)) == (15, 7)
    assert struct.unpack('<2d', vm.rd(0x196980, 16)) == (2.6, 1.6)
    yield 'Android', vm, 0x3dc164, 0x4a4b68, 0x425d30, 0x425870, 0x425684, 0x6c7ff8, 0x43b9d4
    vm = WindowsMachine()
    b = vm.pe.image_base
    yield ('Windows', vm, vm.method(GEN, 'generate_terrain', 0xd7750), b + 0x52ec0,
           vm.method(OBS, 'generate_obstacles', 0x104170), vm.method(OBS, 'clear_obstacles', 0x103cc0),
           vm.method(OBS, 'add_obstacle', 0x103ac0), b + 0x4afc20, b + 0x49ba0)
    if history:
        from macos_history import load
        versions, _ = load()
    else:
        versions = {'2.0.60': images()}
    for version, slices in versions.items():
        for image in slices.values():
            def method(owner, name):
                return image.one('<graphwarrust::' + '::'.join(owner) + '>::' + name)
            terrain = method(GEN, 'generate_terrain')
            clear, add = (method(OBS, n) for n in ('clear_obstacles', 'add_obstacle'))
            calls = [dst for _, dst in direct_calls(image, terrain)]
            lookup = calls[0]
            generate = None
            if version in ('2.0.53', '2.0.54'):
                generate = method(OBS, 'generate_obstacles')
                assert calls[1] == generate
                calls = [dst for _, dst in direct_calls(image, generate)]
            else:
                calls = calls[1:]
            assert calls[0] == clear and calls.count(add) == 1
            thread, normal = calls[1:3]
            assert calls.count(thread) == 4 and calls.count(normal) == 2
            yield (f'macOS {image.arch} {version}', MachMachine(image), terrain, lookup, generate,
                   clear, add, thread, normal)


def cases():
    def file(filename):
        lines = (ROOT / 'fixtures' / filename).read_text().splitlines()
        return [line for line in lines if line and not line.startswith('#')]

    words = [int(s, 16) for s in file('levelgen_draws.txt')]
    observed = [struct.pack('<3d', *map(float, row.split())).hex() for row in file('levelgen_obstacles.txt')]
    assert len(words) == 120 and len(observed) == 13
    yield 'capture', 5, words[3:43], observed
    # Bucket 1. The three count draws truncate to -7, 0, 2, respectively.
    negative, zero, two = 0x1000000000000001, 0x3000000000000001, 0x4000000000000001
    yield 'negative', -9, [negative], []
    yield 'zero', 0, [zero], []
    yield 'floor', 3, [negative, negative, 0, MAX, HALF | 1, MAX, 0, two, HALF, HALF], None
    yield 'exact', 2, [two, HALF | 1, 0, HALF, HALF | 1, HALF, MAX], None
    yield 'tails', 0, [two, 0, HALF, HALF, MAX, HALF, MAX & ~255, HALF, HALF, 0, MAX], None
    yield 'wedge', 0, [two, 0xdc791fe80c0db6ff, 0x20198dc4738ca955, 0x364d97151d627019, 0, HALF,
                       HALF | 255, HALF, HALF, HALF], None


def math_hooks(vm):
    if isinstance(vm, WindowsMachine):
        off = vm.pe.image_base
        assert 'exp' in vm.text[off + 0x1375480] and 'log' in vm.text[off + 0x1375890]
        return {off + 0x1375480: math.exp, off + 0x1375890: math.log}
    if isinstance(vm, MachMachine):
        stubs = subprocess.check_output(['llvm-objdump', '--macho', '--indirect-symbols', '-'],
                                        input=vm.image.data).decode()
        stubs = stubs.split('(__TEXT,__stubs)')[1].split('Indirect symbols')[0]
        ops = {int(s, 16): getattr(math, n)
               for s, n in re.findall(r'^(0x\w+)\s+\d+\s+_(log|exp)$', stubs, re.M)}
        assert set(ops.values()) == {math.log, math.exp}
        return ops
    return {}  # LinuxOracle and AndroidOracle already supply these imports.


def run(name, vm, terrain, lookup, generate, clear, add, thread, normal):
    a64 = isinstance(vm, AndroidOracle) or getattr(vm, 'arm', False)
    win = isinstance(vm, WindowsMachine)
    if a64:
        first, second, fp = arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_D0
        result = first
    else:
        first, second = vm.ARGS[:2] if win else (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI)
        fp, result = x86.UC_X86_REG_XMM0, x86.UC_X86_REG_RAX
    maths = math_hooks(vm)
    registry, manager, rng = vm.alloc(96), vm.alloc(256), vm.alloc(512)
    vm.wr(registry, struct.pack('<QQ', 1, 1))
    vm.wr(manager, struct.pack('<3Q', 1, 1, 0))
    vm.wr(rng, struct.pack('<QQ', 1, 1))
    pos = rng + 0x110
    counts = Counter()

    def flush():
        if calls:
            used = vm.rq(pos)
            assert 0 < used <= 64 and used % 2 == 0
            calls[-1] = used // 2

    def observe(uc, pc, *_):
        nonlocal cleared
        a, b = uc.reg_read(first), uc.reg_read(second)
        if pc == lookup:
            assert vm.rq(a) == registry and vm.rq(manager) == 1
            vm.wq(manager, 2)
            uc.reg_write(result, manager)
        elif pc in maths:
            v, = struct.unpack('<d', struct.pack('<Q', uc.reg_read(fp) & MAX))
            uc.reg_write(fp, struct.unpack('<Q', struct.pack('<d', maths[pc](v)))[0])
        else:
            assert vm.rq(manager + 16) == MAX
            if pc == generate:
                assert a == manager + 24 and (b & 0xffffffff) == (minimum & 0xffffffff)
                counts['entry'] += 1
                return
            if pc == normal:
                assert vm.rq(b) == rng and vm.rq(rng) == 2
                if win or isinstance(vm, AndroidOracle):
                    assert struct.unpack('<2d', vm.rd(a, 16)) == ((15, 7) if not counts[normal] else (2.6, 1.6))
                counts[normal] += 1
                return
            assert vm.rq(rng) == 1
            if pc == thread:
                assert cleared
                flush()
                window = words[sum(calls):][:32]
                assert window, (name, case, calls)
                vm.wr(rng + 16, struct.pack('<' + 'Q' * len(window), *window).ljust(256, b'\0'))
                vm.wq(pos, 0)
                vm.wq(rng, 2)
                uc.reg_write(result, rng)
                calls.append(0)
            elif pc == clear:
                assert a == manager + 24 and not cleared and not calls
                cleared = True
            elif pc == add:
                assert a == manager + 24 and cleared and len(calls) == 4 + 3 * len(circles)
                radius = x86.UC_X86_REG_XMM2 if win else fp
                circles.append((vm.rd(b, 16) + struct.pack('<Q', uc.reg_read(radius) & MAX)).hex())
            else:
                raise AssertionError(hex(pc))
        if a64:
            uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)
            uc.reg_write(x86.UC_X86_REG_RIP, vm.rq(sp))

    for pc in (lookup, generate, clear, thread, normal, add, *maths):
        if pc:
            vm.uc.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)
    rows = []
    for case, minimum, words, expected in cases():
        calls, circles, cleared = [], [], False
        counts.clear()
        vm.wq(registry + 8, 2)
        vm.invoke(terrain, registry, minimum & 0xffffffff)
        flush()
        assert vm.rq(registry + 8) == vm.rq(manager) == vm.rq(rng) == 1 and vm.rq(manager + 16) == 0
        assert counts['entry'] == int(generate is not None)
        assert cleared and counts[normal] == 1 + len(circles)
        assert sum(calls) == len(words) and len(calls) == 1 + 3 * len(circles), (name, case, calls)
        assert expected is None or expected == circles, (name, case, circles[:1], expected[:1])
        rows.append(dict(case=case, minimum=minimum, words=words, draws=calls, circles=circles))
    print(name, len(rows), 'streams, captured 13 circles,', 'standalone' if generate else 'in terrain', flush=True)
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--history', action='store_true')
    modes = ap.add_mutually_exclusive_group(required=True)
    modes.add_argument('--write', action='store_true')
    modes.add_argument('--check', action='store_true')
    args = ap.parse_args()
    linux_sites()
    systems = platforms(args.history)
    tables = crate_tables().values()
    rows = None
    for system in systems:
        vm = system[1]
        if isinstance(vm, AndroidOracle):
            data = Path(vm.so).read_bytes()
        elif isinstance(vm, WindowsMachine):
            data = vm.pe.data
        elif isinstance(vm, MachMachine):
            data = vm.image.data
        else:
            data = vm.data
        assert all(data.count(table) == 1 for table in tables), system[0]
        if rows is None:
            rows = run(*system)
            continue
        for actual, expected in zip(run(*system), rows, strict=True):
            assert actual == expected, (system[0], actual, expected)
    jsonl(OUT, rows, args.write)


if __name__ == '__main__':
    main()
