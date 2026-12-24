#!/usr/bin/env python3
"""Run all add/get/get_module_wk monomorphizations on both 2.0.60 ELFs.

The Rust address table is an index to probe, not the source of expected
returns. No module functions are intercepted. Only the HashMap seeds and
opaque, non-final Rc allocations are supplied by this driver.
"""
import hashlib
import re
import struct

from crossarch_emu import A64, MAGIC, a64c
from linux_oracle import LinuxOracle, ROOT, REPO_ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/module_container_truth.jsonl'
ANDROID = '8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df'


def _require(cond, msg=''):
    if not cond:
        raise AssertionError(msg)


def targets(arch):
    source = (ROOT / 'scaffold/re_meta/graphwar_module_container.rs').read_text()
    entries = source.split('pub const MODULES:', 1)[1].split('];', 1)[0].split('ModuleEntry {')[1:]
    _require(len(entries) == 25)
    for entry in entries:
        name = re.search(r'name:\s*"(\w+)"', entry)[1]
        size = int(re.search(r'size:\s*(\d+)', entry)[1])
        slots = re.search(arch + r':\s*Slots\s*\{([^}]+)', entry)[1]
        yield name, size, *(int(re.search(field + r':\s*(\w+)', slots)[1], 0)
                             for field in ('add', 'get', 'wk'))


class AndroidOracle(A64):
    def __init__(self):
        super().__init__()
        if hashlib.sha256(self.data).hexdigest() != ANDROID:
            raise ValueError('unexpected Android build')

    def invoke(self, addr, *args):
        result = self.call(addr, args, max_steps=1000000)
        _require(self.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC)
        return result

    def module_container(self):
        empty = self.alloc(32)
        self.wr(empty, b'\xff' * 32)
        rc = self.rc(48)
        self.wr(rc + 24, struct.pack('<6Q', empty, 0, 0, 0, 12345, 67890))
        return rc

    rc = LinuxOracle.rc
    add_module = LinuxOracle.add_module
    buckets = LinuxOracle.buckets


def check(arch, emu):
    wrappers = {'GraphwarTickHandler': 0x516450, 'GraphwarGameRecorder': 0x5164b0} if arch == 'x86' else {}
    return exercise(arch, emu, list(targets(arch)), wrappers)


def exercise(arch, emu, table, wrappers):
    _require([len({row[i] for row in table if row[i]}) for i in (2, 3, 4)] == [25, 23, 20])
    rc = emu.module_container()
    client = emu.alloc(72)
    emu.wq(client + 64, rc)
    _require(set(wrappers).issubset(name for name, *_ in table))
    weak = emu.alloc(8)
    emu.wq(weak, rc)
    dead = emu.rc(48)
    emu.wq(dead, 0)
    expired = emu.alloc(8)
    emu.wq(expired, dead)
    sentinel = emu.alloc(8)
    emu.wq(sentinel, (1 << 64) - 1)
    pointers, replaced = {}, {}
    for name, size, add, get, wk in table:
        if get:
            _require(emu.invoke(get, rc + 24) == 0)
        if wk:
            for h in (weak, expired, sentinel):
                _require(emu.invoke(wk, h) == 0)
        # Mach-O supplies names and entry addresses independently. Read actual
        # sizes from installed vtables below, reserving unused payload space here.
        first = emu.rc(size or 4096)
        emu.add_module(rc, add, first)
        value = pointers[name] = emu.rc(size or 4096)
        emu.add_module(rc, add, value)
        replaced[name] = emu.rq(first) - 9
        _require(replaced[name] == -1 and emu.rq(first + 8) == 1, name)
        _require(emu.rq(rc + 48) == len(pointers), name)
    slots = {emu.rq(slot + 16): slot for slot in emu.buckets(rc + 24, 32)}
    _require(set(slots) == set(pointers.values()))

    # Force Any::downcast to fail without changing the matching key or
    # module pointer. The other vtable's type_id takes no data-dependent path.
    vtables = {name: emu.rq(slots[p] + 24) for name, p in pointers.items()}
    _require(len(set(vtables.values())) == len(table))
    rows = []
    for i, (name, size, add, get, wk) in enumerate(table):
        value = pointers[name]
        observed = emu.rq(vtables[name] + 8) - 8
        if size is not None:
            _require(observed == size, name)
        _require(0 < observed <= 4096)
        other = vtables[table[i - 1][0]]
        field = slots[value] + 24
        row = dict(module=name, size=observed, replaced_delta=replaced[name])
        for key, entry, arg in [('get', get, rc + 24), ('wk', wk, weak)]:
            if not entry:
                continue
            emu.wq(field, other)
            _require(emu.invoke(entry, arg) == 0 and emu.rq(value) == 9, name)
            emu.wq(field, vtables[name])
            _require(emu.invoke(entry, arg) == value, name)
            counts = [emu.rq(value) - 9, emu.rq(value + 8) - 1]
            _require(counts == [1, 0], (arch, name, counts))
            _require([emu.rq(rc + j) for j in (0, 8, 16)] == [8, 1, 0])
            emu.wq(value, 9)  # release returned Rc
            row[key] = counts
        if name in wrappers:
            # A client returns the very same handle and releases the container
            # borrow before returning, even with an existing shared borrow.
            for borrowed in (0, 2):
                emu.wq(rc + 16, borrowed)
                _require(emu.invoke(wrappers[name], client) == value, name)
                _require([emu.rq(value + j) for j in (0, 8, 16)] == [10, 1, 0])
                _require([emu.rq(rc + j) for j in (0, 8, 16)] == [8, 1, borrowed])
                emu.wq(value, 9)
            emu.wq(rc + 16, 0)
        rows.append(row)
    print(arch, '25 add/replace, 23 get, 20 wk: hits, misses and wrong downcasts passed')
    return rows


def main():
    write = fixture_mode(__doc__)
    linux = check('x86', LinuxOracle())
    android = check('arm64', AndroidOracle())
    _require(linux == android)
    jsonl(OUT, linux, write)


if __name__ == '__main__':
    main()
