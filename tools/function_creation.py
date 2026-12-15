#!/usr/bin/env python3
"""Execute both named Windows methods and compare the inlined call sequences.

The input is a synthetic, continuous ChaCha12 stream. Supply the thread handle
only. Leave refcounts, refill, sampling and the three token stages to the game.
The Rust fixture compares tag, constant bits and cumulative u32 consumption.
"""
import argparse
from collections import Counter
import json
import math
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from linux_oracle import ROOT, jsonl
from macos_closures import direct_calls
from macos_machine import MachMachine, mac_imports
from macos_symbols import images
from math_function_oracle import token
from module_container_oracle import AndroidOracle
from random_stream_oracle import SEEDS, Stream
from windows_machine import WindowsMachine

OUTPUT = ROOT / 'fixtures/function_creation_truth.jsonl'
OWNER = ('math_function', 'FunctionRandomizer')
CONVERTER = ('polish_notation_converter', 'PolishNotationConverter')
SEARCH = ('graphwar_function_evolutionator', 'GraphwarFunctionEvolutionator')
LOOPS = ('calculate_functions', 'calculate_functions_old')
STAGES = ('create_random_region', 'adjust_tokens', 'mutate_fine_tune')
MODES = [0, 1] * 256


def vector(vm, addr):
    cap, ptr, length = struct.unpack('<3Q', vm.rd(addr, 24))
    assert length <= cap and length < 4096
    return ' '.join(token(*struct.unpack('<QQ', vm.rd(ptr + i * 16, 16))) for i in range(length))


def attach(vm, thread, a64):
    """Match the different alignment of the RNG core after the buffer cursor."""
    rng = vm.alloc(0x168)
    vm.wr(rng, struct.pack('<2Q', 2, 1))
    vm.wq(rng + 0x110, 64)
    core = rng + (0x118 if a64 else 0x120)
    vm.wr(core, SEEDS[0] + struct.pack('<4Q', 0, 0, 65536, 65536))

    def acquire(uc, *_):
        vm.wq(rng, vm.rq(rng) + 1)
        if a64:
            uc.reg_write(arm.UC_ARM64_REG_X0, rng)
            uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            uc.reg_write(x86.UC_X86_REG_RAX, rng)
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)
            uc.reg_write(x86.UC_X86_REG_RIP, vm.rq(sp))

    vm.uc.hook_add(UC_HOOK_CODE, acquire, begin=thread, end=thread)
    return rng, core


def cursor(vm, rng, core):
    # The stream is short enough not to reach the reseed boundary.
    assert vm.rq(rng) == 2
    used = vm.rq(rng + 0x110)
    blocks = vm.rq(core + 32)
    assert 0 < used <= 64 and 0 < blocks < 1024 and blocks % 4 == 0
    assert vm.rq(core + 56) == 65536 - blocks * 64
    return (blocks - 4) * 16 + used


def check_sites(vm, methods, ranges, a64=False):
    """Only these three direct destinations. Their order in .text is not a runtime trace."""
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if a64 else Cs(CS_ARCH_X86, CS_MODE_64)
    for (start, size), n in zip(ranges, (4, 2), strict=True):
        targets = []
        for pc, length, op, arg in decoder.disasm_lite(vm.rd(start, size), start):
            if op == ('bl' if a64 else 'call') and arg.startswith(('#0x', '0x')):
                addr = int(arg.lstrip('#'), 16)
                if addr in methods:
                    targets.append(addr)
        assert pc + length == start + size
        assert targets == list(methods) * n, (hex(start), targets)


def parts(vm, methods, rng, core):
    first, second, last = methods
    dst = vm.alloc(3 * 24)
    for mode in MODES:
        stages = []
        for i, (pc, args) in enumerate(((first, (dst, mode)), (second, (dst + 24, mode, dst)),
                                       (last, (dst + 48, dst + 24)))):
            vm.invoke(pc, *args)
            stages.append((cursor(vm, rng, core), vector(vm, dst + i * 24)))
        yield stages


def check_parts(label, vm, methods, thread, a64, reference):
    rng, core = attach(vm, thread, a64)
    if isinstance(vm, MachMachine):
        mac_imports(vm, unary_math={'_exp': math.exp, '_log': math.log})
    for i, (actual, expected) in enumerate(zip(parts(vm, methods, rng, core), reference, strict=True)):
        assert actual == expected, (label, i, actual, expected)
    print(label, 'matched', len(reference), '× 3 stages')


