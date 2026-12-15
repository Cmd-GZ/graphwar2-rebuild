#!/usr/bin/env python3
"""Replay the state and result writes against the Linux live-manager fixture.

Run the reset store from start_game, then the full set_state. Intercept the
queue, team query and turn lookup at their ABI boundaries. Use a controlled
turn vector, including a separately allocated old vector which must be freed.
"""
import argparse
from itertools import islice
import json
import struct

from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from linux_oracle import LinuxOracle, ROOT, jsonl
from macos_closures import direct_calls
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from windows_machine import WindowsMachine

GSM = ('graphwar_game_state_manager', 'GraphwarGameStateManager')
NAME = '<graphwarrust::' + '::'.join(GSM) + '>::'
HIGH = 1 << 63
MAX = HIGH * 2 - 1
RESET = {
    '2.0.53': ((0x9af71, x86.UC_X86_REG_R15), (0xf1fcc, arm.UC_ARM64_REG_X23)),
    '2.0.54': ((0xefb21, x86.UC_X86_REG_R15), (0xe11e4, arm.UC_ARM64_REG_X23)),
    '2.0.57': ((0x1279b4, x86.UC_X86_REG_R12), (0xca870, arm.UC_ARM64_REG_X28)),
    '2.0.60': ((0x1800c7, x86.UC_X86_REG_R12), (0x86bf8, arm.UC_ARM64_REG_X28)),
}


def platforms(history, *, lse=False):
    linux = LinuxOracle()
    assert linux.rq(0x9bac80) == 0x3d3530 and linux.rq(0x9ba5a0) == 0x528070
    yield ('Linux', linux, 0x4780c0, (0x46f761, x86.UC_X86_REG_R12, 9),
           (0x3d3530, 0x473520, 0x46ce20, 0x463460, 0x528070))
    yield ('Android', AndroidOracle(), 0x4ae398, (0x4a5be8, arm.UC_ARM64_REG_X22, 12),
           (0x3d7a40, 0x4a93d8, 0x4a2fbc, 0x49aa78, 0x4d93f4))
    win = WindowsMachine()
    base = win.pe.image_base
    yield ('Windows', win, win.method(GSM, 'set_state', 0x5d1b0),
           (base + 0x54e69, x86.UC_X86_REG_R14, 8),
           tuple(base + r for r in (0x18c9c0, 0x58910, 0x52aa0, 0x4b050, 0x1e3160)))
    if history:
        from macos_history import load
        versions, _ = load()
    else:
        versions = {'2.0.60': images()}
    for version, slices in versions.items():
        for image in slices.values():
            entry = image.one(NAME + 'set_state')
            reset, reg = RESET[version][int(image.arch == 'arm64')]
            start = image.one(NAME + 'start_game')
            assert start < reset < start + len(image.span(start))
            calls = islice(direct_calls(image, entry), 7)
            push, alive, get, turn, get_again, turn_again, free = [dst for _, dst in calls]
            assert (get, turn) == (get_again, turn_again)
            assert alive == image.one(NAME + 'get_alive_teams')
            assert push == image.one('<graphwarrust::graphwar_event_queue::GraphwarEventQueue>::add_event')
            assert turn == image.one('<graphwarrust::graphwar_turn_manager::GraphwarTurnManager>::get_current_turn_soldiers')
            yield (f'macOS {image.arch} {version}', MachMachine(image, lse=lse), entry,
                   (reset, reg, 9 if reg == x86.UC_X86_REG_R12 else 8), (push, alive, get, turn, free))


