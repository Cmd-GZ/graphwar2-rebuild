#!/usr/bin/env python3
"""Execute the complete 2.0.60 client constructors and name operations on both ELFs.

Only the clock, TLS hash keys and a disconnected address are supplied. Pair
each observed constructor return with the Rc passed to the typed add and
subsequent get. The local player manager is inlined. Compare the closures
at subscription time with the Weak and vtable stored by the real handler.
"""
import json
import struct
import subprocess

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RAX, UC_X86_REG_RCX

from crossarch_emu import SO_ANDROID
from game_client_oracle import ALLOCATION, DI, SI, HIGH, START, SP, ClientRuntime, ModuleLayout
from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, MAGIC, a64c, targets
from plane_state_oracle import GodotCalls

OUT = ROOT / 'fixtures/manager_constructor_truth.jsonl'
NAMES = OUT.with_name('name_manager_truth.jsonl')

# Entry probes only. The association to a module, call site and vtable is
# obtained from execution. Addresses are ELF virtual addresses, not file offsets.
LINUX = (
    0x519690, 0x4599f0, 0x455410, 0x455760, 0x3c6d30, 0x477bc0, 0x5236e0,
    0x465910, 0x3c1fc0, 0x454790, 0x3f2360, 0x463790, 0x519ba0, 0x5186c0,
    0x469390, 0x478490, 0x47a720, 0x3f10a0, 0x519100, 0x465620, 0x454f30,
)
ANDROID = (
    0x40b528, 0x48b048, 0x49d170, 0x49d590, 0x3b89a0, 0x4ade6c, 0x419c80,
    0x3dae34, 0x49960c, 0x4977b8, 0x426300, 0x49adf8, 0x40bc0c, 0x498090,
    0x49e394, 0x3e9f40, 0x4b02a4, 0x49d9a0, 0x40af68, 0x49cbe8, 0x498d2c,
)


class ArmClient(AndroidOracle, ModuleLayout):
    u32 = LinuxOracle.u32

    def __init__(self):
        super().__init__()
        calls = GodotCalls(self)
        keys = self.alloc(16)
        self.wr(keys, struct.pack('<QQ', 12345, 67890))
        for addr in (0x491c74, 0x4b1f58, 0x4d4c10):
            calls.hook(None, addr, lambda: keys)
        calls.hook(None, 0x80b0e0, self.now)
        self.registry = []
        self.subscriptions = []
        self.types = {add: (name, size, get) for name, size, add, get, _ in targets('arm64')}
        for pc in self.types:
            self.uc.hook_add(UC_HOOK_CODE, self.add, begin=pc, end=pc)
        self.uc.hook_add(UC_HOOK_CODE, self.subscribe, begin=0x486bc8, end=0x486bc8)

    def now(self):
        seconds, ns = divmod(START, 10**9)
        self.uc.reg_write(a64c.UC_ARM64_REG_X1, ns)
        return seconds

    def add(self, uc, pc, *_):
        c = uc.reg_read(a64c.UC_ARM64_REG_X0)
        assert self.rq(c - 8) == 2**64 - 1
        self.registry.append((uc.reg_read(a64c.UC_ARM64_REG_X30) - 4, pc, c,
                              uc.reg_read(a64c.UC_ARM64_REG_X1)))

    def subscribe(self, uc, pc, *_):
        x = a64c.UC_ARM64_REG_X0
        name = self.rd(uc.reg_read(x + 1), uc.reg_read(x + 2)).decode()
        self.subscriptions.append((len(self.registry), name, uc.reg_read(x + 4)))


class X86Client(ClientRuntime, ModuleLayout):
    def __init__(self):
        super().__init__(12345, None, False)


