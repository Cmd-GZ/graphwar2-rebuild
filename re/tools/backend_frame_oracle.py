#!/usr/bin/env python3
"""Compare backend frame gates and room field reads on both supplied 2.0.60 ELFs.

Script the replay, game client and broker callbacks. Keep the module table,
port query, room setter and LAN polling code. No OS networking.
"""
from itertools import product

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

from backend_lan_oracle import Publish
from lan_lifetime_oracle import EMPTY
from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, targets

OUT = ROOT / "fixtures/backend_frames.jsonl"
MANAGERS = ("gamestate", "mode", "turn", "player")


class Frames(Publish):
    def __init__(self, engine):
        super().__init__(engine)
        self.cells = {name: getattr(self, name) + 16 for name in ("modules", *MANAGERS)}
        if not self.arm:
            assert [engine.rq(addr) for addr in (0x9bac98, 0x9bc468, 0x9bbd10, 0x9bbd40, 0x9bbd70)] == [
                0x3c2530, 0x518400, 0x4572c0, 0x457790, 0x4588d0]
        self.hook(0x3d7380, 0x3d9e1c, self.replay)
        self.hook(0x4588d0, 0x48a078, self.broker)
        for cls, _, _, get, _ in targets("arm64" if self.arm else "x86"):
            key = cls.removeprefix("Graphwar").removesuffix("Manager").lower()
            if key in MANAGERS:
                self.watch(UC_HOOK_CODE, get, "get:" + key)
        for x86, arm, name in ((0x44f2b0, 0x482a5c, "port"), (0x462c10, 0x49a0a8, "turn"),
                               (0x4572c0, 0x3ddeb4, "set"), (0x457790, 0x3de310, "lan")):
            self.watch(UC_HOOK_CODE, arm if self.arm else x86, name)
        for key, addr in self.cells.items():
            self.uc.hook_add(UC_HOOK_MEM_WRITE, self.write_guard, key, begin=addr, end=addr)
        for ptr, field in [(self.gamestate + 0x138, "state"), (self.gamestate + 0x28, "length"),
                           (self.gamestate + 0x20, "name"), (self.gamestate + 0x136, "lock"),
                           (self.player + 0x48, "count"), (self.mode + 0x31, "axis"),
                           (self.mode + 0x32, "function"), (self.mode + 0x30, "time")]:
            self.watch(UC_HOOK_MEM_READ, ptr, field)

    def watch(self, kind, addr, label):
        self.uc.hook_add(kind, self.visit, label, begin=addr, end=addr)

    def visit(self, *args):
        self.record(args[-1])

    def record(self, label):
        # The ARM build loads the length before writing -1, but loads the
        # non-empty string pointer and copies its bytes under that guard.
        active = {k: self.e.rq(p) for k, p in self.cells.items() if self.e.rq(p)}
        minus_one = (1 << 64) - 1
        expected = {}
        if label.startswith("get:"):
            assert self.arg(0) == self.modules + 24
            expected = {"modules": 1}
        elif label == "turn":
            assert self.arg(0) == self.turn + 24
            expected = {"turn": 1}
        elif label == "name" or (label == "length" and not self.arm):
            expected = {"gamestate": minus_one}
        assert active == expected, (self.arm, label, active)
        self.events.append(label)

    def write_guard(self, uc, op, address, size, value, key):
        assert size == 8 and address == self.cells[key]
        self.writes.append((key, value))

    def process_client(self):
        self.record("client")
        super().process_client()

    def replay(self):
        assert self.arg(0) == self.backend and self.arg(1) == self.backend + 0x1e0
        self.record("replay")

    def broker(self):
        assert self.arg(0) == self.backend + 0x228
        self.record("broker")

    def case(self, client, replay, lan, server, setup, port, broker):
        e, b = self.e, self.backend
        self.events, self.writes = [], []
        e.wq(b, 0 if replay else 2)
        e.wq(b + 0x228, int(broker))
        previous = e.rq(self.slot)
        if not lan:
            e.wq(self.slot, EMPTY)
        self.frame([1 if setup else 2, "房间", 2, 1, 2, 3, 0, 1],
                   21000 if port else None, client=client, server=server)
        if not lan:
            e.wq(self.slot, previous)
        writes = []
        for ev in self.events:
            if ev.startswith("get:"):
                writes += [("modules", 1), ("modules", 0)]
            elif ev == "name":
                writes += [("gamestate", -1), ("gamestate", 0)]
            elif ev == "turn":
                writes += [("turn", 1), ("turn", 0)]
        assert self.writes == writes, (self.events, self.writes)
        assert not any(e.rq(addr) for addr in self.cells.values())
        return dict(client=client, replay=replay, lan=lan, server=server, setup=setup,
                    port=port, broker=broker, events=self.events)

    def matrix(self):
        rows = [self.case(*args) for args in product((False, True), repeat=7)]
        self.e.wq(self.backend + 0x228, 0)
        self.e.wq(self.backend, 2)
        self.stop()
        return rows


def main():
    write = fixture_mode(__doc__)
    rows = Frames(LinuxOracle()).matrix()
    assert rows == Frames(AndroidOracle()).matrix()
    for event, n in (("client", 64), ("replay", 32), ("broker", 64), ("lan", 64),
                     ("get:gamestate", 16), ("port", 8), ("set", 4)):
        assert sum(event in r["events"] for r in rows) == n
    print(len(rows), "slot combinations per ELF,", sum(len(r["events"]) for r in rows), "visits")
    print("All enabled:", *rows[-1]["events"])
    jsonl(OUT, rows, write)


if __name__ == "__main__":
    main()
