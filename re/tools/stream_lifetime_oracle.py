#!/usr/bin/env python3
"""Compare the Linux client's connection, framing and cleanup with memory I/O.

No host thread or socket is created. Run each image's own 22-module client,
allocator hooks, spawn capture, worker entry, frame codec and event pump.
The two drop cases use a successful connection and legal frames.
With --retry, also compare a failed worker followed by a successful one.
"""

import argparse
import gc
import struct
from pathlib import Path
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP as IP
from player_machine import SP, DI, SI, DX, CX, rustc_196
from player_client_machine import PlayerRoom
from result_lifetime_oracle import Original
from state_callbacks_oracle import Probe as Initial
from linux_oracle import _require as check, LinuxOracle
from client_connection_oracle import FD, JOIN, frame
from server_connection_oracle import AGAIN

CLIENT = "graphwar_client_connection_handler::GraphwarClientConnectionHandler"
BUFFER = "graphwar_stream_buffer::GraphwarStreamBuffer"
TCP = "std::net::tcp::TcpStream"
RAW_DROP = "<alloc::sync::Arc<std::sync::poison::mutex::Mutex<core::option::Option<{}>>>>::drop_slow"
DROP = "core::ptr::{}::<core::cell::RefCell<{}>>"

HIGH = 1 << 63
NONE = 0xFFFFFFFF


class Game(Original):
    def __init__(self, seed):
        self.history = []
        Initial.__init__(self, seed)


class Rebuilt(PlayerRoom):
    def host(self, u, name):
        if name in ("close", "recv", "send", "__errno_location"):
            return self.probe.system(name, u)
        return super().host(u, name)


def hooks(p, name):
    return [addr for addr, s in p.symbols if name(s)]