def windows_random(vm, allocations, reference):
    entry = vm.method(OWNER, 'create_random_function', 0x307e0)
    first, second, last = [vm.method(OWNER, name, rva)
                           for name, rva in zip(STAGES, (0x30490, 0x2f580, 0x2fba0), strict=True)]
    loops = [vm.method(SEARCH, method, rva)
             for method, rva in zip(LOOPS, (0x137a50, 0x139660), strict=True)]
    check_sites(vm, (first, second, last), [(loops[0], loops[1] - loops[0]),
                                           (loops[1], 0x13b0f0 - 0x139660)])
    rng, core = attach(vm, vm.pe.image_base + 0x4afc20, False)
    mode_ptr, dst = vm.alloc(8), vm.alloc(24)
    calls, stages = [], []

    def observe(uc, pc, *_):
        # Read the vector before the next method consumes or reallocates it.
        a, b, c = (uc.reg_read(r) for r in vm.ARGS[:3])
        if pc == first:
            assert b == mode
        elif pc == second:
            assert b == mode
            stages.append((cursor(vm, rng, core), vector(vm, c)))
        else:
            assert a == dst
            stages.append((cursor(vm, rng, core), vector(vm, b)))
        calls.append(pc)

    for pc in (first, second, last):
        vm.uc.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)
    for i, (mode, expected) in enumerate(zip(MODES, reference, strict=True)):
        vm.wq(mode_ptr, mode)
        calls.clear()
        stages.clear()
        assert vm.invoke(entry, dst, mode_ptr)[0] == dst
        assert calls == [first, second, last]
        stages.append((cursor(vm, rng, core), vector(vm, dst)))
        assert stages == expected, (i, stages, expected)
        check_returned(vm, allocations, dst)
    print('Windows', hex(entry), 'matched', len(reference), '× 3 stages')


def check_returned(vm, allocations, dst):
    cap, ptr, n = struct.unpack('<3Q', vm.rd(dst, 24))
    assert n <= cap
    if cap:
        assert allocations.pop(ptr) == (cap * 16, 8)
    else:
        assert ptr == 8
    assert not allocations


def windows_polish(vm, allocations):
    entry = vm.method(CONVERTER, 'to_polish_notation', 0x546c0)
    recur = vm.method(CONVERTER, 'reorder_recursive', 0x543c0)
    calls = []

    def entered(uc, *_):
        addr, start, end = (uc.reg_read(r) for r in vm.ARGS[:3])
        if not calls:
            assert (start, end) == (0, n - 1)
            assert vector(vm, addr) == row['infix']
            assert vm.rd(addr + 24, 24) == struct.pack('<3Q', 0, 8, 0)
        calls.append((start, end))

    vm.uc.hook_add(UC_HOOK_CODE, entered, begin=recur, end=recur)
    src, dst = vm.alloc(24), vm.alloc(24)
    counts = Counter()
    for line in (ROOT / 'fixtures/math_function_truth.jsonl').read_text().splitlines():
        row = json.loads(line)
        if 'infix' not in row:
            continue
        tokens = []
        for field in row['infix'].split():
            tag, _, bits = field.partition(':')
            assert bool(bits) == (tag == '17')
            tokens.append(struct.pack('<QQ', int(tag), int(bits, 16) if bits else 0x5a5a5a5a5a5a5a5a))
        n = len(tokens)
        for cap in (n, n + 3):
            calls.clear()
            ptr = 8
            if cap:
                ptr = vm.alloc(cap * 16)
                allocations[ptr] = (cap * 16, 8)
                if tokens:
                    vm.wr(ptr, b''.join(tokens))
            vm.wr(src, struct.pack('<3Q', cap, ptr, n))
            assert vm.invoke(entry, dst, src)[0] == dst
            assert vector(vm, dst) == row['prefix'], row
            assert bool(calls) == bool(tokens) and ptr not in allocations
            check_returned(vm, allocations, dst)
            counts['nonempty' if n else 'empty'] += 1
    assert counts['empty'] and counts['nonempty']
    print('Windows', hex(entry), 'infix vectors', dict(counts))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    parser.add_argument('--history', action='store_true')
    args = parser.parse_args()
    linux = Stream()
    assert linux.rd(linux.rc + 0x120, 32) == SEEDS[0]
    methods = (0x4ef020, 0x4ee0e0, 0x4ee720)
    check_sites(linux, methods, [(0x51b440, 0x1c37), (0x51d080, 0x1b06)])
    reference = list(parts(linux, methods, linux.rc, linux.rc + 0x120))
    assert linux.reads == [[0, 0], [32, 32]]
    android = AndroidOracle()
    methods = (0x448160, 0x447390, 0x4478bc)
    check_sites(android, methods, [(0x412900, 0x14a0), (0x413da0, 0x13b8)], True)
    check_parts('Android', android, methods, 0x6c7ff8, True, reference)
    win = WindowsMachine()
    allocations = win.memory_imports()
    windows_polish(win, allocations)
    windows_random(win, allocations, reference)
    if args.history:
        from macos_history import load
        versions, _ = load()
    else:
        versions = {'2.0.60': images()}
    for version, slices in versions.items():
        for image in slices.values():
            methods = [image.one('<graphwarrust::math_function::FunctionRandomizer>::' + n) for n in STAGES]
            for method, count in zip(LOOPS, (4, 2), strict=True):
                loop = image.one('<graphwarrust::' + '::'.join(SEARCH) + '>::' + method)
                assert [t for _, t in direct_calls(image, loop) if t in methods] == methods * count
            dests = [t for _, t in direct_calls(image, methods[0])]
            assert dests.count(dests[0]) == 3
            check_parts(f'{version} {image.arch}', MachMachine(image), methods, dests[0],
                        image.arch == 'arm64', reference)

    # Retain the final result and draw count. Check both intermediates above.
    rows = [dict(mode=mode, words=last[0], tokens=last[1])
            for mode, (_, _, last) in zip(MODES, reference, strict=True)]
    print('Linux', rows[-1]['words'], 'words, empty regions', sum(not r[0][1] for r in reference))
    jsonl(OUTPUT, rows, args.write)


if __name__ == '__main__':
    main()
