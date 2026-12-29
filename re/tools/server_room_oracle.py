#!/usr/bin/env python3
"""Room status and control methods in the supplied 2.0.60 images.

WindowsMachine runs the PE constructor, channel allocation, send, receive,
clone and serialization paths with no spawned thread or socket. The Linux
worker runs the writer in the existing scripted listener/clock environment.
"""
import json
import struct

from unicorn import UC_HOOK_CODE, x86_const as x86

from linux_oracle import ROOT, fixture_mode, jsonl
from server_lifetime_oracle import Worker
from windows_machine import WindowsMachine
from windows_pe_check import IMAGE_BASE as B

OUT = ROOT / 'fixtures/server_room_truth.jsonl'
SERVER = ('graphwar_game_server', 'GraphwarGameServer')
CONNECTIONS = ('graphwar_server_connection_handler', 'GraphwarServerConnectionHandler')
LAN = ('graphwar_lan_broadcaster_v6', 'GraphwarLanBroadcasterV6')
EMPTY = 1 << 63


class Rooms(WindowsMachine):
    def __init__(self):
        super().__init__()
        self.allocs = self.memory_imports()
        self.entries = {name: self.method(SERVER, name, rva) for name, rva in (
            ('new', 0x16fe90), ('start', 0x170310), ('set_name', 0x170ae0),
            ('reset_modes', 0x16f690), ('setup_level', 0x16f730),
            ('get_game_info', 0x16f7f0), ('is_game_info_updated', 0x16fd90))}
        self.obj = self.alloc(128)
        self.invoke(self.entries['new'], self.obj, 1, 8341, 0)
        self.info, self.flag = self.rq(self.obj + 72), self.rq(self.obj + 80)
        assert [self.allocs[p] for p in (self.info, self.flag)] == [(96, 8), (24, 8)]
        self.sent, self.locks = [], []
        self.observe(0x104920, self.on_send)
        for pc in (0x16f810, 0x16f846, 0x16f862, 0x16f894, 0x16f8f6, 0x16f918, 0x16f922):
            self.observe(pc, self.on_lock)

    def observe(self, pc, fn):
        self.uc.hook_add(UC_HOOK_CODE, fn, begin=B + pc, end=B + pc)

    def string(self, ptr):
        cap, data, size = struct.unpack('<3Q', self.rd(ptr, 24))
        assert size <= cap <= 4096
        return self.rd(data, size).decode() if size else ''

    def on_send(self, uc, *_):
        msg = uc.reg_read(x86.UC_X86_REG_R8)
        assert uc.reg_read(x86.UC_X86_REG_RDX) == self.obj
        self.sent.append(self.string(msg))
        if self.sent[-1].startswith('name_'):
            assert self.string(self.obj + 48) == self.sent[-1][5:]
            assert self.rq(msg + 8) != self.rq(self.obj + 56)

    def on_lock(self, *_):
        self.locks.append((self.rd(self.flag + 16, 1)[0], self.rd(self.info + 16, 1)[0],
                           self.rd(self.flag + 18, 1)[0]))

    def updated(self):
        value, _ = self.invoke(self.entries['is_game_info_updated'], self.obj)
        assert value & 255 == self.rd(self.flag + 18, 1)[0]
        return bool(value & 255)

    def serialize(self, info):
        buf = self.alloc(32)
        self.wr(buf, struct.pack('<4Q', 4096, self.alloc(4096), 0, buf))
        assert self.invoke(B + 0x1aaea0, info, buf + 24)[0] == 0
        return self.string(buf)

    def install(self, value):
        # GameInfo takes all 72 bytes of the event. Use the actual PE decoder.
        data = json.dumps({'GameInfo': {'game_info': value}}, ensure_ascii=False).encode()
        src = self.alloc(len(data))
        self.wr(src, data)
        self.invoke(B + 0x1a78c0, self.info + 24, src, len(data))
        assert json.loads(self.serialize(self.info + 24)) == value

    def snapshots(self):
        seed = json.loads(self.serialize(self.info + 24))
        assert not self.updated()
        for i, value in enumerate((
            seed,
            {**seed, 'room_name': '房间 "一"', 'current_player_count': 123, 'address': '[::1]:8341',
             'game_state': 'Setup', 'axis_mode': 'OnlyMain', 'locked': True,
             'turn_mode': 'SimultaneousTurns', 'function_mode': 'DiffEqFunction', 'time_mode': 'TimerInf'},
            {**seed, 'room_name': 'A\0B', 'current_player_count': 4294967295,
             'address': '127.0.0.1:12345', 'game_state': 'EndingGame', 'time_mode': 'Timer5m'},
        )):
            if i:
                self.install(value)
            for dirty in (False, True):
                for keep in (False, True):
                    self.wr(self.flag + 18, bytes([dirty]))
                    before = self.updated()
                    assert self.updated() == before == dirty
                    out = self.alloc(72)
                    self.locks.clear()
                    self.invoke(self.entries['get_game_info'], out, self.obj, keep)
                    after = self.updated()
                    assert after == (dirty and keep)
                    assert self.locks == [(0, 0, dirty), (1, 0, dirty), (1, 0, after), (1, 1, after),
                                          (1, 1, after), (0, 1, after), (0, 0, after)]
                    assert self.rd(out + 24, 42) == self.rd(self.info + 48, 42)
                    if value['room_name']:
                        assert self.rq(out + 8) != self.rq(self.info + 32)
                    encoded = self.serialize(out)
                    assert json.loads(encoded) == value
                    yield dict(case='snapshot', before=before, keep=keep, after=after, json=encoded)

    def channels(self):
        # Stop at the first Arc clone, after all three endpoints have been
        # installed. The sender and its matching receiver share the two words.
        self.wq(self.SP, self.END)
        self.uc.reg_write(x86.UC_X86_REG_RSP, self.SP)
        self.uc.reg_write(x86.UC_X86_REG_RCX, self.obj)
        self.uc.emu_start(self.entries['start'], B + 0x17063a, count=100000)
        assert self.uc.reg_read(x86.UC_X86_REG_RIP) == B + 0x17063a
        assert [self.rq(self.obj + off) for off in (0, 16, 32)] == [1, 1, 1]
        self.rx = self.alloc(16)
        self.wr(self.rx, self.rd(self.obj, 16))

    def receive(self):
        msg = self.alloc(24)
        self.invoke(B + 0x10c0f0, msg, self.rx)  # game_server_thread 0x171eeb
        return None if self.rq(msg) == EMPTY else self.string(msg)

    def commands(self):
        names = ['第一局', '', 'name_α', 'a\0b', '🧮', '同名', '同名']
        info, dirty = self.serialize(self.info + 24), self.updated()
        assert self.string(self.obj + 48) == ''
        for stage in ('before', 'live', 'disconnected'):
            if stage == 'live':
                self.channels()
                assert self.receive() is None
            elif stage == 'disconnected':
                self.invoke(B + 0x115340, self.rx)
            last = self.string(self.obj + 48)
            pending = []
            self.sent.clear()
            steps = [('set_name', s) for s in names] + [('reset_modes', ''), ('setup_level', 'level_1')]
            if stage == 'live':
                steps *= 8  # More than two blocks in the unbounded channel.
            for op, value in steps:
                data = value.encode()
                src = self.alloc(len(data) + 1, 1)
                if data:
                    self.wr(src, data)
                self.invoke(self.entries[op], self.obj, src, len(data))
                self.wr(src, bytes(len(data) + 1))
                if op == 'set_name':
                    last = value
                assert self.string(self.obj + 48) == last
                expected = {'set_name': 'name_' + value, 'reset_modes': 'reset_modes',
                            'setup_level': value}[op]
                if stage != 'before':
                    pending.append(expected)
            assert self.sent == pending
            if stage == 'live':
                assert [self.receive() for _ in steps] == pending
                assert self.receive() is None
            assert self.serialize(self.info + 24) == info and self.updated() == dirty
            yield dict(case='commands', stage=stage, inputs=steps[:9], repeats=len(steps) // 9,
                       sent=pending[:9], stored=last)

    def helpers(self):
        get = self.method(CONNECTIONS, 'get_client_id', 0x19f6b0)
        handler = self.alloc(192)
        ctrl = self.alloc(48 * 64 + 80) + 48 * 64
        groups = [[], [(0, 0)], [(63, 0xffffffff)], [(9, 600), (11, 1)],
                  [(17, 12), (15, 0xfffffffe)], [(38, 2), (34, 3), (59, 1)]]
        for slots in groups:
            data = bytearray([255] * 64)
            for i, cid in slots:
                data[i] = 0x12
                self.wr(ctrl - 48 * (i + 1), struct.pack('<I', cid))
            self.wr(ctrl, bytes(data + data[:16]))
            self.wr(handler + 16, struct.pack('<4Q', ctrl, 63, 56 - len(slots), len(slots)))
            tag, value = self.invoke(get, handler)
            assert tag == bool(slots) and (not slots or value == min(slots)[1])
        # The call to closesocket is only observed on a synthetic handle.
        stop = self.method(LAN, 'stop', 0x190e20)
        assert 'closesocket' in self.text[B + 0x1373e18]
        closed = []
        self.hook(B + 0x1373e18, lambda handle, *_: closed.append(handle) or 0xffffffff)
        obj = self.alloc(208)
        sentinel = bytes(range(208))
        self.wr(obj, sentinel)
        for handle in (0, 37, 0x100000003):
            self.wq(obj + 168, handle)
            for _ in range(2):
                self.invoke(stop, obj)
                assert self.rd(obj, 208) == sentinel[:168] + b'\xff' * 8 + sentinel[176:]
        assert closed == [0, 37, 0x100000003]
        print('PE get_client_id:', len(groups), 'bucket layouts. LAN stop:', len(closed), 'handles')


