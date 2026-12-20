#!/usr/bin/env python3
"""Replay both remote dispatchers with decoded events and a live player registry.

The Linux output fixture fixes UTC. Each library builds the inner diagnostic, then
its own format_inner receives a saved copy of the stdout arguments. No socket,
Godot, or actual stdout from the game is used.
"""
import argparse
import csv
import json
import re
import struct
import subprocess

from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86

from linux_oracle import LinuxOracle, ROOT
from macos_closures import direct_calls
from macos_machine import MachMachine, mac_imports
from macos_symbols import images
from module_container_oracle import AndroidOracle, MAGIC
from remote_output_oracle import Output
from windows_machine import WindowsMachine


EVENT = ('graphwar_event', 'GraphwarEvent')
REMOTE = ('graphwar_remote_event_handler', 'GraphwarRemoteEventHandler')


def inputs():
    rows = [json.loads(line) for line in (ROOT / 'fixtures/event_layout_truth.jsonl').read_text().splitlines()]
    assert [row['tag'] for row in rows] == list(range(74))
    keys = []
    with (ROOT / 'fixtures/remote_dispatch_entries.tsv').open() as source:
        for row in csv.DictReader((s for s in source if not s.startswith('#')), delimiter='\t'):
            if row['route'] == 'diagnostic-default':
                keys.append((row['direction'] == 'client_to_server', int(row['tag'])))
    assert len(set(keys)) == len(keys) == 82 and sum(up for up, _ in keys) == 49
    expected = {}
    for line in (ROOT / 'fixtures/remote_output_truth.jsonl').read_text().splitlines():
        row = json.loads(line)
        key = row['upstream'], row['tag']
        if key in keys:
            assert expected.setdefault(key, row['line']) == row['line']
    assert set(expected) == set(keys)
    return [(up, rows[tag], expected[up, tag]) for up, tag in keys]


def check_linux_calls():
    import addr_probe

    ctx = addr_probe.Ctx(addr_probe.SO_DEFAULT)
    calls, rips, _ = ctx.index()
    # Positive control for function references through a relocated slot.
    assert ctx.rel[0x9bac98] == 0x3c2530 and 0x3c30c1 in rips[0x9bac98]
    expected = {
        0x3dee00: (0x3a24, [0x45b480, 0x45b4fd]),
        0x3e2830: (0x30d9, [0x3d634d, 0x3d74be, 0x3d7568, 0x459735, 0x45a13f, 0x45a19c]),
        0x3e5910: (0x168, [0x3df12c, 0x3df1d8, 0x3df250, 0x3df397, 0x3df547, 0x3df6e3,
                          0x3df75e, 0x3dfae7, 0x3dfb6e, 0x3dfbe2, 0x3dfd54, 0x3dfdd5]),
    }
    for pc, (size, sites) in expected.items():
        assert (pc, size) in ctx.fde_ranges and calls[pc] == sites
        assert pc not in ctx.rel.values()


class LeaderPanic(Exception):
    pass


