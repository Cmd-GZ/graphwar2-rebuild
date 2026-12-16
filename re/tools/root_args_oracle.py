#!/usr/bin/env python3
"""Run both Linux argument passes, including clap, address parsing and error rendering.

Install synthetic process argv, collect stdout in memory, stop before creating
the logger. No exit, network, filesystem, environment or clock calls reach the host.
"""
import ipaddress
import struct

from unicorn.x86_const import (
    UC_X86_REG_RBP as BP, UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI,
    UC_X86_REG_RDX as DX, UC_X86_REG_RIP as IP, UC_X86_REG_RSP as SP,
)

from linux_oracle import LinuxOracle, ROOT, emu, fixture_mode, jsonl

OUT = ROOT / "fixtures/root_args_truth.jsonl"
ERROR = 0x8000000000000001
CASES = {
    "no_separator": ["--server-port=1", "--version"],
    "defaults": ["--"],
    "both_forms": ["--headless", "--", "--broker-address=127.2.3.4:4321",
                   "--server-port", "42", "--broadcast-port=23", "--logger-port", "100",
                   "--crash-report-address=[::1]:3333"],
    "reverse": ["--", "--broker-address", "[fe80::1%8]:9090", "--server-port=0",
                "--logger-port=65535", "--broadcast-port=0", "--crash-report-address=127.2.3.4:4321"],
    "bad_addresses": ["--", "--broker-address=example.invalid:80", "--crash-report-address=::1",
                      "--server-port=65535", "--logger-port=4"],
    "empty": ["--", "--broker-address=", "--crash-report-address=", "--broadcast-port=42"],
    "whitespace": ["--", "--broker-address= 127.0.0.1:80 ", "--crash-report-address=[::]:0"],
    "bad_port": ["--", "--logger-port=5", "--broker-address=127.0.0.1:17", "--server-port=65536"],
    "negative": ["--", "--broadcast-port", "-1"],
    "missing": ["--", "--logger-port"],
    "repeated": ["--", "--server-port=2", "--broadcast-port=8", "--broadcast-port=7"],
    "aliases": ["--", "--server_port=33", "--logger_port=50", "--broadcast_port", "7",
                "--broker_address=127.0.0.1:8080", "--crash_report_address", "[::1]:9"],
    "mixed_repeat": ["--", "--server-port=42", "--server_port=43"],
    "unknown": ["--", "--server-port=33", "--wat"],
    "suggestion": ["--", "--server-por=42"],
    "short_prefix": ["--", "--log=1"],
    "second_separator": ["--", "--", "--help"],
    "help": ["--", "--help"],
    "short_help": ["--", "-h"],
    "version": ["--", "--version"],
    "short_version": ["--", "-V"],
    "bad_before_help": ["--", "--logger-port=oops", "--help"],
    "help_before_bad": ["--", "--help", "--bogus"],
}


def raw_args(vm, ptr, *, mac=False):
    """Read initialized fields only, before Root tries either SocketAddr."""
    empty = (1 << 64) - 1 if mac else 1 << 63
    error = empty - 1 if mac else ERROR
    if vm.rq(ptr) == error:
        return vm.rd(vm.rq(ptr + 8) + 0xdd, 1)[0], None

    def string(offset):
        cap, p, n = struct.unpack("<3Q", vm.rd(ptr + offset, 24))
        if cap == empty:
            return None
        assert n <= cap < 4096
        return vm.rd(p, n).decode() if n else ""

    has_port, server, broadcast, logger = struct.unpack("<4H", vm.rd(ptr + 48, 8))
    assert has_port in (0, 1)
    return None, dict(broker_address=string(0), crash_report_address=string(24),
                      server_port=server if has_port else None,
                      broadcast_port=broadcast, logger_port=logger)


class EarlyExit(Exception):
    """The guest called _exit."""


