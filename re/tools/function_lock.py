#!/usr/bin/env python3
"""Run the seven FunctionManager lock sites with an empty table and one flag change.

Use --check for the supplied originals. Add --player or --previous to compare
Linux player shared libraries with symbols after/before the message change.
The player source must match this checkout for --player. Inputs are synthetic.
Two Windows sites and one Intel Mac site are inline fragments. Every error
path stops before the panic helper executes. No unwinding or scheduling runs.
"""
import argparse
import gc
import subprocess
from pathlib import Path
from struct import pack, unpack

from function_ingress import windows_setup
from function_manager_oracle import NONE, SID, Oracle
from lan_tick_return import method as player_method
from linux_oracle import _require as check
from macos_machine import END, STACK, arm, mac_imports, x86
from macos_module_check import Modules, specializations
from macos_symbols import Mach, slices
from module_container_oracle import MAGIC, AndroidOracle
from player_client_machine import PLAYER_CLIENT_CTOR, REPLAY_ENDPOINT, PlayerRoom
from player_machine import (
    CX,
    DI,
    DX,
    R8,
    SI,
    SP,
    Machine,
    player_elf_machines,
    rustc_196,
)
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from windows_name_rank import B, WindowsRoom

FILE = b'src/graphwar_function_manager.rs'
MESSAGE = b'called `Result::unwrap()` on an `Err` value'
CUSTOM = b'function data mutex poisoned'
OWNER = 'graphwar_function_manager::GraphwarFunctionManager'
# Original Linux entry, call to unwrap_failed, panic::Location and source position.
LINUX = {
    'get_function': (0x455B60, 0x455DCC, 0x9569E8, 165, 26),
    'set_function': (0x455E30, 0x45647A, 0x956A30, 158, 41),
    'get_function_text': (0x4565F0, 0x4567A0, 0x956A60, 169, 26),
    'set_function_points': (0x456810, 0x456AB7, 0x956A78, 192, 41),
    'set_function_active_tick': (0x456B80, 0x456D79, 0x956AA8, 181, 41),
    'get_active_functions_on_tick': (0x456DF0, 0x456F15, 0x956AD8, 208, 37),
    'get_active_functions_on_tick_no_fade': (0x456F80, 0x4570A5, 0x956AF0, 213, 37),
}


def error_args(vm, name, lock, args, *, previous=False, addresses=None):
    """Read the message slice, erased error, vtable and source from the guest ABI."""
    msg, length, error, vtable, location = args
    expected = CUSTOM if previous and name != 'set_function' else MESSAGE
    check(length == len(expected) and vm.rd(msg, length) == expected, (name, 'message'))
    check(vm.rq(error) == lock and vtable != 0, (name, 'PoisonError guard'))
    check(vm.rq(location + 8) == len(FILE) and vm.rd(vm.rq(location), len(FILE)) == FILE,
          (name, 'source path'))
    pos = unpack('<II', vm.rd(location + 16, 8))
    if addresses is not None:
        check((msg, vtable, location) == addresses, (name, 'pointers'))
        check(pos == LINUX[name][-2:], (name, 'line/column', pos))
    else:
        check(all(pos), (name, 'empty player location'))
        if not previous:
            lines = (Path(__file__).resolve().parents[2] / FILE.decode()).read_bytes().splitlines()
            line, column = pos
            check(line <= len(lines) and lines[line-1][column-1:].startswith(b'unwrap()'),
                  (name, 'different player source', pos))
            expected_fn = b'    pub fn ' + name.encode() + b'('
            enclosing = next(row for row in reversed(lines[:line]) if row.startswith(b'    pub fn '))
            check(enclosing.startswith(expected_fn), (name, 'wrong player function', pos))
    return pos


