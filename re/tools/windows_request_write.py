"""Windows directory request writes with the real event codec, memory streams and allocator checks."""

import argparse
import gc
import struct
from dataclasses import dataclass

from broker_events_oracle import info
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RAX as AX
from unicorn.x86_const import UC_X86_REG_RSP as SP
from windows_broker_oracle import (
    HANDLER,
    PORT,
    REQUEST,
    B,
    Peer,
    address,
    frame,
    version,
)
from windows_request_common import HostMessages, RequestBroker

GAME = info("Broker")


@dataclass(frozen=True)
class Edges:
    send: int
    write: int
    log: tuple
    drop: int
    close: int


# Directory entry, inner write call, stdout calls, outer drop call, close call.
UNICAST = {
    50: Edges(0x857E0, 0x858D1, (0x85941, 0x859AB), 0x85A60, 0x859E2),
    60: Edges(0x1ABC80, 0x1ABD56, (0x1ABE10,), 0x1ABED3, 0x1ABE63),
}
BROADCAST = {
    50: Edges(0x857D0, 0x6A4F8, (0x6A55F, 0x6A5D1), 0x6A756, 0x6A4A5),
    60: Edges(0x1AB650, 0xF9146, (0xF9204,), 0xF938E, 0xF90F5),
}


def plans(size):
    yield [], True
    yield [1, 1, 3, 4], True
    yield ["Interrupted", 1, "Interrupted", 1, "Interrupted", 3, "Interrupted"], True
    yield [1, "Interrupted", 1, 3, "Interrupted", "WouldBlock"], False
    for failure in (0, "ConnectionReset", "WouldBlock"):
        for before in ([], [1], [2], [2, size - 1]):
            yield before + [failure], False


def expect(payload, plan):
    # Each primitive receives exactly the unwritten suffix of one part.
    trace, output = [], bytearray()
    remaining = plan.copy()
    for part in (len(payload).to_bytes(2, "big"), payload):
        while part:
            reply = remaining.pop(0) if remaining else len(part)
            trace.append((part, reply))
            if reply == "Interrupted":
                continue
            if not reply or isinstance(reply, str):
                assert not remaining
                return trace, output, False
            output.extend(part[:reply])
            part = part[reply:]
    assert not remaining
    return trace, output, True


def relative(vm, pc, op):
    code = vm.rd(B + pc, 5)
    assert code[0] == op
    return pc + 5 + struct.unpack_from("<i", code, 1)[0]


def require_order(unicast, known, ok, record, logs):
    con, ver, live = 1, int(known), 1
    expected = [] if ok else [("log", con, ver, live)] * logs
    if not ok:
        if unicast:
            expected += [("close", 0, ver, 1), ("drop", 0, 0, 1), ("released", 0, 0, 0)]
        else:
            expected += [("drop", 1, 0, 1), ("released", 1, 0, 0), ("close", 0, 0, 0)]
    assert record == expected, (record, expected)


