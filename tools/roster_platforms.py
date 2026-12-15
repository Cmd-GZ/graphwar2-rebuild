#!/usr/bin/env python3
"""Replay the three original roster methods with a common registry and RNG.

Run real player, team, color and soldier table code, including queue writes.
The four registry getters, thread-local RNG and OS facilities are supplied.
Soldier steps set preconditions, not part of the cross-platform claim.
"""
import json
import struct
from itertools import islice

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64
from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

import guest_random
from color_selection import mac_spec
from game_state_platforms import GSM, HIGH, NAME, platforms
from linux_oracle import ROOT, LinuxOracle
from macos_closures import direct_calls
from macos_machine import MachMachine, mac_imports
from manager_callbacks import seed_map
from manager_identity import current_id, u32
from module_container_oracle import AndroidOracle
from windows_machine import WindowsMachine

MASK = (1 << 32) - 1
NAMES = ('request_new_player', 'request_change_team', 'request_remove_player')


def mac_counter(image, entry):
    """Get the data target of the one atomic ID increment, in this build."""
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if image.arch == 'arm64' else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    ins = list(md.disasm(image.span(entry), entry))
    if image.arch == 'arm64':
        i, = [i for i, op in enumerate(ins) if op.mnemonic == 'ldadd']
        page, add, one = ins[i-3:i]
        assert (page.mnemonic, add.mnemonic, one.mnemonic) == ('adrp', 'add', 'mov')
        assert page.op_str.startswith('x8,') and add.op_str.startswith('x8, x8,')
        assert one.op_str == 'w9, #1' and ins[i].op_str.endswith('[x8]')
        return page.operands[1].imm + add.operands[2].imm
    op, = [i for i in ins if i.mnemonic == 'lock xadd']
    assert 'rip' in op.op_str
    return op.address + op.size + op.operands[0].mem.disp


def sites(vm, push):
    # Lookup order in the tuple: players, teams, colors, soldiers.
    if isinstance(vm, LinuxOracle):
        return ((0x4739c0, 0x473e50, 0x475590), (0x46d8c0, 0x46e7a0, 0x46dd00, 0x46e580),
                0x9c10c0, 0x750180)
    if isinstance(vm, AndroidOracle):
        return ((0x4a9894, 0x4a9f5c, 0x4ab7a8), (0x4a3c50, 0x4a43dc, 0x4a20a4, 0x4a2d38),
                0x8b4378, 0x6c7ff8)
    if isinstance(vm, WindowsMachine):
        vm.memory_imports()
        entry = tuple(vm.method(GSM, n, r) for n, r in zip(NAMES, (0x58d70, 0x59220, 0x5a750)))
        get = tuple(vm.pe.image_base + r for r in (0x52cb0, 0x53910, 0x530d0, 0x52470))
        return entry, get, current_id(), vm.pe.image_base + 0x4afc20
    image = vm.image
    entry = tuple(image.one(NAME + n) for n in NAMES)

    def calls(index, count):
        return [d for _, d in islice(direct_calls(image, entry[index]), count)]

    p, _, send, t, choose, add, c, paint = calls(0, 8)
    t2, read, add2, c2, paint2, s, _, add3 = calls(1, 8)
    assert (t, add, c, paint) == (t2, add2, c2, paint2) and add == add3
    assert calls(2, 3)[::2] == [p, push] and send == push
    team = '<graphwarrust::graphwar_team_manager::GraphwarTeamManager>::'
    assert [choose, read, add] == [image.one(team + n) for n in ('get_most_empty_team', 'get_team', 'add_to_team')]
    _, color, thread, _ = mac_spec(image)
    assert paint == color
    mac_imports(vm, random_bytes=bytes(16), mutexes={})
    return entry, (p, t, c, s), mac_counter(image, entry[0]), thread


def hook_registry(vm, slots, root, refs, a64, seen, *, held=None):
    def lookup(uc, pc, *_):
        index = slots.index(pc)
        seen.append(index)
        reg = arm.UC_ARM64_REG_X0 if a64 else (
            x86.UC_X86_REG_RCX if isinstance(vm, WindowsMachine) else x86.UC_X86_REG_RDI)
        assert uc.reg_read(reg) == root + 224
        rc = refs[index]
        count = 1 + (held(index) if held else 0)
        assert vm.rq(rc) == count and not vm.rq(rc + 16)
        vm.wq(rc, count + 1)
        if a64:
            uc.reg_write(arm.UC_ARM64_REG_X0, rc)
            uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            uc.reg_write(x86.UC_X86_REG_RAX, rc)
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)
            uc.reg_write(x86.UC_X86_REG_RIP, vm.rq(sp))

    for address in slots:
        vm.uc.hook_add(UC_HOOK_CODE, lookup, begin=address, end=address)


def fill_pools(linux, vm, table):
    entries = {}
    for row in load('color_selection'):
        team = row['team']
        data = vm.alloc(24)
        vm.wr(data, b''.join(bytes(rgb) for rgb in row['palette']))
        entries[team] = struct.pack('<B7x3Q', team, 8, data, 6)
    seed_map(linux, vm, table, 32, entries, hash_one=0x47e020)


def load(key):
    return [json.loads(l) for l in (ROOT / f'fixtures/{key}_truth.jsonl').read_text().splitlines()]


