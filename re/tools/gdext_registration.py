#!/usr/bin/env python3
"""Match Godot class initializers by their actual effects in five 2.0.60 images.

Run the 48 original project initializers in each image, then follow the registered
thunks through both dispatchers, observing guarded Vec reads and callback targets.
The original Linux run also follows the callbacks to the method/property sinks in classdb_sites.
This is single-threaded instruction emulation, not a test of OS loader order.
Use --check --player path/to/libgw2_rebuild.so to check an unstripped Linux
release built with player-build. Never load the test image into the host process.
"""
from collections import defaultdict
from dataclasses import dataclass
import argparse
from pathlib import Path
import re
import subprocess
from unittest.mock import patch
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm, x86_const as x86

import addr_probe
from arm64_sym import Elf, find_so, pretty
import classdb_sites
from gdext_symbols import INIT, SCALAR_CONTROLS, player_binding, player_free_symbols, player_initializers
from linux_oracle import _require, ROOT, LinuxOracle, emu
from macos_machine import MachMachine, mac_imports
from macos_symbols import images
from module_container_oracle import AndroidOracle
from windows_machine import WindowsMachine

OUT = ROOT / 'fixtures/gdext_registration.tsv'
CALLBACKS = (
    ((56, 'default_get_virtual'), (64, 'register_user_properties'), (72, 'free')),
    ((8, 'register_user_methods_constants'), (16, 'register_user_rpcs')),
    ((16, 'create'), (24, 'recreate'), (64, 'get_virtual')),
)


def windows():
    """Supply only the extra Win32 imports needed by the class-name cache."""
    vm = WindowsMachine()
    vm.memory_imports()
    keys = {}

    def begin(addr, flags, pending, context):
        _require(not flags and not context)
        vm.wr(pending, struct.pack('<I', int(not vm.rq(addr))))
        return 1

    def complete(addr, flags, context, _):
        _require(not flags and not context)
        vm.wq(addr, 2)
        return 1

    def random(p, n, *_):
        _require(n == 16)
        vm.wr(p, bytes(range(n)))
        return 1

    def alloc(*_):
        k = len(keys) + 1
        keys[k] = 0
        return k

    def store(k, v, *_):
        _require(k in keys)
        keys[k] = v
        return 1

    def heap(h, flags, n, *_):
        _require(h == 77 and flags in (0, 8))
        return vm.alloc(n)

    apis = dict(GetProcessHeap=lambda *_: 77, HeapAlloc=heap,
                InitOnceBeginInitialize=begin, InitOnceComplete=complete, ProcessPrng=random,
                TlsAlloc=alloc, TlsGetValue=lambda k, *_: keys[k], TlsSetValue=store)
    for _, name, slot in vm.pe.imports():
        if name in apis:
            pc = vm.alloc(8)
            vm.wq(vm.pe.image_base + slot, pc)
            vm.hook(pc, apis[name])
    return vm


def legacy(symbols):
    names = defaultdict(set)
    for raw, pc in symbols:
        if any(key in raw for key in ('__inner_init', '__register_', 'registry9callbacks')):
            name = pretty(re.sub(r'17h[0-9a-f]{16}E$', 'E', raw.partition('.llvm.')[0])).replace('..', '::')
            names[name[1:] if name.startswith('_<') else name].add(pc)
    return names


@dataclass
class Target:
    system: str
    vm: object
    registry: int
    names: int
    symbols: dict
    array: int = 0
    selected: list[int] | None = None
    locks: dict | None = None

    def initializers(self):
        if self.selected is not None:
            return self.selected
        if self.array:
            return [self.vm.rq(self.array + 8*i) for i in range(48)]
        return sorted(p for s, pcs in self.symbols.items() for p in pcs
                      if s.startswith('graphwarrust::') and s.endswith(INIT))

    def locked(self, base):
        if self.locks is not None:
            return self.locks[self.vm.rq(base)]
        return self.vm.rq(base) == 1


