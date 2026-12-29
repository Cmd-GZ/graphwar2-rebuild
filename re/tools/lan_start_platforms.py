"""Run the Windows/Android LAN startup chain including Rust's UDP methods.

Only the imports, TLS seed and clock are supplied by the guest harness.
The local_addr control must reach the same getsockname import being watched.
"""

import argparse
from struct import pack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn import arm64_const as arm, x86_const as x86

from lan_lifetime_oracle import EMPTY, NO_INFO, PORT, address
from module_container_oracle import AndroidOracle
from plane_state_oracle import GodotCalls
from windows_machine import WindowsMachine
from windows_pe_check import IMAGE_BASE as B


class Android(AndroidOracle):
    def _do_import(self, name):
        if name in {"socket", "bind", "setsockopt", "ioctl", "getsockname", "close"}:
            v = [self.uc.reg_read(arm.UC_ARM64_REG_X0 + i) for i in range(5)]
            return self.io(name, *v)
        if name == "__errno":
            p = super()._do_import(name)
            self.wr(p, pack("<I", 98))
            return p
        return super()._do_import(name)


class Probe:
    def __init__(self, win):
        self.win = win
        m = self.m = WindowsMachine() if win else Android()
        self.backend = m.alloc(0x270)
        self.slot = self.backend + 0x110
        m.wq(self.slot, EMPTY)
        self.log = []
        self.access = []
        self.boots = 0
        self.slot_size = 0xC8 if win else 0xC0
        self.fd = (1 << 32 if win else 0) + 37
        self.af = 23 if win else 10
        self.width = 8 if win else 4
        self.sock = self.slot + (0xA8 if win else 0xB8)
        tls = m.alloc(24)
        m.wr(tls, pack("<QQQ", 123, 456, 1))
        if win:
            owner = "graphwar_backend", "GraphwarBackend"
            lan = "graphwar_lan_broadcaster_v6", "GraphwarLanBroadcasterV6"
            self.install = m.method(owner, "start_lan_broadcaster", 0x12EE80)
            self.stop = m.method(owner, "stop_lan_broadcaster", 0x12ECA0)
            self.new = m.method(lan, "new", 0x190CB0)
            self.start = m.method(lan, "start", 0x190E50)
            m.memory_imports()
            m.hook(B + 0xE2700, lambda *_: tls)
            m.hook(B + 0x12F2D10, lambda *_: (100, 0))
            iat = {n: B + s for _, n, s in m.pe.imports()}
            for name in (
                "WSAStartup",
                "WSAGetLastError",
                "WSASocketW",
                "bind",
                "setsockopt",
                "ioctlsocket",
                "getsockname",
                "closesocket",
            ):
                stub = m.alloc(16)
                m.wq(iat[name], stub)
                m.hook(
                    stub,
                    lambda *args, n=name: self.io(
                        n, *args, m.rq(m.uc.reg_read(x86.UC_X86_REG_RSP) + 0x28)
                    ),
                )
        else:
            self.install, self.stop, self.new, self.start = (
                0x407220,
                0x407068,
                0x3DE064,
                0x3DE19C,
            )
            m.io = self.io
            g = GodotCalls(m)
            g.hook(None, 0x4D4C10, lambda: tls)

            def now():
                m.uc.reg_write(arm.UC_ARM64_REG_X1, 0)
                return 100

            g.hook(None, 0x80B0E0, now)
        m.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
            lambda u, op, pc, size, *_: self.access.append((op, pc - self.slot, size)),
            begin=self.slot,
            end=self.slot + self.slot_size - 1,
        )
        for addr, label in ((self.new, "new"), (self.start, "start")):
            m.uc.hook_add(
                UC_HOOK_CODE,
                lambda u, p, s, x: self.log.append(x),
                label,
                begin=addr,
                end=addr,
            )

    def io(self, name, a, b, c, d, e):
        m = self.m
        if name == "WSAStartup":
            self.boots += 1
            assert a & 0xFFFF == 0x202
            return 0
        if name == "WSAGetLastError":
            return 10048
        tag = {
            "WSASocketW": "socket",
            "closesocket": "close",
            "ioctlsocket": "ioctl",
        }.get(name, name)
        self.log.append(tag)
        if tag == "socket":
            assert (a, b, c) == (self.af, 2 if self.win else 0x80002, 0)
            return -1 if tag in self.fail else self.fd
        if tag == "close":
            self.log[-1] = (tag, a)
            return 0
        assert a == self.fd, (tag, a, self.fd)
        if tag == "bind":
            assert c == 28 and m.rd(b, c) == pack("<H", self.af) + pack(
                ">H", self.port
            ) + bytes(24)
        elif tag == "setsockopt":
            assert (b, c, e & 0xFFFFFFFF) == (41, 12 if self.win else 20, 20)
            assert m.rd(d, 20) == bytes.fromhex(
                "ff020000000000000000000000000001"
            ) + bytes(4)
        elif tag == "ioctl":
            assert b == (0x8004667E if self.win else 0x5421)
            assert m.rd(c, 4) == pack("<I", 1)
        else:
            assert tag == "getsockname" and m.rd(c, 4) == pack("<I", 128)
            m.wr(c, pack("<I", 28))
            m.wr(b, pack("<H", self.af) + pack(">H", 12345) + bytes(24))
        return -1 if tag in self.fail else 0

    def fd_value(self):
        return int.from_bytes(self.m.rd(self.sock, self.width), "little", signed=True)

    def query(self):
        m = self.m
        out = m.alloc(64)
        if self.win:
            m.invoke(B + 0x12F3360, out, self.sock)
        else:
            m.call(0x80B154, (self.sock,), sret=out, max_steps=10000)
        assert address(m.rd(out, 32)) == ["::", 12345, 0, 0]

    def require(self, expected, negative=False):
        assert self.log == expected, (self.fail, self.log, expected)
        if negative:
            self.access.clear()
            # Deliberately append a real address query after an otherwise valid run.
            before = self.log[:]
            self.query()
            assert self.access == [(UC_MEM_READ, self.sock - self.slot, self.width)]
            assert self.log == before + ["getsockname"]
            try:
                self.require(expected)
            except AssertionError:
                self.log.pop()
                print("rejected", before, "+ getsockname")
            else:
                raise AssertionError("accepted additional local_addr")

    def bind(self, fail, replacing):
        m = self.m
        self.fail = fail
        self.log.clear()
        self.fd += 1
        assert m.rq(self.slot) == (NO_INFO if replacing else EMPTY)
        if replacing:
            m.invoke(self.start, self.slot)
        else:
            m.invoke(self.install, self.backend, self.port)
        ok = not fail.intersection(("socket", "bind"))
        expected = ([] if replacing else ["new"]) + ["start", "socket"]
        if "socket" not in fail:
            expected.append("bind")
            if "bind" in fail:
                expected.append(("close", self.fd))
        if replacing:
            expected.append(("close", self.fd - 1))
        if ok:
            expected += ["setsockopt", "ioctl"]
        self.require(expected, ok and self.port == 0 and not fail)
        assert m.rq(self.slot) == NO_INFO and self.fd_value() == (self.fd if ok else -1)
        assert address(m.rd(self.slot + 0x58, 32)) == ["ff02::1", self.port, 0, 0]
        assert m.rd(self.slot + (0xC0 if self.win else 0xBC), 2) == pack(
            "<H", self.port
        )
        return ok, expected

    def run(self, port, fail, replacing):
        self.port = port
        m = self.m
        if replacing:
            self.bind(set(), False)
        ok, expected = self.bind(fail, replacing)
        self.log.clear()
        before = m.rd(self.slot, self.slot_size)
        self.access.clear()
        m.invoke(self.install, self.backend, port + 1)
        assert self.access == [(UC_MEM_READ, 0, 8)], self.access
        self.require([], ok and port == 0 and not fail)
        assert before == m.rd(self.slot, self.slot_size)
        m.invoke(self.stop, self.backend)
        assert (
            self.log == ([("close", self.fd)] if ok else [])
            and m.rq(self.slot) == EMPTY
        )
        print(
            "rebind" if replacing else "install",
            port,
            sorted(fail),
            expected,
            "repeat[] stop",
            self.log,
        )


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.parse_args()
    if not __debug__:
        p.error("assertions required")
    for win in (True, False):
        q = Probe(win)
        for fail in (
            set(),
            {"socket"},
            {"bind"},
            {"setsockopt"},
            {"ioctl"},
            {"setsockopt", "ioctl"},
        ):
            for port in (0, PORT):
                q.run(port, fail, False)
            q.run(PORT, fail, True)
        assert q.boots == int(win)
        print(
            "PASS",
            "Windows" if win else "Android",
            "12 installs, 6 replacements, 18 repeated starts, 2 rejected queries",
        )


if __name__ == "__main__":
    main()
