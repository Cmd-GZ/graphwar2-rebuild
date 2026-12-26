#!/usr/bin/env python3
"""Run the supplied Linux bot worker across Setup and a restart in one room.

One Unicorn guest per endpoint. The scripted streams pass actual wire bytes.
The room receives manual ticks. Its client runs the real frame pump. The
thread stubs capture the original closure, pause it on a separate stack and
resume it without constructing results or replacing any game-state fields.
No sockets, user profile, host getenv or real bot threads are needed.
"""

import argparse
import gc
import json
import struct
from dataclasses import dataclass
from hashlib import sha256

from unicorn import UC_HOOK_CODE, UcError
from unicorn.x86_const import (
    UC_X86_REG_RAX as AX,
    UC_X86_REG_RCX as CX,
    UC_X86_REG_RIP as IP,
)

from client_connection_oracle import Connection, FD
from game_client_oracle import ALLOCATION, DI, DX, HIGH, R14, SI, SP, START
from id_maker_oracle import StateOracle
from level_generator_oracle import Oracle
from linux_oracle import SHA256, _require as check, emu
from server_connection_oracle import Server, frame

TICK = 16_666_666
LIMIT = 25_000_000_000
FIRST, SETUP, LAST = 11, 4165, 4171
END, BEFORE_CLOCK, SEND = 0xDEADBEEF, 0x51B7C4, 0x47A436
LEADER = 8  # guest server descriptor, connection ID 89
BOOT = {"GameStartRequest": {}}
INPUTS = {
    3: {"NewBotRequest": {"connection_id": 89, "level": 1}},
    4: {"TurnModeChangeRequest": {}},
    5: {"RemoveSoldierRequest": {"player_id": 93}},
    7: {"RemoveSoldierRequest": {"player_id": 90}},
    10: BOOT,
    12: {"FunctionUpdateRequest": {"player_id": 90, "function": "0.04*x^2+0.52*x"}},
    13: {"FunctionFireRequest": {"player_id": 90}},
}
START_BYTES = frame("GameStartRequest")
REQUEST = frame("FunctionUpdateRequest", player_id=93, function="0.00") + frame(
    "FunctionFireRequest", player_id=93
)
REPLY = frame(
    "FunctionInfo", owner_id=95, function="0.00", corrected_function=None
) + frame("FunctionFire", soldier_id=95)
WAITING = frame("GameStateInfo", game_state="WaitingForFunctions")
# Hash each server input then output, each prefixed with its u32 LE length.
# Indexed by whether the legacy server split its RandomState accessors.
PREFIX = {
    False: "581d913be266435ad3c5b5bec43ef88135f2803ab95af3b585a7e3154f232315",
    True: "f3c61eb7abd7c3aa4b373f4564733fceb64b5acc522557349d831f4225ff7ec1",
}
AFTER_TURN = {
    False: "7890226254164504ea06bd6de134c9467571d9c4b1d1b5d2cb7430ca48aea93b",
    True: "31ef5513195aa52195911b566867b38275b9454ce78f7fb126aa6b7be91d54b8",
}


@dataclass(frozen=True)
class Case:
    name: str
    release: int = SETUP  # send after this client's frame
    boot: int = 0  # enqueue before this client's frame, or never
    late_start: bool = False
    buffered: bool = False
    delay_ns: int = 0
    mixed: bool = False
    split: bool = False

    @property
    def empty(self):
        return self.mixed or self.delay_ns > LIMIT


CASES = (
    Case("start-in-setup", late_start=True),
    Case("send-in-setup"),
    Case("start-and-result", boot=4166),
    Case("receive-on-turn", boot=4166, release=4166),
    Case("turn-before-result", boot=4166, release=4167),
    Case("buffer-start-first", boot=4166, release=4166, buffered=True),
    Case("buffer-result-first", boot=4167, buffered=True),
    Case("limit-minus-1ns", delay_ns=LIMIT - 1),
    Case("limit-equal", delay_ns=LIMIT),
    Case("limit-plus-1ns", delay_ns=LIMIT + 1),
    Case("mixed-clocks", late_start=True, mixed=True),
    Case("split-tls", boot=4166, release=4167, split=True),
)


def frames(data):
    while data:
        n = int.from_bytes(data[:2], "big")
        check(0 < n <= len(data) - 2)
        yield json.loads(data[2 : n + 2])
        data = data[n + 2 :]


def state(vm):
    return vm.rd(vm.gsm + 288, 1)[0]