class Constructors:
    def __init__(self, e):
        self.e = e
        self.arm = isinstance(e, ArmClient)
        self.entries = ANDROID if self.arm else LINUX
        self.returns = {}
        self.created = {}
        self.borrows = {}
        for pc in self.entries:
            e.uc.hook_add(UC_HOOK_CODE, self.enter, begin=pc, end=pc)
        first, last, sub = ((0x409c70, 0x40a5ec, 0x486bc8) if self.arm else
                            (0x517690, 0x517eeb, 0x3d38f0))
        e.uc.hook_add(UC_HOOK_CODE, self.returned, begin=first, end=last)
        e.uc.hook_add(UC_HOOK_CODE, self.subscribe, begin=sub, end=sub)

        e.client = e.alloc(72)
        addr = e.alloc(64)
        e.wr(addr, bytes(64))
        if self.arm:
            e.call(first, (addr, 0), sret=e.client, max_steps=4_000_000)
            assert e.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC
        else:
            e.invoke(first, e.client, addr, 0, max_steps=4_000_000)
        e.queue = e.rq(e.client)
        e.handler = e.client + 8
        e.modules = e.rq(e.client + 64)
        assert e.rq(e.handler) == e.queue and e.rq(e.queue) == 24
        assert e.rq(e.modules + 8) == 20 and e.rq(e.modules + 16) == 0
        assert len(e.registry) == 22 and len(e.subscriptions) == 69
        assert len(self.created) == 21 and not self.returns
        assert {pc for _, pc in self.created.values()} == set(self.entries)
        self.layout = list(e.layout())

    def enter(self, uc, pc, *_):
        if self.arm:
            ret = uc.reg_read(a64c.UC_ARM64_REG_X30)
            site = ret - 4
        else:
            ret = self.e.rq(uc.reg_read(SP))
            site = ret - (6 if self.e.rd(ret - 6, 2) == b'\xff\x15' else 5)
        assert ret not in self.returns
        self.returns[ret] = site, pc

    def returned(self, uc, pc, *_):
        if pc in self.returns:
            rc = uc.reg_read(a64c.UC_ARM64_REG_X0 if self.arm else UC_X86_REG_RAX)
            assert rc not in self.created and self.e.rq(rc) == 1
            self.created[rc] = self.returns.pop(pc)

    def subscribe(self, uc, pc, *_):
        e = self.e
        data = uc.reg_read(a64c.UC_ARM64_REG_X3 if self.arm else UC_X86_REG_RCX)
        rc = e.rq(data)
        weak, flag = struct.unpack('<Qq', e.rd(rc + 8, 16))
        history = self.borrows.setdefault(rc, [])
        assert e.rq(rc) == 1 and weak == len(history) + 3 and flag in (0, -1)
        history.append([weak, flag])

    def initial(self, name, obj):
        e = self.e
        if name == 'GraphwarTickHandler':
            assert (e.rq(obj), e.u32(obj + 8)) == divmod(START, 10**9)
            assert e.u32(obj + 40) == 10**9
            return dict(elapsed=[e.rq(obj + 16), e.u32(obj + 24)],
                        frozen_nanos=e.u32(obj + 40), tick=e.u32(obj + 64))
        if name in ('GraphwarEffectManager', 'GraphwarNameManager'):
            assert not list(e.buckets(obj + 24, 32))
            return dict(mask=e.rq(obj + 32), length=e.rq(obj + 48))
        if name == 'GraphwarModeManager':
            return dict(modes=list(e.rd(obj + 24, 3)))
        if name == 'FunctionHistoryRecorder':
            return dict(entries=list(struct.unpack('<3Q', e.rd(obj, 24))))
        return None

    def rows(self):
        for (_, _, _, rc), row in zip(self.e.registry, self.layout, strict=True):
            subs = row['subs']
            borrows = self.borrows.get(rc, [])
            assert len(borrows) == len(subs)
            assert (rc not in self.created) == (row['name'] == 'GraphwarLocalPlayerManager')
            yield dict(name=row['name'], size=row['size'], offsets=row['offsets'],
                       subscriptions=[sub[:2] for sub in subs], refs=borrows,
                       initial=self.initial(row['name'], rc + ALLOCATION),
                       code=dict(ctor=self.created.get(rc), add=[row['site'], row['add']],
                                 callbacks=[sub[2] for sub in subs]))


