#!/usr/bin/env python3
"""Run the supplied Linux client, recorder callbacks and original gzip writer.

The client is offline. Replace the clock and Godot directory, FileAccess
and PackedByteArray boundary. Observe the actual subscription list from
both releases. Keep the compressed bytes out of the repository.
"""
import gzip
import json
import struct
import sys
import zlib

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_R12 as R12, UC_X86_REG_RCX as CX

from event_layout_oracle import DI, DX, SI, LinuxLayout, encode
from linux_oracle import ROOT, emu, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, MAGIC, a64c

OUT = ROOT / 'fixtures/game_recorder_truth.jsonl'


def android_subscriptions():
    a = AndroidOracle()
    calls = []

    def subscribe(uc, *_):
        reg = uc.reg_read
        p, n = reg(a64c.UC_ARM64_REG_X1), reg(a64c.UC_ARM64_REG_X2)
        calls.append(a.rd(p, n).decode())
        assert a.rq(reg(a64c.UC_ARM64_REG_X4) + 32) == 0x3d7b54
        # Only observe the registrations on arm64. The Linux run below
        # actually populates both HashMaps and dispatches through them.
        uc.reg_write(a64c.UC_ARM64_REG_PC, reg(a64c.UC_ARM64_REG_LR))

    a.uc.hook_add(UC_HOOK_CODE, subscribe, begin=0x486bc8, end=0x486bc8)
    a.call(0x3d7e3c, (a.alloc(56), a.rc(64), a.rc(48)), max_steps=1000000)
    assert a.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC
    return calls