def check_leader(vm, args, client, server, leader, add, lookup, unwrap, borrow):
    """Populate the real player table through PlayerInfo, then call the original scan."""
    # Each platform starts with empty queue and maps. No player buckets, module
    # keys, or vtables are supplied: the original add_module and player arm build them.
    observed = []
    def trace(uc, pc, *_):
        arg = uc.reg_read(args[0])
        if pc in (unwrap, borrow):
            file, size, line, col = struct.unpack('<QQII', vm.rd(arg, 24))
            assert vm.rd(file, size) == b'src/graphwar_remote_event_handler.rs'
            raise LeaderPanic(pc, line, col)
        observed.append((pc, arg, uc.reg_read(args[1]) & 0xffffffff if pc == leader else None))

    def new_map(ptr):
        ctrl = vm.alloc(32)
        vm.wr(ctrl, bytes([255]) * 32)
        vm.wr(ptr, struct.pack('<6Q', ctrl, 0, 0, 0, 12345, 67890))

    def refer(value):
        ptr = vm.alloc(8)
        vm.wq(ptr, value)
        return ptr

    def fixture():
        modules = LinuxOracle.rc(vm, 48)
        new_map(modules + 24)
        queue = LinuxOracle.rc(vm, 64)
        vm.wr(queue + 24, struct.pack('<8Q', 0, 8, 0, 0, 0, 8, 0, 0))
        players = LinuxOracle.rc(vm, 72)
        vm.wr(players + 24, struct.pack('<3Q', players, queue, modules))
        vm.wq(players + 8, 2)
        vm.wq(modules + 8, 3)
        new_map(players + 48)
        LinuxOracle.add_module(vm, modules, add, players)
        return players, refer(queue), refer(modules)

    def fails(ptr, expected):
        try:
            vm.invoke(leader, ptr, 0)
        except LeaderPanic as e:
            assert e.args == expected, e.args
        else:
            raise AssertionError(expected)

    for address in (leader, lookup, unwrap, borrow):
        vm.uc.hook_add(UC_HOOK_CODE, trace, begin=address, end=address)
    cases = [row for line in (ROOT / 'fixtures/client_remote_dispatch_truth.jsonl').read_text().splitlines()
             if (row := json.loads(line))['kind'] == 'is_leader']
    assert len(cases) == 16 and sum(len(case['players']) for case in cases) == 33
    rejected = 0
    for case in cases:
        pm, queue, weak = fixture()
        for pid, cid in case['players']:
            event = vm.alloc(72)
            vm.wr(event, struct.pack('<QII', (1 << 63) | 13, pid, cid) + bytes(56))
            vm.invoke(server, event, queue, weak)
        n = len(case['players'])
        assert vm.rq(pm + 72) == vm.rq(vm.rq(queue) + 48) == n
        connection = case['connection_id']
        call = [(leader, weak, connection), (lookup, weak, None)]
        for count in (0, 1):
            vm.wq(pm + 16, count)
            before = vm.rd(pm, 96), vm.rd(vm.rq(weak), 72)
            observed.clear()
            answer = vm.invoke(leader, weak, connection)
            if isinstance(vm, WindowsMachine):
                answer = answer[0]
            assert (answer & 0xff) == case['is_leader'], case
            assert observed == call, observed
            assert (vm.rd(pm, 96), vm.rd(vm.rq(weak), 72)) == before
        vm.wq(pm + 16, 0)
        if not case['is_leader']:
            # A non-leader LockRequest never needs a state manager or a stream.
            event = vm.alloc(72)
            vm.wr(event, struct.pack('<QB', (1 << 63) | 68, 1) + bytes(63))
            observed.clear()
            if isinstance(vm, WindowsMachine):
                vm.wq(vm.SP + 40, weak)
                # R9 carries the queue itself on Windows (see ban_lookup_oracle.py).
                vm.invoke(client, connection, event, 0, vm.rq(queue))
            else:
                vm.invoke(client, connection, event, 0, queue, weak)
            assert observed == call and vm.rq(vm.rq(queue) + 48) == n, observed
            rejected += 1
    assert rejected == 12
    empty = LinuxOracle.rc(vm, 48)
    new_map(empty + 24)
    expired = LinuxOracle.rc(vm, 48)
    vm.wq(expired, 0)
    for ptr in (refer(2**64 - 1), refer(empty), refer(expired)):
        fails(ptr, (unwrap, 135, 103))
    for count in (2**64 - 1, (1 << 63) - 1):
        pm, _, weak = fixture()
        vm.wq(pm + 16, count)
        fails(weak, (borrow, 136, 40))


class Reference(Output):
    def __init__(self):
        super().__init__(synthetic=False)
        self.dropped = []
        self.trace(0x3e6830, self.destructor)

    def destructor(self, uc, _):
        ptr = uc.reg_read(x86.UC_X86_REG_RDI)
        self.dropped.append((ptr, self.rq(ptr), len(self.lines)))

    def capture(self, uc):
        args = uc.reg_read(x86.UC_X86_REG_RSI)
        self.time = self.rd(self.rq(args), 12)
        super().capture(uc)

    def run_full(self, frames):
        times = set()
        for up, row, expected in frames:
            data = row['event'].encode()
            src, ptr = self.alloc(len(data)), self.alloc(72)
            self.wr(src, data)
            self.invoke(0x5041b0, ptr, src, len(data))
            assert self.rq(ptr) == row['head']
            self.dropped.clear()
            self.visits.clear()
            if up:
                self.invoke(0x3dee00, 10, ptr, 0, 0, 0)
            else:
                self.invoke(0x3e2830, ptr, 0, 0)
            assert self.dropped == [(ptr, row['head'], 1)]
            times.add(self.time)
            (template, args), = self.lines
            self.lines.clear()
            out = self.alloc(24)
            self.invoke(0x91ded0, out, template, args)
            assert self.visits == [0x47f4d0, 0x461ca0, 0x4dc3f0, 0x3d0c60]
            assert self.rd(self.rq(out + 8), self.rq(out + 16)) == expected.encode()
        stamp, = times
        return stamp


