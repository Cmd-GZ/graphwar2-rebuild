#!/usr/bin/env python3
"""Compare setup option requests, leader decisions and icon updates on Linux x86-64.

Use the pinned 2.0.60 ELF and an unstripped player ELF in Unicorn. Both server
guests use in-memory byte streams. Compare all outgoing bytes, then feed only
the four decoded mode events to separate setup clients, once per server tick.
The local client role is scripted independently of the server connections.
Godot handles, textures, visibility and signals are substitutes. This does not
measure live networking, scheduling probabilities, input delivery or pixels.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE

from game_client_oracle import HIGH
from linux_oracle import LinuxOracle, REF_DIR, SHA256, emu
from player_machine import AX, DI, DX, SI, SP
from remote_server_lifetime import (
    CLIENTS,
    GUEST,
    HELLO,
    LEADER,
    V6,
    OriginalRoom,
    Room,
    frame,
    frames,
)
from result_authority_player import return_sites
from setup_mode_oracle import FLAGS, MODES, Options, packets
from setup_pair import BUTTONS, PARENT
from setup_row_handles import Control, Run

NAMES = tuple(mode[3] for mode in MODES)
ORDER = tuple(range(4))
CYCLE = (3,) * 6 + (0,) * 4 + (1,) * 2 + (2,) * 2
CONNECTIONS = {LEADER: 89, GUEST: 90}  # simulated fd -> connection ID
SETUP, STARTED = 1, 2


def requests(order):
    return b"".join(frame(NAMES[i] + "ModeChangeRequest") for i in order)


def flow():
    four = requests(ORDER)
    yield "hello", {fd: HELLO for fd in CLIENTS}
    yield "empty", {fd: four for fd in CLIENTS}
    yield (
        "join",
        {
            fd: frame("NewPlayerRequest", connection_id=cid) + four
            for fd, cid in CONNECTIONS.items()
        },
    )
    yield "guest", {GUEST: four}
    yield "leader", {LEADER: four}
    yield "burst", {LEADER: four * 2, GUEST: four}
    yield "cycle", {LEADER: requests(CYCLE)}
    yield "start", {LEADER: four + frame("GameStartRequest") + four}
    yield "started", {LEADER: four}


class Authority:
    """Read the player table at is_leader entry and its actual bool at return."""

    def __init__(self, m):
        self.m = m
        self.events = []
        self.pending = None
        self.sites = set()
        if isinstance(m, Room):
            self.players = m.manager("player_manager")
            leader = m.pick("::GraphwarRemoteEventHandler>::is_leader")
            exits = return_sites(m, leader)
            methods = [
                m.pick(
                    f"::GraphwarGameStateManager>::request_{key.lower()}_mode_change"
                )
                for key in NAMES
            ]
        else:
            self.players = m.managers[4]
            leader, exits = 0x3E5910, [0x3E5A35]
            methods = [0x4764B0, 0x477410, 0x476730, 0x4765F0]
        m.uc.hook_add(UC_HOOK_CODE, self.enter, begin=leader, end=leader)
        for pc in exits:
            m.uc.hook_add(UC_HOOK_CODE, self.leave, begin=pc, end=pc)
        for i, pc in enumerate(methods):
            m.uc.hook_add(UC_HOOK_CODE, self.mode, user_data=i, begin=pc, end=pc)
        m.uc.ctl_flush_tb()

    def enter(self, u, *_):
        assert self.pending is None
        table = self.players + 24  # HashMap<player_id, connection_id>
        owners = tuple(
            sorted(self.m.u32(p + 4) for p in LinuxOracle.buckets(self.m, table, 8))
        )
        assert len(owners) == self.m.rq(table + 24)
        self.pending = u.reg_read(SP), u.reg_read(SI) & 0xFFFFFFFF, owners

    def leave(self, u, *_):
        sp, cid, owners = self.pending
        assert sp == u.reg_read(SP)
        allowed = u.reg_read(AX) & 255
        assert allowed == (cid == min(owners, default=None)), (cid, owners, allowed)
        self.events.append(("leader", cid, owners, allowed))
        self.pending = None

    def mode(self, u, pc, size, i):
        assert self.pending is None and u.reg_read(DI) == self.m.gsm
        self.sites.add((i, self.m.rq(u.reg_read(SP))))
        self.events.append((NAMES[i], self.m.rd(self.m.gsm + 288, 1)[0]))


def expected_dispatch(calls, owners, phase):
    """Only successful joins and one successful start occur in this script."""
    events = []
    for cid, tag in calls:
        if tag == 4:  # NewConnectionRequest
            continue
        if tag == 8:  # NewPlayerRequest
            owners.add(cid)
            continue
        assert 18 <= tag <= 21 or tag == 31
        allowed = cid == min(owners, default=None)
        events.append(("leader", cid, tuple(sorted(owners)), allowed))
        if allowed:
            if tag == 31:  # GameStartRequest
                phase = STARTED
            else:
                events.append((NAMES[tag - 18], phase))
    return events, phase


def server(path, seed, trace):
    ref, player = OriginalRoom(seed), Room(path, seed)
    left, right = Authority(ref), Authority(player)
    order = (90, 89) if seed == 78901 else (89, 90)
    counts = (8, 0, 8 if order[0] == 90 else 4, 0, 4, 8, 14, 8, 0)
    steps = []
    owners, phase = set(), SETUP
    total = checks = 0
    for tick, ((label, up), count) in enumerate(zip(flow(), counts, strict=True), 1):
        accept = [(LEADER, "127.0.0.1"), (GUEST, V6)] if tick == 1 else []
        left.events.clear()
        right.events.clear()
        report = ref.step(tick, accept=accept, receive=up.items())
        stream = player.step_wire(tick, accept, up)
        assert report["connections"] == [[cid, fd] for fd, cid in CONNECTIONS.items()]
        assert not report["closed"] and report["ids"] == player.u32(player.ident)
        assert report["stream"] == stream and ref.writes == player.writes, (seed, label)
        total += sum(map(len, ref.writes.values()))
        calls = report["dispatch"]
        assert len(calls) == sum(len(frames(data)) for data in up.values())
        if label == "join":
            assert tuple(cid for cid, tag in calls if tag == 8) == order
        expected, phase = expected_dispatch(calls, owners, phase)
        assert left.pending is right.pending is None
        assert left.events == right.events == expected, (
            label,
            left.events,
            right.events,
            expected,
        )
        assert (
            ref.rd(ref.gsm + 288, 1) == player.rd(player.gsm + 288, 1) == bytes([phase])
        )
        checks += sum(row[0] == "leader" for row in expected)
        down = [
            [
                e
                for e in frames(ref.writes.get(fd, b""))
                if next(iter(e)).endswith("ModeInfo")
            ]
            for fd in CLIENTS
        ]
        assert down[0] == down[1] and len(down[0]) == count, (label, down)
        modes = down[0]
        if label == "start":
            # Four applied changes followed by a sync of the same four values.
            assert [v for k, v, *_ in expected if k != "leader"] == [SETUP] * 4 + [
                STARTED
            ] * 4
            assert sorted(modes[:4], key=str) == sorted(modes[4:], key=str)
        steps.append((label, modes))
        if trace:
            print(label, "requests", calls, "dispatch", left.events, "mode info", modes)
    assert left.sites == set(enumerate((0x3DFD9A, 0x3DF296, 0x3DF7A4, 0x3DF58D)))
    print(
        "join order",
        order,
        "ticks",
        len(steps),
        "leader checks",
        checks,
        "mode info per peer",
        counts,
        "all downstream bytes",
        total,
    )
    return steps


class Setup(Control):
    # Use real leader and mode reads, without Control's early exit or guest-only row guard.
    node = Run.node

    def __init__(self, path):
        super().__init__(path)
        m = self.m
        self.nodes[PARENT[0]] = "parent"
        self.visible = True
        self.writes = []
        self.run("ready", present=BUTTONS[:4])
        self.install(0x4071D0, "::GraphwarButton>>::check_rtti", lambda u: 0)
        for i, (_, pc, _, name, variants) in enumerate(MODES):
            if not self.original:
                module = "turn" if name == "Turn" else "mode"
                pc = m.pick(
                    f"::hash_one::<&gw2_rebuild::graphwar_{module}_manager::{name}Mode>"
                )
            Options.populate(self, i, pc, range(len(variants)))
            # Register the synthetic handles populated by Options for Run.texture_ref.
            for k, variant in enumerate(variants):
                token = 101 + 10 * i + k
                assert token not in self.tnames
                self.tnames[token] = variant

        def packed(u):
            u.reg_write(DX, 0x2001)
            return 0x1001

        # Keep the harness's root and registered controls. Read the five initial
        # cache bytes from the real constructor with stand-in PackedScenes.
        self.install(0x4B1B60, "::save_load::load::<|::PackedScene, &str>", packed)
        init = (
            0x4CF440
            if self.original
            else m.pick(
                "::GraphwarSetupControl as godot_core::gen::classes::control::re_export::IControl>::init"
            )
        )
        obj = m.alloc(0x200)
        self.call(init, obj, self.scene + 0x158)
        for off in FLAGS[:4] + [0x1F5]:
            m.wr(self.scene + off, m.rd(obj + off, 1))
        assert self.cache() == (3, 0, 1, 1) and self.leader() == 2
        if self.original:
            del m.hook_funcs[0x46ABC0]
            m.hook_funcs[0x8AD040] = lambda u: int(self.visible)
        else:
            del m.hooks[
                m.pick(
                    "::get_module::<gw2_rebuild::graphwar_mode_manager::GraphwarModeManager>"
                )
            ]
            m.hooks[m.pick("::CanvasItem>::is_visible_in_tree")] = lambda u: int(
                self.visible
            )
        self.install(
            0x3EC6F0,
            "::Button>::set_button_icon::<&godot_core::obj::gd::Gd<|::Texture2D>>",
            self.icon,
        )
        self.pump = 0x3D3630 if self.original else m.pump
        self.remote = 0x3E2830 if self.original else m.remote
        self.encode = 0x504500 if self.original else m.encode
        m.uc.ctl_flush_tb()

    def icon(self, u):
        button = self.m.rq(u.reg_read(DI))
        self.writes.append((self.buttons[button], self.m.rq(u.reg_read(SI))))

    def cache(self):
        return tuple(self.m.rd(self.scene + off, 1)[0] for off in FLAGS[:4])

    def leader(self):
        return self.m.rd(self.scene + 0x1F5, 1)[0]

    def refresh(self, *events, visible=True):
        self.visible = visible
        m = self.m
        self.writes = []
        self.events = []
        before = self.cache()
        for event in events:
            data = json.dumps(event, separators=(",", ":")).encode()
            p, out = m.alloc(len(data)), m.alloc(72)
            m.wr(p, data)
            self.call(self.decode, out, p, len(data))
            assert 0 <= m.rq(out) - HIGH < 74, event
            self.call(self.remote, out, m.client, m.client + 64)
            self.call(self.pump, m.client + 8)
        assert not self.writes and self.cache() == before
        self.call(self.entries["process"], self.scene)
        return self.cache(), self.writes, self.leader()

    def press(self, order):
        m = self.m
        before = self.cache()
        self.writes = []
        assert m.rq(m.queue + 48) == 0
        for i in order:
            (p,) = [p for p, name in self.buttons.items() if name == BUTTONS[i]]
            assert m.rq(p + 72) == 1
            slot = m.rq(p + 64)
            box, vt = m.rq(slot), m.rq(slot + 8)
            entry = m.rq(vt + 32)
            if self.original:
                assert entry == (0x4D1E60, 0x4D2550, 0x4D1D50, 0x4D1CA0)[i]
            assert m.rq(box) == self.backend
            self.call(entry, box, 1, 0)
            assert self.cache() == before and not self.writes
        cap, ptr, head, n = struct.unpack("<4Q", m.rd(m.queue + 24, 32))
        assert n == len(order)
        transcript = []
        for i in range(n):
            event = ptr + ((head + i) % cap) * 72
            assert m.rq(event) - HIGH == order[i] + 18
            out = m.alloc(24)
            self.call(self.encode, out, event)
            wire = m.rd(m.rq(out + 8), m.rq(out + 16))
            transcript.append(len(wire).to_bytes(2, "big") + wire)
        assert b"".join(transcript) == requests(order)
        self.call(self.pump, m.client + 8)
        assert m.rq(m.queue + 48) == 0 and not self.writes and self.cache() == before
        assert self.refresh()[:2] == (before, [])


def client(path, steps, trace):
    ui = Setup(path)
    observations = []

    def sample(label, *events, visible=True):
        result = ui.refresh(*events, visible=visible)
        observations.append((label, result))
        if trace:
            print("client", label, *result)
        return result

    def sync(*values):
        return packets((*values, 0), "")[:4]

    assert sample("empty") == ((3, 0, 0, 1), [(BUTTONS[2], 121)], 0)
    assert (
        sample(
            "local guest",
            {"GameStateInfo": {"game_state": "Setup"}},
            {"NewConnection": {"connection_id": 90}},
            {"PlayerInfo": {"player_id": 94, "connection_id": 89}},
            {"PlayerInfo": {"player_id": 91, "connection_id": 90}},
        )[2]
        == 0
    )
    ui.press(ORDER)
    assert sample("guest sync", *sync(2, 1, 1, 2)) == (
        (2, 1, 1, 2),
        list(zip(BUTTONS[:4], (103, 112, 122, 133))),
        0,
    )
    assert sample("guest reset", *sync(3, 0, 0, 1))[0] == (3, 0, 0, 1)
    assert sample("local leader", {"EntityRemoved": {"entity_id": 94}})[2] == 1
    ui.press(ORDER)
    for label, events in steps:
        before = ui.cache()
        current, writes, leader = sample(label, *events)
        assert leader == 1
        if label in ("guest", "empty", "cycle", "hello", "started"):
            assert current == before and not writes
        if label == "burst":
            assert [button for button, _ in writes] == [BUTTONS[0], BUTTONS[3]]
        if label == "leader":
            assert [button for button, _ in writes] == list(BUTTONS[:4])
    ui.press(ORDER * 2)
    before = ui.cache()
    a, b = sync(2, 0, 0, 3), sync(1, 1, 1, 2)
    assert sample("hidden", *a, visible=False) == (before, [], 1)
    assert sample("visible")[0] == (2, 0, 0, 3)
    assert sample("same frame", *b, *a) == ((2, 0, 0, 3), [], 1)
    assert sample("split 1", *b)[0] == (1, 1, 1, 2)
    assert sample("split 2", *a)[0] == (2, 0, 0, 3)
    return observations


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument(
        "--player", type=Path, required=True, help="unstripped Linux x86-64 player ELF"
    )
    cli.add_argument(
        "--trace", action="store_true", help="show each decision and client refresh"
    )
    args = cli.parse_args()
    if not __debug__:
        cli.error("run without -O to retain oracle assertions")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256, emu.SO
    print("Linux original", SHA256)
    for seed in (78901, 45678):
        steps = server(args.player, seed, args.trace)
        original = client(None, steps, args.trace)
        actual = client(args.player, steps, False)
        for lhs, rhs in zip(original, actual, strict=True):
            assert lhs == rhs, (seed, lhs, rhs)
        print("PASS", (4, seed), "client samples", len(original))


if __name__ == "__main__":
    main()
