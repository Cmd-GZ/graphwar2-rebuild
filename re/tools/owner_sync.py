#!/usr/bin/env python3
"""Player, soldier, team and plane position callbacks under shared queue dispatch.

Execute a real constructor and both callback bodies per owner. Seed a known
hashbrown layout to compare removal order, including wraparound of the deque.
"""
import struct
from unicorn import UC_HOOK_CODE

from button_callbacks import method_name
from linux_oracle import ROOT, LinuxOracle, fixture_mode, jsonl
from macos_history import load, require, tsv
from macos_machine import MachMachine, mac_imports
from manager_callbacks import check_wrong_tag, create_pair, seed_map, sync_pair
from manager_constructor_oracle import ArmClient

OUT = ROOT / 'fixtures/owner_sync_truth.jsonl'
HI = 1 << 63
MAX = 2**32-1
# Exercise legitimate owners as well as synthetic chains and a self-owner.
# A remove step executes one callback only. Its emitted events are inspected
# without dispatching them recursively.
DATA = {
    'Player': ([(7, 42), (9, 42), (0, MAX), (MAX, 0)], [12, 9, 9, MAX, 7, 0]),
    'Soldier': ([(7, 42), (9, 42), (0, MAX), (MAX, 0), (8, 7), (15, 15), (42, 8)],
                [12, 42, 42, 7, 15, 0, MAX]),
    'Team': ([(7, 1), (9, 0), (0, 1), (MAX, 0)], [12, 9, 9, MAX, 7, 0]),
    'PlanePos': ([(7, 0, HI, 1), (9, 0x7ff8000000000042, HI | 1, 0x3fc0000000000000),
                  (0, 0xbff0000000000000, 0x3ff0000000000000, 0), (MAX, 1, 2, 3)],
                 [12, 9, 9, MAX, 7, 0]),
}
ADDS = {'Player': ('add_player', 0, 0x49ce1c), 'Soldier': ('add_soldier', 0, 0x49d2fc),
        'Team': ('add_to_team', 0x3c17d0, 0x498f8c), 'PlanePos': ('set_position', 0x3c64c0, 0x3b8160)}

LOOKUP = [0, 7, 9, 12, 42, 0x80000000, MAX]


