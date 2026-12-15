#!/usr/bin/env python3
"""Separate Linux room callbacks from adjacent gdext method metadata.

The address 0x9600b0 can mean the end of a slice OR a panic Location.
Run both roles and check reads, rather than inferring one from xrefs.
"""
import struct

from unicorn import UC_HOOK_MEM_READ
from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI
from unicorn.x86_const import UC_X86_REG_RDX as DX, UC_X86_REG_RCX as CX

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from room_lookup_oracle import Lookup

END = 0x9600b0


def string(g, p):
    return g.rd(g.rq(p), g.rq(p + 8)).decode()


class Registration(LinuxOracle):
    # Stop the ptrcall and varcall wrappers at their first typed dispatch.
    DISPATCH = (0x42af80, 0x4223f0, 0x431cf0, 0x42bc20, 0x4267e0,
                0x427070, 0x423490, 0x42c030, 0x4340c0, 0x42cbe0)

    def __init__(self):
        super().__init__()
        self.reads = []
        self.uc.hook_add(UC_HOOK_MEM_READ, self.read, begin=END-16, end=END+23)
        self.hook(self.rq(0x9bab28), self.intern)
        self.hook(self.rq(0x9bae08), self.property)
        for addr in (0x501b30, 0x502230):
            self.hook(addr, lambda _: 0)
        self.hook(self.rq(0x9bab30), self.register)
        self.trace(0x4dec00, self.construct)
        self.trace(0x3d05a0, self.collect)
        for addr in self.DISPATCH:
            self.hook(addr, self.dispatch)
        self.methods = []

    def read(self, uc, access, addr, size, value, data):
        self.reads.append((addr, size))

    def intern(self, uc):
        self.name = self.rd(uc.reg_read(DI), uc.reg_read(SI)).decode()
        self.builder = None
        self.args = []
        self.reads.clear()
        return 0x123456

    def construct(self, uc, pc):
        self.builder = hex(pc)

    def collect(self, uc, pc):
        p = uc.reg_read(SI)
        assert (self.rq(p), self.rq(p+8)) == (END-16, END)

    def property(self, uc):
        n = uc.reg_read(CX)
        if n:
            self.args.append(self.rd(uc.reg_read(DX), n).decode())
        self.wr(uc.reg_read(DI), bytes(48))

    def register(self, uc):
        p = uc.reg_read(DI)
        assert self.rq(p + 0x70) == 0x123456
        assert self.rq(p + 0x50) == len(self.args)
        entries = [self.rq(p+0x78), self.rq(p+0x80)]
        assert self.reads == ([(END-16, 8), (END-8, 8)] if self.args else [])
        row = dict(registrar=hex(self.registrar), builder=self.builder, name=self.name,
                   arguments=self.args, entries=list(map(hex, entries)),
                   reads=[[hex(a), n] for a, n in self.reads])
        self.methods.append((row, entries))

    def dispatch(self, uc):
        p = uc.reg_read(DI)
        self.reached.append((string(self, p+8), string(self, p+24)))

    def run(self):
        assert string(self, END-16) == 'text'
        assert string(self, END) == 'src/graphwar_lan_vbox.rs'
        assert self.rq(END+16) == (40 << 32) + 59
        for self.registrar in (0x5005b0, 0x500810):
            self.invoke_sparse(self.registrar)
        assert len(self.methods) == 5
        for row, entries in self.methods:
            self.reached = []
            for addr in entries:
                self.invoke_sparse(addr, 0, 0, 0, 0, 0, 0)
            owner = 'PlayerShowcase' if row['registrar'] == '0x5005b0' else 'GraphwarFunctionInput'
            assert self.reached == [(owner, row['name'])] * 2
            yield dict(row, owner=owner)


class Conflict(Exception):
    pass


def room_entries():
    g = LinuxOracle()
    lookup = Lookup(g)
    vtables = [0x9601e8, 0x960210]
    for vt in vtables:
        assert struct.unpack('<5Q', g.rd(vt, 40)) == (0x501360, 56, 8, 0x500070, 0x4f01c0)
    for pc, vt in [(0x4f9b27, vtables[1]), (0x4fafb3, vtables[0])]:
        # lea rdx,[rip+disp32] in the two process arms.
        assert g.rd(pc, 3) == b'\x48\x8d\x15'
        assert pc+7+struct.unpack('<i', g.rd(pc+3, 4))[0] == vt

    def drop(uc):
        assert uc.reg_read(DI) == lookup.env
        drops.append('sender')

    def conflict(uc):
        p = uc.reg_read(DI)
        assert p == END
        raise Conflict(string(g, p), *struct.unpack('<II', g.rd(p+16, 8)))

    g.hook(0x403400, drop)
    g.hook(g.rq(0x9ba878), conflict)
    for off, consumed in ((32, False), (24, True)):
        entry = g.rq(vtables[0]+off)
        g.wq(lookup.container+16, (1 << 64) - 1)
        try:
            g.invoke(entry, lookup.env)
        except Conflict as c:
            assert c.args == ('src/graphwar_lan_vbox.rs', 59, 40)
            location = c.args
        else:
            raise AssertionError('missing borrow failure')
        g.wq(lookup.container+16, 0)
        rows = []
        for row in lookup.rows():
            drops = []
            g.wq(lookup.container, 2)
            lookup.lookups = []
            lookup.sent = []
            g.invoke(entry, lookup.env)
            assert (lookup.lookups, lookup.sent) == (row['lookups'], row['sent'])
            assert drops == ['sender'] * consumed
            assert g.rq(lookup.container) == 2 - consumed and g.rq(lookup.container+16) == 0
            rows.append(row['case'])
        yield dict(vtables=list(map(hex, vtables)), slot=off, entry=hex(entry),
                   location=location, consumes=consumed, compared=rows)


def addresses():
    # A tag-2 memory probe does not imply an optional wire field.
    import json
    from broker_events_oracle import info
    from event_layout_oracle import LinuxLayout, AndroidLayout

    g, a = LinuxLayout(), AndroidLayout()
    for addr in ('192.0.2.3:3571', '[2001:db8::2]:3572', None, '', 'absent'):
        obj = json.loads(info(addr=addr))
        if addr == 'absent':
            del obj['GameInfo']['game_info']['address']
        text = json.dumps(obj, separators=(',', ':'))
        results = []
        for machine in (g, a):
            raw, wire = machine.run(62, text)
            if raw is None:
                results.append(None)
            else:
                assert wire == text
                results.append(int.from_bytes(raw[24:26], 'little'))
        assert results[0] == results[1]
        yield dict(address=addr, wire=text, accepted=results[0] is not None, tag=results[0])


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(ROOT / 'fixtures/room_entries.jsonl',
          [*Registration().run(), *room_entries(), *addresses()], write)
