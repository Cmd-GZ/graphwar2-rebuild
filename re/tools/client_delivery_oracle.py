#!/usr/bin/env python3
"""Execute client requests in the supplied Linux server, before its queue pump.

Start with the earlier dispatcher corpus. Retain its isolated module guard
experiments, then run the 25 explicit arms with the real registry, managers,
codec and Tick reply stream. The OS endpoints are in memory. No live sockets.
"""
import gc
import json
import struct

from unicorn.x86_const import UC_X86_REG_RCX as CX

from server_connection_oracle import Server, LINUX, SP, SI, DX, HIGH, V4, V6, words
from client_remote_dispatch_oracle import (
    ClientRemoteDispatchOracle as Raw, EXPLICIT_CLIENT_TAGS, HANDLER, IS_LEADER,
    X86_WK, OUT as INPUT,
)
from linux_oracle import ROOT, fixture_mode, jsonl
from remote_output_oracle import Output

OUT = ROOT / 'fixtures/client_delivery_truth.jsonl'
FD = 5454
# Explicit calls only. Exclude the internals of the managers, including
# callbacks that may re-enter methods of the same type.
CALLS = {
    **X86_WK,
    IS_LEADER: "RemoteEventHandler::is_leader",
    0x3d89e0: "StreamBuffer::write_event",
    0x44e820: "BanList::is_connection_banned",
    0x455090: "RankManager::set_rank",
    0x455660: "SoldierManager::get_soldiers_from_owner",
    0x468a50: "GraphicsManager::set_hat_graphics",
    0x468b60: "GraphicsManager::set_face_graphics",
    0x468c70: "GraphicsManager::set_skin_graphics",
    0x472470: "GameStateManager::execute_results",
    0x4739c0: "GameStateManager::request_new_player",
    0x473e50: "GameStateManager::request_change_team",
    0x474490: "GameStateManager::setup_and_start_game",
    0x474a10: "GameStateManager::add_soldier_to_player",
    0x4754c0: "GameStateManager::request_fire_function",
    0x475590: "GameStateManager::request_remove_player",
    0x475f50: "GameStateManager::request_update_function",
    0x4764b0: "GameStateManager::request_axis_mode_change",
    0x4765f0: "GameStateManager::request_time_mode_change",
    0x476730: "GameStateManager::request_turn_mode_change",
    0x476830: "GameStateManager::remove_soldier_from_player",
    0x477410: "GameStateManager::request_function_mode_change",
    0x477fa0: "GameStateManager::set_lock",
    0x478010: "GameStateManager::set_name",
    0x519350: "NameManager::set_name",
}
WITH_ID = {
    IS_LEADER, 0x44e820, 0x455090, 0x455660, 0x468a50, 0x468b60, 0x468c70,
    0x4739c0, 0x473e50, 0x474a10, 0x4754c0, 0x475590, 0x475f50, 0x476830, 0x519350,
}


class GuardMatrix(Raw):
    """Withhold or borrow one direct dependency in the original dispatcher's harness."""

    def trial(self, row, name, held):
        self._reset_case(row["setup"])
        event = self._build_event_bytes(row["tag"], row["payload"])
        pc, = (k for k, v in X86_WK.items() if v == name)
        original = self.hook_funcs[pc]
        counter = self.mgr_rc[name] + 16
        if held is None:
            self.hook(pc, lambda _: 0)
        else:
            self.wq(counter, held & ((1 << 64) - 1))
        try:
            self._call_raw(HANDLER, [row["connection_id"], event, self.stream_ptr,
                                    self.eq_slot_ptr, self.wk_ptr])
            assert held is not None and self.rq(counter) == held & ((1 << 64) - 1)
            return "ok"
        except RuntimeError as error:
            outcomes = {"unexpected Option::unwrap panic": "missing",
                        "unexpected RefCell borrow panic": "read",
                        "unexpected RefCell borrow_mut panic": "write"}
            if str(error) not in outcomes:
                raise
            return outcomes[str(error)]
        finally:
            self.hook(pc, original)

    def probe(self, row):
        return {name: [self.trial(row, name, held) for held in (None, 1, -1)]
                for name in dict.fromkeys(row["modules_queried"])}


