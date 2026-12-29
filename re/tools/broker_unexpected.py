#!/usr/bin/env python3
"""Exercise unexpected directory events and a partially applied batch without sockets.

Run the original Linux virtual callback, including its own libunwind and
GDExtension error boundary. Replace host I/O, the panic reporting hook and
the module list. Players are measured up to core::panicking::panic only.
"""

import argparse
import gc
import struct
from pathlib import Path

from unicorn.x86_const import UC_X86_REG_R12 as R12

from broker_tick_return import (
    AX, DI, DX, REF, SI, SP, U64, Poll, UnexpectedEvent, check, frame, info, q,
)
from player_machine import IP, player_elf_machines
from v3_gap_b6_backend_drop import GenericElf64, parse_lsda


HB = '{"GameHeartbeat":{}}'
VERSION = '{"VersionInfo":{"version":"2.0.60","system":"guest"}}'
TICK = '{"TickRequest":{}}'
REMOVE = '{"GameRemoved":{"game_address":"192.0.2.1:36412"}}'
FIRST, LAST = info("first"), info("last")
UNWIND = {
    0x94B120: "raise", 0x45928D: "drop batch", 0x94B340: "resume",
    0x3A9FDD: "release backend", 0x42AA5D: "release root", 0x90B601: "catch",
    0x913000: "payload", 0x8A5030: "error", 0x8BD7F0: "message", 0x8BD110: "store",
}


def landing_sites():
    """The backend restores its stack and jumps to the broker."""
    elf = GenericElf64(REF, "linux_x64")
    for entry, site, expected in [
        (0x4588D0, 0x458FD8, (0x458FC5, 0x458FDE, 0x45928D, 0)),
        (0x3A5760, 0x3A6A4E, (0x3A6A4E, 0x3A6A54, 0x3A9FDD, 0)),
        (0x42A8A0, 0x42A914, (0x42A90E, 0x42A91A, 0x42AA5D, 5)),
    ]:
        lo, hi, addr = elf.fdes[entry]
        check(lo <= site < hi and addr, "missing landing table")
        rows = parse_lsda(elf.read_va(addr, 8192), lo, addr)
        check([r for r in rows if r[0] <= site < r[1]] == [expected], "wrong landing site")


