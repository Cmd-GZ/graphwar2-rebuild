#!/usr/bin/env python3
"""Run the original Linux GraphwarLanVBox::process, including both table arms.

Stub scene objects, engine calls and connection startup.
Keep the table operations, entry allocation, subscriber construction,
text formatting, icon lookup, row reuse, event closures and stale removal.
"""
import struct
from unicorn.x86_const import UC_X86_REG_R8 as R8, UC_X86_REG_RDI as DI
from unicorn.x86_const import UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX, UC_X86_REG_RCX as CX

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from room_lookup_oracle import Lookup, socket
from room_init_oracle import construct

KEY = '192.0.2.2:42969'
KEY6 = '[2001:db8::3]:42969'
LAN = '192.0.2.2:43444'
GLOBAL = '[2001:db8::4]:43445'


def pack(addr):
    ip, port = addr.rsplit(':', 1)
    return socket(ip.strip('[]'), int(port))


def label(data):
    import ipaddress
    family = int.from_bytes(data[:2], 'little')
    if family == 0:
        return f'{ipaddress.ip_address(data[2:6])}:{int.from_bytes(data[6:8], "little")}'
    assert family == 1
    return f'[{ipaddress.ip_address(data[4:20])}]:{int.from_bytes(data[28:30], "little")}'


class Rooms(LinuxOracle):
    def __init__(self):
        super().__init__()
        self.box, _ = construct(self)
        self.channel = self.rq(self.box + 8)
        self.root = self.alloc(0x1700)
        self.guard = self.alloc(64)
        self.loader = self.rc(0x300)
        self.lookup = Lookup(self)
        self.backend = self.lookup.container
        self.wr(self.backend, struct.pack('<3Q', 1, 1, 0))
        self.wq(self.root+0x1668, self.backend)
        self.wq(self.root+0x16a0, self.loader)
        self.lookup.lookups = []
        self.buttons = {}
        self.counter = 100
        # Lookup normally stubs send. Keep real mpsc send, try_recv and sender drop.
        del self.hook_funcs[0x3f4970]
        self.trace(0x3f4970, self.send)
        self.hook(0x5159a0, self.connect)
        for addr in (0x89b170, 0x405de0, 0x405d20, 0x406b00, 0x406df0, 0x4066c0,
                     0x4061a0, 0x4071d0, 0x407630, 0x47fb90, 0x88d750):
            self.hook(addr, lambda _: 0)
        self.hook(0x44afa0, lambda _: self.pair(11, 12))
        self.hook(0x8ad040, lambda _: self.visible)
        self.hook(0x4ddea0, lambda u: self.wr(u.reg_read(DI), struct.pack('<7Q', 0, 0, 0, 11, 12, 13, 0)))
        for addr in (0x449ac0, 0x447e20):
            self.hook(addr, self.cast)
        for addr in (0x3ab590, 0x3ad570, 0x3af0a0, 0x3ac770):
            self.hook(addr, self.find)
        self.hook(0x4095a0, lambda _: self.pair(self.guard, self.root))
        self.hook(0x4096b0, lambda u: self.bind(u, self.root))
        for addr in (0x8ca920, 0x8cac40):
            self.hook(addr, lambda u: self.wq(u.reg_read(DI), 3))
        self.hook(0x4de050, self.load)
        self.hook(0x40ca50, self.instantiate)
        self.hook(0x8aeff0, lambda u: self.steps.append(['add', self.rq(u.reg_read(SI)+8)]))
        self.hook(0x4098f0, self.button)
        self.hook(0x89a820, lambda u: self.steps.append(['disabled', u.reg_read(SI) & 255]))
        self.hook(0x3ec130, self.text)
        self.hook(0x8aea80, lambda u: self.steps.append(['free', self.rq(u.reg_read(DI))]))
        self.hook(0x41ce80, lambda u: self.pair(self.rq(u.reg_read(DI)), 1))
        self.hook(0x3ec6f0, lambda u: self.steps.append(['icon', self.rq(u.reg_read(SI))]))
        self.icons()

    def icons(self):
        for i, (count, hasher) in enumerate(((4, 0x47dc00), (2, 0x47e020),
                                            (2, 0x47e020), (6, 0x47dd60))):
            table = self.loader + 24 + i*48
            ctrl = self.alloc(24*32+48)+24*32
            self.wr(table, struct.pack('<6Q', ctrl, 31, 28-count, count, 171, 73))
            tags = bytearray(b'\xff'*32)
            for key in range(count):
                p = self.alloc(8)
                self.wq(p, key)
                h = self.invoke(hasher, table+32, p)
                idx = h & 31
                while tags[idx] != 255:
                    idx = (idx+1) & 31
                tags[idx] = h >> 57
                self.wr(ctrl-(idx+1)*24, struct.pack('<3Q', key, (i+1)*10+key, 1))
            self.wr(ctrl, bytes(tags + tags[:16]))

    def pair(self, a, b):
        self.uc.reg_write(DX, b)
        return a

    def send(self, uc, pc):
        assert self.rq(uc.reg_read(SI)+8) == self.channel
        assert self.rq(self.backend+16) == 0
        self.sent.append(self.rd(uc.reg_read(DX), 32))

    def connect(self, uc):
        assert uc.reg_read(DI) == self.backend+24
        assert self.rq(self.backend+16) == 2**64-1
        addr = self.rd(uc.reg_read(SI), 32)
        assert self.sent.pop(0) == addr
        self.steps.append(['connect', label(addr)])

    def cast(self, uc):
        self.wr(uc.reg_read(DI), struct.pack('<3Q', 0, uc.reg_read(SI), uc.reg_read(DX)))

    def find(self, uc):
        name = self.rd(uc.reg_read(CX), uc.reg_read(R8)).decode()
        key = uc.reg_read(SI)
        if name == 'GraphwarRootNode':
            key = 21
        else:
            self.steps.append(['find', key, name])
        self.wr(uc.reg_read(DI), struct.pack('<4Q', 1, key, key+1, key+2))

    def bind(self, uc, obj):
        self.wr(uc.reg_read(DI), struct.pack('<3Q', self.guard, obj, self.rq(self.guard+24)))

    def load(self, uc):
        assert self.rd(uc.reg_read(DI), uc.reg_read(SI)) == b'res://game_room_entry.tscn'
        return self.pair(31, 32)

    def instantiate(self, uc):
        self.counter += 10
        self.steps.append(['instantiate', self.counter])
        return self.pair(self.counter, self.counter+1)

    def button(self, uc):
        key = self.rq(uc.reg_read(SI))
        assert key not in self.buttons
        ptr = self.buttons[key] = self.alloc(128)
        self.wr(ptr+56, struct.pack('<3Q', 0, 8, 0))
        self.bind(uc, ptr)

    def text(self, uc):
        p = uc.reg_read(SI)
        self.steps.append(['text', self.rd(self.rq(p+8), self.rq(p+16)).decode()])

    def source(self, name, row):
        present = row is not None
        lan = name == 'lan'
        slot = self.lookup.lan if lan else self.lookup.broker
        self.wq(slot, (0 if lan else self.guard) if present else (2**63+1 if lan else 0))
        if not present:
            return
        p = self.lookup.table(slot+(120 if lan else 8), pack(row['key']) if row else pack(KEY),
                              120 if lan else 104, bool(row), pack(row['address']) if row else pack(LAN))
        if row:
            raw = row['title'].encode()
            buf = self.alloc(len(raw))
            self.wr(buf, raw)
            self.wr(p, struct.pack('<3Q', len(raw), buf, len(raw)))
            axis, func, turn, time = row['modes']
            self.wr(p+56, struct.pack('<I6B', row['count'], func, turn, row['locked'], axis, time, 1))

    def click(self, button):
        vec = self.rq(self.buttons[button]+64)
        self.invoke_sparse(self.rq(self.rq(vec+8)+32), self.rq(vec), 1, 0)

    def step(self, name, local, broker, glob=False, visible=True, clicks=()):
        self.source('lan', local)
        self.source('global', broker)
        self.lookup.lookups = []
        self.sent = []
        for button in clicks:
            self.click(button)
        clicked = self.lookup.lookups
        self.visible = visible
        self.steps = []
        self.lookup.lookups = []
        self.wr(self.box+104, bytes([glob]))
        self.invoke_sparse(0x4f90b0, self.box)
        assert self.rq(self.backend+16) == self.rq(self.loader+16) == 0
        assert not self.sent
        rows = {}
        for p in self.buckets(self.box+56, 48):
            key = label(self.rd(p, 32))
            handle = self.rq(p+32)
            button = self.buttons[handle]
            assert self.rq(button+72) == 1
            vec = self.rq(button+64)
            env, vt = self.rq(vec), self.rq(vec+8)
            assert self.rq(env+8) == self.channel and self.rq(env+48) == self.backend
            assert self.rd(env+16, 32) == self.rd(p, 32)
            assert vt in (0x9601e8, 0x960210) and self.rq(vt+32) == 0x4f01c0
            rows[key] = [handle, hex(vt)]
        assert len(rows) == self.rq(self.box+80)
        assert self.rq(self.channel+0x180) == self.rq(self.backend) == 1+len(self.buttons)
        return dict(case=name, lan=local, broker=broker, show_global=glob, visible=visible,
                    clicks=clicks, clicked=clicked, steps=self.steps,
                    retain=self.lookup.lookups, rows=rows)


