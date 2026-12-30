#!/usr/bin/env python3
"""Compare the Linux 2.0.60 function history panel with optimized, unstripped players.

Use synthetic Godot handles and a replay client with real panel subscriptions.
Observe clear, append arguments, String::clone inputs and flags. Stop before
icon updates or at the panic entry, without drawing text or unwinding.

.reference/venv/bin/python re/tools/panel_history.py --check [--player NEW] [--previous OLD]
"""

import argparse
import contextlib
import gc
import io
import json
import struct
from pathlib import Path
from typing import NamedTuple

from unicorn import UC_HOOK_CODE

from backend_subscription_player import Guest, q
from entity_ring_oracle import initial
from linux_oracle import _require as check
from player_machine import CX, DI, DX, IP, R8, SI, SP, module_getter


class Frame(NamedTuple):
    ops: list
    flags: bytes
    clones: list
    callers: list


class Panel(Guest):
    def __init__(self, path):
        super().__init__(path)
        self.ctrl = self.screen() + 24
        self.open()
        self.registry = self.rq(self.client + 64)
        check(self.rd(self.ctrl + 136, 5) == bytes([0, 1, 0, 0, 7]), "initial panel flags")
        if self.ref:
            self.process, self.remote = 0x3DCBB0, 0x3E2830
            entry, clear = 0x3D9590, self.rq(0x9BA908)
            noop = [0x3EC130, 0x3EC410, 0x4061A0]
            tick, clone = 0x46AA50, self.rq(0x9BA8F0)
        else:
            self.process = self.pick("::GraphwarPlayScreenControl>::process")
            self.remote = self.pick("::GraphwarRemoteEventHandler>::handle_server_remote_event")
            entry = self.pick("::GraphwarPlayScreenControl>::append_function_entry")
            clear = self.pick("::RichTextLabel>::clear")
            noop = [self.pick("::Label>::set_text::<&str>")]
            noop.extend(pc for pc, name in self.symbols if name.endswith("::Label>>::check_rtti"))
            tick, recv = module_getter(
                self,
                "gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler",
                self.registry,
                self.client,
            )
            check(recv == self.registry + 24, "tick getter receiver")
            clone = self.pick("<alloc::string::String as core::clone::Clone>::clone")
        for pc in noop:
            if pc not in self.hooks:
                self.hook(pc, lambda _: 0)
        self.hook(entry, self.append_entry)
        self.hook(clear, self.clear)
        self.reading = False
        self.uc.hook_add(UC_HOOK_CODE, self.on_tick, begin=tick, end=tick)
        self.uc.hook_add(UC_HOOK_CODE, self.on_clone, begin=clone, end=clone)
        self.uc.ctl_flush_tb()

    def on_tick(self, u, pc, *_):
        if not self.reading:
            return
        self.lookups += 1
        if self.lookups == 3:
            # The next section borrows the registry anew for the play/pause icon.
            check(
                u.reg_read(DI) == self.registry + 24 and self.rq(self.registry + 16) == 1,
                "icon boundary",
            )
            self.wr(self.registry + 16, q(0))
            u.reg_write(IP, self.RET_SENTINEL)

    def decode(self, ptr):
        cap, buf, n = struct.unpack("<3Q", self.rd(ptr, 24))
        check(n <= cap <= 65535, ("String layout", cap, buf, n))
        return self.rd(buf, n).decode() if n else ""

    def on_clone(self, u, pc, *_):
        if self.reading:
            # Include the number of prior panel calls to detect a copy crossing an append.
            self.clones.append((len(self.ops), self.decode(u.reg_read(SI))))
            self.callers.append(self.rq(u.reg_read(SP)))

    def clear(self, u):
        check(u.reg_read(DI) == self.ctrl + 56, "clear receiver")
        self.ops.append("clear")

    def append_entry(self, u):
        check(u.reg_read(DI) == self.ctrl + 56, "append receiver")
        self.ops.append(
            (
                self.decode(u.reg_read(SI)),
                self.decode(u.reg_read(DX)),
                u.reg_read(CX) & 255,
                self.rd(u.reg_read(R8), 16).hex(),
            )
        )

    def enqueue(self, items):
        for name, data in items:
            raw = json.dumps({name: data}, separators=(",", ":")).encode()
            buf, ev = self.alloc(len(raw)), self.alloc(72)
            self.wr(buf, raw)
            self.invoke(self.codec, ev, buf, len(raw))
            self.invoke(self.remote, ev, self.client, self.client + 64)

    def feed(self, items):
        self.enqueue(items)
        self.invoke(self.pump, self.handler)

    def frame(self, toggle=False, refresh=None):
        if toggle:
            self.wr(self.ctrl + 136, bytes([1 - self.rd(self.ctrl + 136, 1)[0]]))
            self.wr(self.ctrl + 138, b"\x01")
        if refresh is not None:
            self.wr(self.ctrl, struct.pack("<II", 1, refresh))
        self.ops, self.clones, self.callers = [], [], []
        self.lookups = 0
        self.reading = True
        try:
            self.invoke(self.process, self.ctrl, self.backend)
        finally:
            self.reading = False
        check(self.lookups == 3 and self.rq(self.registry + 16) == 0, "frame cutoff")
        return Frame(self.ops, self.rd(self.ctrl + 136, 5), self.clones, self.callers)


