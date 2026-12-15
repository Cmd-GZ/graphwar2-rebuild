#!/usr/bin/env python3
"""Compare the supplied 2.0.60 button objects and subscription dispatches.

Run the original init, button_down/up (no animation), pressed and process on
five images. Replace only the engine's two string constructors, empty check,
formatting, clock, temporary string release and subscriber targets. On the
Windows image append each callback with the named add_pressed_callback body.
See graphwar_button_oracle.py for Linux ready and optional animation.
"""
import argparse
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from graphwar_button_oracle import METHODS, RELEASED
from linux_oracle import LinuxOracle
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle, MAGIC
from windows_machine import WindowsMachine

NAMES = ('init', 'process', 'button_down', 'pressed', 'button_up')
ANDROID = (0x43eb08, 0x43ef84, 0x448470, 0x448624, 0x448750)
MAC_CLASS = '<graphwarrust::graphwar_button::GraphwarButton'
BASE = bytes(range(0x40, 0x58))


def platforms(history):
    linux = dict(METHODS, button_down=METHODS['down'], button_up=METHODS['up'])
    yield 'linux', LinuxOracle(), linux
    yield 'android', AndroidOracle(), dict(zip(NAMES, ANDROID))
    w = WindowsMachine()
    functions = {}
    for method in (*NAMES, 'add_pressed_callback'):
        key = 'IButton$GT$' if method in ('init', 'process') else '14GraphwarButton'
        key += str(len(method)) + method + '17h'
        functions[method], = [
            p for p, paths in w.text.items()
            if any('graphwar_button' in s and key in s for s in paths)
        ]
    assert functions['add_pressed_callback'] == w.pe.image_base + 0x30a60
    yield 'windows', w, functions
    if history:
        from macos_history import load
        versions, _ = load()
    else:
        versions = {'2.0.60': images()}
    for version, slices in versions.items():
        for arch, image in slices.items():
            methods = {}
            for name in NAMES:
                suffix = ' as godot_core::gen::classes::button::re_export::IButton' if name in ('init', 'process') else ''
                methods[name] = image.one(MAC_CLASS + suffix + '>::' + name)
            yield f'macos/{version}/{arch}', MachMachine(image), methods


def calls(vm, addr, is_arm):
    decoder = Cs(CS_ARCH_ARM64, 0) if is_arm else Cs(CS_ARCH_X86, CS_MODE_64)
    for ins in decoder.disasm(vm.rd(addr, 0x200), addr):
        if ins.mnemonic == 'ret':
            return
        if ins.mnemonic in ('call', 'bl', 'blr'):
            yield ins
    raise AssertionError(f'no return at {addr:#x}')


def properties(vm, obj):
    # Windows COFF names survive even for the generated field accessors.
    # The getter clones through an address-to-address Godot argument. The
    # setter must drop the old GString before moving the new one into place.
    table = vm.rq(vm.pe.image_base + 0x14c5128)
    assert table == vm.pe.image_base + 0x14c3bf0
    vm.wr(table + 0x14f0, b'\x01')
    seen = []

    def clone(dest, args, *_):
        field = vm.rq(args)
        seen.append(('clone', field - obj, vm.rq(field)))
        vm.wq(dest, vm.rq(field))

    def drop(field, *_):
        seen.append(('drop', field - obj, vm.rq(field)))
        vm.wq(field, 0)

    for slot, handler in [(0x11d8, clone), (0x11e0, drop)]:
        pc = vm.alloc(16)
        vm.wq(table + slot, pc)
        vm.hook(pc, handler)
    for name, offset in [('input_text', 0x88), ('long_press_input_text', 0x90)]:
        seen.clear()
        methods = []
        for kind in ('get', 'set'):
            key = '__godot_' + kind + '_' + name
            marker = '14GraphwarButton' + str(len(key)) + key + '17h'
            addr, = [pc for pc, names in vm.text.items() if any(marker in s for s in names)]
            methods.append(addr)
        get, put = methods
        before = vm.rd(obj, 0x98)
        old, new = vm.rq(obj + offset), 0x2400 + offset
        assert vm.invoke(get, obj)[0] == old
        vm.invoke(put, obj, new)
        assert vm.invoke(get, obj)[0] == new
        assert seen == [('clone', offset, old), ('drop', offset, old), ('clone', offset, new)]
        assert vm.rd(obj, 0x98) == before[:offset] + struct.pack('<Q', new) + before[offset + 8:]