def unified_tls(vm):
    """Route all three RandomState accessors to one TLS area per guest thread."""
    for pc in (0x3E6260, 0x47B5B0, 0x45E360):
        del vm.hook_funcs[pc]
    vm.tls = vm.alloc(65536)

    def resolve(u):
        offset = vm.rq(u.reg_read(DI) + 8)
        check(offset < 65536, "TLS offset")
        return vm.tls + offset

    vm.hook(0x94ECD0, resolve)


def install(vm):
    """Keep LinuxOracle.invoke_sparse's hooks installed over 4,000+ frames."""
    u = vm.uc

    def dispatch(u, pc, *_):
        for read in vm.traces.get(pc, ()):
            read(u, pc)
        if pc in vm.imports:
            return vm._do_import(pc)
        if pc in vm.hook_funcs:
            sp = u.reg_read(SP)
            ret = vm.rq(sp)
            value = vm.hook_funcs[pc](u)
            u.reg_write(SP, sp + 8)
            u.reg_write(IP, ret)
            if value is not None:
                u.reg_write(AX, value)

    end = emu.TRAP + emu.TRAP_SZ
    check(all(emu.TRAP <= pc < end for pc in vm.imports))
    u.hook_add(UC_HOOK_CODE, dispatch, begin=emu.TRAP, end=end - 1)
    for pc in vm.traces.keys() | vm.hook_funcs.keys():
        if not emu.TRAP <= pc < end:
            u.hook_add(UC_HOOK_CODE, dispatch, begin=pc, end=pc)
    u.ctl_flush_tb()

    def invoke(pc, *args, max_steps=None):
        check(len(args) <= 4)
        sp = emu.STACK + emu.STACK_SZ - 0x1008
        u.reg_write(SP, sp)
        vm.wq(sp, END)
        for reg, value in zip((DI, SI, DX, CX), args):
            u.reg_write(reg, value)
        u.emu_start(pc, END)
        check(u.reg_read(IP) == END, f"incomplete call {pc:#x}")
        return u.reg_read(AX)

    vm.invoke = invoke


class Room(Server):
    def __init__(self, split):
        self.split = split
        super().__init__(seed=4)
        self.bind_function_math()
        site = self.rq(0x9BBED0)
        check(self.imports.pop(site).split("@")[0] == "sincos")
        self.hook(site, Oracle.sincos.__get__(self))
        self.gates, self.arrivals = [], []
        self.trace(0x3DEE00, self.arrival)
        for pc in (0x475F50, 0x475F79, 0x4761FF, 0x4754C0, 0x4754D2, 0x47553B):
            self.trace(pc, self.gate)
        install(self)

    def start_thread(self):
        if not self.split:

            def entropy(u):
                u.reg_write(DX, 78901)
                return 4

            self.hook(self.rq(0x9BA798), entropy)
            unified_tls(self)
        super().start_thread()

    def arrival(self, u, pc):
        if self.at > SETUP:
            self.arrivals.append((self.at, self.rq(u.reg_read(SI)) - HIGH, state(self)))

    def gate(self, u, pc):
        if pc in (0x475F50, 0x4754C0):
            check(u.reg_read(DI) == self.gsm)
            player_id = u.reg_read(SI) & 0xFFFFFFFF
            check(player_id == (93 if self.at > SETUP else 90))
            if player_id == 93 and pc == 0x475F50:
                check(self.rd(u.reg_read(DX), u.reg_read(CX)) == b"0.00")
        if self.at > SETUP:
            self.gates.append((self.at, state(self), pc, self.pending()))

    def pending(self):
        n = self.rq(self.gsm + 88)
        check(n <= 2)
        return sorted(self.u32(self.rq(self.gsm + 80) + 4 * i) for i in range(n))


class EmptyPopulationPanic(Exception):
    """Stop after the expected Option::unwrap failure and simulated getenv."""


