#!/usr/bin/env python3
"""Compare Linux LAN refresh and destruction on real exit and backend paths.

Use synthetic clocks, UDP, empty screen and broker state and two extra owners.
Execute the guest's parsing, table, room lookup and release instructions.
--previous targets the player that dropped its fields in physical offset order.
"""

import gc
import json
from struct import pack

from campaign_dispatch import calls
from lan_lifetime_oracle import NS, address
from lan_retention import CLOSED, Guest
from lan_tick_return import LAN, method
from legacy_room import comparison_images
from linux_oracle import ROOT, _require as check
from player_machine import DI
from room_lookup_oracle import socket

EXCLUSIVE = (1 << 64) - 1
CMD = b"exit_lan_lobby"
SERVER = "graphwar_game_server::GraphwarGameServer"
CLIENT = "graphwar_game_client::GraphwarGameClient"
CELL = "core::cell::RefCell<gw2_rebuild::graphwar_backend::GraphwarBackend>"


def backend_slow(m):
    if any(n.endswith("::GraphwarBackend>>>::drop_slow") for _, n in m.symbols):
        return m.pick("::rc::Rc<" + CELL + ">>::drop_slow")
    # The legacy name erases T. Require the actual disconnect and stop edges.
    pair = [method(m, CLIENT, "disconnect"), method(m, SERVER, "stop")]
    entries = [
        entry
        for entry in m.sites("alloc::rc::Rc<T,A>::drop_slow")
        if [pc for _, _, pc in calls(m, entry) if pc in pair] == pair
    ]
    check(len(entries) == 1, ("backend drop_slow", entries))
    return entries[0]


