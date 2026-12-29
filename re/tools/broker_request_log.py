#!/usr/bin/env python3
"""Run the Linux room-list client with real decoding and nested formatting.

Script recv, clock_gettime and close as in broker_tick_return. Redirect _print
to the same image's format_inner, retaining the output instead of using stdout.
--previous checks the old borrowed-error shape, never accepts it as a match.
"""

import argparse
import hashlib
import json
from pathlib import Path

from broker_tick_return import DI, DX, ROOT, SI, Poll, check, info, x86_const
from unicorn import UC_HOOK_MEM_WRITE

PREFIX = b"Failed to read tcp_stream. "
SITE = b"] src/server_broker_request_connection.rs:100 - "
STAMP = b"[1970-01-12 13:46:40.123456789 UTC"
ERRORS = (b"Connection Lost", b"Message too large")


class Logs(Poll):
    def __init__(self, path, borrowed=False):
        self.borrowed = borrowed
        self.steps = []
        super().__init__(path, backend_call=path is not None, inline_events=path is not None)

    def install_logging(self, clock, printer):
        self.fmt = self.rq(0x9BA718) if self.ref else self.one("alloc::fmt::format::format_inner")
        if self.ref:
            check((clock, self.fmt, printer) == (0x74B510, 0x91DED0, 0x906630), "logging GOT")
        self.output = self.alloc(24)
        self.trace(clock, self.clock)
        self.trace(self.fmt, self.formatting)
        self.trace(printer, self.print_line)

    def drain(self, u):
        super().drain(u)
        self.watch = self.uc.hook_add(UC_HOOK_MEM_WRITE, self.publish, begin=self.batch, end=self.batch + 7)

    def lock_change(self, uc, op, p, size, value, user):
        super().lock_change(uc, op, p, size, value, user)
        if value == 0 and len(self.locks) == 2 and self.batch:
            self.uc.hook_del(self.watch)

    def publish(self, uc, op, p, size, value, user):
        absent = 1 << 63 if self.legacy else (1 << 64) - 1
        if p == self.batch and size == 8 and value & ((1 << 64) - 1) == absent:
            check(self.steps[-1:] == ["render"], "premature failure")
            released = [q for q in self.frees[self.mark :] if q in self.at_print]
            check(released == self.drops[: 0 if self.borrowed else 1], "failure publication order")
            self.steps.append("none")

    def clock(self, u):
        self.steps.append("clock")
        self.instant = u.reg_read(DI)
        self.live = set(self.blocks)
        self.initial_frees = len(self.frees)

    def formatting(self, u):
        if u.reg_read(DI) == self.output:
            self.steps.append("render")
            return
        self.steps.append("format")
        check(set(self.blocks) == self.live, "allocation before format")
        check(self.rd(u.reg_read(SI), 30) == b"\x1b" + PREFIX + b"\xc0\0", "error template")
        self.err_arg = self.rq(u.reg_read(DX))

    def string(self, obj, data, capacity=None):
        size, ptr, n = (self.rq(obj + i) for i in (0, 8, 16))
        check(n <= size and size == (len(data) if capacity is None else capacity), ("capacity", size))
        check(
            self.blocks.get(ptr) == (size, 1) and n == len(data) and self.rd(ptr, n) == data,
            ("owned bytes", data),
        )
        return ptr

    def print_line(self, u):
        check(self.locked() and self.connected(), "print after disconnect")
        self.steps.append("print")
        fmt, args = u.reg_read(DI), u.reg_read(SI)
        text = SITE + (PREFIX if self.borrowed else b"")
        template = b"\x01[\xc0" + bytes([len(text)]) + text + b"\xc0\x01\n\0"
        check(self.rd(fmt, len(template)) == template, "outer template")
        check(self.rq(args) == self.instant, "UTC argument")
        if self.ref:
            check((self.rq(args + 8), self.rq(args + 24)) == (0x4DC3F0, 0x3D0C60), "display slots")
        second = self.rq(args + 16)
        self.drops = []
        if self.borrowed:
            self.err_arg = second
        else:
            self.drops.append(self.string(second, PREFIX + self.message, 54))
        check(len(self.frees) == self.initial_frees, "allocation discarded before print")
        check(set(self.blocks) - self.live == set(self.drops), "message ownership")

        # Follow the custom error and its boxed String, not just equal allocation sizes.
        error = self.rq(self.err_arg) - 1
        check(self.blocks.get(error) == (24 if self.legacy else 40, 8), "error layout")
        boxed = self.rq(error)
        check(self.blocks.get(boxed) == (24, 8), "boxed string")
        self.drops.extend((self.string(boxed, self.message), boxed, error))
        if self.names:
            capacity = 4 if len(self.names) <= 4 else 8
            vectors = [p for p, shape in self.blocks.items() if shape == (72 * capacity, 8)]
            check(len(vectors) == 1, "event vector")
            vector = vectors[0]
            for i, name in enumerate(self.names):
                self.drops.append(self.string(vector + 72 * i, name.encode()))
            self.drops.append(vector)
        self.at_print = set(self.blocks)
        self.mark = len(self.frees)

        # Keep the caller's return address and use a separate String return slot.
        for reg, val in ((DI, self.output), (SI, fmt), (DX, args), (x86_const.UC_X86_REG_RIP, self.fmt)):
            u.reg_write(reg, val)

    def host(self, u, name):
        if name == "close":
            self.steps.append("close")
            # Ignore new scratch allocations made only by the synthetic output sink.
            released = [p for p in self.frees[self.mark :] if p in self.at_print]
            check(released == self.drops, "message/error/payload/Vec destruction")
        return super().host(u, name)

    def failure(self, count, message):
        self.steps.clear()
        self.connect()
        self.names = [f"room-{i}" for i in range(count)]
        self.message = message
        frames = [info(n) for n in self.names]
        # A rejected oversized frame is never consumed.
        eof = message == ERRORS[0]
        if not eof:
            frames.append("a" * 4097)
        self.run(
            dict(
                case=message.decode(),
                frames=frames,
                eof=eof,
                remaining=0 if eof else 4099,
                peeks=count + 1,
                drained=None,
                unexpected=False,
                rooms=[],
                closed=True,
                connected=False,
            )
        )
        check(
            self.steps
            == ["clock"] + ([] if self.borrowed else ["format"]) + ["print", "render", "none", "close"],
            self.steps,
        )
        line = STAMP + SITE + PREFIX + message + b"\n"
        self.string(self.output, line, self.rq(self.output))
        self.buf = b""  # discard the script for the closed descriptor
        return line


def run(path, borrowed=False):
    machine = Logs(path, borrowed)
    lines = [machine.failure(n, error) for n in (0, 2, 5) for error in ERRORS]
    machine.steps.clear()
    machine.connect()
    fixtures = (ROOT / "fixtures/broker_events_truth.jsonl").read_text().splitlines()
    for key, raw in zip(("idle", "header", "body", "complete", "replace"), fixtures[:5], strict=True):
        case = json.loads(raw)
        check(case["case"] == key, "idle/partial fixture")
        machine.run(case)
        check(not machine.steps, ("unexpected logging or close", key))
    print(
        "borrowed" if borrowed else "owned",
        "6 failures, 5 polling controls",
        hashlib.sha256(b"".join(lines)).hexdigest(),
    )
    return lines


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--player", action="append", type=Path, required=True)
    p.add_argument("--previous", action="append", type=Path, default=[])
    args = p.parse_args()
    reference = run(None)
    for path in args.player:
        check(run(path) == reference, path)
    for path in args.previous:
        check(run(path, borrowed=True) == reference, path)


if __name__ == "__main__":
    main()