class Room(Server):
    def __init__(self):
        super().__init__()
        self.visits = []
        self.logs = 0
        self.stream = self.alloc(256)
        self.wr(self.stream, words(FD) + bytes(252))
        clock, = [k for k, name in self.imports.items() if name == "clock_gettime"]
        del self.imports[clock]
        self.hook(clock, Output.clock.__get__(self))
        self.hook(0x906630, self.logged)

    def logged(self, _):
        self.logs += 1

    def visit(self, uc, pc):
        caller = self.rq(uc.reg_read(SP))
        if not (HANDLER <= caller < HANDLER + 0x3a24 or
                IS_LEADER <= caller < IS_LEADER + 0x168):
            return
        holds = []
        for slot, ptr in enumerate(self.managers[1:], 1):
            n = self.rq(ptr - 8)
            if n:
                assert n in (1, 2**64 - 1), (slot, n)
                holds.append(slot if n == 1 else -slot)
        args = []
        if pc in WITH_ID:
            args.append(uc.reg_read(DX if pc == 0x455660 else SI) & 0xffffffff)
        if pc == 0x475f50:
            # &str passed by the upstream caller, even on the wrong-state path.
            args.append(self.rd(uc.reg_read(DX), uc.reg_read(CX)).decode())
        self.visits.append([CALLS[pc], holds, *args])

    def queued(self):
        cap, data, head, n, capacity, staged, count = struct.unpack("<7Q", self.rd(self.queue + 24, 56))
        assert n <= cap and count <= capacity
        return ([self.wire(self.rd(data + 72 * ((head + i) % cap), 72)) for i in range(n)],
                [self.wire(self.rd(staged + 72 * i, 72)) for i in range(count)])

    def event(self, name, fields):
        data = json.dumps({name: fields}, separators=(",", ":"), ensure_ascii=False).encode()
        p = self.alloc(len(data))
        self.wr(p, data)
        raw = self.alloc(72)
        self.invoke(0x5041b0, raw, p, len(data))
        assert self.rq(raw) < HIGH + 74 and self.wire(self.rd(raw, 72)) == {name: fields}
        return raw

    def set_ids(self, offset, ids):
        assert self.rq(self.gsm + offset + 16) == 0
        if ids:
            ptr = self.alloc(len(ids) * 4)
            self.wr(ptr, words(*ids))
            self.wr(self.gsm + offset, struct.pack("<3Q", len(ids), ptr, len(ids)))

    def ids(self, offset):
        ptr, n = self.rq(self.gsm + offset + 8), self.rq(self.gsm + offset + 16)
        assert n < 100
        return [self.u32(ptr + 4 * i) for i in range(n)]

    def prepare(self, row):
        setup = row["setup"]
        if setup.get("is_banned"):
            assert row["connection_id"] == 42
            self.wr(LINUX, words(41))
            self.step(1, accept=[(11, V4), (12, V6)])
            bans = self.step(local={"BanConnectionRequest": {
                "player_connection_id": 42, "leader_connection_id": 41}})
            assert bans["bans"] == [V6]

        def seed(name, **fields):
            self.invoke(0x3e2830, self.event(name, fields), self.gsm + 216, self.gsm + 224)

        players = setup.get("players", []).copy()
        if "new_player_id" in setup and setup["new_player_id"] is None:
            # Real refusal by capacity, not a hardcoded return from the manager.
            while len(players) < 10:
                players.append([700 + len(players), 500])
        for player, conn in players:
            seed("PlayerInfo", player_id=player, connection_id=conn)
        for soldier in setup.get("owned_soldiers", []):
            seed("SoldierInfo", soldier_id=soldier, player_id=row["payload"]["entity_id"])
        for player, sid in setup.get("turn", []):
            seed("SoldierInfo", soldier_id=sid, player_id=player)
            self.invoke(0x4638f0, self.managers[13], player, sid)
        self.process_events()
        assert self.queued() == ([], [])
        self.wr(LINUX, words(setup.get("new_player_id") or 89))
        self.wr(self.gsm + 288, bytes([setup.get("game_state", 1)]))
        self.wr(self.tick + 64, words(setup.get("current_tick", 100)))
        self.set_ids(72, setup.get("pending_fire", []))
        self.set_ids(96, setup.get("sync_waiting", []))
        self.wr(self.queue + 80, bytes([setup.get("queue_buffering", 0)]))
        if setup.get("stream_write_err"):
            self.fail.add(FD)

    def guard(self, row, name, held):
        self.prepare(row)
        # Apply the held reference to the *real* server object. The player
        # table may also be borrowed inside the state manager after is_leader.
        at, = (pc for pc, kind in X86_WK.items() if kind == name)
        slot, = (n for n, (_, add, _, _) in enumerate(self.registry, 1)
                 if self.types[add][0] == name)
        counter = self.managers[slot] - 8
        assert self.rq(counter) == 0
        if held is None:
            assert at not in self.hook_funcs
            self.hook(at, lambda _: 0)
        else:
            self.wq(counter, held & (2**64 - 1))

        def fail(reason):
            raise RuntimeError(reason)

        for pc, reason in ((0x925410, "missing"), (0x925320, "read"), (0x9252f0, "write")):
            self.hook(pc, lambda _, key=reason: fail(key))
        try:
            raw = self.event(row["event"], row["payload"])
            self.invoke(HANDLER, row["connection_id"], raw, self.stream,
                        self.gsm + 216, self.gsm + 224, max_steps=10_000_000)
            assert held is not None and self.rq(counter) == held & (2**64 - 1)
            return "ok"
        except RuntimeError as error:
            if str(error) not in ("missing", "read", "write"):
                raise
            return str(error)

    def dispatch(self, row):
        self.prepare(row)
        order = []
        if row["setup"].get("owned_soldiers"):
            vec = self.alloc(24)
            self.invoke(0x455660, vec, self.managers[5], row["payload"]["entity_id"])
            ptr, n = self.rq(vec + 8), self.rq(vec + 16)
            assert n == len(row["setup"]["owned_soldiers"])
            order = [self.u32(ptr + 4 * i) for i in range(n)]
        for pc in CALLS:
            self.trace(pc, self.visit)
        self.draws.clear()
        self.attempts.clear()
        self.writes.clear()
        self.logs = 0
        raw = self.event(row["event"], row["payload"])
        self.invoke(HANDLER, row["connection_id"], raw, self.stream,
                    self.gsm + 216, self.gsm + 224, max_steps=10_000_000)
        assert not self.writes.keys() - {FD} and all(fd == FD for fd, _ in self.attempts)
        assert all(not self.rq(p - 8) for p in self.managers[1:])
        ready, staged = self.queued()
        return dict(visits=self.visits.copy(), order=order, logs=self.logs, draws=self.draws.copy(),
                    cursor=self.u32(LINUX), state=self.rd(self.gsm + 288, 1)[0],
                    pending=self.ids(72), sync=self.ids(96), ready=ready, staged=staged,
                    replies=[self.wire(e) for _, e in self.attempts],
                    sent=self.writes.get(FD, b"").hex())