def targets(elf, sites):
    yield Target('linux', classdb_sites.registration_machine(sites), 0x9c1810, 0x9c1788, {}, 0x9ba218)
    yield Target('android', AndroidOracle(), 0x8b4ba8, 0x8b4b00,
                 legacy((s, p) for s, p, _ in elf.symbols()), 0x8ae9d0)
    v = windows()
    yield Target('windows', v, 0x1814bcfb0, 0x1814bcee8,
                 legacy((s, p) for p, names in v.text.items() for s in names))
    for arch, m in images().items():
        v = MachMachine(m, lse=True)
        locks = {}
        mac_imports(v, mutexes=locks, random_bytes=bytes(range(16)))
        reg, names = {'x86_64': (0x7c91f8, 0x7c9228), 'arm64': (0x768dc0, 0x768df0)}[arch]
        yield Target('macos-' + arch, v, reg, names, m.names, locks=locks)


def player(path):
    """Use .init_array entries matching this crate, with class cache/registry from nm."""
    names = defaultdict(set)
    for line in subprocess.check_output(['nm', '-C', '--defined-only', path], text=True).splitlines():
        addr, _, name = line.split(' ', 2)
        names[name].add(int(addr, 16))

    class Player(emu.Emu):
        invoke = LinuxOracle.invoke

    with patch.object(emu, 'SO', str(path)):
        v = Player()
    reg, = names['godot_core::private::__GODOT_SHARD_REGISTRY']
    cache, = names['godot_core::meta::class_id::CLASS_ID_CACHE']
    t = Target('player', v, reg + 16, cache + 24, names)
    section = addr_probe.Elf(str(path)).sec('.init_array')
    entries = [v.rq(section['addr'] + p) for p in range(0, section['size'], 8)]
    t.selected = player_initializers(names, entries)
    return t


def initialize(t, pcs):
    v = t.vm
    rows, vectors = defaultdict(dict), {}
    writes = []

    def write(uc, access, addr, size, value, data):
        if size == 8 and value == 1:
            writes.append(addr)

    _require(len(set(pcs)) == len(pcs) == 48 and v.rq(t.registry + 8) == 0)
    hook = v.uc.hook_add(UC_HOOK_MEM_WRITE, write)
    for pc in pcs:
        writes.clear()
        count = v.rq(t.registry + 8)
        v.invoke(pc)
        diff = v.rq(t.registry + 8) - count
        if diff == 0:
            # A pair of 24-byte Vec<fn()> tails, initially empty. The identity
            # of this writer is recovered later by following a registered thunk.
            q, = [a for a in writes if a + 24 in writes]
            _require(q not in vectors)
            for p in (q, q + 24):
                _require(v.rq(p - 16) == 4 and v.rq(p) == 1)
            vectors[q] = pc, v.rq(v.rq(q - 8)), v.rq(v.rq(q + 16))
        else:
            _require(diff == 1)
            item = v.rq(t.registry) + 120*count
            tag = v.rq(item) & 255
            entry = v.rq(t.names) + 40*(v.rq(item + 112) & 0xffff)
            cls = v.rd(v.rq(entry + 8), v.rq(entry + 16)).decode()
            _require(tag in range(3) and tag not in rows[cls])
            rows[cls][tag] = pc
            for off, name in CALLBACKS[tag]:
                rows[cls][name] = v.rq(item + off)
    v.uc.hook_del(hook)
    _require(len(rows) == len(vectors) == 12 and v.rq(t.registry + 8) == 36)
    return rows, vectors


