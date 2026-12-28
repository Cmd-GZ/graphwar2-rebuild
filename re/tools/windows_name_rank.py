#!/usr/bin/env python3
"""Exercise the Windows 2.0.60 name and rank handlers in a real replay-client table."""

import argparse

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import x86_const as x

from linux_oracle import LinuxOracle
from name_rank_dispatch import A, MASK, Room
from windows_broker_oracle import address
from windows_machine import WindowsMachine
from windows_pe_check import IMAGE_BASE as B


class WindowsRoom(WindowsMachine):
    ARENA = 64 << 20
    u32 = LinuxOracle.u32

    def __init__(self):
        super().__init__()
        self.frees = set()
        tls = self.alloc(16)
        for rva, fragment, value in (
            (0xE2700, "thread_local2os20Storage", tls),
            (0x12F2D10, "Instant3now", (321, 654321)),
        ):
            assert any(fragment in n for n in self.text[B + rva])
            self.hook(B + rva, lambda *_, value=value: value)
        for sym in ("dealloc", "realloc"):
            (target,) = [
                p
                for p, names in self.text.items()
                if any(n.endswith("___rust_" + sym) for n in names)
            ]
            self.uc.hook_add(UC_HOOK_CODE, self.free_record, begin=target, end=target)
        self.blocks = self.memory_imports()
        self.ctor = self.method(
            ("graphwar_game_client", "GraphwarGameClient"), "new", 0x1325D0
        )
        self.pump = self.method(
            ("graphwar_event_handler", "GraphwarEventHandler"),
            "process_events",
            0x134690,
        )
        kind = ("graphwar_remote_event_handler", "GraphwarRemoteEventHandler")
        self.up = self.method(kind, "handle_client_remote_event", 0x197680)
        self.remote = self.method(kind, "handle_server_remote_event", 0x19B180)

    def free_record(self, uc, *_):
        ptr = uc.reg_read(self.ARGS[0])
        assert ptr in self.blocks and ptr not in self.frees
        self.frees.add(ptr)

    def new(self, cap, align):
        p = self.alloc(cap, align)
        self.blocks[p] = cap, align
        return p

    def invoke(self, address, *args):
        if address == self.up:
            cid, event, stream, queue_ref, weak = args
            assert queue_ref == self.client and weak == self.modules
            self.wq(self.SP + 40, weak)
            args = cid, event, stream, self.rq(queue_ref)
        return super().invoke(address, *args)

    def open_client(self):
        self.client, endpoint = self.alloc(72), self.alloc(32)
        self.wr(endpoint, address(0))
        self.invoke(self.ctor, self.client, endpoint, 0, 0)
        self.handler, self.queue, self.modules = (
            self.client + 8,
            self.rq(self.client),
            self.client + 64,
        )
        assert self.rq(self.handler) == self.queue and self.rq(self.queue) == 24
        assert (
            self.rq(self.rq(self.modules) + 48) == 22 and self.rq(self.queue + 48) == 1
        )
        self.invoke(self.pump, self.handler)
        assert self.rq(self.queue + 48) == 0


