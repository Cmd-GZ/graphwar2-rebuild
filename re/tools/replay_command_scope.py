"""Check Linux replay navigation, replay pause and their root borrow scopes.

Run process_button_pressed and ReplayPlayer on both guests. The empty-interval
fixture follows replay_empty_scope.py. Supply manager lookups, Instant::now,
Godot RTTI, label, audio and redraw endpoints. Keep the plane's real bind,
deref and drop, and stop at entry to GraphwarPlane::clear_state.
"""

import argparse
from itertools import product
from pathlib import Path
from struct import pack, unpack

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from linux_oracle import REF_DIR
from master_bus import bind_master_index
from player_machine import Machine, DI, SI, DX, CX, IP, SP
from screen_lifetime import q, PlayerNodes
from setup_pair import WRITER
from unicorn import UC_HOOK_MEM_WRITE

NEG = (1 << 64) - 1
TOKENS = dict(next="\u23ed", previous="\u23ee\ufe0e", toggle="play_pause")
LOCATIONS = dict(
    next=(503, 38),
    previous=(491, 38),
    toggle=(471, 38),
    panel=(488, 49),
    audio=(474, 43),
    reborrow=(474, 86),
)


class BorrowError(Exception):
    pass


class Buttons(PlayerNodes):
    def __init__(self, player):
        self.ref = not player
        Machine.__init__(self, player or REF_DIR / "game/libgraphwarrust.so", reference=self.ref)
        if self.ref:
            assert self.rq(0x9BAC98) == 0x3C2530
            assert self.rq(0x9BAA60) == 0x8AB760 and self.rq(0x9BA908) == 0x8B2F10
        video = self.ref or any(name == WRITER for _, name in self.symbols)
        self.mode, self.backend, self.panel, self.audio = (
            (0x1704, 0x1668, 0x16C8, 0x16F0) if video else (0x204, 0x168, 0x1C8, 0x1F0)
        )
        self.unset = 10**9 if self.ref else 0xFFFFFFFF
        self.locations = {}
        self.root = self.alloc(0x1800)
        self.rc = {
            k: self.alloc(0x300) for k in ("backend", "panel", "audio", "tick", "state", "modules")
        }
        self.b = self.rc["backend"] + 24
        self.c = self.b + 0x1E0
        self.plane = self.alloc(0x200)
        self.cell = self.alloc(0x30)
        self.ptr = self.alloc(0x40)
        self.wq(self.ptr, self.cell)
        self.table = self.alloc(8)
        self.wq(self.table, 5)
        self.key = self.alloc(16)

        def pc(rva, name):
            return rva if self.ref else self.pick(name)

        self.entry = pc(0x3B0830, "::GraphwarRootNode>::process_button_pressed")
        self.receivers = {}
        for label, rva, name in [
            ("next", 0x3D68B0, "go_to_next_checkpoint"),
            ("previous", 0x3D6BB0, "go_to_previous_checkpoint"),
            ("toggle", 0x3D6080, "toggle_pause"),
            ("query", 0x3D7630, "is_paused"),
            ("inject", 0x3D61A0, "inject_events"),
        ]:
            addr = pc(rva, "::GraphwarReplayPlayer>::" + name)
            if not self.ref and label in ("toggle", "query"):
                self.receivers[label] = self.pause_receiver(label, addr)
            self.watch(
                addr,
                lambda u, *_, label=label: self.replay(u, label),
            )

        for rva, name, fn in [
            (
                0x46AA50,
                "graphwar_tick_handler::GraphwarTickHandler>",
                lambda u: self.manager(u, "tick"),
            ),
            (
                0x46BE70,
                "graphwar_game_state_manager::GraphwarGameStateManager>",
                lambda u: self.manager(u, "state"),
            ),
            (0x8F3A10, "<std::time::Instant>::now", self.now),
            (0x4BDED0, "::GraphwarPlane>::clear_state", lambda u: self.view(u, "plane", self.plane)),
            (
                0x8B2F10,
                "::RichTextLabel>::clear",
                lambda u: self.view(u, "label", self.rc["panel"] + 0x50),
            ),
            (
                0x8AB760,
                "::CanvasItem>::queue_redraw",
                lambda u: self.view(u, "redraw", self.root + 0x28),
            ),
            (0x89ED60, "::AudioServer as godot_core::obj::traits::Singleton>::singleton", self.server),
            (0x89D7A0, "::AudioServer>::set_bus_mute", self.mute),
            (0x9252F0, "core::cell::panic_already_borrowed", self.panic),
            (0x925320, "core::cell::panic_already_mutably_borrowed", self.panic),
        ]:
            if name.endswith("Handler>") or name.endswith("Manager>"):
                name = "::get_module::<gw2_rebuild::" + name
            self.hook(pc(rva, name), fn)
        for typ, addr in [
            ("GraphwarPlane", 0x406F60),
            ("RichTextLabel", 0x4079B0),
            ("AudioServer", 0x406A50),
        ]:
            addresses = (
                [addr]
                if self.ref
                else {p for p, n in self.symbols if n.endswith(f"::{typ}>>::check_rtti")}
            )
            assert addresses
            for a in addresses:
                self.hook(a, lambda u: None)
        if self.ref:
            self.hook(0x4DD070, self.bus_index)
        else:
            self.bind_master_bus(player)
        self.hidden = self.rc["audio"] + 0xE9
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.hidden_write, begin=self.hidden, end=self.hidden)
        for name in ("backend", "panel", "audio"):
            addr = self.rc[name] + 16
            self.uc.hook_add(UC_HOOK_MEM_WRITE, self.borrow, name, begin=addr, end=addr)
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.borrow, "bind", begin=self.cell + 24, end=self.cell + 24
        )

    def borrow(self, u, kind, addr, size, value, name):
        assert size == 8
        self.trace.append((name, -1 if value & NEG == NEG else value))
        if name == "audio" and (value & NEG) == NEG and self.busy == "reborrow":
            # Synthetic interference only, between the two backend borrows.
            assert self.rq(self.b - 8) == 0
            self.wq(self.b - 8, NEG)

    def hidden_write(self, u, kind, addr, size, value, _):
        assert addr == self.hidden and size == 1
        assert self.rq(self.b - 8) == 1 and self.rq(self.rc["audio"] + 16) == NEG
        self.trace.append(("hidden", value))

    def view(self, u, name, addr):
        assert u.reg_read(DI) == addr
        assert self.rq(self.cell + 24) == (name == "plane")
        self.trace.append(name)

    def pause_receiver(self, label, callee):
        # Neither pause method consumes self. Some builds omit its LEA.
        # Check the actual caller and require a write before any callee read.
        toggle = label == "toggle"
        caller = self.pick("::on_replay_toggle_pause" if toggle else "::on_update_replay_mute")
        reg = "rbx" if toggle else "r15"
        cs = Cs(CS_ARCH_X86, CS_MODE_64)
        before = []
        for pc, n, op, args in cs.disasm_lite(self.rd(caller, 0x100), caller):
            if op == "call":
                if args.startswith("0x"):
                    assert int(args, 16) == callee
                else:
                    assert args.startswith("qword ptr [rip ")
                    disp = int.from_bytes(self.rd(pc + n - 4, 4), "little", signed=True)
                    assert self.rq(pc + n + disp) == callee
                break
            before.append((op, args))
        else:
            raise ValueError("missing pause call")
        assert before[-1] == ("lea", f"rsi, [{reg} + 0x1f8]")
        if before[-2] == ("lea", f"rdi, [{reg} + 0x18]"):
            return pc + n, self.b
        assert before[-2][0] == "je" and before[-3] == ("cmp", "ecx, 2" if toggle else "eax, 2")
        assert all(not arg.startswith(("rdi,", "edi,")) for _, arg in before)
        cs.detail = True
        for ins in cs.disasm(self.rd(callee, 0x80), callee):
            reads, writes = ins.regs_access()
            assert all(ins.reg_name(r) not in ("rdi", "edi", "di", "dil") for r in reads)
            if ins.mnemonic == "jae":
                # The RefCell overflow arm passes a new panic location.
                assert self.rd(int(ins.op_str, 16), 3) == bytes.fromhex("48 8d 3d")
            else:
                assert ins.mnemonic not in ("call", "ret") and not ins.mnemonic.startswith("j")
            if any(ins.reg_name(r) == "rdi" for r in writes):
                assert ins.mnemonic == "lea"
                return pc + n, self.root
        raise ValueError("unverified unused pause receiver")

    def replay(self, u, name):
        if name in self.receivers:
            assert (self.rq(u.reg_read(SP)), u.reg_read(DI)) == self.receivers[name]
        else:
            assert u.reg_read(DI) == self.b
        assert self.rq(self.b - 8) == (1 if name == "query" else NEG)
        if name == "inject":
            assert u.reg_read(CX) == self.c and (u.reg_read(DX) & 0xFFFFFFFF) == 5
            assert u.reg_read(SI) == 0
        else:
            assert u.reg_read(SI) == self.c
        self.trace.append(name)

    def manager(self, u, name):
        assert u.reg_read(DI) == self.rc["modules"] + 24 and self.rq(self.rc["modules"] + 16) == 1
        addr = self.rc[name]
        self.wq(addr, self.rq(addr) + 1)
        return addr

    def now(self, u):
        assert self.rq(self.rc["tick"] + 16) == NEG
        self.n += 1
        u.reg_write(DX, 200_000_000 + self.n)
        return 100

    def server(self, u):
        u.reg_write(DX, 1002)
        return 2

    def bind_master_bus(self, player):
        # Keep the player's get_bus_index body, including the inlined form.
        # As in campaign_root, provide the StringName and ptrcall endpoints.
        layout, method = bind_master_index(self, player, self.hook)
        binding = layout.binding
        master = self.alloc(8)
        self.hook("::BindingStorage>::ensure_main_thread", lambda _: 0)

        def validate_server(u, *_):
            assert self.rd(u.reg_read(DI), 16) == q(2, 1002)
            self.bus_calls.append("server")

        self.watch(self.pick("::AudioServer>::__validated_obj"), validate_server)

        def create_name(u):
            assert u.reg_read(DX) == 6 and self.rd(u.reg_read(SI), 6) == b"Master"
            self.bus_calls.append("create")
            self.wq(u.reg_read(DI), master)

        def get_index(u):
            if layout.mode == "lazy":
                assert self.rq(layout.table("server") + 8) == 0
            assert u.reg_read(DI) == method and u.reg_read(SI) == 2
            assert self.rq(self.rq(u.reg_read(DX))) == master
            self.bus_calls.append("index")
            self.wq(u.reg_read(CX), 17)

        def drop_name(u):
            assert self.rq(u.reg_read(DI)) == master
            self.bus_calls.append("drop")

        for offset, fn in ((0x2F0, create_name), (0x410, get_index), (0x1228, drop_name)):
            stub = self.alloc(16)
            self.wr(stub, b"\xc3")
            self.wq(binding + offset, stub)
            self.hook(stub, fn)

    def bus_index(self, u):
        assert self.rd(u.reg_read(SI), u.reg_read(DX)) == b"Master"
        assert self.rd(u.reg_read(DI), 16) == q(2, 1002)
        self.bus_calls.append("index")
        return 17

    def mute(self, u):
        assert self.rd(u.reg_read(DI), 16) == q(2, 1002)
        assert u.reg_read(SI) == 17
        assert self.rq(self.b - 8) == 1 and self.rq(self.rc["audio"] + 16) == NEG
        assert self.bus_calls == (["index"] if self.ref else ["create", "server", "index", "drop"])
        self.bus_calls.clear()
        self.trace.append(("mute", u.reg_read(DX)))

    def panic(self, u):
        loc = u.reg_read(DI)
        assert self.rd(self.rq(loc), self.rq(loc + 8)) == b"src/graphwar_root_node.rs"
        which = self.op if self.busy == "backend" else self.busy
        line = self.u32(loc + 16), self.u32(loc + 20)
        shared = which == "reborrow"
        fail = (
            "core::cell::panic_already_mutably_borrowed"
            if shared
            else "core::cell::panic_already_borrowed"
        )
        if self.ref:
            assert line == LOCATIONS[which], (line, which)
            assert u.reg_read(IP) == (0x925320 if shared else 0x9252F0)
        else:
            assert u.reg_read(IP) == self.one(fail)
        self.locations[which] = line
        raise BorrowError

    def run(
        self,
        op,
        mode=4,
        tag=0,
        client=1,
        plane=1,
        panel=1,
        audio=1,
        paused=0,
        muted=0,
        empty=0,
        busy=None,
        held=1,
    ):
        self.bus_calls = []
        self.n, self.trace, self.op, self.busy = 0, [], op, busy
        r, b = self.root, self.b
        self.wr(r, bytes(0x1800))
        self.wr(r + self.mode, bytes([mode]))
        self.wr(r + 0x20, q(plane, 7, 1007, self.ptr))
        self.wr(self.cell, q(0, self.plane, 0, 0, 0, 0))
        for name, addr in self.rc.items():
            self.wr(addr, q(1, 1, held if name == busy else 0) + bytes(0x300 - 24))
        for obj, active in (("backend", 1), ("panel", panel), ("audio", audio)):
            if active:
                self.wq(r + getattr(self, obj), self.rc[obj])
        # A single checkpoint, no event payloads. Start the clock at or above
        # 5 so navigation uses the zero-step injection path on both guests.
        start = 0 if op == "next" else 7
        # Tag 1 with usize::MAX is a synthetic wrapping cursor. The recorded
        # interval and nonempty cursor cases are covered by replay_seek_tail.
        self.wr(b, q(tag, NEG, 0, 8, 0, 1, self.table, 1 - empty, 0, 4, 0, start))
        self.wr(self.c, q(client, 0, 0, 0, 0, 0, 0, 0, self.rc["modules"]))
        sound = self.rc["audio"] + 0xE8
        self.wr(sound, bytes([muted, paused]))
        clock = self.rc["tick"] + 24
        self.wr(
            clock, pack("<QI4xQI4xQI20xI", 10, 0, 0, 30_000_000, 50, 0 if paused else self.unset, 7)
        )
        token = TOKENS[op].encode()
        self.wr(self.key, token)
        try:
            self.invoke(self.entry, r, self.key, len(token))
        except BorrowError:
            self.trace.append("panic")
        except Exception:
            print(self.op, self.busy, hex(self.uc.reg_read(IP)), self.trace)
            raise
        assert not self.bus_calls
        assert self.rd(r + self.mode, 1) == bytes([mode])
        assert self.rq(self.cell + 24) == 0
        for name, addr in self.rc.items():
            assert self.rq(addr) == 1 and self.rq(addr + 8) == 1
            expected = held if name == busy else 0
            if busy == "reborrow" and name in ("audio", "backend"):
                expected = NEG
            assert self.rq(addr + 16) == expected, (name, self.trace)
        frozen = None if self.u32(clock + 40) == self.unset else unpack("<QI", self.rd(clock + 32, 12))
        return (
            self.trace,
            self.n,
            self.u32(b + 88),
            self.u32(clock + 64),
            frozen,
            unpack("<QI", self.rd(clock, 12)),
            tuple(self.rd(sound, 2)),
        )


