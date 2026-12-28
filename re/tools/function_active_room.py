#!/usr/bin/env python3
"""Continue the §617 spectator prefix through the next turn on Linux 2.0.60.

The shipped server runs each pair of original or rebuilt clients on synthetic
clock samples and memory streams. Only the menu and input actions are scripted.
No writes to the guest tick, game state, function table or game result.
"""

import argparse
import gc
from copy import deepcopy
import json
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from typing import NamedTuple

from unicorn import UC_HOOK_CODE

import function_fire_batches as f
from client_connection_oracle import DI, SI, DX, assigned_id
from function_manager_oracle import Oracle as Functions
from level_generator_oracle import Oracle as Terrain
from result_authority import grid
from result_authority_player import unified
from server_loop_oracle import Thread, SP, START, T

H, V = f.HOST, f.VISITOR
END = 264


def record_stores(vm, player=None):
    paths = {}

    def store(u, pc):
        owner = u.reg_read(SI) & 0xFFFFFFFF
        assert owner not in paths and vm.u32(vm.tick + 64) == 10
        cap, ptr, n = unpack("<3Q", vm.rd(u.reg_read(DX), 24))
        assert 0 < n <= cap < 20000
        paths[owner] = vm.rd(ptr, n * 16)

    if player:
        pc = vm.pick("::GraphwarFunctionManager>::set_function_points")
        vm.uc.hook_add(UC_HOOK_CODE, lambda u, pc, *_: store(u, pc), begin=pc, end=pc)
    else:
        vm.trace(0x456810, store)
    return paths


class Tick(NamedTuple):
    server_tick: int
    client_tick: int
    downstream: bytes
    automatic_requests: bytes
    incoming: list[bytes]
    local: list[bytes]
    state: tuple[int, list[int]]
    active: list[list[int]]
    recorded: int | None


