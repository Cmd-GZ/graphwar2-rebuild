#!/usr/bin/env python3
"""Probe the Windows room-list client's poll, including the arguments of _print.

Only local PE images are read. Run process, framing, decoding, displays and drops
in Unicorn. Script two std TCP boundaries, the UTC clock and allocator. Redirect
_print to the same image's format_inner to inspect the formatted line. This tests
the stdout call, not a console, OS networking, or the host directory loop.
"""

import argparse
import hashlib
import struct
from pathlib import Path

from stream_buffer_oracle import STAMP, frame
from unicorn import UC_HOOK_CODE
from unicorn import x86_const as x
from windows_broker_oracle import failure, version
from windows_machine import WindowsMachine
from windows_pe_check import DEFAULT_DLL, load_dll

CLIENT = "35ServerBrokerRequestConnectionClient7process"
BODY = b"Failed to read tcp_stream. "
LABEL = b"] src/server_broker_request_connection.rs:100 - "
DATE = b"[2025-01-01 00:00:00 UTC"
HIGH = 1 << 63
MAX = 2**64 - 1
RESET = b"connection reset"
LOST = b"Connection Lost"
LARGE = b"Message too large"
CASES = {
    # Each tuple is (retained suffix, terminal operations, error text or None).
    "partial-header": (b"\0", (1,), None),
    "partial-frame": (b"\0\x04ab", (2, 4), None),
    "wait": (b"", ("WouldBlock",), None),
    "body-wait": (b"\0\x04abcd", (2, "WouldBlock"), None),
    "read-wait": (b"\0\x04abcd", (2, 6, "WouldBlock"), None),
    "reset": (b"", ("ConnectionReset",), RESET),
    "body-reset": (b"\0\x04abcd", (2, "ConnectionReset"), RESET),
    "read-reset": (b"\0\x04abcd", (2, 6, "ConnectionReset"), RESET),
    "eof": (b"", (0,), LOST),
    "too-large": (b"\x10\x01", (2,), LARGE),
}


def literal(data):
    return bytes([len(data)]) + data


