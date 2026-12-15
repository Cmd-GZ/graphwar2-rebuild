#!/usr/bin/env python3
"""Drive five typed insertions, manager reads and the subscribed effect clock.

The two ELF images and eight Mach-O slices keep their own original hash
tables. Compare fields, never padding or the platform's enum niches.
"""
import struct

from unicorn import UC_HOOK_MEM_READ, arm64_const as arm
from button_callbacks import method_name
from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from macos_history import load, require, tsv
from macos_machine import MachMachine, mac_imports
from manager_callbacks import create_pair, handler_inputs, mac_callback_tables, seed_map
from manager_constructor_oracle import ArmClient
from module_container_oracle import targets
from owner_sync import WindowsData
from value_sites import ELF, MOD, SITES, check_android, check_mac, signature, validate

OUT = ROOT / 'fixtures/value_tables.jsonl'
MAX = (1 << 32) - 1
HI = 1 << 63
# Includes a negative zero, infinities, a subnormal and a NaN with payload.
BITS = (0, HI, 1, 0x7ff80000bad0cafe, 0x7ff0000000000000, 0xfff0000000000000,
        0xc00a000000000000, 0x40550c0000000000)
TICKS = (0, 1, 400, 3600, MAX, MAX-3599, MAX-3600, MAX-3601)
KEYS = (0, MAX, *(i*129 for i in range(1, 32)))


def variants(kind):
    # Fill an empty map, force growth, then overwrite existing values.
    for i, key in enumerate((*KEYS, *KEYS[::2])):
        x, y, r = (BITS[(i + d) % len(BITS)] for d in (0, 3, 5))
        if kind == 'PosDef':
            data = struct.pack('<QQQ', x, y, r)
        elif kind == 'EffectState':
            data = struct.pack('<QQIB', x, y, TICKS[i % len(TICKS)], i % 4)
        else:
            data = bytes([i % (4 if kind == 'EffectType' else 2)])
        yield key, data


def sret(vm, addr, buf, *args):
    if isinstance(vm, ArmClient):
        vm.call(addr, args, sret=buf, max_steps=1_000_000)
    elif getattr(vm, 'arm', False):
        vm.uc.reg_write(arm.UC_ARM64_REG_X8, buf)
        vm.invoke(addr, *args)
    else:
        vm.invoke(addr, buf, *args)


def read_map(vm, table, kind):
    width, offset, count = {'EffectState': (32, 8, 21),
                            'PosDef': (32, 8, 24)}.get(kind, (8, 4, 1))
    data = {struct.unpack('<I', vm.rd(p, 4))[0]: vm.rd(p+offset, count)
            for p in LinuxOracle.buckets(vm, table, width)}
    require(len(data) == vm.rq(table+24), kind + ' item count')
    return data


