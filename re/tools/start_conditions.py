#!/usr/bin/env python3
"""Check the original setup decision and four game state setters.

Supply the registry and the OS. Run get_team and the event queue, intercept
terrain generation and start_game at their actual per-build call boundaries.
"""
import struct
from itertools import islice, product

from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from entity_setup_platforms import buckets, string
from game_state_platforms import GSM, HIGH, NAME, platforms
from linux_oracle import ROOT, LinuxOracle, fixture_mode, jsonl
from macos_closures import direct_calls
from macos_machine import MachMachine, mac_imports
from manager_callbacks import seed_map
from manager_identity import u32
from module_container_oracle import AndroidOracle
from roster_platforms import hook_registry
from windows_machine import WindowsMachine

OUT = ROOT / 'fixtures/start_conditions_truth.jsonl'
GEN = ('graphwar_level_generator', 'GraphwarLevelGenerator')
SETTERS = ('set_turn_limit', 'set_lock', 'set_name', 'set_turn_count')
MASK = (1 << 32) - 1


def sites(vm):
    if isinstance(vm, LinuxOracle):
        return ((0x474490, 0x3c2120, 0x466d20, 0x46f690), (0x46e7a0, 0x46e580, 0x46ee00),
                (0x472400, 0x477fa0, 0x478010, None), True)
    if isinstance(vm, AndroidOracle):
        return ((0x4aa614, 0x499798, 0x3db780, 0x4a5b38), (0x4a43dc, 0x4a2d38, 0x4a4158),
                (0x4a84dc, 0x4ae258, 0x4ae2d4, 0x4a8460), False)
    if isinstance(vm, WindowsMachine):
        base = vm.pe.image_base
        team = ('graphwar_team_manager', 'GraphwarTeamManager')
        entries = (vm.method(GSM, 'setup_and_start_game', 0x59730), vm.method(team, 'get_team', 0xce1c0),
                   vm.method(GEN, 'generate_level', 0xd6b90), vm.method(GSM, 'start_game', 0x54d90))
        return (entries, (base + 0x53910, base + 0x52470, base + 0x54150),
                tuple(vm.method(GSM, n, a) for n, a in zip(SETTERS, (0x57970, 0x5d080, 0x5d0f0, 0x57900))), False)
    image = vm.image
    setup, start = (image.one(NAME + n) for n in ('setup_and_start_game', 'start_game'))
    get = image.one('<graphwarrust::graphwar_team_manager::GraphwarTeamManager>::get_team')
    calls = [to for _, to in islice(direct_calls(image, setup), 15)]
    assert calls[3:5] == [get, get]
    custom = calls[9] != start
    gen = image.one('<graphwarrust::' + '::'.join(GEN) + '>::generate_level' + ('_custom' if custom else ''))
    assert (calls[12:15:2] if custom else calls[8:10]) == [gen, start]
    methods = tuple(image.one(NAME + n) if NAME + n in image.names else None for n in SETTERS)
    assert [n for n, addr in zip(SETTERS, methods) if addr is None] == (
        ['set_lock', 'set_turn_count'] if custom else [])
    return (setup, get, gen, start), tuple(calls[:3]), methods, custom


def check_setup(linux, name, vm, root, queue, entries, slots, custom):
    setup, get, gen, start = entries
    mac, win = isinstance(vm, MachMachine), isinstance(vm, WindowsMachine)
    a64 = isinstance(vm, AndroidOracle) or (mac and vm.arm)
    if a64:
        first, second = arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1
    else:
        first, second = vm.ARGS[:2] if win else (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI)
    container, pending, data = vm.alloc(96), vm.alloc(8), vm.alloc(96)
    vm.wr(container, struct.pack('<2Q', 1, 4))
    vm.wq(root + 224, container)
    vm.wr(pending, struct.pack('<I', 989))
    vm.wr(root + 144, struct.pack('<3Q', 2, pending, 0))
    vm.wr(data, struct.pack('<2Q', 2, 1))
    refs = [vm.alloc(96) for _ in slots]
    for rc in refs:
        vm.wr(rc, struct.pack('<6Q', 1, 4, 0, rc, queue, container))
    teams, soldiers, targets = refs
    vm.wq(teams + 48, data)
    table = data + (32 if mac else 24)
    seen = []
    hook_registry(vm, slots, root, refs, a64, seen)

    def record(uc, pc, *_):
        ptr = uc.reg_read(first)
        if pc == get:
            assert ptr == teams + 24 and vm.rq(teams + 16) == 1
            assert vm.rq(soldiers + 16) + vm.rq(targets + 16) == 1
            seen.append(('soldier' if vm.rq(soldiers + 16) else 'target', uc.reg_read(second) & MASK))
            return
        assert all(vm.rq(rc) == 1 and not vm.rq(rc + 16) for rc in refs)
        if pc == gen:
            assert (vm.rq(ptr), vm.rq(ptr + 8)) == (container, queue)
            seen.append('generate')
        else:
            assert ptr == root
            seen.append('start')
        if a64:
            uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)
            uc.reg_write(x86.UC_X86_REG_RIP, vm.rq(sp))

    for address in (get, gen, start):
        vm.uc.hook_add(UC_HOOK_CODE, record, begin=address, end=address)

    cases = [([], []), ([0], []), ([], [1]), ([0, None, 0], [0]), ([1, 1], [None]),
             ([0, 1], []), ([], [1, 0]), ([0], [1]), ([1], [0]), ([None], [0, 1]),
             ([0, 1, 1, 0], [0, None, 1]), ([None, None], [None, None])]
    for ss, ts in cases:
        sids = dict(enumerate(ss, 50))
        tids = dict(enumerate(ts, 100))
        # Players 10 and 11 fill both teams even when there are no entities.
        members = {10: 0, 11: 1, **sids, **tids}
        seed_map(linux, vm, table, 8, {k: struct.pack('<II', k, t) for k, t in members.items() if t is not None})
        seed_map(linux, vm, soldiers + 48, 8, {k: struct.pack('<II', k, 10) for k in sids})
        seed_map(linux, vm, targets + 48, 4, {k: struct.pack('<I', k) for k in tids})
        order = [('soldier', k) for k in buckets(vm, soldiers + 48)]
        order += [('target', k) for k in buckets(vm, targets + 48, 4)]
        for phase, removed in product(range(8), range(2)):
            vm.wr(root + 284, bytes((1, 0, 0, 3, phase)))
            vm.wq(root + 160, removed)
            before = vm.rd(root, 296)
            seen.clear()
            vm.invoke(setup, root)
            assert vm.rd(root, 296) == before
            assert vm.rq(container + 8) == 4 and vm.rq(queue) == 4
            assert all(vm.rq(rc) == 1 and not vm.rq(rc + 16) for rc in refs)
            assert seen[:3] == [0, 1, 2] and seen[3:3+len(order)] == order, (name, seen)
            started = 'start' in seen
            assert seen[3+len(order):] == (['generate', 'start'] if started else [])
            yield dict(soldiers=ss, targets=ts, phase=phase, pending=removed, started=started)