class Trial:
    def __init__(self, v, unicast):
        old = self.old = v == 50
        self.unicast = unicast
        self.p = p = RequestBroker(old)
        self.vm = vm = p.vm
        self.live = p.platform.allocations
        self.obj = p.initialize(HANDLER, 0x84FE0 if old else 0x1ABF30, PORT)
        self.answer = vm.alloc(48)
        self.accept = vm.method(HANDLER, "accept_connections", 0x854E0 if old else 0x1AB660)
        self.process = vm.method(HANDLER, "process", 0x857C0 if old else 0x1AC120)
        self.edge = edge = (UNICAST if unicast else BROADCAST)[v]
        name = "send_event_to_connection" if unicast else "send_event"
        self.handler = vm.method(HANDLER, name, edge.send)
        wrapper = 0xDA4D0 if old else 0x1AB0B0
        for role in ("Client", "Server"):
            self.direct = vm.method((REQUEST[0], REQUEST[1] + role), "send_event", wrapper)
        assert vm.rd(self.direct, 4) == bytes.fromhex("4883c120")
        assert relative(vm, wrapper + 4, 0xE9) == relative(vm, edge.write, 0xE8) == p.write - B
        assert relative(vm, edge.close, 0xE8) == (0x1439224 if old else 0x1373E18)
        for log in edge.log:
            assert relative(vm, log, 0xE8) == (0x13CFD10 if old else 0x1313150)
        drop = relative(vm, edge.drop, 0xE8)
        assert any("drop_in_place" in n and "io..error..Error" in n for n in vm.text[B + drop])
        self.enabled = False
        self.direct_drop = B + (0x75E10 if old else 0x1AEF50)
        self.direct_slot = vm.alloc(8)
        for pc in (p.write - B, edge.write + 5, *edge.log, edge.drop, edge.drop + 5, edge.close):
            vm.uc.hook_add(UC_HOOK_CODE, self.observe, begin=B + pc, end=B + pc)

        inner = p.operation

        def io(op, ptr, buf, want):
            handle = vm.rq(ptr)
            reply = inner(op, ptr, buf, want)
            if op == "write":
                assert self.enabled and self.calls[-1] == handle
                assert self.stream[handle] == ptr
                status, num = reply
                self.steps[handle].append(
                    (
                        vm.rd(buf, want),
                        {3: "ConnectionReset", 13: "WouldBlock", 35: "Interrupted"}[num >> 32]
                        if status
                        else num,
                    )
                )
            return reply

        p.operation = io

    def indices(self):
        p = self.p
        return {p.u32(x): x for x in p.entries(self.obj + 8, 64)}, {
            p.u32(x): x for x in p.entries(self.obj + 56, 56)
        }

    def observe(self, u, pc, *_):
        assert self.enabled
        vm, p, e = self.vm, self.p, self.edge
        pc -= B
        arg = u.reg_read(vm.ARGS[0])
        if pc == p.write - B:
            h = vm.rq(arg)
            assert self.stream[h] == arg and u.reg_read(vm.ARGS[1]) == self.event
            assert vm.rq(u.reg_read(SP)) == (vm.END if self.wrapper else B + e.write + 5)
            self.calls.append(h)
            return
        if pc == e.write + 5:
            result = u.reg_read(AX)
            if result:
                assert self.calls[-1] == self.fd and not self.err
                self.err = result
                self.error_allocs = p.error_blocks(result, "Failed to write to tcp_stream.")
            return
        # Old unicast success jumps straight to the instruction after drop.
        if pc == 0x85A65 and (not self.order or self.order[-1][0] != "drop"):
            return
        assert self.err, (pc, e, self.calls)
        con, ver = self.indices()
        # Deleting a table entry need not free the two Strings at the same time.
        assert all((ptr in self.live) == (self.cid in ver) for ptr in self.version_allocs), (
            "version lifetime"
        )
        if not self.old and pc == (e.close if self.unicast else e.drop):
            self.messages.released(125 if self.unicast else 109)
        if pc == e.drop:
            value = arg if self.old and not self.unicast else vm.rq(arg)
            assert value == self.err
        if pc == e.close:
            assert arg == self.fd and not p.peers[self.fd].closed
        key = "log" if pc in e.log else {e.drop: "drop", e.drop + 5: "released", e.close: "close"}[pc]
        (live,) = set(x in self.live for x in self.error_allocs)
        self.order.append((key, int(self.cid in con), int(self.cid in ver), int(live)))

    def prepare(self, known):
        vm, p = self.vm, self.p
        handles = [72, 73, 74]
        p.accepts = handles.copy()
        p.peers = {h: Peer(address(1000 + h)) for h in handles}
        vm.invoke(self.accept, self.answer, self.obj)
        con, _ = self.indices()
        assert len(con) == 3
        self.stream = {vm.rq(x + 40): x + 40 for x in con.values()}
        self.cid = next(iter(con))
        self.fd = vm.rq(con[self.cid] + 40)
        for h, peer in p.peers.items():
            if h != self.fd or known:
                peer.input = frame(version("windows").encode())
        vm.invoke(self.process, self.obj)
        con, ver = self.indices()
        assert set(ver) == set(con) - ({self.cid} if not known else set())
        assert all(not x.input for x in p.peers.values())
        self.version_allocs = ()
        if known:
            self.version_allocs = tuple(vm.rq(ver[self.cid] + i) for i in (16, 40))
            assert [self.live[p] for p in self.version_allocs] == [(6, 1), (7, 1)]
        self.conn = con[self.cid] + 8
        self.event = p.deserialize(GAME)
        return set(con), set(ver)

    def case(self, known, plan, ok):
        vm, p = self.vm, self.p
        con, ver = self.prepare(known)
        payload = GAME.encode()
        expected, wire, success = expect(payload, plan)
        assert success == ok
        if not self.old:
            expected_lines = [] if ok else [125 if self.unicast else 109]
            self.messages = HostMessages(p, self.fd, *expected_lines)
        self.enabled = True
        for self.wrapper in (True, False):
            self.calls, self.order, self.err = [], [], 0
            peer = p.peers[self.fd]
            peer.writes = plan.copy()
            peer.output.clear()
            self.steps = {h: [] for h in p.peers}
            if self.wrapper:
                value = vm.invoke(self.direct, self.conn, self.event)[0]
                assert (not value) == ok
                if value:
                    # The direct wrapper returns a live error owned by the caller.
                    allocs = p.error_blocks(value, "Failed to write to tcp_stream.")
                    vm.wq(self.direct_slot, value)
                    vm.invoke(self.direct_drop, self.direct_slot)
                    assert set(allocs).isdisjoint(self.live), "caller error release"
                assert self.calls == [self.fd] and not self.order
                assert self.indices()[0].keys() == con and self.indices()[1].keys() == ver
                assert not peer.closed
            elif self.unicast:
                vm.invoke(self.handler, self.obj, self.cid, self.event)
            else:
                vm.invoke(self.handler, self.obj, self.event)
            assert not peer.writes and peer.output == wire
            assert self.steps[self.fd] == expected
        assert self.calls[0] == self.fd
        assert sorted(self.calls) == ([self.fd] if self.unicast else sorted(p.peers))
        assert bool(self.err) == (not ok)
        require_order(self.unicast, known, ok, self.order, len(self.edge.log))
        survivors = con - (set() if ok else {self.cid})
        assert self.indices()[0].keys() == survivors
        assert self.indices()[1].keys() == ver & survivors
        assert peer.closed != ok
        for h, other in p.peers.items():
            if h != self.fd:
                assert not other.closed
                assert other.output == (b"" if self.unicast else frame(payload))
        if not ok and self.unicast:
            prior = self.calls.copy(), self.order.copy()
            vm.invoke(self.handler, self.obj, self.cid, self.event)
            assert (self.calls, self.order) == prior
        if not self.old:
            self.messages.finish()
        self.enabled = False
        for other in p.peers.values():
            if not other.closed:
                other.end = "EOF"
        vm.invoke(self.process, self.obj)
        assert self.indices() == ({}, {})
        return self.order


