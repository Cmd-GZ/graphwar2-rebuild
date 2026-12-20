#!/usr/bin/env python3
"""Replay one continuous stream of mutations. Trace both inserted tokens and removed ranges on Linux."""
import argparse
from collections import Counter
import math
import struct

from unicorn import UC_HOOK_CODE, arm64_const as arm
from unicorn.x86_const import (UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX,
                               UC_X86_REG_RBX as BX, UC_X86_REG_RSP as SP)

from crossarch_emu import MAGIC
from function_creation import (OWNER, AndroidOracle, MachMachine, SEEDS, Stream, WindowsMachine,
                               attach, check_returned, cursor, direct_calls, images, mac_imports, vector)
from linux_oracle import ROOT, jsonl
from mutation_sites import check_types, validate

OUT = ROOT / 'fixtures/function_mutation_truth.jsonl'
METHOD = 'mutate_function'
CREATE = 'create_random_region'
OWNER_NAME = '<graphwarrust::math_function::FunctionRandomizer>::'


def cases():
    # Several sizes straddle the region limit or leave room for exactly one insertion.
    parents = [[], [0], [1], [17], [3, 0, 1], [3, 17, 17], [3, 12, 0, 17], [2, 3, 4]]
    parents += [[12] * (n - 1) + [0] for n in (2, 4, 5, 9, 18, 19, 20, 21)]
    for i in range(6):
        for j, tags in enumerate(parents):
            mode = (j + i) % 2
            yield mode, tags, len(tags) + (0, 1, 6)[i // 2]
    # Include non-allocating cuts in long inputs and both sides of the Y insertion.
    for i in range(8):
        for n in (0, 19, 20, 21):
            tags = [14] * (n - 1) + [1] if n else []
            yield 1, tags, n + i % 4


def exercise(vm, mutate, rng, core, heap=None, observer=None):
    win = isinstance(vm, WindowsMachine)
    dst, src, this = vm.alloc(24), vm.alloc(24), vm.alloc(8)
    for mode, tags, cap in cases():
        data = b''.join(struct.pack('<Qd', tag, k + 1.25) for k, tag in enumerate(tags))
        size = cap * 16
        ptr = vm.alloc(size) if cap else 8
        if cap:
            vm.wr(ptr, data + bytes(size - len(data)))
            if heap is not None:
                heap[ptr] = (size, 8) if win else size
        vm.wq(this, mode)
        vm.wr(src, struct.pack('<3Q', cap, ptr, len(tags)))
        row = dict(mode=mode, parent=vector(vm, src), capacity=cap)
        if observer:
            observer.start(row, src)
        if isinstance(vm, AndroidOracle):
            vm.call(mutate, (this, src), sret=dst, max_steps=1_000_000)
            assert vm.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC
        elif isinstance(vm, MachMachine) and vm.arm:
            vm.uc.reg_write(arm.UC_ARM64_REG_X8, dst)
            vm.invoke(mutate, this, src)
        else:
            vm.invoke(mutate, dst, this, src)
        row.update(tokens=vector(vm, dst), result_cap=vm.rq(dst), words=cursor(vm, rng, core))
        if observer:
            observer.finish(row)
        if win:
            check_returned(vm, heap, dst)
        elif heap is not None:
            if vm.rq(dst):
                assert heap.pop(vm.rq(dst + 8)) == vm.rq(dst) * 16
            assert not heap
        yield row


def compare(label, rows, truth):
    for i, (actual, want) in enumerate(zip(rows, truth, strict=True)):
        assert actual == {k: want[k] for k in actual}, (label, i, actual, want)
    print(label, 'matched', len(truth), 'calls,', truth[-1]['words'], 'words')


def platforms(truth, library):
    vm = AndroidOracle()
    mac = images()
    check_types(vm, mac, library)
    compare('Android', exercise(vm, 0x4475fc, *attach(vm, 0x6c7ff8, True, SEEDS[0])), truth)
    vm = WindowsMachine()
    mutate = vm.method(OWNER, METHOD, 0x2f820)
    compare('Windows', exercise(vm, mutate, *attach(vm, vm.pe.image_base + 0x4afc20, False, SEEDS[0]),
                                vm.memory_imports()), truth)
    for image in mac.values():
        mutate = image.one(OWNER_NAME + METHOD)
        thread = next(direct_calls(image, image.one(OWNER_NAME + CREATE)))[1]
        vm = MachMachine(image)
        heap = mac_imports(vm, unary_math={'_exp': math.exp, '_log': math.log})
        compare('macOS ' + image.arch, exercise(vm, mutate, *attach(
            vm, thread, image.arch == 'arm64', SEEDS[0]), heap), truth)


class Trace:
    """Inspect move order and the owner of both buffers, without replacing the allocator."""
    moves = {0x4ee9d5: 3, 0x4eeaac: 7, 0x4eeaeb: 6}
    collect = [0x4ee5c9, 0x3c7630, 0x4ee5ce]
    insert = {'0': [0x4ee8df, 0x4ee911], '1': [0x4eec5d, 0x4eec92]}

    def __init__(self, vm):
        self.vm = vm
        self.count = Counter()
        for pc in [0x4ee475, *self.collect, 0x4ee5ec, 0x4ee61d, 0x4ee720, *self.insert['0'], *self.insert['1'], *self.moves]:
            vm.uc.hook_add(UC_HOOK_CODE, self.see, begin=pc, end=pc)

    def start(self, row, src):
        self.row = row
        self.events = []
        self.before = row['parent'].split()
        self.payload = self.vm.rq(src + 8)

    def see(self, uc, pc, *_):
        vm, row = self.vm, self.row
        di, si, dx, bx, sp = map(uc.reg_read, (DI, SI, DX, BX, SP))
        if pc == 0x4ee475:
            row.update(region=vector(vm, sp + 24), region_cap=vm.rq(sp + 24))
            return
        self.events.append(pc)
        if pc == 0x4ee5c9:
            lo, hi, parent, end, tail, data, start, cap, stop = struct.unpack('<9Q', vm.rd(si, 72))
            first = vm.rq(parent + 16)
            assert vm.rq(parent + 8) == self.payload and vm.rq(parent) == row['capacity']
            assert 0 <= first <= end < len(self.before) == end + tail
            assert (lo, hi) == (self.payload + 16 * first, self.payload + 16 * end)
            assert data == start == vm.rq(sp + 32) and cap == vm.rq(sp + 24)
            replacement = vector(vm, sp + 24).split()
            assert stop == start + len(replacement) * 16
            if len(self.before) >= 20:
                assert not replacement and not cap
            self.spliced = self.before[:first] + replacement + self.before[end:]
            self.deleted = self.before[first:end]
            self.owner = parent
            self.result = di
            self.end = hi
            row.update(cut=[first, end])
        elif pc == 0x3c7630:
            assert vm.rq(di) == vm.rq(di + 8) == self.end
            assert vm.rq(di + 16) == self.owner
        elif pc == 0x4ee5ce:
            assert vector(vm, self.result).split() == self.deleted
            assert vector(vm, self.owner).split() == self.spliced
            assert bool(vm.rq(self.result)) == bool(self.deleted)
            self.free = vm.rq(self.result + 8), vm.rq(self.result) * 16, 8
            row.update(removed_cap=vm.rq(self.result))
        elif pc == 0x4ee5ec:
            assert self.free == (di, si, dx) and si and di != vm.rq(self.owner + 8)
        elif pc == 0x4ee61d:
            assert vector(vm, dx).split() == (self.spliced if self.before else row['region'].split())
        elif pc == 0x4ee720:
            assert vm.rq(si + 8) == self.payload and vector(vm, si) == row['parent']
        elif pc in (0x4ee911, 0x4eec92):
            now = vector(vm, bx).split()
            assert now[self.index].startswith('17:') and self.before[self.index] in ('0', '1')
            assert now[:self.index] + now[self.index + 1:] == self.before
            self.intermediate = now
            row.update(insert_at=self.index, first_cap=vm.rq(bx))
        else:
            # Both insertions shift the tail one token right, starting at the same index.
            assert di == si + 16 and si + dx == vm.rq(bx + 8) + vm.rq(bx + 16) * 16
            if pc in (0x4ee8df, 0x4eec5d):
                assert vector(vm, bx) == row['parent']
                self.index = len(self.before) - dx // 16
            else:
                assert vector(vm, bx).split() == self.intermediate
                assert si == vm.rq(bx + 8) + self.index * 16

    def finish(self, row):
        if 'cut' in row:
            assert ('region' in row) == (len(self.before) < 20)
            assert self.events == self.collect + ([0x4ee5ec] if self.deleted else []) + [0x4ee61d]
            branch = 'delete' if self.deleted else 'empty_range'
        elif 'insert_at' in row:
            assert self.events[:-1] == [0x4ee720] + self.insert[self.before[self.index]]
            op = self.moves[self.events[-1]]
            self.intermediate.insert(self.index, str(op))
            assert row['tokens'].split() == self.intermediate
            branch = 'insert_' + str(op)
        elif not self.before and self.events == [0x4ee61d]:
            branch = 'empty_parent'
        else:
            assert self.events == [0x4ee720]
            branch = 'constant' if any(t.startswith('17:') for t in self.before) else 'no_leaf'
        row['branch'] = branch
        self.count[branch] += 1


def main():
    from addr_probe import Ctx, SO_DEFAULT
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    parser.add_argument('--library', help='Also check the unstripped development library')
    args = parser.parse_args()
    validate(Ctx(SO_DEFAULT))
    linux = Stream()
    trace = Trace(linux)
    rows = list(exercise(linux, 0x4ee3a0, linux.rc, linux.rc + 0x120, observer=trace))
    assert linux.reads == [[0, 0], [32, 32]]
    assert trace.count == dict(delete=22, empty_range=29, empty_parent=5,
                               insert_3=26, insert_6=12, insert_7=12, constant=10, no_leaf=12)
    print('Linux', dict(sorted(trace.count.items())))
    platforms(rows, args.library)
    jsonl(OUT, rows, args.write)


if __name__ == '__main__':
    main()
