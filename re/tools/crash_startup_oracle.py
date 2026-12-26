#!/usr/bin/env python3
"""Replay the Linux 2.0.60 crash-report startup path with synthetic input.

Run INode::init and copy its two SocketAddr slots into a fresh emulated image
for INode::ready. Use the original panic installer, reader, Rust spawn and
vtable shim, worker, write_all and file truncator. Only run the shim after the
main thread reaches its ready log. This schedule is a test input.

The OS thread, FileAccess, HTTP, connect, send, open64, close, clock, signals
and console are all memory stubs. No user files, live sockets or real crash
reports are involved. A simulated spawn failure stops at the panic boundary.
"""
from pathlib import Path
import struct

from unicorn.x86_const import UC_X86_REG_R8 as R8

from crash_report_oracle import CrashReport, DI, SI, DX, CX
from linux_oracle import _require as check, fixture_mode, jsonl
from panic_hook_oracle import Trace
from root_init_oracle import Root, INIT

OUT = Path(__file__).resolve().parents[1] / "fixtures/crash_startup_truth.jsonl"
LOG = "user://crash_log.txt"
PATH = "/synthetic/例子.txt"
V4 = "--crash-report-address=192.0.2.44:8081"
BROKER = "--broker-address=198.51.100.22:3030"
DATA = "  synthetic 错误\t\n"
DIRECTORY = " \t192.0.2.123:42970\n"
READY = "[2026-01-01 00:00:00.123 UTC] src/graphwar_root_node.rs:1302 - Root node ready"


def init_slots(args):
    vm = Root(["--", *args], None, {})
    root, base = vm.alloc(0x1720), vm.alloc(24)
    vm.wr(base, struct.pack("<3Q", 31, 32, 33))
    check(vm.invoke_sparse(INIT, root, base) == root, "init")
    config = vm.row["config"]
    for key, offset in (("broker_address", 0x15e0), ("crash_report_address", 0x1600)):
        check(vm.socket(vm.u16(root + offset), root + offset + 2) == config[key], key)
    return vm.rd(root + 0x15e0, 64), config["crash_report_address"], vm.row["logs"]


class Boundary(Exception):
    """Stop before the rest of the UI or before unwinding."""


