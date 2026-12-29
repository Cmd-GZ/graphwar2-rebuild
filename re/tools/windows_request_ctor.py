#!/usr/bin/env python3
"""Observe the Windows directory request constructor on local 2.0.50 and 2.0.60.

No listener, game process or OS unwinder. The caller, constructor, ID source,
maps and vectors run in Unicorn. Use the PE exception tables for synthetic
cleanup transfers and stop before the outer _Unwind_Resume.
"""

import argparse
import gc
import struct

from linux_oracle import _require as check
from stream_buffer_oracle import STAMP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import x86_const as x
from v3_gap_b6_backend_drop import parse_lsda
from windows_broker_oracle import FD, HANDLER, NEXT_ID, PORT, B, Peer, failure
from windows_request_common import RequestBroker

SERVER = ("server_broker_request_connection", "ServerBrokerRequestConnectionServer")
FIRST, SECOND = 0x0102030405060711, 0x0203040506070812
START, TOKEN = 0xFFFFFFFE, 0x8675309
ERROR = failure("ConnectionReset")
EXPECTED = b"src/server_broker_request_connection.rs", 18, 42
HANDLER_LOCATION = b"src/server_broker_room_request_handler.rs", 64, 27


def landing_pads(vm, old):
    [section] = [s for s in vm.pe.sections if s["name"] == ".pdata"]
    raw = vm.pe.read(section["vaddr"], section["vsize"])
    frames = {a: (b, u) for a, b, u in struct.iter_unpack("<III", raw)}
    result = {}

    def add(start, stop, sites):
        end, u = frames[start]
        check(end == stop and vm.pe.read(u, 1) == b"\x19", "unwind frame")
        handler = u + 4 + 4 * ((vm.pe.read(u + 2, 1)[0] + 1) // 2)
        [rva] = struct.unpack("<I", vm.pe.read(handler, 4))
        check(any("rust_eh_personality" in n for n in vm.text[B + rva]), "personality")
        t = handler + 4
        rows = parse_lsda(vm.pe.read(t, 512), start, t)
        for site, (callee, pad) in sites.items():
            op, disp = struct.unpack("<Bi", vm.pe.read(site, 5))
            check(op == 0xE8 and site + 5 + disp == callee, ("call", hex(site)))
            [row] = [(c, d) for a, b, c, d in rows if a <= site < b]
            check(row == (pad, 0), ("cleanup", hex(site), row))
            result[site] = row[0]

    if old:
        add(
            0x854E0,
            0x857B1,
            {
                0x855AF: (0x461F50, 0x85775),
                0x855FA: (0x13CFD10, 0x85775),
                0x85645: (0x13CFD10, 0x85775),
                0x85662: (0xDA1E0, 0x85787),
                0x85678: (0x66E40, 0x85787),
                0x85753: (0x1423270, 0x8575C),
            },
        )
        add(
            0xDA1E0,
            0xDA29E,
            {
                0xDA1FC: (0x13D3090, 0xDA285),
                0xDA206: (0x13DA080, 0xDA25F),
                0xDA258: (0x1423840, 0xDA26C),
            },
        )
    else:
        add(
            0x1AB660,
            0x1AB998,
            {
                0x1AB716: (0x48B850, 0x1AB936),
                0x1AB747: (0x1352E60, 0x1AB936),
                0x1AB78E: (0x1313150, 0x1AB908),
                0x1AB7CD: (0x12F36A0, 0x1AB92D),
                0x1AB7DB: (0x12F2D10, 0x1AB906),
                0x1AB815: (0xF0D00, 0x1AB931),
                0x1AB8CA: (0x135F6D0, 0x1AB954),
                0x1AB8FD: (0x135FA40, 0x1AB93B),
            },
        )
    return result


def ticks(fd):
    return (0x1234567890000 + fd % 256, 123456000 + fd % 256)


def addr(fd):
    n = fd % 256
    # Nonzero sentinels reveal full slot copies. Padding has no semantic value.
    if fd == FIRST:
        return struct.pack("<H4sH", 0, bytes([192, 0, 2, n]), 41000 + n) + bytes([0x5D]) * 24
    return struct.pack(
        "<HH16sIIHH",
        1,
        0x5757,
        bytes(range(n, n + 16)),
        n * 31,
        n * 7,
        41000 + n,
        0x7D7D,
    )


def fields(fd):
    return addr(fd) + struct.pack("<QQI", fd, *ticks(fd))


class Resumed(Exception):
    pass


class Constructor(RequestBroker):
    def __init__(self, old):
        self.old, self.case, self.current = old, "", None
        self.ids, self.events = [], []
        self.buffer = self.freeing = None
        super().__init__(old)
        vm = self.vm
        self.blocks = self.platform.allocations
        if old:
            self.obj = vm.alloc(144)
            vm.invoke(vm.method(HANDLER, "new", 0x84FE0), self.obj, PORT)
            vm.method(SERVER, "new", 0xDA1E0)
        else:
            self.obj = self.initialize(HANDLER, 0x1ABF30, PORT)
            check(
                not any(
                    "35ServerBrokerRequestConnectionServer3new17h" in s
                    for ns in vm.text.values()
                    for s in ns
                ),
                "unexpected standalone name",
            )
        check(self.settings == [FD] and vm.rq(self.obj) == FD, "listener setup")
        self.entry = vm.method(HANDLER, "accept_connections", 0x854E0 if old else 0x1AB660)
        self.counter = B + 0x157C000 if old else NEXT_ID
        check(self.u32(self.counter) == 1, "initial ID")
        self.pads = landing_pads(vm, old)
        for pc, needle in (
            (0x13D3090 if old else 0x12F36A0, "9TcpStream15set_nonblocking"),
            (0x13DA080 if old else 0x12F2D10, "7Instant3now"),
            (0x1423840 if old else 0x135F6D0, "13unwrap_failed"),
            (0x1439224 if old else 0x1373E18, "closesocket"),
            (0x1439AC0 if old else 0x13746C0, "_Unwind_Resume"),
        ):
            check(
                any(needle in name for name in vm.text[B + pc]),
                ("missing symbol", needle),
            )
        self.out = vm.alloc(32)
        for start, end in [(0x854E0, 0x857B1), (0xDA1E0, 0xDA29E)] if old else [(0x1AB660, 0x1AB998)]:
            vm.uc.hook_add(UC_HOOK_CODE, self.record, begin=B + start, end=B + end - 1)
        vm.uc.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=vm.SP - 0x300, end=vm.SP - 1)

    def accept(self, out, listener, *_):
        self.current = self.accepts[0] if self.accepts else None
        if self.case == "accept-error" and self.current is None:
            self.vm.wq(out, ERROR)
            self.vm.wr(out + 8, b"\x02\x00")
            self.events.append("accept-error")
            return out
        if self.current:
            # Model key reuse without pretending we observed a full wrap in the game.
            if self.case == "reuse" and self.current == SECOND:
                self.vm.wr(self.counter, struct.pack("<I", START))
            self.events.append("accept")
        return super().accept(out, listener)

    def nonblocking(self, stream, flag, *_):
        result = super().nonblocking(stream, flag)
        if self.current is not None:
            check(self.vm.rq(stream) == self.current, "wrong stream")
            check(
                self.u32(self.counter) == (self.ids[-1] + 1) % (1 << 32),
                "id not consumed",
            )
            self.events.append("nonblock")
            self.time = ticks(self.current)
            if self.case == "set-error" and self.current == SECOND:
                return ERROR
        return result

    def close(self, handle, *_):
        check(handle in (FIRST, SECOND), "unexpected handle")
        check(self.buffer is None or self.buffer[0] not in self.blocks, "log buffer alive")
        self.events.append("close-first" if handle == FIRST else "close-second")
        return super().close(handle)

    def location(self, ptr):
        name, length, line, col = struct.unpack("<QQII", self.vm.rd(ptr, 24))
        return self.vm.rd(name, length), line, col

    def store(self, uc, access, at, size, value, _):
        pc = uc.reg_read(x.UC_X86_REG_RIP) - B
        if (self.old and 0xDA20B <= pc <= 0xDA221) or (not self.old and 0x1AB7E0 <= pc <= 0x1AB804):
            self.writes.append((at - self.record_ptr, size))

    def message(self, p, a, b):
        """Check the prefix, the argument types and ownership of the address message."""
        vm = self.vm
        label = b"] src/server_broker_room_request_handler.rs:72 - "
        if self.old:
            pieces, n, args, count = struct.unpack("<4Q", vm.rd(a, 32))
            check((n, count) == (2, 1), "old format argument counts")
            parts = [vm.rd(q, len_) for q, len_ in struct.iter_unpack("<QQ", vm.rd(pieces, 32))]
            if p == 0x855FA:
                check(parts == [b"[", label], "old prefix")
                check(vm.rd(vm.rq(args), 12) == STAMP, "utc")
            else:
                check(parts == [b"New connection from ", b".\n"], "old message")
                check(vm.rd(vm.rq(args), 32) == addr(self.current), "address argument")
            return
        template = b"\x01[\xc0" + bytes([len(label)]) + label + b"\xc0\x01\n\x00"
        check(vm.rd(a, len(template)) == template, "print template")
        clock, fmt_utc, msg, fmt_str = struct.unpack("<4Q", vm.rd(b, 32))
        check(vm.rd(clock, 12) == STAMP and fmt_utc == B + 0x128EB0, "utc")
        check(
            fmt_str == B + 0x1A67D0 and any("6String" in n and "7Display" in n for n in vm.text[fmt_str]),
            "owned message",
        )
        text = (
            "192.0.2.17:41017"
            if self.current == FIRST
            else "[1213:1415:1617:1819:1a1b:1c1d:1e1f:2021%126]:41018"
        )
        check(self.string(msg) == f"New connection from {text}.", "message bytes")
        size, ptr = struct.unpack("<QQ", vm.rd(msg, 16))
        check(size > 0 and self.blocks[ptr] == (size, 1), "allocation")
        self.buffer = (ptr, size, 1)

    def record(self, uc, at, _size, _):
        vm = self.vm
        p = at - B
        reg = uc.reg_read
        sp = reg(x.UC_X86_REG_RSP)
        first, second, third, fourth = (reg(k) for k in vm.ARGS)
        fail = self.current == SECOND

        def unwind(site):
            uc.reg_write(x.UC_X86_REG_RAX, TOKEN)
            uc.reg_write(x.UC_X86_REG_RDX, 0)
            uc.reg_write(x.UC_X86_REG_RIP, B + self.pads[site])

        if p in (0x855AF, 0x1AB716):
            self.events.append("utc")
        elif p == 0x855FA:
            self.message(p, first, second)
            self.events.append("prefix")
        elif p == 0x1AB747:
            check(
                any("6format12format_inner" in s for s in vm.text[B + 0x1352E60]),
                "format callee",
            )
            self.events.append("format")
        elif p in (0x85645, 0x1AB78E):
            self.message(p, first, second)
            self.events.append("log")
            if fail and self.case == "log-unwind":
                unwind(p)
        elif p in (0x1AB7AE, 0x1AB926):
            check((first, second, third) == self.buffer, "wrong message deallocation")
            self.events.append("free-message")
        elif p in (0x85650, 0x1AB7B8):
            check(
                self.buffer is None or self.buffer[0] not in self.blocks,
                "log buffer alive",
            )
            self.events.append("take")
            self.ids.append(self.u32(self.counter))
        elif p == 0x85662:
            self.caller = uc.context_save()
            check(second == self.current and vm.rd(third, 32) == addr(second), "new args")
            self.record_ptr = first
        elif p in (0xDA1FC, 0x1AB7CD):
            if not self.old:
                self.record_ptr = sp + 0x40
            if fail and self.case == "set-unwind":
                check(vm.rq(first) == SECOND and second & 255 == 1, "nonblocking args")
                self.events.append("set-call")
                unwind(p)
        elif p in (0xDA206, 0x1AB7DB):
            self.events.append("clock")
            if fail and self.case == "clock-unwind":
                unwind(p)
        elif p in (0x85678, 0x1AB815):
            if self.old:
                check(reg(x.UC_X86_REG_RAX) == fourth, "returned constructor pointer")
            check(
                (second, third, fourth) == (self.obj + 8, self.ids[-1], self.record_ptr),
                "insert args",
            )
            check(vm.rd(fourth, 52) == fields(self.current), "insert fields")
            check(
                self.writes == [(32, 8), (0, 8), (8, 8), (16, 8), (24, 8), (40, 8), (48, 4)],
                self.writes,
            )
            self.writes.clear()
            self.events.append("insert")
        elif p in (0x85555, 0x1AB6C5):
            self.events.append("push")
        elif p in (0xDA258, 0x1AB8CA):
            check(
                second == 23 and vm.rd(first, second) == b"Cannot set non-blocking",
                "message",
            )
            check(
                self.location(vm.rq(sp + 32)) == EXPECTED and vm.rq(third) == ERROR,
                "expect",
            )
            self.events.append("expect")
            unwind(p)
        elif p in (0x85753, 0x1AB8FD):
            loc = second if self.old else third
            check(self.location(loc) == HANDLER_LOCATION, self.location(loc))
            self.events.append("panic")
            unwind(p)
        elif p in (0xDA274, 0x1AB95C, 0x85767, 0x1AB946):
            check(vm.rq(first) == ERROR, "dropped error value")
            self.events.append("drop-error")
        elif p in (0x857A3, 0x1AB982):
            check(
                self.blocks[first] == (second, 4) and self.u32(first) == START,
                "accepted vector",
            )
            self.freeing = first
            self.events.append("free-list")
        elif p in (0xDA293, 0x857AB, 0x1AB98A):
            check(first == TOKEN, "wrong exception")
            if p == 0xDA293:
                uc.context_restore(self.caller)
                unwind(0x85662)
            else:
                check(
                    self.freeing is not None and self.freeing not in self.blocks, "accepted vector release"
                )
                self.events.append("resume")
                raise Resumed

    def exercise(self, mode):
        vm = self.vm
        self.case = mode
        self.peers = {fd: Peer(addr(fd)) for fd in [FIRST, SECOND]}
        self.accepts = [FIRST] if mode == "accept-error" else [FIRST, SECOND]
        self.writes = []
        vm.wr(self.counter, struct.pack("<I", START))
        try:
            vm.invoke(self.entry, self.out, self.obj)
            check(mode in ("ok", "reuse") and vm.rq(self.out + 16) == 2, "normal return")
            check(
                vm.rq(self.out) == 4
                and self.blocks[vm.rq(self.out + 8)] == (16, 4)
                and vm.rd(vm.rq(self.out + 8), 8) == struct.pack("<II", *self.ids),
                "ids returned",
            )
        except Resumed:
            check(mode not in ("ok", "reuse"), "unexpected unwind")
        check(not self.writes and not self.accepts, "partial fields or accept calls")
        ids = [START] if mode in ("log-unwind", "accept-error") else [START, START + 1]
        if mode == "reuse":
            ids[1] = START
        check(self.ids == ids, "id sequence")
        check(self.u32(self.counter) == (self.ids[-1] + 1) % (1 << 32), "id cursor")
        active = {self.u32(p): vm.rd(p + 8, 52) for p in self.entries(self.obj + 8, 64)}
        expected = {START: fields(FIRST)}
        if mode == "ok":
            expected[START + 1] = fields(SECOND)
        if mode == "reuse":
            expected[START] = fields(SECOND)
        check(active == expected and not self.entries(self.obj + 56, 56), "live map")
        before = (
            ["accept", "utc", "prefix", "log"]
            if self.old
            else ["accept", "utc", "format", "log", "free-message"]
        )
        seq = before + ["take", "nonblock", "clock", "insert", "push"]
        tail = {
            "ok": seq,
            "reuse": seq[:-1] + ["close-first", "push"],
            "set-unwind": before + ["take", "set-call", "close-second"],
            "log-unwind": before + ["close-second"],
            "clock-unwind": seq[:-2] + ["close-second"],
            "accept-error": ["accept-error", "panic", "drop-error"],
            "set-error": seq[:-3] + ["expect", "drop-error", "close-second"],
        }[mode]
        if mode not in ("ok", "reuse"):
            tail += ["free-list", "resume"]
        check(self.events == seq + tail, ("event order", self.events))
        print(
            "2.0.50" if self.old else "2.0.60",
            mode,
            self.u32(self.counter),
            len(active),
            *tail,
            flush=True,
        )


