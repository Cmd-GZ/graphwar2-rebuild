#!/usr/bin/env python3
"""Replay the original root process branch for Setup and the four in-match states.

Start at the read of previous_game_state, after backend polling. Take the
absent-ad-holder path. Intercept the save gate, backend stops,
show_screen and the plane guard and clear at their ABI boundaries. Run through
the state write back, without touching the scene tree.
"""
import argparse
from itertools import product
from struct import pack

from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86

from linux_oracle import LinuxOracle, ROOT, jsonl
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from windows_machine import WindowsMachine

OUT = ROOT / 'fixtures/match_screen_truth.jsonl'
SETUP = ROOT / 'fixtures/setup_transition_truth.jsonl'
ROOT_TYPE = '<graphwarrust::graphwar_root_node::GraphwarRootNode'
# Offsets of previous_game_state, then load/store/no-client sites on Intel and ARM.
SITES = {
    '2.0.53': (0x16d1, (0x150333, 0x151eb8, 0x150444), (0x1703a8, 0x170d34, 0x170408)),
    '2.0.54': (0x16d1, (0x11898d, 0x11a6fb, 0x118a9e), (0xa66c0, 0xa704c, 0xa6720)),
    '2.0.57': (0x1701, (0xc6896, 0xc8600, 0xc69a7), (0xbf3d4, 0xc096c, 0xbf434)),
    '2.0.60': (0x1705, (0x12eb4c, 0x130803, 0x12ec5d), (0x16fcd8, 0x171270, 0x16fd38)),
}


def platforms(history):
    yield 'Linux', LinuxOracle(), 0x1705, 0x3a6c0d, 0x3a8a09, 0x3a6e7b, 0x3af850
    yield 'Android', AndroidOracle(), 0x1705, 0x39d9fc, 0x39f12c, 0x39db4c, 0x3a5ea8
    win = WindowsMachine()
    base = win.pe.image_base
    yield 'Windows', win, 0x1705, base + 0x1c70ba, base + 0x1c8dd2, base + 0x1c72fb, base + 0x1d0e80
    if history:
        from macos_history import load
        versions, _ = load()
    else:
        versions = {'2.0.60': images()}
    for version, slices in versions.items():
        for image in slices.values():
            vm = MachMachine(image)
            process = image.one(ROOT_TYPE + ' as godot_core::gen::classes::node::re_export::INode>::process')
            offset, intel, apple = SITES[version]
            entry, write, empty = apple if vm.arm else intel
            assert process < entry < empty < write < process + len(image.span(process))
            yield (f'macOS {image.arch} {version}', vm, offset, entry, write, empty,
                   image.one(ROOT_TYPE + '>::show_screen'))


def setup_targets(vm):
    """Callees for check_save_level, stop_client, stop_server and plane bind/clear/release."""
    if isinstance(vm, WindowsMachine):
        return [vm.pe.image_base + rva for rva in
                (0x1d1340, 0x12e440, 0x12e4c0, 0x14e110, 0xcbf00, 0x12c0530)]
    if isinstance(vm, MachMachine):
        backend = '<graphwarrust::graphwar_backend::GraphwarBackend>::'
        clear = vm.image.one('<graphwarrust::graphwar_plane::GraphwarPlane>::clear_state')
        bind, release = {
            0xc59b0: (0x18c3d0, 0x541e30), 0xc9af8: (0x157dec, 0x4695f8),
            0x38d90: (0x175f00, 0x541d40), 0x37830: (0x16faa4, 0x469560),
            0xe3010: (0x16c280, 0x520b10), 0x1374f8: (0xa27d0, 0x46537c),
            0x13a950: (0x6b110, 0x525a50), 0x11844c: (0x5bad4, 0x469e44),
        }[clear]
        return (vm.image.one(ROOT_TYPE + '>::check_save_level'),
                vm.image.one(backend + 'stop_client'), vm.image.one(backend + 'stop_server'),
                bind, clear, release)
    if isinstance(vm, AndroidOracle):
        return 0x3a62ec, 0x406ba4, 0x406c0c, 0x386070, 0x4c3408, 0x7ea0f8
    assert (vm.rq(0x9ba990), vm.rq(0x9ba998)) == (0x5147f0, 0x514860)
    return 0x3afcf0, 0x5147f0, 0x514860, 0x409c50, 0x4bded0, vm.rq(0x9ba7e8)