def name_rows(client):
    """Distinguish a move from a copy with non-tight String capacities."""
    e = client.e
    index = next(i for i, row in enumerate(client.layout) if row['name'] == 'GraphwarNameManager')
    obj = e.registry[index][3] + ALLOCATION
    setter, replay, remove = ((0x40b190, 0x40ad58, 0x40ae74) if client.arm else
                              (0x519350, 0x518f10, 0x519030))
    q = e.queue + ALLOCATION

    def string(field):
        cap, ptr, length = struct.unpack('<3Q', e.rd(field, 24))
        assert length <= cap and ptr
        text = e.rd(ptr, length).decode() if length else ''
        return text, cap, ptr

    def table():
        rows = [(e.u32(row), *string(row + 8)) for row in e.buckets(obj + 24, 32)]
        assert len(rows) == e.rq(obj + 48)
        return rows

    def published(skip):
        cap, buf, head, count = struct.unpack('<4Q', e.rd(q, 32))
        assert skip <= count <= cap
        for i in range(skip, count):
            event = buf + ((head + i) % cap) * 72
            assert e.rq(event) == HIGH + 60
            yield e.u32(event + 32), *string(event + 8)

    assert not table()
    for op, pid, name in [
            ('replay', None, None), ('set', 72304, 'Player'), ('set', 0, '甲★'),
            ('set', 72304, ''), ('replay', None, None), ('set', 0xffffffff, 'A\0B'),
            ('set', 0, '甲★'), ('replay', None, None), ('remove', 7, None),
            ('remove', 72304, None), ('remove', 72304, None), ('replay', None, None),
            ('remove', 0, None), ('remove', 0xffffffff, None), ('replay', None, None)]:
        before = table()
        start = e.rq(q + 24)
        if op == 'set':
            data = name.encode()
            capacity = len(data) + 17
            ptr = e.alloc(capacity)
            if data:
                e.wr(ptr, data)
            arg = e.alloc(24)
            e.wr(arg, struct.pack('<3Q', capacity, ptr, len(data)))
            e.invoke(setter, obj, pid, arg)
        elif op == 'remove':
            event = e.alloc(72)
            e.wr(event, struct.pack('<QI', HIGH + 14, pid))
            e.invoke(remove, obj, event)
        else:
            e.invoke(replay, obj)
        after, events = table(), list(published(start))
        if op == 'set':
            assert events == [(pid, name, capacity, ptr)]
            stored = next(row for row in after if row[0] == pid)
            assert stored[1:3] == (name, len(data)) and stored[3] != ptr
        elif op == 'replay':
            assert before == after
            assert [r[:3] for r in events] == [r[:3] for r in before]
            assert all(not a[2] or a[3] != b[3] for a, b in zip(events, before, strict=True))
        else:
            assert not events and after == [row for row in before if row[0] != pid]
        # Hash iteration order is checked above on each target before normalization.
        yield dict(op=op, player=pid, name=name, moved=op == 'set',
                   table=sorted(row[:3] for row in after), queued=sorted(row[:3] for row in events))


