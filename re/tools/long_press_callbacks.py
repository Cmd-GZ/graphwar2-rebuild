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


class EarlyWindows(WindowsMachine):
    """Load the older COFF specimen only for its two named animation helpers."""
    @staticmethod
    def specimen():
        from hashlib import sha256
        from windows_pe_check import DEFAULT_DLL, PE

        pe = PE(DEFAULT_DLL.with_name('graphwarrust-early2026.dll'))
        digest = '05c1830b2449e92b48c036bcbab5213e393c7ec90c817ea44dc3f9cd743a0540'
        if sha256(pe.data).hexdigest() != digest:
            raise ValueError('Unexpected early Windows specimen')
        return pe


def historical_redraws():
    vm = EarlyWindows()
    base, obj = vm.pe.image_base, vm.alloc(32)
    owner = ('graphwar_long_press_animation', CLASS)
    start = vm.method(owner, 'start', 0x1ab050)
    stop = vm.method(owner, 'stop', 0x1ab100)
    calls = []
    active = set()
    clock = iter([(5, 0), (10, 999_999_999)])

    def hook(rva, symbol, cb):
        assert any(symbol in name for name in vm.text[base + rva]), (rva, symbol)
        vm.hook(base + rva, cb)

    def stamp():
        # The early Windows base is 16 B. The 2.0.60 base is 24 B.
        return struct.unpack('<QI', vm.rd(obj + 16, 12))

    def now(*_):
        calls.append('now')
        return next(clock)

    def borrow(guard, node, *_):
        assert node == obj and not active
        active.add(guard)
        vm.wr(guard + 24, struct.pack('<QQ', 41, 42))
        calls.append(('mut', stamp()))

    def redraw(node, *_):
        assert node - 24 in active
        assert vm.rd(node, 16) == struct.pack('<QQ', 41, 42)
        calls.append(('draw', stamp()))

    def drop(guard, *_):
        active.remove(guard)
        calls.append('drop')

    hook(0x13da080, 'Instant3now', now)
    hook(0x1936f0, 'WithBaseField8base_mut', borrow)
    hook(0x84d730, 'Control$u20$as', lambda *_: (0, 0))
    hook(0xc784e0, 'ClassName6as_str', lambda *_: (0, 0))
    hook(0xe23f20, 'ensure_object_alive', lambda *_: None)
    hook(0xff9000, 'CanvasItem12queue_redraw', redraw)
    hook(0xe4330, 'InaccessibleGuard', drop)
    vm.wr(obj, b'\xa5' * 32)
    vm.wr(obj + 16, struct.pack('<QI', 25, IDLE))
    for method, expected in [(stop, (25, IDLE)), (start, (5, 0)), (start, (10, 999_999_999)),
                             (stop, (10, IDLE)), (stop, (10, IDLE))]:
        calls.clear()
        vm.invoke(method, obj)
        assert not active and stamp() == expected
        assert calls == (['now'] if method == start else []) + [
            ('mut', expected), ('draw', expected), 'drop'], calls
        assert vm.rd(obj, 16) == b'\xa5' * 16 and vm.rd(obj + 28, 4) == b'\xa5' * 4
    print('Early Windows: linked start/stop request one redraw each, including repeat calls')


def verify_locations(player):
    """Compare Linux release Location records separately from runtime behavior."""
    from linux_oracle import emu
    from name_bridge import Elf

    def sites(path):
        elf = Elf(path)
        assert elf.em == 62, 'expected Linux x86_64'
        rows = elf.locations().values()
        return [sorted({(line, col) for name, line, col in rows if name == f'src/graphwar_{module}.rs'})
                for module in ('long_press_animation', 'button')]

    original, button = sites(emu.SO)
    assert original == [(10, 10), (17, 1), (31, 1), (52, 55), (52, 86), (53, 56), (53, 87)]
    assert button == [(14, 10), (83, 1), (111, 1)]
    animation, rebuilt = sites(player)
    assert animation == original, (animation, original)
    assert [col for _, col in rebuilt] == [10, 1, 1], rebuilt
    print('Animation release locations matched:', animation)
    print('Button release locations (columns only):', button, 'vs', rebuilt)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--windows', action='store_true')
    parser.add_argument('--history', action='store_true', help='also run the early Windows start/stop bodies')
    parser.add_argument('--player', help='compare Linux release source locations against this .so')
    options = parser.parse_args()
    run(LinuxOracle(), linux_entries)
    if options.windows:
        run(WindowsMachine(), windows_entries)
    if options.history:
        historical_redraws()
    if options.player:
        verify_locations(options.player)
