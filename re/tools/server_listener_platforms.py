#!/usr/bin/env python3
"""Run the listener owner's constructor and drops on four original images.

Supply a Rust closure with a synthetic listener. Model allocation, platform
TLS and OS close locally. The two tables use synthetic control groups, not
the network or the room protocol. The queue and module container are shared.
"""

import argparse
from struct import pack
import subprocess

from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm
from unicorn import x86_const as x86
from windows_machine import WindowsMachine
from windows_pe_check import IMAGE_BASE as B

# new_cyclic_in, RefCell drop, Rc::drop_slow, __rust_alloc, __rust_dealloc,
# RandomState TLS helper (Windows/Android) or TLS descriptor (Darwin).
SITES = {
    "windows": (0x1414F0, 0x64A10, 0x143F00, 0x1E3150, 0x1E3160, 0xE2700),
    "android": (0x419734, 0x4B39B4, 0x41A2DC, 0x4D93F0, 0x4D93F4, 0x4D4C10),
    "x86_64": (0x75990, 0x776D0, 0x85250, 0x1963C0, 0x1963D0, 0x7CB4F8),
    "arm64": (0x29DEC, 0x2B7F4, 0x36104, 0x174070, 0x174074, 0x76B308),
}

# Direct call to new_cyclic_in from the constructor (inlined into the Android server).
CONSTRUCTOR_CALL = {
    "windows": 0x1A0E03,
    "android": 0x4839A0,
    "x86_64": 0x52ADF,
    "arm64": 0xF54AC,
}


