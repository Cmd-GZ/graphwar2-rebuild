#!/usr/bin/env python3
"""Compare the Linux 2.0.60 victory panel with unstripped Linux player ELFs.

The real client consumes synthetic remote events and computes the result.
Observe the panel and icon helpers with synthetic Godot nodes, texture tables
and engine calls. Repeated direct refreshes do not establish root scheduling.
The final held-loader test stops at the guest borrow panic before unwinding.
Run --check alone for the original, --player PATH for strict comparison or
--previous PATH to require the specific old tie regression.
"""

import argparse
import json
import struct
from collections import Counter
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path

from unicorn import UC_HOOK_CODE

from linux_oracle import REF_DIR, emu
from play_endgame_oracle import FULL, OTHER, player
from player_client_machine import PlayerRoom
from player_machine import CX, DI, DX, IP, R8, R9, SI, SP
from refcounted_checks import RefChecks
from replay_ash_order import SharedKeys
from setup_pair import MUT, Probe, q
from setup_rows_oracle import Rows

SLOT = "VictoryPlayerContainer1"
CONTAINER = "root/" + SLOT
SKIN = CONTAINER + "/SkinIcon"
TEAM = "root/TeamVictoryLabel"
SELF = "root/SelfVictoryLabel"
TIE_CASES = (
    "both gone",
    "repeat draw",
    "tie after rename",
    "draw reversed",
    "late life",
    "position tie",
)
# The last field records the texture loader's RefCell borrow at each call.
UPCAST = ("rtti", SKIN, "upcast_ref", 0)
CLONE = ("rtti", "empty_set", "clone", 1)
INIT = ("ref", "empty_set", 1, 1)


class BorrowConflict(Exception):
    """The guest reached core::cell::panic_already_mutably_borrowed."""


