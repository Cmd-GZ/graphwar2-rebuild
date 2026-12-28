#!/usr/bin/env python3
"""Compare retained effect clocks after a real client stop on Linux.

Check the original with a late connection. For the paired comparison,
install a client before ready. Replace engine boundaries, synthesize an
EffectInfo and run the actual queue, drawer, stop and subsequent frames.
No sockets, display server, replay parser or game assets are involved.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ, UC_MEM_WRITE

from effect_group_lifetime import REFERENCE, Session
from effect_base import expected
from effect_drawer_oracle import Drawer, KINDS, MASK
from linux_oracle import SHA256, _require as require, emu
from player_machine import IP, SP, player_elf_machines
from setup_pair import eq, q


def connect_after_ready(kind):
    x = Drawer()
    lookups = []
    access = []

    def site(uc, pc):
        lookups.append((pc, x.rq(uc.reg_read(SP))))

    def memory(uc, mode, address, size, value, _):
        access.append((uc.reg_read(IP), mode, address - rc, size))

    for addr in (0x3AB590, 0x4095A0, x.rq(0x9BAA60), 0x46AA50):
        x.trace(addr, site)
    for op in ("ready", "open", "frame"):
        x.run(op)
    rc = x.rq(x.scene + 104)
    assert rc == x.tick - 24 and x.rq(rc + 16) == 0
    # Install the hook before the positive control, and keep it for the entire run.
    x.uc.hook_add(
        UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, memory, begin=rc + 16, end=rc + 91
    )
    x.run("effect", 51, 0, kind)

    def frame():
        access.clear()
        lookups.clear()
        redraw = x.redraw
        x.process()
        assert x.redraw == redraw + 1
        assert x.rq(x.scene + 104) == rc
        return x.rq(x.scene + 72)

    assert frame() == 1
    root = [(0x3AB590, 0x4E3088), (0x4095A0, 0x4E30C6)]
    redraw = [(0x8AB760, 0x4E35F2)]
    assert (
        lookups
        == root + [(0x46AA50, k) for k in (0x4E31B4, 0x4E32CF, 0x4E3443)] + redraw
    )
    assert (0x4E32F9, UC_MEM_WRITE, 16, 8) in access
    assert (0x4E32FE, UC_MEM_READ, 88, 4) in access
    n = len(access)
    eq(n, 9)
    x.run("stop")
    assert x.rq(x.scene + 72) == 1 and x.rq(x.scene + 104) == rc and x.rq(rc + 16) == 0
    # Hold a synthetic mutable borrow over both post-stop frames. Restore it on exit.
    for lock in (MASK, 0):
        x.wq(rc + 16, lock)
        try:
            for _ in range(2):
                assert frame() == 0
                assert lookups == root + redraw
                assert access == [] and x.rq(rc + 16) == lock
        finally:
            x.wq(rc + 16, 0)
    print(
        f"kind {kind}: joined {n} clock accesses; stopped 4 frames, 4 lookups, 4 redraws, 0 accesses"
    )


def check_frame(events, accesses, groups, lock, paused, stopped):
    actual = [(mode, offset, size) for _, mode, offset, size in accesses]
    eq(events, expected("process", "empty" if stopped else "client", False))
    eq(groups, int(not stopped))
    require(lock in ((0, MASK) if stopped else (0,)), "invalid clock lock")
    if stopped:
        eq(actual, [])
        return
    get = (UC_MEM_READ, 16, 8)
    put = (UC_MEM_WRITE, 16, 8)
    tick = (UC_MEM_READ, 88, 4)
    read = [get, put, tick, get, put, get, put, (UC_MEM_READ, 64, 4)]
    eq(actual, read + ([] if paused else [tick, get]) + [put])


class Clock(Session):
    def check_cache(self):
        if self.connected:
            super().check_cache()
        else:
            eq(self.m.rd(self.scene + 96, 16), self.cache)

    def event(self, key, *items):
        if self.method == "process" and key in ("lookup", "bind", "redraw"):
            self.sites.append((key, self.m.rq(self.m.uc.reg_read(SP))))
        super().event(key, *items)

    def measure(self, kind, paused):
        m = self.m
        rc = self.clock - 24
        if not self.original:
            # The player harness installed the client alone without a replay player.
            m.wr(self.backend + 24, q(2))
        self.entries = self.entries.copy()
        taps = []
        self.sites = []

        def lookup_root(u):
            if self.method == "process":
                self.sites.append(("root", m.rq(u.reg_read(SP))))

        root_entry = (
            0x3AB590
            if self.original
            else m.pick(
                "::get_node_by_name::<gw2_rebuild::graphwar_root_node::GraphwarRootNode>"
            )
        )
        self.hook(root_entry, lookup_root, True)

        def watch(u, mode, addr, n, value, data):
            taps.append((u.reg_read(IP), mode, addr - rc, n))

        m.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, watch, begin=rc + 16, end=rc + 91
        )
        m.uc.ctl_flush_tb()
        m.wr(self.clock + 32, q(0) + pack("<I", 0 if paused else self.running))
        m.wr(self.clock + 64, pack("<I", 0))
        self.prims, self.calls, self.steps = [], [], []
        self.run("process", "client")
        eq(m.rq(self.scene + 72), 0)
        self.deliver(44, pack("<ddIIB", -2.5, 4.0, 51, 0, kind))
        eq(m.rq(self.scene + 16), 1)

        def frame(lock=0):
            self.sites.clear()
            taps.clear()
            events = self.run("process", "client" if self.connected else "empty")
            eq([name for name, _ in self.sites], ["root", "lookup", "bind", "redraw"])
            if self.original:
                eq(
                    self.sites,
                    [
                        ("root", 0x4E3088),
                        ("lookup", 0x3AB63C),
                        ("bind", 0x4E30C6),
                        ("redraw", 0x4E35F2),
                    ],
                )
            eq(m.rq(rc + 16), lock)
            eq(m.rq(self.scene + 104), rc)
            eq(m.rq(self.scene + 16), 0)
            sample = (
                events,
                taps.copy(),
                m.rq(self.scene + 72),
                lock,
                paused,
                not self.connected,
            )
            check_frame(*sample)
            return sample

        active = frame()
        sites = self.sites.copy()
        eq(m.rq(rc), 2)
        if self.original:
            eq(active[1][2][0], 0x4E32FE)
        eq(m.rq(self.table), 3)
        require(m.rq(self.client) != 0, "missing live client")
        self.method = "stop"
        if self.original:
            self.entries["stop"] = m.rq(0x9BA990)
            eq(self.entries["stop"], 0x5147F0)
            self.enter_guest("stop", self.backend + 24)
        else:
            self.entries["stop"] = m.pick("::GameStateTransitionHost>::on_stop_client")
            self.enter_guest("stop", self.root)
        self.connected = False
        eq(m.rq(self.table), 1)
        eq(m.rq(self.client), 0)
        eq(m.rq(self.backend + 16), 0)
        eq(m.u32(self.backend + 24), 2)
        eq(m.rq(rc), 1)
        eq(m.rq(rc + 16), 0)
        eq(m.rq(self.scene + 72), 1)
        self.check_cache()
        stopped = []
        for lock in (MASK, 0):
            m.wr(rc + 16, q(lock))
            try:
                for _ in range(2):
                    stopped.append(frame(lock))
                    eq(self.sites, sites)
                    eq(m.rq(rc), 1)
            finally:
                m.wr(rc + 16, q(0))
        print(
            KINDS[kind],
            "paused" if paused else "running",
            f"process={self.entries['process']:#x} stop={self.entries['stop']:#x}",
            f"root={root_entry:#x}@{sites[0][1]:#x} lookup={sites[1][1]:#x} bind={sites[2][1]:#x} redraw={sites[3][1]:#x}",
            f"clock={active[1][2][0]:#x}/{len(active[1])}, stopped=4x0",
        )
        return [active, *stopped]


def negative_controls(frames):
    live, held, _, idle, _ = frames
    for frame in (live, held, idle):
        check_frame(*frame)

    def reject(what, frame):
        try:
            check_frame(*frame)
        except AssertionError:
            print("REJECTED", what)
            return
        raise AssertionError("accepted " + what)

    events = held[0].copy()
    events.remove(("redraw", 1, 1))
    reject("missing redraw", (events, *held[1:]))
    reject("repeated root lookup", ([*idle[0], ("lookup", 1)], *idle[1:]))
    reject("retained group", (held[0], held[1], 1, *held[3:]))
    reject("stale tick read", (held[0], live[1][2:3], *held[2:]))
    reject("missing tick read", (live[0], live[1][:2] + live[1][3:], *live[2:]))
    reject(
        "borrow width", (live[0], [(0, UC_MEM_READ, 16, 4)] + live[1][1:], *live[2:])
    )


def exercise(path):
    print(
        "reference" if path is None else path,
        sha256((path or REFERENCE).read_bytes()).hexdigest(),
    )
    rows = []
    for paused in (True, False):
        for kind in range(len(KINDS)):
            frames = Clock(path).measure(kind, paused)
            if path is None and paused and kind == 0:
                negative_controls(frames)
            for events, taps, groups, lock, _, _ in frames:
                rows.append((events, [v[1:] for v in taps], groups, lock))
            gc.collect()
    eq(len(rows), 40)
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--player", type=Path, nargs="+")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    emu.SO = str(REFERENCE.resolve())
    eq(sha256(REFERENCE.read_bytes()).hexdigest(), SHA256)
    for kind in range(len(KINDS)):
        connect_after_ready(kind)
    if not args.player:
        print("Reference only. Paired frames not run without --player.")
        return
    require(
        set(player_elf_machines(args.player).values()) == {62}, "Linux x86-64 required"
    )
    reference = exercise(None)
    for path in args.player:
        eq(exercise(path), reference)
    print(
        "PASS",
        len(args.player),
        "players; per image: 8 live + 32 stopped frames, 16 held borrows",
    )


if __name__ == "__main__":
    main()
