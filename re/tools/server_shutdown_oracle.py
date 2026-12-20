#!/usr/bin/env python3
"""Drive the Linux server through its final queue pump with zero to ten players."""
import gc
import struct

from server_connection_oracle import DI, HIGH, MASK, ROOT, SI, SP, V4, V6, frame, fixture_mode, jsonl, words
from server_loop_oracle import Thread, T

OUT = ROOT / "fixtures/server_shutdown_truth.jsonl"
CASES = ((), (0,), (1,), (2,), (6,), (10,), (11,), (12,), (16,), (1, 1), (2, 3),
         (6, 6), (0, 4), (4, 0), (0, 0))
SITES = {
    0x45271a: "stop", 0x45275a: "state", 0x45278e: "remove", 0x4737a0: "entry",
    0x46d8c0: "players", 0x473832: "collect", 0x473837: "collected",
    0x473879: "next", 0x4738d4: "publish", 0x4738da: "published", 0x473905: "drop",
    0x452794: "removed", 0x45279b: "pump", 0x4527a1: "done",
}


class Shutdown(Thread):
    def __init__(self, requests):
        self.requests = requests
        self.calls_at_exit = []
        self.order = []
        self.trace_rows = []
        self.existing = [MASK, 89 + len(requests)] if requests == (2, 3) else []
        due = 1 + len(requests)
        now = due * T + 1
        super().__init__([(now, [], None)] * due + [(now, ["stop", "name_A"], now + 2)],
                         300 - due)

    def start_thread(self):
        assert self.rq(0x9bac98) == 0x3c2530
        assert self.rq(0x9bbd00) == 0x4737a0 and self.rq(0x9bac80) == 0x3d3530
        for pc in SITES:
            self.trace(pc, self.watch)
        super().start_thread()

    def begin(self, uc, pc):
        super().begin(uc, pc)
        i = len(self.steps)
        if i == 1:
            for fd, ip in enumerate((V4, V6)[:len(self.requests)], 8):
                self.accepted.append((fd, ip))
                self.bufs[fd] = frame("NewConnectionRequest", major_version="2.0", minor_version="60")
        elif i <= len(self.requests) + 1:
            # One writer per tick. Do not depend on inter-socket poll order.
            self.bufs[6+i] = frame("NewPlayerRequest", connection_id=87+i) * self.requests[i-2]
        elif self.existing:
            # Controlled duplicate and unrelated ID before the final pump.
            p = self.alloc(8)
            self.wr(p, words(*self.existing))
            self.wr(self.gsm+144, struct.pack("<3Q", 2, p, 2))

    def pending(self):
        ptr, n = self.rq(self.gsm+152), self.rq(self.gsm+160)
        assert n <= self.rq(self.gsm+144) and n <= 12
        return [self.u32(ptr+i*4) for i in range(n)]

    def watch(self, uc, pc):
        label = SITES[pc]
        if label == "players" and (not self.calls_at_exit or self.calls_at_exit[-1] != "entry"):
            return
        self.calls_at_exit.append(label)
        state, p, q = self.gsm, self.managers[4], self.queue + 24
        shared = label in ("collect", "collected")
        publishing = label in ("publish", "published")
        active = label not in ("stop", "state", "pump", "done")
        for addr, expected in ((state, -int(active)), (p, int(shared)), (q, -int(publishing)),
                               (self.modules + 24, int(label == "state"))):
            assert self.rq(addr - 8) == expected % 2**64, (label, hex(addr))
        assert self.rq(state-24) == 1 + int(label not in ("stop", "state"))
        assert self.rq(p-24) == 1 + int(shared or publishing or label in ("next", "drop"))
        if label in ("entry", "players", "collect", "publish", "removed", "pump", "done"):
            def counter(ptr):
                return struct.unpack("<q", self.rd(ptr-8, 8))[0]
            self.trace_rows.append([label, self.rq(state-24), counter(state),
                                    self.rq(p-24), counter(p), counter(q), len(self.pending())])
        if label == "entry":
            assert uc.reg_read(DI) == state
        elif label == "players":
            assert uc.reg_read(DI) == state + 224 and self.rq(uc.reg_read(SP)) == 0x4737c0
        elif label == "collect":
            assert self.rq(uc.reg_read(SI)) == self.rq(p+24)
            self.ids = [[self.u32(ptr), self.u32(ptr+4)] for ptr in self.buckets(p+24, 8)]
            assert len(self.ids) == self.rq(p+48) == min(10, sum(self.requests))
            self.out = uc.reg_read(DI)
        elif label == "collected":
            assert self.rq(self.out+16) == len(self.ids)
            assert [self.u32(self.rq(self.out+8)+4*i) for i in range(len(self.ids))] == [
                pair[0] for pair in self.ids]
        elif label == "publish":
            ev = uc.reg_read(SI)
            assert uc.reg_read(DI) == q and self.rq(ev) == HIGH + 14
            self.order.append(self.u32(ev+8))
        if label == "done":
            assert not self.rq(p+48) and not self.rq(q+24)
            assert self.pending() == [i for i in self.existing if i not in self.order]
        else:
            assert self.pending() == self.existing + self.order
            assert self.rq(q+24) == 1 + len(self.order) - int(label == "publish")

    def row(self):
        assert self.order == [i for i, _ in self.ids]
        assert self.calls_at_exit == (["stop", "state", "remove", "entry", "players", "collect", "collected"]
                                      + ["next", "publish", "published"] * len(self.order)
                                      + ["drop", "removed", "pump", "done"])
        stream = self.end["stream"]
        assert stream[0] == {"GameNameInfo": {"game_name": "A"}}
        assert stream[1:1+len(self.order)] == [{"EntityRemoved": {"entity_id": i}} for i in self.order]
        return dict(requests=self.requests, existing=self.existing, players=self.ids,
                    pending=self.pending(), trace=self.trace_rows, events=stream)


class GuardReached(Exception):
    pass


def guard_cases():
    from server_connection_oracle import Server

    def trap(uc, pc):
        raise GuardReached(pc)

    sites = (0x473933, 0x473942, 0x47394f)
    for kind, expected, partial in (
            ("expired", sites[1], 0), ("held", sites[2], 0), ("empty", None, 0),
            ("queue", sites[0], 1), ("shared", None, 1)):
        s = Server()
        p = s.managers[4]
        for pc in sites:
            s.trace(pc, trap)
        if kind == "expired":
            # The standard Weak::new() sentinel. No invalid object is dereferenced.
            s.wq(s.gsm+224, 2**64-1)
        elif kind == "held":
            s.wq(p-8, 2**64-1)
        elif kind == "empty":
            s.wq(s.queue+16, 1)
        else:
            s.singleton_ids(p-24, 1234, 89)
            s.wq((s.queue+16) if kind == "queue" else (p-8), 1)
        try:
            s.invoke(0x4737a0, s.gsm)
        except GuardReached as e:
            assert e.args == (expected,), (kind, e)
        else:
            assert expected is None
        assert s.rq(s.gsm+160) == partial
        if partial:
            assert s.u32(s.rq(s.gsm+152)) == 1234
        assert s.rq(s.queue+48) == int(kind == "shared")
        print(kind, hex(expected) if expected else "returned", partial)
        del s
        gc.collect()


def cases():
    guard_cases()
    for requests in CASES:
        row = Shutdown(requests).row()
        print(requests, len(row["players"]), len(row["events"]), row["pending"])
        yield row
        gc.collect()


if __name__ == "__main__":
    write = fixture_mode(__doc__)
    jsonl(OUT, list(cases()), write)
