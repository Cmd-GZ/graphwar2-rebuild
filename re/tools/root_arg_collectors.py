#!/usr/bin/env python3
"""Check the two native user_args collections, tail clones and returned strings on five targets."""
import argparse
import json
from pathlib import Path
import struct
import subprocess

from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from function_collectors import symbols
from linux_oracle import ROOT, jsonl
from macos_machine import MachMachine, mac_imports
from macos_symbols import images
from module_container_oracle import AndroidOracle
from root_args_oracle import Arguments, OUT as PARSER
from windows_machine import WindowsMachine

OUT = ROOT / 'fixtures/root_arg_collectors.jsonl'
NAME = '<graphwarrust::graphwar_root_node::GraphwarRootNode>::user_args'
# Function, env-args collector and its return, clone call, chain collector and its return.
SITES = {
    'linux': (0x3b5390, 0x3c0030, 0x3b53c4, 0x3b55f1, 0x3bfb50, 0x3b5513),
    'android': (0x3ab2bc, 0x3b39e8, 0x3ab2f4, 0x3ab4ac, 0x3b4b70, 0x3ab3e4),
    'windows': (0x1801d6a80, 0x180119640, 0x1801d6ab3, 0x1801d6cc1, 0x1801181c0, 0x1801d6bf3),
    'x86_64': (0x120ff0, 0xe2a10, 0x121026, 0x121100, 0xe8600, 0x121210),
    'arm64': (0x16515c, 0xa2140, 0x165194, 0x16534c, 0xa7004, 0x165284),
}
PREFIX = ('<alloc::vec::Vec<alloc::string::String> as alloc::vec::spec_from_iter_nested::'
          'SpecFromIterNested<alloc::string::String, ')
INPUT = PREFIX + 'std::env::Args>>::from_iter'
OUTPUT = (PREFIX + 'core::iter::adapters::chain::Chain<core::iter::sources::once::Once<alloc::string::String>, '
          'alloc::vec::into_iter::IntoIter<alloc::string::String>>>>::from_iter')


def setup(target, mac):
    start, first, _, _, second, _ = SITES[target]
    if target == 'windows':
        vm = WindowsMachine()
        vm.method(['graphwar_root_node', 'GraphwarRootNode'], 'user_args', start - vm.pe.image_base)
        for pc in (first, second):
            assert any('spec_from_iter_nested..SpecFromIterNested' in name for name in vm.text[pc])
        assert vm.text[0x181373fe0] == {'GetCommandLineW'}
        vm.memory_imports()
        line = vm.alloc(65536)
        vm.hook(0x181373fe0, lambda *_: line)

        def install(argv):
            data = (subprocess.list2cmdline(argv) + '\0').encode('utf-16le')
            assert len(data) <= 65536
            vm.wr(line, data)

        return vm, install
    if target == 'android':
        vm = AndroidOracle()
        names = symbols(vm.so)
        assert names[start].endswith('GraphwarRootNode::user_args')
        assert 'SpecFromIterNested' in names[first] == names[second]
        argc, argv_ptr = 0x8b6da0, 0x8b6da8
    elif target == 'linux':
        vm = Arguments([])
        argc, argv_ptr = 0x9c39a0, 0x9c39a8
    else:
        image = mac[target]
        assert (image.one(NAME), image.one(INPUT), image.one(OUTPUT)) == (start, first, second)
        vm = MachMachine(image, lse=True)
        argc, argv_ptr = vm.alloc(8), vm.alloc(8)
        mac_imports(vm, process_args=(argc, argv_ptr))

    def install(argv):
        vector = vm.alloc((len(argv) + 1) * 8)
        for i, arg in enumerate(argv):
            buf = arg.encode() + b'\0'
            assert len(buf) <= 1024 and b'\0' not in buf[:-1]
            ptr = vm.alloc(len(buf))
            vm.wr(ptr, buf)
            vm.wq(vector + 8 * i, ptr)
        vm.wq(vector + 8 * len(argv), 0)
        vm.wq(argc, len(argv))
        vm.wq(argv_ptr, vector)

    return vm, install


