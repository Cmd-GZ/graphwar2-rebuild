#!/usr/bin/env python3
"""Observe Windows directory read slots and ownership in a single process loop.

Use only memory streams, a simulated allocator, clocks, hash seeds and stdout.
The optional legacy DLL is pinned to the 2.0.50 depot recorded in depot_history.py.
"""

import argparse
import struct
from dataclasses import dataclass, replace
from unittest import TestCase

from remote_platforms import EVENT
from stream_buffer_oracle import BUFFER, HIGH
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn import x86_const as x
from windows_broker_oracle import (
    HANDLER,
    PORT,
    Peer,
    address,
    failure,
    frame,
    version,
)
from windows_request_common import HostMessages, RequestBroker


class Script(RequestBroker):
    """Execute the original request handler and both layers of read_event."""

    def __init__(self, old):
        super().__init__(old)
        self.base = self.vm.pe.image_base

    def operation(self, op, fd, buf, want):
        assert self.stage == "stream" and fd == self.conn + 32
        result = super().operation(op, fd, buf, want)
        self.calls.append((op, want, *result))
        return result

    def close(self, handle, *rest):
        assert self.stage == "caller" and handle == 71
        assert not self.entries(self.h + 8, 64)
        assert not self.entries(self.h + 56, 56)
        assert all(ptr not in self.heap for ptr in self.owned)
        self.closes += 1
        return super().close(handle, *rest)

    def watch(self, pc, fn):
        self.vm.uc.hook_add(UC_HOOK_CODE, lambda uc, *_: fn(uc), begin=pc, end=pc)

    def start(self):
        vm, B, old = self.vm, self.base, self.old
        self.heap = self.platform.allocations
        self.h = self.initialize(HANDLER, 0x84FE0 if old else 0x1ABF30, PORT)
        self.process = vm.method(HANDLER, "process", 0x857C0 if old else 0x1AC120)
        ac = vm.method(HANDLER, "accept_connections", 0x854E0 if old else 0x1AB660)
        self.peer = self.peers[71] = Peer(address(1071))
        self.accepts = [71]
        scratch = vm.alloc(32)
        vm.invoke(ac, scratch, self.h)
        assert vm.rq(scratch + 16) == 1
        self.id = self.u32(vm.rq(scratch + 8))
        [record] = self.entries(self.h + 8, 64)
        assert self.u32(record) == self.id
        self.conn = record + 8
        if not old:
            self.messages = HostMessages(self, 71, 47, 90)
        self.owned = ()
        self.closes = 0
        self.server_done = B + (0x6ADA3 if old else 0xF96D2)
        self.stream_done = B + (0xDA2C5 if old else 0x1AB4E7)
        self.stream = vm.method(BUFFER, "read_event", 0xD7A40 if old else 0xE7860)
        self.failed = 73 if old else 75
        self.watch(vm.method(EVENT, "deserialize", 0xA4730 if old else 0x1A78C0), self.decode_entry)
        for pc in (0x6B119, 0x6B1AE, 0x6B1C4) if old else (0xF9A75, 0xF9A8B):
            self.watch(B + pc, self.before_free)
        self.watch(self.read_server, self.enter_server)
        self.watch(self.stream, self.enter_stream)
        self.watch(self.stream_done, self.finish_stream)
        self.watch(self.server_done, self.finish_server)
        self.watch(B + (0x60C10 if old else 0xEAFB0), self.drop_event)
        self.watch(B + (0xC8EE0 if old else 0x1AEF50), self.drop_error)
        vm.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.access, begin=vm.SP - 4096, end=vm.SP - 1)

    def before_free(self, u):
        rec = self.entries(self.h + 56, 56)
        dst = () if not rec else (self.vm.rq(rec[0] + 16), self.vm.rq(rec[0] + 40))
        addr, size, align = (u.reg_read(r) for r in self.vm.ARGS[:3])
        assert self.stage == "caller"
        assert self.entries(self.h + 8, 64) == [self.conn - 8]
        assert self.heap[addr] == (size, align)
        if not self.old and not rec and not self.releases:
            self.messages.released(90)
        self.releases.append((addr, dst))

    def enter_server(self, u):
        assert self.stage == "start"
        assert u.reg_read(x.UC_X86_REG_RDX) == self.conn
        assert self.vm.rq(u.reg_read(x.UC_X86_REG_RSP)) == self.server_done
        self.slot = u.reg_read(x.UC_X86_REG_RCX)
        assert self.vm.SP - 4096 <= self.slot <= self.vm.SP - 72
        self.stage = "server"

    def enter_stream(self, u):
        assert self.stage == "server"
        assert u.reg_read(x.UC_X86_REG_RDX) == self.conn + 32
        assert self.vm.rq(u.reg_read(x.UC_X86_REG_RSP)) == self.stream_done
        self.temp = u.reg_read(x.UC_X86_REG_RCX)
        assert self.temp + 72 <= self.slot
        self.stage = "stream"

    def decode_entry(self, u):
        assert self.stage == "stream"
        p, n = u.reg_read(x.UC_X86_REG_RDX), u.reg_read(x.UC_X86_REG_R8)
        assert 0 < n < 128
        self.calls.append(("decode", self.vm.rd(p, n)))

    def finish_stream(self, u):
        assert self.stage == "stream" and u.reg_read(x.UC_X86_REG_RAX) == self.temp
        self.inner = self.vm.rd(self.temp, 72)
        self.error_allocs = ()
        if tag(self.inner) == self.failed:
            value = self.vm.rq(self.temp + 8)
            if self.peer.end == "EOF":
                self.error_allocs = self.error_blocks(value, "Connection Lost")
            else:
                assert value == failure("WouldBlock")
        self.stage = "return"

    def finish_server(self, u):
        assert self.stage == "return" and u.reg_read(x.UC_X86_REG_RAX) == self.slot
        assert self.error_drops == int(tag(self.inner) == self.failed)
        assert set(self.error_allocs).isdisjoint(self.heap), "read error release"
        self.outer = self.vm.rd(self.slot, 72)
        if tag(self.outer) == 60:
            assert self.string(self.slot + 8) == "Test user" and self.u32(self.slot + 32) == 37
        self.live = set(self.heap)
        self.stage = "caller"

    def drop_error(self, u):
        if self.stage == "return":
            assert set(self.error_allocs) <= self.heap.keys(), "read error released early"
            assert self.vm.rq(u.reg_read(x.UC_X86_REG_RCX)) == int.from_bytes(self.inner[8:16], "little")
            if not self.old and self.error_allocs:
                self.messages.released(47)
            self.error_drops += 1

    def drop_event(self, u):
        assert self.stage == "caller" and u.reg_read(x.UC_X86_REG_RCX) == self.slot
        self.drops.append(self.vm.rq(self.slot))

    def access(self, u, access, p, n, v, _):
        if self.stage == "start" or p + n <= self.slot or p >= self.slot + 72:
            return
        off = p - self.slot
        assert 0 <= off < off + n <= 72
        span = set(range(off, off + n))
        if access == UC_MEM_WRITE:
            assert self.stage == "return"
            self.writes.update(span)
        else:
            assert self.stage == "caller"
            self.reads.update(span)

    def fetch(self, chunk, end):
        self.stage = "start"
        self.writes = set()
        self.reads = set()
        self.drops = []
        self.releases = []
        self.error_drops = 0
        self.calls = []
        self.outer = self.inner = b""
        self.live = set(self.heap)
        self.peer.input += chunk
        self.peer.end = end
        self.vm.invoke(self.process, self.h)
        active = self.entries(self.h + 8, 64)
        assert active == ([] if self.closes else [self.conn - 8])
        table = self.entries(self.h + 56, 56)
        if table:
            [record] = table
            assert self.u32(record) == self.id
            if tag(self.outer) == 65:
                assert self.vm.rd(record + 8, 48) == self.outer[8:56]
            value = (self.string(record + 8), self.string(record + 32))
            owned = (self.vm.rq(record + 16), self.vm.rq(record + 40))
        else:
            value = owned = ()
        snapshot = Step(
            self.stage,
            self.calls,
            self.inner,
            self.outer,
            self.writes,
            self.reads,
            self.drops,
            self.releases,
            self.owned,
            self.live,
            set(self.heap),
            value,
            owned,
            self.peer.input,
            self.closes,
        )
        self.owned = owned
        return snapshot

    def run(self):
        self.start()
        a = frame(version("Win 中文").encode())
        b = frame(version("Linux", "other").encode())
        c = frame(b'{"NameInfo":{"entity_id":37,"name":"Test user"}}')
        # One valid packet fragmented across three calls, followed by three
        # packets queued together. Include a value-identical replacement.
        plan = [
            ("idle", b""),
            ("header", a[:1]),
            ("body", a[1:-1]),
            ("insert", a[-1:] + a + b + c),
            ("same", b""),
            ("other", b""),
            ("ignored", b""),
            ("waiting", b""),
            ("eof", b""),
            ("removed", b""),
        ]
        rows = {}
        for key, data in plan:
            end = "EOF" if key in ("eof", "removed") else "WouldBlock"
            row = rows[key] = self.fetch(data, end)
            print(
                key,
                tag(row.inner),
                tag(row.outer),
                len(row.writes),
                len(row.reads),
                len(row.rest),
                len(row.live - row.final),
                row.closes,
            )
        if self.old:
            assert len(self.platform.outputs) == 6
        else:
            self.messages.finish()
            assert [self.string(self.vm.rq(p + 16)) for _, p in self.platform.outputs] == [
                "New connection from [::1]:1071.",
                "Failed to read tcp_stream. Connection Lost",
                "Connection from [::1]:1071 removed.",
            ]
        return rows


