#!/usr/bin/env python3
"""Run five original entity setup paths on the 11 pinned images.

Supply get_module results, empty tables and OS services. Trace nested calls,
check the circular queue and tables without executing any subscribers.
"""
import struct
from itertools import islice

from unicorn import UC_HOOK_CODE

from entity_setup import ENTRIES, LOOKUPS
from game_state_platforms import GSM, HIGH, NAME, platforms
from linux_oracle import ROOT, LinuxOracle
from macos_closures import direct_calls
from macos_machine import MachMachine, mac_imports
from manager_callbacks import seed_map
from manager_identity import current_id, u32
from module_container_oracle import AndroidOracle
from roster_platforms import hook_registry, load, mac_counter
from windows_machine import WindowsMachine

METHODS = dict(add='add_soldier_to_player', remove='remove_soldier_from_player',
               count='set_player_num_soldiers', target='add_target', alive='set_all_alive')
EFFECTS = {1: 'DeathEffect', 2: 'SparkEffect', 3: 'AshEffect'}
STYLE = {51: 'SkinGraphicsInfo', 53: 'FaceGraphicsInfo', 55: 'HatGraphicsInfo'}


def sites(vm, push):
    if isinstance(vm, LinuxOracle):
        return ENTRIES, LOOKUPS, 0x9c10c0
    if isinstance(vm, AndroidOracle):
        return (dict(add=0x4aaab4, remove=0x4acb34, count=0x4ac520, target=0x4a5704, alive=0x4a6de4),
                (0x4a2d38, 0x4a43dc, 0x4a4dec, 0x4a2830, 0x4a4158, 0x4a48e4), 0x8b4378)
    if isinstance(vm, WindowsMachine):
        vm.memory_imports()
        rvas = dict(add=0x59b60, remove=0x5bad0, count=0x5b5f0, target=0x54a70, alive=0x561b0)
        entries = {k: vm.method(GSM, n, rvas[k]) for k, n in METHODS.items()}
        slots = tuple(vm.pe.image_base + r for r in (0x52470, 0x53910, 0x52680, 0x532e0, 0x54150, 0x52050))
        return entries, slots, current_id()
    image = vm.image
    entries = {k: image.one(NAME + n) for k, n in METHODS.items()}

    def calls(key, n):
        return [to for _, to in islice(direct_calls(image, entries[key]), n)]

    s, team, graphics, effect, owned = calls('add', 5)
    target, g, e, _, send, t = calls('target', 6)
    life, s2, set_alive, target2, again = calls('alive', 5)
    assert (s, graphics, effect, team, target, push, set_alive) == (s2, g, e, t, target2, send, again)
    assert calls('remove', 2) == [s, owned]
    count = calls('count', 5)
    assert count[:2] == [s, owned] and count[3:] == [entries['add'], entries['remove']]
    mac_imports(vm, random_bytes=bytes(16), mutexes={})
    counter = mac_counter(image, image.one(NAME + 'request_new_player'))
    return entries, (s, team, graphics, effect, target, life), counter


def string(vm, ptr):
    cap, data, length = struct.unpack('<3Q', vm.rd(ptr, 24))
    assert cap >= length and data
    return vm.rd(data, length).decode('utf-8') if length else ''


def appearance(vm, value):
    if value is None:
        return {}
    raw = value.encode('utf-8')
    ptr = vm.alloc(len(raw)) if raw else 1
    if raw:
        vm.wr(ptr, raw)
    return {47: struct.pack('<I4x3Q', 47, len(raw), ptr, len(raw))}


def event(vm, ptr):
    tag = vm.rq(ptr) - HIGH
    key = u32(vm, ptr + 8)
    if tag == 14:
        return dict(EntityRemoved=dict(entity_id=key))
    if tag == 15:
        return dict(SoldierInfo=dict(soldier_id=key, player_id=u32(vm, ptr + 12)))
    if tag == 23:
        return dict(TargetInfo=dict(target_id=key))
    if tag == 24:
        return dict(TeamInfo=dict(entity_id=key, team=('Team1', 'Team2')[vm.rd(ptr + 12, 1)[0]]))
    if tag == 27:
        assert vm.rd(ptr + 12, 1) == b'\1'
        return dict(LifeInfo=dict(entity_id=key, alive=True))
    if tag in STYLE:
        return {STYLE[tag]: dict(entity_id=u32(vm, ptr + 32), graphics_str=string(vm, ptr + 8))}
    assert tag == 56, tag
    return dict(EntityEffectInfo=dict(entity_id=key, effect_type=EFFECTS[vm.rd(ptr + 12, 1)[0]]))


def buckets(vm, table, width=8):
    return {u32(vm, b): b for b in LinuxOracle.buckets(vm, table, width)}


def validate(vm, step, got, soldiers, targets, removed):
    expected = step['events']
    assert len(got) == len(expected)
    if step['op'] == 'alive':
        keys = list(buckets(vm, soldiers)) + list(buckets(vm, targets, 4))
        assert keys == [e['LifeInfo']['entity_id'] for e in got]
        assert sorted(keys) == sorted(e['LifeInfo']['entity_id'] for e in expected)
        assert all(e['LifeInfo']['alive'] is True for e in expected)
    elif got and 'EntityRemoved' in expected[0]:
        owner = step['args'][0]
        local = [k for k, v in buckets(vm, soldiers).items() if u32(vm, v + 4) == owner][-1]
        assert got == [dict(EntityRemoved=dict(entity_id=local))] * len(expected)
        assert expected == [expected[0]] * len(got)
        removed.extend([local] * len(got))
    else:
        assert got == expected, (step, got)
    assert len(removed) == len(step['removed'])


