#!/usr/bin/env python3
"""Run scalar snapshots through the managers' original NewConnection callbacks.

The synthetic table is fixed for the lifetime of a call. A separate intervention
changes only the current bucket at the queue's exclusive-borrow store. This is a
test of operand timing, not a concurrent write supported by the game.
"""

import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn.arm64_const import UC_ARM64_REG_PC

from linux_oracle import REF_DIR, LinuxOracle, _require as check
from macos_machine import MachMachine, mac_imports
from macos_symbols import images
from manager_callbacks import seed_map, sync_pair
from module_container_oracle import AndroidOracle
from player_machine import IP, Machine
from v3_gap_b6_backend_drop import EXPECTED_SHA256
from windows_machine import WindowsMachine

TAG = 1 << 63
BUSY = (1 << 64) - 1
CASES = ((0, 0), (1, 63), (2, 63), (5, 61), (17, 48), (28, 41))
KINDS = {"Player": (13, 0x11C8B0), "Soldier": (15, 0x120BE0), "Target": (23, 0x136250)}


def words(*args):
    return pack(f"<{len(args)}Q", *args)


def check_order(events, n, previous):
    block = [
        "check",
        *(["bucket", "take"] if previous else ["take", "bucket"]),
        "push",
        "give",
    ]
    check(events == block * n, ("event order", events, block))


