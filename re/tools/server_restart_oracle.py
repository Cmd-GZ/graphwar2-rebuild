#!/usr/bin/env python3
"""Exercise restarts and the local server control loop in the supplied 2.0.60 ELFs.

Run the same host instance five times on Linux and Android. Spawn and join are
scripted, including one failed join. On Linux, also execute real worker closures
with an in-memory listener and clock. No OS threads or sockets are created by
the game. The empty and disconnected cases stop at a probe boundary.
"""
from pathlib import Path
import struct

from unicorn.arm64_const import UC_ARM64_REG_X1, UC_ARM64_REG_PC
from unicorn.x86_const import UC_X86_REG_RAX as AX, UC_X86_REG_R8 as R8

from linux_oracle import LinuxOracle, _require as check, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, MAGIC
from server_lifetime_oracle import DI, SI, DX, SP, EMPTY, Server, Worker

OUT = Path(__file__).resolve().parents[1] / "fixtures/server_restart_truth.jsonl"


def write_site(e):
    return next(p for p, name in e.imports.items() if name == "write")


def capture_stdout(e, site):
    """Let Rust format and print. Record the bytes only at the write syscall."""
    output = bytearray()
    e.hook_funcs.pop(0x906630)
    e.imports.pop(site, None)

    def write(u):
        check(u.reg_read(DI) == 1, "Rust log did not go to stdout")
        n = u.reg_read(DX)
        output.extend(e.rd(u.reg_read(SI), n))
        return n

    e.hook(site, write)
    return output


class Host(Server):
    fail_join = False

    def spawn(self):
        super().spawn()
        # The parent is still inside Builder::spawn. Check both halves of
        # all three channels before returning the synthetic JoinHandle.
        self.check_capture()
        check(self.e.rd(self.slot + 116, 2) == bytes(2), "old port still cached at spawn")

    def join(self):
        result = super().join()
        if self.fail_join:
            # Err(Box<dyn Any + Send>) with a zero-size, no-drop payload.
            vtable = self.e.alloc(24)
            self.e.wr(vtable, struct.pack("<3Q", 0, 0, 1))
            self.uc.reg_write(UC_ARM64_REG_X1 if self.arm else DX, vtable)
            return 1
        return result


def restart(e):
    s = Host(e)
    if s.arm:
        e.call(0x482cc4, (0, 0, 0), sret=s.slot, max_steps=100_000)
        check(e.uc.reg_read(UC_ARM64_REG_PC) == MAGIC, "Android server constructor")
        out = None
    else:
        e.invoke(0x44f560, s.slot, 0, 0, 0)
        out = capture_stdout(e, write_site(e))
    trials = []
    for report, fail in ((65001, False), ("端口冲突", False), (65002, False),
                                (None, False), (0, True)):
        s.fail_join = fail
        # Direct start/stop: the backend wrappers would replace the whole slot.
        e.invoke(0x483090 if s.arm else 0x44f990, s.slot)
        start = s.snapshot()["cached"]
        if report is None:
            e.invoke(0x4359b0 if s.arm else 0x402dc0, s.captured[-1])
        else:
            check(s.report(report) == EMPTY + 1, "port send")
        readings = [s.port(), s.port()]
        e.invoke(0x482e74 if s.arm else 0x44f750, s.slot)
        after = s.snapshot()
        command = s.read()
        check(start is None and command == "stop" and not after["thread"], s.steps)
        check(readings == [after["cached"]] * 2, readings)
        trials.append(dict(report=report, fail_join=s.fail_join, start=start, readings=readings,
                           command=command, stopped=after["cached"]))
    return dict(case="restart", trials=trials, calls=s.steps), out


# Linux call sites. A "release" site records the decrement itself, including
# the common non-final Arc path which skips the call to drop_slow.
SITES = {
    0x450233: "event_handler", 0x450273: "modules", 0x45034e: "tick", 0x4503aa: "ban",
    0x4505ad: "bind", 0x4506a4: "bind", 0x450737: "local_addr", 0x4507e3: "nonblocking",
    0x451a99: "port_ok", 0x4529c2: "release_state", 0x4529db: "release_info",
    0x452a1c: "port_error", 0x4524da: "time_to_tick", 0x4524f0: "sleep",
    0x45271a: "print", 0x45278e: "remove_players", 0x45279b: "process_events",
    0x4527bb: "drop_outbound", 0x452a43: "drop_outbound",
    0x4527ca: "drop_inbound", 0x452a50: "drop_inbound",
    0x4527d7: "drop_data", 0x452a5d: "drop_port",
}


class Boundary(Exception):
    """Stop before the fourth idle poll or before a panic unwinds."""