@dataclass
class Step:
    stage: str
    ops: list
    inner: bytes
    outer: bytes
    writes: set
    reads: set
    drops: list
    releases: list
    prior: tuple
    live: set
    final: set
    value: tuple
    owned: tuple
    rest: bytes
    closes: int


def tag(data):
    return int.from_bytes(data[:8], "little") - HIGH if data else None


def addresses(data):
    return struct.unpack_from("<Q16xQ", data, 16)


def validate(rows, failed):
    expected_order = "idle header body insert same other ignored waiting eof removed".split()
    assert list(rows) == expected_order
    pending = failed - 1
    a = frame(version("Win 中文").encode())
    b = frame(version("Linux", "other").encode())
    c = frame(b'{"NameInfo":{"entity_id":37,"name":"Test user"}}')
    before = ()
    delivery = {"insert": (a, a + b + c), "same": (a, b + c), "other": (b, c), "ignored": (c, b"")}
    for key, row in rows.items():
        assert row.prior == before
        before = row.owned
        if key == "removed":
            assert row.stage == "start" and row.closes == 1
            assert not any(
                (
                    row.ops,
                    row.writes,
                    row.reads,
                    row.inner,
                    row.outer,
                    row.owned,
                    row.drops,
                    row.releases,
                    row.rest,
                )
            )
            continue
        assert row.stage == "caller"
        outer = inner = pending
        write = 72
        read = 8
        if key in delivery:
            head, left = delivery[key]
            n = len(head)
            ops = [("peek", 2, 0, 2), ("peek", n, 0, n), ("read", n, 0, n), ("decode", head[2:])]
            outer = inner = 60 if key == "ignored" else 65
            read = 24 if key == "ignored" else 56
        elif key == "header":
            ops, left = [("peek", 2, 0, 1)], a[:1]
        elif key == "body":
            ops, left = [("peek", 2, 0, 2), ("peek", len(a), 0, len(a) - 1)], a[:-1]
        else:
            assert key in ("idle", "waiting", "eof")
            inner = failed
            write = 8
            ops, left = [("peek", 2, 1, failure("WouldBlock"))], b""
            if key == "eof":
                outer = failed
                ops = [("peek", 2, 0, 0)]
        assert row.ops == ops and row.rest == left
        assert (tag(row.inner), tag(row.outer)) == (inner, outer)
        assert row.writes == set(range(write)) and row.reads == set(range(read))
        if write == 72:
            assert row.inner == row.outer
        assert row.closes == int(key == "eof")
        assert row.drops == ([HIGH + 60] if key == "ignored" else [])
        assert set(row.prior) <= row.live and set(row.owned) <= row.final
        released = set()
        if outer == 65:
            assert row.owned == addresses(row.outer)
            assert set(row.owned) <= row.live
            assert len(set(row.owned)) == 2 and set(row.prior).isdisjoint(row.owned)
            released = set(row.prior)
        elif key == "eof":
            assert not row.owned
            released = set(row.prior)
        else:
            assert row.owned == row.prior
            if key == "ignored":
                released = {struct.unpack_from("<Q", row.outer, 16)[0]}
        assert row.live - row.final == released
        expected_free = [(p, row.owned) for p in row.prior] if key in ("same", "other", "eof") else []
        assert row.releases == expected_free
        expected = ()
        if key in ("insert", "same"):
            expected = ("2.0.60", "Win 中文")
        elif key in ("other", "ignored", "waiting"):
            expected = ("other", "Linux")
        assert row.value == expected
    # These bytes remain in the slot, but no longer denote an owned event.
    for key in ("waiting", "eof"):
        assert rows[key].outer[8:] == rows["ignored"].outer[8:]