class Popup:
    hook = Probe.hook
    text = Probe.text

    def __init__(self, path):
        self.original = path is None
        if self.original:
            self.m = m = SharedKeys(77, None, False, trace_queue=False)
            print("Linux original", sha256(m.data).hexdigest())
            assert m.rq(0x9BAC98) == 0x3C2530 and m.rq(0x9BB2F8) == 0x88DCC0
            self.call = m.invoke_sparse
            self.decode, self.remote, self.pump = 0x5041B0, 0x3E2830, 0x3D3630
            self.call(self.pump, m.handler)
            self.state = m.registry[6][3]
            self.hook(0x447D10, self.cast)
        else:
            self.m = m = PlayerRoom(path, 77)
            self.call, self.decode = m.invoke, m.pick("::GraphwarEvent>::deserialize")
            self.remote, self.pump, self.state = m.remote, m.pump, m.gsm - 24

        # Rust versions can encode None differently for the same field.
        self.pending = self.result()
        assert self.pending == 3 if self.original else self.pending in (3, 255)
        self.screen, self.loader = m.alloc(160), m.alloc(1024)
        m.wr(self.screen + 16, q(self.loader, 44, 45))
        m.wr(self.loader, q(1, 1, 0))
        m.wr(self.loader + 0x2A8, q(888, 889))
        self.tnames = {888: "empty_set"}
        self.alloc = m.alloc
        # Rows.texture_table calls hash_one::<&str> in the matching image.
        if self.original:
            self.invoke_sparse = self.call
        else:
            hash_str = min(
                pc for pc, name in m.symbols if name.endswith("::hash_one::<&str>")
            )
            self.invoke_sparse = lambda _, *args: self.call(hash_str, *args)
        for i, keys in enumerate(zip(FULL, OTHER, strict=True)):
            Rows.texture_table(self, 0x150 + i * 48, keys)

        self.nodes, self.ids, self.fields = {44: "root"}, {}, {}
        self.refs = Counter()
        self.events = []
        self.install()
        self.ref_checks = RefChecks(m, self.hook, path)
        m.uc.ctl_flush_tb()

    def wr(self, address, data):
        self.m.wr(address, bytes(data))

    def install(self):
        def addr(pc, suffix, owner=""):
            if self.original:
                return pc
            sites = {p for p, n in self.m.symbols if owner in n and n.endswith(suffix)}
            assert len(sites) == 1, (owner, suffix, sites)
            return sites.pop()

        methods = "::GraphwarPlayScreenControl>::"
        self.entry = addr(0x3DA130, methods + "update_end_game_pop_up")
        self.tie = addr(0x3D9000, methods + "add_tie_icon")
        # Entry observers leave the icon helpers and manager queries intact.
        self.hook(self.tie, lambda u: self.note("tie"), True)
        self.hook(
            addr(0x3DB3E0, methods + "add_player_victory_icon"), self.winner, True
        )
        self.hook(
            addr(0x3C2120, "::GraphwarTeamManager>::get_team"),
            lambda u: self.note("team", u.reg_read(SI) & 0xFFFFFFFF),
            True,
        )
        self.hook(
            addr(0x3C66A0, "::GraphwarPlanePosManager>::get_all_positions"),
            lambda u: self.note("positions"),
            True,
        )
        for pc, kind in ((0x3ACB00, "Control"), (0x3AC770, "Label")):
            self.hook(
                addr(pc, "::" + kind + ">", "get_node_by_name_rec::<"), self.lookup
            )
        self.hook(addr(0x447E20, "::Node>", "::Control>>::owned_cast::<"), self.cast)
        for pc, kind in (
            (0x4066C0, "Control"),
            (0x4068F0, "Node"),
            (0x4061A0, "Label"),
            (0x407580, "Texture2D"),
        ):
            suffix = "::" + kind + ">>::check_rtti"
            sites = (
                {pc}
                if self.original
                else {p for p, n in self.m.symbols if n.endswith(suffix)}
            )
            assert sites, suffix
            for site in sites:
                self.hook(site, self.check_rtti)
        self.hook(addr(0x3EC410, "::Label>::set_text::<&str>"), self.label)
        self.hook(addr(0x8AB200, "::CanvasItem>::set_visible"), self.visible)
        self.hook(
            addr(0x8A7CE0, "::variant::Variant>::nil"),
            lambda u: self.m.wr(u.reg_read(DI), q(0, 0, 0)),
        )
        self.hook(
            addr(0x8AA960, "::GodotFfiVariant>::ffi_to_variant", "::ObjectArg as "),
            self.variant,
        )
        self.hook(addr(0x3A01A0, "::Object>::call::<&str>"), self.apply)
        self.hook(
            addr(0x8AA2C0, "::variant::Variant as core::ops::drop::Drop>::drop"),
            self.drop,
        )
        self.hook(addr(0x88DCC0, "::RefCounted>::init_ref"), lambda u: self.ref(u, 1))
        self.hook(
            addr(0x88D750, "::RefCounted>::unreference"), lambda u: self.ref(u, -1)
        )
        self.hook(
            addr(0x925320, "core::cell::panic_already_mutably_borrowed"), self.conflict
        )

    def result(self):
        return self.m.rd(self.state + 0x137, 1)[0]

    def feed(self, *events):
        m = self.m
        for tag, payload in events:
            data = json.dumps({tag: payload}, ensure_ascii=False).encode()
            p, out = m.alloc(len(data)), m.alloc(72)
            m.wr(p, data)
            self.call(self.decode, out, p, len(data))
            assert 0 <= m.rq(out) - (1 << 63) < 74, (tag, payload)
            self.call(self.remote, out, m.client, m.client + 64)
        self.call(self.pump, m.handler)

    def note(self, *args):
        self.events.append((*args, self.m.rq(self.loader + 16)))

    def winner(self, u):
        self.note("winner", u.reg_read(SI) & 0xFFFFFFFF, u.reg_read(DX) & 0xFFFFFFFF)

    def cast(self, u):
        self.m.wr(u.reg_read(DI), q(0, u.reg_read(SI), u.reg_read(DX)))

    def lookup(self, u):
        path = self.nodes[u.reg_read(SI)] + "/" + self.text(u, CX, R8)
        h = self.ids.setdefault(path, len(self.ids) + 100)
        self.nodes[h] = path
        if path == CONTAINER:
            self.slot_ptr = u.reg_read(CX)
            self.slot_size = (
                self.m.sizes.get(self.slot_ptr)
                if self.original
                else self.m.blocks.get(self.slot_ptr, (None,))[0]
            )
        self.note("find", path)
        self.m.wr(u.reg_read(DI), q(1, h, h + 1))

    def check_rtti(self, u):
        p = self.m.rq(u.reg_read(DI))
        obj = self.nodes[p] if p in self.nodes else self.tnames[p]
        self.note("rtti", obj, self.text(u))

    def label(self, u):
        path = self.nodes[self.m.rq(u.reg_read(DI))]
        self.fields[path] = self.text(u)
        self.note("text", path, self.fields[path])

    def visible(self, u):
        path = self.nodes[self.m.rq(u.reg_read(DI))]
        self.fields[path] = bool(u.reg_read(SI) & 1)
        self.note("show", path, self.fields[path])

    def ref(self, u, delta):
        self.ref_checks.consume(u)
        name = self.tnames[self.m.rq(u.reg_read(DI))]
        self.refs[name] += delta
        assert self.refs[name] >= 0, name
        self.note("ref", name, delta)
        return int(delta > 0)

    def variant(self, u):
        p = self.m.rq(u.reg_read(SI))
        self.m.wr(u.reg_read(DI), q(p, 0, 0))
        self.note("variant", self.tnames[p])

    def apply(self, u):
        m = self.m
        assert self.text(u, DX, CX) == "set_texture" and u.reg_read(R9) == 1
        path = self.nodes[m.rq(u.reg_read(SI))]
        p = m.rq(u.reg_read(R8))
        self.fields[path] = self.tnames[p] if p else ""
        self.note("set", path, self.fields[path])
        m.wr(u.reg_read(DI), q(0, 0, 0))

    def drop(self, u):
        p = self.m.rq(u.reg_read(DI))
        self.note("drop", self.tnames[p] if p else "")

    def conflict(self, u):
        p = u.reg_read(DI)
        path = self.m.rd(self.m.rq(p), self.m.rq(p + 8)).decode()
        assert path == "src/graphwar_play_screen_control.rs", path
        raise BorrowConflict(self.m.u32(p + 16), self.m.u32(p + 20))

    def normal(self, entry, *args):
        m = self.m
        self.events.clear()
        before = None if self.original else m.blocks.copy()
        try:
            self.call(entry, self.screen, *args)
        except Exception:
            print(
                "Stopped at",
                hex(m.uc.reg_read(IP)),
                hex(m.rq(m.uc.reg_read(SP))),
                self.events[-5:],
            )
            raise
        self.ref_checks.finish()
        assert not any(self.refs.values()), self.refs
        assert (
            m.rq(self.loader + 16)
            == m.rq(self.state + 16)
            == m.rq(m.rq(m.client + 64) + 16)
            == 0
        )
        if not self.original:
            assert m.blocks == before, "guest allocations changed across panel refresh"
        return self.events.copy()

    def isolated_tie(self, previous):
        # Check the actual lookup argument and deallocation, independent of the
        # ten slot names created in the reset loop of a full refresh.
        m = self.m
        if self.original:
            old = set(m.sizes)
            freed = []
            self.hook(0x528070, lambda u: freed.append(u.reg_read(DI)), True)
        else:
            old = len(m.frees)
        events = self.normal(self.tie)
        if self.original:
            assert set(m.sizes) - old == {self.slot_ptr}
        else:
            freed = m.frees[old:]
        assert self.slot_size == (None if previous else len(SLOT)), self.slot_size
        assert freed == ([] if previous else [self.slot_ptr]), freed
        assert m.rd(self.slot_ptr, len(SLOT)) == SLOT.encode()

        # Simulate a live mutable borrow on the last invocation. Do not
        # resume the guest once control reaches the panic entry.
        self.events.clear()
        m.wr(self.loader + 16, q(MUT))
        try:
            self.call(self.tie, self.screen)
        except BorrowConflict as exc:
            self.ref_checks.finish()
            if self.original:
                assert exc.args == (270, 61), exc.args
            assert all(exc.args) and m.rq(self.loader + 16) == MUT
            assert not any(row[0] in ("ref", "set") for row in self.events)
            print(
                f"Isolated tie: slot allocation={self.slot_size}, borrow panic={exc.args}, "
                f"last call={self.events[-1][:-1]}"
            )
            return events, self.events.copy()
        raise AssertionError("held texture loader unexpectedly borrowed")