class Bot(Connection):
    def invoke(self, pc, *args, **kw):
        if pc == 0x517690:
            unified_tls(self)
            return self.invoke_sparse(pc, *args)
        return super().invoke(pc, *args, **kw)

    def __init__(self, case):
        self.case = case
        super().__init__(77)
        self.bind_function_math()
        (self.table,) = (
            rc + ALLOCATION + 24
            for _, add, _, rc in self.registry
            if self.types[add][0] == "GraphwarComputerPlayerManager"
        )
        self.jobs, self.turns, self.joins, self.proof = [], [], [], []
        self.channels = []
        self.scores, self.polls = 0, 0
        self.worker_pc = 0x438780
        for addr, name in self.imports.copy().items():
            if name in (
                "pthread_atfork",
                "__cxa_thread_atexit_impl",
                "syscall",
                "getenv",
            ):
                del self.imports[addr]
                hooks = {
                    "syscall": StateOracle.entropy.__get__(self),
                    "getenv": self.getenv,
                }
                self.hook(addr, hooks.get(name, lambda _: 0))
        self.hook(0x438D20, self.spawn_bot)
        for pc in (
            0x479610,
            0x438780,
            0x47A300,
            0x51B440,
            0x51B724,
            0x51B7CF,
            0x51B7EA,
            0x51CC4D,
            0x51A750,
            0x3F27D0,
            0x47A43B,
            0x3F99E0,
            0x4786F8,
            0x478CF8,
            0x478D31,
            0x47864F,
            0x925410,
            0x8F2F63,
        ):
            self.trace(pc, self.observe)
        for op in ("tick", "start", "success", "tick"):
            self.step(op)
        self.worker_tls = self.alloc(65536)
        install(self)

    def log_time(self, u):
        # CLOCK_REALTIME stays at the connection oracle's fixed log date. The
        # negative control deliberately reuses that date for CLOCK_MONOTONIC.
        clock = u.reg_read(DI)
        check(clock in (0, 1))
        if clock == 0:
            return super().log_time(u)
        check(self.rq(u.reg_read(SP)) == 0x8F5C03)
        if self.case.mixed:
            return super().log_time(u)
        self.wr(u.reg_read(SI), struct.pack("<QQ", *divmod(self.timer, 10**9)))
        return 0

    def spawn_bot(self, u):
        check(self.rq(u.reg_read(SP)) == 0x479DA9)
        task = self.rq(u.reg_read(SP) + 8)
        check(struct.unpack("<6I", self.rd(task + 104, 24)) == (93, 95, 1, 10, 5, 5))
        check(self.rd(task + 128, 1) == b"\0")
        job = self.alloc(136)
        self.wr(job, self.rd(task, 136))
        channel = self.rd(task, 16)
        check(channel not in self.channels, "second task reused a channel")
        self.channels.append(channel)
        self.jobs.append((self.at, job))
        out = u.reg_read(DI)
        self.wr(out, struct.pack("<3Q", 93, 0, 0))
        return out

    def join(self, u):
        if self.rq(u.reg_read(DI)) == 93:
            check(self.rq(u.reg_read(SP)) == 0x478D77)
            self.joins.append(self.at)
            self.proof.append("join")
            return 0
        return super().join(u)

    def channel(self, busy):
        """Check channel identity across Setup, including any second TurnInfo."""
        (row,) = self.buckets(self.table, 120)
        check(self.u32(row) == 93)
        if busy:
            check(self.u32(row + 48) == 95 and self.rq(row + 8) == 1)
            check(self.rd(row + 8, 16) == self.channels[-1], "receiver changed")
        else:
            check(self.rq(row + 8) == 3, "bot did not become idle")

    def observe(self, u, pc):
        if pc == 0x479610:
            row = u.reg_read(R14) - 120
            check(self.u32(row) == 93)
            # If a result and TurnInfo reach the client in the same frame,
            # polling must have joined the previous task before this check.
            check(bool(self.joins) == (self.at > self.case.release))
            self.turns.append((self.at, self.u32(row + 8)))
            return
        if pc == 0x51A750:
            self.scores += 1
            return
        if pc == 0x3F99E0:
            check(self.rq(u.reg_read(SP)) == 0x4786C7)
            check(self.rd(u.reg_read(SI), 16) == self.channels[-1])
            self.polls += 1
            return
        self.proof.append(pc)
        count = 0 if self.case.empty else 10
        if pc == 0x51B724:
            check((u.reg_read(AX), u.reg_read(DX)) == divmod(self.timer, 10**9))
            self.search_start = self.timer
        elif pc == 0x51B7CF:
            self.elapsed = u.reg_read(AX) * 10**9 + u.reg_read(DX)
            now = 1_700_000_000 * 10**9 if self.case.mixed else self.timer
            check(self.elapsed == now - self.search_start)
            check(self.case.mixed or self.elapsed == self.case.delay_ns)
        elif pc == 0x3F27D0:
            check(self.at == self.case.release and self.rq(u.reg_read(SP)) == 0x47A43B)
            check(self.rd(u.reg_read(SI), 16) == self.channels[0])
            check(self.rq(u.reg_read(DX) + 16) == count)
            self.population = self.rq(u.reg_read(DX) + 8)
        elif pc == 0x47A43B:
            check(self.rq(u.reg_read(SP) + 16) == HIGH, "sender failed")
        elif pc == 0x4786F8:
            check(self.at == self.case.release + 1)
            self.receipt_state = state(self)
            check(
                u.reg_read(AX) == count
                and self.rq(u.reg_read(SP) + 0xD8) == self.population
            )
        elif pc in (0x478CF8, 0x478D31):
            check(self.rq(u.reg_read(SI)) - HIGH == (34 if pc == 0x478CF8 else 32))
        elif pc == 0x925410:
            check(self.case.empty and self.rq(u.reg_read(SP)) == 0x478E91)
            path, size, line, col = struct.unpack("<QQII", self.rd(u.reg_read(DI), 24))
            check(
                (self.rd(path, size), line, col)
                == (b"src/graphwar_computer_player_manager.rs", 221, 72)
            )
        elif pc == 0x8F2F63:
            check(self.case.empty and u.reg_read(AX) == 0)
            raise EmptyPopulationPanic()

    def getenv(self, u):
        check(self.case.empty and self.rq(u.reg_read(SP)) == 0x8F2F63)
        check(self.rd(u.reg_read(DI), 15) == b"RUST_BACKTRACE\0")
        self.proof.append("getenv")
        return 0

    def worker_until(self, stop):
        """Run only the first captured job. A second spawn is observed, never run."""
        u = self.uc
        main = u.context_save()
        tls, self.tls = self.tls, self.worker_tls
        try:
            check(len(self.jobs) == 1 and self.worker_pc != END)
            if self.worker_pc == 0x438780:
                sp = emu.STACK + emu.STACK_SZ // 2 - 8
                self.wq(sp, END)
                u.reg_write(SP, sp)
                u.reg_write(DI, self.jobs[0][1])
            else:
                u.context_restore(self.saved)
            try:
                u.emu_start(self.worker_pc, stop, timeout=30_000_000)
            except UcError as exc:
                raise RuntimeError(f"worker fault at {u.reg_read(IP):#x}") from exc
            check(u.reg_read(IP) == stop, f"worker stopped at {u.reg_read(IP):#x}")
            if stop == SEND:
                check(self.rq(u.reg_read(DX) + 16) == (0 if self.case.empty else 10))
            self.worker_pc = stop
            self.saved = u.context_save()
        finally:
            u.context_restore(main)
            self.tls = tls

    def schedule(self):
        if self.at == FIRST and not self.case.late_start:
            self.worker_until(BEFORE_CLOCK if self.case.delay_ns else SEND)
        if self.case.delay_ns and self.at == FIRST + LIMIT // TICK:
            # 1,500 frame periods fall 1,000 ns short of 25 s. Resume between
            # frames just before the elapsed-time call, then park before send.
            now = self.search_start + self.case.delay_ns
            check(self.timer < now < self.timer + TICK)
            self.timer = now
            self.worker_until(SEND)
        if self.at == self.case.release:
            self.worker_until(END)

    def frame(self, down, local):
        self.delivered.clear()
        self.writes.clear()
        self.remote.clear()
        self.results.clear()
        self.calls.clear()
        self.ops.clear()
        self.bufs[FD] = down
        if local:
            self.enqueue(local)
        self.timer = START + (self.at + 2) * TICK + 1
        self.invoke(0x518400, self.client)
        check(not self.bufs[FD] and not self.closed and not self.decoded)
        check(self.calls == [0x519450, 0x518240, 0x519840, 0x3D3630, 0x519450])
        check(self.u32(self.tick + 64) == (3 if self.at == 1 else self.at))
        check(self.rq(self.queue + 48) == self.rq(self.queue + 72) == 0)
        return self.writes.get(FD, b"")


