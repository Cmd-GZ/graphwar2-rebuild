#!/usr/bin/env python3
"""Check save_clip and save_summary target selection in Linux x86-64 ELFs.

Run the real button entries under Unicorn with a prior target, a synthetic
clock and optional client, replay and panel. Check root control accesses,
backend and clock Rc/RefCell writes, selected call boundaries and final state.
Godot, writer startup/destruction, replay navigation and clock lookup are
stubbed. No encoding, display or output files. Missing components exercise
synthetic branches without implying normal scene reachability.
"""

import argparse
import struct
from pathlib import Path
from typing import NamedTuple

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from linux_oracle import emu
from player_machine import DI, IP, SI, module_getter
from replay_capture_oracle import Video
from screenshot_lifetime import MASK, REFERENCE, Probe, equal, words


TICK, PRIOR = 100, 57
CLIPS = (100, 105, 180)


class Case(NamedTuple):
    command: str
    clips: tuple[int, ...]
    panel: bool = True
    client: bool = True
    replay: bool = True


CASES = (
    Case("save_clip", CLIPS),
    Case("save_clip", (100,)),
    Case("save_clip", (), panel=False, replay=False),
    Case("save_clip", (), client=False, replay=False),
    Case("save_summary", CLIPS),
    Case("save_summary", ()),
    Case("save_summary", (), panel=False),
    Case("save_summary", (), panel=False, client=False, replay=False),
    Case("save_summary", (0,), client=False),
)


class State(NamedTuple):
    active: int
    countdown: int
    target: int
    writer: bool
    summary: bool


class Trace:
    """Keep guest PCs for diagnostics only. RefCell borrow -1 means exclusive."""

    def __init__(self, machine, root, backend, ticks, modules, receiver, verbose):
        self.m, self.root, self.backend = machine, root, backend
        self.ticks, self.modules, self.receiver = ticks, modules, receiver
        self.verbose = verbose
        self.events = []
        # Observe actual writes, including balanced clones invisible at return.
        self.handles = {
            backend: "backend.strong",
            backend + 16: "backend.borrow",
            ticks: "clock.strong",
            ticks + 16: "clock.borrow",
        }
        for addr in self.handles:
            machine.uc.hook_add(
                UC_HOOK_MEM_WRITE, self.handle_write, begin=addr, end=addr + 7
            )
        # The writer is synthetic. Observe only reads of its discriminant.
        machine.uc.hook_add(
            UC_HOOK_MEM_READ, self.memory, begin=root + 0xC8, end=root + 0xCF
        )
        for start, end in ((0x15C8, 0x15DB), (0x16FC, 0x16FF), (0x1702, 0x1705)):
            machine.uc.hook_add(
                UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
                self.memory,
                begin=root + start,
                end=root + end,
            )

    def add(self, *event):
        borrow = self.m.rq(self.backend + 16)
        row = (*event, -1 if borrow == MASK else borrow)
        if self.verbose:
            counts = (self.m.rq(self.backend), self.m.rq(self.ticks))
            print(
                f"  {self.m.uc.reg_read(IP):#x}", row, "strong (backend, clock)", counts
            )
        self.events.append(row)

    def handle_write(self, u, access, addr, size, value, data):
        equal(size, 8, "Rc/RefCell write width")
        # Unicorn reports the pre-store memory and a signed write operand.
        old = self.m.rq(addr)
        self.add(self.handles[addr], -1 if old == MASK else old, value)

    def clock(self, u):
        equal(u.reg_read(DI), self.receiver, "clock module receiver")
        # The client wrapper, if present, takes its own shared registry borrow.
        registry = self.receiver == self.modules + 24
        equal(self.m.rq(self.modules + 16), int(registry), "clock registry borrow")
        equal(self.m.rq(self.ticks), 2, "initial clock count")
        # Host writes bypass guest hooks. Supply one owned Rc explicitly.
        self.m.wr(self.ticks, words(3))
        self.add("get-clock")
        return self.ticks

    def memory(self, u, access, addr, size, value, data):
        if access == UC_MEM_READ:
            value = int.from_bytes(self.m.rd(addr, size), "little")
        self.add(
            "R" if access == UC_MEM_READ else "W", hex(addr - self.root), size, value
        )

    def append(self, call):
        # Video's recorder also sees the viewport and audio. Only compare
        # boundaries shared with the player, which stubs on_start_video.
        if call[0] == "new":
            self.add("new", call[-1])
        elif call[0] in (
            "permit",
            "first",
            "pause",
            "disable",
            "redraw",
            "drop",
            "enable",
        ):
            self.add(call[0])

    def finish(self, none):
        m, r = self.m, self.root
        for cell in (self.backend, self.modules, self.ticks):
            equal((m.rq(cell), m.rq(cell + 16)), (2, 0), "unreleased handle or borrow")
        state = State(
            m.u32(r + 0x15C8),
            m.u32(r + 0x15CC),
            m.u32(r + 0x16FC),
            m.rq(r + 0xC8) != none,
            bool(m.rd(r + 0x1702, 1)[0]),
        )
        if self.verbose:
            print(" ", state)
        return tuple(self.events), state


