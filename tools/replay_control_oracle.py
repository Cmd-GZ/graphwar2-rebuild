#!/usr/bin/env python3
"""Run the original replay screen and installed PlayReplayButton callbacks.

Use the real directory, gzip, event, chrono, hash table and channel code.
Supply the Godot object, text, texture and file boundaries and hash keys.
"""
import gzip
import json
import struct

from unicorn.x86_const import (
    UC_X86_REG_RCX as CX, UC_X86_REG_R8 as R8, UC_X86_REG_R9 as R9,
    UC_X86_REG_RSP as SP, UC_X86_REG_RBX as BX,
)

from game_client_oracle import ClientRuntime
from replay_reader_oracle import Directory, Reader, SNAPSHOT, DI, SI, DX
from linux_oracle import emu, ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/replay_control_truth.jsonl'


class Screen(ClientRuntime):
    def __init__(self):
        super().__init__(12345, None, True)
        self.buf = self.alloc(256 * 1024)
        self.directories = self.alloc(8192)
        self.in_listing = False
        self.buttons = {}
        self.log = []
        self.text = ''
        gd = self.rq(0x9ba6b0)
        self.wr(gd + 0x14f0, b'\1')
        for offset, action in {
                0x11d8: self.clone, 0x11e0: lambda u: 0,
                0x11e8: self.equal}.items():
            address = self.alloc(8)
            self.wq(gd + offset, address)
            self.hook(address, action)
        for slot, action in {
                0x9baf78: self.get_buffer, 0x9ba918: lambda u: int(not self.data_len),
                0x9ba818: lambda u: 0, 0x9ba960: lambda u: self.buf,
                0x9ba968: lambda u: self.buf, 0x9ba920: lambda u: 0,
                0x9baf58: lambda u: int(not self.names),
                0x9baf60: lambda u: self.directories,
                0x9baf68: lambda u: self.directories, 0x9baf70: lambda u: 0,
                0x9ba970: lambda u: len(self.names) if self.in_listing else self.data_len,
                0x9ba8e8: self.display, 0x9bad70: self.free,
                0x9bb260: self.add_child, 0x9ba7e8: self.release,
                0x9bc150: lambda u: int(bool(self.text)), 0x9ba9b0: lambda u: 0,
                0x9ba8b8: lambda u: 0, 0x9baa78: self.nil, 0x9ba720: lambda u: 0}.items():
            self.hook(self.rq(slot), action)
        for f in (0x405d20, 0x4068f0, 0x4066c0, 0x406b00, 0x406df0, 0x4061a0, 0x407630):
            self.hook(f, lambda u: 0)  # live Gd checks
        for site, action in {
                0x3e9e80: self.listing, 0x3eaff0: self.open, 0x4076e0: lambda u: 0,
                0x3ab990: self.find, 0x4b1b60: self.load_scene, 0x40ca50: self.instantiate,
                0x447e20: self.cast, 0x3ad570: self.find, 0x4098f0: self.borrow,
                0x3ac770: self.find, 0x3af0a0: self.find, 0x3ec130: self.label,
                0x41ce80: self.copy_texture, 0x3ec6f0: self.icon,
                0x3a01a0: self.clear_icon, 0x3ecca0: self.label}.items():
            self.hook(site, action)
        self.out = self.alloc(24)
        self.textures = self.rc(192) + 24
        self.wr(self.textures, bytes(192))
        self.trace(0x3d76f0, self.scan)
        self.trace(0x3d7950, self.load_trace)
        self.trace(0x4c77ff, self.fields)
        self.trace(0x3f7770, self.sending)
        self.invoke_sparse(0x4c6b40, self.out, 101, 102)
        self.rc_addr = r = self.rq(self.out)
        self.ctrl = p = r + 24
        assert struct.unpack('<3Q', self.rd(r, 24)) == (1, 2, 0)
        assert self.rd(p, 16) == self.rd(self.out + 8, 16)
        assert self.rq(p) == 1 and self.rq(p + 72) == r
        assert struct.unpack('<7Q', self.rd(p + 16, 56)) == (0, 8, 0, 0, 8, 0, 0)
        assert self.rq(p + 104) == 0
        assert struct.unpack('<4Q', self.rd(p + 128, 32)) == (101, 102, 103, 104)
        self.set_textures()
        self.set_root()
        assert self.log == [['find', 'ReplaysContainer']]
        assert self.rq(0x9ba938) == 0x515dc0
        assert self.rq(0x9ba948) == 0x514f20
        for pc in (0x4c6b40, 0x523410, 0x4c6cc0, 0x4c6f40, 0x4c69a0,
                   0x3d76f0, 0x3d7950, 0x3f7770, 0x3fa4a0, 0x515dc0, 0x514f20):
            assert pc not in self.hook_funcs

    def open(self, uc):
        assert uc.reg_read(DX) == 1
        return Reader.open(self, uc)

    get_buffer = Reader.get_buffer
    clone = Directory.clone
    display = Directory.display
    listing = Directory.listing

    def scan(self, uc, _):
        self.in_listing = True
        self.log.append(['scan', uc.reg_read(DI) == self.ctrl + 16])

    def load_trace(self, uc, _):
        self.in_listing = False
        name = self.string(uc.reg_read(DX))
        self.log.append(['load', uc.reg_read(SI) == self.ctrl + 16, name])
        data = self.storage.get(name)
        self.name = name.encode()
        self.open_ok = data is not None
        self.data_len = len(data or b'')
        self.read_count = 0
        assert self.data_len <= 256 * 1024
        if data:
            self.wr(self.buf, data)

    def string(self, p):
        cap, ptr, length = struct.unpack('<3Q', self.rd(p, 24))
        assert length <= cap < 100000
        return self.rd(ptr, length).decode() if length else ''

    def fields(self, uc, _):
        p = uc.reg_read(SP) + 0x110
        tag, value, function, turn, axis, time = struct.unpack('<II4B', self.rd(p + 72, 12))
        assert tag in (0, 1)
        self.info = dict(file=self.string(p), replay=self.string(p + 24),
                         game=self.string(p + 48), turn_limit=value if tag else None,
                         modes=[axis, function, turn, time])

    def find(self, uc):
        child = self.rd(uc.reg_read(CX), uc.reg_read(R8)).decode()
        self.node = child
        self.log.append(['find', child])
        p = uc.reg_read(DI)
        self.wr(p, struct.pack('<3Q', 1, 103, 104))
        return p

    def free(self, uc):
        self.log.append(['free', self.rq(uc.reg_read(DI))])
        return 0

    def load_scene(self, uc):
        assert self.rd(uc.reg_read(DI), uc.reg_read(SI)) == b'res://replay_entry.tscn'
        uc.reg_write(DX, 106)
        return 105

    def instantiate(self, uc):
        self.row = self.alloc(8)
        uc.reg_write(DX, 108)
        return self.row

    def cast(self, uc):
        p = uc.reg_read(DI)
        assert uc.reg_read(SI) == self.row and uc.reg_read(DX) == 108
        self.wr(p, struct.pack('<3Q', 0, self.row, 108))
        return p

    def add_child(self, uc):
        self.log.append(['add'])
        return 0

    def borrow(self, uc):
        self.button = b = self.alloc(80)
        self.wr(b, bytes(80))
        self.wr(b + 56, struct.pack('<3Q', 0, 8, 0))
        guard = self.alloc(32)
        self.wr(guard, bytes(32))
        p = uc.reg_read(DI)
        self.wr(p, struct.pack('<3Q', guard, b, 0))
        return p

    def release(self, uc):
        assert self.rq(self.button + 72) == 1
        closure, vtable = struct.unpack('<2Q', self.rd(self.rq(self.button + 64), 16))
        assert vtable == 0x95f150 and self.rq(vtable + 8) == 40
        assert self.rq(vtable + 24) == 0x4d9140
        assert self.rq(vtable + 32) == 0x4c69a0
        assert self.rd(closure, 16) == self.rd(self.ctrl, 16)
        self.buttons[self.string(closure + 16)] = closure
        self.wq(uc.reg_read(DI), 3)
        return uc.reg_read(DI)

    def label(self, uc):
        self.log.append([self.node, self.string(uc.reg_read(SI))])
        return 0

    def equal(self, uc):
        assert self.rq(uc.reg_read(SI)) == 0
        self.wr(uc.reg_read(DX), bytes([not self.rq(uc.reg_read(DI))]))
        return 0

    def nil(self, uc):
        self.wr(uc.reg_read(DI), bytes(24))
        return uc.reg_read(DI)

    def clear_icon(self, uc):
        assert self.rd(uc.reg_read(DX), uc.reg_read(CX)) == b'set_button_icon'
        assert uc.reg_read(R9) == 1 and self.rd(uc.reg_read(R8), 24) == bytes(24)
        self.log.append(['clear'])
        return self.nil(uc)

    def sending(self, uc, _):
        assert self.sent is None
        self.sent = self.rd(uc.reg_read(DX), 24)

    def update(self, names):
        self.names = names
        assert len(names) <= 1024
        for i in range(len(names)):
            self.wq(self.directories + i * 8, i + 1)
        self.log = []
        old = sorted(self.rq(p + 24) for p in self.buckets(self.ctrl + 80, 40))
        self.invoke_sparse(0x4c6cc0, self.ctrl)
        assert self.log[-1] == ['scan', True]
        assert all(o[0] == 'free' for o in self.log[:-1])
        assert sorted(o[1] for o in self.log[:-1]) == old
        assert self.rq(self.ctrl + 104) == 0
        assert self.reader_games() == names
        assert self.queue_names() == names[::-1]
        return len(old)

    def reader_games(self):
        p = self.ctrl + 16
        return [self.string(self.rq(p + 8) + i * 24) for i in range(self.rq(p + 16))]

    def queue_names(self):
        cap, data, head, n = struct.unpack('<4Q', self.rd(self.ctrl + 40, 32))
        assert n <= cap
        return [self.string(data + ((head + i) % cap) * 24) for i in range(n)]

    def process(self):
        self.info = None
        self.log = []
        before = self.queue_names()
        old = self.rq(self.ctrl + 104)
        self.invoke_sparse(0x4c6f40, self.ctrl, self.textures)
        assert self.queue_names() == before[1:]
        if not before:
            assert self.log == [['screen']] and self.info is None
            return None
        assert self.log[:2] == [['screen'], ['load', True, before[0]]]
        assert self.info['file'] == before[0] and self.read_count == int(self.open_ok)
        now = self.rq(self.ctrl + 104)
        found = {self.string(p) for p in self.buckets(self.ctrl + 80, 40)}
        assert now == len(found)
        if ['add'] in self.log:
            assert now == old + 1 and before[0] in found
            assert self.log[2:8] == [['add'], ['find', 'PlayReplayButton'],
                                     ['find', 'ReplayName'], ['ReplayName', self.info['replay']],
                                     ['find', 'GameName'], ['GameName', self.info['game']]]
            assert self.log.count(['find', 'TimeModeButton']) == 2
            result = 'added'
        else:
            assert now == old and len(self.log) == 2
            result = 'duplicate' if before[0] in found else 'empty'
        icons = [None] * 4
        for op in self.log:
            if op[0] == 'icon':
                _, name, idx, key = op
                assert name == ['AxisModeButton', 'FunctionModeButton', 'TurnModeButton',
                                'TimeModeButton'][idx]
                assert icons[idx] is None
                icons[idx] = key
        text = next((o[1] for o in self.log if o[0] == 'TimeModeButton'), None)
        if text is not None:
            assert self.log[-2:] == [['clear'], ['TimeModeButton', text]]
        return dict(**self.info, preset=self.text, result=result, icons=icons, text=text)


    def set_textures(self):
        # Populate all four texture tables with labelled opaque Gd handles.
        key = self.alloc(1)
        for i, (fn, count) in enumerate(((0x47dc00, 4), (0x47e020, 2),
                                         (0x47e020, 2), (0x47dd60, 6))):
            table = self.textures + 48 * i
            group = bytearray([255] * 16)
            ctrl = self.alloc(24 * 16 + 32) + 24 * 16
            self.wr(table, struct.pack('<6Q', ctrl, 15, 14 - count, count, 123, 456))
            for mode in range(count):
                self.wr(key, bytes([mode]))
                h = self.invoke_sparse(fn, table + 32, key)
                idx = h & 15
                while group[idx] != 255:
                    idx = (idx + 1) & 15
                group[idx] = h >> 57
                self.wr(ctrl - (idx + 1) * 24, struct.pack('<3Q', mode, i + 1, mode + 1))
            self.wr(ctrl, group * 2)

    def copy_texture(self, uc):
        p = uc.reg_read(DI)
        uc.reg_write(DX, self.rq(p + 8))
        return self.rq(p)

    def icon(self, uc):
        p = uc.reg_read(SI)
        self.log.append(['icon', self.node, self.rq(p) - 1, self.rq(p + 8) - 1])

    def set_root(self):
        self.root = self.alloc(0x1800)
        self.wr(self.root, bytes(0x1800))
        self.wr(self.root + 0xa0, self.rd(self.out + 8, 16))
        self.backend = b = self.rc(768) + 24
        self.wr(self.root + 0x1704, b'\4')
        self.wq(self.root + 0x1668, b - 24)
        self.wq(self.root + 0x16a0, self.textures - 24)
        self.wq(self.root + 0x16e8, self.rc_addr)
        self.wr(b, bytes(768))
        self.invoke_sparse(0x515b30, b, self.profile)
        assert self.rq(b) == 2 and self.rq(b + 0x60) == 4
        assert self.rq(b + 0x1d0) == self.profile
        self.trace(0x514f20, self.into_backend)
        self.trace(0x515dc0, lambda *_: self.log.append(['backend']))
        self.trace(0x4c6f40, lambda *_: self.log.append(['screen']))
        self.hook(0x3a6b18, lambda _: 0)

    def into_backend(self, uc, _):
        assert uc.reg_read(DI) == self.backend
        vec = self.rd(uc.reg_read(SI), 24)
        assert vec == self.transfers.pop(0)
        self.log.append(['start', self.rq(uc.reg_read(SI) + 16)])

    def pump(self):
        # Actual root receiver after ordinary buttons until the next controller.
        # No PlayScreen, server, LAN or Broker is attached.
        self.info = None
        stack = (emu.STACK + emu.STACK_SZ - 0x1000) & -16
        self.wq(stack + 0xa8, self.root)
        self.uc.reg_write(BX, self.root)
        self.invoke_sparse(0x3a6a23, stack=stack)