def verify_delivery(case, s, c, receive, restart, response, accepted):
    expected = [
        0x438780,
        0x47A300,
        0x51B440,
        0x51B724,
        0x51B7CF,
        0x51CC4D if case.empty else 0x51B7EA,
        0x3F27D0,
        0x47A43B,
        0x4786F8,
    ]
    expected += (
        [0x925410, "getenv", 0x8F2F63]
        if case.empty
        else [0x478CF8, 0x478D31, "join", 0x47864F]
    )
    check(c.proof == expected, c.proof)
    check(c.scores == (0 if case.empty else 53), c.scores)
    check(c.joins == ([] if case.empty else [receive]), c.joins)
    fresh = restart and receive <= restart
    check(
        c.receipt_state == (2 if restart and restart <= receive else 1), c.receipt_state
    )
    check(c.polls == receive - FIRST + (LAST - restart if fresh else 0), c.polls)
    check(
        c.turns == [(FIRST, 3)] + ([(restart, 3 if fresh else 1)] if restart else []),
        c.turns,
    )
    spawns = [t for t, _ in c.jobs]
    check(spawns == ([FIRST, restart] if fresh else [FIRST]), spawns)
    if case.empty:
        check(not s.gates)
    else:
        path = [0x475F50, 0x4761FF, 0x4754C0, 0x47553B]
        if accepted:
            path = [0x475F50, 0x475F79, 0x4761FF, 0x4754C0, 0x4754D2, 0x47553B]
        gates = []
        for pc in path:
            pending = [91] if pc == 0x47553B else [91, 95]
            gates.append(
                (response, 2 if accepted else 1, pc, pending if accepted else [])
            )
        check(s.gates == gates, s.gates)
    print(
        f"{case.name}  elapsed_ns={c.elapsed}  scores={c.scores}  turns={c.turns}"
        f"  client_receive=({receive},{c.receipt_state})"
        f"  spawn={spawns}  join={c.joins}  polls={c.polls}"
    )