class Probe:
    def __init__(self, linux, vm, arch, image, mutexes, kind, rows):
        self.vm, self.kind, self.mutexes = vm, kind, mutexes
        owner = f'Graphwar{kind}Manager'
        reg = next(r for r in tsv('manager_callbacks.tsv') if r['owner'] == owner)
        key = reg['module'], owner
        fn, x, a = ADDS[kind]
        if image:
            new = image.one(method_name((*key, 'new')))
            self.add = next(iter(image.names.get(method_name((*key, fn)), ())), 0)
            publish = image.one(method_name(('graphwar_event_queue', 'GraphwarEventQueue', 'add_event')))
        else:
            new = int(reg[arch + '_caller'], 16)
            self.add = x if arch == 'linux' else a
            publish = 0x3d3530 if arch == 'linux' else 0x3d7a40
        self.manager, self.q = create_pair(vm, new)
        self.methods = sync_pair(owner, arch, image)
        self.env, self.event = vm.alloc(8), vm.alloc(72)
        vm.wq(self.env, self.manager - 24)
        if kind == 'Team':
            self.get_team = (image.one(method_name((*key, 'get_team'))) if image else
                             0x3c2120 if arch == 'linux' else 0x499798)
        if image and kind in ('Team', 'PlanePos'):
            ty = f'Mutex<graphwarrust::{key[0]}::Graphwar{kind}Data>'
            require(any(ty in name for name in image.names), ty)
        self.width = 32 if kind == 'PlanePos' else 8
        self.box = None
        if kind in ('Team', 'PlanePos'):
            self.box = vm.rq(self.manager + (24 if kind == 'Team' else 16))
            self.table = self.box + (32 if image else 24)
        else:
            self.table = self.manager + 24
        require(vm.rq(self.table + 24) == 0, 'initial table')
        self.locks = []
        self.hook = vm.uc.hook_add(UC_HOOK_CODE, self.on_publish, begin=publish, end=publish)
        vm.uc.ctl_flush_tb()
        self.fmt = '<I4x3Q' if kind == 'PlanePos' else '<IB3x' if kind == 'Team' else '<II'
        self.seed(linux, rows)

    def seed(self, linux, rows):
        seed_map(linux, self.vm, self.table, self.width,
                 {r[0]: struct.pack(self.fmt, *r) for r in rows})

    def locked(self):
        if not self.box:
            return False
        if self.mutexes is not None:
            return self.mutexes.get(self.vm.rq(self.box + 16), False)
        return self.vm.rd(self.box + 16, 4) != bytes(4)  # u32, not the adjacent poison byte or padding

    def on_publish(self, *_):
        self.locks.append(self.locked())

    def state(self):
        vm = self.vm
        return sorted([*struct.unpack(self.fmt, vm.rd(p, self.width))]
                      for p in LinuxOracle.buckets(vm, self.table, self.width))

    def emitted(self):
        vm = self.vm
        size = vm.rq(self.q + 48)
        require(size <= 16 and vm.rq(self.q + 40) == 15, 'queue')
        require(self.locks == [self.kind == 'Team'] * size, f'{self.kind}: {self.locks} vs {size}')
        self.locks.clear()
        vm.wq(self.q + 48, 0)
        for i in range(size):
            p = vm.rq(self.q + 32) + (15 + i) % 16 * 72
            tag = vm.rq(p) - HI
            if tag == 6:
                require(vm.rq(p + 8) == (2**64 - 1 if self.mutexes is not None else HI), 'reason')
                yield [tag, int.from_bytes(vm.rd(p + 32, 4), 'little')]
            elif tag in (13, 15, 24):
                yield [tag, *struct.unpack('<IB3x' if tag == 24 else '<II', vm.rd(p + 8, 8))]
            elif tag in (14, 25):
                yield [tag, int.from_bytes(vm.rd(p + 8, 4), 'little')]
            elif tag == 26:
                *values, key = struct.unpack('<3QI', vm.rd(p + 8, 28))
                yield [tag, key, *values]
            else:
                raise ValueError(f'unexpected event {tag}')

    def step(self, op, key=0, args=()):
        vm = self.vm
        if op == 'add':
            if self.width == 32:
                vm.wr(self.event, struct.pack('<3Q', *args))
            vm.invoke(self.add, self.manager, key, self.event if self.width == 32 else args[0])
        else:
            tag = 5 if op == 'send' else 14
            vm.wr(self.event, struct.pack('<QI', HI + tag, key).ljust(72, b'\0'))
            vm.invoke(self.methods[op], self.env, self.event)
        require(not self.locked() and vm.rq(self.q + 16) == 0 and vm.rq(self.manager-8) == 0, 'borrow')
        result = dict(op=op, key=key, args=list(args), out=list(self.emitted()), rows=self.state())
        if self.kind == 'Team':
            result['lookup'] = [self.vm.invoke(self.get_team, self.manager, k) & 255 for k in LOOKUP]
        return result


