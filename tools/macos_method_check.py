#!/usr/bin/env python3
"""Run recorder, obstacle and input methods in both supplied 2.0.60 slices.

Execute the real subscriber, WeakCaller, clone and buffer transitions. Supply a
clock lookup and stop at save_game, where the Linux save fixture checks I/O.
For get_image and substr, only the platform imports are substituted.
"""
import argparse
import hashlib
import json
import struct

from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm

from macos_closures import direct_calls
from macos_machine import MachMachine, mac_imports
from macos_symbols import ROOT, images

FIX = ROOT / 'fixtures'
SUBSTR = FIX / 'input_substr.jsonl'
REC = '<graphwarrust::graphwar_game_recorder::GraphwarGameRecorder>::'


def recorder(m):
    vm = MachMachine(m, lse=True)
    mac_imports(vm)
    entry = m.one(REC + 'subscribe_to_events::{closure#0}')
    save_event = m.one(REC + 'save_event')
    save_game = m.one(REC + 'save_game')
    lookup = m.one('<graphwarrust::graphwar_module_container::GraphwarModuleContainer>'
                   '::get_module_wk::<graphwarrust::graphwar_tick_handler::GraphwarTickHandler>')
    owner, capture, clock = vm.alloc(80), vm.alloc(8), vm.alloc(96)
    obj, arg = owner + 24, vm.alloc(72)
    vm.wq(capture, owner)
    vm.wr(owner, struct.pack('<3Q', 1, 2, 0))
    vm.wr(obj, struct.pack('<3Q', 0, 8, 0))
    vm.wq(clock, 1)
    tables = [json.loads(s) for s in (FIX / 'event_layout_truth.jsonl').read_text().splitlines()]
    rows = [json.loads(s) for s in (FIX / 'game_recorder_truth.jsonl').read_text().splitlines()]
    # The Linux root_b call leaves an empty vector and the last state Disconnected.
    assert (rows[38]['op'], rows[38]['length'], rows[38]['state']) == ('root_b', 0, 7)
    vm.wr(obj + 48, b'\x07')
    inputs = rows[39:52]
    seen, active, saved = [], [], []

    def observe(uc, pc, *_):
        a, b = [uc.reg_read(r) for r in vm.args[:2]]
        if pc == save_event:
            assert (a, b) == (obj, arg)
            seen.append(vm.rq(b))
            return
        if pc == lookup:
            assert a == obj + 40 and vm.rq(clock) == 1
            vm.wq(clock, 2)
            uc.reg_write(vm.result, clock)
        else:
            assert pc == save_game and a == obj and vm.rd(obj + 48, 1) == b'\x06'
            check_buffer()
            saved.append([r['tick'] for r in active])
            active.clear()
            vm.wq(obj + 16, 0)
        if vm.arm:
            uc.reg_write(vm.pc, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(vm.sp)
            uc.reg_write(vm.pc, vm.rq(sp))
            uc.reg_write(vm.sp, sp + 8)

    for addr in (lookup, save_event, save_game):
        vm.uc.hook_add(UC_HOOK_CODE, observe, begin=addr, end=addr)

    def check_buffer():
        assert vm.rq(obj + 16) == len(active)
        for i, item in enumerate(active):
            p = vm.rq(obj + 8) + 80*i
            assert vm.rd(p + 72, 4) == struct.pack('<I', item['tick'])
            name, body = next(iter(json.loads(item['input']).items()))
            assert vm.rq(p) == tables[tags[name]]['head']
            if name == 'GameStateInfo':
                assert vm.rd(p + 8, 1) == bytes([item['state']])
            elif name == 'EntityRemoved':
                assert vm.rd(p + 8, 4) == struct.pack('<I', body['entity_id'])
            else:
                assert vm.rd(p + 56, 4) == struct.pack('<I', body['owner_id'])
                for off, key in [(8, 'function'), (32, 'corrected_function')]:
                    ptr, n = vm.rq(p + off + 8), vm.rq(p + off + 16)
                    assert ptr not in sources and vm.rd(ptr, n) == body[key].encode()

    tags = {'GameStateInfo': 30, 'FunctionInfo': 35, 'EntityRemoved': 14}
    states = dict(Setup=1, WaitingForFunctions=2, CalculatingResults=3, EndingGame=6, Disconnected=7)
    sources = set()
    for row in inputs:
        assert row['op'] == 'event'
        name, body = next(iter(json.loads(row['input']).items()))
        vm.wr(arg, struct.pack('<Q', tables[tags[name]]['head']) + bytes(64))
        if name == 'GameStateInfo':
            vm.wr(arg + 8, bytes([states[body['game_state']]]))
        elif name == 'EntityRemoved':
            vm.wr(arg + 8, struct.pack('<I', body['entity_id']))
        else:
            vm.wr(arg + 56, struct.pack('<I', body['owner_id']))
            for off, key in [(8, 'function'), (32, 'corrected_function')]:
                text = body[key].encode()
                p = vm.alloc(len(text))
                vm.wr(p, text)
                sources.add(p)
                vm.wr(arg + off, struct.pack('<QQQ', len(text), p, len(text)))
        vm.wr(clock + 88, struct.pack('<I', row['tick']))
        active.append(row)
        before = len(saved)
        vm.invoke(entry, capture, arg)
        assert len(saved) - before == int('path' in row)
        assert vm.rq(clock) == 1 and vm.rd(owner, 24) == struct.pack('<3Q', 1, 2, 0)
        assert vm.rq(obj + 16) == row['length'] and vm.rd(obj + 48, 1) == bytes([row['state']])
        if not row['length']:
            active.clear()
        check_buffer()
    assert len(seen) == len(inputs) == 13 and saved == [[3, 4, 4, 5], [8, 9], [10, 11, 12]]
    print(f'{m.arch} {entry:#x} -> save_event {save_event:#x}: {len(seen)} events, save ticks {saved}')


def obstacle(m):
    vm = MachMachine(m, lse=True)
    locks = {}
    allocated = mac_imports(vm, mutexes=locks)
    entry = m.one('<graphwarrust::graphwar_obstacle_manager::GraphwarObstacleManager>::get_image')
    update = m.one('<graphwarrust::obstacle_drawer::ObstacleDrawer>::update')
    assert [site for site, dst in direct_calls(m, update) if dst == entry] == [
        0xd1464 if vm.arm else 0xb286c]
    manager, arc, out = vm.alloc(80), vm.alloc(64), vm.alloc(24)
    vm.wq(manager + 24, arc)
    vm.wr(arc, struct.pack('<QQ', 1, 1))
    buf = vm.alloc(600000)
    for data in (b'', b'\x00\x01\x02\x05\xff', bytes(range(250)) * 2400):
        vm.wr(buf, data)
        vm.wr(arc + 32, struct.pack('<QQQ', 600000, buf, len(data)))
        if vm.arm:
            vm.uc.reg_write(arm.UC_ARM64_REG_X8, out)
            vm.invoke(entry, manager)
        else:
            vm.invoke(entry, out, manager)
        capacity, ptr, length = struct.unpack('<3Q', vm.rd(out, 24))
        assert capacity == length == len(data) and ptr != buf
        assert locks == {vm.rq(arc + 16): False}
        if length:
            assert allocated[ptr] == length
            vm.wr(buf, bytes([data[0] ^ 255]))
            assert vm.rd(ptr, length) == data
    print(f'{m.arch} get_image {entry:#x}: 0, 5 and {length} bytes, independent copies')


def substrings(m):
    vm = MachMachine(m, lse=True)
    mac_imports(vm)
    prefix = '<graphwarrust::graphwar_function_input::GraphwarFunctionInput>::'
    entry = m.one(prefix + 'substr')
    for action in ('move_caret_left', 'move_caret_right', 'delete_token_at_caret',
                   'delete_token_after_caret'):
        sites = [pc for pc, dst in direct_calls(m, m.one(prefix + action)) if dst == entry]
        assert len(sites) == 4, (m.arch, action, sites)
    buf, out = vm.alloc(512), vm.alloc(24)
    rows = []
    for text, start, count in [
        ('', 0, 5), ('xsqrt(x)', 1, 5), ('aβsin(x)', 2, 4), ('🙂中abs', 2, 3),
        ('ln', 0, 2), ('a12β😀xy', 2, 3), ('a12β😀xy', 5, 3), ('a12β😀xy', 7, 1),
        ('a12β😀xy', 8, 3), ('a12β😀xy', 1, 0), ('x', 0, 0), ('x\u0301y', 1, 1),
        ('汉字a' * 22, 33, 15), ('a' * 35 + 'cos(', 35, 4), ('a\0b', 1, 2),
    ]:
        data = text.encode()
        vm.wr(buf, data)
        vm.invoke(entry, out, buf, len(data), start, count)
        ptr, length = vm.rq(out + 8), vm.rq(out + 16)
        assert length <= len(data)
        rows.append([text, start, count, vm.rd(ptr, length).decode() if length else ''])
    print(f'{m.arch} substr {entry:#x}: {len(rows)} cases')
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError('enable Python assertions')
    results = {}
    for arch, m in images().items():
        recorder(m)
        obstacle(m)
        results[arch] = substrings(m)
    assert results['arm64'] == results['x86_64']
    raw = ''.join(json.dumps(r, ensure_ascii=False, separators=(',', ':')) + '\n'
                  for r in results['arm64']).encode()
    if args.write:
        SUBSTR.write_bytes(raw)
    elif SUBSTR.read_bytes() != raw:
        raise SystemExit('input_substr.jsonl differs from the supplied Mach-O slices')
    print(f'{SUBSTR.name}: {hashlib.sha256(raw).hexdigest()}')


if __name__ == '__main__':
    main()