def run(name, vm, entry, reset, sites, cases):
    mac = isinstance(vm, MachMachine)
    win = isinstance(vm, WindowsMachine)
    a64 = isinstance(vm, AndroidOracle) or (mac and vm.arm)
    uc = vm.uc
    if a64:
        pc, sp = arm.UC_ARM64_REG_PC, arm.UC_ARM64_REG_SP
        args = (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2)
        low, high = args[:2]
    else:
        pc, sp = x86.UC_X86_REG_RIP, x86.UC_X86_REG_RSP
        args = vm.ARGS[:3] if win else (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX)
        low, high = x86.UC_X86_REG_RAX, x86.UC_X86_REG_RDX
    root, queue, turns = vm.alloc(296), vm.alloc(88), vm.alloc(96)
    previous, current = vm.alloc(12), vm.alloc(4)
    vm.wr(root, bytes(296))
    vm.wr(queue, struct.pack('<3Q', 2, 1, 0))
    vm.wr(turns, struct.pack('<3Q', 1, 1, 0))
    vm.wr(root + 216, struct.pack('<Q', queue))
    vm.wr(previous, struct.pack('<3I', 9, 9, 10))
    vm.wr(current, struct.pack('<I', 27))
    initial = struct.pack('<3Q', 3, previous, 3)
    replacement = struct.pack('<3Q', 1, current, 1)
    push, alive, get, turn, free = sites
    trace = []

    def intercept(uc, address, *_):
        a, b, c = (uc.reg_read(r) for r in args)
        trace.append(address)
        if address == push:
            assert (a, vm.rq(queue + 16)) == (queue + 24, MAX)
            assert (vm.rq(b), vm.rd(b + 8, 1)) == (HIGH + 30, bytes([phase]))
            assert vm.rd(root + 287, 2) == bytes([old_result, phase])
            assert vm.rd(root + 72, 24) == initial
        elif address == alive:
            assert a == root and vm.rq(queue + 16) == 0
            uc.reg_write(low, case['teams'][0])
            uc.reg_write(high, case['teams'][1])
        elif address == get:
            assert a == root + 224 and vm.rq(queue + 16) == 0
            vm.wr(turns, struct.pack('<Q', 2))
            uc.reg_write(low, turns)
        elif address == turn:
            out, this = (uc.reg_read(arm.UC_ARM64_REG_X8), a) if a64 else (a, b)
            assert this == turns + 24 and vm.rq(turns + 16) == 1
            vm.wr(out, replacement)
            if not a64:
                uc.reg_write(low, out)
        else:
            assert address == free and (a, b, c) == (previous, 12, 4)
        if a64:
            uc.reg_write(pc, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            top = uc.reg_read(sp)
            uc.reg_write(pc, vm.rq(top))
            uc.reg_write(sp, top + 8)

    hooks = [uc.hook_add(UC_HOOK_CODE, intercept, begin=s, end=s) for s in sites]
    start, reg, width = reset
    uc.reg_write(reg, root)
    uc.emu_start(start, start + width, count=5)
    none = vm.rd(root + 287, 1)[0]
    assert uc.reg_read(pc) == start + width and none == (255 if mac else 3)
    for case in cases:
        limit = case['limit']
        vm.wr(root + 200, struct.pack('<II', limit is not None, 17 if limit is None else limit))
        vm.wr(root + 287, bytes([none]))
        assert len(case['states']) == 8
        for phase, expected in enumerate(case['states']):
            trace.clear()
            vm.wr(root + 72, initial)
            old_result = vm.rd(root + 287, 1)[0]
            vm.invoke(entry, root, phase)
            refresh = phase in (2, 4)
            extra = [get, turn, free] if refresh else [alive] if phase == 6 else []
            assert trace == [push, *extra]
            assert vm.rq(queue + 16) == 0 and vm.rq(turns + 16) == 0 and vm.rq(turns) == 1
            assert vm.rd(root + 72, 24) == (replacement if refresh else initial)
            cap, ptr, count = struct.unpack('<3Q', vm.rd(root + 72, 24))
            assert cap == count
            ids = list(struct.unpack(f'<{count}I', vm.rd(ptr, 4 * count)))
            result, state = vm.rd(root + 287, 2)
            expected_state, code, pending = expected
            assert (state, result, ids) == (expected_state, none if code == 3 else code, pending)
    for hook in hooks:
        uc.hook_del(hook)
    print(name, hex(entry), 'reset', hex(none), f'{len(cases)} × 8 state writes and publications')


def windows_setup_requests():
    """Intercept only the three tail targets. Check argument and stack forwarding."""
    vm = WindowsMachine()
    root = vm.alloc(0x200)
    routes = (
        ('request_start_game', 0x590b0, 'setup_and_start_game', 0x59730),
        ('request_add_soldier', 0x59210, 'add_soldier_to_player', 0x59b60),
        ('request_remove_soldier', 0x5b140, 'remove_soldier_from_player', 0x5bad0),
    )
    calls, entries = [], []
    for name, addr, dest, target in routes:
        entries.append((vm.method(GSM, name, addr), dest))

        def record(manager, player, *_, label=dest):
            sp = vm.uc.reg_read(x86.UC_X86_REG_RSP)
            assert sp == vm.SP and vm.rq(sp) == vm.END
            calls.append((label, manager, player & 0xffffffff))

        vm.hook(vm.method(GSM, dest, target), record)
    total = forwarded = 0
    for entry, dest in entries:
        for state in range(8):
            data = b'\xa5' * 0x120 + bytes([state]) + b'\x5a' * 0xdf
            vm.wr(root, data)
            for player in ((0,) if dest == 'setup_and_start_game' else (0, 35, 0xffffffff)):
                calls.clear()
                vm.invoke(entry, root, player)
                assert calls == ([(dest, root, player)] if state == 1 else [])
                assert vm.rd(root, len(data)) == data
                total += 1
                forwarded += len(calls)
    print(f'Windows: {total} requests, {forwarded} tail transfers in Setup')


def linux_labels():
    """Stop before resetting slots, or let None release its borrow and return."""
    vm = LinuxOracle()
    uc = vm.uc
    rc = vm.alloc(320)
    stack = (vm.alloc(0x3000) + 0x1000) & -16
    vm.wq(stack + 0x108 + 6 * 8, 0x3da47b)
    table = 0x1bea50
    assert [table + rel for rel in struct.unpack('<4i', vm.rd(table, 16))] == [
        0x3da305, 0x3da352, 0x3da39b, 0x3daea6]
    writes = []

    def observe(uc, address, *_):
        arg, text, size = [uc.reg_read(reg) for reg in (
            x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX)]
        if address == 0x4061a0:
            assert vm.rd(text, size) == b'upcast_ref'
        else:
            assert arg == stack + (0xb8 if not writes else 0xd8)
            writes.append(vm.rd(text, size).decode() if size else '')
        top = uc.reg_read(x86.UC_X86_REG_RSP)
        uc.reg_write(x86.UC_X86_REG_RSP, top + 8)
        uc.reg_write(x86.UC_X86_REG_RIP, vm.rq(top))

    for site in (0x4061a0, 0x3ec410):
        uc.hook_add(UC_HOOK_CODE, observe, begin=site, end=site)
    rows = []
    for result in range(4):
        for mask in range(4):
            writes.clear()
            vm.wr(rc, struct.pack('<3Q', 2, 1, 1))
            vm.wr(rc + 0x137, bytes([result]))
            uc.reg_write(x86.UC_X86_REG_RSP, stack)
            uc.reg_write(x86.UC_X86_REG_R12, rc)
            uc.reg_write(x86.UC_X86_REG_RAX, 0)
            uc.reg_write(x86.UC_X86_REG_RBP, (mask & 1) | ((mask >> 1) << 8))
            uc.emu_start(0x3da2e9, 0x3da47b, count=150)
            assert uc.reg_read(x86.UC_X86_REG_RIP) == 0x3da47b
            assert len(writes) == (0 if result == 3 else 2)
            assert (vm.rq(rc), vm.rq(rc + 16)) == ((1, 0) if result == 3 else (2, 1))
            rows.append(dict(result=result, local=mask, labels=list(writes)))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', action='store_true')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true', help="record Linux banner labels only")
    args = parser.parse_args()
    rows = (ROOT / 'fixtures/state_callbacks_truth.jsonl').read_text().splitlines()
    cases = [row for line in rows if 'alive' in (row := json.loads(line))]
    assert len(cases) == 16
    windows_setup_requests()
    for platform in platforms(args.history):
        run(*platform, cases)
    jsonl(ROOT / 'fixtures/game_result_labels.jsonl', linux_labels(), args.write)


if __name__ == '__main__':
    main()
