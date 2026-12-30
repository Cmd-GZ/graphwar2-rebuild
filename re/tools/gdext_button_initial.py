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
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP as IP
from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX

import gdext_registration as gd
from gdext_layout import linux_player_layout
from linux_oracle import REF_DIR, _require as check, emu
from player_machine import player_elf_machines, rustc_196

BUTTON, ANIMATION, LAN = 'GraphwarButton', 'GraphwarLongPressAnimation', 'GraphwarLanVBox'
LAYOUT = {BUTTON: (0x98, 0x70), ANIMATION: (0x28, 0), LAN: (0x70, 0x20)}
UTF8, DEFAULT = 0x250, 0x11d0


def init_entry(symbols, cls, interface):
    """In cdylib-only builds, init may survive only in the GodotDefault method."""
    suffix = (f'::{interface}>::init', '::GodotDefault>::__godot_user_init')
    hits = {pc for pc, name in symbols if f'::{cls} as ' in name
            and name.startswith('<gw2_rebuild::') and name.endswith(suffix)}
    check(len(hits) == 1, (cls, suffix, hits))
    return hits.pop()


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


def run(path=None, previous=False, copies=False):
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
        init = {cls: init_entry(((p, name) for name, pcs in t.symbols.items() for p in pcs), cls, interface)
                for cls, interface in [(BUTTON, 'IButton'), (LAN, 'IVBoxContainer')]}
        process = one('::GraphwarButton as ', '::IButton>::process')
        draw = one('::GraphwarLongPressAnimation as ', '::IControl>::draw')
        tls = player_tls(t, init[LAN])

    rows, _ = gd.initialize(t, t.initializers())
    inactive, consume, skip = time_guard(v, process)
    tag, paint, done = time_guard(v, draw)
    expected_tag = 10**9 if path is None or rustc_196(path) else 0xffffffff
    check(inactive == tag == expected_tag, (inactive, tag, expected_tag))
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

    if copies:
        def mark(u, pc):
            nonlocal watch
            check(watch is None)
            watch = u.reg_read(DI) + 0x60
            v.wr(watch, marker)

        def access(u, kind, addr, width, value, action):
            if watch is not None and not bound and addr < watch + 16 and addr + width > watch:
                accesses.append((action, addr - watch, width, u.reg_read(IP)))

        v.trace(init[BUTTON], mark)
        for hook_kind, action in [(UC_HOOK_MEM_READ, 'R'), (UC_HOOK_MEM_WRITE, 'W')]:
            v.uc.hook_add(hook_kind, access, action)

    channels = set()
    for cls, (size, offset) in LAYOUT.items():
        for mode in ('create', 'recreate'):
            strings, bound, states, entered = [], [], [], []
            watch, accesses = None, []
            marker = bytes(range(16)) if mode == 'create' else bytes(range(0xf0, 0x100))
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
                if copies:
                    check(watch is not None and watch != st + 0x60)
                    check(v.rd(st + 0x60, 16) == marker[:8] + pack('<I', inactive) + marker[12:])
                    # The two unaligned vector loads each touch eight bytes of this field.
                    check([a[:3] for a in accesses] == [('W', 8, 4), ('R', 8, 8), ('R', 0, 8)], accesses)
                    if path is None:
                        check([a[3] for a in accesses] == [0x4e3e8e, 0x420cef, 0x420cfb], accesses)
                    for _, _, _, addr in accesses[1:]:
                        ins = next(instructions(v, addr, 15))
                        check(ins.mnemonic == 'movups' and ins.operands[1].type == X86_OP_MEM
                              and ins.operands[1].size == 16, (hex(addr), ins.mnemonic))
                    print(mode, 'timestamp copy PCs', [hex(a[3]) for a in accesses])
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
    parser.add_argument('--copies', action='store_true', help='track inactive time through the registration copies')
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Run without -O")
    paths = [p for p in (args.previous, args.player) if p]
    check(all(m == 62 for m in player_elf_machines(paths).values()), 'expected Linux x86-64')
    run(copies=args.copies)
    if args.previous:
        run(args.previous, previous=True, copies=args.copies)
    if args.player:
        run(args.player, copies=args.copies)