def samples(path):
    panel = Panel(path)
    panel.feed(initial())
    rows = {}

    def take(label, events=(), **kwargs):
        if events:
            panel.feed(events)
        rows[label] = panel.frame(**kwargs)

    def func(sid, raw, corrected):
        return "FunctionInfo", dict(owner_id=sid, function=raw, corrected_function=corrected)

    def name(player, value):
        return "NameInfo", dict(entity_id=player, name=value)

    take("off")
    take("missing-name", [func(107, "x+7", "x+17")], toggle=True)
    take("name-alone", [name(7, "Seven")])
    take("off-again", toggle=True)
    take("named", toggle=True)
    take("steady")
    panel.emit(33)  # FunctionFire through the subscribed queue.
    take("fire")
    take("null-correction", [func(111, "x+11", None), name(11, "Eleven")])
    take("empty-correction", [func(111, "", "")])
    take("orphan", [func(190, "x+90", "x+190")])
    high, last = 0xFFFFFFFE, 0xFFFFFFFF
    take(
        "max-id-no-owner",
        [
            ("TurnInfo", dict(player_id=high, soldier_id=last)),
            name(high, "High"),
            func(last, "x+42", "x+43"),
        ],
    )
    take(
        "max-id-bound",
        [
            ("SoldierInfo", dict(player_id=high, soldier_id=last)),
            func(last, "x+51", "x+52"),
        ],
    )
    take("mode-only", [("FunctionModeInfo", dict(function_mode="DiffEqFunction"))])
    take("execution", [("GameStateInfo", dict(game_state="ExecutingResults"))])
    take("renamed", [name(7, ""), name(11, "十一")])
    take("expiry", refresh=0)
    take("expiry-repeated")
    take("future", refresh=0xFFFFFFFF)
    return rows


class Stop(Exception):
    """Stop before unwinding a deliberately invalid guest state."""


def location(guest, ptr):
    source = guest.rd(guest.rq(ptr), guest.rq(ptr + 8)).decode()
    return source, guest.u32(ptr + 16), guest.u32(ptr + 20)


def missing(path, name):
    class Partial(Guest):
        def node(self, u):
            super().node(u)
            if self.nodes[-1] == name:
                self.wr(u.reg_read(DI), bytes(24))

    guest = Partial(path)
    panic = guest.rq(0x9BA870) if guest.ref else guest.pick("core::option::unwrap_failed")

    def stop(u):
        raise Stop(*location(guest, u.reg_read(DI)))

    guest.hook(panic, stop)
    guest.uc.ctl_flush_tb()
    try:
        guest.screen()
    except Stop as exc:
        check(not guest.entries() and guest.nodes[-1] == name, (name, guest.nodes))
        return exc.args, guest.nodes
    raise AssertionError((name, "missing control did not panic"))


def bounds(path, case):
    guest = Panel(path)
    guest.feed(initial("SimultaneousTurns" if case == "sim" else "SequentialTurns"))
    target = 0x4628D0 if guest.ref else guest.pick("::GraphwarTurnData>::get_current_turn_soldiers")
    panic = guest.rq(0x9BAC40) if guest.ref else guest.pick("core::panicking::panic_bounds_check")

    def alter(u, pc, *_):
        data = u.reg_read(SI)
        check(guest.rq(data + 16) == 2, "turn order length")
        if case == "order":
            guest.wr(data + 24, q(2))
        else:
            slots = list(guest.buckets(data + 40, 40))
            check(len(slots) == 2, "turn slots")
            for slot in slots:
                check(guest.rq(slot + 24) == 1, "soldier list length")
                guest.wr(slot + 32, q(1))

    def stop(u):
        raise Stop(location(guest, u.reg_read(DX)), u.reg_read(DI), u.reg_read(SI))

    guest.uc.hook_add(UC_HOOK_CODE, alter, begin=target, end=target)
    guest.hook(panic, stop)
    guest.uc.ctl_flush_tb()
    try:
        guest.frame(toggle=True)
    except Stop as exc:
        loc, index, length = exc.args
        check(guest.ops == ["clear"] and not guest.clones, (case, guest.ops, guest.clones))
        check(index == length == (2 if case == "order" else 1), (case, index, length))
        return loc, (guest.ops, index, length)
    raise AssertionError((case, "invalid cursor did not panic"))