class WindowsTrace(Room):
    def __init__(self):
        self.arm, self.path, self.role, self.arch = False, None, "split", "windows"
        g = self.g = WindowsRoom()
        self.up, self.pc, self.args = g.up, x.UC_X86_REG_RIP, g.ARGS
        (panic,) = [
            p
            for p, names in g.text.items()
            if any(n.endswith("22panic_already_borrowed") for n in names)
        ]
        assert panic == B + 0x135F430
        add = g.method(
            ("graphwar_event_queue", "GraphwarEventQueue"), "add_event", 0x18C9C0
        )
        self.add = add
        for p, fn in ((add, self.publish), (panic, self.stop)):
            g.uc.hook_add(UC_HOOK_CODE, fn, begin=p, end=p)

        self.inline = set()
        self.rank_extent = ()
        self.callbacks = {}
        for owner, setter in (("Player", None), ("Name", 0x1739A0), ("Rank", 0x11C640)):
            pair = (f"graphwar_{owner.lower()}_manager", f"Graphwar{owner}Manager")
            prefix = "_ZN12graphwarrust" + "".join(
                f"{len(part)}{part}"
                for part in (*pair, "subscribe_to_events_event_handler")
            )
            self.callbacks[owner] = {
                p
                for p, names in g.text.items()
                if any(n.startswith(prefix) for n in names)
            }
            assert len(self.callbacks[owner]) == 2
            if setter:
                p = g.method(pair, f"set_{owner.lower()}", setter)
                g.uc.hook_add(UC_HOOK_CODE, self.call, owner, begin=p, end=p)
        self.event, self.stream = g.alloc(72), g.alloc(16)
        g.uc.hook_add(
            UC_HOOK_MEM_READ, self.read, begin=self.event, end=self.event + 71
        )
        g.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.append, begin=g.HEAP, end=g.END + g.ARENA - 1
        )
        self.hooks = []
        self.logs = {}
        self.stops = []
        self.active = False
        print(
            self.arch,
            g.pe.sha256,
            self.role,
            "RVA",
            hex(self.up - B),
            hex(g.remote - B),
        )

    only_length = False

    def changed(self, u, op, p, n, v, owner):
        if not (
            self.active
            and self.only_length
            and self.changing
            and owner == "Name"
            and p == self.rc[owner] + 16
            and v & MASK == MASK
        ):
            return super().changed(u, op, p, n, v, owner)
        self.changing = False
        try:
            super().changed(u, op, p, n, v, owner)
        finally:
            self.changing = True
        assert not self.injected and self.g.rq(self.event + 24) == 6
        before = self.g.rd(self.event, 72)
        self.g.wq(self.event + 24, 3)
        after = self.g.rd(self.event, 72)
        assert before[:24] == after[:24] and before[32:] == after[32:]
        self.injected = True

    def length_only(self):
        self.open()
        self.step(13, A)
        self.only_length = True
        for tag in (59, 60):
            self.step(tag, ("ABCDEF", 7), changing=True)
        self.only_length = False
        values = [row[-1][0] for row in self.queued()[1:]]
        assert values == [b"ABCDEF", b"ABC"]
        print("length alone at Name lock, 59 60", *values)

    def call(self, u, pc, n, owner):
        if owner == "Name":
            ret = self.g.rq(u.reg_read(x.UC_X86_REG_RSP))
            assert ret - B - 5 == {59: 0x198E48, 60: 0x19B44E}[self.tag]
        super().call(u, pc, n, owner)

    def anchors(self):
        for tag, early, late in (
            (
                59,
                [
                    (0, 0x1976A2),
                    (8, 0x197874),
                    (16, 0x197878),
                    (24, 0x197887),
                    (32, 0x197893),
                ],
                [],
            ),
            (
                60,
                [(0, 0x19B1B2), (32, 0x19B3F0), (8, 0x19B3F3), (16, 0x19B3F7)],
                [(24, 0x19B434), (8, 0x19B43D), (16, 0x19B43D)],
            ),
        ):
            for rejected in (None, "Name"):
                ops, sites = self.logs[tag, False, rejected]
                fields = [
                    (offset, int(pc, 16))
                    for (s, offset), pc in zip(ops, sites, strict=True)
                    if s == "input"
                ]
                assert fields == early + ([] if rejected else late)
                if tag == 59:
                    assert sites[ops.index(("Player", "lock"))] == "0x1978cc"
                if not rejected:
                    assert int(sites[ops.index(("Name", "lock"))], 16) == (
                        0x198E1B if tag == 59 else 0x19B425
                    )
                    assert int(sites[ops.index(("call", "Name"))], 16) == 0x1739A0
                    assert int(sites[ops.index(("Queue", "lock"))], 16) == 0x173A09
                    assert int(sites[ops.index(("publish", "Name"))], 16) == 0x18CA84

    def log(self, u, a, b):
        self.ops.append((a, b))
        self.sites.append(hex(u.reg_read(self.pc) - B))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    opts = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    trace = WindowsTrace()
    trace.run(opts.negative)
    trace.anchors()
    trace.length_only()
    for key in (
        (59, False, None),
        (59, False, "Name"),
        (60, False, None),
        (60, False, "Name"),
    ):
        ops, sites = trace.logs[key]
        print(
            key,
            *(
                f"{pc}/{name}:{offset}"
                for pc, (name, offset) in zip(sites, ops, strict=True)
            ),
        )
