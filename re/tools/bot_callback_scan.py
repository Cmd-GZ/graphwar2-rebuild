#!/usr/bin/env python3
"""Probe the three computer-manager subscriptions and the entity-removal traversal.

Build a valid table of idle bots with independent empty soldier tables.
Observe bucket reads instead of inferring a retain from the surviving set.
"""
import struct
from unicorn import UC_HOOK_MEM_READ

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from macos_history import load, require, tsv
from macos_machine import MachMachine, mac_imports
from manager_callbacks import check_wrong_tag, mac_callback_tables, seed_map
from manager_constructor_oracle import ArmClient

OUT = ROOT / 'fixtures/bot_callback_scan.jsonl'
HIGH = 1 << 63
MAX = (1 << 32) - 1
BOTS = (0, 1, MAX, 3, 12, 14, 22, 99, 71, 77, 412, 101, 42, 58, 1024, 1 << 31, 33, 68)


def callbacks(arch, image):
    owner = 'GraphwarComputerPlayerManager'
    rows = [r for r in tsv('manager_callbacks.tsv') if r['owner'] == owner]
    require([r['consumer'] for r in rows] ==
            ['tick_event', 'turn_info_event', 'entity_removed_event'], owner)
    if not image:
        return [int(r[arch + '_body'], 16) for r in rows]
    key = rows[0]['module'], owner, rows[0]['method']
    spec = [(key, int(r['ordinal']), r['consumer'], 8) for r in rows]
    return [v[-1] for v in mac_callback_tables(image, spec)]


def sample(linux, vm, arch, image=None):
    if image:
        mac_imports(vm)
    tick, turn, remove = callbacks(arch, image)
    env, rc, event, queue, empty = [vm.alloc(n) for n in (8, 96, 72, 88, 32)]
    vm.wr(empty, bytes([255])*32)
    vm.wq(env, rc)
    vm.wr(rc, struct.pack('<6Q', 1, 5, 0, rc, queue, 0))
    vm.wr(queue, struct.pack('<11Q', 2, 1, 0, 16, vm.alloc(16 * 72), 0, 0, 0, 8, 0, 0))

    def idle(k):
        # Option<Thread> = None, no population, no allocations to release.
        # Mac handle_tick compares the first word to -1 (e.g. arm64 0x95210).
        # Linux and Android compare to 3. Never seed a real receiver or thread.
        absent = 2**64-1 if image else 3
        return struct.pack('<I4xQ40x6Q4I', k, absent, empty, 0, 0, 0, 13, 22, 100, 8, 6, 60)

    table = rc + 48
    seed_map(linux, vm, table, 120, {k: idle(k) for k in BOTS})
    ctrl = vm.rq(table)
    slots = {p: int.from_bytes(vm.rd(p, 4), 'little')
             for p in LinuxOracle.buckets(vm, table, 120)}
    reads = []

    def watch(_, access, p, width, value, data):
        if p in slots:
            reads.append(slots[p])

    hook = vm.uc.hook_add(UC_HOOK_MEM_READ, watch, begin=ctrl-120*32, end=ctrl-1)
    try:
        remaining = set(BOTS)
        ordered = [slots[p] for p in sorted(slots, reverse=True)]
        require(remaining == set(ordered), 'seed')
        operations = [(tick, 0, 1), (tick, 5, 2), (turn, 43, 12345),
                      (remove, 14, 12345), (remove, 14, ordered[0]), (remove, 14, ordered[0]),
                      (remove, 14, ordered[-1]), (tick, 0, 3)]
        operations.extend((remove, 14, k) for k in BOTS)
        operations += [(tick, 5, 4), (remove, 14, 22)]
        for body, tag, k in operations:
            vm.wr(event, struct.pack('<QI60x', HIGH + tag, k))
            reads.clear()
            vm.invoke(body, env, event)
            if body == remove:
                require(reads == [u for u in ordered if u in remaining],
                        f'{arch} {k}: key reads {reads}, expected {ordered} filtered by {remaining}')
                remaining.discard(k)
            after = sorted(slots[p] for p in LinuxOracle.buckets(vm, table, 120))
            require(after == sorted(remaining) and len(after) == vm.rq(table+24), 'bot set')
            require(vm.rd(rc, 24) == struct.pack('<3Q', 1, 5, 0), 'references')
            require(not vm.rq(queue+16) and not vm.rq(queue+48), 'unexpected output')
            yield dict(callback={tick:'tick', turn:'turn', remove:'remove'}[body],
                       tag=tag, value=k, after=after, scan=reads[:] if body == remove else None)
    finally:
        vm.uc.hook_del(hook)


def main():
    write = fixture_mode(__doc__)
    linux = LinuxOracle()
    rows = list(sample(linux, linux, 'linux'))
    check_wrong_tag(linux, [(0x47a520, 0x47a6ac), (0x479520, 0x479e56)])
    require(rows == list(sample(linux, ArmClient(), 'android')), 'Android')
    for version, pair in load()[0].items():
        for arch, image in pair.items():
            vm = MachMachine(image, lse=True)
            require(rows == list(sample(linux, vm, arch, image)), f'{version} {arch}')
    jsonl(OUT, rows, write)
    scans = [r['scan'] for r in rows if r['scan'] is not None]
    print(len(rows), 'steps', len(scans), 'removal passes', sum(map(len, scans)), 'key reads')


if __name__ == '__main__':
    main()
