#!/usr/bin/env python3
"""Observe the Linux life and position manager drops with shared and last owners.

Run the RefCell Any destructor and the final Rc slow path separately. Give
the Arc, queue, callback Weak and manager-local death table different lifetimes.
This is a controlled destructor test, not a replay of real worker scheduling.
"""

import argparse
import gc
from itertools import product
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_MEM_WRITE

from campaign_dispatch import calls
from legacy_room import RequestRoom
from result_authority_player import OriginalRoom
from linux_oracle import REF_DIR, _require as check
from player_machine import DI, Machine, player_elf_machines, rustc_196


def entries(vm, life, reference):
    size = 80 if life else 32
    if reference:
        table, body, type_id, slot, slow = (
            (0x9584D8, 0x47B700, 0x47AB60, 0x9BAE88, 0x526390)
            if life
            else (0x9585F8, 0x47CA10, 0x47AAE0, 0x9BAD10, 0x5271F0)
        )
        check(vm.rq(table + 24) == type_id and vm.rq(slot) == slow)
        check(vm.rq(0x9BB9E0 if life else 0x9BB9D8) == (0x43D380 if life else 0x43D490))
    else:
        name = (
            "graphwar_life_manager::GraphwarLifeManager"
            if life
            else "graphwar_plane_pos_manager::GraphwarPlanePosManager"
        )
        owner = "gw2_rebuild::" + name
        cell = f"core::cell::RefCell<{owner}>"
        body = vm.pick(cell + ">")
        check(
            any(p == body and n.startswith("core::ptr::drop_") for p, n in vm.symbols)
        )
        typed = f"::rc::Rc<{cell}>>::drop_slow"
        if any(n.endswith(typed) for p, n in vm.symbols):
            slow = vm.pick(typed)
        else:
            check(rustc_196(vm.binary_file), "unknown compiler without typed slow drop")
            sites = set(vm.sites("alloc::rc::Rc<T,A>::drop_slow"))
            matching = [
                p for _, _, p in calls(vm, vm.one(owner + "::new")) if p in sites
            ]
            check(len(matching) == 1, ("legacy constructor cleanup", matching))
            slow = matching[0]
            cleanup = [p for _, _, p in calls(vm, slow)]
            if body in cleanup:
                check(cleanup.count(body) == 1, "duplicate drop body")
            else:
                # An inlined destructor still owns the two different slow drops.
                glue = {p for _, _, p in calls(vm, body)}
                arc = set(vm.sites("alloc::sync::Arc<T,A>::drop_slow"))
                for family in (sites, arc):
                    check(
                        len(glue & family) == 1
                        and set(cleanup) & family == glue & family,
                        "different queue or data drop",
                    )
    slots = [
        s
        for s, target in vm.relative_slots.items()
        if target == body and vm.rq(s + 8) == size and vm.rq(s + 16) == 8
    ]
    check(
        len(slots) == 1 and (not reference or slots[0] == table), ("Any slots", slots)
    )
    print(f"Any {slots[0]:#x} -> {body:#x}, Rc::drop_slow {slow:#x}")
    return vm.rq(slots[0]), slow


