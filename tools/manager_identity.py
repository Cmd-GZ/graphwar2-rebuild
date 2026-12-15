#!/usr/bin/env python3
"""Check creation, explicit IDs and owner lookups in the supplied 2.0.60 PE.

Start each map with a valid, empty 32-bucket layout. Execute the original
insertion and event queue code. Inspect only initialized fields. Iterator
state cannot distinguish keys() from iter(). See docs/06-verification.md.
"""
import struct
from collections import Counter

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from manager_callbacks import seed_map
from windows_machine import WindowsMachine
from windows_pe_check import DEFAULT_DLL, IMAGE_BASE
from win_names import PE

OUT = ROOT / 'fixtures/manager_identity_truth.jsonl'
MAX = (1 << 32) - 1
HIGH = 1 << 63
METHODS = {
    'player': {
        'get_player_connection_id': 0x11c560, 'add_player': 0x11c710,
        'add_new_player': 0x11c790, 'get_all_players': 0x11c820, 'get_num_players': 0x11c860,
        'get_leader_connection_id': 0x11c9a0, 'handle_entity_removed_event': 0x11cc50,
        'is_player': 0x11cf30,
    },
    'soldier': {
        'get_soldier_owner': 0x11c560, 'get_all_soldiers': 0x11c820,
        'add_soldier': 0x120ad0, 'add_new_soldier': 0x120b50,
    },
    'target': {
        'add_target': 0x136120, 'add_new_target': 0x136190, 'get_all_targets': 0x136210,
    },
    'effect': {'add_effect': 0x190270, 'get_effect': 0x190440, 'add_new_effect': 0x190520},
}


def current_id():
    coff = PE(DEFAULT_DLL)
    data = coff.sec('.data')
    prefix = '_ZN12graphwarrust17graphwar_id_maker15GraphwarIdMaker13get_unique_id10CURRENT_ID17h'
    slots = [data['vaddr'] + offset for name, offset, index, *_ in coff.symbols()
             if index == data['idx'] and name.startswith(prefix)]
    assert slots == [0x14b7a70], slots
    return IMAGE_BASE + slots[0]


def u32(vm, ptr):
    return int.from_bytes(vm.rd(ptr, 4), 'little')


def option(pair, expected):
    tag, owner = pair
    assert tag == int(expected is not None)
    if tag:
        assert owner == expected


class Table:
    def __init__(self, linux, vm, kind, queue):
        self.vm, self.kind, self.queue = vm, kind, queue
        owner = (f'graphwar_{kind}_manager', f'Graphwar{kind.title()}Manager')
        self.methods = {n: vm.method(owner, n, pc) for n, pc in METHODS[kind].items()}
        self.width = {'player': 8, 'soldier': 8, 'target': 4, 'effect': 32}[kind]
        self.items = {}
        rc = vm.alloc(96)
        vm.wr(rc, struct.pack('<6Q', 1, 5, 0, rc, queue, 0))
        self.obj, self.table = rc + 24, rc + 48
        seed_map(linux, vm, self.table, self.width, {})
        self.out = vm.alloc(40)

    def call(self, name, *args):
        return self.vm.invoke(self.methods[name], self.obj, *args)

    def check(self, keys, count):
        vm, tab, expected = self.vm, self.table, self.items
        buckets = {u32(vm, b): b for b in LinuxOracle.buckets(vm, tab, self.width)}
        assert buckets.keys() == expected.keys()
        assert vm.rq(tab + 24) == len(expected)
        if self.width == 8:
            assert {k: u32(vm, b + 4) for k, b in buckets.items()} == expected
        if self.kind != 'effect':
            # rcx is the return buffer. Bytes 26..31 are padding.
            vm.wr(self.out, b'\xa5' * 40)
            ptr, _ = vm.invoke(self.methods[f'get_all_{self.kind}s'], self.out, self.obj)
            ctrl = vm.rq(tab)
            bits = sum((byte < 128) << i for i, byte in enumerate(vm.rd(ctrl, 16)))
            assert ptr == self.out
            assert struct.unpack('<3QH6xQ', vm.rd(ptr, 40)) == (
                ctrl, ctrl + 16, ctrl + vm.rq(tab + 8) + 1, bits, len(expected))
            count['iterators'] += 1
        summary = None
        if self.kind == 'player':
            size, _ = self.call('get_num_players')
            tag, leader = self.call('get_leader_connection_id')
            assert size == len(expected)
            option((tag, leader), min(expected.values(), default=None))
            summary = size, leader if tag else None
            count['leader/count'] += 1
        for key in sorted(keys):
            if self.kind == 'player':
                assert self.call('is_player', key)[0] & 255 == int(key in expected)
                option(self.call('get_player_connection_id', key), expected.get(key))
            elif self.kind == 'soldier':
                option(self.call('get_soldier_owner', key), expected.get(key))
            elif self.kind == 'effect':
                value, _ = self.call('get_effect', key)
                assert value == (buckets[key] + 8 if key in buckets else 0)
                if value:
                    assert vm.rd(value, 21) == expected[key]
            else:
                continue
            count['hits' if key in expected else 'misses'] += 1
        return summary