class Probe:
    def __init__(self, m, verbose=False, previous=False):
        self.m = m
        self.original = isinstance(m, Game)
        self.records = []
        self.verbose = verbose
        self.fd = FD
        self.args = 0
        self.joined = JOIN
        self.worker = m.alloc(48)
        self.err = m.alloc(4)
        # Supply EAGAIN through recv and __errno_location. Fabricating a Rust
        # error in peek would skip per-runtime error decoder initialization.
        m.wr(self.err, struct.pack("<I", 11))
        self.buf = b""
        self.out = b""
        self.code = []
        self.sites = {}
        self.ops = []
        if self.original:
            self.conn = m.managers[2]
            self.connect_pc = 0x518320
            self.tick_pc = 0x518240
            self.disconnect_pc = 0x516370
            self.worker_pc = 0x438880
            self.hook(0x439E80, self.spawn)
            self.hook(0x43AA80, self.join)
            for slot, fun in [
                (0x9BAFD0, self.connect),
                (0x9BAFD8, self.nonblocking),
                (0x9BDE00, lambda u: self.system("recv", u)),
                (0x9BDE08, lambda u: self.system("send", u)),
                (0x9BDD70, lambda u: self.system("__errno_location", u)),
                (0x9BA980, self.close),
            ]:
                self.hook(m.rq(slot), fun)
            for slot in [0x9BAFA0, 0x9BC400, 0x9BAFC0]:
                self.trace(m.rq(slot), self.stream_arg)
            self.trace(0x459690, self.forward)
            self.trace(0x3D86A0, self.read_event)
            self.trace(0x3D89E0, self.write_event)
            self.trace(0x3E2830, self.dispatch)
        else:
            m.probe = self
            [handler] = [
                n[1 : -len(">::forward_event")]
                for _, n in m.symbols
                if n.startswith("<gw2_rebuild::graphwar_client_connection_handler::")
                and n.endswith(">::forward_event")
            ]
            self.conn = m.registered_module(handler, m.client)
            self.connect_pc = m.pick("::GraphwarGameClient>::connect")
            self.tick_pc = m.pick("::GraphwarGameClient>::tick")
            self.disconnect_pc = m.pick("::GraphwarGameClient>::disconnect")
            [self.worker_pc] = hooks(
                m,
                lambda s: s.startswith(
                    "std::sys::backtrace::__rust_begin_short_backtrace::<<"
                    + handler
                    + (">::connect_thread::" if previous else ">::connect::")
                ),
            )
            # spawn_unchecked may be inlined. Let the player build its own
            # closure, packet and join handle up to the OS thread boundary.
            minimum = m.one("std::thread::lifecycle::spawn_unchecked::{closure#0}::MIN")
            m.wr(minimum, struct.pack("<Q", 2**21 + 1))
            self.thread = m.alloc(64)
            m.wr(self.thread, struct.pack("<QQ", 1, 1))
            self.hook(m.one("<std::thread::id::ThreadId>::new"), lambda _: 9)
            self.hook(m.one("<std::thread::thread::Thread>::new"), lambda _: self.thread)
            self.hook(
                m.one("std::thread::spawnhook::run_spawn_hooks"),
                lambda u: m.wr(u.reg_read(DI), bytes(32)),
            )
            self.hook(m.one("<std::sys::thread::unix::Thread>::new"), self.create_thread)
            for addr in m.sites("<std::thread::lifecycle::JoinInner<()>>::join"):
                self.hook(addr, self.join)
            stream = "<std::net::tcp::TcpStream>::"
            self.hook(m.one(stream + "connect_timeout"), self.connect)
            self.hook(m.one(stream + "set_nonblocking"), self.nonblocking)
            self.trace(m.one(stream + "peek"), self.stream_arg)
            self.rust_196 = rustc_196(m.binary_file)
            read, write = ("std::io", "std::io") if self.rust_196 else ("alloc::io::read", "core::io::write")
            self.trace(m.one(f"<{TCP} as {read}::Read>::read"), self.stream_arg)
            self.trace(m.one(f"<{TCP} as {write}::Write>::write"), self.stream_arg)
            self.trace(m.one("<" + handler + ">::forward_event"), self.forward)
            buffer = f"gw2_rebuild::{BUFFER}"
            self.stream_type = f"{buffer}<{TCP}>" if previous else TCP
            for name, callback in [("read_event", self.read_event), ("write_event", self.write_event)]:
                if previous:
                    pc = m.one(f"<{self.stream_type}>::{name}")
                else:
                    pc = m.pick(f"::GraphwarStreamBuffer>::{name}::<{TCP}>")
                self.trace(pc, callback)
            self.trace(m.remote, self.dispatch)
        modules = m.modules if self.original else m.rq(m.modules)
        [vt] = [
            m.rq(slot + 24)
            for slot in LinuxOracle.buckets(m, modules + 24, 32)
            if m.rq(slot + 16) == self.conn - 24
        ]
        # Drop uses the actual registry vtable, including the RefCell prefix.
        self.drop = m.rq(vt)
        check(m.rq(vt + 8) == 120 and self.drop and m.rq(self.conn - 24) == 1, "handler vtable")
        self.sites["drop"] = hex(self.drop)
        self.stream = m.rq(self.conn + 48)
        self.state = m.rq(self.conn + 72)
        if not self.original:
            drop = "drop_in_place" if self.rust_196 else "drop_glue"
            check(self.drop == m.one(DROP.format(drop, handler)), "handler drop")
            self.final_slots = []

            def release(u):
                self.final_slots.append(u.reg_read(DI) - self.conn)

            self.trace(m.one(RAW_DROP.format(self.stream_type)), release)
        check(m.u32(self.stream + 24) == NONE, "initial stream")
        self.fields = {
            self.stream: ("stream_refs", 8),
            self.state: ("state_refs", 8),
            self.stream + 16: ("stream_lock", 4),
            self.state + 16: ("state_lock", 4),
            self.stream + 24: ("fd", 4),
            self.state + 21: ("state", 1),
            self.conn + 104: ("latched", 1),
        }
        for a in self.fields:
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=a, end=a)
        m.uc.ctl_flush_tb()

    def hook(self, pc, fun):
        m = self.m
        if self.original:
            m.imports.pop(pc, None)
            m.hook(pc, fun)
        else:
            m.hooks[pc] = fun
            m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)

    def trace(self, pc, fn):
        self.sites.setdefault(fn.__name__, []).append(hex(pc))
        self.m.uc.hook_add(UC_HOOK_CODE, lambda u, p, n, _: fn(u), begin=pc, end=pc)

    def store(self, u, access, p, n, v, _):
        name, sz = self.fields[p]
        check(n == sz, (name, n, sz))
        if v == int.from_bytes(self.m.rd(p, n), "little"):
            return
        self.op(u, name, v)

    def op(self, u, *entry):
        self.ops.append(entry)
        self.code.append(
            (
                hex(u.reg_read(IP))
                if entry[0] not in ("close", "peek", "read", "write")
                else "ret@" + hex(self.m.rq(u.reg_read(SP))),
                *entry,
            )
        )

    def spawn(self, u):
        m = self.m
        self.capture(m.rq(u.reg_read(SP) + 8))
        m.wr(u.reg_read(DI), JOIN)
        self.op(u, "spawn")
        return u.reg_read(DI)

    def create_thread(self, u):
        m = self.m
        start = u.reg_read(SI)
        thread, closure, vt = struct.unpack("<3Q", m.rd(start, 24))
        check(u.reg_read(DI) == 2**21 and thread == self.thread and m.rq(thread) == 2, "thread start")
        check(m.rq(vt + 8) == 88 and m.rq(vt + 16) == 8, "closure layout")
        # The same 88-byte closure has the result packet before the
        # 48-byte worker environment in 1.96 and after it in 1.99.
        worker_offset, packet_offset = (40, 32) if self.rust_196 else (32, 80)
        self.capture(closure + worker_offset)
        packet = m.rq(closure + packet_offset)
        check(m.rq(packet) == 2, "thread result packet")
        self.joined = struct.pack("<QQQ", thread, packet, 77)
        self.op(u, "spawn")
        u.reg_write(DX, 77)
        return 0

    def capture(self, env):
        m = self.m
        check(m.rd(env, 32) == m.rd(self.conn + 8, 32), "env addr")
        check((m.rq(env + 32), m.rq(env + 40)) == (self.stream, self.state), "env refs")
        m.wr(self.worker, m.rd(env, 48))

    def join(self, u):
        check(self.m.rd(u.reg_read(DI), 24) == self.joined, "join handle")
        check(self.m.rq(self.conn + 80) == 0 and self.m.rd(self.conn + 104, 1) == b"\1", "join moved")
        self.op(u, "join")
        return 0

    def connect(self, u):
        check(u.reg_read(SI) == self.worker and (u.reg_read(DX), u.reg_read(CX)) == (30, 0), "timeout")
        self.m.wr(u.reg_read(DI), struct.pack("<IIQ", 0, self.fd, 0))
        self.op(u, "connect")
        return u.reg_read(DI)

    def nonblocking(self, u):
        check(self.m.u32(u.reg_read(DI)) == self.fd and u.reg_read(SI) == 1, "nonblocking")
        self.op(u, "nonblocking")
        return 0

    def held(self, ptr):
        m = self.m
        check(m.u32(self.stream + 16) == 1 and m.u32(self.state + 16) == 0, "mutex")
        check(ptr == self.stream + 24, ("stream pointer", hex(ptr), hex(self.stream + 24)))
        check(m.u32(ptr) == self.fd, "fd")

    def stream_arg(self, u):
        self.held(u.reg_read(DI))
        self.args += 1

    def system(self, name, u):
        if name == "__errno_location":
            return self.err
        if name == "close":
            return self.close(u)
        fd, b, n, flags = (u.reg_read(x) for x in (DI, SI, DX, CX))
        check(fd == self.fd and self.args == 1, "raw fd or missing TcpStream call")
        self.args = 0
        kind = {("recv", 2): "peek", ("recv", 0): "read", ("send", 0x4000): "write"}[name, flags]
        self.held(self.stream + 24)
        if kind == "write":
            k = min(n, 17)
            self.out += self.m.rd(b, k)
        elif not self.buf:
            self.op(u, kind, n, "pending")
            return (1 << 64) - 1
        else:
            k = min(len(self.buf), n if kind == "peek" else min(n, 9))
            self.m.wr(b, self.buf[:k])
            if kind == "read":
                self.buf = self.buf[k:]
        self.op(u, kind, n, k)
        return k

    def close(self, u):
        check(u.reg_read(DI) == self.fd and self.m.u32(self.stream + 24) == self.fd, "close")
        check(self.m.u32(self.state + 16) == 0, "close under state lock")
        self.op(u, "close", self.m.rq(self.stream), self.m.u32(self.stream + 16))
        return 0

    def forward(self, u):
        check(u.reg_read(DI) == self.conn and self.m.u32(self.stream + 16) == 0, "forward receiver")
        check(self.m.rq(self.conn - 8) == (1 << 64) - 1, "forward borrow")
        self.op(u, "forward", self.m.rq(u.reg_read(SI)) - HIGH)

    def read_event(self, u):
        self.held(u.reg_read(SI))
        self.op(u, "read_event")

    def write_event(self, u):
        self.held(u.reg_read(DI))
        self.op(u, "write_event", self.m.rq(u.reg_read(SI)) - HIGH)

    def dispatch(self, u):
        self.held(self.stream + 24)
        check(self.m.rq(self.conn - 8) == (1 << 64) - 1, "dispatch borrow")
        self.op(u, "dispatch", self.m.rq(u.reg_read(DI)) - HIGH)

    def step(self, op, add=b""):
        m = self.m
        self.buf += add
        self.ops = []
        self.out = b""
        self.code = []
        # Enter the game client's connect in both builds. Subsequent
        # actions use actual game-client methods and queue subscribers.
        if op == "start":
            m.invoke(self.connect_pc, m.client)
        elif op == "worker":
            m.invoke(self.worker_pc, self.worker)
        elif op == "disconnect":
            m.invoke(self.disconnect_pc, m.client)
        else:
            m.invoke(self.tick_pc, m.client)
            m.step()
        check(m.u32(self.stream + 16) == m.u32(self.state + 16) == 0, "locks leaked")
        check(self.args == 0 and not self.buf, "pending frame")
        if self.verbose:
            print(op, self.code, self.out)
        self.records.append((op, self.ops, self.out))

    def run(self, live):
        if self.verbose:
            print("sites", self.sites)
        self.step("start")
        self.step("worker")
        self.step("handshake")
        self.step(
            "reply",
            frame("NewConnection", connection_id=92) + frame("GameStateInfo", game_state="Setup"),
        )
        self.step("idle")
        check(self.m.u32(self.conn) == 1 and self.m.u32(self.conn + 4) == 92, "connected id")
        if not live:
            self.step("disconnect")
            self.step("disconnect")
        # Model just the last Rc release, then use the actual RefCell vtable.
        # No other manager is called after the handler's destruction.
        check(self.m.rq(self.conn - 24) == 1 and self.m.rq(self.conn - 8) == 0, "last handler reference")
        self.code = []
        self.ops = []
        self.m.wr(self.conn - 24, bytes(8))
        self.m.invoke(self.drop, self.conn - 8)
        if not self.original:
            check(self.final_slots == [48], ("last Arc slot", self.stream_type, self.final_slots))
        if self.verbose:
            print("drop", self.code)
        self.records.append(("drop", self.ops, b""))
        return self.records, self.m.history


