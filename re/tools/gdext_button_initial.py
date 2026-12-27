#!/usr/bin/env python3
"""Check Linux create(false) and recreate in Unicorn, with fake Godot objects.

The original is pinned by LinuxOracle. Supply unstripped player-build release
images to check the previous default-string path or the current UTF-8 path.
"""
import argparse
import hashlib
from pathlib import Path
from struct import pack
from unittest.mock import patch

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX

import gdext_registration as gd
from gdext_layout import linux_player_layout
from linux_oracle import REF_DIR, _require as check, emu

BUTTON, ANIMATION, LAN = 'GraphwarButton', 'GraphwarLongPressAnimation', 'GraphwarLanVBox'
LAYOUT = {BUTTON: (0x98, 0x70), ANIMATION: (0x28, 0), LAN: (0x70, 0x20)}
UTF8, DEFAULT = 0x250, 0x11d0


def instructions(v, pc, size):
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    for ins in md.disasm(v.rd(pc, size), pc):
        yield ins
        if ins.mnemonic == 'ret':
            break


def time_guard(v, pc):
    """Locate both successors of the Option<Instant> tag comparison."""
    code = list(instructions(v, pc, 80))
    pairs = [(cmp.operands[1].imm & 0xffffffff, branch.address + branch.size, branch.operands[0].imm)
             for cmp, branch in zip(code, code[1:])
             if cmp.mnemonic == 'cmp' and cmp.operands[1].type == X86_OP_IMM and branch.mnemonic == 'je']
    check(len(pairs) == 1, (hex(pc), pairs))
    return pairs[0]


def player_tls(t, init):
    """Find RandomState's TLS descriptor in the LAN initializer."""
    offset, = (p for name, pcs in t.symbols.items() for p in pcs
               if '::RandomState>::new::KEYS::' in name and name.endswith('::__RUST_STD_INTERNAL_VAL'))
    slots = []
    for ins in instructions(t.vm, init, 640):
        if ins.mnemonic == 'lea':
            op = ins.operands[1]
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                slot = ins.address + ins.size + op.mem.disp
                if t.vm.rq(slot + 8) == offset:
                    slots.append(slot)
    check(len(slots) == 1, ('RandomState TLS', slots))
    return slots[0]


