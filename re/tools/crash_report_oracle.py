#!/usr/bin/env python3
"""Run the Linux pending-report entry, worker and cleanup with synthetic data.

Intercept Godot I/O, thread creation, HTTP responses, socket and filesystem
calls in memory. No real logs are read, written, cleared or transmitted.
"""
import re
import struct

from unicorn.x86_const import (
    UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RCX as CX,
    UC_X86_REG_RDX as DX, UC_X86_REG_RSP as SP,
)

from broker_address_oracle import Directory
from linux_oracle import ROOT, fixture_mode, jsonl


class CrashReport(Directory):
    def __init__(self):
        super().__init__()
        self.hook(0x461680, self.get)
        self.hook(self.rq(0x9bbd50), self.text)
        for addr in (0x4da500, 0x4d9d60, self.rq(0x9ba768)):  # mock drops and UTC clock
            self.hook(addr, lambda _: None)
        self.hook(self.rq(0x9ba770), self.log)
        self.trace(0x4c6520, lambda *_: self.events.append("resolve"))
        self.trace(0x502700, lambda *_: self.events.append("trim"))
        self.trace(self.rq(0x9ba618), lambda *_: self.events.append("parse"))
        # FileAccess, GString conversion, globalize_path, thread handoff and drop.
        gd = self.rq(0x9ba6b0)
        self.wr(gd + 0x14f0, b"\1")
        drop = self.alloc(8)
        self.wq(gd + 0x11e0, drop)
        for pc in (drop, 0x4076e0, 0x407b20, 0x405d20, self.rq(0x9ba8b8), self.rq(0x9bab48)):
            self.hook(pc, lambda _: 0)
        self.hook(0x3eacf0, self.open)
        self.hook(self.rq(0x9bb6d0), self.read)
        self.hook(self.rq(0x9ba8e8), self.display)
        self.hook(self.rq(0x9baf20), lambda _: self.events.append("close"))
        self.hook(self.rq(0x9baa40), lambda _: 1)
        self.hook(0x39f290, self.globalize)
        self.hook(0x439850, self.spawn)
        assert self.rq(0x9bb918) == 0x438220  # 0x43af5b
        self.hook(self.rq(0x9bafd0), self.connect)
        self.hook(self.rq(0x9bc058), self.clear)
        self.hook(0x45d390, self.write_all)
        for pc, name in list(self.imports.items()):
            if name in ("close", "__xpg_strerror_r", "strlen"):
                del self.imports[pc]
                self.hook(pc, {
                    "close": self.drop_socket,
                    "__xpg_strerror_r": self.strerror,
                    "strlen": lambda u: self.rd(u.reg_read(DI), 128).index(0),
                }[name])

    def open(self, uc):
        self.events.append("open")
        self.row["file"] = self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode()
        self.row["mode"] = uc.reg_read(CX)
        self.wr(uc.reg_read(DI), struct.pack("<3Q", int(self.row["text"] is not None), 1, 1))

    def read(self, _):
        self.events.append("read")
        return 1

    def globalize(self, uc):
        self.events.append("globalize")
        assert self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode() == self.row["file"]
        return 2

    def display(self, uc):
        handle = self.rq(uc.reg_read(DI))
        raw = {1: self.row["text"], 2: self.row["path"]}[handle].encode()
        buf = self.alloc(len(raw))
        if raw:
            self.wr(buf, raw)
        self.wr(self.rq(uc.reg_read(SI)), struct.pack("<3Q", len(raw), buf, len(raw)))
        return 0

    def spawn(self, uc):
        self.events.append("spawn")
        # The seventh argument is the address of a pair of Strings and an Option<SocketAddr>.
        args = self.rq(uc.reg_read(SP) + 8)
        self.capture = self.alloc(80)
        self.wr(self.capture, self.rd(args, 80))
        rc = self.alloc(8)
        self.wq(rc, 3)
        self.wr(uc.reg_read(DI), struct.pack("<3Q", rc, rc, 0))

    def strerror(self, uc):
        assert uc.reg_read(DI) == 13 and uc.reg_read(DX) >= 18
        self.wr(uc.reg_read(SI), b"Permission denied\0")
        return 0

    def connect(self, uc):
        self.record_target(uc)
        result = (struct.pack("<QQ", 1, (13 << 32) | 2) if self.row.get("error") == "connect"
                  else struct.pack("<II", 0, 42))
        self.wr(uc.reg_read(DI), result)

    def write_all(self, uc):
        assert self.u32(uc.reg_read(DI)) == 42
        self.events.append("write")
        self.row["written"] = self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode()
        return ((13 << 32) | 2) if self.row.get("error") == "write" else 0

    def clear(self, uc):
        assert uc.reg_read(CX) == 0
        self.events.append("clear")
        self.row["cleared"] = self.rd(uc.reg_read(DI), uc.reg_read(SI)).decode()
        return ((13 << 32) | 2) if self.row.get("error") == "clear" else 0

    def drop_socket(self, uc):
        assert uc.reg_read(DI) == 42
        self.events.append("drop")
        return 0

    def log(self, uc):
        template = self.rd(uc.reg_read(DI), 45)
        line = int(re.search(rb"src/graphwar_crash_reporter.rs:(\d+) - ", template)[1])
        value = self.rq(uc.reg_read(SI) + 16)
        text = self.rd(self.rq(value + 8), self.rq(value + 16)).decode()
        self.events.append("log")
        self.row["logs"].append([line, text])

    def sample(self, body="", error=None, direct=None, text="  synthetic 错误\t\n"):
        self.capture = None
        self.events = []
        self.row = dict(body=body, text=text, path="/synthetic/例子.txt", calls=self.events, logs=[])
        if error:
            self.row["error"] = error
        option = self.alloc(32)
        if direct == "v4":
            self.row["override"] = "192.0.2.44:8081"
            self.wr(option, struct.pack("<H4BH", 0, 192, 0, 2, 44, 8081))
        elif direct == "v6":
            self.row["override"] = "[fe80::1%8]:8082"
            self.wr(option, struct.pack("<HH16sIIH", 1, 0,
                    bytes.fromhex("fe800000000000000000000000000001"), 0, 8, 8082))
        else:
            self.wr(option, b"\2\0")
        self.invoke_sparse(0x4c5fa0, option)
        if self.capture:
            self.invoke_sparse(0x438220, self.capture)
        return self.row


def main():
    write = fixture_mode(__doc__)
    e = CrashReport()
    rows = [e.sample("192.0.2.99:1111", direct=v) for v in ("v4", "v6")]
    rows.extend(e.sample(error=failure) for failure in ("get", "text"))
    for body in (
        "192.0.2.123:42970\n", " \r\t198.51.100.2:80 \n", "\u3000[2001:db8::a]:65535\u2005",
        "[fe80::c%3]:9191", "[::1]:0", "", " 127.0.0.1\n", "example.org:42970",
        "1.2.3.4:65536", "192.0.2.1:69\n198.51.100.1:80", "::1:80", "192.0.2.7:8080\x00",
    ):
        rows.append(e.sample(body))
    rows.extend(e.sample(direct="v6", error=failure) for failure in ("connect", "write", "clear"))
    rows.extend(e.sample(text=text, direct="v4") for text in (None, "", " \u3000\r\n\t", "a\0b\n"))
    jsonl(ROOT / "fixtures/crash_report_truth.jsonl", rows, write)


if __name__ == "__main__":
    main()