def run(case, wire=None):
    s, c = Room(case.split), Bot(case)
    receive = case.release + 1
    restart = 4168 if case.buffered else case.boot + 1 if case.boot else 0
    response = 4168 if case.buffered else receive + 1
    accepted = bool(case.boot and case.boot <= receive)
    queue = c.writes[FD]
    digest = sha256()
    phase = 1
    pending = []
    room_refresh = None
    try:
        for t in range(1, LAST + 1):
            s.at = c.at = t
            # In the order controls, preserve both original client writes and
            # consume them in one server read loop at the exact same tick.
            if case.buffered and t == 4167:
                up = b""
            else:
                up, queue = queue, b""
            step = s.step(
                t,
                accept=[(LEADER, "127.0.0.1")] if t == 1 else (),
                receive=[(LEADER, up)] if up else (),
            )
            check(not any(s.bufs.values()) and not s.closed)
            down = s.writes.get(LEADER, b"")
            for data in (up, down):
                digest.update(len(data).to_bytes(4, "little") + data)
            if t == SETUP:
                check(digest.hexdigest() == PREFIX[case.split], digest.hexdigest())
                check(down == frame("GameStateInfo", game_state="Setup"))
            if t in (FIRST, restart):
                phase, pending = 2, [91, 95]
                opened = (
                    frame("TurnInfo", player_id=93, soldier_id=95)
                    + frame("TurnInfo", player_id=90, soldier_id=91)
                    + frame(
                        "EndOfTurnInfo", end_of_turn_tick=t + 3600, time_mode="Timer1m"
                    )
                    + WAITING
                )
                check(down.count(opened) == 1, "opening TurnInfo pair")
            elif t == 14:
                pending = [95]
            elif t == 3611:
                phase, pending = 4, []
                check(
                    [
                        e["GameStateInfo"]["game_state"]
                        for e in frames(down)
                        if "GameStateInfo" in e
                    ]
                    == ["CalculatingResults", "SynchronizingResults"]
                )
            elif t in (3612, 3864, SETUP):
                phase = {3612: 5, 3864: 6, SETUP: 1}[t]
            if t == response and accepted:
                pending = [91]
            check((state(s), s.pending()) == (phase, pending), (state(s), s.pending()))
            if t > SETUP:
                tags = [31] if t == restart else []
                if t == response:
                    tags = tags + [34, 32] if accepted else [34, 32] + tags
                check(step["dispatch"] == [[89, tag] for tag in tags], step["dispatch"])
                if tags:
                    check(
                        s.arrivals[-len(tags) :]
                        == [
                            (t, tag, 2 if tag != 31 and accepted else 1) for tag in tags
                        ],
                        s.arrivals,
                    )
                reply = REPLY if t == response and accepted else b""
                if t == restart:
                    # When start and result share a server tick, the reply is
                    # between WaitingForFunctions and the room refresh.
                    check(down.count(REPLY) == int(bool(reply)))
                    check(WAITING + reply in down)
                    if case.buffered:
                        check(
                            up
                            == (
                                START_BYTES + REQUEST
                                if accepted
                                else REQUEST + START_BYTES
                            )
                        )
                        room_refresh = down.replace(REPLY, b"")
                else:
                    check(down == reply)
            cmd = BOOT if t == case.boot else INPUTS.get(t)
            try:
                result = c.frame(down, cmd)
            except EmptyPopulationPanic:
                check(case.empty and t == receive and not c.joins and not c.writes)
                check(state(c) == 1)
                break
            check(state(c) == phase, state(c))
            if t >= 4:
                c.channel(FIRST <= t < receive or len(c.jobs) == 2)
            if t > SETUP:
                check(
                    result
                    == (START_BYTES if cmd else b"")
                    + (REQUEST if t == receive else b"")
                )
                events = [int.from_bytes(e[:8], "little") - HIGH for e in c.delivered]
                expected = ([31] if cmd else []) + [0]
                if t == restart:
                    expected += [35, 35, 43, 43, 30]
                if t == response and accepted:
                    expected += [35, 33]
                if t == receive:
                    expected += [34, 32]
                check(
                    [x for x in events if x in (0, 30, 31, 32, 33, 34, 35, 43)]
                    == expected,
                    events,
                )
            if wire is not None:
                wire.append(
                    dict(
                        t=t,
                        up=up.hex(),
                        down=down.hex(),
                        room=state(s),
                        client=state(c),
                        client_tick=c.u32(c.tick + 64),
                        dispatch=[entry[:] for entry in step["dispatch"]],
                        pending=s.pending(),
                        issued=result.hex(),
                    )
                )
            queue += result
            c.schedule()
        else:
            check(not case.empty and not queue)
            check(digest.hexdigest() == FULL[case.name], digest.hexdigest())
        verify_delivery(case, s, c, receive, restart, response, accepted)
        if case.empty:
            print(
                f"  t={receive}  population=0  Option::unwrap 221:72  guest getenv returned NULL"
            )
        else:
            print(
                f"  server (tick, tag, entry state)={s.arrivals}  "
                f"{'accepted' if accepted else 'ignored'}  pending={pending}"
            )
            print(f"  wire through {LAST}  sha256={digest.hexdigest()}")
        return room_refresh
    except Exception as exc:
        raise RuntimeError(
            f"{case.name} t={t} room_pc={s.uc.reg_read(IP):#x} "
            f"client_pc={c.uc.reg_read(IP):#x}"
        ) from exc