def room_lock_failures():
    """Stop at Result::unwrap_failed, before any destructor or panic unwinding."""
    class Stopped(Exception):
        pass

    # Method, keep_updated, poisoned field, return RVA, Location RVA, source line and column.
    cases = [('is_game_info_updated', None, 'flag', 0x16fe3f, 0x14e00b0, 184, 40)]
    for keep in (False, True):
        cases.extend([('get_game_info', keep, 'flag', 0x16f9a7, 0x14dffe0, 189, 67),
                      ('get_game_info', keep, 'info', 0x16fa08, 0x14dfff8, 193, 31)])
    text = b'called `Result::unwrap()` on an `Err` value'
    source = b'src/graphwar_game_server.rs'
    for dirty in (False, True):
        for name, keep, field, ret, site, line, column in cases:
            vm = Rooms()
            vm.wr(vm.flag + 18, bytes([dirty]))
            lock = getattr(vm, field) + 16
            vm.wr(lock + 1, bytes([1]))
            receipt = []

            def stop(uc, *_):
                reg = uc.reg_read
                sp = reg(x86.UC_X86_REG_RSP)
                msg, size, error, vtable = (reg(r) for r in vm.ARGS)
                loc = vm.rq(sp + 40)
                assert vm.rq(sp) == B + ret and vm.rq(error) == lock
                assert msg == B + 0x14e23c8 and size == len(text) and vm.rd(msg, size) == text
                assert vtable == B + (0x14e2478 if field == 'flag' else 0x14e2498)
                assert loc == B + site and vm.rq(loc + 8) == len(source)
                assert vm.rd(vm.rq(loc), len(source)) == source
                assert struct.unpack('<II', vm.rd(loc + 16, 8)) == (line, column)
                receipt.append(vm.rd(lock, 2))
                raise Stopped

            assert any(n.endswith('4core6result13unwrap_failed') for n in vm.text[B + 0x135f6d0])
            vm.observe(0x135f6d0, stop)
            args = (vm.obj,) if keep is None else (vm.alloc(72), vm.obj, keep)
            try:
                vm.invoke(vm.entries[name], *args)
            except Stopped:
                pass
            assert receipt == [bytes([1, 1])]
            second = field == 'info'
            flag = dirty and (not second or keep)
            expected = [] if keep is None else [(0, 0, dirty)]
            if second:
                expected.extend([(1, 0, dirty), (1, 0, flag)])
            assert vm.locks == expected, (name, keep, field, vm.locks)
            assert vm.rd(vm.flag + 16, 3) == bytes([1, not second, flag])
            assert vm.rd(vm.info + 16, 2) == bytes([second, second])
    print('Windows room snapshot: 10 stops at three Result::unwrap_failed sites')


def linux_updates():
    vm = Worker()
    states = []

    def capture(*_):
        slot = vm.life.slot
        flag, info = vm.rq(slot + 80), vm.rq(slot + 72)
        states.append((vm.u32(flag + 16), vm.u32(info + 16), vm.rd(flag + 21, 1)[0]))

    for pc in (0x44eb52, 0x44eb8e, 0x44eba6, 0x44ebc1, 0x44ece9, 0x44ed0d, 0x44ed19):
        vm.trace(pc, capture)
    vm.run(None, False)
    assert len(states) == 14
    for i in (0, 1):
        assert states[7*i:7*(i+1)] == [
            (0, 0, i), (1, 0, i), (1, 0, 1), (1, 1, 1), (1, 1, 1), (1, 0, 1), (0, 0, 1)]
    print('Linux writer lock traces:', len(states) // 7)


def main():
    if not __debug__:
        raise RuntimeError('Enable Python assertions')
    write = fixture_mode(__doc__)
    vm = Rooms()
    rows = list(vm.snapshots()) + list(vm.commands())
    vm.helpers()
    room_lock_failures()
    linux_updates()
    jsonl(OUT, rows, write)


if __name__ == '__main__':
    main()
