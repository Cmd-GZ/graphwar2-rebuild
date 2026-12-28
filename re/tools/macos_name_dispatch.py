#!/usr/bin/env python3
"""Exercise tags 59 and 60 in both original 2.0.60 macOS client tables, offline."""

import argparse
import re
import struct
import subprocess
from hashlib import sha256

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

from client_subscriptions import ClientSubscriptions, ORDER, RECORD
from linux_oracle import LinuxOracle
from macos_history_registration import direct_target
from macos_machine import MachMachine, arm, mac_imports
from macos_symbols import Mach, slices
from player_client_machine import REPLAY_ENDPOINT

MASK = (1 << 64) - 1
HIGH = 1 << 63
CID, KEY = 0x13579BDF, 0x02468ACE
PATH = "<graphwarrust::graphwar_"
CLIENT = PATH + "game_client::GraphwarGameClient>::new"
HANDLER = PATH + "event_handler::GraphwarEventHandler>::"
REMOTE = PATH + "remote_event_handler::GraphwarRemoteEventHandler>::"
LOC = {
    (59, "Player"): (319, 51),
    (59, "Name"): (324, 30),
    (60, "Name"): (845, 22),
    (59, "Queue"): (57, 26),
    (60, "Queue"): (57, 26),
}


def check_order(trace, arm64, tag, busy, missing):
    def field(k):
        return (k, 4 if k == 32 else 8)

    # A single load pair can cause two events with the same program counter.
    # Use offsets, widths and recorded PCs to distinguish it from a reread.
    if tag == 59:
        fields = [0, 8, 16, 24, 32]
        sites = (
            [0x8EB74, 0x8ED30, 0x8ED30, 0x8ED34, 0x8ED38]
            if arm64
            else [0x188E44, 0x18902D, 0x189038, 0x189043, 0x18904B]
        )
        ops = [field(k) for k in fields]
        ops.extend(["Player.take", "Player.lock", "Player.give"])
    else:
        fields = [0, 32, 8, 16]
        sites = (
            [0x91BE8, 0x91E28, 0x91E30, 0x91E30]
            if arm64
            else [0x18C991, 0x18CC22, 0x18CC26, 0x18CC2E]
        )
        ops = [field(k) for k in fields]
    if not missing:
        ops.extend(["Name.take", "Name.lock"])
        if tag == 60:
            late = [8, 16, 24] if arm64 else [24, 8, 16]
            ops.extend(field(k) for k in late)
            sites.extend(
                [0x91E58, 0x91E58, 0x91E60] if arm64 else [0x18CC6F, 0x18CC7A, 0x18CC7D]
            )
        ops.extend(
            [
                "set_name",
                "Queue.lock",
                "add_event",
                "Queue.give",
                "Name.give",
                "Name.drop",
            ]
        )
    if tag == 59:
        ops.append("Player.drop")
    if busy:
        ops = ops[: ops.index(busy + ".lock")] + ["panic"]
    assert [k for k, _ in trace] == ops, (tag, busy, missing, trace)
    reads = [pc for k, pc in trace if isinstance(k, tuple)]
    assert reads == sites[: len(reads)], (tag, reads, sites)
    locks = {
        "Player.lock": 0x8ED64 if arm64 else 0x189081,
        "Name.lock": (
            (0x8FFE8 if tag == 59 else 0x91E54)
            if arm64
            else (0x18A5ED if tag == 59 else 0x18CC5F)
        ),
        "Queue.lock": 0x31E14 if arm64 else 0x7BF3E,
    }
    assert all(locks[k] == pc for k, pc in trace if k in locks)


