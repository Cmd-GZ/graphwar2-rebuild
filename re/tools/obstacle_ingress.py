#!/usr/bin/env python3
"""Compare four Linux client obstacle entries before manager lookup and at return.

Use the client and observations from obstacle_pending_pair. Change the caller's
event payload only in a separate timing control. Panic cases stop on entry.
"""

import argparse
import gc
from functools import cached_property
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

from history_recording_pair import REGISTRY, RoomSymbols, arm_owner, arm_targets
from legacy_manager_sites import legacy_manager, rc_drop
from obstacle_pending_pair import (
    A,
    B,
    WALL,
    BORROW,
    HIGH,
    Boundary,
    VM,
    queue,
    tick,
)
from player_machine import DI, IP, player_elf_machines, rustc_196

# Seed the bitmap and one future bucket before each group.
SEED = [(40, WALL), queue(B, 8)]
ADD = pack("<3d", 9.0, -0.0, 0.625)
CASES = [(39, b""), (40, ADD), (41, A), queue(B, 9), (41, B)]
LOC = {
    "missing": ("remote_event_handler", (677, 688, 699, 719), 107),
    "manager": ("remote_event_handler", (678, 689, 700, 720), 53),
    "queue": ("obstacle_manager", (254, 259, 264, 269), 26),
}
READ = {
    39: (),
    40: (0x3E40E4, 0x3E40E4, 0x3E40F0),
    41: (0x3E2E6B, 0x3E2E6B, 0x3E2E77),
    42: (0x3E364D, 0x3E364D, 0x3E3659, 0x3E3667),
}


class Ingress(VM):
    busy_queue = False
    active = False

    @cached_property
    def legacy(self):
        return legacy_manager(self, "graphwar_game_client::GraphwarGameClient")

    @cached_property
    def legacy_getters(self):
        # The old names erase the concrete type. Use actual registry owners.
        owners = RoomSymbols.legacy_module_types(self, symbols=self.symbols)
        registry = self.rq(self.modules)
        result = {}
        for pc in self.sites(REGISTRY + "::get_module_wk"):
            rc = self.invoke(pc, self.modules)
            assert self.rq(registry + 16) == 0
            if rc:
                key = f"::get_module_wk::<{arm_owner(owners[rc])}>"
                assert key not in result and self.rq(rc) == 2
                result[key] = pc
                self.wr(rc, pack("<Q", 1))
        return result

    def pick(self, key):
        if not self.legacy:
            return super().pick(key)
        owner = "gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager"
        if key == "::graphwar_obstacle_manager::GraphwarObstacleManager>>>::drop_slow":
            return rc_drop(self, self.one(owner + "::new"))
        if key == "::GraphwarObstacleManager>::new::{closure#1}":
            return self.one(owner + "::new::{{closure}}")
        if key == "::GraphwarObstacleData>::draw_circle":
            return self.one(
                "gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleData::draw_circle"
            )
        if key == f"core::ptr::drop_in_place::<{arm_owner('GraphwarGameClient')}>":
            return self.one(key.replace("::<", "<"))
        if key == "core::panicking::panic_fmt":
            return self.one(key)
        if isinstance(key, str) and key.startswith("::get_module_wk::<"):
            return self.legacy_getters[key]
        [pc] = arm_targets(self.symbols, key)
        return pc

    def __init__(self, path):
        super().__init__(path, 77)
        self.ptr = self.event(39, b"")
        self.uc.hook_add(
            UC_HOOK_MEM_READ, self.read_event, begin=self.ptr, end=self.ptr + 71
        )
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.refs, begin=self.m - 24, end=self.m - 24
        )
        self.watch(self.get_obstacles, self.lookup)
        if not self.ref:
            drop = "drop_in_place" if rustc_196(path) else "drop_glue"
            separator = "" if self.legacy else "::"
            name = f"core::ptr::{drop}{separator}<gw2_rebuild::graphwar_event::GraphwarEvent>"
            for pc in self.sites(name):
                self.watch(pc, self.dropped)
        self.uc.ctl_flush_tb()
        self.run(SEED)

    def read_event(self, u, kind, addr, n, value, _):
        if self.active:
            self.timeline.append(("read", addr - self.ptr, n))
            self.loads.append(u.reg_read(IP))

    def refs(self, u, kind, addr, n, value, _):
        if self.active:
            assert n == 8
            self.timeline.append(("strong", value))

    def change(self, u, kind, addr, width, value, label):
        super().change(u, kind, addr, width, value, label)
        if self.active and label == "manager":
            self.timeline.append(("exclusive", value))

    def lookup(self, u, pc, n, _):
        if self.active:
            assert u.reg_read(DI) == self.modules
            self.timeline.append(("lookup",))
            if self.swap:
                self.wr(self.ptr + 8, self.swap)

    def dropped(self, u, pc, n, _):
        if self.active and u.reg_read(DI) == self.ptr:
            self.timeline.append(("drop",))

    def observe(self, u, pc, size, name):
        if self.busy_queue and name in ("x", "y", "r", "hit"):
            # The base observer only admits a free queue here. Also allow
            # the synthetic external reader while keeping its other checks.
            assert self.u32(self.arc + 16) == 0 and self.rq(self.queue + 16) == 1
            assert self.rq(self.m - 8) == BORROW and self.rq(self.m - 24) == 2
            self.calls.append(name)
        else:
            super().observe(u, pc, size, name)

    def receive(self, cmd, mode, previous):
        self.reset()
        tag, data = cmd
        before = self.mask(), self.state()
        self.wr(self.ptr, (pack("<Q", HIGH + tag) + data).ljust(72, b"\0"))
        self.busy_queue = mode == "queue"
        if mode in LOC:
            addr = {
                "queue": self.queue + 16,
                "manager": self.m - 8,
                "missing": self.modules,
            }[mode]
            self.wr(addr, pack("<Q", BORROW if mode == "missing" else 1))
        self.timeline, self.loads, self.active = [], [], True
        self.swap = b""
        if mode == "swap":
            self.swap = (A if data[:24] == B else B) + (
                pack("<I", 777) if tag == 42 else b""
            )
            assert data and data != self.swap
        hit = (
            tag == 41
            and data == B
            and mode not in ("manager", "missing", "fixed-after")
        )
        failed = mode in LOC and not hit
        try:
            self.invoke(self.remote, self.ptr, self.client, self.modules)
        except Boundary as e:
            assert failed
            why, file, line, col = e.args
            module, lines, column = LOC[mode]
            assert why == (
                "called `Option::unwrap()` on a `None` value"
                if mode == "missing"
                else "borrow"
            )
            assert file == "src/graphwar_" + module + ".rs"
            if self.ref:
                assert (line, col) == (lines[tag - 39], column)
        else:
            assert not failed
        self.active = False
        assert self.rd(self.ptr + 8, len(data)) == (self.swap or data)
        if self.ref:
            assert tuple(self.loads) == (0x3E284E, *READ[tag])
        order = [
            ("read", i, min(8, len(data) + 8 - i)) for i in range(0, 8 + len(data), 8)
        ]
        order.append(("lookup",))
        if mode != "missing":
            order.append(("strong", 2))
        if mode not in ("missing", "manager"):
            order.append(("exclusive", -1))
        if not failed:
            order.extend([("exclusive", 0), ("strong", 1)])
            if previous and tag == 39:
                order.extend([("drop",), ("read", 0, 8)])
        assert self.timeline == order, (mode, tag, self.timeline, order)
        assert self.published == ([] if failed or hit else [cmd])
        assert ("hit" in self.calls) == hit
        assert self.u32(self.arc + 16) == int(mode == "queue" and tag == 39)
        mask, pending = self.mask(), self.state()
        edited = mode not in ("manager", "missing") and not hit
        assert (mask != before[0]) == (edited and tag != 42)
        saved = dict(before[1])
        if tag == 42 and edited:
            saved[9] = (4, [B])
        assert pending == saved
        if not failed:
            if self.busy_queue:
                assert self.rq(self.queue + 16) == 1
                self.wr(self.queue + 16, bytes(8))
            self.invoke(self.pump, self.handler)
        return mask, pending, self.published, self.calls, self.changes