class Root(Poll):
    """Run the original virtual callback. Skip unrelated controls after normal returns."""

    def __init__(self):
        super().__init__()
        self.root = self.alloc(0x1708)
        self.cell = self.alloc(0x50)
        self.instance, self.argv = self.alloc(8), self.alloc(16)
        self.wr(self.cell + 8, q(self.root))
        self.wr(self.instance, q(self.cell))
        self.wr(self.argv, struct.pack("<Qd", self.argv + 8, 1 / 60))
        self.wr(self.root + 0x90, q(3))
        self.wr(self.root + 0xC8, q(1 << 63))
        self.wr(self.root + 0x15D8, q(1_000_000_000))
        self.trace(0x42A914, self.wrapper)
        self.trace(0x3A6A58, self.skip_scene)
        self.trace(0x3AAA1C, self.returned_shim)
        for address, name in UNWIND.items():
            self.trace(address, lambda u, n=name: self.observe_step(n))
        self.stub(0x905C89, lambda _: self.events_seen.append("hook"))
        # One loaded module at guest address zero. Its original ELF program
        # headers start at 64 and include PT_GNU_EH_FRAME.
        self.ph = self.alloc(80)
        check(self.rd(0, 4) == b"\x7fELF" and self.rq(32) == 64 and
              self.rd(56, 2) == b"\x0a\x00", "Linux program headers")
        self.wr(self.ph, q(0, self.ph + 64, 64, 10))
        self.visits = self.lookups = 0
        self.wr(self.tls + 0x1A0, q(0, 1))
        self.owner = self.backend - 24
        self.wr(self.root + 0xA0, q(3))
        self.wr(self.root + 0x1668, q(self.owner))
        self.wr(self.owner, q(1, 1, 0))
        self.cleanups = 0
        self.tags = []
        check(self.rq(0x9BA898) == 0x3A5760 and self.rd(0x42A914, 6) == bytes.fromhex("ff157eff5800"),
              "root callback target")
        check(self.rq(0x9BB6C0) == 0x90B601 and self.rd(0x42AA6D, 6) == bytes.fromhex("ff154d0c5900"),
              "catch path after the virtual call")
        check(self.rd(0x1C00C6, 41) == b"godot_core::private::handle_fallible_call", "wrapper")

    def install_logging(self, clock, printer):
        # Leave the formatter intact for the CallError stored in TLS.
        self.stub(clock, lambda _: None)
        self.stub(printer, lambda _: None)

    def host(self, u, name):
        if name == "dlsym":
            check(u.reg_read(DI) == 0 and self.rd(u.reg_read(SI), 16) == b"_dl_find_object\0"
                  and self.rq(u.reg_read(SP)) == 0x94BF42, "unexpected loader lookup")
            self.lookups += 1
            return 0
        if name == "dl_iterate_phdr":
            # Tail-call the actual libunwind callback once with the guest's
            # module. Machine._dispatch pops this PC when the hook returns.
            sp, pc = u.reg_read(SP), u.reg_read(DI)
            check(pc == 0x94E400 and self.rq(sp) == 0x94BF8E, "program header caller")
            self.visits += 1
            self.wr(sp - 8, q(pc))
            u.reg_write(SP, sp - 8)
            u.reg_write(DX, u.reg_read(SI))
            u.reg_write(SI, 64)
            u.reg_write(DI, self.ph)
            return None
        return super().host(u, name)

    def wrapper(self, u):
        check(u.reg_read(DI) == self.root and self.rq(self.cell + 24) == 1, "root binding")
        self.events_seen.append("root")

    def skip_scene(self, u):
        self.events_seen.append("skip")
        u.reg_write(IP, 0x3A8A37)

    def returned_shim(self, u):
        self.events_seen.append("caught" if u.reg_read(AX) & 255 else "ok")

    def unexpected(self, u):
        # Validate exactly the same panic as Poll, but let the guest unwind.
        try:
            super().unexpected(u)
        except UnexpectedEvent:
            self.events_seen.append("panic")

    def check_drops(self, ptr):
        owned = [b"2.0.60", b"guest"] if self.tags[-1] == 65 else [b"last"]
        expected = [*owned, None, b"src/graphwar_server_broker_handler.rs:94"]
        freed = self.frees[self.drop_start:]
        check(len(freed) == len(expected), "unexpected cleanup count")
        for addr, text in zip(freed, expected):
            if text is None:
                check(addr == ptr, "wrong event vector dropped")
            else:
                check(self.drop_text.get(addr) == text, ("cleanup order", text))

    def observe_step(self, name):
        check("panic" in self.events_seen and self.batch is not None, "unrelated unwind")
        ptr = self.header[1]
        held = self.rq(self.owner + 16)
        bound = self.rq(self.cell + 24)
        if name in ("raise", "drop batch"):
            check(ptr in self.blocks and held == U64 and bound == 1, "premature release")
            if name == "drop batch":
                self.drop_start = len(self.frees)
                self.drop_text = {p: self.rd(p, n) for p, (n, a) in self.blocks.items() if a == 1}
        elif name == "resume":
            expected = 0x4592BF if self.events_seen[-1] == "drop batch" else 0x3A9FE9
            check(self.rq(self.uc.reg_read(SP)) == expected, "resume caller")
        elif name == "release backend":
            check(ptr not in self.blocks and held == U64 and bound == 1, "batch cleanup")
            self.check_drops(ptr)
        elif name == "release root":
            check(held == 0 and bound == 1, "backend cleanup")
        elif name == "catch":
            check(held == bound == 0, "root cleanup")
        self.events_seen.append(name)

    def backend_enter(self, u):
        self.entry_sp = u.reg_read(SP)
        self.events_seen.append("backend")
        check(self.rq(self.entry_sp) == 0x3A6A54 and u.reg_read(DI) == self.backend,
              "backend caller")
        check(self.rq(self.owner + 16) == U64, "backend not borrowed")

    def broker_call(self, u):
        self.calls.append("broker")
        check(u.reg_read(SP) == self.entry_sp and self.rq(self.entry_sp) == 0x3A6A54 and
              u.reg_read(DI) == self.slot, "broker tail transfer")

    def apply(self, u):
        super().apply(u)
        self.tags.append(u.reg_read(R12))

    def stored_error(self, previous):
        err = self.rq(self.tls + 0x1A0)
        check(err != previous and previous not in self.blocks, "previous call error retained")
        check(self.blocks.get(err) == (192, 8) and self.rd(err + 0xB8, 1) == b"\x01",
              "stored panic")
        for i, text in enumerate((b"GraphwarRootNode", b"process", b"GraphwarRootNode::process()",
                                  b"function panicked: explicit panic")):
            p = err + 24 * i
            cap, ptr, n = self.rq(p), self.rq(p + 8), self.rq(p + 16)
            check(self.blocks.get(ptr) == (cap, 1) and cap >= n == len(text) and
                  self.rd(ptr, n) == text, ("error field", i))

    def invoke(self, pc, *args, **kw):
        if pc != self.entry:
            return super().invoke(pc, *args, **kw)
        self.events_seen = []
        previous = self.rq(self.tls + 0x1A0)
        visits = self.visits
        super().invoke(0x3AA9A0, self.instance, self.argv, 0)
        check(self.rd(self.owner, 24) == q(1, 1, 0) and self.rq(self.cell + 24) == 0,
              "leaked backend or root borrow")
        if "panic" in self.events_seen:
            check(self.events_seen == [
                "root", "backend", "panic", "hook", "raise", "drop batch", "resume",
                "release backend", "resume", "release root", "catch", "payload",
                "error", "message", "store", "caught",
            ] and self.visits > visits and self.lookups == 1, self.events_seen)
            self.stored_error(previous)
            self.cleanups += 1
            # Notify the harness only after the virtual callback has returned.
            raise UnexpectedEvent
        check(self.events_seen == ["root", "backend", "skip", "ok"], self.events_seen)