class Recorder(LinuxLayout):
    def __init__(self):
        self.second = 1735689600
        self.files = []
        self.operations = []
        self.log_bytes = bytearray()
        self.fail_open = False
        super().__init__()
        # Execute the original acquisition, constructor, 32 subscriptions,
        # add_module and borrow release in the local backend (before connect).
        stack = (emu.STACK + emu.STACK_SZ - 0x1000) & -16
        self.wr(stack + 0x48, self.rd(self.client, 72))
        self.hook(0x515661, lambda _: 0)
        self.constructors = []
        self.trace(0x3d5260, lambda _, pc: self.constructors.append(pc))
        self.invoke_sparse(0x515611, stack=stack)
        assert self.constructors == [0x3d5260]
        self.wr(self.client, self.rd(stack + 0x48, 72))
        last = list(self.layout())[-1]
        assert (last['site'], last['add'], last['size']) == (0x515658, 0x469c70, 56)
        assert len(self.registry) == 23 and len(self.subscriptions) == 101
        self.subs = last['subs']
        assert len(self.subs) == 32 and all(cb == 0x3d4fa0 for _, _, cb in self.subs)
        assert [name for _, name, _ in self.subs] == android_subscriptions()
        self.me = self.registry[-1][-1]
        assert [self.rq(self.me + p) for p in (48, 56, 64)] == [self.me, self.queue, self.modules]
        assert self.rd(self.me + 72, 1) == b'\x08'
        assert (self.rq(self.me), self.rq(self.me + 8)) == (1, 34)
        assert self.rq(self.me + 40) == 0
        self.trace(0x3d5740, self.saving)
        self.trace(0x50afb0, self.compression)
        self.hook(0x3ea170, self.directory)
        self.hook(0x3eaff0, self.open)
        self.hook(0x506280, self.pack)
        self.hook(0x4076e0, lambda _: 0)  # GD object check
        self.hook(self.rq(0x9baf18), self.store)
        self.hook(self.rq(0x9ba920), lambda _: 0)  # drop packed bytes
        self.hook(self.rq(0x9baf20), self.close_file)
        self.hook(0x3b3fba, lambda _: 0)
        self.hook(0x3a70ce, lambda _: 0)
        for addr in (0x3d4fa0, 0x3d5260, 0x3d5740, 0x3d3630, 0x3cb910, 0x3cc060,
                     0x50afb0, 0x508910, 0x50b130, 0x5164b0, 0x46d040):
            assert addr not in self.hook_funcs

    def log_time(self, uc):
        self.wr(uc.reg_read(SI), struct.pack('<QQ', self.second, 987654321))
        return 0

    def saving(self, uc, _):
        assert uc.reg_read(DI) == self.me + 24
        assert self.rq(self.me + 16) == 0xffffffffffffffff
        self.operations.append('save')

    def directory(self, uc):
        assert self.rd(uc.reg_read(DI), uc.reg_read(SI)) == b'user://replays/'
        self.operations.append('mkdir')
        return 0

    def open(self, uc):
        p = uc.reg_read(SI)
        self.path = self.rd(self.rq(p + 8), self.rq(p + 16)).decode()
        assert self.path == f'user://replays/{self.second}' and uc.reg_read(DX) == 2
        self.operations.append('open')
        out = uc.reg_read(DI)
        self.wr(out, struct.pack('<3Q', int(not self.fail_open), 0, 0))
        return out

    def compression(self, uc, _):
        assert uc.reg_read(CX) == 6
        self.operations.append('gzip')

    def pack(self, uc):
        p = uc.reg_read(SI)
        start, end = self.rq(p + 8), self.rq(p + 24)
        assert start == self.rq(p) and start < end <= start + self.rq(p + 16)
        self.packed = self.rd(start, end - start)
        self.packed_ptr = uc.reg_read(DI)
        self.wr(self.packed_ptr, bytes(16))
        self.operations.append('pack')
        return self.packed_ptr

    def store(self, uc):
        assert uc.reg_read(SI) == self.packed_ptr
        self.operations.append('store')
        self.files.append(self.packed)
        return 0

    def close_file(self, _):
        self.operations.append('close')
        return 0

    def record(self, op, tick=None, wire=None, failed=False):
        self.operations.clear()
        self.fail_open = failed
        self.path = None
        before = len(self.files)
        if op == 'tick':
            self.step()
        elif op == 'event':
            event = self.output + 8
            body = wire.encode()
            self.wr(self.buf, body)
            self.decode(event, len(body))
            assert self.rq(event) != (1 << 63) + 74
            self.wr(self.tick + 64, struct.pack('<I', tick))
            self.invoke(0x3d3530, self.queue + 24, event)
            self.invoke(0x3d3630, self.handler, max_steps=30_000_000)
        else:
            # Start immediately after the two AppMode guards, with a client
            # present. Neither the guard nor the rest of the UI is simulated.
            fn, offset = {'root_a': (0x3a7077, 0), 'root_b': (0x3b3f64, 0x1f8)}[op]
            self.uc.reg_write(R12, self.client - offset)
            self.invoke_sparse(fn)
        assert self.rq(self.me + 16) == 0 and self.rq(self.me + 8) == 34
        n, last = self.rq(self.me + 40), self.rd(self.me + 72, 1)[0]
        result = dict(op=op, tick=self.u32(self.tick + 64), length=n, state=last)
        if wire:
            result['input'] = wire
        if n:
            ptr = self.rq(self.me + 32) + (n - 1) * 80
            self.encode(ptr)
            result['tail'] = [self.rd(self.rq(self.result + 8),
                                      self.rq(self.result + 16)).decode(), self.u32(ptr + 72)]
        if self.operations:
            assert self.operations == ['save', 'mkdir', 'open'] + (
                [] if failed else ['gzip', 'pack', 'store', 'close'])
            assert len(self.files) == before + int(not failed)
            assert n == 0
            result.update(second=self.second, path=self.path, open_failed=failed)
            if not failed:
                data = self.files[-1]
                result.update(plain=gzip.decompress(data).decode(), compressed=len(data),
                              crc=zlib.crc32(data))
        else:
            assert not failed and len(self.files) == before
        return result

    def probe(self):
        yield dict(subscriptions=self.subs)
        yield self.record('tick')
        # Distinct marker values from the separate field-layout probe.
        events = [json.loads(line)['event'] for line in
                  (OUT.parent / 'event_layout_truth.jsonl').read_text().splitlines()]
        for i, (tag, _, _) in enumerate(self.subs):
            data = events[tag].replace('"radius":15.125', '"radius":0.125')
            yield self.record('event', 0xffffffe0 + i, data)
        for tag in (38, 67, 71):
            yield self.record('event', 2, events[tag])
        yield self.record('root_a')
        yield self.record('root_b')
        self.second += 5

        def state(tick, name, failed=False):
            wire = encode({'GameStateInfo': {'game_state': name}})
            return self.record('event', tick, wire, failed)

        yield state(3, 'Setup')
        yield state(4, 'WaitingForFunctions')
        yield self.record('event', 4, events[35])
        yield state(5, 'EndingGame')
        yield state(5, 'EndingGame')
        yield self.record('event', 6, events[14])
        yield state(7, 'Setup')
        yield state(8, 'Setup')
        yield state(9, 'EndingGame', True)
        yield state(10, 'EndingGame')
        yield state(11, 'CalculatingResults')
        yield state(12, 'EndingGame')
        self.second += 1
        yield state(13, 'Disconnected')
        yield self.record('root_b')
        yield self.record('event', 14, events[60])
        yield self.record('root_a', failed=True)