def event(name, key, value, tick=1):
    return dict(event={name + 'Info': {key: value}}, tick=tick)


def named(text):
    return event("GameName", "game_name", text)


def packed(events):
    return gzip.compress(b''.join((json.dumps(r, ensure_ascii=False) + '\n').encode()
                                  for r in events), mtime=0)


def special():
    # Real channel delivery includes empty messages if a row's file vanishes.
    screen = Screen()
    name = '1782640000'
    rows = [named('first'), event('TurnLimit', 'turn_limit', 1),
            event('AxisMode', 'axis_mode', 'OnlyMain'),
            event('FunctionMode', 'function_mode', 'DiffEqFunction'),
            event('TurnMode', 'turn_mode', 'SimultaneousTurns'),
            event('TimeMode', 'time_mode', 'Timer3m'), named('last 甲'),
            event('TurnLimit', 'turn_limit', None)]
    names = ['', 'abc', '-1', '00001', '+0000', ' 123', '123 ', '+', '-', '中',
             '-62167219200', '253402300800', '9223372036854775807', '-9223372036854775808',
             '9223372036854775808', '-9223372036854775809', '0', '123', 'empty', 'absent',
             'truncated', 'no_name', 'spaces', 'limit', 'zero', name, '123', name]
    inputs = {s: [named('row/' + s)] for s in names}
    inputs.update({name: rows, 'empty': [], 'absent': None, 'no_name': [named('ok'), named('')],
                   'spaces': [named(' ')], 'truncated': 'corrupt',
                   'limit': [named('L'), event('TurnLimit', 'turn_limit', 4294967295)],
                   'zero': [named('Z'), event('TurnLimit', 'turn_limit', 0)]})
    screen.storage = {s: packed(v) if type(v) is list else b'bad'
                      for s, v in inputs.items() if v is not None}
    assert screen.process() is None
    screen.update(['discarded', 'unfinished'])
    assert screen.update(names) == 0
    steps = []
    for i in range(len(names)):
        screen.text = 'PRESET' if i % 2 else ''
        steps.append(screen.process())
    assert screen.process() is None
    replacements = [[named('replaced'), event('TurnLimit', 'turn_limit', 8)],
                    [named('new')], None]
    screen.transfers = []
    for selection in replacements:
        if selection is not None:
            screen.storage[name] = packed(selection)
        else:
            del screen.storage[name]
        screen.names = ['other']
        screen.sent = None
        screen.log = []
        screen.invoke_sparse(0x4c69a0, screen.buttons[name], 0, 0)
        assert screen.log == [['scan', False], ['load', False, name]]
        assert screen.reader_games() == names
        assert len(screen.sent) == 24
        screen.transfers.append(screen.sent)
    freed = screen.update(['123'])
    screen.log = []
    screen.pump()
    assert not screen.transfers and screen.rq(screen.backend + 32) == 0
    assert screen.log[3:6] == [['backend'], ['screen'], ['load', True, '123']]
    order = screen.log[:6]
    assert screen.update([]) == 1
    assert screen.process() is None
    return dict(source='controlled', names=names, inputs=inputs, steps=steps,
                clicked=name, replacements=replacements, order=order, freed=freed)


def corpus():
    # Use fresh monotonic emulation heaps for groups of files. All directory
    # entries, all frames, and the final freeing pass run through original code.
    files = sorted(p for p in SNAPSHOT.iterdir() if p.name.isdecimal())
    assert len(files) == 401
    for start in range(0, len(files), 40):
        screen = Screen()
        screen.storage = {p.name: p.read_bytes() for p in files[start:start + 40]}
        names = list(screen.storage)
        assert screen.update(names) == 0
        steps = [screen.process() for _ in names]
        assert screen.process() is None
        freed = screen.update([])
        assert freed == len(screen.buttons)
        yield dict(source='snapshot', names=names, steps=steps, freed=freed)


def main():
    from collections import Counter
    write = fixture_mode(__doc__)
    row = special()
    rows = [row, *corpus()]
    for source in ('controlled', 'snapshot'):
        states = [f for r in rows if r['source'] == source for f in r['steps']]
        print(source, len(states), dict(Counter(x['result'] for x in states)),
              sum(x['text'] is not None for x in states), 'limit labels')
    print('root', row['order'])
    jsonl(OUT, rows, write)


if __name__ == '__main__':
    main()