def reference(case, verbose):
    v = Video(TICK, case.clips, False, False)
    equal(v.rq(0x9BAA68), 0x515140, "clip query relocation")
    modules = v.rq(v.client + 0x40)
    for cell in (v.back, modules, v.ticks):
        v.wq(cell, 2)
    v.wq(v.client, int(case.client))
    v.wq(v.player, 1 if case.replay else 2)
    v.wr(v.me + 0x16FC, struct.pack("<I", PRIOR))
    if not case.panel:
        v.wq(v.me + 0x16C8, 0)
    v.ops = trace = Trace(v, v.me, v.back, v.ticks, modules, modules + 24, verbose)
    # Run the real client wrapper and stub only the module-container lookup.
    del v.hook_funcs[0x516450]
    v.hook_funcs[0x46AA50] = trace.clock
    v.button(case.command)
    equal(v.rq(v.play + 16), 0, "unreleased reference panel")
    return trace.finish(1 << 63)


class Player(Probe):
    def __init__(self, path, verbose):
        super().__init__(path)
        m = self.m
        equal(self.hi - self.root, 0x1500, "requires a video-codecs player")
        self.backend, self.ticks, self.modules = (
            m.alloc(0x550),
            m.alloc(0x100),
            m.alloc(0x100),
        )
        self.hook(m.pick("::CommandBusHost>::on_start_video"), self.start)
        self.hook(
            m.pick("::GraphwarReplayPlayer>::pause"), lambda u: self.trace.add("pause")
        )
        self.hook(
            m.pick("::GraphwarReplayPlayer>::go_to_first_checkpoint"),
            lambda u: self.trace.add("first"),
        )
        clock, receiver = module_getter(
            m,
            "gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler",
            self.modules,
            self.backend + 0x1F8,
        )
        self.trace = Trace(
            m, self.root, self.backend, self.ticks, self.modules, receiver, verbose
        )
        self.hook(clock, self.trace.clock)
        # Optimized builds can retain multiple writer destructors.
        suffix = "::drop_glue::<core::option::Option<gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter>>"
        drops = {pc for pc, name in m.symbols if name.endswith(suffix)}
        assert drops, suffix
        for pc in drops:
            self.hook(pc, self.drop)
        m.uc.ctl_flush_tb()

    def record(self, name, *args):
        self.trace.append(("permit" if name == "permission" else name, *args))

    def start(self, u):
        equal(u.reg_read(DI), self.root, "video host")
        self.trace.add("new", u.reg_read(SI) & 255)
        self.m.wr(self.root + 0xC8, words(64))
        return 1

    def drop(self, u):
        equal(u.reg_read(DI), self.root + 0xC8, "writer address")
        equal(self.m.rq(self.root + 0xC8), 64, "live writer")
        self.trace.add("drop")

    def run(self, case):
        command, clips, panel, client, replay = case
        self.reset(panel=panel, plane=False)
        self.permit = 1
        self.trace.events.clear()
        m, b = self.m, self.backend
        m.wr(self.root + 0x1668, words(b))
        m.wr(self.root + 0x16FC, struct.pack("<I", PRIOR))
        m.wr(b, words(2, 1, 0, 1 if replay else 2))
        m.wr(b + 0x1F8, words(int(client)))
        m.wr(b + 0x238, words(self.modules))
        m.wr(self.modules, words(2, 1, 0))
        m.wr(self.ticks, words(2, 1, 0))
        m.wr(self.ticks + 0x58, words(TICK))
        data = m.alloc(4 * len(clips)) if clips else 4
        m.wr(data, struct.pack(f"<{len(clips)}I", *clips))
        m.wr(b + 0x58, words(len(clips), data, len(clips)))
        m.wr(self.command, command.encode())
        m.invoke(self.button, self.root, self.command, len(command))
        equal(m.rq(self.panel + 16), 0, "unreleased player panel")
        return self.trace.finish(MASK)


ARM = (("W", "0x15c8", 8, 0x100000001, 0), ("W", "0x1702", 1, 1, 0))
CLEAR = ("W", "0x1702", 1, 0, -1)
BORROW = ("backend.borrow", 0, -1, 0)
RELEASE = ("backend.borrow", -1, 0, -1)
CLONE = ("backend.strong", 2, 3, 0)
DROP_CLONE = ("backend.strong", 3, 2, 0)