def cases():
    for op in TOKENS:
        for mode in range(4):
            yield dict(op=op, mode=mode, busy="backend")
        for tag, client, present, paused, muted, empty in product(range(3), *([range(2)] * 5)):
            yield dict(
                op=op,
                tag=tag,
                client=client,
                plane=present,
                panel=present,
                audio=present,
                paused=paused,
                muted=muted,
                empty=empty,
            )
        for held in (1, NEG):
            for busy in ("backend", "panel", "audio"):
                yield dict(op=op, busy=busy, held=held)
    yield dict(op="toggle", busy="reborrow")
    yield dict(op="previous", plane=0)
    yield dict(op="previous", panel=0)


def check(case, row):
    trace, n, tick, clock, frozen, base, sound = row
    op, busy = case["op"], case.get("busy")
    start = 0 if op == "next" else 7
    muted = case.get("muted", 0)
    paused = case.get("paused", 0)
    if case.get("mode", 4) != 4:
        assert row == ([], 0, start, 7, None, (10, 0), (0, 0))
        return
    calls = []
    prev = op == "previous"
    plane = prev and case.get("plane", 1)
    if plane:
        calls.extend([("bind", 1), "plane", ("bind", 0)])
    if prev and case.get("panel", 1):
        if busy == "panel":
            assert trace == calls + ["panic"]
            return
        calls.extend([("panel", -1), "label", ("panel", 0)])
    if busy == "backend":
        assert trace == calls + ["panic"]
        return
    calls.append(("backend", -1))
    active = case.get("tag", 0) != 2 and case.get("client", 1)
    if active:
        calls.append(op)
        if op != "toggle" and not case.get("empty"):
            calls.append("inject")
    calls.append(("backend", 0))
    if plane:
        calls.append("redraw")
    hidden = paused
    if op == "toggle" and case.get("audio", 1):
        if busy == "audio":
            assert trace == calls + ["panic"]
            return
        calls.append(("audio", -1))
        if busy == "reborrow":
            assert trace == calls + ["panic"]
            return
        calls.append(("backend", 1))
        if active:
            calls.append("query")
        hidden = int(active and not paused)
        calls.extend([("hidden", hidden), ("mute", muted | hidden), ("backend", 0), ("audio", 0)])
    assert trace == calls, (case, calls, trace)
    assert sound == (muted, hidden), (case, sound, hidden)
    expected_pause = paused
    if active:
        expected_pause = not paused if op == "toggle" else True
    assert (frozen is not None) == expected_pause
    injected = "inject" in calls
    assert tick == (5 if injected else start)
    assert clock == (5 if injected and prev else 7)
    if injected:
        assert (n, frozen, base) == (2, (100, 200000002), (100, 170000001))
    elif active and op == "toggle" and paused:
        assert (n, frozen, base) == (1, None, (60, 200000001))
    else:
        assert n == int(active and (not paused or op == "toggle"))
        assert base == (10, 0)


