"""Control availability of the fifth turn notice and a worker result in a Linux client."""

import argparse
import gc
import struct
from pathlib import Path
from hashlib import sha256
from unicorn import UC_HOOK_CODE
from input_draft_lifetime import prepare, queued
from legacy_turn_input import CutPlayer, legacy_bot
from input_signal_lifetime import observed, registrations, PROCESS, FORCE, Q, DEFER
from input_turn_transitions import actor, selection, trace
from player_machine import DI, DX, SI, SP, BotLaunch, BotResultSend, BotResultPoll
from server_connection_oracle import Server, frame
from player_machine import TCP_HANDLER, player_elf_machines
from linux_oracle import REF_DIR, SHA256, _require as check
from result_authority_player import Guest, FD

FIRST = b"".join(
    (
        frame("TurnCountInfo", turn_count=1),
        frame("TurnInfo", player_id=229, soldier_id=230),
        frame("TurnInfo", player_id=232, soldier_id=234),
        frame("EndOfTurnInfo", end_of_turn_tick=3700, time_mode="Timer1m"),
    )
)
WAIT = frame("GameStateInfo", game_state="WaitingForFunctions")

A = frame("FunctionUpdateRequest", player_id=229, function="")
BC = frame("FunctionUpdateRequest", player_id=232, function="cos(x)") + frame(
    "FunctionFireRequest", player_id=232
)
CASES = {
    # WaitingForFunctions, bot result availability, first input process, visible prefix.
    "one_read": (1, 2, 1, 0),
    "next_call": (2, 2, 1, 0),
    "one_byte": (2, 2, 1, 1),
    "short_body": (2, 2, 1, len(WAIT) - 1),
    "same_group": (1, 3, 2, 0),
    "split_group": (4, 4, 1, 0),
    "split_slow": (4, 5, 1, 0),
    "split_fast": (4, 2, 1, 0),
    "late_input": (1, 2, 2, 0),
}


