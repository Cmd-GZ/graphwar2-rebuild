#!/usr/bin/env python3
"""Exercise the supplied Windows PE's appearance queries after real setter calls.

The ELF's hash_one seeds the tables. The PE must be able to read and modify
them through its own hash_one, including a valid None rank and an empty hat.
"""
from collections import Counter
import json
import struct

from appearance_sync import COLOR, GRAPHICS, RANK, KINDS, MAX, OUT, Probe
from linux_oracle import LinuxOracle
from manager_callbacks import seed_map
from windows_pe_check import IMAGE_BASE as B
from windows_machine import WindowsMachine

NAME = 'GraphwarNameManager'
LOCAL = 'GraphwarLocalPlayerManager'
METHODS = {
    GRAPHICS: ('graphics', {
        'set_skin_graphics': 0x102aa0, 'set_face_graphics': 0x102990, 'set_hat_graphics': 0x1026c0,
        'get_skin_graphics': 0x1028b0, 'get_face_graphics': 0x1027d0, 'get_hat_graphics': 0x1025e0,
        'send_all_info_events': 0x102bb0, 'handle_entity_removed_event': 0x103050,
    }),
    RANK: ('rank', {
        'set_rank': 0x11c640, 'get_rank': 0x11c560,
        'send_all_info_events': 0x11c240, 'handle_entity_removed_event': 0x11c350,
    }),
    COLOR: ('color', {
        'set_color': 0x4d400, 'get_color': 0x4d320,
        'send_all_info_events': 0x4d000, 'handle_entity_removed_event': 0x4d110,
    }),
    NAME: ('name', {
        'set_name': 0x1739a0, 'get_name': 0x1738c0,
        'send_all_info_events': 0x173560, 'handle_entity_removed_event': 0x173690,
    }),
    LOCAL: ('local_player', {
        'is_local_player': 0x136620, 'handle_entity_removed_event': 0x136cc0,
    }),
}


def methods(vm, owner):
    key, offsets = METHODS[owner]
    return {name: vm.method((f'graphwar_{key}_manager', owner), name, rva)
            for name, rva in offsets.items()}


class Direct(Probe):
    def __init__(self, linux, vm, owner, allocations):
        self.methods = methods(vm, owner)
        pair = {'send': self.methods['send_all_info_events'],
                'remove': self.methods['handle_entity_removed_event']}
        super().__init__(linux, vm, owner, pair, self.methods, allocations)
        # These are method entries. The ELF and Mach-O probes enter the closure.
        self.env = self.rc + 24
        if owner == NAME:
            seed_map(linux, vm, self.tables[0], 32, {})

    def input_string(self, text):
        cap, ptr = super().input_string(text)
        self.allocated[ptr] = (cap, 1)
        return cap, ptr

    def read(self, name, *args):
        return self.vm.invoke(self.methods[name], self.env, *args)


def slot_map(vm, table, stride):
    return {int.from_bytes(vm.rd(p, 4), 'little'): p
            for p in LinuxOracle.buckets(vm, table, stride)}


def appearance(linux, vm, allocations, counts):
    keys = (0, 3, 9, 17, 19, MAX)
    for line in OUT.read_text(encoding='utf-8').splitlines():
        row = json.loads(line)
        q = Direct(linux, vm, row['owner'], allocations)
        for step in row['steps']:
            assert q.step(step['op'], step['key'], step['value']) == step
            counts['steps'] += 1
            counts['events'] += len(step['emitted'])
            for i, table in enumerate(q.tables):
                slots = slot_map(vm, table, 32 if q.owner == GRAPHICS else 8)
                before = allocations.copy()
                for k in keys:
                    p = slots.get(k)
                    if q.owner == GRAPHICS:
                        address, _ = q.read(f'get_{KINDS[i]}_graphics', k)
                        assert address == (p + 8 if p else 0)
                    elif q.owner == COLOR:
                        address, _ = q.read('get_color', k)
                        assert address == (p + 4 if p else 0)
                    else:
                        flag, payload = q.read('get_rank', k)
                        assert flag == int(p is not None)
                        if p:
                            assert payload == int.from_bytes(vm.rd(p + 4, 4), 'little')
                    counts[q.owner, bool(p)] += 1
                assert allocations == before and vm.rq(q.q + 48) == 0