class Startup(CrashReport):
    def __init__(self, name, *, args=(), text=DATA, body=DIRECTORY, error=None, writes=(), append=False):
        super().__init__()
        self.root = self.alloc(0x1720)
        slots, override, logs = init_slots(args)
        self.wr(self.root + 0x15e0, slots)
        logger = self.alloc(184)
        self.wq(self.root + 0x16b0, logger)
        self.wr(logger, struct.pack("<6Q", 2, 1, 0, 0, 8, 0))
        self.events = []
        self.row = dict(case=name, args=args, override=override, init_logs=logs,
                        text=text, body=body, path=PATH, calls=self.events,
                        attempts=[], stdout=[])
        if error:
            self.row["error"] = error
        self.contents = text
        self.script = iter(writes)
        self.wire = bytearray()
        self.append = append
        self.errno = self.alloc(8)
        self.job = None

        # Reuse the two Godot facades only for their respective phases.
        self.report_hooks = {pc: self.hook_funcs[pc] for pc in (0x39f290, self.rq(0x9ba8e8))}
        self.installer = Trace(self)
        self.installer.path = PATH
        self.panic_write = self.hook_funcs.pop(self.rq(0x9bc058))
        for pc in (0x439850, self.rq(0x9bab48), 0x45d390, self.rq(0x9ba768), self.rq(0x9ba770)):
            self.hook_funcs.pop(pc)

        # Restore real Rust code above OS boundaries, including thread detachment.
        self.hook(self.rq(0x9bb988), self.schedule)
        for pc, sym in list(self.imports.items()):
            if sym in ("signal", "getenv", "pthread_detach", "write", "send", "open64",
                       "__errno_location", "__cxa_thread_atexit_impl"):
                del self.imports[pc]
                self.hook(pc, lambda u, name=sym: self.external(u, name))
        self.hook(self.rq(0x9ba980), self.close_fd)
        self.trace(0x4c5fa0, self.before_sender)
        self.trace(0x3a2f78, self.ready_log)
        self.trace(0x925430, self.panic)
        self.trace(0x439850, lambda *_: self.events.append("spawn"))
        self.trace(0x43ae20, lambda *_: self.events.append("shim"))
        self.trace(0x438220, self.worker_entry)
        self.trace(0x4c5e60, lambda *_: self.events.append("clear"))
        self.trace(0x90b440, self.clear_start)

    def before_sender(self, u, _):
        self.hook_funcs.update(self.report_hooks)
        check(self.installer.events == ["path", "os", "take", "set"], self.installer.events)
        check([self.installer.text(p) for p in self.installer.locks] == [PATH, "Synthetic OS"], "hook slots")
        check(self.rd(u.reg_read(DI), 32) == self.rd(self.root + 0x1600, 32), "ready address")
        self.events.extend(self.installer.events)
        self.events.append("sender")

    def ready_log(self, *_):
        logger = self.rq(self.root + 0x16b0)
        check(self.rq(logger + 40) == 1, "first logger entry")
        check(self.installer.text(self.rq(logger + 32)) == READY, "ready log")
        self.events.append("ready_log")
        raise Boundary

    def panic(self, u, _):
        # Stop at unwrap_failed. Do not infer what unwinding would write.
        loc = u.reg_read(R8)
        source = self.rd(self.rq(loc), self.rq(loc + 8)).decode()
        check(source.endswith("/library/std/src/thread/functions.rs"), source)
        message = self.rd(u.reg_read(DI), u.reg_read(SI)).decode()
        check(message == "failed to spawn thread", message)
        self.row["panic"] = [message, *struct.unpack("<II", self.rd(loc + 16, 8))]
        self.events.append("panic")
        raise Boundary

    def clear_start(self, u, _):
        if self.events[-1] == "clear":
            check(self.rd(u.reg_read(DI), u.reg_read(SI)).decode() == PATH, "truncate path")
            check(u.reg_read(CX) == 0, "truncate byte count")

    def schedule(self, u):
        self.events.append("thread_new")
        ptr = u.reg_read(SI)
        owner, job, vt = struct.unpack("<3Q", self.rd(ptr, 24))
        check(owner and vt == 0x955990 and self.rq(vt + 8) == 120, "thread start record")
        self.entry = self.rq(vt + 24)
        check(self.entry == 0x43ae20, "worker vtable")
        self.capture = self.rd(job + 40, 80)
        check(self.installer.text(job + 40) == self.row["text"], "captured text")
        check(self.installer.text(job + 64) == PATH, "captured path")
        check(self.capture[48:] == self.rd(self.root + 0x1600, 32), "captured address")
        if self.row.get("error") == "spawn":
            u.reg_write(DX, (13 << 32) | 2)
            return 1
        self.job = job
        u.reg_write(DX, 0x123)
        return 0

    def worker_entry(self, u, _):
        check(self.rd(u.reg_read(DI), 80) == self.capture, "worker argument")
        self.events.append("worker")

    def external(self, u, name):
        fd, p, n = (u.reg_read(reg) for reg in (DI, SI, DX))
        if name == "signal":
            check(p == 0x4b9490 and fd in (10, 12), "signal")
            self.events.append(f"signal{fd}")
        elif name == "getenv":
            check(self.rd(fd, 15) == b"RUST_MIN_STACK\0", "environment")
        elif name == "pthread_detach":
            check(fd == 0x123, "thread handle")
            self.events.append("detach")
        elif name == "__errno_location":
            return self.errno
        elif name == "write":
            check(fd == 1, "stdout")
            self.row["stdout"].append(self.rd(p, n).decode())
            self.events.append("print")
            return n
        elif name == "send":
            check(fd == 42 and u.reg_read(CX) == 0x4000, "socket/flags")
            raw = self.rd(p, n)
            check(raw == self.row["text"].encode()[len(self.wire):], "wrong unsent suffix")
            amount = next(self.script, n)
            check(amount <= n, "invalid short write input")
            self.row["attempts"].append([n, amount])
            self.events.append("send")
            if amount < 0:
                self.wq(self.errno, -amount)
                return -1
            self.wire.extend(raw[:amount])
            return amount
        elif name == "open64":
            check(self.rd(fd, len(PATH.encode()) + 1) == PATH.encode() + b"\0", "clear path")
            check((p, n) == (0x80241, 0o666), "O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC")
            self.events.append("open_truncate")
            if self.row.get("error") == "clear":
                self.wq(self.errno, 13)
                return -1
            self.contents = ""
            return 51
        else:
            check(name == "__cxa_thread_atexit_impl", name)
        return 0

    def close_fd(self, u):
        fd = u.reg_read(DI)
        check(fd in (42, 51), "descriptor")
        self.events.append("drop_socket" if fd == 42 else "close_file")
        return 0

    def run(self):
        try:
            self.invoke_sparse(0x3a2e10, self.root)
        except Boundary:
            pass
        check(self.row["file"] == LOG and self.row["mode"] == 1, "FileAccess")
        check(self.events[:2] == ["signal10", "signal12"], self.events)
        check(self.events[-1] == ("panic" if self.row.get("error") == "spawn" else "ready_log"), self.events)
        if self.append:
            # Force an intervening panic after capture but before the worker runs.
            self.hook(self.rq(0x9bc058), self.panic_write)
            calls, text = self.installer.fire("new synthetic error", self.contents, "synthetic")
            del self.hook_funcs[self.rq(0x9bc058)]
            check(calls == ["read", "write", "previous"] and text.startswith(self.contents), calls)
            self.contents = self.row["before_worker"] = text
            self.events.append("append")
        if self.job is not None:
            check(self.events.index("detach") < self.events.index("ready_log"), "detachment")
            self.invoke_sparse(self.entry, self.job)
        check(next(self.script, None) is None, "unconsumed write result")
        if "clear" in self.events:
            check(self.wire == self.row["text"].encode(), "truncate before a complete send")
            check(self.events[-1] == "drop_socket", "socket lifetime")
        if self.append:
            check(self.contents == (self.row["before_worker"] if "clear" not in self.events else ""),
                  "interleaved log")
        self.row.update(sent_hex=self.wire.hex(), remaining=self.contents)
        return self.row


