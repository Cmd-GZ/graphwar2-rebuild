#!/usr/bin/env python3
"""Execute the four setup mode requests on every supported 2.0.60 image.

Linux runs against the original client registry, managers and queue. The
additional images receive the same inputs with lookup and add_event replaced.
"""
import struct
from itertools import islice

from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from game_state_platforms import GSM, NAME, platforms
from linux_oracle import ROOT, fixture_mode, jsonl
from macos_closures import direct_calls
from macos_machine import MachMachine, mac_imports
from module_container_oracle import AndroidOracle
from state_callbacks_oracle import Probe
from windows_machine import WindowsMachine

OUT = ROOT / 'fixtures/mode_requests_truth.jsonl'
HIGH = 1 << 63
MUT = (1 << 64) - 1
# Event, request name fragment, variant count, Linux, Android, Windows.
REQUESTS = (
    (45, 'axis', 4, 0x4764b0, 0x4ac6ec, 0x5b750),
    (46, 'function', 2, 0x477410, 0x4ad698, 0x5c520),
    (47, 'turn', 2, 0x476730, 0x4ac9e8, 0x5b9d0),
    (48, 'time', 6, 0x4765f0, 0x4ac868, 0x5b890),
)


def fields(modes, data):
    # ModeManager and TurnManager are addressed from their Rc allocations.
    return {45: modes + 49, 46: modes + 50, 47: data + 112, 48: modes + 48}


def linux_rows():
    vm = Probe()
    modes, turns = vm.managers[15] - 24, vm.managers[13] - 24
    data = vm.rq(turns + 48)
    slots = fields(modes, data)
    seen = []
    watching = False

    def observe(uc, pc):
        if not watching:
            return
        seen.append(pc)
        this = uc.reg_read(x86.UC_X86_REG_RDI)
        if pc in (0x46e140, 0x46ce20):
            assert this == vm.gsm + 224
        elif pc in (0x462c10, 0x462d20):
            assert this == turns + 24
            assert vm.rq(turns + 16) == (1 if pc == 0x462c10 else MUT)
        else:
            assert this == vm.queue + 24 and vm.rq(vm.queue + 16) == MUT
            assert vm.rq((turns if tag == 47 else modes) + 16) == MUT
            assert (vm.u32(data + 16) != 0) == (tag == 47)
            event = uc.reg_read(x86.UC_X86_REG_RSI)
            assert vm.rq(event) == HIGH + tag
            assert vm.rd(event + 8, 1) == vm.rd(slots[tag], 1)

    for addr in (0x46e140, 0x46ce20, 0x462c10, 0x462d20, 0x3d3530):
        vm.trace(addr, observe)
    for tag, _, size, entry, *_ in REQUESTS:
        for prior in range(size):
            results = []
            for phase in range(8):
                vm.wr(vm.gsm + 284, bytes((1, 0, 0, 3, phase)))
                initial, = vm.step(tag, bytes([prior]))['stream']
                assert vm.rd(slots[tag], 1) == bytes([prior])
                before = {k: vm.rd(p, 1) for k, p in slots.items() if k != tag}
                seen.clear()
                watching = True
                vm.invoke(entry, vm.gsm)
                watching = False
                expected = [0x46ce20, 0x462c10, 0x462d20] if tag == 47 else [0x46e140]
                assert seen == (expected + [0x3d3530] if phase == 1 else []), seen
                assert all(vm.rq(rc + 16) == 0 for rc in (turns, modes, vm.queue))
                assert vm.rd(vm.gsm + 288, 1) == bytes([phase])
                assert all(vm.rd(slots[k], 1) == b for k, b in before.items())
                value = vm.rd(slots[tag], 1)[0]
                stream = vm.step()['stream']
                assert len(stream) == int(phase == 1)
                assert (value != prior) == (phase == 1)
                results.append([value, stream])
            yield dict(tag=tag, prior=prior, initial=initial, phases=results)