def run(path, previous=False):
    vm = Ingress(path)
    rows = []
    for mode in ("fixed", "swap"):
        for cmd in CASES:
            if mode == "swap" and cmd[0] == 39:
                continue
            if rows:
                vm.run([(39, b""), (40, WALL)])
                if 9 in vm.pending():
                    vm.run([tick(9), (39, b""), (40, WALL)])
            rows.append(vm.receive(cmd, mode, previous))
    # Suppression can return successfully even when the event queue
    # already has a reader. A second equal key survives the first tick.
    vm.run([queue(B, 9)])
    for t in (8, 9):
        rows.append(vm.receive((41, B), "queue", previous))
        changes = vm.run([tick(t)])
        assert changes[0] == [tick(t), (41, B)]
        rows.append(changes)
    assert not vm.pending()
    vm.run([(39, b""), (40, WALL)])
    rows.append(vm.receive((41, B), "fixed-after", previous))
    gc.collect()
    for mode in LOC:
        for cmd in CASES:
            if mode == "queue" and cmd == (41, B):
                continue
            vm = Ingress(path)
            rows.append(vm.receive(cmd, mode, previous))
            del vm
            gc.collect()
    assert len(rows) == 28
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--previous", type=Path, action="append", default=[])
    a = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    machines = player_elf_machines(a.player, a.previous)
    if set(machines.values()) != {62}:
        p.error("expected at least one Linux x86-64 player")
    truth = run(None)
    for path in machines:
        previous = path in a.previous
        assert run(path, previous) == truth
        print(
            "matched",
            path.name,
            "28 states, 14 stopped before unwind, trailing tag-39 drop",
            previous,
        )


if __name__ == "__main__":
    main()