def state(value):
    return "GameStateInfo", dict(game_state=value)


def life(pid, alive):
    return "LifeInfo", dict(entity_id=pid, alive=alive)


def name(pid, text):
    return "NameInfo", dict(entity_id=pid, name=text)


def team(pid, number):
    return "TeamInfo", dict(entity_id=pid, team=f"Team{number}")


def skin(pid, key):
    return "SkinGraphicsInfo", dict(entity_id=pid, graphics_str=key)


def setup():
    yield "NewConnection", dict(connection_id=24)
    yield state("Setup")
    for pid, side, looks in ((7, 1, FULL), (8, 2, OTHER)):
        yield from player(pid, side, looks)
        yield "SoldierInfo", dict(player_id=pid, soldier_id=pid + 100)
        yield team(pid + 100, side)
        yield life(pid + 100, True)
    yield state("WaitingForFunctions")


def cases():
    end = state("EndingGame")
    yield "pending", [], None
    yield "untitled", [life(108, False), end], 0
    yield "late name", [name(7, "迟到")], 0
    yield "same panel", [], 0
    yield "missing key", [skin(7, "missing")], 0
    yield "restore", [skin(7, "yellow")], 0
    yield "other side", [life(107, False), life(108, True), end], 1
    yield (
        "both gone",
        [life(107, True), life(108, True), life(107, False), life(108, False), end],
        2,
    )
    yield "repeat draw", [], 2
    yield "tie after rename", [name(8, ""), name(7, "other")], 2
    yield "after draw", [life(107, True), end], 0
    yield "draw reversed", [life(108, True), life(108, False), life(107, False), end], 2
    yield "late life", [life(107, True)], 2
    yield "resettle", [end], 0
    yield (
        "no roster tie",
        [("RemoveTeam", dict(entity_id=i)) for i in (7, 8)] + [life(107, False), end],
        2,
    )
    yield (
        "position tie",
        [("PosInfo", dict(entity_id=107, pos_x=1.0, pos_y=2.0, radius=0.4))],
        2,
    )
    yield "position victory", [skin(107, "green"), life(107, True), end], 0
    yield "restore team", [team(7, 1)], 0


