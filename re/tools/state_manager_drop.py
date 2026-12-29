#!/usr/bin/env python3
"""Check Linux state manager destruction through the Any vtable and Rc::drop_slow.

Use synthetic live fields with distinct owned buffers. Observe real guest writes
to strong and weak counts and the allocator boundary. --previous requires the
old physical-order drop sequence, --player requires the reference sequence.
"""

import gc
from struct import pack

from unicorn import UC_HOOK_MEM_WRITE

from campaign_dispatch import calls
from legacy_room import comparison_images
from linux_oracle import REF_DIR, _require as check
from player_machine import DI, Machine, rustc_196

CELL = "core::cell::RefCell<gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager>"
TRIGGERS = ("callback", "trigger_vec", "triggers")
SHOTS = ("path0", "path1", "shots")
FIRST = ("game_name", "players", *SHOTS)
REFS = ("queue_dec", "queue_weak_dec", "queue", "container_dec", "container")
REMOVAL = ("pending_fire", "sync_waiting")
TAIL = ("skip_votes", "removed_entities")
ORIGINAL = (
    "self_dec",
    FIRST[0],
    *REFS,
    *FIRST[1:],
    *TRIGGERS,
    *REMOVAL,
    "reason",
    *TAIL,
)
PHYSICAL = (*FIRST, *REMOVAL, *TAIL, "reason", "self_dec", *REFS, *TRIGGERS)


def entries(m, original):
    if original:
        body = 0x47CAB0
        slow = m.rq(0x9BA940)
        check(slow == 0x526540 and m.rq(0x9BA5A0) == 0x528070)
    else:
        body = m.pick(CELL + ">")
        names = [n for p, n in m.symbols if p == body]
        check(any(n.startswith("core::ptr::drop_") for n in names), names)
        typed = f"::rc::Rc<{CELL}>>::drop_slow"
        if any(n.endswith(typed) for _, n in m.symbols):
            slow = m.pick(typed)
        else:
            check(rustc_196(m.binary_file), "unknown legacy compiler")
            sites = [
                pc
                for pc in m.sites("alloc::rc::Rc<T,A>::drop_slow")
                for _, _, target in calls(m, pc)
                if target == body
            ]
            check(len(sites) == 1, ("state manager slow drop", sites))
            slow = sites[0]
    slots = [
        s
        for s, target in m.relative_slots.items()
        if target == body and m.rq(s + 8) == 304 and m.rq(s + 16) == 8
    ]
    check(len(slots) == 1, ("RefCell vtable", slots))
    vtable = slots[0]
    if original:
        check(vtable == 0x958638 and m.rq(vtable + 24) == 0x47AC00)
    print(f"RefCell {vtable:#x} -> {body:#x}, Rc::drop_slow {slow:#x}")
    return m.rq(vtable), slow