def sample(linux, vm, arch, image=None):
    mutexes = None
    if image:
        mutexes = {}
        mac_imports(vm, random_bytes=struct.pack('<QQ', 11, 22), mutexes=mutexes)
    rows = {}
    for kind, (initial, keys) in DATA.items():
        probe = Probe(linux, vm, arch, image, mutexes, kind, initial)
        try:
            cascade = [probe.step('send')]
            for key in keys:
                cascade += [probe.step('remove', key), probe.step('send', MAX)]
            require(not cascade[-1]['rows'], 'expected empty table')
            rows[kind, 'cascade'] = dict(owner=kind, initial=initial, steps=cascade)
            if probe.add:
                writes = [probe.step('add', k, values) for k, *values in initial]
                writes += [probe.step('add', initial[0][0], initial[-1][1:]), probe.step('send')]
                rows[kind, 'write'] = dict(owner=kind, initial=[], steps=writes)
        finally:
            vm.uc.hook_del(probe.hook)
            vm.uc.ctl_flush_tb()
    if mutexes is not None:
        require(len(mutexes) == 2 and not any(mutexes.values()), 'Darwin mutex lifetime')
    return rows


class WindowsData:
    """Run named data methods at preferred image base, stubbing only TLS access."""
    def __init__(self):
        from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, x86_const as x86
        from windows_pe_check import DEFAULT_DLL, load_dll
        import win_names
        pe = load_dll(DEFAULT_DLL)
        names = win_names.named_functions(win_names.PE(DEFAULT_DLL), False)
        require(any('16GraphwarTeamData3new' in n for n in names[0x1800cd770]) and
                any('20GraphwarPlanePosData3new' in n for n in names[0x1800cd770]) and
                any('16GraphwarTeamData8get_team' in n for n in names[0x1800cd7d0]) and
                any('20GraphwarPlanePosData12get_position' in n for n in names[0x1800d9ac0]), 'COFF')
        for pc, name in [(0x1800d9bb0, '20GraphwarPlanePosData17get_all_positions'),
                         (0x18011aa40, '16GraphwarLifeData14get_death_tick'),
                         (0x18011ab20, '16GraphwarLifeData16get_all_entities'),
                         (0x18011ab60, '16GraphwarLifeData3new'),
                         (0x18011ac30, '16GraphwarLifeData9get_alive')]:
            require(any(name in n for n in names[pc]), f'COFF {name}')
        self.x86 = x86
        self.uc = uc = Uc(UC_ARCH_X86, UC_MODE_64)
        uc.mem_map(pe.image_base, (pe.size_of_image + 4095) & ~4095)
        for s in pe.sections:
            off = s['rawptr']
            uc.mem_write(pe.image_base + s['vaddr'], pe.data[off:off+s['rawsize']])
        self.end, self.sp, self.free = 0x100000, 0x103008, 0x104000
        uc.mem_map(self.end, 0x20000)
        keys = self.alloc(16)
        self.wr(keys, struct.pack('<2Q', 11, 22))

        def tls(uc, *_):
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            require(self.rq(sp) in (0x1800cd786, 0x18011ab80, 0x18011abb6), 'unexpected TLS caller')
            uc.reg_write(x86.UC_X86_REG_RAX, keys)
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)
            uc.reg_write(x86.UC_X86_REG_RIP, self.rq(sp))

        uc.hook_add(UC_HOOK_CODE, tls, begin=0x1800e2700, end=0x1800e2700)
        self.data = self.alloc(48)
        self.wr(self.data, b'\xa5' * 48)
        require(self.call(0x1800cd770, 0) == self.data and self.rq(keys) == 12, 'new')
        ptr, mask, growth, count, k0, k1 = struct.unpack('<6Q', self.rd(self.data, 48))
        require((mask, growth, count, k0, k1) == (0, 0, 0, 11, 22)
                and self.rd(ptr, 16) == b'\xff' * 16, 'empty team table')
        require(self.get(7) == 2, 'initial None')

    rd = MachMachine.rd
    wr = MachMachine.wr
    rq = MachMachine.rq
    wq = MachMachine.wq

    def alloc(self, size):
        p = self.free
        self.free += (size+15) & ~15
        require(self.free < self.end+0x20000, 'Windows scratch space')
        return p

    def call(self, fn, key, *, out=None):
        uc, x86 = self.uc, self.x86
        self.wq(self.sp, self.end)
        uc.reg_write(x86.UC_X86_REG_RSP, self.sp)
        if out is None:
            uc.reg_write(x86.UC_X86_REG_RCX, self.data)
            uc.reg_write(x86.UC_X86_REG_RDX, key)
        else:
            uc.reg_write(x86.UC_X86_REG_RCX, out)
            uc.reg_write(x86.UC_X86_REG_RDX, self.data)
            uc.reg_write(x86.UC_X86_REG_R8, key)
        uc.emu_start(fn, self.end, count=10000)
        require(uc.reg_read(x86.UC_X86_REG_RIP) == self.end and
                uc.reg_read(x86.UC_X86_REG_RSP) == self.sp+8, 'return')
        return uc.reg_read(x86.UC_X86_REG_RAX)

    def get(self, key):
        return self.call(0x1800cd7d0, key) & 255


