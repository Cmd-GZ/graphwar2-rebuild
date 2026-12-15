#!/usr/bin/env python3
"""Run both original get_game_info methods and the JoinButton callback.

Make one-entry hashbrown tables with the original hash_one and known seeds.
The lookup keys and advertised GameInfo addresses are deliberately distinct.
Only the channel send is intercepted. No sockets, GUI or real rooms involved.
"""
import struct
from ipaddress import ip_address

from unicorn import UC_HOOK_CODE

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle
from plane_state_oracle import GodotCalls


def socket(ip, port, flow=0, scope=0):
    addr = ip_address(ip)
    if addr.version == 4:
        return struct.pack('<H4sH24x', 0, addr.packed, port)
    return struct.pack('<Hxx16sIIHxx', 1, addr.packed, flow, scope, port)


V4 = socket('192.0.2.22', 42970)
V6 = socket('2001:db8::f', 35245, 31, 7)
TARGETS = {'lan': socket('198.51.100.1', 36120),
           'global': socket('2001:db8::1', 36121)}
NO_TARGET = b'\x02\0'.ljust(32, b'\0')
SEEDS = (0x1234, 0x5678)
BUCKETS = 32


class Lookup(GodotCalls):
    def __init__(self, e):
        super().__init__(e)
        self.hasher = 0x3ebb60 if self.arm else 0x47ebe0
        self.callback = 0x449124 if self.arm else 0x4f01c0
        self.absent = 0x8000000000000001
        self.allocate_tables()

    def allocate_tables(self):
        e = self.e
        self.container = e.alloc(0x290)
        self.env = e.alloc(64)  # 56 on Linux/Android, historical Mac captures need 64.
        e.wq(self.env + 48, self.container)
        self.lan = self.container + 0x128
        self.broker = self.container + 0x240
        self.address = e.alloc(32)
        self.install()

    def install(self):
        e = self.e
        self.functions = {'lan': 0x3ddce8 if self.arm else 0x457110,
                          'global': 0x489b98 if self.arm else 0x458030}
        if not self.arm:
            assert e.rq(0x9bac98) == 0x3c2530
            assert e.rq(0x9bbbc0) == self.functions['lan']
            assert e.rq(0x9bbbc8) == self.functions['global']
        for name, p in self.functions.items():
            self.uc.hook_add(UC_HOOK_CODE, self.observe, name,
                             begin=p, end=p)
        self.hook(0x3f4970, 0x427520, self.send)

    def observe(self, uc, pc, size, name):
        assert self.arg(0) == (self.lan if name == 'lan' else self.broker)
        self.lookups.append(name)

    def send(self):
        assert self.arg(0 if self.arm else 1) == self.env
        assert self.e.rq(self.container + 16) == 0
        self.sent.append(self.e.rd(self.arg(1 if self.arm else 2), 32).hex())

    def table(self, slot, key, stride, enabled, target):
        e = self.e
        ctrl = e.alloc(stride * BUCKETS + 48) + stride * BUCKETS
        e.wr(slot, struct.pack('<6Q', ctrl, BUCKETS - 1, 28 - enabled, int(enabled), *SEEDS))
        e.wr(self.address, key)
        hash_ = e.invoke(self.hasher, slot + 32, self.address)
        index = hash_ & (BUCKETS - 1)
        tags = bytearray(b'\xff' * BUCKETS)
        if enabled:
            tags[index] = hash_ >> 57
        e.wr(ctrl, bytes(tags + tags[:16]))
        bucket = ctrl - (index + 1) * stride
        e.wr(bucket, key)
        e.wr(bucket + 32 + 0x18, target)
        return bucket + 32

    def row(self, name, key=V4, query=None, lan=True, broker=True, no_target=False):
        e = self.e
        e.wq(self.lan, self.absent if lan is None else 0)
        e.wq(self.broker, 0 if broker is None else e.alloc(80))
        targets = TARGETS.copy()
        if no_target:
            targets['lan'] = NO_TARGET
        values = {}
        if lan is not None:
            values['lan'] = self.table(self.lan + 0x78, key, 120, lan, targets['lan'])
        if broker is not None:
            values['global'] = self.table(self.broker + 8, key, 104, broker, targets['global'])
        e.wr(self.env + 16, query or key)
        self.lookups = []
        hits = []
        for source, value in values.items():
            ptr = self.lan if source == 'lan' else self.broker
            result = e.invoke(self.functions[source], ptr, self.env + 16)
            if result:
                assert result == value
                hits.append(source)
        self.lookups = []
        self.sent = []
        self.invoke_callback()
        assert e.rq(self.container + 16) == 0
        return dict(case=name, key=key.hex(), query=(query or key).hex(),
                    lan=lan, broker=broker, no_target=no_target,
                    hits=hits, lookups=self.lookups, sent=self.sent)

    def invoke_callback(self):
        self.e.invoke(self.callback, self.env)

    def rows(self):
        yield self.row('absent', lan=None, broker=None)
        yield self.row('empty', lan=False, broker=False)
        yield self.row('lan-only', broker=None)
        yield self.row('global-only', lan=None)
        yield self.row('global-after-miss', lan=False)
        yield self.row('both')
        yield self.row('lan-tag-2', no_target=True)
        yield self.row('v4-port', query=socket('192.0.2.22', 42971))
        yield self.row('v4-ip', query=socket('192.0.2.23', 42970))
        yield self.row('v4-padding', query=V4[:8] + b'\xcc' * 24)
        yield self.row('v6-both', V6)
        yield self.row('v6-global', V6, lan=False)
        yield self.row('v6-port', V6, socket('2001:db8::f', 35246, 31, 7))
        yield self.row('v6-scope', V6, socket('2001:db8::f', 35245, 31, 8))
        yield self.row('v6-flow', V6, socket('2001:db8::f', 35245, 32, 7))
        yield self.row('v6-ip', V6, socket('2001:db8::e', 35245, 31, 7))


def main():
    write = fixture_mode(__doc__)
    rows = list(Lookup(LinuxOracle()).rows())
    android = list(Lookup(AndroidOracle()).rows())
    assert rows == android
    jsonl(ROOT / 'fixtures/room_lookup_truth.jsonl', rows, write)


if __name__ == '__main__':
    main()
