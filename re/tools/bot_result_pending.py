#!/usr/bin/env python3
"""Hold the next tick until a bot change and a second worker send have both run.

Exercise both orders using real deliveries and synthetic handles. Tag 14 is
injected by itself. This does not imply that a live server can re-register a
player with the same ID. Nothing is sent to a network or taken from a replay.
"""

import argparse
import gc
import hashlib
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE

from bot_result_order import Run, DI, SI, DX, SP, HIGH, pack, rows
from linux_oracle import emu, REF_DIR, SHA256
from manager_sync_oracle import words


class Pending(Run):
    def __init__(self, path):
        self.freed, self.handles, self.sites, self.jobs, self.joins = [], [], [], [], []
        self.watch = {}
        self.soldier = 101
        super().__init__(path)
        m = self.m
        if path:
            addr = m.pick("::bot_workers::Registry>::retire")
            m.hooks[addr] = self.detach
            m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=addr, end=addr)
        else:
            [addr] = [a for a, n in m.imports.items() if n.split("@")[0] == "pthread_detach"]
            del m.imports[addr]
            m.hook(addr, self.detach)
            for a in (0x47A5F8, 0x47A5A9, 0x4790A0, 0x4790BA, 0x4790C4, 0x4790CE, 0x480820, 0x404DF0):
                m.trace(a, lambda u, pc: self.sites.append(hex(pc)))
        m.uc.ctl_flush_tb()
        self.remote(13, 7, 42)
        self.remote(15, 101, 7)

    def detach(self, u):
        token = self.m.rq(u.reg_read(SI) + 16) if self.player else u.reg_read(DI)
        self.handles.append(token)
        return 0

    def spawn(self, u):
        m = self.m
        p = self.launcher.job(m, u) if self.player else m.rq(u.reg_read(SP) + 8)
        args = struct.unpack("<6I", m.rd(p + 104, 24))
        self.jobs.append((args, m.rq(p + 56), m.rd(p + 129, 1)[0], m.rq(p + 48)))
        self.sender = m.alloc(16)
        m.wr(self.sender, m.rd(p, 16))
        self.channel = m.rq(p + 8)
        refs = m.alloc(32)
        m.wr(refs, pack(2, 1, 2, 1))
        self.handle = pack(refs, refs + 16, 300 + len(self.jobs))
        m.wr(u.reg_read(DI), self.handle)
        return u.reg_read(DI)

    def join(self, u):
        assert self.m.rd(u.reg_read(DI), 24) == self.handle
        self.joins.append(self.m.rq(u.reg_read(DI) + 16))
        u.reg_write(DX, 0)
        return 0

    def free(self, u):
        p = u.reg_read(DI)
        if p in self.watch:
            name, size = self.watch[p]
            assert (u.reg_read(SI), u.reg_read(DX)) == (size, 8)
            self.freed.append(name)

    def remote(self, tag, *fields):
        m = self.m
        m.wr(self.ev, (pack(HIGH + tag) + words(*fields)).ljust(72, b"\0"))
        self.invoke(m.remote if self.player else 0x3E2830, self.ev, m.client, m.client + 64)
        self.invoke(self.pump, m.handler)
        assert not m.rq(m.queue + 48)

    def start(self):
        m = self.m
        n = len(self.jobs)
        m.wr(self.ev, (pack(HIGH + 43) + words(7, 101)).ljust(72, b"\0"))
        self.invoke(self.queue, m.queue + 24, self.ev)
        self.invoke(self.pump, m.handler)
        assert len(self.jobs) == n + 1
        assert m.rd(self.slot, 40) == pack(1, self.channel) + self.handle
        assert m.rq(self.channel + 0x188) == 1

    def poll(self):
        m = self.m
        m.wr(self.ev, pack(HIGH, 1))
        self.invoke(self.tick, self.manager, self.ev)
        out = self.requests()
        self.invoke(self.pump, m.handler)
        return out

    def rejected_offer(self):
        # Send a valid result on the old sender after removal. The caller owns SendError.
        m = self.m

        def block(data):
            ptr = m.new(len(data), 8) if self.player else m.alloc(len(data))
            m.wr(ptr, data)
            return ptr

        data = b"".join(
            pack(1, block(struct.pack("<Qd", 17, v)), 1) + struct.pack("<ddII", 12.5, 10.0, 1, 0)
            for v in (3.0001, 4.0)
        )
        payload = block(data)
        vec = pack(2, payload, 2)
        if self.player:
            self.send.inject(m, self.sender, self.channel, block(vec), failed_vec=vec)
        else:
            out = m.alloc(24)
            self.invoke(self.send, out, self.sender, block(vec))
            assert m.rd(out, 24) == vec
        assert m.rd(payload, len(data)) == data

    def case(self, action, pending):
        m = self.m
        self.start()
        self.deliver(3.0)
        assert self.poll() == [(34, 7, "3.00"), (32, 7)]
        self.saved(False)
        [s] = rows(m, self.bot + 56, 88)
        winner = m.rq(s + 16)
        self.start()
        assert self.jobs[1][:3] == ((7, 101, 3, 10, 5, 5), 0, 0)
        if pending:
            self.deliver(3.0001)
        else:
            self.sent = {}
        self.watch = {**self.sent, winner: ("prior_winner", 16)}
        self.sites.clear()
        self.remote(
            *{"soldier": (14, 101), "player": (14, 7), "same": (10, 42, 7, 3), "harder": (10, 42, 7, 1000)}[
                action
            ]
        )
        stale_rx = m.rq(self.channel + 0x188)
        bots = rows(m, self.manager + 24, 120)
        old_mem = [m.u32(p) for b in bots for p in rows(m, b + 56, 88)]
        assert len(bots) == int(action != "player")
        assert self.handles == ([] if action == "soldier" else [302])
        assert stale_rx == int(action == "soldier")
        assert old_mem == ([101] if action == "soldier" else [])
        assert self.freed == (
            []
            if action == "soldier"
            else (["tokens0", "tokens1", "population", "prior_winner"] if pending else ["prior_winner"])
        )
        if not self.player:
            assert self.sites == (
                {"soldier": ["0x47a5f8"], "player": ["0x47a5f8", "0x47a5a9", "0x480820", "0x404df0"]}.get(
                    action, ["0x4790a0", "0x4790ba", "0x4790c4", "0x404df0", "0x4790ce"]
                )
            )
        if not pending:
            if action == "soldier":
                self.deliver(3.0001)
                self.watch.update(self.sent)
            else:
                self.rejected_offer()
        print(
            "send",
            "before, OK" if pending else ("after, OK" if action == "soldier" else "after, SendError(Vec)"),
        )
        print(action, "rx", stale_rx, "memory", old_mem, "drop", self.freed, "sites", self.sites)
        posted = self.poll()
        assert posted == ([(34, 7, "3.00"), (32, 7)] if action == "soldier" else [])
        assert self.joins == ([301, 302] if action == "soldier" else [301])
        if action == "soldier":
            self.saved(True)
            assert self.freed == ["prior_winner"]
            assert m.rd(s + 80, 1) == b"\1"
        if action == "player":
            self.remote(10, 42, 7, 1000)
        [self.bot] = rows(m, self.manager + 24, 120)
        self.slot = self.bot + 8
        self.start()
        job, n, through, buf = self.jobs[-1]
        assert job == (
            (7, 101, 3, 10, 5, 5) if action in ("soldier", "same") else (7, 101, 1000, 50, 5, 200)
        )
        assert (n, through) == ((2, 1) if action == "soldier" else (0, 0))
        if n:
            assert (
                m.rq(s + 72) == 0
                and buf == struct.unpack("<3Q", self.vec)[1]
                and m.rd(buf, 96) == self.data
            )
        print(
            action,
            "post",
            posted,
            "joins",
            self.joins,
            "detach_or_retire",
            self.handles,
            "next job",
            job,
            "population",
            n,
            "through",
            through,
        )
        return stale_rx, old_mem, posted, job, n, through


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert hashlib.sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    print("Linux", SHA256)
    for pending in (True, False):
        for action in ("soldier", "player", "same", "harder"):
            result = Pending(None).case(action, pending)
            gc.collect()
            if args.player:
                assert Pending(args.player).case(action, pending) == result
                gc.collect()
    print("PASS 8 cases", "including player comparison" if args.player else "on original")


if __name__ == "__main__":
    main()