def compare_windows(linux, reference):
    win = WindowsData()
    for group in ('cascade', 'write'):
        for step in reference['Team', group]['steps']:
            seed_map(linux, win, win.data, 8,
                     {k: struct.pack('<IB3x', k, v) for k, v in step['rows']})
            require([win.get(k) for k in LOOKUP] == step['lookup'], 'Windows team query')


def linux_interleaving(vm):
    """A synthetic replacement between key collection and the first lookup."""
    from unicorn import x86_const as x86
    p = Probe(vm, vm, 'linux', None, None, 'PlanePos', DATA['PlanePos'][0])
    updated = [(7, 88, 99, HI), (12, 100, 101, 102)]
    base = vm.alloc(48)
    seed_map(vm, vm, base, 32, {k: struct.pack(p.fmt, k, *v) for k, *v in updated})
    calls = []

    def lookup(uc, *_):
        require(not p.locked() and vm.rq(p.q + 16) == 0, 'position lookup scope')
        if not calls:
            vm.wr(p.table, vm.rd(base, 48))
        calls.append(uc.reg_read(x86.UC_X86_REG_EDX))

    hook = vm.uc.hook_add(UC_HOOK_CODE, lookup, begin=0x3c62b0, end=0x3c62b0)
    vm.uc.ctl_flush_tb()
    try:
        step = p.step('send')
        require(sorted(calls) == [0, 7, 9, MAX], f'first key list {calls}')
        require(step['out'] == [[26, *updated[0]]] and step['rows'] == [list(r) for r in updated],
                'snapshot of keys followed by fresh reads')
    finally:
        vm.uc.hook_del(hook)
        vm.uc.hook_del(p.hook)
        vm.uc.ctl_flush_tb()


def main():
    write = fixture_mode(__doc__)
    linux = LinuxOracle()
    linux.init_event_bus()
    reference = sample(linux, ArmClient(), 'android')
    require(len(reference) == 8, 'Android coverage')
    rows = sample(linux, linux, 'linux')
    require(len(rows) == 6, 'Linux coverage')
    for key, row in rows.items():
        require(row == reference[key], f'Linux: {key}')
    linux_interleaving(linux)
    check_wrong_tag(linux, [(0x455250, 0x455389), (0x4556d0, 0x45570e),
                            (0x3c1f40, 0x3c1f6b), (0x3c6b40, 0x3c6c1f)])
    for version, pair in load()[0].items():
        for arch, image in pair.items():
            vm = MachMachine(image, lse=True)
            rows = sample(linux, vm, arch, image)
            require(len(rows) == (8 if version in ('2.0.53', '2.0.54') else 6), 'setter count')
            for key, row in rows.items():
                require(row == reference[key], f'{version} {arch}: {key}')
    compare_windows(linux, reference)
    jsonl(OUT, list(reference.values()), write)
    for group in ('cascade', 'write'):
        steps = [s for k, row in reference.items() if k[1] == group for s in row['steps']]
        print(group, len(steps), 'steps', sum(len(s['out']) for s in steps), 'events')


if __name__ == '__main__':
    main()