class Tables:
    def __init__(self, vm, arch, image=None):
        self.vm = vm
        self.image = image
        self.j = int(arch in ('android', 'arm64'))
        self.empty = 255 if image else 4
        self.inp, self.out = vm.alloc(24), vm.alloc(32)
        self.locks = {}
        if image:
            mac_imports(vm, random_bytes=struct.pack('<2Q', 11, 22), mutexes=self.locks)
        self.plane, _ = create_pair(vm, self.addr('PlanePos', 'new', 0x3c6d30, 0x3b89a0))
        self.get = self.addr('PlanePos', 'get_position', 0x3c62b0, 0x3b7f58)
        data = 32 if image else 24
        self.tables = {'PosDef': vm.rq(self.plane+16) + data}
        team, _ = create_pair(vm, self.addr('Team', 'new', 0x3c1fc0, 0x49960c))
        life = vm.invoke(self.addr('Life', 'new', 0x454790, 0x4977b8), *handler_inputs(vm)) + 24
        self.all_ids = {
            'PosDef': (self.plane, self.addr('PlanePos', 'get_all_positions', 0x3c66a0, 0x3b8348)),
            'bool': (life, self.addr('Life', 'get_all_entities', 0x453c60, 0x496d0c)),
        }
        self.tables.update(GraphwarTeam=vm.rq(team+24)+data, bool=vm.rq(life+16)+data)
        self.queries = {'bool': (life, self.addr('Life', 'get_alive', 0x454950, 0x4979a8)),
                        'GraphwarTeam': (team, self.addr('Team', 'get_team', 0x3c2120, 0x499798))}
        entity, _ = create_pair(vm, self.addr('EntityEffect', 'new', 0x478490, 0x3e9f40))
        self.tables['EffectType'] = entity + 24
        # Install a real type-indexed clock entry. Only the tick word is used.
        self.clock = vm.alloc(96)
        vm.wr(self.clock, struct.pack('<3Q72x', 2, 1, 0))
        h, self.q, container = handler_inputs(vm)
        owner = 'GraphwarEffectManager'
        row, = [r for r in tsv('manager_callbacks.tsv') if r['owner'] == owner]
        if image:
            registrar = image.one('<graphwarrust::graphwar_module_container::GraphwarModuleContainer>'
                                  '::add_module::<graphwarrust::graphwar_tick_handler::GraphwarTickHandler>')
            key = (row['module'], owner, row['method'])
            (_, vt, _, _), = mac_callback_tables(image, [(key, 0, 'tick_event', 8)])
        else:
            registrar, = [x[2] for x in targets(('x86', 'arm64')[self.j])
                          if x[0] == 'GraphwarTickHandler']
            vt = int(row[arch+'_vt'], 16)
        vm.wq(container+16, 2**64 - 1)
        vm.invoke(registrar, container+24, self.clock)
        vm.wq(container+16, 0)
        self.manager = vm.invoke(self.addr('Effect', 'new', 0x519ba0, 0x40bc0c), h, self.q, container)
        self.tables['EffectState'] = self.manager+48
        sub, = LinuxOracle.buckets(vm, h+8, 56)
        slot, = LinuxOracle.buckets(vm, sub+8, 24)
        self.env = vm.rq(slot+8)
        require(vm.rq(sub) == 0 and vm.rq(slot+16) == vt and vm.rq(self.env) == self.manager, 'tick')
        self.entry = vm.rq(vt+32)

    def addr(self, kind, method, x, a):
        if not self.image:
            return (x, a)[self.j]
        module = {'PlanePos': 'plane_pos', 'Effect': 'effect', 'EntityEffect': 'entity_effect',
                  'Team': 'team', 'Life': 'life'}[kind]
        return self.image.one(method_name(('graphwar_'+module+'_manager', 'Graphwar'+kind+'Manager', method)))

    def insert(self, kind):
        vm, table = self.vm, self.tables[kind]
        addr = self.image.one(signature(kind)) if self.image else ELF[kind][self.j]
        require(vm.rq(table+24) == 0 and vm.rq(table+8) == 0, kind + ' empty')
        known = {}
        for key, data in variants(kind):
            old = known.get(key)
            if len(data) == 1:
                tag = vm.invoke(addr, table, key, data[0]) & 255
                empty = self.empty if kind == 'EffectType' else 2
                prev = None if tag == empty else bytes([tag])
            else:
                vm.wr(self.inp, data.ljust(24, b'\xa5'))
                vm.wr(self.out, b'\xcd' * 32)
                sret(vm, addr, self.out, table, key, self.inp)
                if kind == 'PosDef':
                    require(vm.rq(self.out) == int(old is not None), 'position option')
                    prev = vm.rd(self.out+8, 24) if vm.rq(self.out) else None
                else:
                    prev = None if vm.rd(self.out+20, 1)[0] == self.empty else vm.rd(self.out, 21)
            require(prev == old, f'{kind}/{key}: wrong displaced value')
            known[key] = data
            require(read_map(vm, table, kind) == known, f'{kind}/{key}: bucket fields')
            yield dict(kind=kind, key=key, value=data.hex(), old=prev.hex() if prev else None)
        require(vm.rq(table+8) >= 63, kind + ' growth')
        if kind in self.all_ids:
            manager, getter = self.all_ids[kind]
            if getter == 0x496d0c and isinstance(vm, ArmClient):
                # 0x496d24..0x496d30 takes (out, ArcInner), unlike the other builds.
                vm.invoke(getter, self.out, vm.rq(manager+16))
            else:
                sret(vm, getter, self.out, manager)
            n = vm.rq(self.out+16)
            require(n == len(known) and not any(self.locks.values()), kind + ' count')
            ids = struct.unpack(f'<{n}I', vm.rd(vm.rq(self.out+8), n*4))
            require(list(ids) == list(read_map(vm, table, kind)), kind + ' order')
        if kind in self.queries:
            manager, getter = self.queries[kind]
            for key in (*KEYS, 1, 2, 3, MAX-1):
                supplied = vm.invoke(getter, manager, key) & 255
                require(supplied == known.get(key, b'\x02')[0], f'{kind} lookup {key}')
                require(not any(self.locks.values()), kind + ' unlock')
        if kind == 'PosDef':
            for key in (*KEYS, 1, 2, 3, MAX-1):
                vm.wr(self.out, b'\xcd'*32)
                sret(vm, self.get, self.out, self.plane, key)
                require(vm.rq(self.out) == int(key in known), 'get_position discriminant')
                if key in known:
                    require(vm.rd(self.out+8, 24) == known[key], 'get_position value')
                require(not any(self.locks.values()), 'get_position unlock')

    def expire(self):
        vm, table, q = self.vm, self.tables['EffectState'], self.q
        reads = []
        event = vm.alloc(72)
        addr = self.clock+88
        hook = vm.uc.hook_add(UC_HOOK_MEM_READ, lambda u, op, p, n, *_: reads.append((p, n)),
                              begin=addr, end=addr+3)
        try:
            for n, now in enumerate((0, 1, 3598, 3599, 3600, 3601, 3999, 4000, 7200, MAX-1, MAX, MAX)):
                before = read_map(vm, table, 'EffectState')
                tag = (0, 5, 71)[n % 3]
                vm.wr(event, struct.pack('<QI60x', HI+tag, MAX-now))
                vm.wr(addr, struct.pack('<I', now))
                reads.clear()
                vm.invoke(self.entry, self.env, event)
                live = read_map(vm, table, 'EffectState')
                require(all(value == before[key] for key, value in live.items()), 'tick changed data')
                require(vm.rq(q+48) == vm.rq(q+16) == vm.rq(self.manager+16) == 0, 'output or borrow')
                require(vm.rq(self.clock) == 2 and not vm.rq(self.clock+16), 'clock release')
                require(reads == ([(addr, 4)] if before else []), 'clock word read')
                yield dict(kind='tick', clock=now, tag=tag, payload=MAX-now, live=sorted(live))
        finally:
            vm.uc.hook_del(hook)

    def rows(self):
        for kind in MOD:
            yield from self.insert(kind)
        yield from self.expire()