def verify(rows, live):
    check(
        [out for _, _, out in rows if out]
        == [
            frame("NewConnectionRequest", major_version="2.0", minor_version="60"),
            frame("TickRequest") + frame("NewPlayerRequest", connection_id=92),
        ]
        + ([] if live else [frame("ConnectionRemoved", connection_id=92, reason=None)]),
        "serialized frames",
    )
    check(
        rows[0][1]
        == [
            ("state_lock", 1),
            ("state", 1),
            ("state_lock", 0),
            ("stream_refs", 2),
            ("state_refs", 2),
            ("spawn",),
        ],
        "spawn",
    )
    check(
        rows[1][1]
        == [
            ("connect",),
            ("nonblocking",),
            ("stream_lock", 1),
            ("fd", FD),
            ("stream_lock", 0),
            ("state_lock", 1),
            ("state", 2),
            ("state_lock", 0),
            ("stream_refs", 1),
            ("state_refs", 1),
        ],
        "worker order",
    )

    def events(i):
        return [r for r in rows[i][1] if r[0] not in ("peek", "read", "write")]

    def write(tag):
        return [("stream_lock", 1), ("write_event", tag), ("stream_lock", 0)]

    check(
        events(2)
        == [
            ("state_lock", 1),
            ("state_lock", 0),
            ("latched", 1),
            ("join",),
            ("stream_lock", 1),
            ("read_event",),
            ("stream_lock", 0),
            ("forward", 4),
        ]
        + write(4),
        "handshake",
    )
    check(
        events(3)
        == [
            ("stream_lock", 1),
            ("read_event",),
            ("dispatch", 5),
            ("read_event",),
            ("dispatch", 30),
            ("read_event",),
            ("stream_lock", 0),
            ("forward", 1),
        ]
        + write(1)
        + [("forward", 8)]
        + write(8),
        "dispatch",
    )
    check(
        rows[4][1] == [("stream_lock", 1), ("read_event",), ("peek", 2, "pending"), ("stream_lock", 0)],
        "idle",
    )
    if not live:
        check(
            events(5)
            == write(6)
            + [
                ("stream_lock", 1),
                ("close", 1, 1),
                ("fd", NONE),
                ("stream_lock", 0),
                ("state_lock", 1),
                ("state", 0),
                ("state_lock", 0),
            ],
            "disconnect",
        )
        check(
            events(6)
            == [("stream_lock", 1), ("stream_lock", 0)] * 2 + [("state_lock", 1), ("state_lock", 0)],
            "repeat",
        )
    check(
        events(-1) == [("stream_refs", 0)] + ([("close", 0, 0)] if live else []) + [("state_refs", 0)],
        "drop",
    )
    check(sum(entry[0] == "close" for _, ops, _ in rows for entry in ops) == 1, "close count")