def reject_changes(logs, arm64):
    tests = 0
    for (tag, busy, missing), trace in logs.items():
        changes = []
        for key in [(24, 8), "Name.lock"]:
            for pos, (kind, pc) in enumerate(trace):
                if key == kind:
                    changes.append(trace[:pos] + trace[pos + 1 :])
                    changes.append(trace[:pos] + [(kind, pc ^ 4)] + trace[pos + 1 :])
        if tag == 60:
            index = next(i for i, (k, pc) in enumerate(trace) if k == "Name.take")
            early = ((24, 8), 0x91E60 if arm64 else 0x18CC6F)
            changes.append(
                trace[:index] + [early] + [v for v in trace[index:] if v != early]
            )
        for altered in changes:
            assert altered != trace
            try:
                check_order(altered, arm64, tag, busy, missing)
            except AssertionError:
                tests += 1
            else:
                raise AssertionError(("accepted malformed observation", altered))
    return tests


class Busy(Exception):
    """Stop at first borrow failure instead of unwinding a synthetic call."""


class Probe:
    def __init__(self, image):
        self.image = image
        self.vm = v = MachMachine(image, lse=True)
        self.blocks = mac_imports(v, random_bytes=bytes(range(16)), mutexes={})
        one = image.one
        self.ctor = one(CLIENT)
        self.pump = one(HANDLER + "process_events")
        self.up = one(REMOTE + "handle_client_remote_event")
        self.down = one(REMOTE + "handle_server_remote_event")
        self.setter = one(PATH + "name_manager::GraphwarNameManager>::set_name")
        self.add = one(PATH + "event_queue::GraphwarEventQueue>::add_event")
        self.panic = one("core::cell::panic_already_borrowed")
        self.event, self.stream = v.alloc(72), v.alloc(16)
        # Bind the only ctor clock import, matching the client registration probe.
        self.clock = 0x486F04 if v.arm else 0x54A18D
        stubs = (
            subprocess.check_output(
                ["llvm-objdump", "--macho", "--indirect-symbols", "-"], input=image.data
            )
            .decode()
            .split("(__TEXT,__stubs)")[1]
            .split("Indirect symbols")[0]
        )
        [clock] = re.findall(r"^(0x\w+)\s+\d+\s+_clock_gettime$", stubs, re.M)
        assert direct_target(v, self.clock) == int(clock, 16)
        self.adds = {}
        for name in image.names:
            match = re.fullmatch(
                r"<graphwarrust::graphwar_module_container::GraphwarModuleContainer>"
                r"::add_module::<graphwarrust::\w+::(\w+)>",
                name,
            )
            if match and match[1] in ORDER:
                self.adds[one(name)] = match[1]
        assert len(self.adds) == len(ORDER) == 22
        self.sub = one(HANDLER + "subscribe_to_event")
        self.active = False
        self.hooks = []
        self.logs = {}
        for p in [self.clock, self.setter, self.add, self.panic, self.sub, *self.adds]:
            v.uc.hook_add(UC_HOOK_CODE, self.enter, begin=p, end=p)
        v.uc.hook_add(
            UC_HOOK_MEM_READ, self.read, begin=self.event, end=self.event + 71
        )

    def show(self):
        image = self.image
        print(
            image.arch,
            sha256(image.data).hexdigest(),
            f"ctor={self.ctor:#x} up={self.up:#x} down={self.down:#x}",
            f"setter={self.setter:#x} add={self.add:#x} panic={self.panic:#x}",
        )

    def open(self):
        v = self.vm
        for h in self.hooks:
            v.uc.hook_del(h)
        self.hooks.clear()
        self.client, addr = v.alloc(72), v.alloc(64)
        self.mods = self.client + 64
        self.table = ClientSubscriptions(v)
        self.clocks = 0
        v.wr(addr, REPLAY_ENDPOINT)
        if v.arm:
            v.uc.reg_write(arm.UC_ARM64_REG_X8, self.client)
            v.invoke(self.ctor, addr, 0, 0, 0)
        else:
            v.invoke(self.ctor, self.client, addr, 0, 0, 0)
        assert self.clocks == 1
        owners = dict(zip(ORDER, self.table.modules, strict=True))
        self.table.verify(self.client, owners[RECORD])
        self.rc = {
            "Queue": v.rq(self.client),
            "Name": owners["GraphwarNameManager"],
            "Player": owners["GraphwarPlayerManager"],
        }
        assert self.rc["Queue"] == v.rq(self.client + 8)
        assert v.rq(self.rc["Queue"] + 48) == 1 and v.rq(v.rq(self.mods) + 48) == 22
        v.invoke(self.pump, self.client + 8)
        assert v.rq(self.rc["Queue"] + 48) == 0
        for name, rc in self.rc.items():
            if name != "Queue":
                assert struct.unpack("<6Q", v.rd(rc, 48)) == (
                    1,
                    4,
                    0,
                    rc,
                    self.rc["Queue"],
                    v.rq(self.mods),
                )
            self.hooks.append(
                v.uc.hook_add(
                    UC_HOOK_MEM_WRITE, self.write, name, begin=rc, end=rc + 23
                )
            )
        v.uc.ctl_flush_tb()

    def capture(self, event):
        self.log.append((event, self.vm.uc.reg_read(self.vm.pc)))

    def read(self, cpu, op, addr, n, value, _):
        if self.active:
            offset = addr - self.event
            self.capture((offset, n))

    def write(self, cpu, op, addr, n, value, who):
        if not self.active:
            return
        assert n == 8
        effect = {
            (0, 2): "take",
            (0, 1): "drop",
            (16, MASK): "lock",
            (16, 0): "give",
        }[addr - self.rc[who], value & MASK]
        self.capture(f"{who}.{effect}")
        if self.change and who == "Name" and effect == "lock":
            assert not self.edited
            self.vm.wr(self.event + 24, struct.pack("<QI", 3, KEY ^ 1))
            self.edited = True

    def enter(self, cpu, pc, size, _):
        v = self.vm
        a, b, c, d, e = (cpu.reg_read(r) for r in v.args[:5])
        if pc == self.clock:
            assert a == 8 and self.clocks == 0
            v.wr(b, struct.pack("<QQ", 1234, 5678))
            cpu.reg_write(v.result, 0)
            cpu.reg_write(v.pc, pc + size)
            self.clocks += 1
        elif pc in self.adds:
            self.table.add(self.adds[pc], b)
        elif pc == self.sub:
            self.table.subscribe(b, c, d, e)
        elif pc == self.panic:
            p, n, line, col = struct.unpack("<QQII", v.rd(a, 24))
            assert self.active and n < 256
            self.capture("panic")
            raise Busy(v.rd(p, n).decode(), line, col)
        elif self.active:
            assert v.rq(a - 8) == MASK and v.rq(self.rc["Name"] + 16) == MASK
            if pc == self.setter:
                assert a == self.rc["Name"] + 24 and b & 0xFFFFFFFF == KEY
                self.passed = self.string(c)
                self.capture("set_name")
            else:
                assert pc == self.add and a == self.rc["Queue"] + 24
                assert self.payload(b) == self.passed
                self.capture("add_event")

    def string(self, p):
        v = self.vm
        cap, ptr, n = struct.unpack("<QQQ", v.rd(p, 24))
        assert n <= cap and ptr and (not cap or self.blocks[ptr] == cap)
        return (v.rd(ptr, n) if n else b"", cap, ptr)

    def u32(self, p):
        return struct.unpack("<I", self.vm.rd(p, 4))[0]

    def payload(self, p):
        assert self.vm.rq(p) == HIGH + 60 and self.u32(p + 32) == KEY
        return self.string(p + 8)

    def pending(self):
        v = self.vm
        q = self.rc["Queue"]
        cap, buf, head, count = struct.unpack("<4Q", v.rd(q + 24, 32))
        assert count <= cap and not v.rq(q + 72)
        return [self.payload(buf + 72 * ((head + i) % cap)) for i in range(count)]

    def rows(self):
        return {
            self.u32(p): self.string(p + 8)
            for p in LinuxOracle.buckets(self.vm, self.rc["Name"] + 48, 32)
        }

    def player(self):
        v = self.vm
        v.wr(self.event, struct.pack("<QII56x", HIGH + 13, KEY, CID))
        v.invoke(self.down, self.event, self.client, self.mods)
        assert v.rq(self.rc["Queue"] + 48) == 1
        v.invoke(self.pump, self.client + 8)
        assert not self.pending()
        [p] = LinuxOracle.buckets(v, self.rc["Player"] + 48, 8)
        assert (self.u32(p), self.u32(p + 4)) == (KEY, CID)

    def step(
        self, tag, data=b"ABCDEF", extra=7, *, change=False, busy=None, missing=False
    ):
        v = self.vm
        count, cap = len(data), len(data) + extra
        ptr = v.alloc(cap) if cap else 1
        if cap:
            self.blocks[ptr] = cap
        if data:
            v.wr(ptr, data)
        v.wr(self.event, struct.pack("<QQQQI36x", HIGH + tag, cap, ptr, count, KEY))
        old, pending = self.rows(), self.pending()
        if busy:
            v.wq(self.rc[busy] + 16, 1)
        self.log = []
        self.change = change
        self.edited = False
        self.passed = None
        self.active = True
        try:
            if tag == 59:
                v.invoke(self.up, CID, self.event, self.stream, self.client, self.mods)
            else:
                assert tag == 60
                v.invoke(self.down, self.event, self.client, self.mods)
        except Busy as exc:
            expected = "name_manager" if busy == "Queue" else "remote_event_handler"
            assert exc.args == (f"src/graphwar_{expected}.rs", *LOC[tag, busy]), (
                exc.args
            )
            assert v.rq(self.rc[busy] + 16) == 1
        else:
            assert busy is None
        finally:
            self.active = False
        assert self.edited == change
        check_order(self.log, v.arm, tag, busy, missing)
        seen = self.logs.setdefault((tag, busy, missing), self.log)
        assert seen == self.log
        if missing:
            assert self.passed is None and ptr not in self.blocks
        elif not busy or busy == "Queue":
            name = data[:3] if change and tag == 60 else data
            assert self.passed == (name, cap, ptr)
            stored = self.rows()[KEY]
            assert stored[:2] == (name, len(name)) and (not name or stored[2] != ptr)
            if KEY in old and old[KEY][1]:
                assert old[KEY][2] not in self.blocks
            old[KEY] = stored
            if not busy:
                pending.append(self.passed)
        else:
            assert self.passed is None
        assert self.rows() == old and self.pending() == pending
        if not busy:
            for rc in self.rc.values():
                assert v.rq(rc + 16) == 0
            for name in ("Name", "Player"):
                assert v.rq(self.rc[name]) == 1

    def run(self, negative):
        self.show()
        self.open()
        self.step(59, missing=True)
        self.player()
        for tag in (59, 60):
            self.step(tag)
            self.step(tag, change=True)
            print("changed", tag, self.passed[0])
            for data, extra in ((b"", 0), (b"", 7), ("a\0条件".encode(), 3)):
                self.step(tag, data, extra)
        pending = self.pending()
        current = self.rows()
        assert len(pending) == 10
        v = self.vm
        v.invoke(self.pump, self.client + 8)
        assert not self.pending() and self.rows() == current
        assert all(ptr not in self.blocks for _, cap, ptr in pending if cap)
        # IDs are process-scoped. A borrow panic ends that simulated process.
        for tag, busy in LOC:
            g = Probe(self.image)
            g.open()
            g.player()
            g.step(tag, busy=busy)
            self.logs.update(g.logs)
        for (tag, busy, missing), trace in self.logs.items():
            print(
                tag,
                busy or ("missing" if missing else "success"),
                " ".join(f"{k}@{pc:#x}" for k, pc in trace),
            )
        assert len(self.logs) == 8
        print("checked 10 notifications, 1 missing player, 5 borrow stops")
        if negative:
            tests = reject_changes(self.logs, v.arm)
            print("rejected", tests, "modified traces")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    flags = parser.parse_args()
    if not __debug__:
        parser.error("requires enabled assertions")
    for arch, buf in slices().items():
        Probe(Mach(arch, buf, extra_crates=[b"panic_already"])).run(flags.negative)