class Cut:
    def __init__(self, tables, path):
        self.m = m = prepare(tables, path, False, player_cls=CutPlayer)
        self.player = bool(path)
        self.sender = None
        self.ops = []
        self.polls = []
        self.remote = []
        self.refresh = []
        self.n = 0
        if not path:

            def entropy(u):
                n = u.reg_read(DX)
                check(u.reg_read(DI) == 318 and n in (0, 32))
                if n:
                    m.wr(u.reg_read(SI), bytes(range(n)))
                return n

            for pc, name in m.imports.copy().items():
                if name in ("pthread_atfork", "__cxa_thread_atexit_impl", "syscall"):
                    del m.imports[pc]
                    m.hook(pc, entropy if name == "syscall" else lambda _: 0)
        actor(m, 229, 18, 231)
        m.remote_event("SoldierInfo", player_id=229, soldier_id=230)
        actor(m, 232, 18, 234)
        m.remote_event("SoldierInfo", player_id=232, soldier_id=233)
        m.remote_event("TurnCountInfo", turn_count=0)
        m.remote_event("TurnInfo", player_id=229, soldier_id=231)
        m.remote_event("TurnModeInfo", turn_mode="SimultaneousTurns")
        m.remote_event("BotAdded", player_id=232, connection_id=18, level=3)
        self.ui(True)
        m.text = "draft"
        m.remote_event("GameStateInfo", game_state="ExecutingResults")
        if path:
            self.invoke = m.invoke
            self.tick = m.pick("::GraphwarGameClient>::tick")
            self.pump = m.pump
            if m.legacy:
                self.launcher, self.send, joins, poll = legacy_bot(m)
            else:
                self.launcher = BotLaunch(m)
                self.send = BotResultSend(m)
                joins = m.sites("<std::thread::lifecycle::JoinInner<()>>::join")
                poll = BotResultPoll(
                    m, m.pick("::GraphwarComputerPlayerManager>::handle_tick")
                ).call
            spawn = self.launcher.entry
            c = m.registered_module(TCP_HANDLER, m.client)
            m.is_server = False
            old = m.host
            m.errno = m.alloc(4)
            m.wr(m.errno, struct.pack("<I", 11))
            m.host = (
                lambda u, name: Guest.host(m, u, name)
                if name in ("send", "recv", "__errno_location")
                else old(u, name)
            )
        else:
            self.invoke = m.invoke_sparse
            self.tick, self.pump = 0x518240, 0x3D3630
            spawn, self.send, joins = 0x438D20, 0x3F27D0, [0x43AA80]
            poll = 0x3F99E0
            c = m.registry[-21][-1] + 24
            m.fail = set()
            for slot, fn in [
                (0x9BAFA0, lambda u: Server.read(m, u, True)),
                (0x9BC400, lambda u: Server.read(m, u, False)),
                (0x9BAFC0, lambda u: Server.write(m, u)),
            ]:
                m.hook(m.rq(slot), fn)
        for pc, fn in [(spawn, self.spawn)] + [(j, self.join) for j in joins]:
            if path:
                m.hooks[pc] = fn
                m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)
            else:
                m.hook(pc, fn)

        def record_poll(u):
            if path and m.legacy:
                check(u.reg_read(SI) == self.channel, "worker channel mismatch")
            self.polls.append(self.n)

        trace(m, poll, record_poll)
        trace(
            m,
            m.remote if path else 0x3E2830,
            lambda u: self.remote.append((self.n, m.rq(u.reg_read(DI)) - (1 << 63))),
        )
        m.uc.ctl_flush_tb()
        m.stream = m.rq(c + 48)
        m.wr(m.stream + 24, struct.pack("<I", FD))
        m.wr(c + 104, b"\1")
        m.bufs, m.writes = {FD: b""}, {}
        check(m.u32(c) == 1 and m.u32(c + 4) == 18 and not queued(m))

    def spawn(self, u):
        m = self.m
        p = self.launcher.job(m, u) if self.player else m.rq(u.reg_read(SP) + 8)
        check(self.sender is None and m.rq(p) == 1)
        check((m.u32(p + 104), m.u32(p + 108)) == (232, 234))
        self.sender = m.alloc(16)
        m.wr(self.sender, m.rd(p, 16))
        self.channel = m.rq(p + 8)
        m.wr(u.reg_read(DI), Q(7, 0, 0))
        self.ops.append((self.n, "spawn"))
        return u.reg_read(DI)

    def join(self, u):
        check(self.m.rd(u.reg_read(DI), 24) == Q(7, 0, 0))
        # At join, Tick's other subscribers may already have queued notifications.
        m = self.m
        cap, ptr, head, n = struct.unpack("<4Q", m.rd(m.queue + 24, 32))
        check(2 <= n <= cap)
        check(
            [m.rq(ptr + (head + j) % cap * 72) - (1 << 63) for j in (n - 2, n - 1)]
            == [34, 32]
        )
        u.reg_write(DX, 0)
        self.ops.append((self.n, "join"))
        return 0

    def result(self):
        m = self.m
        take = (lambda n: m.new(n, 8)) if self.player else m.alloc
        tokens = take(32)
        m.wr(tokens, Q(15, 0, 0, 0))  # COS VAR_X
        pop = take(48)
        m.wr(pop, Q(2, tokens, 2) + struct.pack("<ddII", 12.5, 10.0, 1, 0))
        arg = m.alloc(24)
        m.wr(arg, Q(1, pop, 1))
        if self.player:
            self.send.inject(m, self.sender, self.channel, arg)
        else:
            out = m.alloc(24)
            self.invoke(self.send, out, self.sender, arg)
            check(m.rq(out) == 1 << 63)

    def turn(self, down, has_clear):
        m = self.m
        self.n += 1
        m.bufs[FD] += down
        m.writes.clear()
        self.invoke(self.tick, m.client)
        pending = [[34, A[2:].decode()]] if has_clear else []
        check(
            queued(m)
            == pending + [[0, frame("Tick", current_tick=self.n)[2:].decode()]]
        )
        self.invoke(self.pump, m.client + 8)
        check(m.rq(m.queue + 48) == m.rq(m.queue + 72) == m.u32(m.stream + 16) == 0)
        return m.writes.get(FD, b"")

    def ui(self, refresh):
        m = self.m
        check(not queued(m))
        ops = observed(m, PROCESS)
        check([op for op in ops if op[0] == "defer"] == (DEFER if refresh else []), ops)
        if refresh:
            check(not queued(m))
            observed(m, FORCE)
            self.refresh.append(self.n)
            check(queued(m) == [[34, A[2:].decode()]])
        check(selection(m) == ((230 if self.n else 231), len(self.refresh) - 1))
        check(m.text == ("draft" if self.n and len(self.refresh) == 1 else ""))

    def exercise(self, wait, ready, ui, prefix):
        m = self.m
        when = max(wait, ui)
        writes = []
        for i in range(1, 6):
            if i == ready:
                self.result()
            down = (FIRST + WAIT[:prefix] if i == 1 else b"") + (
                WAIT[prefix:] if i == wait else b""
            )
            actual = self.turn(down, i == when + 1)
            check(m.bufs[FD] == (WAIT[:prefix] if i < wait else b""))
            expected = (A if i == when + 1 else b"") + (BC if i == ready else b"")
            check(actual == expected, (i, actual, expected))
            writes.append(actual)
            state = m.refs["state"] + 24
            check(
                (m.u32(state + 280), m.rd(state + 288, 1))
                == (1, b"\2" if i >= wait else b"\5")
            )
            if i >= ui:
                self.ui(i == when)
        check(
            self.remote == [(1, 58), (1, 43), (1, 43), (1, 49), (wait, 30)], self.remote
        )
        check(self.ops == [(1, "spawn"), (ready, "join")], self.ops)
        check(self.refresh == [0, when], self.refresh)
        check(self.polls == list(range(2, ready + 1)), self.polls)
        return writes


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--player", type=Path, action="append", required=True)
    ap.add_argument("--check", action="store_true", required=True)
    args = ap.parse_args()
    check(__debug__, "assertions required")
    check(
        sha256((REF_DIR / "game/libgraphwarrust.so").read_bytes()).hexdigest() == SHA256
    )
    check(
        set(player_elf_machines(args.player).values()) == {62},
        "expected Linux x86-64 players",
    )
    tables = registrations()
    for name, params in CASES.items():

        def one(path):
            run = Cut(tables, path)
            return run.exercise(*params)

        original = one(None)
        gc.collect()
        for path in args.player:
            check(one(path) == original, name)
            gc.collect()
        print(
            "MATCH",
            name,
            [{b"": "-", A: "A", BC: "BC", A + BC: "ABC"}[b] for b in original],
        )
    print("PASS", len(CASES), "Linux cuts,", len(args.player), "players")


if __name__ == "__main__":
    main()
