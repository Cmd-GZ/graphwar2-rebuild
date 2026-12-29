#!/usr/bin/env python3
"""Negative controls for the directory lifetime probes. No native code runs.

Delay reclamation in the simulated Windows heap or swap two adjacent
operations in a private copy of the supplied Linux, Mac or Android image.
Require the intended diagnostic, not just any exception.
"""

import argparse
import struct
from unittest.mock import patch

import broker_request_mobile as mobile
from broker_request_log import ERRORS, Logs
from linux_oracle import _require as check
from windows_machine import WindowsMachine
from windows_request_ctor import Constructor
from windows_request_read import Script
from windows_request_write import Trial


def retained(v):
    live, attempted = set(), []
    hook = WindowsMachine.hook

    def instrument(vm, pc, callback):
        if callback.__name__ != "deallocate":
            return hook(vm, pc, callback)

        def keep(p, *args):
            if p in live:
                attempted.append(p)
                return None
            return callback(p, *args)

        return hook(vm, pc, keep)

    class WithVersion(Trial):
        def prepare(self, known):
            connections, versions = super().prepare(known)
            live.update(self.version_allocs)
            check(len(live) == 2, "missing version strings")
            return connections, versions

    class WithError(Script):
        def finish_stream(self, u):
            super().finish_stream(u)
            if self.peer.end == "EOF":
                live.update(self.error_allocs)
                check(len(live) == 3, "missing read error")

    class WithList(Constructor):
        def record(self, uc, at, size, arg):
            super().record(uc, at, size, arg)
            if self.events[-1:] == ["free-list"] and not live:
                check(self.freeing in self.blocks, "missing ID vector")
                live.add(self.freeing)

    def reject(label, execute, reason):
        live.clear()
        attempted.clear()
        try:
            execute()
        except AssertionError as exc:
            check(
                str(exc) == reason and live and set(attempted) == live,
                ("wrong rejection", label, exc, attempted, live),
            )
            print("rejected", v, label, reason)
        else:
            raise AssertionError(("undetected retention", v, label))

    with patch.object(WindowsMachine, "hook", instrument):
        for single in (True, False):
            reject(
                "unicast" if single else "broadcast",
                lambda: WithVersion(v, single).case(True, ["WouldBlock"], False),
                "version lifetime",
            )
        reject("EOF", lambda: WithError(v == 50).run(), "read error release")
        reject("constructor", lambda: WithList(v == 50).exercise("set-error"), "accepted vector release")


def publication():
    def check_linux(machine, reason):
        try:
            machine.failure(2, ERRORS[0])
        except AssertionError as exc:
            check(exc.args == (reason,), ("wrong Linux rejection", exc))
            print("rejected Linux", reason)
        else:
            raise AssertionError(("undetected Linux change", reason))

    class Extra(Logs):
        def print_line(self, u):
            self.discard(self.new(27, 1), 27, 1)
            super().print_line(u)

    check_linux(Extra(None), "allocation discarded before print")
    image = Logs(None)
    # Move the None sentinel store ahead of the String drop. Keep the
    # original call target when changing the position of the instruction.
    a, b, c = 0x3E5C77, 0x3E5C91, 0x3E5C9E
    free, store = bytearray(image.rd(a, b - a)), bytes(image.rd(b, c - b))
    (disp,) = struct.unpack_from("<i", free, len(free) - 4)
    check(free[-6:-4] == b"\xff\x15" and b + disp == 0x9BA5A0, "deallocation GOT")
    free[-4:] = struct.pack("<i", disp - len(store))
    image.wr(a, store + free)
    check_linux(image, "failure publication order")

    ranges = {
        "x86_64": (0xD848F, 0xD84A6, 0xD84AD),
        "arm64": (0x10DC64, 0x10DC78, 0x10DC80),
        "android": (0x3EA278, 0x3EA28C, 0x3EA294),
    }
    seen = set()
    for isa, data, bias, syms, dis in mobile.load():
        a, b, c = (n - bias for n in ranges[isa])
        free, store = bytearray(data[a:b]), data[b:c]
        (call,) = struct.unpack_from("<I", free, len(free) - 4)
        displacement = len(store) if isa == "x86_64" else len(store) // 4
        free[-4:] = struct.pack("<I", call - displacement)
        variant = data[:a] + store + bytes(free) + data[c:]
        try:
            mobile.check(isa, variant, bias, syms, dis, False)
        except ValueError as exc:
            (detail,) = exc.args
            check(
                detail[0] == "trace" and detail[1].index("none") < detail[1].index("free_body"),
                ("wrong rejection", isa, exc),
            )
            seen.add(isa)
            print("rejected", isa, "early None")
        else:
            raise AssertionError(("missed early None", isa))
    check(seen == set(ranges), "platform controls")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--history", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("assertions required")
    for v in (60, 50) if args.history else (60,):
        retained(v)
    publication()