def windows_iterator(vm, addr, out):
    vm.wr(out, b'\xcd' * 40)
    require(vm.call(addr, 0, out=out) == out, 'iterator result')
    ctrl, mask, _, n = struct.unpack('<4Q', vm.rd(vm.data, 32))
    first = sum(1 << i for i, v in enumerate(vm.rd(ctrl, 16)) if v < 128)
    fields = struct.unpack('<3QH6xQ', vm.rd(out, 40))
    require(fields == (ctrl, ctrl+16, ctrl+mask+1, first, n), 'Windows table iterator')


def windows(linux, rows):
    vm = WindowsData()
    out = vm.alloc(40)
    items = {r['key']: bytes.fromhex(r['value']) for r in rows if r['kind'] == 'PosDef'}
    count = 0
    for keys in ((), KEYS[:27], KEYS[27:]):
        if keys:
            seed_map(linux, vm, vm.data, 32, {k: struct.pack('<I4x', k)+items[k] for k in keys})
        windows_iterator(vm, 0x1800d9bb0, out)
        for key in (*KEYS, 1, 2, 3, MAX-1):
            vm.wr(out, b'\xcd'*32)
            require(vm.call(0x1800d9ac0, key, out=out) == out, 'get_position sret')
            require(vm.rq(out) == int(key in keys), 'Windows position discriminant')
            if key in keys:
                require(vm.rd(out+8, 24) == items[key], 'Windows position data')
            count += 1
    vm.data = vm.alloc(96)
    vm.wr(vm.data, b'\xcd' * 96)
    require(vm.call(0x18011ab60, 0) == vm.data, 'LifeData::new')
    for i in (0, 1):
        ctrl, *rest = struct.unpack('<6Q', vm.rd(vm.data+48*i, 48))
        require(vm.rd(ctrl, 16) == b'\xff'*16 and rest == [0, 0, 0, 12+i, 22], 'life tables')
    alive = {r['key']: int(r['value']) for r in rows if r['kind'] == 'bool'}
    queries = 0
    for keys in ((), KEYS[:27], KEYS[27:]):
        # The second table has its own membership, including a death record
        # for an entity absent from the first table.
        ticks = {k: TICKS[i % len(TICKS)] for i, k in enumerate(keys[::2])}
        if keys:
            ticks[1] = MAX
            for i, data in enumerate(({k: alive[k] for k in keys}, ticks)):
                seed_map(linux, vm, vm.data+48*i, 8, {k: struct.pack('<II', k, v)
                                                       for k, v in data.items()})
        windows_iterator(vm, 0x18011ab20, out)
        for key in (*KEYS, 1, 2, 3, MAX-1):
            require(vm.call(0x18011ac30, key) & 255 == (alive[key] if key in keys else 2), 'life')
            tag = vm.call(0x18011aa40, key) & MAX
            require(tag == int(key in ticks), 'death tick discriminant')
            if tag:
                require(vm.uc.reg_read(vm.x86.UC_X86_REG_EDX) == ticks[key], 'death tick value')
            queries += 1
    print('Windows life and death lookups per table', queries)
    return count


def main():
    write = fixture_mode(__doc__)
    from collections import Counter
    from addr_probe import Ctx, SO_DEFAULT
    validate(Ctx(SO_DEFAULT))
    linux = LinuxOracle()
    visits = Counter()
    for addr in SITES:
        linux.trace(addr, lambda uc, pc: visits.update([pc]))
    truth = list(Tables(linux, 'linux').rows())
    require(set(visits) == set(SITES), 'unvisited helper')
    print('Linux calls', {hex(k): n for k, n in visits.items()})
    android = ArmClient()
    check_android(android)
    require(truth == list(Tables(android, 'android').rows()), 'Android')
    for version, images in load()[0].items():
        for arch, image in images.items():
            check_mac(image)
            vm = MachMachine(image, lse=True)
            require(truth == list(Tables(vm, arch, image).rows()), f'{version}/{arch}')
    print('Windows position reads', windows(linux, truth))
    jsonl(OUT, truth, write)


if __name__ == '__main__':
    main()
