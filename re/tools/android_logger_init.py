#!/usr/bin/env python3
"""Run Android 2.0.60 INode::init offline to the backend or logger unwrap.

Supply the settings object and user_args. Keep clap, address conversion and
TcpListener::bind. Replace libc socket operations, never open a real listener.
Skip tiny_http thread setup only after the emulated listen succeeds.
"""

import argparse
import struct

from unicorn import UC_HOOK_CODE, arm64_const as arm

from module_container_oracle import AndroidOracle


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Init(AndroidOracle):
    def __init__(self, argv, failures):
        super().__init__()
        self.argv = ["Graphwar II", *argv]
        self.failures = failures
        self.ports, self.addresses, self.sockets, self.out = [], [], [], bytearray()
        self.log_handle = self.key = 0
        self.error = 0
        self.fallback = False
        for pc in (
            0x3914F4,
            0x3AB2BC,
            0x399F88,
            0x45BCE0,
            0x8204A8,
            0x65130C,
            0x64DD18,
            0x81D1BC,
            0x6513C4,
            0x3AC5D4,
            0x3AC63C,
        ):
            self.uc.hook_add(UC_HOOK_CODE, self.trace, begin=pc, end=pc)

    def x(self, i):
        return self.uc.reg_read(getattr(arm, f"UC_ARM64_REG_X{i}"))

    def trace(self, cpu, pc, size, data):
        x, lr = self.x, self.x(30)
        if pc == 0x3914F4:
            require(lr == 0x399E04, "unexpected player settings call")
            self.wr(x(8), bytes(176))
            cpu.reg_write(arm.UC_ARM64_REG_PC, lr)
        elif pc == 0x3AB2BC:
            require(lr == 0x399EBC, "unexpected argv call")
            n = len(self.argv)
            data = self.alloc(n * 24)
            self.wr(x(0), struct.pack("<3Q", n, data, n))
            for i, arg in enumerate(self.argv):
                raw = arg.encode()
                p = self.alloc(len(raw))
                self.wr(p, raw)
                self.wr(data + 24 * i, struct.pack("<3Q", len(raw), p, len(raw)))
            cpu.reg_write(arm.UC_ARM64_REG_PC, lr)
        elif pc == 0x399F88:
            self.fallback = True
        elif pc == 0x45BCE0:
            require(lr == 0x39A1A8 and not self.ports, "logger constructor")
            self.ports.append(x(0))
        elif pc == 0x8204A8:
            require(lr == (0x45BEC4 if self.addresses else 0x45BDF0), "resolve")
            self.addresses.append(self.rd(self.rq(x(0) + 8), self.rq(x(0) + 16)).decode())
        elif pc == 0x65130C:
            require(lr == (0x45BF14 if self.sockets else 0x45BE54), "server call")
            require(self.rq(x(0)) == 0, "non-IP address")
        elif pc == 0x64DD18:
            require(lr == 0x65136C and x(1) == 1, "single address")
        elif pc == 0x81D1BC:
            port = int(self.addresses[-1].split(":")[-1])
            require(
                lr == 0x64DD8C and self.rd(x(0), 8) == struct.pack("<6xH", port),
                "TcpListener IPv4 address",
            )
        elif pc == 0x6513C4:
            require(self.sockets[-1][-1] == "listen" and not self.error, "bind success")
            # Preserve preceding returns and the IP-config drop epilogue.
            self.wr(x(21), bytes(136))
            cpu.reg_write(arm.UC_ARM64_REG_PC, 0x6514EC)
        elif pc == 0x3AC5D4:
            require(lr == 0x39A268 and x(0) == 0x855448 and not self.log_handle, "LocalKey::with")
            self.log_handle = x(1)
        elif pc == 0x3AC63C:
            require(x(19) == self.log_handle != 0, "logger TLS store")
            self.key = x(20)

    def _do_import(self, name):
        x = self.x
        if name == "clock_gettime":
            self.wr(x(1), bytes(16))
            return 0
        if name == "write":
            require(x(0) == 1, "unexpected write")
            self.out += self.rd(x(1), x(2))
            return x(2)
        if name == "__errno":
            ptr = super()._do_import(name)
            self.wr(ptr, struct.pack("<I", self.error))
            return ptr
        if name not in ("socket", "setsockopt", "bind", "listen", "close"):
            return super()._do_import(name)
        if name == "socket":
            require((x(0), x(1), x(2)) == (2, 0x80001, 0), "socket family and type")
            self.sockets.append([])
            self.error = 0
        else:
            require(x(0) == 17, "socket handle")
        self.sockets[-1].append(name)
        if name == "setsockopt":
            require(
                (x(1), x(2), x(4), self.rd(x(3), 4)) == (1, 2, 4, struct.pack("<I", 1)),
                "SO_REUSEADDR",
            )
        if name == "bind":
            port = int(self.addresses[-1].split(":")[-1])
            addr = b"\x02\x00" + struct.pack(">H", port) + bytes(12)
            require(x(2) == 16 and self.rd(x(1), 16) == addr, "bind sockaddr_in")
        if name == "listen":
            require(x(1) == 128, "listen backlog")
        if len(self.sockets) <= len(self.failures):
            op, errno = self.failures[len(self.sockets) - 1]
            if op == name:
                self.error = errno
                return (1 << 64) - 1
        return 17 if name == "socket" else 0

    def check(self, port):
        panic = len(self.failures) == 2
        end = 0x836D90 if panic else 0x407D08
        self.call(
            0x399DD0, [self.alloc(24)], sret=self.alloc(0x2000), max_steps=1_000_000, stop_at=end
        )
        require(self.uc.reg_read(arm.UC_ARM64_REG_PC) == end, "wrong stop")
        require(self.ports == [port], "port passed to constructor")
        require(self.fallback == ("invalid" in self.argv), "clap path")
        require(
            self.fallback == (b"src/graphwar_root_node.rs:1215 - Failed to parse" in self.out),
            "clap diagnostic",
        )
        expected = [f"0.0.0.0:{port}"] + (["0.0.0.0:0"] if self.failures else [])
        require(self.addresses == expected, "resolved strings")
        operations = ["socket", "setsockopt", "bind", "listen"]
        calls = [
            operations[: operations.index(op) + 1] + ([] if op == "socket" else ["close"])
            for op, _ in self.failures
        ]
        if not panic:
            calls.append(operations)
        require(self.sockets == calls, "unexpected calls or retry count")
        x = self.x
        if panic:
            require(x(30) == 0x45C0E4 and x(4) == 0x855450, "wrong panic call")
            path, n, line, col = struct.unpack("<QQII", self.rd(x(4), 24))
            require(
                (self.rd(path, n), line, col) == (b"src/graphwar_logger.rs", 44, 64),
                "panic::Location",
            )
            require(
                self.rd(x(0), x(1)) == b"called `Result::unwrap()` on an `Err` value", "panic text"
            )
            require(self.rq(x(2) + 8) == 0x86EC68, "boxed io::Error")
            require(self.rq(self.rq(x(2))) == ((self.failures[-1][1] << 32) | 2), "second errno")
            require(not self.key and not self.log_handle, "TLS before unwrap")
        else:
            require(x(30) == 0x39A2D0 and self.key, "backend without TLS")
            require(
                self.rq(self.key) == 0 and self.rq(self.key + 8) == self.log_handle,
                "post-store TLS",
            )
            require(
                self.rd(self.log_handle, 48) == struct.pack("<6Q", 2, 1, 0, 0, 8, 0),
                "Rc<RefCell<logger>> header and log Vec",
            )
        print(self.argv[1:], self.addresses, self.failures, "unwrap" if panic else "TLS + backend")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    for args, port in (
        ([], 46868),
        (["--logger-port", "0"], 0),
        (["--logger-port", "54321"], 54321),
        (["--logger-port", "invalid"], 46868),
    ):
        for faults in (
            [],
            [("bind", 98)],
            [("socket", 1), ("socket", 1)],
            [("bind", 98), ("socket", 1)],
            [("socket", 1), ("listen", 13)],
            [("setsockopt", 13), ("bind", 98)],
        ):
            Init(args, faults).check(port)