def rows():
    cases = (
        ("absent", dict(text=None)),
        ("empty", dict(text="")),
        ("whitespace", dict(text="\u3000\r \n", args=[V4])),
        ("broker_only", dict(args=[BROKER])),
        ("both", dict(args=[BROKER, V4], text=" \x00a\n")),
        ("alias", dict(args=["--crash_report_address", "[fe80::1%8]:8082"])),
        ("invalid_override", dict(args=["--crash-report-address=off"])),
        ("invalid_cli", dict(args=[V4, "--server-port=65536"])),
        ("invalid_directory", dict(body=" 192.0.2.7 \n")),
        ("get_failed", dict(error="get")),
        ("text_failed", dict(error="text")),
        ("spawn_failed", dict(error="spawn")),
        ("connect_failed", dict(error="connect", args=[V4])),
        ("short_interrupted", dict(writes=[3, -4, 1])),
        ("short_denied", dict(writes=[3, -13])),
        ("write_zero", dict(writes=[0])),
        ("clear_failed", dict(error="clear")),
        ("append_then_success", dict(append=True, args=[V4])),
        ("append_then_failure", dict(append=True, args=[V4], writes=[3, -13])),
    )
    for name, options in cases:
        yield Startup(name, **options).run()


if __name__ == "__main__":
    write = fixture_mode(__doc__)
    jsonl(OUT, list(rows()), write)