class Client(PlayerRoom):
    """Find the receiver by decoding and dispatching an update for a missing owner."""

    def __init__(self, path):
        # Only the player allocator/imports and constructor are needed. Legacy
        # mangling can erase type arguments on the registry's generic getter.
        Machine.__init__(self, path)
        self.seed = 111
        self.client = self.alloc(72)
        addr = self.alloc(32)
        self.wr(addr, REPLAY_ENDPOINT)
        ctor = self.pick((*PLAYER_CLIENT_CTOR, '::GraphwarGameClient::new'))
        self.invoke(ctor, self.client, addr, 0, 0, 0)
        self.queue = self.rq(self.client)
        modules = self.client + 64
        check(self.rq(self.rq(modules) + 48) == 22, 'client registry')
        pc = player_method(self, OWNER, 'set_function_active_tick')
        receivers = []

        def capture(u, *_):
            receivers.append(u.reg_read(DI))

        hook = self.uc.hook_add(UC_HOOK_CODE, capture, begin=pc, end=pc)
        raw = b'{"FunctionActive":{"owner_id":123,"active_tick":100}}'
        buf = self.alloc(len(raw))
        self.wr(buf, raw)
        event = self.alloc(72)
        self.invoke(player_method(self, 'graphwar_event::GraphwarEvent', 'deserialize'), event, buf, len(raw))
        check(self.rd(event, 16) == pack('<QII', NONE + 36, 123, 100), 'decoded FunctionActive')
        dispatch = player_method(self, 'graphwar_remote_event_handler::GraphwarRemoteEventHandler',
                                 'handle_server_remote_event')
        self.invoke(dispatch, event, self.client, modules)
        self.uc.hook_del(hook)
        self.fm, = receivers
        check(self.rd(self.fm, 24) == pack('<3Q', self.fm - 24, self.queue, self.rq(modules)),
              'function manager identity')
        check(self.rq(self.fm - 8) == 0, 'outstanding borrow')
        check(self.blocks[self.rq(self.fm + 24)] == (72, 8), 'Arc allocation')


class Stopped(Exception):
    """Stop a Linux emulation at the expected error call."""


def linux_case(name, flag, path=None, previous=False, none=NONE):
    entry, caller, location, *_ = LINUX[name]
    if path is None:
        vm = Oracle()
        check(vm.rq(0x9BAC98) == 0x3C2530 and vm.rq(0x9BA678) == 0x925430, 'GOT')
        fail = 0x925430
        vm.sid = SID
        vm.op = {'set_function': 'set', 'set_function_points': 'points',
                 'set_function_active_tick': 'active'}.get(name, 'read')
    else:
        vm = Client(path)
        entry = player_method(vm, OWNER, name)
        fail = vm.one('core::result::unwrap_failed')

    lock = vm.rq(vm.fm + 24) + 16
    before = vm.rq(vm.queue + 48)
    check(vm.rq(lock + 32) == 0 and vm.rd(lock, 5) == bytes(5), (name, 'initial state'))
    vm.wr(lock + 4, bytes([flag]))
    data = vm.alloc(24)
    if name == 'set_function':
        vm.wr(data, b'x')
        args = vm.fm, SID, data, 1, 0, 0
    elif name == 'set_function_points':
        vm.wr(data, pack('<3Q', none, 0, 0))
        args = vm.fm, SID, data
    elif name == 'set_function_active_tick':
        args = vm.fm, SID, 0, 0
    else:
        args = data, vm.fm, 100 if name.startswith('get_active') else SID

    accesses = []
    positions = []

    def observe(uc, kind, address, size, value, _):
        write = kind == UC_MEM_WRITE
        if not write:
            value = int.from_bytes(vm.rd(address, size), 'little')
        accesses.append((write, address - lock, size, value))

    def stop(uc, *_):
        reg = uc.reg_read
        ret = vm.rq(reg(SP))
        pointers = None
        if path is None:
            check(ret == caller + 6, (name, 'unwrap caller'))
            pointers = 0x1C15D7, 0x9573F0, location
        else:
            end = min(pc for pc, _ in vm.symbols if pc > entry)
            check(entry < ret <= end, (name, 'player caller', ret))
        positions.append(error_args(vm, name, lock, [reg(r) for r in (DI, SI, DX, CX, R8)],
                                    previous=previous, addresses=pointers))
        raise Stopped

    vm.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, observe, begin=lock, end=lock + 4)
    vm.uc.hook_add(UC_HOOK_CODE, stop, begin=fail, end=fail)
    vm.uc.ctl_flush_tb()
    try:
        vm.invoke(entry, *args)
    except Stopped:
        check(flag, (name, 'unexpected panic'))
    check(len(positions) == flag, (name, 'panic count'))
    expected = [(False, 0, 4, 0), (True, 0, 4, 1), (False, 4, 1, flag)]
    if not flag:
        expected += [(False, 0, 4, 1), (True, 0, 4, 0)]
    check(accesses == expected, (name, flag, accesses))
    check(vm.rd(lock, 5) == pack('<IB', flag, flag), (name, 'lock state'))
    added = int(name == 'set_function' and not flag)
    check((vm.rq(lock + 32), vm.rq(vm.queue + 48) - before) == (added, added), (name, 'map/queue'))
    return positions