class Trace(Worker):
    def start_thread(self):
        self.sink = write_site(self)
        super().start_thread()
        # The generic event-bus probe supplies a separate cell. Make its three
        # extra key draws share the worker's seeded RandomState TLS instead.
        self.hook(0x45e360, self.hook_funcs[0x3e6260])

    def observe(self, u, pc):
        if pc == 0x451c95:
            if len(self.sleeps) == 3:
                raise Boundary
            return
        if pc == 0x451c9a:
            p = u.reg_read(SP) + 0xe8
            if self.rq(p) == EMPTY:
                tag = self.rd(p + 8, 1)[0]
                self.events.append(("empty", "disconnected")[tag])
            else:
                self.events.append(self.life.string(p))
            return
        if pc == 0x925430:
            loc = u.reg_read(R8)
            line, col = struct.unpack("<II", self.rd(loc + 16, 8))
            self.panic = dict(message=self.rd(u.reg_read(DI), u.reg_read(SI)).decode(),
                              file=self.rd(self.rq(loc), self.rq(loc + 8)).decode(), line=line, column=col)
            raise Boundary
        if pc == 0x450233:
            self.keys = u.reg_read(AX)
            self.first = self.rq(self.keys)
        name = SITES[pc]
        self.events.append(name)
        if name in ("bind", "local_addr", "nonblocking", "port_ok", "port_error"):
            self.maps[name] = self.rq(self.keys) - self.first
        if name == "sleep":
            check(u.reg_read(DI) == 0, "unexpected whole seconds")
            self.sleeps.append(u.reg_read(SI))
        if name in ("bind", "port_ok", "port_error", "release_state", "release_info",
                    "drop_outbound", "drop_inbound", "drop_data", "drop_port"):
            self.refs[name] = [self.rq(self.rq(self.life.slot + off)) for off in (72, 80)]

    def fail_addr(self, u):
        self.wr(u.reg_read(DI), struct.pack("<QQ", 2, (5 << 32) | 2))
        return u.reg_read(DI)

    def execute(self, case):
        self.occupied = case == "occupied"
        self.life = s = Server(self)
        out = capture_stdout(self, self.sink)
        self.events, self.maps, self.sleeps, self.refs = [], {}, [], {}
        self.panic = None
        s.start(None if case == "stop" else 9876)
        s.check_capture()
        if case in ("stop", "queued_stop"):
            s.setup("stop")
        if case in ("disconnected", "queued_stop"):
            self.invoke(0x402820, s.slot)  # drop the last sender, including its channel count
            self.wq(s.slot, 3)
        if case == "address_error":
            self.hook(self.rq(0x9bbcd8), self.fail_addr)
        if case == "nonblocking_error":
            self.hook(self.rq(0x9bbce0), lambda _: (5 << 32) | 2)
        for pc in (*SITES, 0x451c95, 0x451c9a, 0x925430):
            self.trace(pc, self.observe)
        try:
            self.invoke_sparse(0x438830, s.captured[-1], timeout_us=5_000_000)
            exit_path = "returned"
        except Boundary:
            exit_path = "panic" if self.panic else "bounded"
        check(self.events[:5] == ["event_handler", "modules", "tick", "ban", "bind"], self.events)
        check(self.maps["bind"] == 5, self.maps)
        if case in ("address_error", "nonblocking_error"):
            check(exit_path == "panic", case)
        elif case in ("disconnected", "empty"):
            check(exit_path == "bounded" and self.events.count(case) == 3, self.events)
        else:
            check(exit_path == "returned" and self.refs["drop_port"] == [1, 1], self.refs)
        readings = [] if self.panic else [s.port(), s.port()]
        return dict(case=case, exit=exit_path, bind=self.binds, events=self.events, maps=self.maps,
                    refs=self.refs, sleeps_ns=self.sleeps, readings=readings, panic=self.panic,
                    stdout=out.decode().splitlines(keepends=True))


def local_connect():
    """Exercise the caller as well as the one-shot port receive."""
    e = LinuxOracle()
    s = Server(e)
    out = capture_stdout(e, write_site(e))
    calls = []

    def connect():
        before = len(out)
        e.invoke(0x515590, s.backend)
        calls.append(out[before:].count(b"\n"))

    connect()  # no server
    for report in ("端口冲突", None):
        s.start()
        if report is None:
            e.invoke(0x402dc0, s.captured[-1])
        else:
            check(s.report(report) == EMPTY + 1, "port send")
        connect()
        connect()  # the port receiver has already been consumed
        s.stop()
        connect()
    check(calls == [0, 2, 1, 0, 2, 1, 0], calls)
    return dict(case="local_connect", lines_per_call=calls, stdout=out.decode().splitlines(keepends=True))


def rows():
    host, out = restart(LinuxOracle())
    arm, _ = restart(AndroidOracle())
    check(host == arm, "Linux/Android restart mismatch")
    yield dict(host, stdout=out.decode().splitlines(keepends=True))
    yield local_connect()
    for case in ("stop", "queued_stop", "occupied", "empty", "disconnected",
                 "address_error", "nonblocking_error"):
        yield Trace().execute(case)


if __name__ == "__main__":
    write = fixture_mode(__doc__)
    jsonl(OUT, list(rows()), write)