def negative(rows, failed):
    def reject(key, **fields):
        wrong = {**rows, key: replace(rows[key], **fields)}
        with TestCase().assertRaises(AssertionError):
            validate(wrong, failed)

    reject("idle", outer=rows["eof"].outer)
    reject("header", ops=rows["idle"].ops)
    reject("body", writes=set(range(8)))
    reject("insert", rest=b"")
    reject("insert", ops=rows["insert"].ops[:-1])
    reject("same", owned=rows["insert"].owned)
    reject("same", releases=[(p, rows["same"].prior) for p in rows["same"].prior])
    reject("other", final=rows["other"].final | set(rows["other"].prior))
    reject("ignored", drops=[])
    reject("waiting", reads=set(range(24)))
    reject("eof", closes=0)
    reject("eof", releases=rows["eof"].releases[::-1])
    reject("removed", ops=rows["eof"].ops)
    with TestCase().assertRaises(AssertionError):
        validate({k: v for k, v in rows.items() if k != "waiting"}, failed)
    print("Rejected 14 incorrect observations")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--history", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions required")
    for old in (False, True) if args.history else (False,):
        driver = Script(old)
        print("2.0.50" if old else "2.0.60", driver.vm.pe.sha256)
        print("case inner outer written read remaining released closed")
        rows = driver.run()
        validate(rows, driver.failed)
        if args.negative:
            negative(rows, driver.failed)
            if not old:
                # Alter only the embedded line number in a separate Unicorn image.
                bad = Script(False)
                bad.start()
                site = bad.base + 0x14E8DAE
                template = bad.vm.rd(site, 55)
                assert template.count(b":47 - ") == 1
                bad.vm.wr(site, template.replace(b":47 - ", b":48 - "))
                with TestCase().assertRaisesRegex(AssertionError, "host log template"):
                    bad.fetch(b"", "EOF")
                print("Rejected altered :47 log site")
        print("PASS 10 passes through request handler, 9 reads")


if __name__ == "__main__":
    main()