def callback_rows(client):
    """Call each stored Linux thunk, stopping at the actual manager method.

    Thunks forward rsi via rdx for call(event), or drop it for call_0.
    The method pointer can be RIP-relative or fetched through the GOT.
    Decode that instruction to place a hook, then verify which arguments
    and Rc/borrow states actually reach it. All WeakCaller code runs.
    """
    e = client.e
    slots = sorted((e.u32(row), e.rq(entry), e.rq(row + 8), e.rq(row + 16))
                   for entry in e.buckets(e.handler + 8, 56)
                   for row in e.buckets(entry + 8, 24))
    for seq, tag, data, vt in slots:
        thunk = e.rq(vt + 32)
        rc = e.rq(data)
        ev = e.alloc(72)
        e.wq(ev, HIGH + tag)
        old = e.rd(rc, 24)
        has_arg = e.rd(thunk, 3) == b'\x48\x89\xf2'
        lea = thunk + (18 if has_arg else 15)
        opcode = e.rd(lea, 3)
        assert opcode in (b'\x48\x8d\x35', b'\x48\x8b\x35') and e.rd(lea + 7, 1) == b'\xe9'
        target = lea + 7 + struct.unpack('<i', e.rd(lea + 3, 4))[0]
        if opcode[1] == 0x8b:
            target = e.rq(target)
        weak = lea + 12 + struct.unpack('<i', e.rd(lea + 8, 4))[0]
        seen = []

        def method(uc):
            assert uc.reg_read(DI) == rc + 24 and e.rq(rc) == 2
            assert e.rq(rc + 16) == 2**64 - 1 and e.rq(rc + 8) == struct.unpack_from('<Q', old, 8)[0] + 1
            seen.append(uc.reg_read(SI) == ev)

        assert target not in e.hook_funcs
        e.hook(target, method)
        try:
            e.invoke(thunk, data, ev)
        finally:
            del e.hook_funcs[target]
        assert seen == [has_arg] and e.rd(rc, 24) == old
        owner, _, table = e.subscriptions[seq - 1]
        assert vt == table and rc == e.registry[owner][3]
        yield owner, [thunk, weak, target, has_arg]


def arm_sources(client):
    """Identify the enclosing Rust methods via the unstripped Android symbols."""
    raw = subprocess.check_output(['nm', '-nC', SO_ANDROID], text=True)
    symbols = {}
    for line in raw.splitlines():
        cols = line.split(maxsplit=2)
        if len(cols) == 3 and cols[1] in ('t', 'T'):
            symbols[int(cols[0], 16)] = cols[2]
    for row in client.rows():
        name = row['name']
        ctor = row['code']['ctor']
        if ctor:
            symbol = symbols[ctor[1]]
            if name == 'GraphwarFunctionManager':
                assert symbol == 'alloc::rc::Rc<T,A>::new_cyclic_in'
            else:
                assert symbol.endswith(f'::{name}::new')
        origins = set()
        for addr in row['code']['callbacks']:
            path = symbols[addr].split('::')
            assert path[-1] == '{{closure}}' and path[-3] == name
            origins.add(path[-2])
        assert len(origins) <= 1
        yield next(iter(origins), None)


def constructor_rows(linux, arm):
    existing = OUT.with_name('game_client_truth.jsonl').read_text().splitlines()
    assert linux.layout == [r for r in map(json.loads, existing) if r['op'] == 'add']
    rows = []
    calls = [[] for _ in linux.layout]
    for owner, call in callback_rows(linux):
        calls[owner].append(call)
    for x, a, method, trace in zip(linux.rows(), arm.rows(), arm_sources(arm), calls, strict=True):
        xcode, acode = x.pop('code'), a.pop('code')
        assert x == a, (x, a)
        assert [t[0] for t in trace] == xcode['callbacks']
        xcode['callbacks'] = trace  # closure, WeakCaller, method, receives event
        assert all(flag == (0 if method == 'new' else -1) for _, flag in x['refs'])
        rows.append(dict(**x, registered_by=method, linux=xcode, arm64=acode))
    return rows


def main():
    write = fixture_mode(__doc__)
    linux = Constructors(X86Client())
    arm = Constructors(ArmClient())
    rows = constructor_rows(linux, arm)
    names = list(name_rows(linux))
    assert names == list(name_rows(arm))
    jsonl(OUT, rows, write)
    jsonl(NAMES, names, write)


if __name__ == '__main__':
    main()