class Retry(Probe):
    """Exercise two attempts on the same client without a real thread or socket."""

    def connect(self, u):
        result = super().connect(u)
        if self.fail:
            self.m.wr(result, struct.pack("<QQ", 1, AGAIN))
        return result

    def retry(self, disconnect):
        for failed in (True, False):
            self.fail = failed
            if not self.original and not failed:
                # The join stub only checks ownership. Give the second spawn
                # a fresh runtime Thread while keeping the client and its Arcs.
                self.thread = self.m.alloc(64)
                self.m.wr(self.thread, struct.pack("<QQ", 1, 1))
            self.step("start")
            check(self.m.rd(self.conn + 104, 1) == b"\0", "latch not cleared")
            self.step("worker")
            state = 3 if failed else 2
            check(self.m.rd(self.state + 21, 1) == bytes([state]), "worker result")
            self.step("first")
            check(
                self.ops.count(("join",)) == 1 and self.m.rd(self.conn + 104, 1) == b"\1",
                "first tick",
            )
            self.step("second")
            check(("join",) not in self.ops and not self.out, "second tick")
            if not failed or disconnect:
                self.step("disconnect")
                check(self.m.rd(self.state + 21, 1) == b"\0", "disconnect result")
        verify_retry(self.records, self.m.history)
        return self.records, self.m.history