class Probe:
    def __init__(self, target, vm):
        self.name = target
        self.m = m = vm
        self.win = target == "windows"
        self.arm = target in ("arm64", "android")
        self.mac = target in ("x86_64", "arm64")
        self.base = B if self.win else 0
        self.width = 8 if self.win else 4
        self.group = 8 if self.arm else 16
        self.size = 160 if self.win else 152
        self.con = 16 if self.win else 8
        self.sock = 8 if self.win else 120
        self.port = 128 if self.win else 124
        self.ctor, self.drop, self.slow, alloc, free, tls = [
            a + self.base for a in SITES[target]
        ]
        pc = self.base + CONSTRUCTOR_CALL[target]
        if self.arm:
            assert m.rd(pc, 4) == pack(
                "<I", 0x94000000 | (((self.ctor - pc) // 4) & 0x3FFFFFF)
            )
        else:
            assert m.rd(pc, 5) == b"\xe8" + pack("<i", self.ctor - pc - 5)
        if self.win:
            self.args = m.ARGS
            self.result = x86.UC_X86_REG_RAX
            assert (
                m.method(
                    (
                        "graphwar_server_connection_handler",
                        "GraphwarServerConnectionHandler",
                    ),
                    "new",
                    0x1A0B90,
                )
                == B + 0x1A0B90
            )
            assert alloc == m.allocator_site("alloc") and free == m.allocator_site(
                "dealloc"
            )
            assert any(
                "RefCell" in s
                and "GraphwarServerConnectionHandler" in s
                and "drop_in_place" in s
                for s in m.text[self.drop]
            )
            (slot,) = [
                B + slot for _, name, slot in m.pe.imports() if name == "closesocket"
            ]
            close = m.alloc(16)
            m.wq(slot, close)
        elif self.mac:
            self.args, self.result = m.args, m.result
            field = "core::cell::RefCell<graphwarrust::graphwar_server_connection_handler::GraphwarServerConnectionHandler>"
            assert m.image.one(f"core::ptr::drop_glue::<{field}>") == self.drop
            assert m.image.one(f"<alloc::rc::Rc<{field}>>::drop_slow") == self.slow
            assert any(
                n.startswith(f"<alloc::rc::Rc<{field}>>::new_cyclic_in::")
                and m.image.one(n) == self.ctor
                for n in m.image.names
            )
            imports = subprocess.check_output(
                ["llvm-objdump", "--macho", "--indirect-symbols", "-"],
                input=m.image.data,
            ).decode()
            stubs = imports.split("(__TEXT,__stubs)")[1].split("Indirect symbols")[0]
            symbol = "_close" if self.arm else "_close$NOCANCEL"
            (close,) = [
                int(line.split()[0], 16)
                for line in stubs.splitlines()
                if line.endswith(" " + symbol)
            ]
            slot = tls
            tls = m.alloc(16)
            m.wq(slot, tls)
        else:
            self.args = [arm.UC_ARM64_REG_X0 + i for i in range(3)]
            self.result = self.args[0]
            assert m.imports[m.rq(0x8AFC58)] == "close"
            close = 0x844D30
        # Seeded RandomState uses an already initialized, isolated TLS block.
        self.tls = m.alloc(32)
        for pc, cb in (
            (tls, self.seeds),
            (close, self.close),
            (alloc, self.alloc),
            (free, self.free),
        ):
            m.uc.hook_add(UC_HOOK_CODE, cb, begin=pc, end=pc)
        self.refs = {}
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write)

    def ret(self, u, value=0):
        if self.arm:
            u.reg_write(arm.UC_ARM64_REG_PC, u.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = u.reg_read(x86.UC_X86_REG_RSP)
            u.reg_write(x86.UC_X86_REG_RIP, self.m.rq(sp))
            u.reg_write(x86.UC_X86_REG_RSP, sp + 8)
        u.reg_write(self.result, value & ((1 << 64) - 1))

    def seeds(self, u, *_):
        self.tls_calls += 1
        self.ret(u, self.tls)

    def alloc(self, u, *_):
        assert not self.root
        assert [u.reg_read(a) for a in self.args[:2]] == [self.size, 8]
        self.root = self.m.alloc(self.size)
        self.m.wr(self.root, b"\xcd" * self.size)
        self.blocks[self.root] = (self.size, 8, "root")
        self.ret(u, self.root)

    def free(self, u, *_):
        p, n, a = [u.reg_read(r) for r in self.args[:3]]
        size, align, label = self.blocks.pop(p)
        assert (n, a) == (size, align), (n, a, size, align)
        self.events.append(label)
        self.ret(u)

    def close(self, u, *_):
        fd = u.reg_read(self.args[0]) & ((1 << (self.width * 8)) - 1)
        self.events.append(("close", fd))
        self.ret(u, self.error)

    def write(self, u, op, addr, size, value, ctx):
        if self.refs and addr == self.weak:
            self.remain -= 1
            assert size == 8 and value == self.remain
            self.events.append("weak")
        if addr in self.refs:
            label, expected = self.refs[addr]
            assert size == 8 and value == expected, (label, size, value, expected)
            self.events.append(label)

    def build(self, fd, port, flag):
        # Closure fields are a listener, two borrowed scalar arguments and
        # owned Rc/Weak handles. The captured layout differs on Win64.
        m = self.m
        self.blocks = {}
        self.root = 0
        self.events = []
        self.refs = {}
        self.tls_calls = 0
        queue = m.alloc(48)
        modules = m.alloc(72)
        params = m.alloc(40)
        ph = m.alloc(8)
        fh = m.alloc(8)
        m.wq(ph, port)
        m.wq(fh, flag)
        m.wr(queue, pack("<QQ", 2, 1))
        m.wr(modules, pack("<QQ", 1, 2))
        m.wr(self.tls, pack("<QQQ", 0x1212, 0x3434, 1))
        fields = (
            (fd, ph, queue, modules, fh) if self.win else (ph, queue, modules, fh, fd)
        )
        m.wr(params, pack("<5Q", *fields))
        result = m.invoke(self.ctor, params)
        r = self.root
        assert (result[0] if self.win else result) == r != 0
        assert self.tls_calls == (1 if self.mac else 2)
        assert m.rq(self.tls) == 0x1214
        assert m.rd(r, 32) == pack("<4Q", 1, 2, 0, r)
        p = r + 24
        assert m.rd(p + self.sock, self.width) == fd.to_bytes(self.width, "little")
        assert m.rd(p + self.port, 3) == pack("<HB", port, flag)
        con = p + self.con
        for i in range(2):
            ptr = con + i * 48
            assert m.rq(ptr) != 0 and m.rd(ptr + 8, 40) == pack(
                "<5Q", 0, 0, 0, 0x1212 + i, 0x3434
            )
        assert m.rd(con + 96, 16) == pack("<QQ", queue, modules)
        return r, queue, modules

    def table(self, slot, name, stream_fds):
        # Both occupied control bytes are real bucket indices, separated by a group.
        # There are no lookups. We only exercise iteration and release.
        m = self.m
        width = (48 if self.win else 40) if name == "connections" else 8
        cap = self.group * 2
        size = cap * (width + 1) + self.group
        table = m.alloc(size)
        assert table % self.group == 0
        self.blocks[table] = (size, self.group, name)
        ctrl = table + cap * width
        m.wr(ctrl, b"\xff" * (cap + self.group))
        for i, fd in enumerate(stream_fds):
            ix = 1 + i * self.group
            m.wr(ctrl + ix, b"\x01")
            base = ctrl - (ix + 1) * width
            m.wr(base, pack("<I", i + 401))
            if name == "connections":
                m.wr(base + width - self.width, fd.to_bytes(self.width, "little"))
            else:
                m.wr(base + 4, pack("<I", i + 42))
        m.wr(ctrl + cap, m.rd(ctrl, self.group))
        m.wr(
            slot,
            pack("<4Q", ctrl, cap - 1, cap * 7 // 8 - len(stream_fds), len(stream_fds)),
        )

    def run(self, slow, mode):
        fd = 0 if mode == 0 else (0x100000000 if self.win else 0) + 107
        self.error = -1 if mode == 3 else 0
        extra = int(mode == 4)
        r, queue, modules = self.build(fd, 35246 + mode, mode % 2)
        m = self.m
        slot = r + 24 + self.con
        fds = [fd + 11, fd + 22] if mode > 1 else []
        if mode != 0:
            self.table(slot, "connections", fds)
            self.table(slot + 48, "times", fds)
        # Drop begins after the caller's strong count has reached zero.
        m.wq(r, 0)
        m.wq(r + 8, 2 + extra)
        self.refs = {queue: ("queue", 1), modules + 8: ("modules", 1)}
        self.weak = r + 8
        self.remain = 2 + extra
        before = m.rd(r + 24, self.size - 24)
        if slow:
            owner = m.alloc(8)
            m.wq(owner, r)
            m.invoke(self.slow, owner)
        else:
            m.invoke(self.drop, r + 16)
        # Compare the whole event stream, including the final implicit weak.
        expected = ["weak", ("close", fd)]
        if mode != 0:
            expected.extend(("close", s) for s in fds)
            expected.extend(("connections", "times"))
        expected.extend(("queue", "modules"))
        if slow:
            expected.append("weak")
            if not extra:
                expected.append("root")
        assert self.events == expected, (self.name, slow, mode, expected, self.events)
        assert self.remain == m.rq(r + 8) == 1 + extra - int(slow)
        assert m.rq(queue) == m.rq(modules + 8) == 1
        assert m.rd(r + 24, self.size - 24) == before
        assert set(self.blocks) == ({r} if self.remain else set())
        return len(fds) + 1


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        raise SystemExit("requires assertions")
    mac = images()
    assert set(mac) == {"x86_64", "arm64"}
    assert set(SITES) == {"windows", "android", *mac}
    for tag in SITES:
        vm = (
            WindowsMachine()
            if tag == "windows"
            else AndroidOracle()
            if tag == "android"
            else MachMachine(mac[tag])
        )
        p = Probe(tag, vm)
        closed = sum(p.run(slow, mode) for slow in (False, True) for mode in range(5))
        assert closed == 22
        offsets = (
            0,
            p.sock,
            p.con,
            p.con + 48,
            p.con + 96,
            p.con + 104,
            p.port,
            p.port + 2,
        )
        print(
            tag,
            "payload",
            p.size - 24,
            "offsets",
            offsets,
            "10 cases",
            closed,
            "close calls",
        )
    print("PASS 40 original cyclic constructors and drops, no actual sockets")


if __name__ == "__main__":
    main()