def run(name, vm, offset, entry, write, empty, show):
    mac = isinstance(vm, MachMachine)
    win = isinstance(vm, WindowsMachine)
    a64 = isinstance(vm, AndroidOracle) or (mac and vm.arm)
    uc = vm.uc
    root = vm.alloc(0x1800)
    vm.wr(root, bytes(0x1800))
    stack = (vm.alloc(0x4000) + 0x1000) & -16
    if a64:
        pc, sp = arm.UC_ARM64_REG_PC, arm.UC_ARM64_REG_SP
        ptr, size = arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2
        state = arm.UC_ARM64_REG_W20
        registers = {sp: stack, arm.UC_ARM64_REG_X19: root, arm.UC_ARM64_REG_X29: stack + 0x1000}
        if mac and offset >= 0x1700:
            registers.update({arm.UC_ARM64_REG_X28: root + 0x1000, arm.UC_ARM64_REG_X27: stack + 0x1b8})
        else:
            registers.update({arm.UC_ARM64_REG_X27: root + 0x1000, arm.UC_ARM64_REG_X28: stack + 0x80})
        end = write + 4
    else:
        pc, sp = x86.UC_X86_REG_RIP, x86.UC_X86_REG_RSP
        ptr, size = vm.ARGS[1:3] if win else (x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX)
        state = x86.UC_X86_REG_RBX if win else x86.UC_X86_REG_R15
        registers = {sp: stack, x86.UC_X86_REG_RBP: stack + 0x1000,
                     (x86.UC_X86_REG_RSI if win else x86.UC_X86_REG_RBX): root}
        end = write + (6 if win else 7)
    # Pointers retained by the caller across the poll and spilled root arguments.
    arg0 = arm.UC_ARM64_REG_X0 if a64 else (vm.ARGS[0] if win else x86.UC_X86_REG_RDI)
    out = arm.UC_ARM64_REG_X8 if a64 else arg0
    receiver = arg0 if a64 else ptr
    backend = vm.alloc(0x300)
    vm.wr(backend, bytes(0x300))
    vm.wr(root + (0x1668 if offset >= 0x1700 else 0x1638), pack('<Q', backend))
    guard, plane = vm.alloc(0x40), vm.alloc(0x100)
    vm.wr(guard, bytes(0x40))
    if name == 'Linux':
        vm.wr(stack + 0xa8, pack('<Q', root))
    elif mac and not a64 and offset >= 0x1700:
        slot = 0x38 if offset == 0x1705 else 0x40
        vm.wr(registers[x86.UC_X86_REG_RBP] - slot, pack('<Q', root))
    elif mac and a64 and offset >= 0x1700:
        registers[arm.UC_ARM64_REG_X26] = stack + 0x50
    elif mac and a64 and name.endswith('2.0.53'):
        registers[arm.UC_ARM64_REG_X28] = stack + 0xf30

    labels = ('check', 'stop_client', 'stop_server', 'bind', 'clear', 'release')
    handlers = dict(zip(setup_targets(vm), labels, strict=True))
    handlers[show] = 'show'
    calls = []

    def record(uc, address, *_):
        op = handlers[address]
        assert vm.rd(root + offset - 1, 2) == bytes((mode, old))
        stopping = op in ('stop_client', 'stop_server')
        assert vm.rq(backend + 16) == ((1 << 64) - 1 if stopping else 0)
        if op == 'show':
            op = vm.rd(uc.reg_read(ptr), uc.reg_read(size)).decode()
        elif op == 'check':
            assert uc.reg_read(arg0) == root
        elif stopping:
            assert uc.reg_read(arg0) == backend + 24
        elif op == 'bind':
            assert uc.reg_read(receiver) == root + 0x28
            vm.wr(uc.reg_read(out), pack('<3Q', guard, plane, 0))
        elif op == 'clear':
            assert uc.reg_read(arg0) == plane
        elif op == 'release':
            assert uc.reg_read(receiver) == guard + 16
            vm.wr(uc.reg_read(out), pack('<q', -1 if mac else 3))
        calls.append(op)
        if a64:
            uc.reg_write(pc, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            top = uc.reg_read(sp)
            uc.reg_write(pc, vm.rq(top))
            uc.reg_write(sp, top + 8)

    hooks = [uc.hook_add(UC_HOOK_CODE, record, begin=h, end=h) for h in handlers]
    # Get the platform's actual None byte from its separate no-client path.
    for reg, value in registers.items():
        uc.reg_write(reg, value)
    uc.emu_start(empty, end, count=16)
    none = vm.rd(root + offset, 1)[0]
    assert uc.reg_read(pc) == end and not calls and none == (0xff if mac else 8)

    def dispatch(current, has_plane):
        calls.clear()
        vm.wr(root + offset - 1, bytes((mode, old)))
        vm.wr(root + 0x20, pack('<I', has_plane))
        for reg, value in registers.items():
            uc.reg_write(reg, value)
        uc.reg_write(state, current)
        uc.emu_start(entry, end, count=180)
        assert uc.reg_read(pc) == end
        assert vm.rd(root + offset - 1, 2) == bytes((mode, current))
        assert vm.rq(backend + 16) == 0
        return calls.copy()

    rows, setup = [], []
    for mode, previous in product(range(5), [*range(8), None]):
        old = previous if previous is not None else none
        shown = []
        for current in range(2, 6):
            visible = dispatch(current, False)
            assert visible in ([], ['PlayScreen']), visible
            shown.append(bool(visible))
        rows.append(dict(mode=mode, previous=previous, show=shown))
        bare, attached = dispatch(1, False), dispatch(1, True)
        assert attached == bare + (['bind', 'clear', 'release'] if previous != 1 else [])
        setup.append(dict(mode=mode, previous=previous,
                          events=[op for op in attached if op not in ('bind', 'release')]))
    for hook in hooks:
        uc.hook_del(hook)
    print(name, hex(entry), hex(write), hex(none), sum(sum(row['show']) for row in rows),
          '/ 180 show PlayScreen,', len(setup), 'Setup pairs')
    return rows, setup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', action='store_true')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = parser.parse_args()
    systems = platforms(args.history)
    match, setup = run(*next(systems))
    for system in systems:
        for expected, actual in zip((match, setup), run(*system), strict=True):
            for want, got in zip(expected, actual, strict=True):
                assert want == got, (system[0], want, got)
    jsonl(OUT, match, args.write)
    jsonl(SETUP, setup, args.write)


if __name__ == '__main__':
    main()