def check_setters(vm, root, queue, buf, methods, allocated):
    limit, lock, set_name, count = methods
    before = dict(allocated or {})
    assert not vm.rq(queue + 48)
    vm.wr(root, struct.pack('<3Q', 0, 1, 0))
    # The queue starts one entry before wrap. Read only payload bytes.
    def write(address, tag, *args):
        vm.invoke(address, root, *args)
        assert vm.rq(queue + 48) == 1 and not vm.rq(queue + 16) and vm.rq(queue + 40) == 15
        ptr = buf + 15 * 72
        assert vm.rq(ptr) == HIGH + tag
        vm.wq(queue + 48, 0)
        return ptr + 8

    changes = {}
    for op, addr, values in [
        ('set_turn_limit', limit, [None, 0, 6, 6, MASK, None]),
        ('set_turn_count', count, [0, 1, 6, 6, MASK, 0]),
        ('set_lock', lock, [False, True, True, False, False]),
        ('set_name', set_name, ['', 'A', 'A', '函数图像', 'Name\0尾', 'x'*257, '']),
    ]:
        if addr is None:
            continue
        trace = []
        for value in values:
            if op == 'set_turn_limit':
                ptr = write(addr, 57, int(value is not None), 0xdeadbeef if value is None else value)
                assert u32(vm, ptr) == u32(vm, root + 200) == int(value is not None)
                result = u32(vm, ptr + 4) if u32(vm, ptr) else None
                if result is not None:
                    assert result == u32(vm, root + 204)
            elif op == 'set_turn_count':
                result = u32(vm, write(addr, 58, value))
                assert result == u32(vm, root + 280)
            elif op == 'set_lock':
                ptr = write(addr, 69, int(value))
                result = vm.rd(ptr, 1)[0]
                assert result == vm.rd(root + 286, 1)[0] == int(value)
                result = bool(result)
            else:
                raw = value.encode()
                key, data = vm.alloc(24), vm.alloc(len(raw)) if raw else 1
                if raw:
                    vm.wr(data, raw)
                    if allocated is not None:
                        layout = len(raw) if isinstance(vm, MachMachine) else (len(raw), 1)
                        allocated[data] = layout
                vm.wr(key, struct.pack('<3Q', len(raw), data, len(raw)))
                ptr = write(addr, 29, key)
                result = string(vm, ptr)
                assert result == string(vm, root) and vm.rq(root + 8) == data
                if raw:
                    assert vm.rq(ptr + 8) != data
                    if allocated is not None:
                        assert allocated.pop(vm.rq(ptr + 8)) == layout
                        assert allocated == {**before, data: layout}
            assert result == value, (op, result, value)
            trace.append(result)
        changes[op] = trace
    assert (allocated or {}) == before
    return changes


def run(linux, name, vm):
    allocated = vm.memory_imports() if isinstance(vm, WindowsMachine) else None
    if isinstance(vm, MachMachine):
        allocated = mac_imports(vm, random_bytes=bytes(16), mutexes={})
    entries, slots, setters, custom = sites(vm)
    root, queue, buf = vm.alloc(296), vm.alloc(88), vm.alloc(16 * 72)
    vm.wr(root, bytes(296))
    vm.wr(queue, struct.pack('<11Q', 4, 1, 0, 16, buf, 15, 0, 0, 8, 0, 0))
    vm.wq(root + 216, queue)
    rows = list(check_setup(linux, name, vm, root, queue, entries, slots, custom))
    changes = check_setters(vm, root, queue, buf, setters, allocated)
    print(name, 'custom' if custom else 'default', len(rows), sum(r['started'] for r in rows),
          {k: len(v) for k, v in changes.items()})
    return rows, changes


def main():
    write = fixture_mode(__doc__)
    linux, rows = LinuxOracle(), None
    traces = {}
    for name, vm, *_ in platforms(True, lse=True):
        result, changes = run(linux, name, vm)
        for key, values in changes.items():
            assert traces.setdefault(key, values) == values
        if name == 'Linux':
            rows = result
        else:
            assert result == rows, name
    assert set(traces) == set(SETTERS)
    jsonl(OUT, rows + [dict(setters=traces)], write)


if __name__ == '__main__':
    main()