class Platform:
    def __init__(self, name, stamp, image=None):
        self.name = name
        self.stamp = stamp
        self.windows = name == 'Windows'
        self.android = name == 'Android'
        self.allocations = None
        if self.windows:
            vm = self.vm = WindowsMachine()
            self.allocations = vm.memory_imports()
            self.decode = vm.method(EVENT, 'deserialize', 0x1a78c0)
            self.client = vm.method(REMOTE, 'handle_client_remote_event', 0x197680)
            self.server = vm.method(REMOTE, 'handle_server_remote_event', 0x19b180)
            base = vm.pe.image_base
            now, stdout, drop, self.format = [base + a for a in (0x48b850, 0x1313150, 0x1a2620, 0x1352e60)]
            self.leader = vm.method(REMOTE, 'is_leader', 0x19def0)
            # GameClient::new calls PlayerManager::new, then the add monomorphization.
            for site, target in ((0x132a20, 0x11cdd0), (0x132a2b, 0x4f370), (0x19defb, 0x52cb0)):
                insn, disp = struct.unpack('<Bi', vm.rd(base + site, 5))
                assert insn == 0xe8 and site + 5 + disp == target
            self.player = [base + a for a in (0x4f370, 0x52cb0, 0x135f6b0, 0x135f470)]
            self.args = vm.ARGS
            self.arm = False
        elif self.android:
            vm = self.vm = AndroidOracle()
            self.client, self.server, self.decode = 0x3e3ad0, 0x3e6df0, 0x4691a4
            now, stdout, drop, self.format = 0x6c30f8, 0x81a7fc, 0x3eac9c, 0x82fa28
            self.leader = 0x3e995c
            self.player = (0x49f260, 0x4a3c50, 0x836d74, 0x836ca0)
            self.args = (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1)
            self.arm = True
        else:
            vm = self.vm = MachMachine(image, lse=True)
            self.allocations = mac_imports(vm)
            self.arm = vm.arm
            self.args = vm.args
            self.decode = image.one('<graphwarrust::graphwar_event::GraphwarEvent>::deserialize')
            prefix = '<graphwarrust::graphwar_remote_event_handler::GraphwarRemoteEventHandler>::'
            self.client = image.one(prefix + 'handle_client_remote_event')
            self.server = image.one(prefix + 'handle_server_remote_event')
            syms = subprocess.check_output(['llvm-nm', '--numeric-sort', '-'], input=image.data).decode()

            shared = ({dst for _, dst in direct_calls(image, self.client)} &
                      {dst for _, dst in direct_calls(image, self.server)})

            def symbol(pattern, candidates=shared):
                pc, = [int(f[0], 16) for line in syms.splitlines() if len(f := line.split()) == 3
                       and f[1] in ('t', 'T') and int(f[0], 16) in candidates and re.search(pattern, f[2])]
                return pc

            now = symbol('3Utc3now$')
            stdout = symbol('5stdio6__print$')
            drop = symbol(r'9drop_glueNtNtCs\w+_12graphwarrust14graphwar_event13GraphwarEventE')
            self.format = symbol('5alloc3fmt6format12format_inner$')
            self.leader = image.one(prefix + 'is_leader')
            calls = {dst for _, dst in direct_calls(image, self.leader)}
            module = '<graphwarrust::graphwar_module_container::GraphwarModuleContainer>::'
            manager = '::<graphwarrust::graphwar_player_manager::GraphwarPlayerManager>'
            self.player = (image.one(module + 'add_module' + manager),
                           image.one(module + 'get_module_wk' + manager),
                           symbol('13unwrap_failed$', calls),
                           symbol('30panic_already_mutably_borrowed$', calls))
            assert self.player[1] in calls
        self.drops = []
        self.outputs = []
        self.clocks = 0
        for addr, fn in ((now, self.clock), (stdout, self.capture), (drop, self.destructor)):
            vm.uc.hook_add(UC_HOOK_CODE, fn, begin=addr, end=addr)

    def ret(self, uc):
        if self.arm:
            uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            uc.reg_write(x86.UC_X86_REG_RIP, self.vm.rq(sp))
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)

    def clock(self, uc, *_):
        self.clocks += 1
        ptr = uc.reg_read(arm.UC_ARM64_REG_X8 if self.arm else self.args[0])
        self.vm.wr(ptr, self.stamp)
        if not self.arm:
            uc.reg_write(x86.UC_X86_REG_RAX, ptr)
        self.ret(uc)

    def destructor(self, uc, *_):
        ptr = uc.reg_read(self.args[0])
        self.drops.append((ptr, self.vm.rq(ptr), len(self.outputs)))

    def capture(self, uc, *_):
        vm = self.vm
        template, args = (uc.reg_read(r) for r in self.args[:2])
        time, utc, msg, display = struct.unpack('<4Q', vm.rd(args, 32))
        assert vm.rd(time, 12) == self.stamp
        cap, buf, size = struct.unpack('<3Q', vm.rd(msg, 24))
        assert 0 < size <= cap <= 4096
        data = vm.alloc(72 + size)
        vm.wr(data, struct.pack('<4Q', data + 32, utc, data + 48, display))
        vm.wr(data + 32, self.stamp)
        vm.wr(data + 48, struct.pack('<3Q', cap, data + 72, size))
        vm.wr(data + 72, vm.rd(buf, size))
        self.outputs.append((template, data))
        self.ret(uc)

    def aggregate(self, pc, buffer, *args):
        vm = self.vm
        if self.android:
            vm.call(pc, args, sret=buffer, max_steps=1000000)
            assert vm.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC
        elif self.arm:
            vm.uc.reg_write(arm.UC_ARM64_REG_X8, buffer)
            vm.invoke(pc, *args)
        else:
            vm.invoke(pc, buffer, *args)

    def compare(self, frames):
        vm = self.vm
        for up, row, expected in frames:
            data = row['event'].encode()
            src, ptr = vm.alloc(len(data)), vm.alloc(72)
            vm.wr(src, data)
            before = set(self.allocations or ())
            self.aggregate(self.decode, ptr, src, len(data))
            assert vm.rq(ptr) == row['head']
            self.drops.clear()
            self.clocks = 0
            if up:
                if self.windows:
                    vm.wq(vm.SP + 40, 0)
                    vm.invoke(self.client, 10, ptr, 0, 0)
                else:
                    vm.invoke(self.client, 10, ptr, 0, 0, 0)
            else:
                vm.invoke(self.server, ptr, 0, 0)
            assert self.drops == [(ptr, row['head'], 1)], (self.name, row['tag'], self.drops)
            assert self.clocks == 1
            assert set(self.allocations or ()) == before
            (template, args), = self.outputs
            self.outputs.clear()
            out = vm.alloc(24)
            self.aggregate(self.format, out, template, args)
            result = vm.rd(vm.rq(out + 8), vm.rq(out + 16))
            assert result == expected.encode(), (self.name, result, expected)
        check_leader(vm, self.args, self.client, self.server, self.leader, *self.player)
        print(self.name, '82 diagnostics/drops, 32 leader scans, 12 lock rejections, 5 panic cases checked')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--history', action='store_true')
    ap.add_argument('--check', action='store_true', help='Read-only, the default.')
    args = ap.parse_args()
    check_linux_calls()
    frames = inputs()
    stamp = Reference().run_full(frames)
    check_leader(LinuxOracle(), (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI), 0x3dee00, 0x3e2830,
                 0x3e5910, 0x469f90, 0x46d8c0, 0x925410, 0x925320)
    print('Linux 82 diagnostics/drops, 32 leader scans, 12 lock rejections, 5 panic cases checked')
    for name in ('Windows', 'Android'):
        Platform(name, stamp).compare(frames)
    if args.history:
        from macos_history import load
        versions, _ = load()
    else:
        versions = {'2.0.60': images()}
    for version, slices in versions.items():
        for image in slices.values():
            Platform(f'macOS {version} {image.arch}', stamp, image).compare(frames)


if __name__ == '__main__':
    main()