class Peer:
    def __init__(self, fd, observe, player=None):
        self.fd = fd
        self.player = player
        self.steps = []
        m = self.m = f.PlayerVisitor(player) if player else f.OriginalVisitor()
        assert m.writes == {f.FD: f.HELLO}
        self.paths = record_stores(m, player)
        self.ticks = 2
        self.craters = []
        dig = 0x3F1B30
        self.watchers = (0x456F80, 0x456DF0)
        if player:
            dig = m.pick("::GraphwarObstacleManager>::destroy_obstacle")
            self.tick_entry = m.pick("::GraphwarObstacleManager>::handle_tick_event")
            self.tick_end = min(a for a, _ in m.symbols if a > self.tick_entry)
            self.watchers = tuple(
                m.pick(
                    "::GraphwarFunctionManager>::get_active_functions_on_tick" + suffix
                )
                for suffix in ("_no_fade", "")
            )
            m.uc.hook_add(
                UC_HOOK_CODE,
                f.before_event,
                user_data=m,
                begin=m.remote_pc,
                end=m.remote_pc,
            )
        m.uc.hook_add(
            UC_HOOK_CODE,
            lambda u, *_: self.craters.append(
                (m.u32(m.tick + 64), m.rq(u.reg_read(SP)))
            ),
            begin=dig,
            end=dig,
        )
        m.uc.ctl_flush_tb()
        self.out = m.alloc(24)
        self.fm = m.managers[8] if player else m.registry[7][3] + 24
        if fd == V:
            self.rec, _, _ = f.install(m, player)
            if observe:
                observe(m, self.rec)

    def encode(self, row):
        # Keep the actual event serializer's bytes for both builds. Each guest
        # heap is monotonic, so consumed event data is still readable here.
        m = self.m
        if self.player:
            return m.serialize(row)
        data, out = m.alloc(72), m.alloc(24)
        m.wr(data, row)
        m.invoke(0x504500, out, data)
        cap, ptr, n = unpack("<3Q", m.rd(out, 24))
        assert 0 < n <= cap < 65536
        return m.rd(ptr, n)

    def advance(self, now, packet):
        m = self.m
        self.ticks += 1
        assert not m.bufs[f.FD]
        m.bufs[f.FD] = packet
        m.writes.clear()
        m.delivered.clear()
        m.seen = []
        incoming = m.incoming if self.player else m.remote
        incoming.clear()
        m.timer = START + self.ticks * T + 10_000
        m.invoke(m.pc, *m.args)
        assert m.rq(m.queue + 48) == m.rq(m.queue + 72) == m.u32(m.stream + 16) == 0
        assert not m.bufs[f.FD]
        assert m.rq(m.tick + 16) * 10**9 + m.u32(m.tick + 24) == self.ticks * T
        tick = m.u32(m.tick + 64)
        assert assigned_id(m) == (1, 89 if self.fd == H else 96)
        events = [self.encode(e) for e in incoming]
        assert [next(iter(json.loads(e))) for e in events] == f.tags(packet)
        local = [self.encode(e) for e in m.delivered]
        out = m.writes.get(f.FD, b"")
        if now == 10:
            self.inputs = {
                unpack("<I", p[32:36])[0]: p[8:32]
                for p in incoming
                if unpack("<Q", p[:8])[0] == f.HIGH + 37
            }
        if now >= 7:
            assert tick == now
            expected = (
                f.ACK if now == 10 else f.frame("TickRequest") if now % 60 == 0 else b""
            )
            assert out == expected
        active = []
        if now >= 10:
            phase = (4, []) if now == 10 else (5, []) if now < 263 else (2, [91, 95])
            assert f.state(m) == phase
            # Query at the actual client tick only. Include the end of the last fade.
            for pc, extra in zip(self.watchers, (0, 60), strict=True):
                m.invoke(pc, self.out, self.fm, tick)
                ids = [i for (i,) in Functions.vector(m, self.out, "<I")]
                active.append(ids)
                assert sorted(ids) == [
                    k for k, last in [(92, 203), (94, 88)] if 71 < tick <= last + extra
                ], (pc, tick, ids)
        n = None
        if self.fd == V:
            n = m.rq(self.rec + 16)
            if now >= 10:
                assert n == (
                    105 if now == 10 else 110 if now < 88 else 111 if now < 263 else 116
                ), (now, n)
        self.steps.append(
            Tick(now, tick, packet, out, events, local, f.state(m), active, n)
        )
        return out

    def records(self):
        m = self.m
        ptr, n = unpack("<QQ", m.rd(self.rec + 8, 16))
        raw = [m.rd(ptr + 80 * i, 80) for i in range(n)]
        self.encoded_records = [
            (m.u32(ptr + 80 * i + 72), self.encode(blob[:72]))
            for i, blob in enumerate(raw)
        ]
        values = [(t, json.loads(body)) for t, body in self.encoded_records]
        return values, raw