def verify_retry(rows, history):
    request = frame("NewConnectionRequest", major_version="2.0", minor_version="60")
    check([out for _, _, out in rows if out] == [request], "handshake count or bytes")
    first = [out for op, _, out in rows if op == "first"]
    check(first == [b"", request], "handshake timing")
    check(
        history == [
            [frame("GameStateInfo", game_state="Connecting")[2:]],
            [frame("Tick", current_tick=1)[2:], frame("GameStateInfo", game_state="Disconnected")[2:]],
            [frame("Tick", current_tick=2)[2:]],
            [frame("Tick", current_tick=3)[2:], request[2:]],
            [frame("Tick", current_tick=4)[2:]],
        ],
        "retry history",
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--player", type=Path)
    ap.add_argument("--previous", type=Path, help="Optimized build with a StreamBuffer wrapper")
    ap.add_argument("--trace", action="store_true")
    ap.add_argument("--check", action="store_true", help="Run both cases (default)")
    ap.add_argument("--retry", action="store_true", help="Also check reusing a client after failure")
    args = ap.parse_args()
    for live in (False, True):
        old, history = Probe(Game(77), args.trace).run(live)
        verify(old, live)
        gc.collect()
        for p, previous in [(args.player, False), (args.previous, True)]:
            if not p:
                continue
            rows, events = Probe(Rebuilt(p, 77), args.trace, previous).run(live)
            check(events == history, "delivered events")
            check(old == rows, [(a, b) for a, b in zip(old, rows, strict=True) if a != b])
            gc.collect()
        operations = [x[0] for _, steps, _ in old for x in steps]
        print(
            sum(map(len, history)),
            "delivered events",
            "live drop" if live else "disconnect twice then drop",
            len(operations),
            "changes and calls",
            sum(len(w) for _, _, w in old),
            "outbound bytes",
            operations.count("read_event"),
            "reads",
            operations.count("write_event"),
            "writes",
            operations.count("close"),
            "close",
        )

    if args.retry:
        for disconnect in (False, True):
            expected = Retry(Game(77), args.trace).retry(disconnect)
            gc.collect()
            for p, previous in [(args.player, False), (args.previous, True)]:
                if p:
                    actual = Retry(Rebuilt(p, 77), args.trace, previous).retry(disconnect)
                    check(actual == expected, "retry operations, history or frame")
                    gc.collect()
            print("retry after disconnect" if disconnect else "direct retry", "one handshake on tick 3")

if __name__ == "__main__":
    main()