def guard_paths():
    class Panic(Exception):
        pass

    # No event memory is provided. Both inactive subscriber paths must
    # return before even looking at the payload.
    r = Recorder()
    weak = r.alloc(8)
    r.wq(weak, (1 << 64) - 1)
    r.invoke(0x3d4fa0, weak, 0)
    r.wq(r.me, 0)
    r.invoke(0x3d4fa0, r.me + 48, 0)
    assert r.rq(r.me + 8) == 34 and r.rq(r.me + 40) == 0

    def panic(uc, _):
        p = uc.reg_read(DI)
        raise Panic(r.rd(r.rq(p), r.rq(p + 8)), *struct.unpack('<II', r.rd(p + 16, 8)))

    for case, slot, path, line, column in (
            ('busy', 0x9ba6d0, b'src/weak_caller.rs', 17, 28),
            ('gone', 0x9ba870, b'src/graphwar_game_recorder.rs', 107, 105),
            ('busy_clock', 0x9ba878, b'src/graphwar_game_recorder.rs', 108, 41)):
        # A panic exits with outstanding borrows. Discard that emulated
        # process instead of trying to resume it.
        r = Recorder()
        addr = {'busy': r.me + 16, 'gone': r.me + 64, 'busy_clock': r.tick - 8}[case]
        r.wq(addr, (1 << 64) - 1)
        r.trace(r.rq(slot), panic)
        try:
            r.invoke(0x3d4fa0, r.me + 48, 0)
        except Panic as hit:
            assert hit.args == (path, line, column), (case, hit.args)
        else:
            raise AssertionError(case)


def replace_recorder():
    """Re-enter the original registration block with a populated client."""
    vm = Recorder()
    old = vm.me
    assert (vm.rq(old), vm.rq(old + 8)) == (1, 34)
    stack = (emu.STACK + emu.STACK_SZ - 0x1000) & -16
    vm.wr(stack + 0x48, vm.rd(vm.client, 72))
    vm.invoke_sparse(0x515611, stack=stack)
    assert vm.constructors == [0x3d5260] * 2
    new = vm.registry[-1][-1]
    assert new != old and len(vm.subscriptions) == 101 + 32
    assert vm.rq(vm.modules + 48) == 23 and vm.rq(vm.modules + 16) == 0
    # Raw Rc weak counts include one implicit weak while the value is alive.
    assert (vm.rq(old), vm.rq(old + 8)) == (0, 32)
    assert (vm.rq(new), vm.rq(new + 8)) == (1, 34)


def main():
    binary = sys.argv[1:] == ['--gzip-bytes']
    write = not binary and fixture_mode(__doc__)
    driver = Recorder()
    rows = list(driver.probe())
    if binary:
        sys.stdout.buffer.write(b''.join(driver.files))
        return
    guard_paths()
    replace_recorder()
    jsonl(OUT, rows, write)
    print(len(driver.subs), 'subscriptions;', len(driver.files), 'gzip writes;',
          sum(map(len, driver.files)), 'compressed bytes;',
          sum(r.get('open_failed', False) for r in rows), 'open failures')


if __name__ == '__main__':
    main()