class Match(Thread):
    def __init__(self, observe=None, *, player=None):
        self.peers = {fd: Peer(fd, observe, player) for fd in (H, V)}
        self.pending = {}
        self.confirm = []
        self.packets = {}
        self.masks = {}
        # Give the stop command a sub-tick sample only after the full last tick.
        samples = [(i * T + 10_000, [], None) for i in range(1, END + 1)]
        samples.append((END * T + 10_001, ["stop"], END * T + 10_002))
        super().__init__(samples, 0)

    def start_thread(self):
        unified(self, 78901, first=4)
        self.bind_function_math()
        site = self.rq(0x9BBED0)
        assert self.imports.pop(site).split("@")[0] == "sincos"
        self.hook(site, Terrain.sincos.__get__(self))
        self.paths = record_stores(self)
        self.trace(0x3DEE00, self.confirmation)
        self.trace(0x472470, self.confirmation)
        self.trace(0x3E16DA, self.confirmation)
        super().start_thread()

    def at_port(self, u, pc):
        # The generic loop fixture can seed its tick counter. Leave it untouched here.
        self.server = u.reg_read(SP) + 0x138
        self.handler = self.server + 32
        self.queue = self.rq(self.handler)
        self.modules = self.rq(self.server + 88)
        self.check_server()
        assert self.u32(self.tick + 64) == 0

    def confirmation(self, u, pc):
        if self.u32(self.tick + 64) != 11:
            return
        if pc == 0x3DEE00:
            assert self.rq(u.reg_read(SI)) == f.HIGH + 38
            self.caller = u.reg_read(DI)
        ptr, n = unpack("<QQ", self.rd(self.gsm + 104, 16))
        assert n <= 2
        self.confirm.append(
            (
                self.caller,
                pc,
                sorted(self.u32(ptr + i * 4) for i in range(n)),
                f.state(self)[0],
            )
        )

    def begin(self, u, pc):
        # Keep the server update flag untouched too.
        index = len(self.steps)
        if index:
            self.snapshot()
        first, batch, second = self.samples[index]
        self.timer = START + first
        self.commands.extend(batch)
        self.steps.append(
            dict(
                first=first,
                send=batch,
                second=second,
                tick=False,
                read=[],
                sleep=None,
                periodic=0,
                stream_at=len(self.delivered),
            )
        )
        n = index + 1
        if n > END:
            return
        if n == 1:
            self.accepted.append((H, f.V4))
            self.bufs[H] = self.peers[H].m.writes[f.FD]
        if n == 5:
            self.accepted.append((V, f.V6))
            self.bufs[V] = self.peers[V].m.writes[f.FD]
        # Both peers provide their own automatic new-player requests, timing and ACKs.
        for fd in list(self.pending):
            if n == 6 and fd == V:
                continue  # Preserve the spectator join request at server tick 7.
            self.bufs[fd] = self.pending.pop(fd)
        if n in (3, 4, 6, 8, 9, 10):
            assert not self.bufs.get(H)
        if n == 3:
            self.bufs[H] = f.frame("NewPlayerRequest", connection_id=89)
        if n == 4:
            self.bufs[H] = f.frame("TurnModeChangeRequest")
        if n == 6:
            self.bufs[H] = f.START_GAME
        if n in (8, 9, 10):
            pid = 93 if n == 10 else 90
            self.bufs[H] = f.frame(
                "FunctionUpdateRequest", player_id=pid, function="0"
            ) + f.frame("FunctionFireRequest", player_id=pid)

    def snapshot(self):
        if not self.steps[-1]["tick"]:
            return
        now = len(self.steps)
        assert self.u32(self.tick + 64) == now
        assert not self.accepted and not any(self.bufs.values())
        assert not self.closed and not self.shutdowns
        if now == 11:
            assert self.calls == [[89, 38], [96, 38]]
        if now >= 10:
            assert self.writes.get(V, b"") == self.writes.get(H, b"")
        if V in self.writes:
            self.packets[now] = self.writes[V]
        for fd, peer in self.peers.items():
            if fd == V and now < 5:
                continue
            out = peer.advance(now, self.writes.get(fd, b""))
            if out:
                assert fd not in self.pending
                self.pending[fd] = out
        if now in (87, 88, 89):
            self.masks[now] = [
                grid(self),
                *(p.m.mask() if p.player else grid(p.m) for p in self.peers.values()),
            ]
        self.writes.clear()
        self.calls.clear()


