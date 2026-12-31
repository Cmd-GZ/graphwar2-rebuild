"""Trace the room-name length store on Linux, stopping before the state manager."""

from argparse import ArgumentParser
from collections import Counter
from struct import pack, unpack
from unicorn import UC_MEM_READ, UC_MEM_WRITE
from desktop_history_vm import BASE, EVENT, MANAGER, images
from itch_reference import require
from remote_dispatch_vm import Dispatch

COPY = BASE + 0x6000
IN = BASE + 0x5000
LIMIT = 12


def corpus():
    yield ""
    for ch in ("A", "é", "星", "🎯"):
        for n in (1, 11, 12, 13, 20):
            yield ch * n
    for part in ("é", "中", "🚀", "a\u0301", "🚀\u200d⭐"):
        for n in (10, 11, 12):
            yield "x" * n + part + "尾巴"
    yield "A\0B𠀀纸🧪xY问题aℝ🐙"
    yield "éüñαβγ中文字🚀🎯✨XY"


class Names(Dispatch):
    def borrow(self, u, kind, p, n, v, _):
        if p == MANAGER + 16:
            self.flags.append((kind, n, v))

    def step(self, u, p, n, _):
        if p in (0x3E19CD, 0x3E19F6, 0x3E1318, 0x3E19F3, 0x3E19E8):
            self.checks.append((p, u.reg_read(self.result)))
        dst = self.called(p, n)
        if dst is None:
            return
        a, b, c = map(u.reg_read, self.args)
        if p == 0x3DF164:
            # Model successful exact-capacity storage without calling an allocator.
            require(dst == 0x461050 and b == len(self.raw) and c == 0, "copy length")
            self.sized += 1
            u.mem_write(a, pack("<3Q", 0, b, COPY if b else 1))
        elif p == 0x3DF190:
            require((a, b, c) == (COPY, IN, len(self.raw)), "input")
            self.copies += 1
            u.mem_write(a, bytes(u.mem_read(b, c)))
            u.reg_write(self.result, a)
        elif p == 0x3E1A1C:
            require(dst == self.setter, "room name setter")
            cap, ptr, size = unpack("<3Q", u.mem_read(b, 24))
            self.received = (
                a,
                cap,
                ptr,
                size,
                bytes(u.mem_read(ptr, size)) if size else b"",
            )
            u.emu_stop()
            return
        else:
            super().step(u, p, n, _)
            return
        u.reg_write(self.pc, p + n)

    def enter(self, name):
        self.guard = False
        self.side, self.tag, self.missing = "up", 22, 0
        self.flags = []
        self.lookups = []
        self.checks = []
        self.received = None
        self.sized = self.copies = 0
        self.raw = raw = name.encode()
        u = self.u
        u.mem_write(
            EVENT, pack("<4Q", 1 << 63 | 22, len(raw) + 11, IN, len(raw)) + bytes(40)
        )
        u.mem_write(IN, raw + bytes(11))
        u.mem_write(MANAGER, pack("<3Q", 2, 1, 0))
        u.emu_start(self.place(), 0, count=500)

        require(
            self.guard
            and self.lookups == [0x46C7C0]
            and self.sized == 1
            and self.copies == int(bool(raw)),
            "entry calls",
        )
        require(
            self.flags == [(UC_MEM_READ, 8, 0), (UC_MEM_WRITE, 8, -1)],
            "single state loan",
        )
        validate(name, self.checks, self.received)

    def validate_guard(self):
        # Decode both RIP-relative operands and the relocated failure slot.
        # No attempt to execute this arm with malformed UTF-8.
        u = self.u

        def ptr(at):
            return unpack("<Q", u.mem_read(at, 8))[0]

        def rel(at, op):
            require(bytes(u.mem_read(at, len(op))) == op, ("opcode", hex(at)))
            disp = unpack("<i", u.mem_read(at + len(op), 4))[0]
            return at + len(op) + 4 + disp

        start = 0x3E19CD
        require(
            bytes(u.mem_read(start, 8)) == bytes.fromhex("41807c0500bf7f21"),
            "continuation byte check",
        )
        message = rel(0x3E19D5, b"\x48\x8d\x3d")
        site = rel(0x3E19DC, b"\x48\x8d\x15")
        failure = rel(0x3E19E8, b"\xff\x15")
        require(
            self.loc[site] == (305, 23) and ptr(failure) == 0x925660,
            "character boundary assertion",
        )
        require(
            bytes(u.mem_read(message, 48))
            == b"assertion failed: self.is_char_boundary(new_len)",
            "assertion text",
        )
        require(
            bytes(u.mem_read(0x3E19F6, 5)) == bytes.fromhex("4889442418"),
            "length store",
        )
        self.setter = ptr(rel(0x3E1A1C, b"\xff\x15"))
        require(self.setter == 0x478010, "setter")


def validate(name, checks, received):
    raw = name.encode()
    data = name[:LIMIT].encode()
    expected = (MANAGER + 24, len(raw), COPY if raw else 1, len(data), data)
    require(received == expected, ("prefix, owner and storage", name, received))
    require(
        len(checks) == 2 and checks[-1] == (0x3E19F6, len(data)),
        ("length store", name, checks),
    )
    if len(name) > LIMIT:
        require(checks[0] == (0x3E19CD, len(data)), ("boundary", name))
    elif raw:
        require(checks[0] == (0x3E19F3, COPY + len(raw)), ("exhausted", name))
    else:
        require(checks[0][0] == 0x3E1318, "empty")


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    for img in images():
        if img.tag != "l60":
            continue
        d = Names(img)
        try:
            d.validate_guard()
            counts = Counter()
            inputs = list(corpus())
            require(len(set(inputs)) == len(inputs) == 38, "room name corpus")
            for name in inputs:
                d.enter(name)
                counts[d.checks[0][0]] += 1
            require(
                counts == Counter({0x3E1318: 1, 0x3E19F3: 12, 0x3E19CD: 25}),
                "input branches",
            )
            print(
                "PASS Linux room name inputs",
                sum(counts.values()),
                "empty",
                counts[0x3E1318],
                "short",
                counts[0x3E19F3],
                "truncated",
                counts[0x3E19CD],
            )
        finally:
            d.close()
        return
    raise ValueError("missing Linux target")


if __name__ == "__main__":
    main()