def validate_reference(case, observed):
    command, clips, panel, client, replay = case
    summary = command == "save_summary"
    disconnected = not summary and not client
    target = None
    if replay and clips and not disconnected:
        target = clips[-1] if summary else next((t for t in clips if t > TICK), None)
    events = [*ARM, ("permit", 0)] if summary else []
    events.append(("new", int(summary), 0))
    navigation = [BORROW]
    if replay and client:
        navigation.append(("first" if summary else "pause", -1))
    navigation.append(RELEASE)
    if summary:
        events.extend(navigation)
    if panel:
        events.append(("disable", 0))
    events.append(("redraw", 0))
    if not summary:
        events.extend(navigation)
    events.append(BORROW)
    if not summary and client:
        events.append(("get-clock", -1))
    if target is not None:
        events.append(("W", "0x16fc", 4, target, -1))
    elif not disconnected:
        events.append(("drop", -1))
        if panel:
            events.append(("enable", -1))
            if summary:
                events.append(CLEAR)
    if not summary and client:
        events.append(("clock.strong", 3, 2, -1))
    events.append(RELEASE)
    state = State(
        int(summary),
        int(summary),
        PRIOR if target is None else target,
        target is not None or disconnected,
        summary and (target is not None or not panel),
    )
    equal(observed, (tuple(events), state), ("reference", case))


def negative_control(role, case, expected):
    events, state = expected
    if case.command == "save_summary" and not state.writer and not case.panel:
        # Both historical players cleared summary even without a panel.
        events = events[:-1] + (CLEAR, RELEASE)
        state = state._replace(summary=False)
    # Both historical players clone the backend around the second borrow.
    pos = events.index(BORROW, events.index(RELEASE) + 1)
    events = events[:pos] + (CLONE,) + events[pos:] + (DROP_CLONE,)
    if role == "intermediate":
        return events, state
    # The older player copied root controls on entry and wrote the model
    # back after releasing the backend, even for an unchanged countdown.
    reads = (
        ("R", "0xc8", 8, MASK, 0),
        ("R", "0x16fc", 4, PRIOR, 0),
        ("R", "0x1704", 1, 4, 0),
        ("R", "0x1705", 1, 4, 0),
        ("R", "0x1702", 2, 0, 0),
        ("R", "0x15c8", 1, 0, 0),
        ("R", "0x15d0", 8, 0, 0),
        ("R", "0x15d8", 4, 0xFFFFFFFF, 0),
    )
    body = tuple(e for e in events if e[0] != "W" or e in ARM)
    writes = [("W", "0x1702", 1, int(state.summary), 0)]
    if any(e[:2] == ("W", "0x16fc") for e in events):
        writes.append(("W", "0x16fc", 4, state.target, 0))
    writes.extend(
        [("W", "0x15c8", 4, state.active, 0), ("W", "0x15cc", 4, state.countdown, 0)]
    )
    return reads + body + tuple(writes), state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="verify reference and supplied ELFs"
    )
    parser.add_argument(
        "--player",
        type=Path,
        help="strict unstripped Linux release player with video-codecs",
    )
    parser.add_argument(
        "--previous",
        type=Path,
        help="negative control with entry snapshot, late writes and a backend clone",
    )
    parser.add_argument(
        "--intermediate",
        type=Path,
        help="negative control with a backend clone and the missing-panel error",
    )
    parser.add_argument(
        "--trace",
        action="store_true",
        help="print guest PCs, observations and final fields",
    )
    args = parser.parse_args()
    if not args.check and not args.player:
        parser.error("supply --check or --player")
    if not __debug__:
        parser.error("run without -O")
    emu.SO = str(REFERENCE)
    samples = {}
    for case in CASES:
        if args.trace:
            print("reference", case)
        samples[case] = reference(case, args.trace)
        validate_reference(case, samples[case])
    print("Linux reference", len(samples), "video target cases verified")
    for role in ("previous", "intermediate", "player"):
        path = getattr(args, role)
        if not path:
            continue
        player = Player(path, args.trace)
        differences = 0
        clone_cases = 0
        state_differences = 0
        for case, original in samples.items():
            if args.trace:
                print(role, case)
            observed = player.run(case)
            expected = (
                original if role == "player" else negative_control(role, case, original)
            )
            equal(observed, expected, (role, case))
            differences += observed != original
            clone_cases += CLONE in observed[0]
            state_differences += observed[1] != original[1]
        print(
            role,
            len(samples),
            "cases checked,",
            differences,
            "different from Linux reference,",
            clone_cases,
            "with an extra backend Rc,",
            state_differences,
            "with different final state",
        )


if __name__ == "__main__":
    main()