def capture(observe=None, *, player=None):
    assert sha256(Path(f.emu.SO).read_bytes()).hexdigest() == f.SHA256
    game = Match(observe, player=player)
    assert len(game.steps) == END + 1 and len(game.pumps) == END + 1
    assert game.confirm == [
        (89, 0x3DEE00, [89, 96], 4),
        (89, 0x3E16DA, [96], 4),
        (96, 0x3DEE00, [96], 4),
        (96, 0x472470, [], 4),
        (96, 0x3E16DA, [], 5),
    ], game.confirm
    packets = game.packets
    # Pinned independently to function_fire_batches.server(). Keep this thread
    # entirely driven by its own due check and tick handler.
    prefix = [packets[i] for i in range(5, 11)]
    assert list(map(len, prefix)) == [1301, 4965, 34, 111, 75, 631]
    assert (
        sha256(b"".join(prefix)).hexdigest()
        == "253dec51a2b8db6825a466512a11f14e3cd1a0640e22c229ffb677a3abc678da"
    )
    print(
        "spectator prefix", list(map(len, prefix)), sha256(b"".join(prefix)).hexdigest()
    )
    assert [i for i in packets if i > 10] == [11, 61, 88, 121, 181, 241, 263]
    for t in (61, 121, 181, 241):
        assert packets[t] == f.frame("TickReply", current_tick=t)
    expected = {
        11: (500, "a6b5ec1c29186632a8e4b52befbcea228e0713d88b0a6e17a9fbeb8e3de41d7d"),
        88: (79, "0f1845db56758f8539f9876b3a405c37f0be4ac27af95329abe4807a1ed0797a"),
        263: (253, "cdc7c8259368b4052d956034988f6fbccecc668eece8f69b3df35043f643fc6a"),
    }
    for t, (size, digest) in expected.items():
        assert (len(packets[t]), sha256(packets[t]).hexdigest()) == (size, digest)
    for t in (11, 88, 263):
        print(
            "wire",
            t,
            len(packets[t]),
            sha256(packets[t]).hexdigest(),
            f.frames(packets[t]),
        )
    assert {k: len(v) // 16 for k, v in game.paths.items()} == {94: 536, 92: 3983}
    assert game.paths[94][-16:-8] == pack("<Q", 0xBFEE818ABB3849E6)
    assert game.paths[92][:8] == pack("<Q", 0xC028AD9A65D35C38)
    for k, p in game.paths.items():
        print("server", k, len(p) // 16, unpack("<dd", p[-16:]), sha256(p).hexdigest())
    for fd, peer in game.peers.items():
        if player:
            [(tick, ret)] = peer.craters
            assert tick == 88 and peer.tick_entry < ret < peer.tick_end, (
                tick,
                hex(ret),
            )
        else:
            assert peer.craters == [(88, 0x3F1DD5)]
        assert peer.inputs[94] == game.paths[94][:16] + pack("<Q", 0xBFEE818ABB3849E5)
        x92 = pack("<Q", 0xC028AD9A65D35C39)
        assert peer.inputs[92] == x92 + game.paths[92][8:16] + game.paths[92][-16:-8]
        assert peer.paths[94] == game.paths[94][:-16]
        assert peer.paths[94][-16:-8] == pack("<Q", 0xBFEE34BDEE6B7D19)
        assert peer.paths[92] == x92 + game.paths[92][8:]
        print("dig", fd, peer.craters)
        for k, p in peer.paths.items():
            print(
                "client",
                fd,
                k,
                len(p) // 16,
                unpack("<dd", p[-16:]),
                sha256(p).hexdigest(),
            )
    before, after, late = (game.masks[t] for t in (87, 88, 89))
    assert all(a == b == c for a, b, c in (before, after, late))
    assert (
        after == late
        and sum(a != b for a, b in zip(before[0], after[0], strict=True)) == 165
    )
    print("changed mask bytes 165, same across room and both clients")
    print(
        "ticks 10-264, both clients: revealing 94=72..88 92=72..203, visible 94=72..148 92=72..263"
    )
    values, raw = game.peers[V].records()
    assert len(values) == len(raw) == 116
    assert [t for t, e in values] == [3] * 24 + [4] * 70 + [8, 8, 9] + [10] * 8 + [
        11
    ] * 5 + [88] + [263] * 5
    keys = [next(iter(e)) for _, e in values]
    assert keys[105:] == f.tags(packets[11])[1:] + f.tags(packets[88]) + f.tags(
        packets[263]
    )
    assert "QueueDestroyObstacle" not in keys and keys.count("DestroyObstacle") == 1
    assert raw[102][24:32] == game.peers[V].paths[94][-16:-8]
    assert raw[103][8:16] == game.peers[V].paths[92][:8]
    assert values[105][1] == {"FunctionActive": {"owner_id": 94, "active_tick": 71}}
    assert values[107][1] == {"FunctionActive": {"owner_id": 92, "active_tick": 71}}
    assert values[106][1]["EffectInfo"]["start_tick"] == 88
    assert values[108][1]["EffectInfo"]["start_tick"] == 203
    assert (
        values[106][1]["EffectInfo"]["pos_x"]
        == values[110][1]["DestroyObstacle"]["pos_x"]
        == unpack("<d", game.peers[V].inputs[94][-8:])[0]
    )
    print("recorder state", game.peers[V].m.rd(game.peers[V].rec + 48, 1).hex())
    print("recorded", len(raw), "suffix", values[102:])
    return game, values, raw


def run(path=None):
    print("guest", "reference" if not path else sha256(path.read_bytes()).hexdigest())
    game, _, _ = capture(player=path)
    visitor = game.peers[V]
    result = dict(
        waiting=game.confirm,
        mask=game.masks,
        server=game.paths,
        recording=visitor.encoded_records,
        state=visitor.m.rd(visitor.rec + 48, 1),
    )
    for fd, p in game.peers.items():
        result[fd] = p.inputs, p.paths, p.steps
        totals = tuple(
            sum(len(getattr(row, key)) for row in p.steps)
            for key in ("downstream", "automatic_requests", "incoming", "local")
        )
        assert len(p.steps) == (264 if fd == H else 260)
        assert totals == ((9403, 171, 148, 414) if fd == H else (8092, 171, 123, 385))
        print("peer", fd, "steps", len(p.steps), "after handshake", totals)
        # Preserve the guest iteration order for comparison across images.
        orders = sorted({tuple(ids) for row in p.steps for ids in row.active})
        assert orders == [(), (92,), (94, 92)], orders
    print(
        "recorder digest",
        sha256(b"".join(pack("<I", t) + b for t, b in result["recording"])).hexdigest(),
    )
    return result


def compare(actual, expected):
    assert actual.keys() == expected.keys()
    for key in expected:
        if key not in (H, V):
            assert actual[key] == expected[key], key
            continue
        source, paths, steps = actual[key]
        inputs, stored, timeline = expected[key]
        assert source == inputs and paths == stored, (key, "trajectory")
        for step, row in zip(steps, timeline, strict=True):
            if step != row:
                raise AssertionError(
                    (
                        key,
                        row.server_tick,
                        [
                            k
                            for k in Tick._fields
                            if getattr(row, k) != getattr(step, k)
                        ],
                    )
                )


def negative(base):
    """Exercise comparison failures in both directions without changing guest state."""
    cases = 0

    def mutate(label, op):
        nonlocal cases
        other = deepcopy(base)
        op(other)
        for a, b in [(base, other), (other, base)]:
            try:
                compare(a, b)
            except (AssertionError, ValueError):
                cases += 1
            else:
                raise AssertionError(label)
        print("negative", label)

    for key in ("waiting", "mask", "server", "recording", "state"):
        mutate(key, lambda obj: obj.__setitem__(key, None))
    for fd in H, V:
        for i in range(2):
            mutate((fd, "points", i), lambda obj: obj[fd][i].pop(94))
        for field in Tick._fields:

            def change(obj):
                steps = obj[fd][2]
                ix = next(i for i, v in enumerate(steps) if v.server_tick == 10)
                val = steps[ix]
                steps[ix] = val._replace(
                    **{field: None if getattr(val, field) is not None else b"x"}
                )

            mutate((fd, field), change)

        def active(obj):
            steps = obj[fd][2]
            tick = next(t for t in steps if t.server_tick == 72)
            assert tick.active[0] == [94, 92]
            tick.active[0].reverse()

        mutate((fd, "raw order"), active)
        mutate((fd, "last"), lambda obj: obj[fd][2].pop())
    assert cases == 62
    print("rejected", cases, "comparisons")


def main():
    a = argparse.ArgumentParser(allow_abbrev=False)
    a.add_argument("--check", required=True, action="store_true")
    a.add_argument("--player", type=Path, action="append", default=[])
    a.add_argument(
        "--negative",
        action="store_true",
        help="reject changes to the recorded comparison",
    )
    args = a.parse_args()
    if not __debug__:
        a.error("run without -O")
    f.emu.SO = str(f.REF_DIR / "game/libgraphwarrust.so")
    if args.player and set(f.player_elf_machines(args.player).values()) != {62}:
        a.error("supply Linux x86-64 player libraries")
    base = run()
    if args.negative:
        negative(base)
    if not args.player:
        print("reference only; skipped rebuilt clients")
    for path in args.player:
        gc.collect()
        compare(run(path), base)
        print("matched both clients through tick", END, path.parent.name)


if __name__ == "__main__":
    main()