def cases():
    for line in PARSER.read_text().splitlines():
        row = json.loads(line)
        yield row['case'], row['argv'], row['user_args']
    for name, argv in [
        ('exe_only', ['Graph war']),
        ('separator_first', ['--', '--version']),
        ('empty_after_separator', ['exe', '--', '', '', 'last']),
        ('near_misses', ['exe', ' -', '---', ' --', '-- ', '—', '––']),
        ('mixed', ['路径/Graph war', '--', '--version', 'ø', '空 白', '🧮', '"1\\2"', '--', '']),
        ('quotes', ['app', '--headless', '--', 'a b\\', '\t', '"quoted"', 'a\\\\b', '--', 'END']),
        ('long_prefix', ['exe', *['ignored'] * 23, '--', '--help']),
        ('repeated', ['exe', '--', *['a', 'a', '--'] * 8]),
        ('case', ['exe', '--HELP', '--', '--HELP', '-v']),
    ]:
        args = argv[argv.index('--') + 1:] if '--' in argv else []
        yield name, argv, ['graphwar', *args]


def run(target, mac):
    vm, install = setup(target, mac)
    start, first, after_first, clone, second, after_second = SITES[target]
    a64 = target in ('arm64', 'android')
    dest, source = ((arm.UC_ARM64_REG_X8, arm.UC_ARM64_REG_X0) if a64 else
                    (x86.UC_X86_REG_RCX, x86.UC_X86_REG_RDX) if target == 'windows' else
                    (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI))

    def words(p, count=3):
        return struct.unpack(f'<{count}Q', vm.rd(p, count * 8))

    def check_string(p, arg):
        cap, ptr, length = words(p)
        data = arg.encode()
        assert length == len(data) <= cap and vm.rd(ptr, length) == data
        return ptr

    def watch(uc, pc, *_):
        if pc in (first, second):
            link = uc.reg_read(arm.UC_ARM64_REG_LR) if a64 else vm.rq(uc.reg_read(x86.UC_X86_REG_RSP))
            assert link == (after_first if pc == first else after_second)
        if pc == first:
            captured['input'] = uc.reg_read(dest)
        elif pc == after_first:
            cap, ptr, count = words(captured['input'])
            assert cap >= count == len(argv)
            captured['original'] = [check_string(ptr + 24*i, arg) for i, arg in enumerate(argv)]
            captured['first_clone'] = ptr + 24 * (len(argv) - len(tail))
        elif pc == clone:
            # Even equal and empty arguments pass through String::clone individually.
            assert uc.reg_read(source) == captured['first_clone'] + 24 * len(clones)
            clones.append(uc.reg_read(dest))
        else:
            assert pc == second and uc.reg_read(dest) == out
            it = uc.reg_read(source)
            once = check_string(it, 'graphwar')
            buf, current, cap, end = words(it + 24, 4)
            assert current == buf and cap == len(clones) == len(tail) and end == buf + 24 * cap
            copy = [check_string(buf + 24*i, arg) for i, arg in enumerate(tail)]
            for arg, ptr in zip(tail, copy, strict=True):
                if arg:
                    assert ptr not in captured['original']
            captured['moved'] = [once, *copy]

    for pc in (first, after_first, clone, second):
        vm.uc.hook_add(UC_HOOK_CODE, watch, begin=pc, end=pc)
    for name, argv, expected in cases():
        install(argv)
        out, clones, captured = vm.alloc(24), [], {}
        tail = expected[1:]
        vm.invoke(start, out)
        cap, ptr, count = words(out)
        assert count == cap == len(expected)
        assert [check_string(ptr + 24*i, arg) for i, arg in enumerate(expected)] == captured['moved']
        yield dict(case=name, argv=argv, cloned=len(clones), capacity=cap, user_args=expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    parser.add_argument('--library', type=Path)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError('enable Python assertions')
    if args.library:
        names = set(symbols(args.library).values())
        assert {INPUT, OUTPUT} <= names, f'missing argv collector in {args.library}'
    mac = images()
    baseline = None
    for name in SITES:
        rows = list(run(name, mac))
        print(name, len(rows), 'calls,', sum(r['cloned'] for r in rows), 'clones')
        if baseline is None:
            baseline = rows
        assert rows == baseline
    jsonl(OUT, baseline, args.write)


if __name__ == '__main__':
    main()