def run(path=None, previous=False):
    if path is None:
        with patch.object(emu, 'SO', str(REF_DIR / 'game/libgraphwarrust.so')):
            t = next(gd.targets(None, []))
        v = t.vm
        binding, live = v.rq(0x9ba6b0), 0x14f0
        ensure, naming, construct, validity, empty, utf8 = (
            v.rq(p) for p in (0x9ba6a8, 0x9bb698, 0x9bb6a0, 0x9bad68, 0x9bc240, 0x9ba9b0))
        check(utf8 == 0x896310)
        init = {BUTTON: 0x4e3e00, LAN: 0x4f8e80}
        process, draw, tls = 0x4e42a0, 0x4d8100, 0x9ba778
    else:
        t = gd.player(path)
        v = t.vm

        def one(*parts):
            found = {p for name, pcs in t.symbols.items() if '::{closure#' not in name
                     and all(s in name for s in parts) for p in pcs}
            check(len(found) == 1, (parts, found))
            return found.pop()

        layout = linux_player_layout(v, path, one('::BindingStorage>::storage::BINDING'))
        binding, live = layout.binding, layout.live
        ensure = one('::BindingStorage>::ensure_main_thread')
        naming = one('::ClassId>::string_sys')
        construct = one('godot_ffi::classdb_construct_object')
        validity = one('::InstanceId>::lookup_validity')
        empty = one('::GString>::is_empty')
        utf8 = one('::GString as core::convert::From<&str>>::from')
        init = {BUTTON: one('::GraphwarButton as ', '::IButton>::init'),
                LAN: one('::GraphwarLanVBox as ', '::IVBoxContainer>::init')}
        process = one('::GraphwarButton as ', '::IButton>::process')
        draw = one('::GraphwarLongPressAnimation as ', '::IControl>::draw')
        tls = player_tls(t, init[LAN])

    rows, _ = gd.initialize(t, t.initializers())
    inactive, consume, skip = time_guard(v, process)
    tag, paint, done = time_guard(v, draw)
    check(inactive == tag == (0x3b9aca00 if path is None else 0xffffffff))
    kind = 'previous' if previous else t.system
    print(kind, hashlib.sha256(v.data).hexdigest(), 'button init', hex(init[BUTTON]),
          'UTF-8 wrapper', hex(utf8), 'inactive', hex(inactive))
    obj, iid = v.alloc(256), 0xabcdef456

    def id_for(u):
        check(u.reg_read(DI) == obj)
        return iid

    def string(u, slot):
        if slot == UTF8:
            check((u.reg_read(SI), u.reg_read(DX)) == (1, 0))
        else:
            check(u.reg_read(SI) == 0)
        strings.append(slot)
        v.wq(u.reg_read(DI), 0xa1100 + len(strings))

    def save(u, slot):
        check(u.reg_read(DI) == obj)
        p = u.reg_read(DX)
        bound.append((slot, p))
        cell = v.rq(p)
        check(v.rq(cell + 8) == cell + 0x30)
        states.append(v.rd(cell + 0x30, size))

    v.wr(binding + live, b'\1')
    for slot, fn in [(0x460, id_for), (0x440, lambda u: save(u, 0x440)), (0x430, lambda u: save(u, 0x430)),
                     (UTF8, lambda u: string(u, UTF8)), (DEFAULT, lambda u: string(u, DEFAULT))]:
        addr = v.alloc(16)
        v.hook(addr, fn)
        v.wq(binding + slot, addr)
    v.hook(ensure, lambda u: 0)
    v.hook(naming, lambda u: u.reg_read(DI))
    v.hook(construct, lambda u: obj)
    v.hook(validity, lambda u: int(u.reg_read(DI) == iid))
    seed = emu.TLS + 0x4000 * v.rq(tls) + v.rq(tls + 8)
    v.wr(seed, pack('<QQB', 0x1337, 0x7426, 1))
    for pc in (*init.values(), consume, skip, paint, done, utf8):
        v.trace(pc, lambda u, pc: entered.append(pc))

    # Positive control independent of the registered callbacks.
    strings, entered = [], []
    check(v.invoke(utf8, 1, 0) == 0xa1101 and strings == [UTF8] and entered == [utf8])
    if previous:
        default = one('::GString>::new')
        v.trace(default, lambda u, pc: entered.append(pc))
        strings, entered = [], []
        check(v.invoke(default) == 0xa1101 and strings == [DEFAULT] and entered == [default])

    channels = set()
    for cls, (size, offset) in LAYOUT.items():
        for mode in ('create', 'recreate'):
            strings, bound, states, entered = [], [], [], []
            pc = rows[cls][mode]
            ret = v.invoke(pc, 0, 0 if mode == 'create' else obj)
            check(len(bound) == 2, (kind, cls, mode, bound))
            p = bound[0][1]
            check(bound == [(0x440, p), (0x430, p)], bound)
            check(ret == (obj if mode == 'create' else p))
            st = v.rq(p) + 0x30
            check(states[0] == states[1] == v.rd(st, size))
            base = st + offset
            check(v.rd(base, 24) == v.rd(p + 8, 24))
            check((v.rq(base + 8), v.rq(base + 16)) == (obj, iid))
            check(v.rd(v.rq(base) + 16, 1) == b'\1')
            expected = [DEFAULT if previous else UTF8] * 2 if cls == BUTTON else []
            check(strings == expected, f'{kind} {cls} {mode} string slots {list(map(hex, strings))}, '
                  f'expected {list(map(hex, expected))}')
            calls = [init[cls]] if cls in init else []
            if cls == BUTTON:
                calls += [default if previous else utf8] * 2
            check(entered == calls, (cls, mode, entered, calls))
            entered.clear()

            if cls == BUTTON:
                check(v.rq(st) == v.rq(st + 0x18) == 0)
                check(v.rd(st + 0x38, 24) == pack('<QQQ', 0, 8, 0))
                check(v.rd(st + 0x50, 12) == pack('<QI', 0, 500_000_000))
                check(v.rd(st + 0x68, 4) == pack('<I', inactive))
                check(v.rd(st + 0x88, 16) == pack('<QQ', 0xa1101, 0xa1102))
                # Force nonempty input to test the time guard separately.
                v.hook(empty, lambda u: 0)
                v.invoke(process, st, xmm=[1/60])
                check(entered == [skip])
                v.wr(st + 0x60, pack('<QI', 7, 123))
                v.invoke(process, st, xmm=[1/60])
                check(entered == [skip, consume, skip] and v.rd(st + 0x68, 4) == pack('<I', inactive))
                detail = f'500 ms, inactive, string slots {list(map(hex, strings))}'
            elif cls == ANIMATION:
                check(v.rd(st + 0x20, 4) == pack('<I', inactive))
                v.invoke(draw, st)
                check(entered == [done])
                detail = 'inactive draw returned'
            else:
                check(v.rq(st) == v.rq(st + 16) == 1)
                chan = v.rq(st + 8)
                check(chan == v.rq(st + 24) and chan and chan not in channels)
                check(v.rd(chan, 16) == v.rd(chan + 128, 16) == bytes(16))
                check(v.rd(chan + 384, 17) == pack('<QQB', 1, 1, 0))
                check(v.rd(st + 0x40, 24) == bytes(24))
                check(v.rd(v.rq(st + 0x38), 16) == b'\xff' * 16)
                check(v.rd(st + 0x58, 16) == pack('<QQ', 0x1337 + len(channels), 0x7426))
                check(v.rq(seed) == 0x1338 + len(channels))
                channels.add(chan)
                check(v.rd(st + 0x68, 1) == b'\0')
                detail = 'fresh channel, empty rows, seeded hash, show_global=false'
            print(kind, cls, mode, hex(pc), detail)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--previous', type=Path, help='expect two default string calls')
    parser.add_argument('--player', type=Path, help='expect two empty UTF-8 string calls')
    args = parser.parse_args()
    run()
    if args.previous:
        run(args.previous, previous=True)
    if args.player:
        run(args.player)