def stream(vm, q, buffer):
    assert not vm.rq(q + 16) and vm.rq(q + 40) == 15
    count = vm.rq(q + 48)
    assert count <= 8
    result = []
    for i in range(count):
        ptr = buffer + (15 + i) % 16 * 72
        tag = vm.rq(ptr) - HIGH
        key = u32(vm, ptr + 8)
        if tag == 13:
            result.append(dict(PlayerInfo=dict(player_id=key, connection_id=u32(vm, ptr+12))))
        elif tag == 24:
            team = ('Team1', 'Team2')[vm.rd(ptr + 12, 1)[0]]
            result.append(dict(TeamInfo=dict(entity_id=key, team=team)))
        elif tag == 61:
            rgb = dict(zip('rgb', vm.rd(ptr + 12, 3)))
            result.append(dict(ColorInfo=dict(entity_id=key, color=rgb)))
        elif tag == 72:
            result.append(dict(BanConnectionRequest=dict(
                player_connection_id=key, leader_connection_id=u32(vm, ptr + 12))))
        else:
            assert tag == 14, tag
            result.append(dict(EntityRemoved=dict(entity_id=key)))
    vm.wq(q + 48, 0)
    return result


def pack_rows(rows):
    return {k: struct.pack('<II', k, v) for k, v in rows.items()}


def check(linux, name, vm, push, rows):
    mac = isinstance(vm, MachMachine)
    a64 = isinstance(vm, AndroidOracle) or (mac and vm.arm)
    addresses, slots, counter, thread = sites(vm, push)
    entries = dict(zip(('join', 'change', 'remove'), addresses))
    assert u32(vm, counter) == 1
    root, queue, buf, removed = (vm.alloc(n) for n in (296, 88, 16 * 72, 32))
    vm.wr(queue, struct.pack('<11Q', 6, 1, 0, 16, buf, 15, 0, 0, 8, 0, 0))
    refs = [vm.alloc(160) for _ in range(4)]
    for rc in refs:
        vm.wr(rc, struct.pack('<6Q', 1, 4, 0, rc, queue, 0))
    players, box, colors, soldiers = [rc + 48 for rc in refs]
    data = vm.alloc(96)
    vm.wq(box, data)
    vm.wr(data, struct.pack('<2Q', 2, 1) + bytes(80))
    teams = data + (32 if mac else 24)
    fill_pools(linux, vm, colors + 48)
    seen = []
    hook_registry(vm, slots, root, refs, a64, seen)
    rng, core = guest_random.attach(vm, thread, a64, bytes(range(32)))
    pristine = vm.rd(rng, 0x168)
    cursors = []
    event_count = 0
    for row in rows:
        vm.wr(root, bytes(296))
        vm.wr(root + 144, struct.pack('<3Q', 8, removed, 0))
        vm.wq(root + 216, queue)
        vm.wr(counter, struct.pack('<I', row['seed']))
        vm.wr(rng, pristine)
        for table in (players, teams, colors, soldiers):
            seed_map(linux, vm, table, 8, {})
        owners = {}
        for step in row['steps']:
            op, key, phase = step['op'], step['arg'], step['phase']
            if op == 'soldier':
                # Import the observed owner and team only. Preserve the prior player entries.
                sid = step['events'][0]['SoldierInfo']['soldier_id']
                assert sid == u32(vm, counter) and step['cursor'] == sid + 1
                owners[sid] = key
                seed_map(linux, vm, soldiers, 8, pack_rows(owners))
                prior = {u32(vm, b): vm.rd(b, 8) for b in LinuxOracle.buckets(vm, teams, 8)}
                team = step['events'][1]['TeamInfo']['team']
                prior[sid] = struct.pack('<IB3x', sid, ('Team1', 'Team2').index(team))
                seed_map(linux, vm, teams, 8, prior)
                vm.wr(counter, struct.pack('<I', sid + 1))
                continue
            vm.wr(root + 284, bytes((1, 0, step['lock'], 3, phase)))
            seen.clear()
            vm.invoke(entries[op], root, key)
            if op == 'join':
                pair = ((arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1) if a64
                        else (x86.UC_X86_REG_RAX, x86.UC_X86_REG_RDX))
                tag, value = (vm.uc.reg_read(reg) & MASK for reg in pair)
                assert tag == int(step['result'] is not None), (name, tag)
                if tag:
                    assert value == step['result']
            got = stream(vm, queue, buf)
            want = step['events']
            if op == 'change' and len(want) > 2:
                order = [u32(vm, p) for p in LinuxOracle.buckets(vm, soldiers, 8) if u32(vm, p+4) == key]
                assert order == [v['TeamInfo']['entity_id'] for v in got[2:]]
                by_id = lambda v: v['TeamInfo']['entity_id']
                want = want[:2] + sorted(want[2:], key=by_id)
                got = got[:2] + sorted(got[2:], key=by_id)
            assert got == want, (name, row['case'], step, got)
            lookups = {'join': [0, 1, 2], 'change': [1, 2, 3], 'remove': [0]}[op]
            assert seen == (lookups if got else lookups[:1] if phase == 1 else []), seen
            assert all(vm.rq(rc) == 1 and not vm.rq(rc+16) for rc in refs)
            assert u32(vm, counter) == step['cursor']
            assert vm.rq(root+160) == len(step['removed'])
            assert [u32(vm, removed+4*i) for i in range(vm.rq(root+160))] == step['removed']
            assert vm.rd(root+288, 1) == bytes([phase])
            used = guest_random.cursor(vm, rng, core) if vm.rq(core+32) else 0
            cursors.append(used)
            event_count += len(got)
    print(name, len(cursors), 'requests,', event_count, 'events, final cursor', cursors[-1], flush=True)
    return cursors


def main():
    rows = load('roster_requests')
    linux = LinuxOracle()
    baseline = None
    for name, vm, _, _, targets in platforms(True, lse=True):
        cursors = check(linux, name, vm, targets[0], rows)
        if name == 'Linux':
            baseline = cursors
        else:
            assert cursors == baseline, name


if __name__ == '__main__':
    main()