def sites(vm, push, get_turns):
    if isinstance(vm, AndroidOracle):
        return {r[0]: r[4] for r in REQUESTS}, 0x4a5070
    if isinstance(vm, WindowsMachine):
        return ({tag: vm.method(GSM, f'request_{kind}_mode_change', win)
                 for tag, kind, _, _, _, win in REQUESTS}, vm.pe.image_base + 0x51a20)
    image = vm.image
    entries, modes = {}, set()
    for tag, kind, *_ in REQUESTS:
        entry = entries[tag] = image.one(NAME + f'request_{kind}_mode_change')
        get, call = (target for _, target in islice(direct_calls(image, entry), 2))
        if tag == 47:
            assert get == get_turns
            assert call == image.one('<graphwarrust::graphwar_turn_manager::GraphwarTurnManager>::get_turn_mode')
        else:
            assert call == push
            modes.add(get)
    get_modes, = modes
    return entries, get_modes


def check_image(name, vm, targets, rows):
    push, _, get_turns, _, _ = targets
    entries, get_modes = sites(vm, push, get_turns)
    a64 = isinstance(vm, AndroidOracle) or (isinstance(vm, MachMachine) and vm.arm)
    if a64:
        arg, payload = arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1
        result = arg
    else:
        arg, payload = (vm.ARGS[:2] if isinstance(vm, WindowsMachine)
                        else (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI))
        result = x86.UC_X86_REG_RAX
    root, modes, turns, data, queue = (vm.alloc(n) for n in (296, 56, 56, 192, 88))
    vm.wr(root, bytes(296))
    vm.wr(queue, struct.pack('<3Q', 3, 1, 0))
    vm.wr(data, struct.pack('<2Q', 1, 1) + bytes(176))
    for rc in (modes, turns):
        vm.wr(rc, struct.pack('<7Q', 1, 2, 0, rc, queue, 0, data if rc == turns else 0))
    slots = fields(modes, data)
    locks = {}
    if isinstance(vm, MachMachine):
        mac_imports(vm, random_bytes=bytes(16), mutexes=locks)
        slots[47] = data + 120
    calls = []

    def locked():
        if isinstance(vm, MachMachine):
            return locks.get(vm.rq(data + 16), False)
        return vm.rd(data + 16, 4) != bytes(4)

    def intercept(uc, address, *_):
        owner = turns if tag == 47 else modes
        calls.append(address)
        if address == push:
            assert uc.reg_read(arg) == queue + 24
            assert vm.rq(owner + 16) == vm.rq(queue + 16) == MUT
            assert locked() == (tag == 47)
            p = uc.reg_read(payload)
            assert vm.rq(p) == HIGH + tag and vm.rd(p + 8, 1) == bytes([value])
            assert vm.rd(slots[tag], 1) == bytes([value])
        else:
            assert address == (get_turns if tag == 47 else get_modes)
            assert uc.reg_read(arg) == root + 224
            assert vm.rq(owner) == 1
            vm.wr(owner, struct.pack('<Q', 2))
            uc.reg_write(result, owner)
        if a64:
            uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            uc.reg_write(x86.UC_X86_REG_RIP, vm.rq(sp))
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)

    for target in (get_modes, get_turns, push):
        vm.uc.hook_add(UC_HOOK_CODE, intercept, begin=target, end=target)
    for row in rows:
        tag = row['tag']
        for phase, (value, stream) in enumerate(row['phases']):
            calls.clear()
            vm.wr(root + 288, bytes([phase]))
            vm.wr(slots[tag], bytes([row['prior']]))
            before = {k: vm.rd(p, 1) for k, p in slots.items() if k != tag}
            vm.invoke(entries[tag], root)
            assert calls == ([get_turns if tag == 47 else get_modes, push] if stream else [])
            assert vm.rd(slots[tag], 1) == bytes([value])
            assert all(vm.rd(slots[k], 1) == v for k, v in before.items())
            assert not locked()
            assert vm.rq(modes) == vm.rq(turns) == 1
            assert all(vm.rq(rc + 16) == 0 for rc in (turns, modes, queue))
    print(name, len(rows), 'initial values × 8 states')


def main():
    write = fixture_mode(__doc__)
    rows = list(linux_rows())
    assert len(rows) == 14
    for name, vm, _, _, targets in platforms(True, lse=True):
        if name != 'Linux':
            check_image(name, vm, targets, rows)
    jsonl(OUT, rows, write)


if __name__ == '__main__':
    main()