class Cache(Guest):
    def __init__(self, path):
        super().__init__(path, False)
        self.key = self.alloc(32)
        self.cmd = self.alloc(len(CMD))
        self.wr(self.cmd, CMD)
        if self.command:
            (bias,) = [
                b for b in (0, 0x1500) if self.rq(self.root + b + 0x168) == self.owner
            ]
            self.exit = method(
                self, "graphwar_root_node::GraphwarRootNode", "process_button_pressed"
            )
            self.inner = self.pick("::rc::RcInner<" + CELL + ">>")
            self.slow = backend_slow(self)
            self.lookup = method(self, LAN, "get_game_info")
            self.setter = method(self, LAN, "set_room_info")
        else:
            bias = 0x1500
            self.root = self.alloc(5896)
            self.wr(self.root + bias + 0x168, pack("<Q", self.owner))
            self.exit, self.inner, self.slow = 0x3B0830, 0x3B7DD0, 0x525F60
            self.lookup, self.setter = 0x457110, 0x4572C0
            check(self.rq(0x9BAAB8) == 0x514D20 and self.rq(0x9BA7A0) == self.slow)
        self.mode = self.root + bias + 0x204
        self.cleanup = None
        free = self.one("__rustc::__rust_dealloc")
        original = self.hooks[free]

        def release(u):
            if self.release is not None:
                self.refresh.append(
                    (self.rq(self.table + 24), self.rq(self.target + 8))
                )
            if self.cleanup is not None:
                self.record(u.reg_read(DI))
            return original(u)

        self.hooks[free] = release
        # Warm the process-wide stdout buffer on an empty cache before tracking ownership.
        self.start("")
        self.failure = "recv"
        self.tick()
        check(
            self.steps.count("close") == 1 and list(self.blocks.values()) == [(1024, 1)]
        )
        self.stdout = self.blocks.copy()
        self.invoke(self.exit, self.root, self.cmd, len(CMD))
        check(self.rq(self.slot) == self.empty and self.stdout == self.blocks)

    def host(self, u, name):
        if name == "close" and self.cleanup is not None:
            self.record("close")
        return super().host(u, name)

    def record(self, item):
        self.cleanup.append((item, self.rq(self.owner + 16)))

    def find(self, src):
        self.wr(self.key, src)
        return self.invoke(self.lookup, self.slot, self.key)

    def row(self, src, name, port):
        p = self.find(src)
        check(p and self.rd(p - 32, 32) == src, "row key")
        ptr = self.rq(p + 8)
        check(self.rq(p + 16) == len(name) and self.rd(ptr, len(name)) == name, "name")
        ip, _, flow, scope = address(src)
        check(address(self.rd(p + 24, 32)) == [ip, port, flow, scope], "room address")
        check(
            self.rd(p + 72, 12) == pack("<QI", *divmod(self.now, NS)),
            "receive timestamp",
        )
        ctrl = self.rq(self.table)
        check(0 < ctrl - p + 32 <= 480 and (ctrl - p + 32) % 120 == 0, "borrowed row")
        return p, ptr

    def build(self, raw):
        self.start("")
        a, b = [socket("fe80::1", 4321, 2, scope) for scope in (4, 5)]
        self.tick((a, raw.replace(b"LAN", b"one")))
        self.tick((b, raw.replace(b"LAN", b"two")))
        p, pa = self.row(a, b"one", 35245)
        _, pb = self.row(b, b"two", 35245)
        check(self.rq(self.table + 8) == 3 and self.rq(self.table + 24) == 2)
        table = self.rq(self.table) - 480
        check(self.blocks[table] == (500, 16))
        self.now += 10 * NS
        self.refresh, self.target = [], p
        self.release = []
        self.tick((a, raw.replace(b"LAN", b"updated").replace(b"35245", b"35246")))
        check(
            self.steps == ["now", "recv", "now", "now", "now", "now"], "refresh clock"
        )
        check(
            self.release[:2] == [(pa, b"one"), (pb, b"two")], "replacement before TTL"
        )
        self.release = None
        check(self.rq(self.table + 24) == 1 and not self.find(b), "expired row")
        q, qa = self.row(a, b"updated", 35246)
        check(p == q and qa != pa, "same bucket, new owned name")
        check(
            self.refresh[:2] == [(2, qa), (1, qa)],
            "installed before either destruction",
        )
        self.tick((b, raw.replace(b"LAN", b"second")))
        r, qb = self.row(b, b"second", 35245)
        check(self.row(a, b"updated", 35246) == (q, qa))
        # Give the host its own name so moving it across the table drop is observable.
        name, local = self.alloc(24), self.new(6, 1)
        self.wr(local, b"PUBLIC")
        self.wr(name, pack("<3Q", 6, local, 6))
        self.wr(self.STACK_BASE + self.STACK_SIZE - 0x2000, pack("<4Q", 0, 1, 2, 1))
        self.invoke(self.setter, self.slot, name, 1, 2, 35245, 1)
        check(
            self.rq(self.slot + 8) == local
            and set(self.blocks) == set(self.stdout) | {local, qa, qb, table}
        )
        names = [qa, qb] if q > r else [qb, qa]
        return local, names + [table]

    def trial(self, raw, via, failed, previous):
        self.wr(self.owner, pack("<3Q", 1, 1, 0))
        local, rooms = self.build(raw)
        if failed:
            saved = self.rd(self.slot, 184)
            self.failure = "recv"
            self.now += 10 * NS
            self.tick()
            check(
                self.steps.count("close") == 1 and self.u32(self.slot + 184) == CLOSED
            )
            self.tick()
            check(self.steps == ["now", "now"] and self.rq(self.table + 24) == 2)
            check(self.rd(self.slot, 184) == saved and self.rq(self.slot) != self.empty)
        self.cleanup = []
        close = [] if failed else ["close"]
        names = [local] + rooms if previous else rooms + [local]
        if via == "button":
            self.wr(self.mode, b"\x02")
            self.invoke(self.exit, self.root, self.cmd, len(CMD))
            check(
                self.rd(self.mode, 1) == b"\0" and self.rq(self.slot) == self.empty,
                "exit",
            )
            check(self.rq(self.owner + 16) == 0, "backend borrow")
            count = len(self.cleanup)
            self.invoke(self.exit, self.root, self.cmd, len(CMD))
            check(count == len(self.cleanup), "repeated exit")
            expected, borrow = close + names, EXCLUSIVE
        else:
            # The final strong count is gone. Keep a Weak, config and subscriptions.
            self.wr(self.owner, pack("<4Q", 0, 2, 0, 2))
            self.wr(self.owner + 0x78, pack("<Q", 4 if self.legacy else EXCLUSIVE - 1))
            refs = []
            for off in (0x1E8, 0x1F0):
                ref = self.alloc(24)
                self.wr(ref, pack("<3Q", 2, 1, 0))
                self.wr(self.owner + off, pack("<Q", ref))
                refs.append(ref)
            if via == "slow":
                holder = self.alloc(8)
                self.wr(holder, pack("<Q", self.owner))
                self.invoke(self.slow, holder)
            else:
                self.invoke(self.inner, self.owner)
            check(self.rq(self.owner + 8) == 2 - int(via == "slow"))
            check(all(self.rq(ref) == 1 for ref in refs), "ancillary Rc counts")
            expected, borrow = (names + close if previous else close + names), 0
        want = [(item, borrow) for item in expected]
        check(
            self.cleanup == want and self.blocks == self.stdout,
            (via, failed, self.cleanup, want, self.blocks),
        )
        self.cleanup = None


def main():
    paths = comparison_images(__doc__)
    raw = next(
        x[3]
        for line in (ROOT / "fixtures/lan_lifetime_truth.jsonl")
        .read_text()
        .splitlines()
        for x in json.loads(line)["steps"]
        if x[0] == "send"
    ).encode()
    for path, previous in [(None, False), *paths.items()]:
        m = Cache(path)
        for via in ("button", "inner", "slow"):
            for failed in (False, True):
                m.trial(raw, via, failed, previous)
        print(
            f"button={m.exit:#x} inner={m.inner:#x} slow={m.slow:#x} previous={previous}: 6 traces"
        )
        del m
        gc.collect()
    print(
        "PASS refresh and LAN teardown,",
        len(paths) - sum(paths.values()),
        "players,",
        sum(paths.values()),
        "previous controls",
    )


if __name__ == "__main__":
    main()