def dispatch(t, cls, row, vectors, drivers):
    v = t.vm
    trace = []
    lengths = {q + i: q for q in vectors for i in (0, 24)}
    callbacks = {cb for _, *cbs in vectors.values() for cb in cbs}

    offset = 32 if t.locks is not None else 24

    def read(uc, access, addr, size, value, data):
        if addr in lengths:
            trace.append(('read', addr, size))

    def enter(uc, addr, size, data):
        if addr in drivers:
            trace.append(('driver', addr))
        if addr in callbacks:
            # All versions hold the per-class guard while invoking the callback.
            _require(t.locked(lengths[trace[-1][1]] - offset))
            trace.append(('callback', addr))
            if t.system == 'linux':
                v.pc = addr
            # Stop at the callback boundary outside the original Linux build.
            elif t.system in ('android', 'macos-arm64'):
                uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))
            else:
                sp = uc.reg_read(x86.UC_X86_REG_RSP)
                uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)
                uc.reg_write(x86.UC_X86_REG_RIP, v.rq(sp))

    v.owner = cls
    hooks = [v.uc.hook_add(UC_HOOK_MEM_READ, read), v.uc.hook_add(UC_HOOK_CODE, enter)]
    v.invoke(row['register_user_methods_constants'])
    for h in hooks:
        v.uc.hook_del(h)
    methods, constants = trace[0][1], trace[3][1]
    q = trace[1][1]
    writer, first, second = vectors[q]
    _require(trace == [('driver', methods), ('read', q, 8), ('callback', first),
                     ('driver', constants), ('read', q + 24, 8), ('callback', second)])
    _require(methods != constants and not t.locked(q - offset))
    return writer, q - offset, methods, constants, first, second


def empty(v, system, pc):
    # RET, or a balanced frame setup and teardown followed by RET.
    if system in ('android', 'macos-arm64'):
        return v.rd(pc, 4) == bytes.fromhex('c0035fd6')
    return v.rd(pc, 1) == b'\xc3' or v.rd(pc, 6) == bytes.fromhex('554889e55dc3')


def check_scalar_free(t, rows):
    """Run each registered free on unborrowed storage with one surviving Rc."""
    v = t.vm
    if t.system == 'linux':
        dealloc = v.rq(0x9ba5a0)
        _require(dealloc == 0x528070)
    else:
        dealloc, = t.symbols['__rustc::__rust_dealloc']
    frees = []

    def release(uc):
        frees.append(tuple(uc.reg_read(r) for r in
                           (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX)))

    v.hook(dealloc, release)
    for cls in SCALAR_CONTROLS:
        storage, cell, base = v.alloc(40), v.alloc(80), v.alloc(32)
        v.wr(storage, struct.pack('<5Q', cell, base, 0, 0, 0))
        v.wr(cell, struct.pack('<Q', base) + bytes(72))
        v.wr(base, struct.pack('<4Q', 3, 1, 0, 0))
        frees.clear()
        v.invoke(rows[cls]['free'], 0, storage)
        _require(v.rd(storage + 32, 1) == b'\x01' and v.rq(base) == 1, (t.system, cls))
        _require(frees == [(cell, 80, 8), (storage, 40, 8)], (t.system, cls, frees))