def colliding_keys(vm):
    # Include two different IDs with the same first bucket and control byte.
    seed, key = vm.alloc(16), vm.alloc(4)
    vm.wr(seed, struct.pack('<2Q', 11, 22))
    seen = {}
    for k in range(1, 4098):
        vm.wr(key, struct.pack('<I', k))
        h, _ = vm.invoke(B + 0x664f0, seed, key)
        index = h & 31, h >> 57
        if index in seen:
            return seen[index], k
        seen[index] = k
    raise AssertionError('no matching keys')


def names(linux, vm, allocations, counts):
    q = Direct(linux, vm, NAME, allocations)
    output = vm.alloc(24)
    a, b = colliding_keys(vm)
    print('same bucket and hash tag', a, b)
    expected = {}
    for key, text in [(0, ''), (a, 'Ada'), (b, '测试\0🙂'), (MAX, 'É'),
                      (a, 'New'), (b, None), (a, None), (MAX, None), (0, None)]:
        if text is None:
            assert not q.step('remove', key)['emitted']
            del expected[key]
        else:
            raw = expected[key] = text.encode()
            cap, source = q.input_string(raw)
            q.read('set_name', key, q.event)
            assert vm.rq(q.q + 48) == 1
            tag, length, ptr, n, owner = struct.unpack('<4QI', vm.rd(q.buf + q.head * 72, 36))
            assert (tag, length, ptr, n, owner) == ((1 << 63) + 60, cap, source, len(raw), key)
            vm.wq(q.q + 48, 0)
        slots = slot_map(vm, q.tables[0], 32)
        assert slots.keys() == expected.keys()
        for k in (0, a, b, MAX):
            before = allocations.copy()
            result, _ = vm.invoke(q.methods['get_name'], output, q.env, k)
            assert result == output
            if k not in expected:
                assert vm.rq(output) == 1 << 63
            else:
                value = expected[k]
                cap, ptr, length = struct.unpack('<3Q', vm.rd(output, 24))
                assert cap == length == len(value)
                if value:
                    assert ptr != vm.rq(slots[k] + 16)
                    assert vm.rd(ptr, length) == value
                    assert allocations.pop(ptr) == (length, 1)
                else:
                    assert ptr == 1
            assert allocations == before and vm.rq(q.q + 48) == 0
            counts[NAME, k in expected] += 1


def local(vm, counts):
    entry = methods(vm, LOCAL)
    obj, items, event = vm.alloc(64), vm.alloc(20), vm.alloc(72)
    ids = [17, 0, 17, MAX, 17]
    vm.wr(items, struct.pack('<5I', *ids))
    vm.wr(obj, struct.pack('<3Q', 5, items, 5))
    for removed in (None, 19, 17, MAX, 0):
        if removed is not None:
            vm.wr(event, struct.pack('<QI', (1 << 63) + 14, removed))
            vm.invoke(entry['handle_entity_removed_event'], obj, event)
            ids = [k for k in ids if k != removed]
        assert vm.rq(obj + 16) == len(ids)
        assert vm.rd(items, len(ids) * 4) == struct.pack(f'<{len(ids)}I', *ids)
        for k in (0, 17, 19, MAX):
            value, _ = vm.invoke(entry['is_local_player'], obj, k)
            assert value & 255 == int(k in ids)
            counts[LOCAL, k in ids] += 1


def main():
    linux, vm = LinuxOracle(), WindowsMachine()
    allocations, counts = vm.memory_imports(), Counter()
    appearance(linux, vm, allocations, counts)
    names(linux, vm, allocations, counts)
    local(vm, counts)
    for owner in METHODS:
        hit, miss = counts[owner, True], counts[owner, False]
        assert hit and miss
        print(f'{owner}: {hit} present, {miss} missing')
    print(counts['steps'], 'appearance steps,', counts['events'], 'events')


if __name__ == '__main__':
    main()
