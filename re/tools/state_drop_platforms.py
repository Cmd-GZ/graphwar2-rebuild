#!/usr/bin/env python3
"""Run the stock GameStateManager destructors with synthetic owners.

Observe count writes and the guest Rust allocator boundary. No game,
engine or network services are needed. A valid Option<String> None uses the
niche of the image under test, not the one used by the host compiler.
"""

import argparse
from itertools import product
from struct import iter_unpack, pack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm, x86_const as x86

from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from windows_machine import WindowsMachine
from windows_pe_check import IMAGE_BASE as B

# RefCell Any vtable, drop glue, Any::type_id, Rc::drop_slow, __rust_dealloc.
# Windows entries are RVAs. Mach entries are slice VM addresses.
SITES = {
    "windows": (0x14CBFC0, 0x641D0, 0x5FAF0, 0x141BF0, 0x1E3160),
    "android": (0x858C08, 0x4B3138, 0x4B0CDC, 0x41C3C0, 0x4D93F4),
    "x86_64": (0x766908, 0x76FC0, 0x86770, 0x84FD0, 0x1963D0),
    "arm64": (0x701460, 0x2B034, 0x37314, 0x35DA0, 0x174074),
}
TYPE = "core::cell::RefCell<graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager>"
EMPTY_WEAK = (1 << 64) - 1
CELL = "drop_in_place$LT$core..cell..RefCell$LT$graphwarrust..graphwar_game_state_manager..GraphwarGameStateManager$GT$$GT$"
SLOW = "alloc2rc15Rc$LT$T$C$A$GT$9drop_slow"


def android_symbols(m, pcs):
    entries = m.secmap[".symtab"]
    names = m.secmap[".strtab"]["off"]
    start = entries["off"]
    symbols = {pc: set() for pc in pcs}
    for index, info, pc in iter_unpack(
        "<IB3xQ8x", memoryview(m.data)[start : start + entries["size"]]
    ):
        if pc in symbols and info & 15 == 2:
            first = names + index
            symbols[pc].add(m.data[first : m.data.index(b"\0", first)].decode())
    return symbols


# Return PCs for game_name, trigger table, disconnection reason. The two
# Macs share RefCell glue. Windows and Android each inline the slow path.
RETURNS = {
    "windows": ((0x64217, 0x642DF, 0x6433A), (0x141C35, 0x141CF0, 0x141D4E)),
    "android": ((0x4B3188, 0x4B3240, 0x4B3290), (0x41C410, 0x41C4CC, 0x41C51C)),
    "x86_64": ((0x77007, 0x770BF, 0x77118),) * 2,
    "arm64": ((0x2B084, 0x2B13C, 0x2B188),) * 2,
}