def exercise(linux, vm, counter, seed):
    from unicorn import x86_const as x86
    q, buf, ev, pos = (vm.alloc(n) for n in (88, 32 * 72, 72, 16))
    vm.wr(q, struct.pack('<11Q', 5, 1, 0, 32, buf, 30, 0, 0, 8, 0, 0))
    managers = {kind: Table(linux, vm, kind, q) for kind in METHODS}
    players = managers['player']
    count = Counter()
    states, events = [], []
    keys = {0, 1, 35, 63, MAX}
    vm.wr(counter, struct.pack('<I', seed))
    next_id = seed

    def check_state():
        assert u32(vm, counter) == next_id
        size, leader = players.check(keys, count)
        for kind in ('soldier', 'target', 'effect'):
            managers[kind].check(keys, count)
        states.append([u32(vm, counter), size, leader, vm.rq(q + 48)])
        assert vm.rq(q + 16) == 0 and vm.rq(q + 48) == count['events']
        assert u32(vm, counter) == next_id

    def event(tag, payload):
        addr = buf + (30 + count['events']) % 32 * 72
        assert vm.rq(addr) == HIGH + tag
        if tag == 6:  # Do not read the unused ptr/len of reason=None.
            assert vm.rq(addr + 8) == HIGH and vm.rd(addr + 32, 4) == payload
        else:
            assert vm.rd(addr + 8, len(payload)) == payload
        fields = vm.rd(addr + (32 if tag == 6 else 8), len(payload))
        if tag == 44:
            values = struct.unpack('<QQIIB', fields)
        else:
            values = struct.unpack('<II' if tag in (13, 15) else '<I', fields)
        events.append([vm.rq(addr) - HIGH, *values])
        count['events'] += 1

    def add(kind, arg=None, *, explicit=None):
        nonlocal next_id
        table = managers[kind]
        key = next_id if explicit is None else explicit
        keys.add(key)
        if kind == 'effect':
            x, y, effect, tick = arg
            table.items[key] = struct.pack('<ddIB', x, y, tick, effect)
            if explicit is None:
                vm.wr(pos, struct.pack('<dd', x, y))
                result, _ = table.call('add_new_effect', pos, effect, tick)
            else:
                for reg, val in [(x86.UC_X86_REG_XMM2, x), (x86.UC_X86_REG_XMM3, y)]:
                    vm.uc.reg_write(reg, int.from_bytes(struct.pack('<d', val), 'little'))
                vm.wq(vm.SP + 40, effect)
                vm.wq(vm.SP + 48, tick)
                table.call('add_effect', key)
            event(44, struct.pack('<ddIIB', x, y, key, tick, effect))
        else:
            table.items[key] = arg
            args = () if kind == 'target' else (arg,)
            if explicit is None:
                result, _ = table.call(f'add_new_{kind}', *args)
            else:
                table.call(f'add_{kind}', key, *args)
            event({'player': 13, 'soldier': 15, 'target': 23}[kind],
                  struct.pack('<I', key) + (struct.pack('<I', arg) if args else b''))
        if explicit is None:
            assert result == key
            next_id = (next_id + 1) & MAX
            count['generated'] += 1
        else:
            count['supplied'] += 1
        check_state()
        return key

    def remove(key):
        vm.wr(ev, struct.pack('<QI', HIGH + 14, key))
        players.call('handle_entity_removed_event', ev)
        old = players.items.pop(key, None)
        if old is not None and old not in players.items.values():
            event(6, struct.pack('<I', old))
        check_state()

    check_state()
    first = add('player', MAX)
    add('soldier', first)
    add('target')
    add('effect', (1.375, -99.5, 1, MAX))
    add('soldier', 63, explicit=35)
    add('target', explicit=35)
    add('target', explicit=35)
    add('effect', (-0.0, 0.125, 0, 0), explicit=63)
    add('effect', (0.0, -2.5, 2, 73), explicit=63)
    # Same first bucket and tag for 35 and 63 under this RandomState.
    add('player', 7, explicit=35)
    add('player', 7, explicit=63)
    add('player', 1 << 31, explicit=101)
    add('player', 0, explicit=102)
    remove(102)
    remove(35)
    remove(35)
    remove(63)
    remove(101)
    remove(first)
    add('player', 5, explicit=35)
    add('player', 6, explicit=35)
    remove(35)
    return count, dict(seed=seed, states=states, events=events)


def main():
    write, rows = fixture_mode(__doc__), []
    linux, vm, slot = LinuxOracle(), WindowsMachine(), current_id()
    vm.memory_imports()
    assert u32(vm, slot) == 1
    for seed in (1, MAX - 1, MAX, 0):
        count, row = exercise(linux, vm, slot, seed)
        rows.append(row)
        print(f'initial ID {seed}:', dict(count))
    jsonl(OUT, rows, write)


if __name__ == '__main__':
    main()