def check(linux, name, vm, push, rows):
    mac = isinstance(vm, MachMachine)
    a64 = isinstance(vm, AndroidOracle) or (mac and vm.arm)
    entries, slots, counter = sites(vm, push)
    root, queue, buf, pending = (vm.alloc(n) for n in (296, 88, 64 * 72, 32))
    vm.wr(queue, struct.pack('<11Q', 7, 1, 0, 64, buf, 63, 0, 0, 8, 0, 0))
    refs = [vm.alloc(208) for _ in slots]
    for rc in refs:
        vm.wr(rc, struct.pack('<6Q', 1, 4, 0, rc, queue, 0))
    soldiers, box, graphics, effects, targets, life = [rc + 48 for rc in refs]
    team_rc, life_rc = vm.alloc(96), vm.alloc(144)
    vm.wq(box, team_rc)
    vm.wq(life - 8, life_rc)
    for rc in (team_rc, life_rc):
        vm.wr(rc, struct.pack('<2Q', 2, 1))
    teams = team_rc + (32 if mac else 24)
    alive = life_rc + (32 if mac else 24)
    seen = []

    def held(index):
        # The count loop retains a clone while add/remove fetch a second one.
        return int(op == 'count' and index == 0 and len(seen) > 1)

    def nested(uc, pc, *_):
        seen.append('add' if pc == entries['add'] else 'remove')

    hook_registry(vm, slots, root, refs, a64, seen, held=held)
    for address in (entries['add'], entries['remove']):
        vm.uc.hook_add(UC_HOOK_CODE, nested, begin=address, end=address)
    calls = total = 0
    for row in rows:
        vm.wr(root, bytes(296))
        vm.wr(root + 144, struct.pack('<3Q', 8, pending, 0))
        vm.wq(root + 216, queue)
        vm.wr(counter, struct.pack('<I', row['seed']))
        for table in (soldiers, effects, alive, alive + 48, life):
            seed_map(linux, vm, table, 8, {})
        seed_map(linux, vm, targets, 4, {})
        initial = {} if row['team'] is None else {47: struct.pack('<II', 47, row['team'])}
        seed_map(linux, vm, teams, 8, initial)
        for i, value in enumerate(row['style']):
            seed_map(linux, vm, graphics + i*48, 32, appearance(vm, value))
        removed = []
        for step in row['steps']:
            op = step['op']
            vm.wr(root + 284, bytes((1, 0, 0, 3, step['phase'])))
            seen.clear()
            vm.invoke(entries[op], root, *step['args'])
            assert seen == step['calls'], (name, op, seen, step['calls'])
            assert not vm.rq(queue + 16) and vm.rq(queue + 40) == 63
            assert all(vm.rq(rc) == 1 and not vm.rq(rc + 16) for rc in refs)
            assert u32(vm, counter) == step['cursor']
            assert vm.rd(root + 288, 1) == bytes([step['phase']])
            count = vm.rq(queue + 48)
            assert count <= 30
            got = [event(vm, buf + ((63 + i) % 64) * 72) for i in range(count)]
            vm.wq(queue + 48, 0)
            validate(vm, step, got, soldiers, targets, removed)
            assert vm.rq(root + 160) == len(removed)
            assert [u32(vm, pending + i*4) for i in range(len(removed))] == removed
            for ev in got:
                key, data = next(iter(ev.items()))
                if key == 'SoldierInfo':
                    ptr = buckets(vm, soldiers)[data['soldier_id']]
                    assert u32(vm, ptr + 4) == data['player_id']
                elif key == 'TargetInfo':
                    assert data['target_id'] in buckets(vm, targets, 4)
                elif key == 'TeamInfo':
                    ptr = buckets(vm, teams)[data['entity_id']]
                    assert vm.rd(ptr + 4, 1)[0] == ('Team1', 'Team2').index(data['team'])
                elif key in STYLE.values():
                    table = graphics + list(STYLE.values()).index(key) * 48
                    ptr = buckets(vm, table, 32)[data['entity_id']]
                    assert string(vm, ptr + 8) == data['graphics_str']
                elif key == 'LifeInfo':
                    assert vm.rd(buckets(vm, alive)[data['entity_id']] + 4, 1) == b'\1'
                elif key == 'EntityEffectInfo':
                    ptr = buckets(vm, effects)[data['entity_id']]
                    assert EFFECTS[vm.rd(ptr + 4, 1)[0]] == data['effect_type']
            calls += 1
            total += count
    print(name, calls, 'steps', total, 'events', flush=True)


def main():
    rows = load('entity_setup')
    linux = LinuxOracle()
    for name, vm, _, _, targets in platforms(True, lse=True):
        check(linux, name, vm, targets[0], rows)


if __name__ == '__main__':
    main()