def room(key=KEY, title='Local', address=LAN, count=2, locked=False, modes=(3, 1, 0, 2)):
    return dict(key=key, title=title, address=address, count=count, locked=locked, modes=modes)


def rows():
    g = Rooms()
    local = room()
    world = room(KEY6, '全球 🌎', GLOBAL, 9, False, (0, 0, 1, 4))
    changed = room(KEY, '变化', '192.0.2.2:40001', 2**32-1, True, (1, 0, 1, 5))
    yield g.step('hidden-first', local, world, visible=False)
    yield g.step('lan-create', local, world)
    yield g.step('lan-reuse', changed, world)
    yield g.step('handler-absent', None, world)
    yield g.step('click-after-address-change', changed, world, visible=False, clicks=[110])
    yield g.step('click-after-removal', {}, world, clicks=[110])
    yield g.step('broker-create', local, world, True)
    both = room(KEY6, 'LAN override', LAN)
    yield g.step('lan-first', both, world, True, clicks=[120])
    yield g.step('miss-then-broker', local, world, True, clicks=[120, 120])
    yield g.step('handler-absent-global', local, None, True, clicks=[120])
    yield g.step('broker-empty', local, {}, True)
    for n in range(6):
        yield g.step(f'icons-{n}', room(modes=(n%4, n%2, n%2, n), count=n), world)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(ROOT / 'fixtures/room_list_truth.jsonl', list(rows()), write)