def negative(old):
    """Perturb a single observation or transfer in each run, without editing a DLL."""

    class WrongClock(Constructor):
        def nonblocking(self, stream, flag, *_):
            result = super().nonblocking(stream, flag)
            if self.current == SECOND:
                self.time = (self.time[0], self.time[1] + 1)
            return result

    class WrongLocation(Constructor):
        def location(self, ptr):
            check(super().location(ptr) == EXPECTED, "location precondition")
            return HANDLER_LOCATION

    class WrongOrder(Constructor):
        def close(self, handle, *_):
            check(handle == FIRST, "replacement precondition")
            return super().close(SECOND)

    class WrongCursor(Constructor):
        def nonblocking(self, stream, flag, *_):
            if self.current == SECOND:
                self.vm.wr(self.counter, struct.pack("<I", 0xFFFFFFFF))
            return super().nonblocking(stream, flag)

    class WrongPad(Constructor):
        def __init__(self, old):
            super().__init__(old)
            # A synthetic transfer from the expect site to the set-call pad skips the error drop.
            target = 0xDA258 if old else 0x1AB8CA
            call = 0xDA1FC if old else 0x1AB7CD
            check(self.pads[call] != self.pads[target], "distinct landing pads")
            self.pads[target] = self.pads[call]

    class WrongLog(Constructor):
        def __init__(self, old):
            super().__init__(old)
            self.pads[0x1AB78E] = self.pads[0x1AB7DB]

    extra = [] if old else [(WrongLog, "log-unwind", "log buffer alive")]
    for cls, mode, reason in (
        *extra,
        (WrongClock, "ok", "insert fields"),
        (WrongLocation, "set-error", "expect"),
        (WrongOrder, "reuse", "event order"),
        (WrongCursor, "set-error", "id not consumed"),
        (WrongPad, "set-error", "event order"),
    ):
        guest = cls(old)
        try:
            guest.exercise(mode)
        except AssertionError as e:
            got = e.args[0]
            if (got[0] if isinstance(got, tuple) else got) != reason:
                raise
            print("rejected", cls.__name__, reason, flush=True)
        else:
            raise AssertionError(("accepted wrong observation", cls.__name__))
        del guest
        gc.collect()


if __name__ == "__main__":
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    if not __debug__:
        p.error("assertions required")
    p.add_argument("--history", action="store_true", help="also require Windows 2.0.50")
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    for old in (False, True) if args.history else (False,):
        for mode in (
            "ok",
            "reuse",
            "set-error",
            "log-unwind",
            "set-unwind",
            "clock-unwind",
            "accept-error",
        ):
            Constructor(old).exercise(mode)
            gc.collect()
        if args.negative:
            negative(old)