class Snapshot:
    def __init__(self, linux, m, arch, kind, previous):
        self.linux, self.m, self.kind, self.previous = linux, m, kind, previous
        self.tag, rva = KINDS[kind]
        self.width = 4 if kind == "Target" else 8
        self.pc = UC_ARM64_REG_PC if arch in ("arm64", "android") else IP
        self.obj, self.queue, self.output, self.env, self.event = (
            m.alloc(n) for n in (96, 88, 72 * 64, 8, 72)
        )
        self.table = self.obj + 48
        self.addr = self.env
        m.wr(self.env, words(self.obj))
        m.wr(self.event, words(TAG + 5, 0xF0F0F0F0) + bytes(56))
        self.header = words(1, 4, 0, self.obj, self.queue, 0)
        m.wr(self.obj, self.header)
        owner = f"Graphwar{kind}Manager"
        if arch == "windows":
            self.addr = self.obj + 24
            self.pc_send = m.method(
                (f"graphwar_{kind.lower()}_manager", owner), "send_all_info_events", rva
            )
        elif arch == "player":
            self.pc_send = m.pick(
                f"{owner}>::subscribe_to_events_event_handler::{{closure#0}}"
            )
        else:
            self.pc_send = sync_pair(
                owner,
                arch,
                getattr(m, "image", None) if isinstance(m, MachMachine) else None,
            )["send"]
        self.sites = {}

    def watch(self, u, op, p, n, value, _):
        m = self.m
        rv = op == UC_MEM_READ

        def mark(label):
            self.trace.append(label)
            self.sites.setdefault(label, set()).add(hex(u.reg_read(self.pc)))

        if self.ctrl - self.width * 32 <= p < self.ctrl:
            check(rv and n == self.width, ("bucket read", n, self.width, self.kind))
            check(p == self.slots[self.pushed], "bucket sequence")
            check(
                m.rq(self.queue + 16) == (0 if self.previous else BUSY), "bucket borrow"
            )
            mark("bucket")
        if p == self.queue + 16:
            check(n == 8)
            if rv:
                if m.rq(p) == 0:
                    mark("check")
                else:
                    check(m.rq(p) == BUSY)
            elif value & BUSY == BUSY:
                check(m.rq(p) == 0)
                if self.alter:
                    m.wr(self.slots[self.pushed], self.changed[self.pushed])
                mark("take")
            else:
                check(value == 0 and m.rq(p) == BUSY)
                mark("give")
        if p == self.queue + 48 and not rv:
            check(
                m.rq(self.queue + 16) == BUSY and n == 8 and value == self.pushed + 1,
                "push",
            )
            self.pushed += 1
            mark("push")

    def run(self, n, head, alter):
        self.alter = alter
        m = self.m
        self.pushed = 0
        self.trace = []
        header = words(2, 1, 0, 64, self.output, head, 0, 0, 8, 0, 0)
        m.wr(self.queue, header)
        m.wr(self.output, b"\xa5" * (64 * 72))
        keys = [0, 0xFFFFFFFF, 0x80000000] + [k * 0x10001 for k in range(1, 26)]
        buckets = {
            key: pack("<II", key, 0xABC00000 + i)[: self.width]
            for i, key in enumerate(keys[:n])
        }
        seed_map(self.linux, m, self.table, self.width, buckets)
        self.ctrl = m.rq(self.table)
        self.slots = list(LinuxOracle.buckets(m, self.table, self.width))
        check(len(self.slots) == n)
        data = [m.rd(slot, self.width) for slot in self.slots]
        self.changed = [bytes(x ^ 0x5A for x in v) for v in data]
        original = m.rd(self.table, 48) + m.rd(self.ctrl, 48)
        hook = m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.watch)
        try:
            m.invoke(self.pc_send, self.addr, self.event)
        finally:
            m.uc.hook_del(hook)
        check_order(self.trace, n, self.previous)
        check(self.pushed == n and m.rd(self.obj, 48) == self.header, "owner")
        check(m.rd(self.table, 48) + m.rd(self.ctrl, 48) == original, "metadata")
        check(m.rd(self.queue, 88) == header[:48] + words(n) + header[56:], "queue")
        sampled = [m.rd(slot, self.width) for slot in self.slots]
        check(sampled == (self.changed if alter else data), "table")
        payload = self.changed if alter and not self.previous else data
        got = []
        for i in range(64):
            event = self.output + ((head + i) % 64) * 72
            if i < n:
                value = m.rd(event, 8 + self.width)
                check(
                    value == words(TAG + self.tag) + payload[i],
                    (self.kind, alter, i, value, payload[i]),
                )
                got.append(value)
            else:
                check(m.rd(event, 72) == b"\xa5" * 72, "outside queue")
        return got

    def series(self):
        truth = []
        for n, head in CASES:
            before = self.run(n, head, False)
            after = self.run(n, head, True)
            check((before == after) == (self.previous or n == 0), "capture time")
            truth.append(before)
        print(
            self.kind, hex(self.pc_send), {k: sorted(v) for k, v in self.sites.items()}
        )
        return truth


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--negative", action="store_true")
    for flag in ("--previous", "--player"):
        p.add_argument(flag, action="append", type=Path, default=[])
    args = p.parse_args()
    if not __debug__ or set(args.previous) & set(args.player):
        p.error("need assertions and disjoint player sets")
    linux = Machine(REF_DIR / "game/libgraphwarrust.so", reference=True)

    def run(m, arch, previous=False):
        print(arch, "previous" if previous else "borrow first")
        result = [Snapshot(linux, m, arch, k, previous).series() for k in KINDS]
        count = sum(len(seq) for c in result for seq in c)
        check(count == 159)
        print("PASS 18 snapshots", count, "events and 18 interventions")
        return result

    truth = run(linux, "linux")
    check(run(AndroidOracle(), "android") == truth)
    pairs = images()
    check(set(pairs) == {"arm64", "x86_64"})
    for arch, image in pairs.items():
        check(
            sha256(image.data).hexdigest()
            == EXPECTED_SHA256["macos_arm64" if arch == "arm64" else "macos_x64"]
        )
        vm = MachMachine(image, lse=True)
        mac_imports(vm)
        check(run(vm, arch) == truth)
    check(run(WindowsMachine(), "windows") == truth)
    for paths, previous in ((args.previous, True), (args.player, False)):
        for path in paths:
            check(run(Machine(path), "player", previous) == truth, str(path))
    if args.negative:
        rejected = 0
        for kind in KINDS:
            t = Snapshot(linux, linux, "linux", kind, True)
            try:
                t.run(2, 63, False)
            except AssertionError as exc:
                check(str(exc) == "bucket borrow", ("wrong failure", str(exc)))
                rejected += 1
        check(rejected == len(KINDS))
        print("PASS", rejected, "opposite borrow orders rejected")


if __name__ == "__main__":
    main()
