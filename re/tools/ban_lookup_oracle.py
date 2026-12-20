#!/usr/bin/env python3
"""Check the original IP ban lookup from the C2S handler in memory only.

Construct both tables through Linux listener callbacks. Replay snapshots in
the five target images using each image's actual module container and decoder.
No system sockets or player addresses are used.
"""
import struct
from collections import Counter

from unicorn import UC_HOOK_CODE

import addr_probe
import ban_sites as sites
from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from macos_history import load, TARGET
from remote_platforms import Platform
from server_connection_oracle import LINUX, Server, words

OUT = ROOT / "fixtures/ban_lookup_truth.jsonl"
HIGH = 1 << 63
IDS = [0, 40, *range(41, 65), 65, 0xffffffff]
REQUEST = b'{"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}'


def empty_map(vm, ptr):
    empty = vm.alloc(32)
    vm.wr(empty, b"\xff" * 32)
    vm.wr(ptr, struct.pack("<6Q", empty, 0, 0, 0, 12345, 67890))


def copy_table(vm, s):
    """Relocate both arrays with the native control bytes, seeds and padding."""
    bl = LinuxOracle.rc(vm, 96)
    vm.wr(bl + 24, s.rd(s.ban, 96))
    for n, width in ((0, 17), (48, 24)):
        ctrl, mask, _, count = struct.unpack("<4Q", s.rd(s.ban + n, 32))
        if not mask:
            assert not count
            empty_map(vm, bl + 24 + n)
            continue
        assert mask == 31 and count <= 24
        size = 32 * width
        base = vm.alloc(size + 48)
        vm.wr(base, s.rd(ctrl - size, size + 48))
        vm.wq(bl + 24 + n, base + size)
    return bl


def endpoints():
    addresses = [f"192.0.2.{i}" if i % 2 else f"2001:db8::{i:x}" for i in range(1, 21)]
    addresses.extend([addresses[1], addresses[2], "::ffff:192.0.2.3", addresses[0]])
    return [(10 + i, ip) for i, ip in enumerate(addresses)]


def timeline(s):
    s.wr(LINUX, words(41))
    yield "empty", s.step(0)
    yield "connected", s.step(1, accept=endpoints())

    def mark(cid):
        return s.step(local={"BanConnectionRequest": {
            "player_connection_id": cid, "leader_connection_id": 41}})

    for cid in range(42, 59):
        row = mark(cid)
    yield "populated", row
    yield "same_as_leader", mark(64)
    yield "removed_v6", s.step(local={"ConnectionRemoved": {
        "connection_id": 42, "reason": "bye"}})
    yield "cleared", s.step(local={"ClearBansRequest": {}})


