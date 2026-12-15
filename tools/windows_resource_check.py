#!/usr/bin/env python3
"""Check the named Windows constructors and texture methods against the ELF traces."""
import argparse
import json
import re
import struct

from linux_oracle import ROOT
from resource_oracle import setup_record, texture_records
from windows_machine import WindowsMachine


def constructors(rows):
    vm = WindowsMachine()
    vm.memory_imports()
    methods = {}
    for va, names in vm.text.items():
        for name in names:
            m = re.fullmatch(r'_ZN12graphwarrust23graphwar_texture_loader21GraphwarTextureLoader'
                             r'\d+([a-z_]+)17h[0-9a-f]+E', name)
            if m:
                assert m[1] not in methods
                methods[m[1]] = va
    assert len(methods) == 18
    for addr, symbol in (
        (0x1800da760, 'IControl$GT$4init'), (0x1800e2700, 'thread_local'),
        (0x1800b8cf0, 'save_load4load'), (0x18016e080, 'save_load4load'),
        (0x180160e10, 'RawGd'), (0x18135f6b0, 'unwrap_failed'),
    ):
        assert any(symbol in n for n in vm.text[addr]), hex(addr)
    paths = []
    tls = vm.alloc(16)
    base = vm.alloc(24)
    vm.wr(base, struct.pack('<3Q', 31, 32, 33))
    vm.hook(0x1800e2700, lambda *_: tls)

    def record(ptr, size, *_):
        assert 0 < size <= 128
        paths.append(vm.rd(ptr, size).decode())
        return 0x1000 + len(paths), 0x2000 + len(paths)

    for pc in (0x1800b8cf0, 0x18016e080):
        vm.hook(pc, record)
    for ctor, slots in ((0x1800da760, 2), (methods['new'], 12)):
        obj = vm.alloc(0x300)
        paths.clear()
        vm.wr(obj, b'\xa5' * 0x300)
        vm.wr(tls, struct.pack('<2Q', 12345, 45678))
        assert vm.invoke(ctor, obj, base)[0] == obj
        assert vm.rq(tls) == 12345 + slots
        if slots == 2:
            assert setup_record(vm, obj, paths, 12345) == rows[0]
        else:
            assert texture_records(vm, obj, paths, 12345) == rows[1:]
    return vm, obj, methods


class UnwrapFailed(Exception):
    pass


def getters(vm, obj, methods, rows):
    def clone(ptr, *_):
        return vm.rq(ptr), vm.rq(ptr + 8)

    def fail(*_):
        raise UnwrapFailed

    vm.hook(0x180160e10, clone)
    vm.hook(0x18135f6b0, fail)
    out, buf = vm.alloc(24), vm.alloc(128)
    # Shape-only empty control: no bucket can be read with items == 0.
    empty = vm.alloc(0x2a0)
    vm.wr(empty, vm.rd(obj, 0x2a0))
    for off in range(0, 0x240, 48):
        vm.wq(empty + off + 24, 0)

    tags = {(row['offset'], row['key']): (0x1001 + i, 0x2001 + i)
            for i, row in enumerate(rows)}
    assert len(tags) == len(rows)
    count = 0
    checked = {'new'}

    def optional(name, table, offset, key, *args):
        nonlocal count
        vm.wr(out, b'\xa5' * 24)
        method = 'get_' + name + '_texture'
        checked.add(method)
        assert vm.invoke(methods[method], out, table, *args)[0] == out
        value = tags.get((offset, key)) if table == obj else None
        if value is None:
            assert vm.rq(out) == 0, (name, key)
        else:
            assert vm.rd(out, 24) == struct.pack('<3Q', 1, *value), (name, key)
        count += 1

    def direct(name, table, offset, key, *args):
        nonlocal count
        method = 'get_' + name + '_texture'
        checked.add(method)
        assert vm.invoke(methods[method], table, *args) == tags[offset, key], (name, key)
        count += 1

    probes = {r['key'] for r in rows if isinstance(r['key'], str)}
    probes.update(('', 'no_hat ', 'No_hat', '未登记', 'blue\0'))
    for offset, name in ((0x150, 'skin'), (0x180, 'face'), (0x1b0, 'hat')):
        for value in sorted(probes):
            data = value.encode()
            vm.wr(buf, data + b'\xff')
            optional(name, obj, offset, value, buf, len(data))
        optional(name, empty, offset, value, buf, len(data))
    for name, off, size in (
        ('axis_mode', 0, 4), ('function_mode', 0x30, 2), ('turn_mode', 0x60, 2),
        ('time_mode', 0x90, 6), ('view_function', 0xc0, 2), ('names_button', 0xf0, 2),
        ('mute_button', 0x120, 2),
    ):
        for key in range(size):
            vm.wq(buf, key)
            optional(name, obj, off, key, buf)
            optional(name, empty, off, key, buf)
    for rank in (*range(24), 0xffffffff):
        optional('rank', obj, 0x1e0, rank, rank)
    optional('rank', empty, 0x1e0, 1, 1)
    for state in range(3):
        direct('chat', obj, 0x210, state, state)
    for off, name in ((0x240, 'play_option'), (0x250, 'pause_option'),
                      (0x280, 'empty'), (0x290, 'empty_set')):
        direct(name, obj, off, None)
    for locked in (0, 1):
        direct('lock_option', obj, 0x260 if locked else 0x270, None, locked)
    try:
        direct('chat', empty, 0x210, 0, 0)
    except UnwrapFailed:
        count += 1
    else:
        raise AssertionError('empty chat table should reach Option::unwrap_failed')
    assert checked == methods.keys()
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.parse_args()
    rows = list(map(json.loads, (ROOT / 'fixtures/resource_truth.jsonl').read_text().splitlines()))
    vm, obj, methods = constructors(rows)
    calls = getters(vm, obj, methods, rows[1:])
    print(f'Windows: setup init, {len(methods)} named texture methods, {calls} getter calls')


if __name__ == '__main__':
    main()