def observe(label, vm, methods):
    a64 = label == 'android' or label.endswith('/arm64')
    if a64:
        args = (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2)
        pc, ret, ret2 = arm.UC_ARM64_REG_PC, *args[:2]
    else:
        args = (WindowsMachine.ARGS[:3] if label == 'windows' else
                (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX))
        pc, ret, ret2 = x86.UC_X86_REG_RIP, x86.UC_X86_REG_RAX, x86.UC_X86_REG_RDX

    obj, base = vm.alloc(0x98), vm.alloc(24)
    vm.wr(base, BASE)
    strings, times, events, formats = [], [], [], []
    temps = {}
    props = {0x88: 'β', 0x90: 'x'}

    def engine(uc, addr, size, op):
        a, b, c = (uc.reg_read(reg) for reg in args)
        result = 0
        if op == 'new':
            assert (a, b) == (1, 0)
            result = 0x1300 + len(strings)
            strings.append(result)
        elif op == 'time':
            result = 13
            times.append(100 + len(times))
            uc.reg_write(ret2, times[-1])
        elif op == 'empty':
            assert a == obj + 0x90
            result = int(not props[0x90])
        elif op == 'fmt':
            src = a - obj
            raw = props[src].encode()
            dest = vm.rq(b)
            assert vm.rq(dest) == vm.rq(dest + 16) == 0 and vm.rq(dest + 8) == 1
            if raw:
                ptr = vm.alloc(len(raw))
                vm.wr(ptr, raw)
                vm.wr(dest, struct.pack('<3Q', len(raw), ptr, len(raw)))
                temps[ptr] = len(raw)
            formats.append(src)
        elif op == 'free':
            assert temps.pop(a) == b and c == 1
        else:
            raise AssertionError(op)
        uc.reg_write(ret, result)
        uc.reg_write(pc, addr + size)

    for name, ops in [('init', ['new', 'new']), ('button_down', ['time']),
                      ('pressed', ['fmt', None, 'free']),
                      ('process', ['empty', 'fmt', None, 'free'])]:
        sites = list(calls(vm, methods[name], a64))
        assert len(sites) == len(ops) or (name == 'button_down' and len(sites) == 8)
        for ins, op in zip(sites, ops):
            if op:
                vm.uc.hook_add(UC_HOOK_CODE, engine, op, begin=ins.address, end=ins.address)

    # The Mach-O code tests 0xffffffff at +0x68. Do not use it as a
    # nanosecond value. Normalize only each image's own absent representation.
    absent = 0xffffffff if label.startswith('macos/') else RELEASED

    def nanos():
        raw = struct.unpack('<I', vm.rd(obj + 0x68, 4))[0]
        if raw == absent:
            return RELEASED
        assert raw in times and vm.rq(obj + 0x60) == 13, (label, raw)
        return raw

    def callback(uc, addr, size, _):
        index, ptr, n = (uc.reg_read(reg) for reg in args)
        assert n == temps.get(ptr, 0)
        events.append((index, vm.rd(ptr, n).decode() if n else '', nanos()))

    def initialize(fill):
        vm.wr(obj, bytes([fill]) * 0x98)
        strings.clear()
        if label == 'android':
            vm.call(methods['init'], (base,), sret=obj, max_steps=5000)
            assert vm.uc.reg_read(pc) == MAGIC
        elif a64:
            vm.uc.reg_write(arm.UC_ARM64_REG_X8, obj)
            vm.invoke(methods['init'], base)
        else:
            vm.invoke(methods['init'], obj, base)
        # Only compare initialized words. Seconds of None and padding are not data.
        assert vm.rq(obj) == vm.rq(obj + 0x18) == 0
        assert vm.rd(obj + 0x38, 24) == struct.pack('<3Q', 0, 8, 0)
        assert vm.rd(obj + 0x50, 12) == struct.pack('<QI', 0, 500_000_000)
        assert nanos() == RELEASED
        assert vm.rd(obj + 0x70, 24) == BASE
        assert strings == [0x1300, 0x1301]
        assert [vm.rq(obj + i) for i in (0x88, 0x90)] == strings

    for fill in (0xa5, 0x5a):
        initialize(fill)

    if label == 'windows':
        properties(vm, obj)

    def step(method):
        events.clear()
        formats.clear()
        vm.invoke(methods[method], obj)
        assert not temps
        assert len(events) == len(formats)
        if formats:
            assert set(formats) == {0x88 if method == 'pressed' else 0x90}
        return method, nanos(), len(times), list(events)

    rows = [step(k) for k in ('pressed', 'button_down', 'process')]
    assert rows == [('pressed', RELEASED, 0, []), ('button_down', 100, 1, []),
                    ('process', RELEASED, 1, [])]
    vt, dest = vm.alloc(40), vm.alloc(16)
    vm.wq(vt + 32, dest)
    vm.wr(dest, bytes.fromhex('c0035fd6' if a64 else 'c3'))
    vm.uc.hook_add(UC_HOOK_CODE, callback, begin=dest, end=dest)

    if label == 'windows':
        allocs = vm.memory_imports()
    else:
        vm.wr(obj + 0x38, struct.pack('<3Q', 5, vm.alloc(80), 0))
    for i in range(1, 6):
        if label == 'windows':
            vm.invoke(methods['add_pressed_callback'], obj, i, vt)
            cap = 4 if i <= 4 else 8
            assert vm.rq(obj + 0x38) == cap and allocs == {vm.rq(obj + 0x40): (16 * cap, 8)}
        else:
            vm.wr(vm.rq(obj + 0x40) + (i - 1) * 16, struct.pack('<2Q', i, vt))
            vm.wq(obj + 0x48, i)
        assert vm.rq(obj + 0x48) == i
        assert vm.rd(vm.rq(obj + 0x40), 16 * i) == b''.join(
            struct.pack('<2Q', j, vt) for j in range(1, i + 1))
        rows.append(step('pressed'))
        assert rows[-1][3] == [(j, 'β', RELEASED) for j in range(1, i + 1)]
    for name in ('button_down', 'pressed', 'process', 'process', 'button_up'):
        rows.append(step(name))
    assert rows[-4][3] == [(j, 'β', 101) for j in range(1, 6)]
    assert rows[-3][3] == [(j, 'x', RELEASED) for j in range(1, 6)]
    assert rows[-2][3] == []
    props[0x90] = ''
    for name in ('button_down', 'process'):
        rows.append(step(name))
    assert rows[-1] == ('process', 102, 3, [])
    props[0x90] = 'π'
    rows.append(step('process'))
    assert rows[-1][3] == [(j, 'π', RELEASED) for j in range(1, 6)]
    props[0x88] = ''
    for name in ('button_down', 'button_up', 'process', 'pressed'):
        rows.append(step(name))
    assert rows[-2][3] == [] and rows[-1][3] == [(j, '', RELEASED) for j in range(1, 6)]
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--history', action='store_true', help='also run all supplied historical macOS slices')
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit('Enable assertions')
    expected = None
    for label, vm, methods in platforms(args.history):
        actual = observe(label, vm, methods)
        if expected is None:
            expected = actual
        assert actual == expected, label
        print(label, len(actual), 'steps,', sum(len(x[3]) for x in actual), 'callbacks')


if __name__ == '__main__':
    main()