class Managers(Machine):
    def __init__(self, path):
        super().__init__(
            path or REF_DIR / "upstream/libgraphwarrust.so", reference=path is None
        )
        pc = self.one("__rustc::__rust_dealloc")
        discard = self.hooks[pc]

        def release(u):
            self.trace.append(self.names[u.reg_read(DI)])
            return discard(u)

        self.hooks[pc] = release
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE,
            self.record,
            begin=self.HEAP_BASE,
            end=self.HEAP_BASE + self.HEAP_SIZE - 1,
        )

    def record(self, _uc, _kind, addr, width, value, _arg):
        if addr in self.counts:
            name, old = self.counts[addr]
            check(width == 8 and value == old - 1, (name, width, old, value))
            self.counts[addr] = name, value
            self.trace.append(name + "-")

    def owned(self, name, size, align=8):
        addr = self.new(size, align)
        self.names[addr] = name
        self.wr(addr, bytes(size))
        return addr

    def table(self, addr, name, stride):
        # One occupied bucket. Hash placement is irrelevant to drop.
        p = self.owned(name, stride * 4 + 20, 16)
        ctrl = p + stride * 4
        self.wr(ctrl, b"\x00" + b"\xff" * 15 + b"\x00" + b"\xff" * 3)
        self.wr(addr, pack("<6Q", ctrl, 3, 2, 1, 123, 456))
        return ctrl - stride

    def case(self, pc, life, slow, weak, queue, data, pending):
        self.blocks.clear()
        self.frees.clear()
        self.trace, self.names = [], {}
        rc = self.owned("manager", 96 if life else 48)
        q = self.owned("queue", 88)
        d = self.owned("data", 120 if life else 72)
        self.wr(rc, pack("<6Q", 0, 2 + weak, 0, rc, q, d))
        self.wr(q, pack("<10Q", 1 + queue, 1, 0, 0, 8, 0, 0, 0, 8, 0))
        self.wr(d, pack("<2Q", 1 + data, 1))
        self.counts = {
            rc + 8: ("weak", 2 + weak),
            q: ("queue", 1 + queue),
            q + 8: ("queue_weak", 1),
            d: ("data", 1 + data),
            d + 8: ("data_weak", 1),
        }
        inner = ["alive", "actual_death_tick"] if life else ["positions"]
        for i, name in enumerate(inner):
            self.table(d + 24 + i * 48, name, 8 if life else 32)
        if pending:
            bucket = self.table(rc + 48, "pending_deaths", 32)
            ids = self.owned("ids", 12, 4)
            self.wr(ids, pack("<3I", 7, 8, 9))
            self.wr(bucket, pack("<4Q", 456, 3, ids, 3))
        elif life:
            self.wr(rc + 48, pack("<6Q", self.alloc(16, 16), 0, 0, 0, 123, 456))
        arg = rc + 16
        if slow:
            arg = self.alloc(8)
            self.wr(arg, pack("<Q", rc))
        self.invoke(pc, arg)
        order = ["weak-", "queue-"]
        keep = set()
        if queue:
            keep.add("queue")
        else:
            order += ["queue_weak-", "queue"]
        order.append("data-")
        if data:
            keep.update(["data"] + inner)
        else:
            order += inner + ["data_weak-", "data"]
        if pending:
            order += ["ids", "pending_deaths"]
        if slow:
            order += ["weak-"]
        if slow and not weak:
            order += ["manager"]
        else:
            keep.add("manager")
        check(
            self.trace == order,
            (life, slow, weak, queue, data, pending, self.trace, order),
        )
        check(
            [self.rq(p) for p in (rc + 8, q, q + 8, d, d + 8)]
            == [
                1 + weak - slow,
                queue,
                queue,
                data,
                data,
            ]
        )
        check({self.names[p] for p in self.blocks} == keep, ("remaining", keep))
        check(len(self.frees) + len(keep) == len(self.names))
        if not (weak or queue or data) and pending == life and slow:
            print("order", *self.trace)


def opened(m, player):
    # Stop at the room's first port notification, after manager registration.
    q = m.rq(m.handler)
    check((m.rq(q), m.rq(q + 8)) == (21, 1), "event queue counts")
    payloads = set()
    for name, index, weak in (("life_manager", 11, 5), ("plane_pos_manager", 6, 4)):
        x = m.manager(name) if player else m.managers[index]
        check(m.rd(x - 24, 24) == pack("<3Q", 1, weak, 0), ("manager counts", name))
        check(m.rq(x) == x - 24 and m.rq(x + 8) == q, ("weak or queue", name))
        data = m.rq(x + 16)
        check(m.rd(data, 16) == pack("<2Q", 1, 1), ("payload counts", name))
        payloads.add(data)
    check(len(payloads) == 2, "unexpected shared payload")
    print("Opened: shared queue 21/1, manager counts 1/5 and 1/4, distinct data 1/1")


def suite(path):
    opened(RequestRoom(path, 0) if path else OriginalRoom(0), path is not None)
    gc.collect()
    vm = Managers(path)
    count = 0
    for life in (True, False):
        pair = entries(vm, life, path is None)
        for slow, weak, queue, data in product((0, 1), repeat=4):
            for pending in range(1 + life):
                vm.case(pair[slow], life, slow, weak, queue, data, pending)
                count += 1
    print("PASS", count, "cases")
    del vm
    gc.collect()


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", required=True)
    args = ap.parse_args()
    if not __debug__ or set(player_elf_machines(args.player).values()) != {62}:
        ap.error("requires assertions and Linux x86-64 players")
    suite(None)
    for path in args.player:
        suite(path)


if __name__ == "__main__":
    main()
