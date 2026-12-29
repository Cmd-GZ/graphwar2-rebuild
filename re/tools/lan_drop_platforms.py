#!/usr/bin/env python3
"""Observe server-list cleanup on four stock images offline.

Build synthetic backend owners, including two live buckets in different
hashbrown groups. Run the real stop, RcInner drop and Rc::drop_slow entries.
Only close and memory release are intercepted. No OS sockets or game data.
"""

import argparse
import subprocess
from struct import pack

from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from room_lookup_oracle import socket
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm
from unicorn import x86_const as x86
from windows_machine import WindowsMachine
from windows_pe_check import IMAGE_BASE as B

# stop_lan_broadcaster, drop_in_place<RcInner<...>>, drop_slow, __rust_dealloc
SITES = {
    "windows": (0x12ECA0, 0x1DA1A0, 0x141F10, 0x1E3160),
    "android": (0x407068, 0x3AD7F4, 0x41ACAC, 0x4D93F4),
    "x86_64": (0x30B10, 0x117A00, 0x83740, 0x1963D0),
    "arm64": (0x148FB0, 0x15BC88, 0x345C8, 0x174074),
}
LOOKUP = {
    "windows": (0x190930, 0x66650),
    "android": (0x3DDCE8, 0x3EBB60),
    "x86_64": (0x50A20, 0x136AC0),
    "arm64": (0xF35D0, 0x113B0C),
}
# Return PCs at close, each cached name, table and local name. The table or
# local name sometimes uses a tail jump, so these aren't all call sites.
RETURNS = {
    "windows": {
        "stop": (0x12ECD9, 0x13E5E7, 0x13E615, 0x12ECEF),
        "inner": (0x1D9E6F, 0x1D9F14, 0x1D9F42, 0x1DA23F),
        "slow": (0x13E534, 0x13E5E7, 0x13E615, 0x141FD2),
    },
    "android": {
        "stop": (0x40709C, 0x3C4AEC, 0x4070AC, 0x4070CC),
        "inner": (0x3AD88C, 0x3C4AEC, 0x3AD894, 0x3AD8B4),
        "slow": (0x41AD64, 0x3C4AEC, 0x41AD6C, 0x41AD8C),
    },
    "x86_64": {
        "stop": (0x30B3D, 0x28463, 0x28494, 0x30B52),
        "inner": (0x1174D1, 0x117584, 0x1175B6, 0x117A9E),
        "slow": (0x77D01, 0x77DB4, 0x77DE6, 0x837DE),
    },
    "arm64": {
        "stop": (0x148FE0, 0x7E674, 0x148FF0, 0x14900C),
        "inner": (0x15BD1C, 0x7E674, 0x15BD24, 0x15BD40),
        "slow": (0x3465C, 0x7E674, 0x34664, 0x34680),
    },
}
MASK = (1 << 64) - 1


