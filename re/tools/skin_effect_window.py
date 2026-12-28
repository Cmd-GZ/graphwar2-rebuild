#!/usr/bin/env python3
"""When does a late owner skin change affect an already-computed hit?

Run a real 20-manager server in each Linux library. Freeze clock, entropy and
transport. One artificial connection owns two players. Only the boundary at
which the socket makes complete frames readable varies in each same/split pair.
No online game, packet capture, or rendering is involved.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RAX as AX, UC_X86_REG_R15 as R15

from linux_oracle import REF_DIR, SHA256, LinuxOracle, emu
from player_machine import SI, DI, DX, player_elf_machines
from legacy_room import RequestRoom
from ring_join_timing import (
    OriginalRoom,
    subscriber_maps,
    HELLO,
    START_GAME,
    HOST,
    V4,
    HIGH,
    frame,
    frames,
    state,
)

ACK = frame("FunctionsCalculated")
BASE = {91: 1, 92: 1, 94: 1, 95: 1}
CHANGED = {**BASE, 94: 3, 95: 3}
KINDS = {1: "DeathEffect", 3: "AshEffect"}


def skin(text):
    return frame("SkinGraphicsRequest", entity_id=93, graphics_str=text)


def shoot(pid, expression):
    return frame("FunctionUpdateRequest", player_id=pid, function=expression) + frame(
        "FunctionFireRequest", player_id=pid
    )


def registrations(machine, mgr):
    assert machine.rq(mgr + 48) == 4
    return {
        machine.u32(p): machine.rd(p + 4, 1)[0] for p in LinuxOracle.buckets(machine, mgr + 24, 8)
    }


class Server(RequestRoom):
    """No connection shutdown is expected in these samples."""

    def host(self, u, name):
        if name in ("shutdown", "close"):
            raise AssertionError((name, u.reg_read(DI)))
        return super().host(u, name)

    def execute_entry(self):
        if self._legacy:
            return self.one(
                "gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager::execute_results"
            )
        return self.pick("::GraphwarGameStateManager>::execute_results")


class Link:
    def __init__(self, seed, player):
        self.a = a = OriginalRoom(78901, first=seed)
        self.b = b = Server(player, 78901, first=seed)
        assert subscriber_maps(a) == subscriber_maps(b)
        assert a.types[a.registry[16][1]][0] == "GraphwarEntityEffectManager"
        self.ma, self.mb = a.managers[17], b.manager("entity_effect_manager")
        self.now = 0
        self.wire = []
        self.reads = []
        self.journal = []
        add = frame("NewPlayerRequest", connection_id=89)
        for data in [HELLO, add, add, frame("TurnModeChangeRequest"), START_GAME]:
            self.opening = self.step(data)
        assert self.table() == BASE
        assert {
            z["entity_id"]: z["effect_type"]
            for event in self.opening
            if (z := event.get("EntityEffectInfo"))
        } == {k: KINDS[v] for k, v in BASE.items()}
        for pc in (0x472D7B, 0x472E4D, 0x474328):
            a.uc.hook_add(UC_HOOK_CODE, self.observe, begin=pc, end=pc)
        a.uc.ctl_flush_tb()
        self.execute = []
        for m, pc in [(a, 0x472470), (b, b.execute_entry())]:
            m.uc.hook_add(UC_HOOK_CODE, self.entry, m, begin=pc, end=pc)
            m.uc.ctl_flush_tb()

    def table(self):
        a, b = registrations(self.a, self.ma), registrations(self.b, self.mb)
        assert a == b
        return a

    def entry(self, uc, pc, width, m):
        assert uc.reg_read(DI) == m.gsm
        self.execute.append((self.now, registrations(m, self.ma if m is self.a else self.mb)))

    def observe(self, uc, pc, width, _):
        m = self.a
        if pc == 0x472D7B:
            # The entity-specific one-byte load at 0x472d75 has just returned.
            target = uc.reg_read(R15) & 0xFFFFFFFF
            kind = uc.reg_read(AX) & 255
            assert kind == registrations(m, self.ma)[target]
            self.journal.append((self.now, "lookup", target, kind))
        elif pc == 0x472E4D:
            ptr = uc.reg_read(SI)
            assert m.rq(ptr) == HIGH + 44
            self.journal.append((self.now, "publish", m.u32(ptr + 24), m.rd(ptr + 32, 1)[0]))
        else:
            assert uc.reg_read(DI) == self.ma + 24
            self.journal.append(
                (
                    self.now,
                    "register",
                    uc.reg_read(SI) & 0xFFFFFFFF,
                    uc.reg_read(DX) & 255,
                )
            )

    def step(self, data=b""):
        self.now += 1
        accept = [(HOST, V4)] if self.now == 1 else []
        up = {HOST: data} if data else {}
        r = self.a.step(self.now, accept=accept, receive=list(up.items()))
        out = self.b.step_wire(self.now, accept, up)
        assert out == r["stream"] and self.a.writes == self.b.writes
        assert state(self.a) == state(self.b) and self.a.waiting() == self.b.waiting()
        assert not any(self.a.bufs.values()) and not any(self.b.bufs.values())
        assert not self.a.closed
        self.wire.append(self.a.writes.get(HOST, b""))
        self.reads.append(r["dispatch"])
        return frames(self.wire[-1])


def run(player, seed, case, early, late, kind, ash_tick, full):
    r = Link(seed, player)
    r.step(shoot(90, "0.02x"))
    r.step(shoot(93, "0"))
    assert state(r.a) == (4, []) and r.a.waiting() == [89] and r.table() == BASE
    first = r.step(early)
    assert state(r.a) == (4, []) and r.a.waiting() == [89]
    assert r.table() == (CHANGED if ash_tick == 8 else BASE)
    # Only reverse swaps the two frames. All other pairs vary the receive boundary.
    requests = [[89, 50]] * len(frames(late))
    if case == "reverse":
        last = r.step(ACK + late)
        order = [[89, 38]] + requests
    else:
        last = r.step(late + ACK)
        order = requests + [[89, 38]]
    assert state(r.a) == (5, []) and not r.a.waiting()
    assert r.reads[7:] == [
        [[89, 50]] * len(frames(early)),
        order,
    ]
    assert r.table() == (CHANGED if ash_tick else BASE)
    # A request must really reach the owner and each of its soldiers. In
    # particular the reset test must publish the second, non-bot skin too.
    for window, payload in ((first, early), (last, late)):
        actual_skins = [ev["SkinGraphicsInfo"] for ev in window if "SkinGraphicsInfo" in ev]
        expected_skins = []
        for entry in frames(payload):
            current = entry["SkinGraphicsRequest"]
            assert current["entity_id"] == 93
            expected_skins.extend(
                dict(entity_id=i, graphics_str=current["graphics_str"]) for i in (93, 95, 94)
            )
        assert actual_skins == expected_skins
    assert r.execute == [(9, CHANGED if kind == 3 else BASE)] * 2
    target = 95 if seed == 77 else 94
    position, copy = (
        ev["PosInfo"] for ev in r.opening if ev.get("PosInfo", {}).get("entity_id") == target
    )
    assert position == copy
    (hit,) = (ev["LifeQueuedDeath"] for ev in last if "LifeQueuedDeath" in ev)
    assert hit == dict(entity_id=target, tick=169)
    idx = last.index({"LifeQueuedDeath": hit})
    actual = last[idx + 1]["EffectInfo"]
    assert actual == dict(
        effect_id=97,
        pos_x=position["pos_x"],
        pos_y=position["pos_y"],
        effect_type=KINDS[kind],
        start_tick=169,
    ), actual
    assert [
        v for ev in last if (v := ev.get("EffectInfo")) and v["effect_type"] != "ExplosionEffect"
    ] == [actual]
    overrides = [
        (t, "register", v["entity_id"], 3)
        for t, stream in [(8, first), (9, last)]
        for ev in stream
        if (v := ev.get("EntityEffectInfo")) and v["effect_type"] == "AshEffect"
    ]
    assert sorted(overrides) == (
        [(ash_tick, "register", 94, 3), (ash_tick, "register", 95, 3)] if ash_tick else []
    )
    core = [(9, "lookup", target, kind), (9, "publish", 97, kind)]
    assert r.journal == (core + overrides if ash_tick == 9 else overrides + core), r.journal
    assert sum("EntityEffectInfo" in ev for ev in first + last) == len(overrides)
    if case == "same":
        assert all("SkinGraphicsInfo" in ev for ev in last[:3])
        assert all("EntityEffectInfo" in ev for ev in last[-2:])
    if case == "reverse":
        assert all("SkinGraphicsInfo" in ev for ev in last[-5:-2])
        assert all("EntityEffectInfo" in ev for ev in last[-2:])
    if full:
        deaths = []
        while r.now < 169:
            window = r.step()
            assert r.table() == (CHANGED if ash_tick else BASE)
            assert not any("EffectInfo" in ev for ev in window)
            deaths.extend((r.now, ev["LifeInfo"]) for ev in window if "LifeInfo" in ev)
        assert deaths == [(169, dict(entity_id=target, alive=False))], deaths
    print(
        seed,
        case,
        r.journal,
        "end",
        r.now,
        "s2c",
        sum(map(len, r.wire)),
        sha256(b"".join(r.wire)).hexdigest(),
    )
    return r.wire


def exercise(player):
    for seed in (77, 123):
        m = skin("bot_0")
        # These two inputs have the exact same ordered bytes. Only the tick boundary moves.
        a = run(player, seed, "same", b"", m, 1, 9, True)
        gc.collect()
        b = run(player, seed, "early", m, b"", 3, 8, True)
        gc.collect()
        assert a[:7] == b[:7] and a[9:] == b[9:]
        assert a[7] == b""
        same, early = frames(a[8]), frames(b[7]) + frames(b[8])
        assert same[:3] == early[:3] and same[-2:] == early[3:5]
        remainder = early[5:]
        for ev in remainder:
            if ev.get("EffectInfo", {}).get("effect_id") == 97:
                ev["EffectInfo"]["effect_type"] = "DeathEffect"
        assert same[3:-2] == remainder

        c = run(player, seed, "reverse", b"", m, 1, 9, True)
        gc.collect()
        assert c[:8] == a[:8] and c[9:] == a[9:]
        assert frames(c[8]) == same[3:-2] + same[:3] + same[-2:]
    for label, body, kind in [
        ("default", b"", 1),
        ("short", skin("bot"), 1),
        ("case", skin("Bot_0"), 1),
        ("suffix", skin("red_bot_"), 1),
        ("prefix", skin("bot_"), 3),
        ("nonascii", skin("bot_猫"), 3),
        ("reset", skin("bot_0") + skin("red"), 3),
    ]:
        run(player, 77, label, body, b"", kind, 8 if kind == 3 else 0, False)
        gc.collect()


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", required=True)
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O or -OO")
    if set(player_elf_machines(args.player).values()) != {62}:
        p.error("expected Linux x86-64 players")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    for path in args.player:
        exercise(path)
        gc.collect()
    print("matched effect selection in 13 schedules per Linux player, 6 through tick 169")


if __name__ == "__main__":
    main()