SETUP_DIGEST = "f6d5e66f1d9380bfa7b5a53fe0415d93458d840745ea5578d2988b470de1f268"
FULL = {
    "start-in-setup": SETUP_DIGEST,
    "send-in-setup": SETUP_DIGEST,
    "start-and-result": "f6c3193c9fcb7313935ea09a2914bc69477df9b3655727c4b7f8f5bdeca85b34",
    "receive-on-turn": "0fcb3d6c8bda85b26917593d55b1dc906b6ab3e4ff90b9a1f56f34c4f5cdc814",
    "turn-before-result": AFTER_TURN[False],
    "buffer-start-first": "b1026de0b0d32b6b2541d76c12e2c44207cb33ca73718f5824207460c0c92c0b",
    "buffer-result-first": "8f792ebb4c449e3e9c94d38e68de5ead5e62531f4592e5f3fae3e682175cdeb9",
    "limit-minus-1ns": SETUP_DIGEST,
    "limit-equal": SETUP_DIGEST,
    "split-tls": AFTER_TURN[True],
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O for upstream oracle checks")
    print(f"Linux sha256={SHA256}")
    buffered = []
    for case in CASES:
        gc.collect()
        try:
            refresh = run(case)
            if case.buffered:
                buffered.append(refresh)
        except (UcError, AssertionError, RuntimeError) as exc:
            raise RuntimeError(f"failed case {case.name}") from exc
    check(len(buffered) == 2 and buffered[0] and buffered[0] == buffered[1])
    print(
        f"Buffered controls differ only by the {len(REPLY)}-byte reply on the downlink. "
        f"Common {len(buffered[0])} bytes sha256={sha256(buffered[0]).hexdigest()}"
    )
    print(f"Wire through {SETUP} unified={PREFIX[False]} split={PREFIX[True]}")
    print(
        f"PASS {len(CASES)} cases including {sum(c.empty for c in CASES)} expected panic paths"
    )


if __name__ == "__main__":
    main()