class Probe:
    def __init__(self, label, vm, roles, platform=None):
        self.label, self.vm, self.platform = label, vm, platform
        self.handler, self.add, self.wk, self.lookup, self.contains, self.key = roles
        if platform:
            assert platform.client == self.handler
        self.visits = []
        self.handshakes = 0
        self.denied = 0
        for pc in (self.wk, self.lookup, self.contains, self.key):
            if pc:
                vm.uc.hook_add(UC_HOOK_CODE, self.visit, begin=pc, end=pc)

    def visit(self, uc, pc, _size, _data):
        self.visits.append(pc)

    def setup(self, server):
        vm = self.vm

        def ref(ptr):
            out = vm.alloc(8)
            vm.wq(out, ptr)
            return out

        modules = LinuxOracle.rc(vm, 48)
        empty_map(vm, modules + 24)
        self.table = copy_table(vm, server)
        vm.wq(modules + 16, 2**64 - 1)
        LinuxOracle.add_module(vm, modules, self.add, self.table)
        vm.wq(modules + 16, 0)
        self.queue = LinuxOracle.rc(vm, 64)
        self.weak, self.queue_ref = ref(modules), ref(self.queue)

    def request(self, cid):
        vm = self.vm
        ev, buf = vm.alloc(72), vm.alloc(len(REQUEST))
        vm.wr(buf, REQUEST)
        if self.platform:
            self.platform.aggregate(self.platform.decode, ev, buf, len(REQUEST))
        else:
            vm.invoke(0x5041b0, ev, buf, len(REQUEST))
        assert vm.rq(ev) == HIGH + 4
        memory = vm.alloc(288)
        vm.wr(self.queue + 24, struct.pack("<8Q", 4, memory, 0, 0, 0, 8, 0, 0))
        self.visits.clear()
        if self.platform and self.platform.windows:
            vm.wq(vm.SP + 40, self.weak)
            vm.invoke(self.handler, cid, ev, 0, self.queue)
        else:
            vm.invoke(self.handler, cid, ev, 0, self.queue_ref, self.weak)
        assert vm.rq(self.queue + 48) == 1 and vm.rq(self.queue + 72) == 0
        assert vm.rq(self.queue + 40) == 0 and vm.rq(self.queue + 16) == 0
        assert vm.rq(self.queue + 32) == memory and vm.rq(self.table + 16) == 0
        tag = vm.rq(memory) - HIGH
        assert tag in (5, 6)
        assert LinuxOracle.u32(vm, memory + (32 if tag == 6 else 8)) == cid
        if tag == 6:
            cap, ptr, size = struct.unpack("<3Q", vm.rd(memory + 8, 24))
            assert size == 21 and size <= cap < HIGH
            assert vm.rd(ptr, size) == b"You have been kicked."
        self.handshakes += 1
        self.denied += int(tag == 6)
        return tag == 6

    def check(self, server, stage, row):
        self.setup(server)
        before = self.vm.rd(self.table, 120)
        known = dict(row["ips"])
        denied = []
        for cid in IDS:
            expected = [self.wk, self.lookup]
            if cid in known:
                expected.append(self.contains)
                if row["bans"]:
                    expected.append(self.key)
            expected = [pc for pc in expected if pc]
            wanted = self.request(cid)
            context = self.label, stage, cid
            assert self.visits == expected, (context, list(map(hex, self.visits)), list(map(hex, expected)))
            if self.lookup:
                self.visits.clear()
                result = self.vm.invoke(self.lookup, self.table + 24, cid) & 255
                assert result == int(wanted) and self.visits == expected[1:], context
            if wanted:
                denied.append(cid)
            assert self.vm.rd(self.table, 120) == before, context
        return denied


def targets():
    import server_table_sites

    sites.validate(addr_probe.Ctx(addr_probe.SO_DEFAULT))
    versions, _ = load()
    mac = {}
    for version, machines in versions.items():
        for arch, image in machines.items():
            roles = sites.mac_sites(image)
            if version == TARGET:
                mac[arch] = image, roles
    print("Checked Mac edges for", list(versions), "x86_64 and arm64")
    linux = LinuxOracle()
    linux.init_event_bus()
    yield Probe("Linux", linux, (0x3dee00, 0x4699f0, 0x46d260, sites.LOOKUP, sites.CONTAINS, sites.KEY))
    win = Platform("Windows", bytes(12))
    yield Probe("Windows", win.vm, sites.windows_sites(win.vm), win)
    android = Platform("Android", bytes(12))
    server_table_sites.check_android(android.vm)
    yield Probe("Android", android.vm, sites.android_sites(android.vm), android)
    for arch, (image, roles) in mac.items():
        server_table_sites.check_mac(image)
        platform = Platform(arch, bytes(12), image)
        yield Probe("Mac " + arch, platform.vm, roles, platform)


def cases():
    probes = list(targets())
    assert len(probes) == 5
    s = Server()
    visits = Counter()
    for pc in (0x43f568, 0x48cc31, 0x48cdbd):
        s.trace(pc, lambda _, site: visits.update([site]))
    for stage, state in timeline(s):
        all_denied = [p.check(s, stage, state) for p in probes]
        assert all(r == all_denied[0] for r in all_denied), (stage, all_denied)
        print(stage, len(all_denied[0]), "rejected")
        yield dict(stage=stage, connections=state["ips"], addresses=state["bans"],
                   checked=IDS, denied=all_denied[0])
    for p in probes:
        assert (p.handshakes, p.denied) == (168, 56)
        print(p.label, p.handshakes, "handshakes,", p.denied, "rejections")
    assert visits == {0x43f568: 17, 0x48cc31: 24}
    print("Linux server address inserts/rehashes", {hex(k): v for k, v in visits.items()})


if __name__ == "__main__":
    write = fixture_mode(__doc__)
    jsonl(OUT, list(cases()), write)