class Trace(WindowsMachine):
    def specimen(self):
        return load_dll(self.path or DEFAULT_DLL, self.path is None)

    def locate(self, *parts):
        [pc] = [pc for pc in self.text if self.matches(pc, *parts)]
        return pc

    def matches(self, pc, *parts):
        return any(all(p in name for p in parts) for name in self.text.get(pc, ()))

    def watch(self, pc, callback):
        def shim(uc, *_):
            callback(*(uc.reg_read(r) for r in self.ARGS))

        self.uc.hook_add(UC_HOOK_CODE, shim, begin=pc, end=pc)

    def __init__(self, path):
        self.path = path
        super().__init__()
        self.base = self.pe.image_base
        self.process = self.locate("graphwarrust" if path is None else "gw2_rebuild", CLIENT)
        self.print = self.locate("5stdio6__print")
        self.fmt = self.locate("3fmt6format12format_inner")
        self.now = self.locate("3Utc3now")
        self.peek = self.locate("_RNvMNtNt", "3std3net", "9TcpStream4peek")
        self.recv = self.locate("_RNvMNtNt", "3std3net", "9UdpSocket4recv")
        # TcpStream::read shares an entry with UdpSocket::recv in these DLLs.
        assert self.matches(self.recv, "3std3net3tcp", "9TcpStream", "4Read4read")
        self.read = self.locate("22graphwar_stream_buffer", "20GraphwarStreamBuffer10read_event")
        self.decode = self.locate("13GraphwarEvent11deserialize")
        if path is None:
            assert [pc - self.base for pc in (self.process, self.read, self.now, self.fmt, self.print)] == [
                0x1AB170,
                0xE7860,
                0x48B850,
                0x1352E60,
                0x1313150,
            ]
        # 1.96 used the sign bit for None(Vec) and 24-byte custom errors.
        # 1.99 uses u64::MAX and a 40-byte CustomOwner-backed representation.
        self.custom = any(self.matches(pc, "11CustomOwner", "4Drop4drop") for pc in self.text)
        self.watch(self.locate("___rust_dealloc"), self.release)
        self.heap = self.memory_imports()
        self.hook(self.peek, lambda *a: self.poll("peek", *a))
        self.hook(self.recv, lambda *a: self.poll("read", *a))
        self.hook(self.now, self.clock)
        self.watch(self.print, self.output)
        self.watch(self.fmt, self.format)
        self.watch(self.read, self.reading)
        self.watch(self.decode, self.decoding)
        self.conn = self.alloc(56)
        self.wq(self.conn + 32, 71)
        self.dest = self.alloc(24)
        self.line = self.alloc(24)

    def decoding(self, *_):
        self.decoded += 1

    def reading(self, out, sock, *_):
        assert sock == self.conn + 32
        self.reads += 1
        self.read_slot = out

    def poll(self, op, sock, buf, want, *_):
        assert sock == self.conn + 32 and self.rq(sock) == 71
        expected_op, expected_size, answer = self.ops.pop(0)
        assert (op, want) == (expected_op, expected_size)
        if isinstance(answer, str):
            return 1, failure(answer)
        data = self.wire[:want]
        assert len(data) == answer
        if op == "read":
            self.wire = self.wire[len(data) :]
        if data:
            self.wr(buf, data)
        return 0, len(data)

    def string(self, ptr):
        cap, buf, size = struct.unpack("<3Q", self.rd(ptr, 24))
        assert 0 < size <= cap <= 4096 and self.heap[buf] == (cap, 1)
        return buf, self.rd(buf, size)

    def event_slots(self, buf):
        """Check initialized VersionInfo payloads and record their owned pointers."""
        if not self.n:
            assert buf == 8
            return []
        assert self.heap[buf] == (self.capacity * 72, 8)
        owned = []
        for i in range(self.n):
            event = buf + i * 72
            assert self.rq(event) == HIGH + 65
            for offset, field in ((8, b"2.0.60"), (32, f"sample{i}".encode())):
                ptr, data = self.string(event + offset)
                assert data == field
                owned.append(ptr)
        return owned + [buf]

    def clock(self, dst, *_):
        self.trace.append("UTC")
        self.wr(dst, STAMP)
        self.stamp = dst
        self.err = self.rq(self.read_slot + 8)
        self.owned = []
        if self.reason == RESET:
            assert self.err == failure("ConnectionReset")
        else:
            box = self.err - 1
            assert self.heap[box] == ((40 if self.custom else 24), 8)
            desc = self.rq(box)
            assert self.heap[desc] == (24, 8)
            payload, content = self.string(desc)
            assert content == self.reason
            self.owned.extend((payload, desc, box))
        if self.n:
            [buf] = [ptr for ptr, pair in self.heap.items() if pair == (72 * self.capacity, 8)]
            self.owned.extend(self.event_slots(buf))
        assert set(self.owned) == self.heap.keys()
        return dst

    def format(self, dst, fmt, args, *_):
        if dst == self.line:  # the deliberate _print replacement
            return
        self.trace.append("inner")
        template = literal(BODY) + b"\xc0\0"
        assert self.rd(fmt, len(template)) == template
        assert self.rq(self.rq(args)) == self.err
        assert self.matches(self.rq(args + 8), "2io5error", "5Error", "7Display3fmt")

    def output(self, fmt, args, *_):
        t, utc, msg, display = struct.unpack("<4Q", self.rd(args, 32))
        assert t == self.stamp and self.rd(t, 12) == STAMP
        assert self.matches(utc, "DateTime", "Display")
        if "inner" in self.trace:
            assert self.matches(display, "6String", "7Display3fmt")
            buf, data = self.string(msg)
            assert data == BODY + self.reason and self.heap[buf] == (2 * len(BODY), 1)
            self.owned.insert(0, buf)
            label = LABEL
        else:
            assert self.matches(display, "2io5error", "5Error", "7Display3fmt")
            assert self.rq(msg) == self.err
            label = LABEL + BODY
        template = b"\x01[\xc0" + literal(label) + b"\xc0\x01\n\0"
        assert self.rd(fmt, len(template)) == template
        assert self.heap.keys() == set(self.owned)
        self.trace.append("print")
        # _print(fmt, args) -> format_inner(line, fmt, args), preserving its return address.
        for reg, value in zip(self.ARGS, (self.line, fmt, args)):
            self.uc.reg_write(reg, value)
        self.uc.reg_write(x.UC_X86_REG_RIP, self.fmt)

    def release(self, ptr, cap, align, *_):
        if self.trace:
            assert self.trace[-1] == "print"
            expected = self.owned.pop(0)
            assert ptr == expected and self.heap[ptr] == (cap, align)

    def run(self, n, case, borrowed):
        suffix, terminal, self.reason = CASES[case]
        self.trace = []
        self.reads = self.decoded = 0
        self.n = n
        self.capacity = 0 if not n else 4 if n <= 4 else 8
        # Prior outputs belong to the caller; this bump allocator never reuses them.
        self.heap.clear()
        self.wr(self.line, bytes(24))
        self.wr(self.dest, b"\xa5" * 24)
        packets = [frame(version(f"sample{i}").encode()) for i in range(n)]
        self.wire = b"".join(packets) + suffix
        self.ops = []
        for data in packets:
            self.ops.extend(
                (("peek", 2, 2), ("peek", len(data), len(data)), ("read", len(data), len(data)))
            )
        self.ops.extend(zip(("peek", "peek", "read"), (2, 6, 6), terminal))
        addr, _ = self.invoke(self.process, self.dest, self.conn)
        assert addr == self.dest and self.reads == n + 1 and self.decoded == n
        assert not self.ops and self.wire == suffix
        if self.reason is None:
            assert not self.trace and not self.rq(self.line)
            cap, buf, length = struct.unpack("<3Q", self.rd(self.dest, 24))
            assert (cap, length) == (self.capacity, self.n)
            assert self.heap.keys() == set(self.event_slots(buf))
            return b""
        assert self.rq(self.dest) == (MAX if self.custom else HIGH)
        ptr, text = self.string(self.line)
        assert self.heap.keys() == {ptr} and not self.owned
        assert text == DATE + LABEL + BODY + self.reason + b"\n"
        expected = ["UTC", "print"] if borrowed else ["UTC", "inner", "print"]
        assert self.trace == expected, (case, self.trace, expected)
        return text


def run(path, borrowed=False):
    m = Trace(path)
    text = [m.run(n, case, borrowed) for n in (0, 2, 5) for case in CASES]
    print(
        f"SHA256={m.pe.sha256} Client::process={m.process - m.base:#x}"
        f" ABI={'CustomOwner' if m.custom else 'legacy'} msg={'borrowed' if borrowed else 'owned'}"
        f" cases={len(text)} logs={sum(map(bool, text))}"
        f" lines_sha256={hashlib.sha256(b''.join(text)).hexdigest()}"
    )
    return text


def main():
    if not __debug__:
        raise SystemExit("run without -O")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument("--negative-player", type=Path, action="append", default=[])
    args = ap.parse_args()
    truth = run(None)
    for path in args.player:
        assert run(path) == truth
    for path in args.negative_player:
        assert run(path, True) == truth


if __name__ == "__main__":
    main()
