#!/usr/bin/env python3
"""Replay the original root process branch for the four in-match states.

Start at the read of previous_game_state, after backend polling. Take the
absent-ad-holder path. Record show_screen at the ABI boundary and run up to
the instruction after the write back, without touching the scene tree.
"""
import argparse
from itertools import product

from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86

from linux_oracle import LinuxOracle, ROOT, jsonl
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from windows_machine import WindowsMachine

OUT = ROOT / 'fixtures/match_screen_truth.jsonl'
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
    calls = []

    def record(uc, address, *_):
        calls.append(vm.rd(uc.reg_read(ptr), uc.reg_read(size)).decode())
        if a64:
            uc.reg_write(pc, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            top = uc.reg_read(sp)
            uc.reg_write(pc, vm.rq(top))
            uc.reg_write(sp, top + 8)

    hook = uc.hook_add(UC_HOOK_CODE, record, begin=show, end=show)
    # Get the platform's actual None byte from its separate no-client path.
    for reg, value in registers.items():
        uc.reg_write(reg, value)
    uc.emu_start(empty, end, count=16)
    none = vm.rd(root + offset, 1)[0]
    assert uc.reg_read(pc) == end and not calls and none == (0xff if mac else 8)
    rows = []
    for mode, previous in product(range(5), [*range(8), None]):
        shown = []
        for current in range(2, 6):
            calls.clear()
            old = previous if previous is not None else none
            vm.wr(root + offset - 1, bytes((mode, old)))
            for reg, value in registers.items():
                uc.reg_write(reg, value)
            uc.reg_write(state, current)
            uc.emu_start(entry, end, count=80)
            assert uc.reg_read(pc) == end
            assert vm.rd(root + offset - 1, 2) == bytes((mode, current))
            assert calls in ([], ['PlayScreen']), calls
            shown.append(bool(calls))
        rows.append(dict(mode=mode, previous=previous, show=shown))
    uc.hook_del(hook)
    print(name, hex(entry), hex(write), hex(none), sum(sum(row['show']) for row in rows), '/ 180 show PlayScreen')
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', action='store_true')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = parser.parse_args()
    systems = platforms(args.history)
    rows = run(*next(systems))
    for system in systems:
        for expected, actual in zip(rows, run(*system), strict=True):
            assert expected == actual, (system[0], expected, actual)
    jsonl(OUT, rows, args.write)


if __name__ == '__main__':
    main()