def audit(t, modules, sites):
    pcs = t.initializers()
    rows, vectors = initialize(t, pcs)
    api = classdb_sites.api_table()
    _require(set(rows) == set(modules) == set(api))
    if t.system == 'linux':
        # Use only hard file and line data. The hybrid name suggestions are
        # specifically what this probe must not rely on.
        def registrar(uc, pc, size, data):
            t.vm.pc = pc

        t.vm.uc.hook_add(UC_HOOK_CODE, registrar, begin=0x4e4ac0, end=0x4e4ac0)
        locs = {int(r[0], 16): (r[3], r[4]) for r in (
                line.split('\t') for line in (OUT.parent / 'boundary_audit.tsv').read_text().splitlines()
                if line.startswith('0x'))}
    found = set()
    owners = {}
    v = t.vm
    for cls, r in sorted(rows.items()):
        module, storage = modules[cls]
        if t.system == 'player':
            owner, initializers = player_binding(t.symbols, module, cls, r[0])
            owners[cls] = owner
        else:
            path = 'graphwarrust::' + module
            owner = path + '::' + cls
            initializers = t.symbols.get(path + INIT, set())
        if t.system == 'linux':
            drivers = {pc for pc in locs if locs[pc] == locs[r[1]] and pc not in pcs}
        else:
            name = f'<{owner} as godot_core::obj::traits::cap::ImplementsGodotApi>::__register_'
            methods, = t.symbols[name + 'methods']
            constants, = t.symbols[name + 'constants']
            drivers = {methods, constants}
            for fields in CALLBACKS:
                for _, role in fields:
                    if t.system == 'player' and role == 'free':
                        continue  # Check names and aliases together after resolving every owner.
                    symbol = 'godot_core::registry::callbacks::' + role
                    if t.locks is not None or t.system == 'player':
                        symbol += f'::<{owner}>'
                    # The Linux linker may keep one name for identical no-ops.
                    if t.system == 'player' and (role == 'register_user_rpcs' or
                                                 role == 'register_user_properties' and not api[cls]['properties']):
                        _require(empty(v, t.system, r[role]))
                    else:
                        _require(r[role] in t.symbols[symbol], (t.system, cls, role, hex(r[role])))
        _require(len(drivers) == 2)
        writer, base, m, c, first, second = dispatch(t, cls, r, vectors, drivers)
        _require(empty(v, t.system, second))
        _require(empty(v, t.system, first) == (not api[cls]['methods']))
        _require(writer not in found)
        found.add(writer)
        if t.system == 'linux':
            _require(all(locs[p][0] == f'src/{module}.rs' for p in (r[0], r[1], r[2])))
            _require(locs[writer] == locs[r[1]])
            v.pc = r['register_user_properties']
            v.invoke(v.pc)
        else:
            _require(initializers == {r[0], r[1], r[2], writer}, (cls, initializers))
            _require((m, c) == (methods, constants))
            if t.system == 'android':
                _require(base == storage)
            if t.system == 'player':
                _require(t.symbols[f'<{owner}>::__registration_storage::STORAGE'] == {base})
        addrs = (r[0], r[1], r[2], writer, base, r['register_user_methods_constants'], m, c,
                 first, second, r['register_user_properties'], r['default_get_virtual'], r['free'],
                 r['register_user_rpcs'], r['create'], r['recreate'], r['get_virtual'])
        yield '\t'.join((t.system, module, cls, *map(hex, addrs)))
    _require(len(found) == 12)
    if t.system == 'player':
        player_free_symbols(t.symbols, owners, rows)
    if t.system in ('player', 'linux'):
        check_scalar_free(t, rows)
    if t.system == 'linux':
        expected = {a: (k, role, name, r) for a, k, role, name, _, r in sites if r}
        _require(v.methods == expected)
        _require(v.props == {(k, p): 0x4e4ac0 for k in api for p in api[k]['properties']})


def render(path):
    elf = Elf(find_so())
    modules = {}
    for sym, pc, size in elf.symbols():
        if '__registration_storage' in sym and size == 56:
            crate, module, cls, field, data, _ = pretty(sym).split('::')
            _require((crate, field, data) == ('graphwarrust', '__registration_storage', 'STORAGE'))
            modules[cls] = module, pc
    sites = list(classdb_sites.sites(addr_probe.Ctx(addr_probe.SO_DEFAULT)))
    lines = ['# tools/gdext_registration.py 2.0.60, ELF vaddr / PE VA / Mach-O vmaddr',
             '# system\tmodule\tclass\tStruct\tInherentImpl\tITraitImpl\twriter\tstorage\tthunk'
             '\t__register_methods\t__register_constants\tmethods_cb\tconstants_cb\tproperties_thunk'
             '\tdefault_get_virtual\tfree\tregister_user_rpcs\tcreate\trecreate\tget_virtual']
    for t in targets(elf, sites):
        lines.extend(audit(t, modules, sites))
        print(f'{t.system}: 48 initializers, 36 shards, 12 storage pairs, 24 callback entries')
    _require(len(lines) == 62)
    if path:
        list(audit(player(path), modules, sites))
        print('player: all 12 classes, 48 initializers and 24 callback entries matched')
    return '\n'.join(lines) + '\n'


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    p.add_argument('--player', type=Path)
    args = p.parse_args()
    result = render(args.player)
    if args.write:
        OUT.write_text(result)
    elif OUT.read_text() != result:
        raise SystemExit(f'stale {OUT.name}')