def faults(path, verbose):
    cases = {
        "ViewFunctionsLabel": (missing, "graphwar_play_screen_control.rs", 71, 127),
        "ViewFunctionButton": (missing, "graphwar_play_screen_control.rs", 81, 107),
        "order": (bounds, "graphwar_turn_manager.rs", 98, 73),
        "seq": (bounds, "graphwar_turn_manager.rs", 102, 79),
        "sim": (bounds, "graphwar_turn_manager.rs", 110, 75),
    }
    rows = {}
    for label, (probe, module, line, col) in cases.items():
        gc.collect()  # Release the previous guest and its hook callbacks.
        with contextlib.redirect_stdout(io.StringIO()):  # Already printed the ELF digest.
            loc, rows[label] = probe(path, label)
        check(loc[0].endswith("src/" + module), (label, loc))
        if path is None:
            check(loc[1:] == (line, col), (label, loc))
        if verbose:
            print(label, loc, rows[label])
    return rows


def anchors(rows):
    check(len(rows) == 18 and rows["off"].ops == ["clear"], "initial clear")
    check(rows["missing-name"].clones == [(1, "x+7")], "missing name")
    check(rows["missing-name"].ops == ["clear"], "missing name suppressed")
    check(
        rows["named"].clones == [(1, "x+7"), (1, "Seven"), (1, "x+7"), (2, "Seven"), (2, "x+17")],
        "current and history clone inputs",
    )
    check(
        rows["named"].callers == [0x45674D, 0x3DD618, 0x3DD794, 0x3DD97F, 0x3DDAD3],
        "reference clone return addresses",
    )
    check(rows["named"] == rows["fire"], "fire refresh")
    for label in ("name-alone", "steady", "mode-only", "renamed", "future"):
        check(not rows[label].ops and not rows[label].clones, label)
    check(rows["expiry"] == rows["expiry-repeated"], "repeated expiry")
    check(rows["orphan"] == rows["empty-correction"] == rows["max-id-no-owner"], "no soldier owner")
    check(
        [r[1] for r in rows["max-id-bound"].ops[1:] if r[0] == "High"] == ["x+51", "x+52"],
        "bound maximum ID",
    )


def previous_clones(label, frame):
    # The old player copied the text before the name, once per row. It also
    # copied the corrected text before discovering the missing name.
    if label == "missing-name":
        return [(1, "x+7"), (1, "x+17")]
    return [
        (i, value) for i, (name, text, _, _) in enumerate(frame.ops[1:], 1) for value in (text, name)
    ]


def compare(reference, rows, previous):
    check(rows.keys() == reference.keys(), "frame labels")
    changed = []
    for label, expected in reference.items():
        actual = rows[label]
        check(actual.ops == expected.ops, (label, "panel calls", actual.ops, expected.ops))
        check(actual.flags == expected.flags, (label, "flags", actual.flags, expected.flags))
        copies = previous_clones(label, expected) if previous else expected.clones
        check(actual.clones == copies, (label, "String::clone", actual.clones, "expected", copies))
        if actual.clones != expected.clones:
            changed.append(label)
    if previous:
        check(
            changed
            == [
                "missing-name",
                "named",
                "fire",
                "null-correction",
                "empty-correction",
                "orphan",
                "max-id-no-owner",
                "max-id-bound",
                "execution",
                "expiry",
                "expiry-repeated",
            ],
            ("unexpected negative control", changed),
        )
        print("Reproduced the previous String::clone sequence in all 11 differing frames")
    else:
        print("Matched String::clone inputs and order relative to clear and append")


def run(path, verbose):
    rows = samples(path)
    if verbose:
        for label, frame in rows.items():
            calls = [(i, value, hex(pc)) for (i, value), pc in zip(frame.clones, frame.callers)]
            print(label, "ops", frame.ops, "flags", list(frame.flags), "clones", calls)
    return rows, faults(path, verbose)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, help="require strict agreement with Linux 2.0.60")
    parser.add_argument("--previous", type=Path, help="require the exact earlier clone discrepancies")
    parser.add_argument(
        "--list", action="store_true", help="show calls, clone return addresses and panic sites"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    for path in (args.player, args.previous):
        if path and not path.is_file():
            parser.error(f"missing player library: {path}")

    reference, controls = run(None, args.list)
    anchors(reference)
    print(f"Reference checked {len(reference)} frames and {len(controls)} fault injections")
    for role, path in (("player", args.player), ("previous", args.previous)):
        if path is None:
            continue
        print(role, path)
        rows, edges = run(path.resolve(), args.list)
        check(edges == controls, ("fault injections", edges, controls))
        compare(reference, rows, role == "previous")
        print(f"Matched {len(rows)} frames of calls and flags, {len(edges)} fault injections")


if __name__ == "__main__":
    main()