def negative_controls(guest):
    # Verify the recorded order and the bus value both matter, independently
    # of the final clock and audio fields. No guest code is patched.
    for op, target in [("previous", "redraw"), ("toggle", ("mute", 1))]:
        row = guest.run(op)
        calls = row[0]
        if op == "previous":
            calls.remove(target)
        else:
            calls[calls.index(target)] = ("mute", 0)
        try:
            check(dict(op=op), row)
        except AssertionError:
            continue
        raise AssertionError(("missed negative control", target))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--player", type=Path, required=True, help="Unstripped Linux player with or without video"
    )
    ap.add_argument("--check", action="store_true", required=True)
    args = ap.parse_args()
    if not __debug__:
        ap.error("Assertions required")
    original, player = Buttons(None), Buttons(args.player)
    for count, case in enumerate(cases(), 1):
        ref = original.run(**case)
        check(case, ref)
        got = player.run(**case)
        assert got == ref, (case, ref, got)
    assert count == 321
    assert original.locations == LOCATIONS
    negative_controls(original)
    for guest in (original, player):
        print("Reference" if guest.ref else "Player", "root borrow sites", guest.locations)
    for op in TOKENS:
        print(op, original.run(op))
    print("PASS", count, "paired Linux root replay command traces and two rejected trace mutations")


if __name__ == "__main__":
    main()
