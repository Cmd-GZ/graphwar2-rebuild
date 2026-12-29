"""Open an in-memory TCP connection after installing the actual recorder.

Run each guest's connect, captured worker and handle consumption. The host
stands in for spawn, join and TCP operations, scheduling the worker explicitly.
"""

from typing import NamedTuple

from unicorn import UC_HOOK_CODE

from campaign_dispatch import calls, callsite
from client_connection_oracle import Connection, FD, JOIN
from function_fire_batches import install
from history_recording_pair import arm_owner
from legacy_room import called
from linux_oracle import _require as check
from player_client_machine import PlayerRoom
from player_machine import CX, DI, DX, TCP_HANDLER
from result_authority import frames
from result_authority_player import OriginalPeer
from room_recorder_pair import files, RecorderPeer


class Client(OriginalPeer):
    def __init__(self, seed):
        # Peer would advance the client twice before recorder installation.
        Connection.__init__(self, seed)
        self.bind_function_math()
        self.invoke = self.invoke_sparse
        self.pc, self.remote_pc = 0x518240, 0x3E2830
        self.fire_pc = 0x516510


class Candidate(RecorderPeer):
    def __init__(self, path, seed):
        PlayerRoom.__init__(self, path, seed, drain_opening=False)
        self.io()
        self.conn = self.registered_module(TCP_HANDLER, self.client)
        self.stream = self.rq(self.conn + 48)
        self.next_tick = self.pick("::GraphwarGameClient>::tick")
        self.pc, self.remote_pc = self.next_tick, self.remote
        self.fire_pc = self.pick("::GraphwarGameClient>::fire_function")
        self.opening = True

        def inbound(u, *_):
            self.incoming.append(self.rd(u.reg_read(DI), 72))

        self.uc.hook_add(UC_HOOK_CODE, inbound, begin=self.remote, end=self.remote)

    def host(self, u, name):
        if (
            name == "recv"
            and self.opening
            and u.reg_read(CX) == 2
            and u.reg_read(DX) == 2
        ):
            self.ops.append("peek")
        return super().host(u, name)


def player_worker(m):
    """Verify call sites for host shims. Run the worker on the 48-byte capture."""
    tcp = m.one("<std::net::tcp::TcpStream>::connect_timeout")
    nb = m.one("<std::net::tcp::TcpStream>::set_nonblocking")
    spawn_prefix = "std::thread::lifecycle::spawn_unchecked"
    start = "std::sys::backtrace::__rust_begin_short_backtrace"
    owner = arm_owner("GraphwarClientConnectionHandler")
    if m.legacy:
        game = m.one(arm_owner("GraphwarGameClient") + "::connect")
        handler = owner + "<S>"
        launch = called(m, m.one(handler + "::connect"), spawn_prefix, 1)
        # The broker wrapper also calls both TCP routines but resolves its own
        # endpoint first. No broker entry is executed.
        [entry] = [
            pc
            for pc in m.sites(start)
            if next((t for _, _, t in calls(m, pc)), None) == tcp
            and any(t == nb for _, _, t in calls(m, pc))
        ]
        join_name = "std::thread::lifecycle::JoinInner<T>::join"
    else:
        game = m.pick("::GraphwarGameClient>::connect")
        handler = f"<{owner}<std::net::tcp::TcpStream>>"
        job = f"::<{handler}::connect::{{closure#0}}, ()>"
        launch = m.one(spawn_prefix + job)
        entry = m.one(start + job)
        join_name = "<std::thread::lifecycle::JoinInner<()>>::join"
    connect = m.one(handler + "::connect")
    join = called(m, m.one(handler + "::tick"), join_name, 2)
    callsite(m, game, connect)
    callsite(m, connect, launch)
    callsite(m, entry, tcp)
    callsite(m, entry, nb)
    m.state = m.rq(m.conn + 72)
    m.worker = m.alloc(48)
    m.ops = []
    for pc, fn in (
        (launch, Connection.spawn),
        (tcp, Connection.connect),
        (nb, Connection.nonblocking),
        (join, Connection.join),
    ):
        check(pc not in m.hooks, "worker shim collision")
        m.hooks[pc] = fn.__get__(m)
        m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)
    return game, entry


class Stage(NamedTuple):
    step: str
    state: int
    fd: int
    stream_refs: int
    state_refs: int
    latch: int
    handle: bool
    clock: int
    game: int
    count: int
    packet: bytes
    operations: tuple
    events: list


def open_client(path, key, before=0, pending=0, success=True):
    m = Candidate(path, key) if path else Client(key)
    m.rec, callback, _ = install(m, path)
    m.saved, m.counts = files(m, path, m.rec)
    if not path:
        assert callback == 0x3D4FA0
    connect, worker = player_worker(m) if path else (0x518320, 0x438880)
    m.uc.ctl_flush_tb()
    trace = []

    def snapshot(stage, row=None):
        trace.append(
            Stage(
                stage,
                m.rd(m.state + 21, 1)[0],
                m.u32(m.stream + 24),
                m.rq(m.stream),
                m.rq(m.state),
                m.rd(m.conn + 104, 1)[0],
                bool(m.rq(m.conn + 80)),
                m.u32(m.tick + 64),
                m.rd(m.gsm + 288, 1)[0],
                m.rq(m.rec + 16),
                m.writes.get(FD, b""),
                tuple(m.ops),
                row["events"] if row is not None else [],
            )
        )
        m.ops.clear()

    def tick(stage):
        row = m.step_wire(b"", None) if path else m.step()
        snapshot(stage, row)

    snapshot("ready")
    for _ in range(before):
        tick("before")
    m.invoke(connect, m.client)
    snapshot("spawn")
    assert m.rd(m.conn + 80, 24) == JOIN
    for _ in range(pending):
        tick("pending")
    m.success = success
    m.invoke(worker, m.worker)
    snapshot("worker")
    tick("done")
    if path:
        m.opening = False
    assert not m.saved and not m.counts and not any(m.bufs.values())
    check_start(trace, before, pending, success)
    return m, trace


def check_start(trace, before, pending, success):
    steps = (
        ["ready"]
        + ["before"] * before
        + ["spawn"]
        + ["pending"] * pending
        + ["worker", "done"]
    )
    assert [s.step for s in trace] == steps
    clock = 0
    for s in trace:
        launching = s.step in ("spawn", "pending")
        complete = s.step in ("worker", "done")
        done = s.step == "done"
        if s.step in ("before", "pending", "done"):
            clock += 1
        assert s.clock == clock
        assert s.state == ((2 if success else 3) if complete else int(launching))
        assert s.fd == (FD if complete and success else 0xFFFFFFFF)
        assert s.stream_refs == s.state_refs == 1 + launching
        assert s.latch == int(done) and s.handle == (launching or s.step == "worker")
        assert s.game == (7 if done and not success else 0)
        assert s.count == int(clock > 0) + (done and not success)
        if not done:
            assert not s.packet
    assert [x for s in trace for x in s.operations] == (
        ["spawn", "connect", "nonblocking", "join", "peek"]
        if success
        else ["spawn", "connect", "join"]
    )
    request = {"NewConnectionRequest": {"major_version": "2.0", "minor_version": "60"}}
    assert frames(trace[-1].packet) == ([request] if success else [])
    events = [e for s in trace for e in s.events]
    assert events == [
        {"GameStateInfo": {"game_state": "Connecting"}},
        *({"Tick": {"current_tick": t}} for t in range(1, clock + 1)),
        request if success else {"GameStateInfo": {"game_state": "Disconnected"}},
    ], events