class State(Machine):
    def __init__(self, path):
        super().__init__(
            path or REF_DIR / "upstream/libgraphwarrust.so", reference=path is None
        )
        self.entries = entries(self, path is None)
        self.absent = 1 << 63 if path is None or rustc_196(path) else (1 << 64) - 1
        self.names = {}
        self.counts = {}
        pc = self.one("__rustc::__rust_dealloc")
        dealloc = self.hooks[pc]

        def trace(u):
            addr = u.reg_read(DI)
            self.record.append(self.names[addr])
            return dealloc(u)

        self.hooks[pc] = trace
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE,
            self.write_count,
            begin=self.HEAP_BASE,
            end=self.HEAP_BASE + self.HEAP_SIZE - 1,
        )

    def write_count(self, _uc, _kind, address, size, value, _arg):
        if address in self.counts:
            name, count = self.counts[address]
            check(size == 8 and count - 1 == value, (name, size, value, count))
            self.counts[address] = name, value
            self.record.append(name)

    def owned(self, name, size, align):
        p = self.new(size, align)
        self.wr(p, bytes(size))
        self.names[p] = name
        return p

    def fill(self, shared, dense, reason):
        # Rc::drop_slow runs after the strong count has reached zero.
        rc = self.owned("owner", 320, 8)
        queue = self.owned("queue", 88, 8)
        container = self.owned("container", 72, 8)
        self.wr(rc, pack("<QQ", 0, 2))
        self.wr(queue, pack("<10Q", 1 + shared, 1, 0, 0, 8, 0, 0, 0, 8, 0))
        self.wr(container, pack("<QQ", shared, 1 + shared))
        self.counts = {
            rc + 8: ("self_dec", 2),
            queue: ("queue_dec", 1 + shared),
            queue + 8: ("queue_weak_dec", 1),
            container + 8: ("container_dec", 1 + shared),
        }
        manager = rc + 24
        self.wr(manager + 208, pack("<3Q", rc, queue, container))
        for offset, name in [(0, "game_name"), (168, "reason")]:
            if name == "reason" and not reason:
                self.wr(manager + offset, pack("<Q", self.absent))
                continue
            p = self.owned(name, len(name), 1)
            self.wr(p, name.encode())
            self.wr(manager + offset, pack("<3Q", len(name), p, len(name)))
        for offset, name in zip((24, 72, 96, 120, 144), ("players", *REMOVAL, *TAIL)):
            p = self.owned(name, 12, 4)
            self.wr(p, pack("<I", 123))
            self.wr(manager + offset, pack("<3Q", 3, p, 1))
        shots = self.owned("shots", 64, 8)
        for i in range(2):
            p = self.owned(f"path{i}", 16, 8)
            self.wr(shots + 32 * i, pack("<3QIB", 1, p, 1, 22 + i, False))
        self.wr(manager + 48, pack("<3Q", 2, shots, 2))
        # Four 32-byte buckets, the control group and its mirrored suffix.
        table = self.owned("triggers", 148, 16)
        ctrl = table + 128
        self.wr(ctrl, b"\xff" * 20)
        if dense:
            # Only the drop/size/alignment prefix is read. This synthetic
            # closure has no drop shim, but the Box still owns eight bytes.
            callback = self.owned("callback", 8, 8)
            vec = self.owned("trigger_vec", 16, 8)
            vt = self.alloc(32)
            self.wr(vt, pack("<3Q", 0, 8, 8))
            self.wr(vec, pack("<2Q", callback, vt))
            self.wr(ctrl - 32, pack("<4Q", 41, 1, vec, 1))
            self.wr(ctrl, b"\x00")
            self.wr(ctrl + 16, b"\x00")
        self.wr(manager + 232, pack("<6Q", ctrl, 3, 3 - dense, dense, 123, 456))
        return rc, queue, container

    def run(self, previous, slow, shared, dense, reason):
        self.record = []
        self.names.clear()
        self.blocks.clear()
        self.frees.clear()
        rc, queue, container = self.fill(shared, dense, reason)
        if slow:
            arg = self.alloc(8)
            self.wr(arg, pack("<Q", rc))
        else:
            arg = rc + 16
        self.invoke(self.entries[slow], arg)
        # The guest allocator records rather than unmaps each release.
        order = PHYSICAL if previous else ORIGINAL
        expected = list(order)
        if not reason:
            expected.remove("reason")
        if not dense:
            expected.remove("callback")
            expected.remove("trigger_vec")
        if shared:
            expected = [
                name
                for name in expected
                if name not in ("queue_weak_dec", "queue", "container")
            ]
        if slow:
            expected += ["self_dec", "owner"]
        check(
            self.record == expected,
            (slow, shared, dense, reason, self.record, expected),
        )
        check(self.rq(rc + 8) == 1 - slow)
        check(self.rq(queue) == shared and self.rq(queue + 8) == shared)
        check(self.rq(container + 8) == shared)
        remaining = ({queue, container} if shared else set()) | (
            {rc} if not slow else set()
        )
        check(set(self.blocks) == remaining)
        check(len(self.frees) + len(remaining) == len(self.names))
        if not shared and dense and reason:
            print("slow" if slow else "cell", " ".join(self.record))


def suite(path, previous):
    m = State(path)
    for n in range(16):
        m.run(previous, bool(n & 8), bool(n & 4), bool(n & 2), bool(n & 1))
    print("PASS 16", "physical order" if previous else "original order")


def main():
    roles = comparison_images(__doc__)
    suite(None, False)
    gc.collect()
    for path, previous in roles.items():
        suite(path, previous)
        gc.collect()


if __name__ == "__main__":
    main()
