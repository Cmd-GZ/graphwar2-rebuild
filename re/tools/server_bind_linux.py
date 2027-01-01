"""Measure owned arguments and local I/O error handoff in Linux player workers."""

import gc
from argparse import ArgumentParser
from pathlib import Path
from struct import pack
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from campaign_dispatch import calls
from legacy_room import RequestRoom, THREAD
from linux_oracle import _require as check
from listener_paths import OWNED, BORROWED, linux_legacy_paths
from player_machine import AX, DI, SI, DX, CX, R8, R9, SP, IP, Machine, rustc_196
from player_transport_names import legacy_listener_constructor
from server_constructor_loans import constructor

ERROR = (98 << 32) | 2
MASK = (1 << 64) - 1


class Formatted(Exception):
    """Stop at Display::fmt before creating text."""


class Worker(Machine):
    def __init__(self, path, old):
        super().__init__(path)
        self.old = old
        self.entry = self.one(THREAD)
        [(self.ctor, ctor_name)] = {(p, n) for p, n in self.symbols if constructor(n)}
        [after] = [
            next_pc
            for _, next_pc, target in calls(self, self.entry)
            if target == self.ctor
        ]
        self.after = after
        self.last = self.one(
            ("<std" if rustc_196(path) else "<core")
            + "::io::error::Error as core::fmt::Display>::fmt"
        )
        closure = THREAD + "::{closure#0}"
        mapping = {}
        if legacy_listener_constructor(ctor_name):
            default, requested = linux_legacy_paths(self, self.ctor)
            check((requested is None) == old, "legacy address types")
            mapping[default] = "borrowed"
            if requested is not None:
                mapping[requested] = "owned"
        elif not old:
            mapping[self.one(OWNED)] = "owned"
            mapping[self.one(BORROWED)] = "borrowed"
        elif any(n == closure for p, n in self.symbols):
            mapping[self.one(closure)] = "borrowed"
        else:
            mapping[self.one(BORROWED)] = "borrowed"
        self.saved = self.uc.context_save()
        for pc, tag in [
            (self.ctor, "new"),
            (self.last, "format"),
            (self.after, "return"),
            *mapping.items(),
        ]:
            self.uc.hook_add(UC_HOOK_CODE, self.hit, tag, begin=pc, end=pc)
        self.tracks = []

    def host(self, u, name):
        if name == "clock_gettime":
            self.wr(u.reg_read(SI), pack("<QQ", 1, 0))
            return 0
        if name in ("pthread_atfork", "__cxa_thread_atexit_impl", "__register_atfork"):
            return 0
        return super().host(u, name)

    def counts(self, queue, weak):
        check(
            self.rq(self.queue) == queue and self.rq(self.weak + 8) == weak,
            "queue and module references",
        )
        check(self.rq(self.weak + 16) == MASK, "registry loan")

    def changed(self, u, op, addr, size, value, key):
        check(size == 8, (key, size))
        self.events.append((key, value & MASK))

    def hit(self, u, pc, n, tag):
        a, b, c, d, e, f = map(u.reg_read, (DI, SI, DX, CX, R8, R9))
        self.events.append(tag)
        if tag == "new":
            self.queue, self.weak = (c, d) if self.old else (b, c)
            self.counts(4, 2)
            check(f & 255 == self.flag, "single-connection flag")
            if not self.old:
                check(
                    (d & 1, e & 65535) == (self.port is not None, self.raw),
                    "port argument",
                )
            for addr, key in [
                (self.queue, "queue"),
                (self.weak + 8, "weak"),
                (self.weak + 16, "guard"),
            ]:
                self.tracks.append(
                    self.uc.hook_add(
                        UC_HOOK_MEM_WRITE, self.changed, key, begin=addr, end=addr + 7
                    )
                )
        elif tag in ("borrowed", "owned"):
            if tag == "owned":
                cap, ptr, length = self.rq(b), self.rq(b + 8), self.rq(b + 16)
                check(length <= cap and self.blocks[ptr] == (cap, 1), "owned vector")
            else:
                ptr, length = b, c
            check(
                length == len(self.addr) and self.rd(ptr, length) == self.addr,
                "address",
            )
            if tag == "owned":
                self.discard(ptr, cap, 1)
            self.wr(a, pack("<QQ", 1, ERROR))
            u.reg_write(AX, a)
            sp = u.reg_read(SP)
            u.reg_write(IP, self.rq(sp))
            u.reg_write(SP, sp + 8)
        elif tag == "return":
            check(not self.old and (u.reg_read(AX), c) == (1, ERROR), "returned error")
        else:
            self.counts(*((4, 2) if self.old else (3, 1)))
            check(self.rq(a) == ERROR, "IO error word")
            raise Formatted

    def case(self, port, flag):
        self.uc.context_restore(self.saved)
        self.events = []
        self.port = port
        self.raw = 0xA12B if port is None else port
        self.flag = flag
        self.addr = f"[::]:{port or 0}".encode()
        ch, room, state = self.alloc(72), self.alloc(360), self.alloc(64)
        for p in room, state:
            self.wr(p, pack("<QQ", 2, 1))
        self.wr(ch, pack("<QQ", 1, self.alloc(16)))
        self.wr(ch + 48, pack("<QQHHB", room, state, port is not None, self.raw, flag))
        try:
            self.invoke(self.entry, ch, timeout_us=3000000)
        except Formatted:
            pass
        else:
            raise ValueError("did not reach display")
        finally:
            for h in self.tracks:
                self.uc.hook_del(h)
            self.tracks.clear()
        kind = "borrowed" if self.old or port is None else "owned"
        returned = [] if self.old else [("weak", 1), ("queue", 3), "return"]
        check(self.events == ["new", kind, *returned, "format"], self.events)


class Success(RequestRoom):
    """Allow the explicit-port worker to proceed to port publication."""

    def __init__(self, *args):
        self.bind_sites = []
        super().__init__(*args)

    def bind(self, u):
        self.bind_sites.append(self.bind_name())
        return super().bind(u)


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--players", type=Path, required=True)
    parser.add_argument("--check", action="store_true", required=True)
    args = parser.parse_args()
    check(__debug__, "run without -O")
    for profile in ("linux99", "linux96v0", "linux96"):
        for old in (True, False):
            variant = "baseline" if old else "candidate"
            path = args.players / profile / (variant + ".so")
            m = Worker(path, old)
            for port in (None, 0, 9876, 65535):
                for flag in (0, 1):
                    m.case(port, flag)
            room = Success(path, 45678)
            check(len(room.bind_sites) == 1, "one bind")
            if old:
                check(
                    room.bind_sites[0] in (BORROWED, THREAD + "::{closure#0}"),
                    "borrowed address",
                )
            else:
                check(room.bind_sites == [OWNED], "explicit port")
            print(profile, variant, "8 errors and a full 20-module setup", m.events)
            del room, m
            gc.collect()


if __name__ == "__main__":
    main()