def check_panel(key, result, events, fields):
    assert [row[1] for row in events if row[0] == "find"][:2] == [TEAM, SELF]
    texts = [(row[1], row[2]) for row in events if row[0] == "text"]
    if result is None:
        assert not texts and not fields
        return
    assert len(fields) == 42
    own = ("YOU WON", "YOU lOST", "YOU DID NOT WIN")[result]
    assert texts == [
        (TEAM, ("Team 1 Victory!", "Team 2 Victory!", "Tie!")[result]),
        (SELF, "" if key == "position victory" else own),
    ], (key, texts)
    assert sum(row[0] == "set" and not row[2] for row in events) == 30
    assert sum(row[0] == "show" and not row[2] for row in events) == 10
    writes = [row[2] for row in events if row[0] == "set" and row[2]]
    assert sum(row[0] == "ref" and row[2] == 1 for row in events) == len(writes)
    assert sum(row[0] == "tie" for row in events) == (key in TIE_CASES)
    if result == 2:
        assert writes == (["empty_set"] if key in TIE_CASES else []), (key, writes)
        fallback = key in ("no roster tie", "position tie")
        assert any(row[0] == "positions" for row in events) == fallback, key


def previous_trace(events):
    """Require the old upcast after the texture clone and under the shared borrow."""
    i = events.index(("show", CONTAINER, True, 0)) + 1
    assert events[i : i + 3] == [UPCAST, CLONE, INIT]
    return events[:i] + [CLONE, INIT, (*UPCAST[:-1], 1)] + events[i + 3 :]


def compare(key, expected, actual):
    for i, (want, got) in enumerate(zip_longest(expected, actual)):
        assert want == got, (key, i, "expected", want, "got", got)