class State:
    def __init__(self, target, m):
        self.m, self.target = m, target
        self.arm = target in ("android", "arm64")
        self.mac = target in ("x86_64", "arm64")
        self.base = B if target == "windows" else 0
        vt, self.cell, tag, self.slow, dealloc = [self.base + a for a in SITES[target]]
        assert m.rd(vt, 32) == pack("<4Q", self.cell, 304, 8, tag)
        if self.mac:
            assert m.image.one(f"core::ptr::drop_glue::<{TYPE}>") == self.cell
            assert m.image.one(f"<alloc::rc::Rc<{TYPE}>>::drop_slow") == self.slow
            self.regs = m.args
        else:
            if self.arm:
                text = android_symbols(m, {self.cell, self.slow})
                self.regs = [arm.UC_ARM64_REG_X0 + i for i in range(3)]
            else:
                text = m.text
                assert m.allocator_site("dealloc") == dealloc
                self.regs = m.ARGS
            assert any(CELL in name for name in text[self.cell])
            assert any(SLOW in name for name in text[self.slow])
        self.counts = {}
        m.uc.hook_add(UC_HOOK_CODE, self.free, begin=dealloc, end=dealloc)
        m.uc.hook_add(UC_HOOK_CODE, self.enter, begin=self.cell, end=self.cell)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write)

    def write(self, _uc, _kind, address, size, value, _data):
        if address in self.counts:
            name, old = self.counts[address]
            assert size == 8 and old > 0 and value == old - 1, (name, size, old, value)
            self.counts[address] = name, value
            self.events.append(name)

    def enter(self, uc, *_args):
        assert uc.reg_read(self.regs[0]) == self.owner + 16
        self.cell_calls += 1

    def free(self, uc, *_args):
        ptr, size, align = [uc.reg_read(reg) for reg in self.regs[:3]]
        label, n, a = self.allocations.pop(ptr)
        assert (size, align) == (n, a), (self.target, label, size, align, n, a)
        self.events.append(label)
        if self.arm:
            pc = uc.reg_read(arm.UC_ARM64_REG_LR)
            uc.reg_write(arm.UC_ARM64_REG_PC, pc)
        else:
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            pc = self.m.rq(sp)
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)
            uc.reg_write(x86.UC_X86_REG_RIP, pc)
        if label in ("game_name", "triggers", "reason"):
            self.callers[label] = pc - self.base

    def alloc(self, label, n, align):
        ptr = self.m.alloc(n)
        assert ptr % align == 0 and ptr not in self.allocations
        self.m.wr(ptr, bytes(n))
        self.allocations[ptr] = label, n, align
        return ptr

    def string(self, ptr, name):
        text = name.encode()
        buf = self.alloc(name, len(text), 1)
        self.m.wr(buf, text)
        self.m.wr(ptr, pack("<3Q", len(text), buf, len(text)))

    def payloads(self, obj, dense, reason):
        m = self.m
        self.string(obj, "game_name")
        if reason:
            self.string(obj + 168, "reason")
        else:
            m.wq(obj + 168, EMPTY_WEAK if self.mac else 1 << 63)
        for off, name in (
            (24, "players"),
            (72, "pending_fire"),
            (96, "sync_waiting"),
            (120, "skip_votes"),
            (144, "removed_entities"),
        ):
            buf = self.alloc(name, 12, 4)
            m.wr(buf, pack("<I", 27))
            m.wr(obj + off, pack("<3Q", 3, buf, 1))
        shots = self.alloc("shots", 64, 8)
        for i in range(2):
            points = self.alloc(f"path{i}", 16, 8)
            m.wr(shots + i * 32, pack("<3QIB", 1, points, 1, 63 + i, False))
        m.wr(obj + 48, pack("<3Q", 2, shots, 2))
        # A small four-bucket table. Control groups are narrower on AArch64.
        width = 8 if self.arm else 16
        table = self.alloc("triggers", 4 * 32 + 4 + width, width)
        ctrl = table + 4 * 32
        m.wr(ctrl, b"\xff" * (width + 4))
        if dense:
            # A Box with a null drop shim owns a real allocation. The closure
            # is never called. Only its size and alignment are used.
            body = self.alloc("callback", 8, 8)
            vt = m.alloc(32)
            m.wr(vt, pack("<3Q", 0, 8, 8))
            data = self.alloc("trigger_vec", 16, 8)
            m.wr(data, pack("<2Q", body, vt))
            m.wr(ctrl - 32, pack("<4Q", 41, 1, data, 1))
            m.wr(ctrl, b"\x00")
            m.wr(ctrl + width, b"\x00")
        m.wr(obj + 232, pack("<6Q", ctrl, 3, 3 - dense, dense, 123, 456))

    def run(self, slow, dense, reason, ext, queue_holder, container_holder):
        detached = container_holder == "unbound"
        other_queue = int(queue_holder == "strong")
        weak_queue = int(queue_holder == "weak")
        other_container = int(container_holder == "strong")
        weak_container = int(container_holder == "weak")
        m = self.m
        self.cell_calls = 0
        self.events, self.callers, self.allocations = [], {}, {}
        owner = self.owner = self.alloc("owner", 320, 8)
        queue = self.alloc("queue", 88, 8)
        container = self.alloc("container", 72, 8) if not detached else 0
        # The final strong count has just reached zero. The implicit weak
        # reference survives until the Rc path has dropped its contents.
        weak = 1 + (not detached) + ext
        m.wr(owner, pack("<QQ", 0, weak))
        m.wr(
            queue, pack("<10Q", 1 + other_queue, 1 + weak_queue, 0, 0, 8, 0, 0, 0, 8, 0)
        )
        self.counts = {
            owner + 8: ("self_dec", weak),
            queue: ("queue_dec", 1 + other_queue),
            queue + 8: ("queue_weak_dec", 1 + weak_queue),
        }
        if not detached:
            m.wr(
                container,
                pack("<2Q", other_container, 1 + other_container + weak_container),
            )
            self.counts[container + 8] = (
                "container_dec",
                1 + other_container + weak_container,
            )
        obj = owner + 24
        m.wr(
            obj + 208,
            pack(
                "<3Q", EMPTY_WEAK if detached else owner, queue, container or EMPTY_WEAK
            ),
        )
        self.payloads(obj, dense, reason)
        # Both RefCells must start unborrowed.
        assert m.rq(owner + 16) == m.rq(queue + 16) == 0
        if slow:
            addr = m.alloc(8)
            m.wq(addr, owner)
            m.invoke(self.slow, addr)
        else:
            m.invoke(self.cell, owner + 16)
        assert self.cell_calls == (not slow or self.mac), (self.cell_calls, self.target)
        expected = [] if detached else ["self_dec"]
        expected += ["game_name", "queue_dec"]
        if not other_queue:
            expected.append("queue_weak_dec")
            if not weak_queue:
                expected.append("queue")
        if not detached:
            expected += ["container_dec"]
            if not other_container and not weak_container:
                expected.append("container")
        expected += ["players", "path0", "path1", "shots"]
        if dense:
            expected += ["callback", "trigger_vec"]
        expected += ["triggers", "pending_fire", "sync_waiting"]
        if reason:
            expected += ["reason"]
        expected += ["skip_votes", "removed_entities"]
        if slow:
            expected += ["self_dec"]
            if not ext:
                expected += ["owner"]
        assert self.events == expected, (self.target, self.events, expected)
        name_site, table_site, reason_site = RETURNS[self.target][slow]
        sites = {"game_name": name_site, "triggers": table_site}
        if reason:
            sites["reason"] = reason_site
        assert self.callers == sites, (self.target, self.callers, sites)
        assert m.rq(owner + 8) == ext + (not slow)
        assert (m.rq(queue), m.rq(queue + 8)) == (other_queue, other_queue + weak_queue)
        if not detached:
            assert m.rq(container + 8) == other_container + weak_container
        remaining = {owner} if ext or not slow else set()
        if other_queue or weak_queue:
            remaining.add(queue)
        if other_container or weak_container:
            remaining.add(container)
        assert set(self.allocations) == remaining
        if queue_holder == container_holder == "last" and dense and reason and not ext:
            print(self.target, "slow" if slow else "cell", " ".join(self.events))


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.parse_args()
    if not __debug__:
        raise SystemExit("Assertions required")
    machines = {"windows": WindowsMachine(), "android": AndroidOracle()}
    machines.update({k: MachMachine(v) for k, v in images().items()})
    assert set(machines) == set(SITES)
    for key, vm in machines.items():
        probe = State(key, vm)
        holders = ("last", "strong", "weak")
        total = 0
        for bits in product((False, True), repeat=4):
            for q, c in product(holders, (*holders, "unbound")):
                probe.run(*bits, q, c)
                total += 1
        assert total == 192
    print("PASS 4 images, 192 cases per image")


if __name__ == "__main__":
    main()
