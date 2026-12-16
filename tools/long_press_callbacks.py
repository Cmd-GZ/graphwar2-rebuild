#!/usr/bin/env python3
"""Run the original long press ready/process callbacks in 2.0.60.

Linux inlines them into the virtual dispatchers. Windows COFF gives the
IControl methods separate names. Substitute the binding guard, RTTI and
CanvasItem calls. Leave the state test and the call arguments untouched.
"""
import argparse
import struct
from functools import partial

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_REG_RIP
from unicorn import x86_const as x86

from linux_oracle import LinuxOracle, ROOT
from windows_machine import WindowsMachine

CLASS = 'GraphwarLongPressAnimation'
IDLE = 1_000_000_000


def linux_entries(vm, obj, observe):
    table = (ROOT / 'fixtures/classdb_bindings.tsv').read_text().splitlines()
    guard, args = vm.alloc(32), vm.alloc(24)
    vm.wr(args, struct.pack('<3Q', args + 8, args + 16, obj))
    vm.wq(guard + 24, 7)

    def acquire(uc):
        assert uc.reg_read(x86.UC_X86_REG_RSI) == obj
        vm.wr(uc.reg_read(x86.UC_X86_REG_RDI), struct.pack('<3Q', guard, obj, 7))

    def release(uc):
        assert uc.reg_read(x86.UC_X86_REG_RSI) == guard + 16
        vm.wq(uc.reg_read(x86.UC_X86_REG_RDI), 3)

    def hook(pc, callback):
        vm.hook(pc, lambda uc: callback(uc.reg_read(x86.UC_X86_REG_RDI),
                                        uc.reg_read(x86.UC_X86_REG_RSI),
                                        uc.reg_read(x86.UC_X86_REG_RDX)))

    vm.hook(0x4b0f20, acquire)
    vm.hook(vm.rq(0x9ba7e8), release)
    vm.hook(vm.rq(0x9ba658), lambda _: 0)  # no extra before-ready hook
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    for slot, target, name in [(0x9bb028, 0x8ab4b0, b'set_z_index'),
                               (0x9baa60, 0x8ab760, b'queue_redraw')]:
        assert vm.rq(slot) == target
        assert any(i.mnemonic == 'lea' and i.operands[1].mem.base == X86_REG_RIP
                   and vm.rd(i.address + i.size + i.disp, len(name)) == name
                   for i in md.disasm(vm.rd(target, 0x140), target))
    observe(hook, 0x4b19b0, 0x4066c0, 0x47fb90, 0x8ab4b0, 0x8ab760)
    for name, wrapper, method in [('ready', 0x4d8040, 0x42da30), ('process', 0x4d7ec0, 0x430bf0)]:
        assert f'{wrapper:#x}\t{CLASS}\tvirtual\t{name}\t{method:#x}\t-' in table
        yield partial(vm.invoke, method, 0, args)


def windows_entries(vm, obj, observe):
    base = vm.pe.image_base
    for rva, owner, name in [(0x44a40, 'IControl$GT$', 'ready'),
                             (0x44ab0, 'IControl$GT$', 'process'),
                             (0x709f70, 'CanvasItem', 'set_z_index'),
                             (0x70aba0, 'CanvasItem', 'queue_redraw')]:
        symbols = vm.text[base + rva]
        assert any(f'{owner}{len(name)}{name}17h' in s and
                   (owner == 'CanvasItem' or CLASS in s) for s in symbols)

    def hook(rva, callback):
        vm.hook(base + rva, lambda a, b, c, _: callback(a, b, c))

    observe(hook, 0x27080, 0x1478e0, 0x68c90, 0x709f70, 0x70aba0)
    return partial(vm.invoke, base + 0x44a40, obj), partial(vm.invoke, base + 0x44ab0, obj)


def run(vm, entries):
    obj = vm.alloc(40)
    vm.wr(obj, struct.pack('<5Q', 1, 6, 7, 0, 0))
    calls = []
    active = []

    def base_mut(out, owner, _):
        assert owner == obj and not active
        active.append(out)
        vm.wq(out + 24, 6)
        return out

    def check(receiver, text, length):
        assert receiver == active[0] + 24 and vm.rd(text, length) == b'upcast_ref'

    def drop(receiver, *_):
        borrowed = active.pop()
        assert receiver == borrowed

    def record(receiver, value):
        assert receiver == active[0] + 24 and vm.rq(receiver) == 6
        calls.append(value)

    def observe(hook, borrow, rtti, finish, z_index, redraw):
        hook(borrow, base_mut)
        hook(rtti, check)
        hook(finish, drop)
        hook(z_index, lambda this, z, _: record(this, ('z', z)))
        hook(redraw, lambda this, *_: record(this, 'redraw'))

    ready, process = entries(vm, obj, observe)
    for secs, ns in [(0, IDLE), (15, 0), (15, 999_999_999), (2**40, IDLE)]:
        vm.wr(obj + 24, struct.pack('<QI', secs, ns))
        before = vm.rd(obj, 40)
        calls.clear()
        ready()
        assert calls == [('z', 10)] and not active
        process()
        process()
        assert calls == [('z', 10)] + ([] if ns == IDLE else ['redraw'] * 2)
        assert not active and vm.rd(obj, 40) == before
    print(f'{type(vm).__name__}: ready sets Z=10, process redraws iff active, timer unchanged')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--windows', action='store_true')
    options = parser.parse_args()
    run(LinuxOracle(), linux_entries)
    if options.windows:
        run(WindowsMachine(), windows_entries)