def check(path=None, reference=None, *, previous=False, trace=False):
    panel = Popup(path)
    panel.feed(*setup())
    observations = {}
    for key, feeds, result in cases():
        if feeds:
            panel.feed(*feeds)
        events = panel.normal(panel.entry, panel.m.client)
        assert panel.result() == (panel.pending if result is None else result), (
            key,
            panel.result(),
        )
        check_panel(key, result, events, panel.fields)
        if reference is not None:
            expected, fields = reference[key]
            compare(
                key,
                previous_trace(expected) if previous and key in TIE_CASES else expected,
                events,
            )
            assert fields == panel.fields, key
        observations[key] = (events, panel.fields.copy())
        if trace:
            print(
                key,
                result,
                [row[2] for row in events if row[0] == "text"],
                [row[2] for row in events if row[0] == "set" and row[2]],
                len(events),
            )

    isolated, held = panel.isolated_tie(previous)
    if reference is None:
        for key in TIE_CASES:
            events = observations[key][0]
            compare(key, isolated, events[events.index(("tie", 0)) :])
        assert [row[1] for row in isolated if row[0] == "find"] == [CONTAINER, SKIN]
        i = isolated.index(("show", CONTAINER, True, 0)) + 1
        assert isolated[i : i + 3] == [UPCAST, CLONE, INIT]
        compare("held loader", [(*row[:-1], MUT) for row in isolated[: i + 1]], held)
    else:
        normal, fault = reference["isolated"]
        compare(
            "isolated tie", previous_trace(normal) if previous else normal, isolated
        )
        compare("held loader", fault[:-1] if previous else fault, held)
    panel.ref_checks.finish()
    print("panel outer RefCounted checks", panel.ref_checks.count)
    total = sum(len(rows) for rows, _ in observations.values())
    rtti = sum(row[0] == "rtti" for rows, _ in observations.values() for row in rows)
    mode = "original" if reference is None else ("previous" if previous else "player")
    print(
        f"{mode}: {len(observations)} refreshes, {total - rtti} calls + {rtti} RTTI, "
        f"pending={panel.pending}, {len(TIE_CASES) if previous else 0} expected tie differences"
    )
    observations["isolated"] = (isolated, held)
    return observations


PHASES = (
    "Connecting",
    "Setup",
    "WaitingForFunctions",
    "CalculatingResults",
    "SynchronizingResults",
    "ExecutingResults",
    "EndingGame",
    "Disconnected",
)


def state_messages(path):
    """Check that set_state publishes the phase before resolving a winner."""
    v = Popup(path)
    v.feed(*setup())
    m = v.m
    assert v.pending == v.result()
    state = 0x4780C0 if v.original else m.pick("::GraphwarGameStateManager>::set_state")
    qadd = 0x3D3530 if v.original else m.qadd
    encode = 0x504500 if v.original else m.encode
    publications = []

    def observe(u, pc, *_):
        event = u.reg_read(SI)
        if m.rq(event) == (1 << 63) + 30:
            publications.append((v.result(), m.rd(event, 72)))

    m.uc.hook_add(UC_HOOK_CODE, observe, begin=qadd, end=qadd)
    m.uc.ctl_flush_tb()
    rows = []
    for old in (v.pending, 0, 1, 2):
        for i, name in enumerate(PHASES):
            m.wr(v.state + 0x137, bytes([old]))
            v.call(state, v.state + 24, i)
            ((prior, event),) = publications
            publications.clear()
            assert prior == old and event[8] == i
            assert v.result() == (2 if i == 6 else old)
            out, raw = m.alloc(24), m.alloc(72)
            m.wr(raw, event)
            v.call(encode, out, raw)
            cap, ptr, n = struct.unpack("<3Q", m.rd(out, 24))
            assert 0 < n <= cap < (1 << 23) and n < 128, (cap, ptr, n)
            data = m.rd(ptr, n)
            assert (
                data
                == json.dumps(
                    {"GameStateInfo": dict(game_state=name)}, separators=(",", ":")
                ).encode()
            )
            rows.append(data)
            v.call(v.pump, m.handler)
    print(
        "pending",
        v.pending,
        "set_state",
        hex(state),
        "serialize",
        hex(encode),
        len(rows),
        "writes",
        len(set(rows)),
        "wire forms",
    )
    return rows


def main():
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--player", type=Path, help="strict comparison against the original"
    )
    parser.add_argument(
        "--previous", type=Path, help="require the old allocation and RTTI differences"
    )
    parser.add_argument(
        "--trace", action="store_true", help="show labels and textures per refresh"
    )
    args = parser.parse_args()
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    expected_wire = state_messages(None)
    reference = check(trace=args.trace)
    if args.player:
        assert state_messages(args.player) == expected_wire
        check(args.player, reference, trace=args.trace)
    if args.previous:
        assert state_messages(args.previous) == expected_wire
        check(args.previous, reference, previous=True, trace=args.trace)


if __name__ == "__main__":
    main()