def run_linux(path=None, previous=False):
    none = NONE if path is None or rustc_196(path) else (1 << 64) - 1
    positions = []
    for name in LINUX:
        for flag in (0, 1):
            positions.extend(linux_case(name, flag, path, previous, none))
            gc.collect()
    check(len(set(positions)) == 7, 'duplicate error location')
    role = 'original' if path is None else ('previous' if previous else 'player')
    print('Linux', role, '7 returns + 7 poisoned locks', positions)


def set_up(vm, modules, flag, mutex=None):
    queue = vm.rc(64)
    vm.wr(queue + 24, pack('<7Q', 0, 8, 0, 0, 0, 8, 0))
    states = vm.rc(48 if mutex is None else 56)
    empty = vm.alloc(32)
    vm.wr(empty, bytes([255]) * 32)
    lock = states + 16
    data = pack('<6Q', empty, 0, 0, 0, 12345, 67890)
    if mutex is None:
        vm.wr(lock, pack('<IB3x', 0, flag) + data)
    else:
        vm.wr(lock, pack('<QQ', mutex, flag) + data)
    rc = vm.rc(32)
    vm.wr(rc + 24, pack('<4Q', rc, queue, modules, states))
    return queue, rc, lock


def arm_branch(code, load, call, offset, fail):
    # LDRB Wt, [Xn, #offset] followed by CBNZ Wt, error_block.
    ldrb, cbnz = unpack('<II', code)
    check(ldrb & ~1023 == 0x39400000 | (offset << 10), (load, 'poison byte'))
    check(cbnz == 0x35000000 | (((call - 40 - load - 4) // 4) << 5) | (ldrb & 31), (load, 'CBNZ'))
    return pack('<I', 0x94000000 | ((fail - call) // 4))


def inputs(vm, name, manager):
    text = vm.alloc(1)
    vm.wr(text, b'x')
    points = vm.alloc(24)
    vm.wq(points, NONE)
    rest = {'set_function': (text, 1, 0, 0),
            'set_function_points': (points,), 'set_function_active_tick': (0, 0)}.get(name, ())
    return (manager, 213, *rest), None if rest else vm.alloc(24)


# Android entry, acquire, poison load, release, call and Location.
ANDROID = {
    'get_function': (0x4887f4, 0x488830, 0x488850, 0x488920, 0x488a64, 0x856d78),
    'set_function': (0x488a9c, 0x488c80, 0x488ca0, 0x488e58, 0x488ef8, 0x856dc0),
    'get_function_text': (0x489050, 0x489084, 0x4890a4, 0x489184, 0x489240, 0x856df0),
    'set_function_points': (0x489278, 0x4892bc, 0x4892dc, 0x4893a0, 0x489524, 0x856e08),
    'set_function_active_tick': (0x4895ec, 0x489630, 0x489650, 0x489758, 0x48980c, 0x856e38),
    'get_active_functions_on_tick': (0x489858, 0x489884, 0x4898a4, 0x489900, 0x4899bc, 0x856e68),
    'get_active_functions_on_tick_no_fade': (0x4899f8, 0x489a24, 0x489a44, 0x489aa0, 0x489b5c, 0x856e80),
}
ANDROID_FAIL = 0x836D90


def verify_android():
    vm = AndroidOracle()
    symbols = {}
    for line in subprocess.check_output(['nm', '-SC', '--defined-only', vm.so], text=True).splitlines():
        fields = line.split(None, 3)
        if len(fields) == 4:
            symbols.setdefault(fields[3], []).append((int(fields[0], 16), int(fields[1], 16)))
    check(symbols['core::result::unwrap_failed'] == [(ANDROID_FAIL, 0x4c)], 'unwrap_failed symbol')
    for method, (entry, acquire, load, release, call, *_) in ANDROID.items():
        [(address, size)] = symbols['graphwarrust::graphwar_function_manager::GraphwarFunctionManager::' + method]
        check(address == entry < acquire < load < release < call < entry + size, method)
        check(vm.rd(call, 4) == arm_branch(vm.rd(load, 8), load, call, 20, ANDROID_FAIL),
              (method, 'BL'))


def android_case(name, flag):
    entry, acquire, load, release, call, site = ANDROID[name]
    vm = AndroidOracle()
    modules = vm.module_container()
    vm.add_module(modules, 0x49e870, vm.rc(72))
    queue, rc, lock = set_up(vm, modules, flag)
    args, output = inputs(vm, name, rc + 24)
    events = []

    def record(uc, access, addr, size, value, _):
        pc = uc.reg_read(arm.UC_ARM64_REG_PC)
        if access == UC_MEM_WRITE:
            events.append((pc, addr - lock, size, value))
        elif addr == lock + 4:
            events.append((pc, addr - lock, size, vm.rd(addr, 1)[0]))

    vm.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, record, begin=lock, end=lock + 4)
    vm.call(entry, args, sret=output, stop_at=ANDROID_FAIL,
            max_steps=1_000_000)
    expected = [(acquire, 0, 4, 1), (load, 4, 1, flag)]
    if not flag:
        expected.append((release, 0, 4, 0))
    check(events == expected, (name, flag, events))
    check(vm.rd(lock, 5) == pack('<IB', flag, flag), name + ' mutex state')
    n = int(name == 'set_function' and not flag)
    check((vm.rq(lock + 32), vm.rq(queue + 48)) == (n, n), name + ' map/queue')
    reg = vm.uc.reg_read
    check(reg(arm.UC_ARM64_REG_PC) == (ANDROID_FAIL if flag else MAGIC), name + ' stop')
    if flag:
        check(reg(arm.UC_ARM64_REG_LR) == call + 4, name + ' caller')
        error_args(vm, name, lock, [reg(arm.UC_ARM64_REG_X0 + i) for i in range(5)],
                   addresses=(0x1a091f, 0x857980, site))


# macOS entry or inlined block, poison load, call and Location.
MAC_ARM = {
    'get_function': (0xa04d4, 0xa0520, 0xa05bc, 0x70a2b0),
    'set_function': (0xa0608, 0xa0804, 0xa0a58, 0x70a2f8),
    'get_function_text': (0xa0b8c, 0xa0bd8, 0xa0d34, 0x70a328),
    'set_function_points': (0xa0d80, 0xa0dd8, 0xa0fec, 0x70a340),
    'set_function_active_tick': (0xa1098, 0xa10f4, 0xa1274, 0x70a370),
    'get_active_functions_on_tick': (0xa12e4, 0xa1338, 0xa1594, 0x70a3a0),
    'get_active_functions_on_tick_no_fade': (0xa1610, 0xa1664, 0xa18b8, 0x70a3b8),
}
MAC_INTEL = {
    'get_function': (0x13e8f0, 0x13e93b, 0x13eb5a, 0x76c608),
    'set_function': (0x13ebb0, 0x13ee71, 0x13f137, 0x76c650),
    'get_function_text': (0x13f240, 0x13f28a, 0x13f3e2, 0x76c680),
    'set_function_points': (0x13f430, 0x13f47f, 0x13f6e2, 0x76c698),
    'set_function_active_tick': (0x13f780, 0x13f7d6, 0x13f96a, 0x76c6c8),
    'get_active_functions_on_tick': (0x150909, 0x150af3, 0x1516f7, 0x76c6f8),
    'get_active_functions_on_tick_no_fade': (0x13f9e0, 0x13fa2d, 0x13fb07, 0x76c710),
}
INLINE, DRAW, COLLECT, DONE = 'get_active_functions_on_tick', 0x150560, 0xe32e0, 0x150b75
MODULE = 'graphwar_module_container::GraphwarModuleContainer'


def verify_mac(mach, sites, lock, unlock, fail):
    intel = mach.arch == 'x86_64'
    check(mach.one('core::result::unwrap_failed') == fail, 'unwrap_failed')
    prefix = '<std::sys::pal::unix::sync::mutex::Mutex>::'
    check(mach.one(prefix + 'lock') == lock and mach.one(prefix + 'unlock') == unlock, 'mutex')
    for method, (entry, load, call, _) in sites.items():
        name = '<graphwarrust::graphwar_function_manager::GraphwarFunctionManager>::' + method
        if intel and method == INLINE:
            check(name not in mach.names, 'expected inline query')
            owner = ('<graphwarrust::graphwar_plane::GraphwarPlane as '
                     'godot_core::gen::classes::control::re_export::IControl>::draw')
            check(mach.one(owner) == DRAW < entry < load < DONE < call < DRAW + len(mach.span(DRAW)), owner)
            [collector] = [n for n in mach.names if name+'::{closure#0}' in n and n.endswith('>::from_iter')]
            check(mach.one(collector) == COLLECT, 'active query iterator')
            get = specializations(mach, MODULE, 'get_module')
            check(get['GraphwarFunctionManager'] == 0x706a0, 'getter')
        else:
            check(mach.one(name) == entry < load < call < entry + len(mach.span(entry)), name)
        if intel:
            check(mach.data[call:call+5] == pack('<Bi', 0xe8, fail-call-5), method + ' call')
        else:
            check(mach.data[call:call + 4] == arm_branch(mach.data[load:load+8], load, call, 24, fail),
                  (method, 'BL'))


def mac_case(mach, add, row, lock_fn, unlock_fn, fail, method, flag):
    entry, load, call, site = row
    intel = mach.arch == 'x86_64'
    vm = Modules(mach, lse=True)
    mutex = vm.alloc(64)
    events = []

    class Mutexes(dict):
        def __setitem__(self, key, value):
            events.append(('pthread', key, value))
            super().__setitem__(key, value)

    mutexes = Mutexes({mutex: False})
    mac_imports(vm, random_bytes=bytes(range(16)), mutexes=mutexes)
    modules = vm.module_container()
    tick = vm.rc(72)
    vm.wr(tick + 88, pack('<I', 213))
    vm.add_module(modules, add['GraphwarTickHandler'], tick)
    queue, rc, lock = set_up(vm, modules, flag, mutex)
    uc = vm.uc
    inline = intel and method == INLINE
    stop = DONE if inline else END
    if inline:
        for name, state in (('GraphwarFunctionManager', rc), ('GraphwarSoldierManager', vm.rc(128)),
                            ('GraphwarColorManager', vm.rc(128))):
            vm.add_module(modules, add[name], state)
        context = vm.alloc(0x240)
        vm.wq(context + 0x238, modules)
        uc.reg_write(x86.UC_X86_REG_R13, context)
        uc.reg_write(x86.UC_X86_REG_RBP, STACK)
        uc.reg_write(x86.UC_X86_REG_RBX, STACK - 0xb0)
        uc.reg_write(vm.sp, STACK - 0x180)
    else:
        args, output = inputs(vm, method, rc + 24)
        if intel:
            vm.wq(STACK - 8, END)
            uc.reg_write(vm.sp, STACK - 8)
            if output:
                args = (output, *args)
        else:
            uc.reg_write(vm.sp, STACK)
            uc.reg_write(arm.UC_ARM64_REG_LR, END)
            if output:
                uc.reg_write(arm.UC_ARM64_REG_X8, output)
        for reg, value in zip(vm.args, args):
            uc.reg_write(reg, value)

    def record(machine, pc, size, _):
        events.append((pc, machine.reg_read(vm.args[0])))

    def poison(machine, access, addr, size, value, _):
        events.append((machine.reg_read(vm.pc), size, vm.rd(addr, 1)[0]))

    for addr in (lock_fn, unlock_fn) + ((COLLECT, 0x706a0) if inline else ()):
        uc.hook_add(UC_HOOK_CODE, record, begin=addr, end=addr)
    uc.hook_add(UC_HOOK_CODE, lambda machine, *_: machine.emu_stop(), begin=fail, end=fail)
    uc.hook_add(UC_HOOK_MEM_READ, poison, begin=lock + 8, end=lock + 8)
    uc.emu_start(entry, stop, count=1_000_000)
    expected = [(0x706a0, modules + 24)] if inline else []
    expected += [(lock_fn, mutex), ('pthread', mutex, True), (load, 1, flag)]
    if not flag:
        if inline:
            expected.append((COLLECT, STACK - 0x100))
        expected += [(unlock_fn, mutex), ('pthread', mutex, False)]
    check(events == expected, (method, flag, events, expected))
    check(mutexes == {mutex: bool(flag)}, method + ' mutex state')
    check(vm.rq(lock) == mutex and vm.rd(lock + 8, 1) == bytes([flag]), method + ' lock state')
    n = int(method == 'set_function' and not flag)
    check((vm.rq(lock + 40), vm.rq(queue + 48)) == (n, n), method + ' map/queue')
    check(uc.reg_read(vm.pc) == (fail if flag else stop), method + ' stop')
    if inline:
        check(vm.rq(STACK - 0x110) == rc and vm.rq(rc+16) == 1, 'function manager borrow')
        check(vm.rq(modules+16) == 0 and vm.rd(STACK - 0xb0, 4) == pack('<I', 213), 'draw inputs')
    if flag:
        ret = vm.rq(uc.reg_read(vm.sp)) if intel else uc.reg_read(arm.UC_ARM64_REG_LR)
        check(ret == call + (5 if intel else 4), method + ' caller')
        pointers = (0x601e11, 0x76c590) if intel else (0x52eeb6, 0x70a190)
        error_args(vm, method, lock, [uc.reg_read(r) for r in vm.args[:5]], addresses=(*pointers, site))
    else:
        check(uc.reg_read(vm.sp) == (STACK - 0x180 if inline else STACK), method + ' stack')


# Windows owner, acquire, poison load, empty-table release, call and Location (RVAs).
WINDOWS = {
    'get_function': (0xd8940, 0xd8962, 0xd8987, 0xd8a65, 0xd8b7c, 0x14d6be8),
    'set_function': (0xd8be0, 0xd8e7f, 0xd8ea4, 0xd90fc, 0xd91a1, 0x14d6c30),
    'get_function_text': (0xd92d0, 0xd92f0, 0xd9314, 0xd9403, 0xd947a, 0x14d6c60),
    'set_function_points': (0xd94e0, 0xd950d, 0xd9531, 0xd960e, 0xd979c, 0x14d6c78),
    'set_function_active_tick': (0xd9850, 0xd987c, 0xd98a2, 0xd99cf, 0xd9a3a, 0x14d6ca8),
    'get_active_functions_on_tick': (0xc43d0, 0xc4965, 0xc4985, 0xc4a00, 0xc5654, 0x14d6cd8),
    'get_active_functions_on_tick_no_fade': (0xcf7d0, 0xcf918, 0xcf939, 0xcf9b7, 0xd091e, 0x14d6cf0),
}
WIN_FAIL = 0x135f6d0


def verify_windows(g):
    hits = {pc for pc, names in g.text.items() for n in names if n.endswith('4core6result13unwrap_failed')}
    check(hits == {B + WIN_FAIL}, 'unwrap_failed')
    for name, (owner, acquire, load, release, call, *_rest) in WINDOWS.items():
        if name.endswith('no_fade'):
            g.method(('graphwar_audio_control', 'GraphwarAudioControl'), 'process', owner)
        elif name == 'get_active_functions_on_tick':
            check(any('graphwar_plane..GraphwarPlane' in n and 'IControl$GT$4draw' in n
                      for n in g.text[B + owner]), 'Plane draw')
        else:
            g.method(tuple(OWNER.split('::')), name, owner)
        end = min(p - B for p in g.text if p > B + owner)
        check(owner < acquire < load < release < call < end, name)
        check(g.rd(B + call, 5) == b'\xe8' + pack('<i', WIN_FAIL - call - 5), name + ' call')


def open_manager(g):
    g.open_client()
    windows_setup(g)
    # Locate the client receiver without inserting a function.
    methods = []
    pc = B + WINDOWS['set_function_active_tick'][0]
    h = g.uc.hook_add(UC_HOOK_CODE, lambda u, *_: methods.append(u.reg_read(g.ARGS[0])),
                      begin=pc, end=pc)
    ev = g.alloc(72)
    g.wr(ev, pack('<QII', (1 << 63) + 36, 123, 100))
    g.invoke(g.remote, ev, g.client, g.modules)
    g.uc.hook_del(h)
    [manager] = methods
    arc = g.rq(manager + 24)
    check((g.rq(manager), g.rq(manager + 8), g.rq(manager + 16)) ==
          (manager - 24, g.queue, g.rq(g.modules)), 'receiver')
    check(g.rd(arc + 16, 2) == b'\0\0' and g.rq(arc + 48) == g.rq(g.queue + 48) == 0,
          'initial lock/map/queue')
    return manager, arc


def windows_case(g, name, poisoned):
    owner, acquire, load, release, call, site = WINDOWS[name]
    manager, arc = open_manager(g)
    lock = arc + 16
    uc = g.uc
    reg = uc.reg_read
    inline = name.startswith('get_active_')
    if inline:
        # Enter the inlined lock region only. Supply the manager Rc and tick,
        # then stop after release instead of running drawing/audio code.
        sp = g.SP - 8
        uc.reg_write(x86.UC_X86_REG_RSP, sp)
        if name.endswith('no_fade'):
            start, stop = B + 0xcf905, B + 0xcf9b9
            uc.reg_write(x86.UC_X86_REG_RDI, manager - 24)
            uc.reg_write(x86.UC_X86_REG_R15, (1 << 63) - 1)
            uc.reg_write(x86.UC_X86_REG_RBP, 100)
        else:
            start, stop = B + 0xc494a, B + 0xc4a03
            uc.reg_write(x86.UC_X86_REG_R12, manager - 24)
            uc.reg_write(x86.UC_X86_REG_RDI, (1 << 63) - 1)
            uc.reg_write(x86.UC_X86_REG_RBX, sp + 0xb0)
            g.wr(sp + 0x104, pack('<I', 100))
    else:
        start, stop = B + owner, g.END
        sp = g.SP
        g.wq(sp, g.END)
        uc.reg_write(x86.UC_X86_REG_RSP, sp)
        text = g.alloc(1)
        g.wr(text, b'x')
        g.wq(sp + 40, 0)
        g.wq(sp + 48, 0)
        pts = g.alloc(24)
        g.wq(pts, 1 << 63)
        args = {'set_function': (manager, 123, text, 1),
                'set_function_points': (manager, 123, pts),
                'set_function_active_tick': (manager, 123, 0, 0)}.get(name, (g.alloc(64), manager, 123))
        for r, arg in zip(g.ARGS, args):
            uc.reg_write(r, arg)
    g.wr(lock + 1, bytes([poisoned]))
    events = []

    def record(u, access, addr, size, value, _):
        pc = reg(x86.UC_X86_REG_RIP) - B
        if access == UC_MEM_WRITE:
            events.append((pc, addr - lock, size, value))
        elif addr == lock + 1:
            events.append((pc, addr - lock, size, g.rd(addr, 1)[0]))

    uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, record, begin=lock, end=lock + 1)
    uc.hook_add(UC_HOOK_CODE, lambda u, *_: u.emu_stop(), begin=B + WIN_FAIL, end=B + WIN_FAIL)
    uc.ctl_flush_tb()
    uc.emu_start(start, stop, count=1_000_000)
    expected = [(acquire, 0, 1, 1), (load, 1, 1, poisoned)]
    if not poisoned:
        expected.append((release, 0, 1, 0))
    check(events == expected, (name, poisoned, events))
    check(g.rd(lock, 2) == bytes([poisoned, poisoned]), name + ' mutex')
    count = int(name == 'set_function' and not poisoned)
    check((g.rq(arc + 48), g.rq(g.queue + 48)) == (count, count), name + ' map/queue')
    check(reg(x86.UC_X86_REG_RIP) == (B + WIN_FAIL if poisoned else stop), name + ' stop')
    rsp = reg(x86.UC_X86_REG_RSP)
    if not poisoned:
        check(rsp == sp + (0 if inline else 8), name + ' stack')
        return
    check(g.rq(rsp) == B + call + 5, name + ' caller')
    msg, size, err, vtable = (reg(r) for r in g.ARGS)
    loc = g.rq(rsp + 40)
    error_args(g, name, lock, (msg, size, err, vtable, loc),
               addresses=(B + 0x14d7600, B + 0x14d75e0, B + site))


def run_originals():
    for sites in ANDROID, MAC_ARM, MAC_INTEL, WINDOWS:
        check(sites.keys() == LINUX.keys(), 'missing lock sites')
    run_linux()
    verify_android()
    for name in LINUX:
        for flag in (0, 1):
            android_case(name, flag)
            gc.collect()
    print('Android ARM64: seven method entries, normal and poisoned')
    images = slices()
    for arch, sites, addresses in (
        ('arm64', MAC_ARM, (0x487894, 0x4878b0, 0x4e2ad8)),
        ('x86_64', MAC_INTEL, (0x54aa70, 0x54aa90, 0x5b1c20)),
    ):
        mach = Mach(arch, images[arch], extra_crates=(b'unwrap_failed', b'Mutex'))
        verify_mac(mach, sites, *addresses)
        add = specializations(mach, MODULE, 'add_module')
        for name in LINUX:
            for flag in (0, 1):
                mac_case(mach, add, sites[name], *addresses, name, flag)
                gc.collect()
        entries = '7 entries' if arch == 'arm64' else '6 entries + 1 draw fragment'
        print('macOS', arch, entries, 'normal and poisoned')
    for name in LINUX:
        for flag in (0, 1):
            vm = WindowsRoom()
            verify_windows(vm)
            windows_case(vm, name, flag)
            del vm
            gc.collect()
    print('Windows x64: 5 entries + 2 draw/audio fragments, normal and poisoned')


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--check', action='store_true', required=True)
    for option in ('--player', '--previous'):
        parser.add_argument(option, action='append', type=Path, default=[])
    args = parser.parse_args()
    machines = player_elf_machines(args.player, args.previous)
    check(all(abi == 62 for abi in machines.values()), 'expected Linux x86-64 players')
    run_originals()
    for path in machines:
        run_linux(path, path in args.previous)


if __name__ == '__main__':
    main()