def matrix(p):
    """The reference runs its real catch path. A fresh call after a player trap is synthetic."""
    p.connect()
    trials = faults = 0

    def run(label, frames, tags, names, *, cut=0, eof=False, pending=0, peeks=None):
        nonlocal trials, faults
        bad = next((i + 1 for i, tag in enumerate(tags) if tag not in (62, 64)), None)
        abort = bad is not None and p.panic_unexpected
        if p.ref:
            p.tags.clear()
        case = dict(case=label, frames=frames, cut=cut, eof=eof,
                    unexpected=bad is not None, unexpected_at=bad,
                    peeks=len(tags) + 1 if peeks is None else peeks,
                    remaining=pending, closed=eof, connected=not eof,
                    drained=None if eof else len(tags), rooms=names)
        if isinstance(names, tuple):
            case["rooms"] = names[0 if p.panic_unexpected else 1]
        p.run(case)
        if p.ref:
            check(p.tags == tags[:bad], (label, "applied tags", p.tags, tags))
        trials += 1
        faults += int(abort)

    run("room", [FIRST], [62], ["first"])
    run("heartbeat body cut", [HB], [], ["first"], cut=1, pending=len(frame(HB)) - 1)
    run("complete and replace", [LAST], [63, 62], (["first"], ["last"]))
    run("remove", [REMOVE], [64], [])
    run("middle", [FIRST, HB, LAST], [62, 63, 62], (["first"], ["last"]))
    run("owned unexpected", [VERSION, REMOVE], [65, 64], (["first"], []))
    run("removed prefix", [FIRST, REMOVE, TICK, LAST], [62, 64, 1, 62], ([], ["last"]))
    run("invalid JSON shape", ["{}", FIRST], [], ([], ["last"]),
        pending=len(frame(FIRST)))
    run("resume after invalid", [], [62], ["first"])
    run("discard on EOF", [HB, LAST], [], [], eof=True, peeks=3)
    if p.ref:
        check(p.cleanups == faults == 4, "landing pad coverage")
    print(f"{trials} frames, {faults} explicit panics, {trials - faults} normal returns")
    if p.ref:
        print(f"reference: {p.cleanups} real unwinds caught by the virtual callback")


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", action="append", default=[], type=Path,
                    help="standalone backend calling a player that continued")
    ap.add_argument("--player", action="append", default=[], type=Path,
                    help="standalone backend calling a player that panics")
    ap.add_argument("--tail-player", action="append", default=[], type=Path,
                    help="backend tail jump to a player that panics")
    ap.add_argument("--tail-previous", action="append", default=[], type=Path,
                    help="backend tail jump to a player that continued")
    args = ap.parse_args()
    if not __debug__:
        ap.error("use a Python interpreter with assertions enabled")
    machines = player_elf_machines(args.previous, args.player, args.tail_player, args.tail_previous)
    check(all(value == 62 for value in machines.values()), "Linux x86-64 players only")
    landing_sites()
    matrix(Root())
    for path in machines:
        gc.collect()
        matrix(Poll(path, backend_call=path in args.previous + args.player, inline_events=True,
                    panic_unexpected=path in args.player + args.tail_player))
    print("PASS reference LSDA, unwind and catch, supplied event policies")


if __name__ == "__main__":
    main()