def negative(trial, known, observed):
    """Deliberately alter just one ordering or resource observation at a time."""
    logs = len(trial.edge.log)
    invalid = []
    start = next(i for i, event in enumerate(observed) if event[0] == "drop")
    # Model the early Result temporary in the old reconstruction.
    invalid.append(
        [("drop", 1, int(known), 1), ("released", 1, int(known), 0)]
        + [(*row[:-1], 0) for i, row in enumerate(observed) if i not in (start, start + 1)]
    )
    for name, index in (("log", 3), ("close", 1), ("close", 2), ("drop", 2), ("released", 3)):
        bad = observed.copy()
        pos = next(i for i, row in enumerate(observed) if row[0] == name)
        row = list(bad[pos])
        row[index] ^= 1
        bad[pos] = tuple(row)
        invalid.append(bad)
    for bad in invalid:
        try:
            require_order(trial.unicast, known, False, bad, logs)
        except AssertionError:
            continue
        raise AssertionError(("accepted altered trace", bad))
    return len(invalid)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("assertions required")
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--history", action="store_true", help="also check Windows 2.0.50")
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    for v in (60, 50) if args.history else (60,):
        print(f"Windows 2.0.{v}, direct wrapper and directory callers")
        passed = failures = rejected = 0
        for unicast in (False, True):
            t = Trial(v, unicast)
            for known in (True, False):
                for plan, ok in plans(len(GAME.encode())):
                    observed = t.case(known, plan, ok)
                    passed += int(ok)
                    failures += int(not ok)
                    if args.negative and not ok:
                        rejected += negative(t, known, observed)
                print(
                    "unicast" if unicast else "broadcast",
                    "version" if known else "no-version",
                    observed,
                )
            del t
            gc.collect()
        assert (passed, failures, rejected) == (12, 52, 312 if args.negative else 0)
        print(passed, "successful", failures, "failed writes", rejected, "negative controls rejected")