class Arguments(LinuxOracle):
    def __init__(self, argv):
        super().__init__()
        self.row = {"argv": argv, "stdout": "", "exit": None, "logs": []}
        self.flushed = False
        vector = self.alloc((len(argv) + 1) * 8)
        for i, value in enumerate(argv):
            raw = value.encode() + b"\0"
            ptr = self.alloc(len(raw))
            self.wr(ptr, raw)
            self.wq(vector + 8 * i, ptr)
        self.wq(vector + len(argv) * 8, 0)
        # std::env::args -> 0x905790 reads argc/argv from this pair.
        self.wq(0x9c39a0, len(argv))
        self.wq(0x9c39a8, vector)
        hooks = {"strlen": self.strlen, "getenv": self.getenv, "isatty": lambda _: 0,
                 "write": self.write, "fflush": self.flush, "_exit": self.exit}
        for pc, name in list(self.imports.items()):
            if name in hooks:
                del self.imports[pc]
                self.hook(pc, hooks[name])
        self.trace(0x3b52ae, self.arguments)
        self.trace(0x3b52bb, self.parsed)
        self.hook(self.rq(0x9ba768), lambda _: None)  # clock, unused by log capture
        self.hook(self.rq(0x9ba770), self.log)
        self.trace(0x3a27c6, self.before_logger)

    def strlen(self, uc):
        p = uc.reg_read(DI)
        for i in range(1024):
            if self.rd(p + i, 1) == b"\0":
                return i
        raise ValueError("unterminated argument")

    def getenv(self, uc):
        name = self.rd(uc.reg_read(DI), self.strlen(uc))
        assert name in (b"CLICOLOR", b"NO_COLOR", b"CLICOLOR_FORCE"), name
        return 0

    def write(self, uc):
        assert uc.reg_read(DI) == 1
        n = uc.reg_read(DX)
        self.row["stdout"] += self.rd(uc.reg_read(SI), n).decode()
        return n

    def flush(self, uc):
        assert uc.reg_read(DI) == 0
        self.flushed = True
        return 0

    def exit(self, uc):
        assert self.flushed
        self.row["exit"] = uc.reg_read(DI)
        raise EarlyExit

    def arg_string(self, p):
        return self.rd(self.rq(p + 8), self.rq(p + 16)).decode()

    def arguments(self, uc, _):
        p = uc.reg_read(SP) + 8
        self.row["user_args"] = [self.arg_string(self.rq(p + 8) + i * 24) for i in range(self.rq(p + 16))]

    def parsed(self, uc, _):
        p = uc.reg_read(SP) + 0x20
        self.row["kind"], self.row["raw_args"] = raw_args(self, p)

    def log(self, uc):
        assert uc.reg_read(DI) in (0x1b327d, 0x1a6afd, 0x1aa186)
        # Second formatting argument after the UTC clock, already formatted by the guest.
        self.row["logs"].append(self.arg_string(self.rq(uc.reg_read(SI) + 16)))

    def socket(self, tag, p):
        if tag == 2:
            return None
        if tag == 0:
            ip = ipaddress.IPv4Address(self.rd(p, 4))
            return f"{ip}:{self.u16(p + 4)}"
        assert tag == 1
        ip = ipaddress.IPv6Address(self.rd(p + 2, 16))
        scope = self.u32(p + 22)
        suffix = f"%{scope}" if scope else ""
        return f"[{ip}{suffix}]:{self.u16(p + 26)}"

    def u16(self, p):
        return struct.unpack("<H", self.rd(p, 2))[0]

    def before_logger(self, uc, _):
        self.capture_config(uc)
        uc.reg_write(IP, 0xdeadbeef)
        uc.emu_stop()

    def capture_config(self, uc):
        sp = uc.reg_read(SP)
        assert self.u16(sp + 0xd0) in (0, 1)
        self.row["config"] = {
            "broker_address": self.socket(self.u16(sp + 12), sp + 0x80),
            "broadcast_port": self.u16(sp + 14),
            "logger_port": uc.reg_read(BP) & 0xffff,
            "server_port": self.u16(sp + 0xd2) if self.u16(sp + 0xd0) else None,
            "crash_report_address": self.socket(self.u16(sp + 10), sp + 0xe0),
        }

    def run(self):
        try:
            self.invoke_sparse(0x3b5290)
        except EarlyExit:
            assert self.row["exit"] == 0 and self.row["stdout"]
        else:
            # Mid-function, rsp is aligned as it would be after the caller's prologue.
            self.invoke_sparse(0x3a2396, stack=emu.STACK + emu.STACK_SZ - 0x10000)
            assert "config" in self.row and not self.row["stdout"]
        return self.row


if __name__ == "__main__":
    write = fixture_mode(__doc__)
    rows = [dict(case=key, **Arguments(["Graphwar.x86_64", *args]).run())
            for key, args in CASES.items()]
    jsonl(OUT, rows, write)