class Probe:
    def __init__(self, target, vm):
        self.m = m = vm
        self.target = target
        self.win = target == "windows"
        self.mac = target in ("x86_64", "arm64")
        self.arm = target in ("android", "arm64")
        self.base = B if self.win else 0
        self.stop, self.inner, self.slow, dealloc = [
            self.base + x for x in SITES[target]
        ]
        self.lookup, self.hash = [self.base + x for x in LOOKUP[target]]
        self.absent = MASK - 1 if self.mac else (1 << 63) + 1
        self.width = 8 if self.win else 4
        self.fd = (1 << 32 if self.win else 0) + 37
        self.invalid = (1 << (8 * self.width)) - 1
        self.pending = None
        if self.win:
            assert (
                m.method(
                    ("graphwar_backend", "GraphwarBackend"),
                    "stop_lan_broadcaster",
                    0x12ECA0,
                )
                == self.stop
            )
            assert dealloc == m.allocator_site("dealloc")
            (iat,) = [
                B + slot for _, name, slot in m.pe.imports() if name == "closesocket"
            ]
            close = m.alloc(16)
            m.wq(iat, close)
            self.args = m.ARGS
            self.result = x86.UC_X86_REG_RAX
        elif self.mac:
            assert (
                m.image.one(
                    "<graphwarrust::graphwar_backend::GraphwarBackend>::stop_lan_broadcaster"
                )
                == self.stop
            )
            self.args, self.result = m.args, m.result
            imports = subprocess.check_output(
                ["llvm-objdump", "--macho", "--indirect-symbols", "-"],
                input=m.image.data,
            ).decode()
            stubs = imports.split("(__TEXT,__stubs)")[1].split("Indirect symbols")[0]

            def stub(symbol):
                (addr,) = [
                    int(line.split()[0], 16)
                    for line in stubs.splitlines()
                    if line.endswith(" " + symbol)
                ]
                return addr

            close = stub("_close" if self.arm else "_close$NOCANCEL")
            self.attach(stub("_free"), self.free)
        else:
            assert (
                m.imports[m.rq(0x8AFC58)] == "close"
                and m.imports[m.rq(0x8AFCC8)] == "free"
            )
            close = 0x844D30
            self.args = [arm.UC_ARM64_REG_X0 + i for i in range(3)]
            self.result = self.args[0]
            self.attach(0x844E10, self.free)
        self.attach(close, self.close)
        self.attach(dealloc, self.dealloc)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write)

    def attach(self, pc, cb):
        self.m.uc.hook_add(UC_HOOK_CODE, cb, begin=pc, end=pc)

    def retaddr(self):
        u = self.m.uc
        if self.arm:
            return u.reg_read(arm.UC_ARM64_REG_LR)
        return self.m.rq(u.reg_read(x86.UC_X86_REG_RSP))

    def ret(self, value=0):
        u = self.m.uc
        pc = self.retaddr()
        u.reg_write(self.result, value & MASK)
        if self.arm:
            u.reg_write(arm.UC_ARM64_REG_PC, pc)
        else:
            sp = x86.UC_X86_REG_RSP
            u.reg_write(sp, u.reg_read(sp) + 8)
            u.reg_write(x86.UC_X86_REG_RIP, pc)

    def write(self, u, op, addr, size, value, data):
        if addr < self.sock + self.width and self.sock < addr + size:
            assert addr == self.sock and size == self.width
            assert (value & self.invalid) == self.invalid
            self.record("clear")

    def record(self, kind):
        self.events.append(kind)
        self.pcs.append(
            self.retaddr() - self.base if kind not in ("clear", "root") else None
        )
        self.states.append(int.from_bytes(self.m.rd(self.sock, self.width), "little"))

    def close(self, u, *_):
        assert u.reg_read(self.args[0]) == self.fd
        self.record("close")
        self.ret(self.error)

    def dealloc(self, u, *_):
        ptr, size, align = [u.reg_read(r) for r in self.args[:3]]
        assert self.pending is None
        label, expected, alignment = self.allocations.pop(ptr)
        assert (size, align) == (expected, alignment), (
            label,
            size,
            align,
            expected,
            alignment,
        )
        self.record(label)
        if self.win:
            self.ret()
        else:
            self.pending = ptr

    def free(self, u, *_):
        assert self.pending == u.reg_read(self.args[0])
        self.pending = None
        self.ret()

    def allocate(self, label, n, align):
        ptr = self.m.alloc(n)
        assert not ptr % align
        self.allocations[ptr] = label, n, align
        return ptr

    def room(self, ptr, name):
        b = name.encode("ascii")
        raw = self.allocate(name, len(b), 1)
        self.m.wr(raw, b)
        self.m.wr(ptr, pack("<3Q", len(b), raw, len(b)) + socket("::1", 35246))

    def result_word(self, pc, *args):
        result = self.m.invoke(pc, *args)
        return result[0] if self.win else result

    def cache(self, slot):
        m = self.m
        group = 8 if self.arm else 16
        size = 32 * 120 + 32 + group
        ctrl = self.allocate("table", size, group) + 32 * 120
        m.wr(slot + 0x78, pack("<6Q", ctrl, 31, 26, 2, 0x1234, 0x5678))
        tags = bytearray(b"\xff" * 32)
        keys = []
        for scope, label, expected in (
            (22, "A", 0xB290B4251834CF61),
            (19, "BETA", 0xC8C57802D24C3FBD),
        ):
            key = m.alloc(32)
            m.wr(key, socket("2001:db8::1", 42968, 0, scope))
            word = self.result_word(self.hash, slot + 0x98, key)
            assert word == expected
            index = word & 31
            tags[index] = word >> 57
            bucket = ctrl - 120 * (index + 1)
            m.wr(bucket, m.rd(key, 32))
            self.room(bucket + 32, label)
            keys.append((key, bucket + 32))
        m.wr(ctrl, bytes(tags + tags[:group]))
        for key, ptr in keys:
            assert self.result_word(self.lookup, slot, key) == ptr
        m.wr(key, socket("2001:db8::1", 42968, 0, 23))
        assert self.result_word(self.lookup, slot, key) == 0

    def setup(self, live, table, local):
        m = self.m
        # Fresh guest memory is zeroed. Set only the unrelated discriminants
        # and handles the stock cleanup actually uses.
        self.events, self.states, self.allocations = [], [], {}
        self.pcs = []
        root = self.allocate("root", 640 if self.win else 632, 8)
        m.wq(root + 8, 1)
        m.wq(root + 0x18, 2)
        m.wq(root + 0x78, MASK - 1 if self.mac else 4)
        # Leave one external reference alive for each unrelated Rc.
        counts = [m.alloc(16), m.alloc(16)]
        off = root + (0x1F0 if self.win else 0x1E8)
        for i, count in enumerate(counts):
            m.wq(count, 2)
            m.wq(count + 8, 1)
            m.wq(off + i * 8, count)
        self.sock = root + (0x1D0 if self.win else 0x1E0)
        m.wr(
            self.sock,
            (self.fd if live else self.invalid).to_bytes(self.width, "little"),
        )
        slot = root + 0x128
        if local:
            self.room(slot, "PUBLIC")
        else:
            m.wq(slot, self.absent + 1 if self.mac else self.absent - 1)
        if table:
            self.cache(slot)
        else:
            m.wq(slot + 0x78, m.alloc(16))
        return root, slot, counts

    def run(self, mode, live=True, table=True, local=True, error=0):
        self.error = error
        root, slot, counts = self.setup(live, table, local)
        m = self.m
        expected = (["close"] if live else []) + (["clear"] if mode == "stop" else [])
        expected += (["A", "BETA", "table"] if table else []) + (
            ["PUBLIC"] if local else []
        )
        if mode == "stop":
            m.invoke(self.stop, root + 24)
            assert m.rq(slot) == self.absent and self.events == expected
            m.invoke(self.stop, root + 24)
            assert m.rq(slot) == self.absent
            m.invoke(self.inner, root)
        elif mode == "inner":
            m.invoke(self.inner, root)
        else:
            assert mode == "slow"
            owner = m.alloc(8)
            m.wq(owner, root)
            m.invoke(self.slow, owner)
            expected.append("root")
        assert self.events == expected, (self.target, mode, expected, self.events)
        assert self.pending is None and all(m.rq(ptr) == 1 for ptr in counts)
        assert set(self.allocations) == (set() if mode == "slow" else {root})
        close, name, block, public = RETURNS[self.target][mode]
        sites = {
            "close": close,
            "A": name,
            "BETA": name,
            "table": block,
            "PUBLIC": public,
        }
        for kind, fd, pc in zip(self.events, self.states, self.pcs, strict=True):
            old = live and (kind in ("close", "clear") or mode != "stop")
            assert fd == (self.fd if old else self.invalid), ("handle", kind, fd)
            assert pc == sites.get(kind), ("caller", kind, pc)
        return self.events


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.parse_args()
    if not __debug__:
        raise SystemExit("Assertions required")
    machines = {"windows": WindowsMachine(), "android": AndroidOracle()}
    machines.update({k: MachMachine(v) for k, v in images().items()})
    assert set(machines) == set(SITES)
    for key, vm in machines.items():
        probe = Probe(key, vm)
        for mode in ("stop", "inner", "slow"):
            events = probe.run(mode)
            print(key, mode, " ".join(events))
            probe.run(mode, live=False)
            probe.run(mode, table=False)
            probe.run(mode, local=False)
            probe.run(mode, error=-1)
            probe.run(mode, live=False, table=False, local=False)
    print("PASS 4 images, 3 cleanup paths, 6 cases per path")


if __name__ == "__main__":
    main()