def cases():
    guards = GuardMatrix()
    rows = list(map(json.loads, INPUT.read_text().splitlines()))
    requests = [r for r in rows if r.get("tag") in EXPLICIT_CLIENT_TAGS]
    assert len(requests) == 109
    assert sorted({r["tag"] for r in requests}) == EXPLICIT_CLIENT_TAGS
    for row in requests:
        gc.collect()
        result = Room().dispatch(row)
        lookups = [name for name, *_ in result["visits"] if name in X86_WK.values()]
        assert lookups == row["modules_queried"], row["label"]
        assert result["logs"] == len(row["logs"]), row["label"]
        isolated = guards.probe(row)
        actual = {}
        for name in isolated:
            actual[name] = []
            for held in (None, 1, -1):
                gc.collect()
                actual[name].append(Room().guard(row, name, held))
        delta = {k: v for k, v in isolated.items() if actual[k] != v}
        if delta:
            result["isolated"] = delta
        yield dict(label=row["label"], guards=actual, **result)

    # Valid turn inputs for the update and partial fire branches. Keep a
    # different sender as a negative control on the same board.
    setup = dict(players=[[101, 10], [102, 20]], turn=[[101, 301], [102, 302]],
                 game_state=2, pending_fire=[301, 302])
    for kind, tag, payload in (("update", 34, dict(player_id=102, function="x+2")),
                               ("fire", 32, dict(player_id=102))):
        for conn in (10, 20):
            row = dict(tag=tag, connection_id=conn, setup=setup, payload=payload,
                       event="Function" + kind.title() + "Request")
            gc.collect()
            yield dict(label=f"active_{kind}_{conn}", input=row, guards={}, **Room().dispatch(row))


if __name__ == "__main__":
    write = fixture_mode(__doc__)
    jsonl(OUT, list(cases()), write)
