"""Test a synthetic IPv4 parser argument and the missing-descriptor write on rebind.

Keep all guest code, including the parser and Rust socket methods, intact.
Only the ARM and PE instructions run. All socket calls are guest substitutes.
"""

import argparse
from struct import pack

from lan_start_platforms import (
    B,
    PORT,
    Probe,
    UC_HOOK_CODE,
    UC_HOOK_MEM_WRITE,
    arm,
    x86,
)
from linux_oracle import _require as check


class Monitor(Probe):
    def __init__(self, win):
        super().__init__(win)
        self.literal = self.m.alloc(7)
        self.m.wr(self.literal, b"0.0.0.0")
        self.site = B + 0x190E6F if win else 0x3DE1C4
        self.args = (
            (x86.UC_X86_REG_RDX, x86.UC_X86_REG_R8)
            if win
            else (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1)
        )
        self.ip = x86.UC_X86_REG_RIP if win else arm.UC_ARM64_REG_PC
        self.m.uc.hook_add(UC_HOOK_CODE, self.parse, begin=self.site, end=self.site)
        self.m.uc.hook_add(
            UC_HOOK_MEM_WRITE,
            self.write,
            begin=self.sock,
            end=self.sock + self.width - 1,
        )
        self.force = False
        self.history = []
        self.writers = set()
        self.pending = False

    def parse(self, u, *_):
        p, n = self.args
        check(
            u.reg_read(n) == 2 and self.m.rd(u.reg_read(p), 2) == b"::",
            "original IPv6 literal",
        )
        self.history.append("parse")
        if self.force:
            u.reg_write(p, self.literal)
            u.reg_write(n, 7)

    def io(self, name, a, b, c, d, e):
        self.history.append(name)
        if self.force and name in {"socket", "WSASocketW", "bind"}:
            self.log.append("bind" if name == "bind" else "socket")
            if name == "bind":
                check(a == self.fd and c == 16, "IPv4 sockaddr length")
                check(
                    self.m.rd(b, c) == b"\x02\0" + pack(">H", self.port) + bytes(12),
                    "IPv4 sockaddr",
                )
                return -1 if "bind" in self.fail else 0
            check((a, b, c) == (2, 2 if self.win else 0x80002, 0), "IPv4 socket")
            return -1 if "socket" in self.fail else self.fd
        return super().io(name, a, b, c, d, e)

    def write(self, u, _op, pc, size, value, _):
        if not self.pending:
            return
        check(pc == self.sock and size == self.width)
        self.writers.add(u.reg_read(self.ip) - (B if self.win else 0))
        self.history.append(("write", value & ((1 << (8 * size)) - 1)))

    def once(self, forced, fail):
        self.port = PORT
        self.force = False
        self.bind(set(), False)
        self.history.clear()
        self.force = forced
        self.pending = True
        ok, _ = self.bind(fail, True)
        self.pending = False
        value = self.fd if ok else (1 << (8 * self.width)) - 1
        expect = ["parse", "WSASocketW" if self.win else "socket"]
        if "socket" not in fail:
            expect.append("bind")
        close = "closesocket" if self.win else "close"
        expect += [close] * (1 + int("bind" in fail))
        expect.append(("write", value))
        if ok:
            expect.extend(["setsockopt", "ioctlsocket" if self.win else "ioctl"])
        actions = [
            i for i in self.history if i not in ("WSAStartup", "WSAGetLastError")
        ]
        check(actions == expect, (forced, fail, actions, expect))
        if not fail:
            print("V4 substituted" if forced else "V6 literal", actions)
        self.m.invoke(self.stop, self.backend)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.parse_args()
    if not __debug__:
        p.error("run without -O")
    for win in (True, False):
        m = Monitor(win)
        n = 0
        for force in (False, True):
            for fail in (
                set(),
                {"socket"},
                {"bind"},
                {"setsockopt"},
                {"ioctl"},
                {"setsockopt", "ioctl"},
            ):
                m.once(force, fail)
                n += 1
        check(m.writers == ({0x190F32} if win else {0x3DE278}), m.writers)
        print(
            "Windows" if win else "Android",
            n,
            "rebind cases, store sites",
            sorted(map(hex, m.writers)),
        )


if __name__ == "__main__":
    main()
