#!/usr/bin/env python3
"""Check public Linux client connection borrows up to, but not inside, the transport.

Use each client's own registry. A missing connection is modeled with an empty
registry. Stop on the handler's first exclusive acquisition or at a panic
or formatting entry, before unwinding. No real thread, socket, player state or I/O.
"""

import argparse
import hashlib
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from player_client_machine import PlayerRoom
from player_machine import DI, SI, DX, R8, SP
from linux_oracle import _require as check
from state_callbacks_oracle import Probe as Client

ORIGINAL = {"connect": 0x518320, "disconnect": 0x516370}
PREVIOUS = "8435896788786758a56866818fe5bbf0c213b898bedc3ad43900595a2ceec6f4"
MASK = (1 << 64) - 1
CASES = [
    # name, registry borrow, handler borrow, make lookup miss, expected
    ("ok", 0, 0, False, "acquire"),
    ("reader", 1, 0, False, "acquire"),
    ("busy_registry", -1, 0, False, "shared"),
    ("missing", 0, 0, True, "unwrap"),
    ("missing_with_reader", 1, 0, True, "unwrap"),
    ("busy_missing", -1, 0, True, "shared"),
    ("busy_reader", 0, 1, False, "exclusive"),
    ("busy_writer", 0, -1, False, "exclusive"),
    ("both_readers", 1, 1, False, "exclusive"),
    ("both_writers", -1, -1, False, "shared"),
]


class Stop(Exception):
    pass


def word(m, p, n):
    m.wr(p, struct.pack("<Q", n & MASK))


class Session:
    def __init__(self, player):
        self.m = m = PlayerRoom(player, 77) if player else Client(77)
        self.original = not player
        self.modules = m.rq(m.client + 64)
        check(m.rq(self.modules + 48) == 22, "expected live registry")
        if not player:
            self.lookup = 0x46B180
            self.methods = ORIGINAL
            self.handler = m.managers[2] - 24
            traps = {
                "shared": m.rq(0x9BA878),
                "unwrap": m.rq(0x9BA870),
                "exclusive": m.rq(0x9BA6D0),
            }
        else:
            self.methods = {k: m.pick(f"::GraphwarGameClient>::{k}") for k in ORIGINAL}
            [(self.lookup, _)] = [
                (a, name)
                for a, name in m.symbols
                if "::get_module::<gw2_rebuild::graphwar_client_connection_handler::" in name
            ]
            h = m.invoke(self.lookup, self.modules + 24)
            check(h and m.rq(h) == 2)
            word(m, h, 1)
            self.handler = h
            traps = {
                "shared": m.one("core::cell::panic_already_mutably_borrowed"),
                "unwrap": m.one("core::option::unwrap_failed"),
                "exclusive": m.one("core::cell::panic_already_borrowed"),
                "result": m.one("core::result::unwrap_failed"),
            }
        fmt = m.one("core::panicking::panic_fmt") if player else m.rq(0x9BA698)
        write = m.one("<core::fmt::Formatter>::write_str") if player else m.rq(0x9BADF8)
        m.uc.hook_add(UC_HOOK_CODE, self.panic_fmt, begin=fmt, end=fmt)
        m.uc.hook_add(UC_HOOK_CODE, self.render, begin=write, end=write)
        if player:
            pad = m.one("<core::fmt::Formatter>::pad")
            m.uc.hook_add(UC_HOOK_CODE, self.render, begin=pad, end=pad)
        check(m.rq(self.handler) == 1 and m.rq(self.handler + 16) == 0)
        self.saved = m.rd(self.modules + 24, 48)
        self.empty = m.alloc(32)
        m.wr(self.empty, b"\xff" * 32)
        print(
            "methods",
            {k: hex(pc) for k, pc in self.methods.items()},
            "get",
            hex(self.lookup),
            "panic entries",
            {k: hex(v) for k, v in traps.items()},
        )
        for name, pc in traps.items():
            m.uc.hook_add(UC_HOOK_CODE, self.panic, user_data=name, begin=pc, end=pc)
        m.uc.hook_add(UC_HOOK_CODE, self.get, begin=self.lookup, end=self.lookup)
        for label, loc in [("M", self.modules + 16), ("H", self.handler + 16), ("Rc", self.handler)]:
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=loc, end=loc, user_data=label)
        m.uc.ctl_flush_tb()

    def get(self, u, *_):
        check(u.reg_read(DI) == self.modules + 24)
        self.ops.append("lookup")

    def write(self, u, kind, loc, width, value, label):
        check(width == 8, (width, label))
        self.ops.append(f"{label}={value}")
        if label == "H":
            check(value == -1 and self.m.rq(self.handler) == 2)
            self.finish("acquire")

    def panic(self, u, pc, n, kind):
        m = self.m
        if kind == "result":
            self.message = m.rd(u.reg_read(DI), u.reg_read(SI)).decode()
        p = u.reg_read(R8 if kind == "result" else DI)
        s, sz, line, col = struct.unpack("<QQII", m.rd(p, 24))
        self.loc = (m.rd(s, sz).decode(), line, col)
        ret = m.rq(u.reg_read(SP))
        if m.rd(ret - 6, 2) == b"\xff\x15":
            self.caller = ret - 6
            (offset,) = struct.unpack("<i", m.rd(ret - 4, 4))
            check(m.rq(ret + offset) == pc)
        else:
            check(m.rd(ret - 5, 1) == b"\xe8")
            self.caller = ret - 5
        if kind in ("shared", "exclusive"):
            self.pending = kind
            return
        self.finish(kind)

    def panic_fmt(self, u, *_):
        # A single display field. Execute its concrete Display routine
        # independently, stopping before the formatter writes any text.
        check(self.pending)
        m = self.m
        check(m.rd(u.reg_read(DI), 2) == b"\xc0\x00")
        self.display = m.rq(u.reg_read(SI) + 8)
        self.finish(self.pending)

    def render(self, u, *_):
        check(self.display)
        self.message = self.m.rd(u.reg_read(SI), u.reg_read(DX)).decode()
        raise Stop

    def finish(self, kind):
        self.end = kind
        raise Stop

    def run(self, key, case, old):
        m = self.m
        name, reg, handler, none, kind = case
        m.wr(self.modules + 24, self.saved)
        if none:
            m.wr(self.modules + 24, struct.pack("<QQQQ", self.empty, 0, 0, 0))
        word(m, self.modules + 16, reg)
        word(m, self.handler + 16, handler)
        word(m, self.handler, 1)
        self.ops, self.end, self.loc, self.message, self.caller = [], None, None, None, None
        self.pending = self.display = None
        try:
            m.invoke(self.methods[key], m.client)
        except Stop:
            pass
        if self.display:
            try:
                m.invoke(self.display, 1, 1)
            except Stop:
                pass
        expected = []
        if reg != -1:
            expected += [f"M={reg + 1}", "lookup"]
            if not none:
                expected += ["Rc=2", f"M={reg}"]
                if handler == 0:
                    expected.append("H=-1")
        wanted = "result" if old and kind == "exclusive" else kind
        print(
            key,
            name,
            *self.ops,
            self.end,
            self.loc,
            hex(self.caller or 0),
            hex(self.display or 0),
            self.message or "",
        )
        check(self.ops == expected and self.end == wanted, (self.ops, expected, self.end, wanted))
        messages = {
            "result": "already mutably borrowed",
            "shared": "RefCell already mutably borrowed",
            "exclusive": "RefCell already borrowed",
        }
        check(self.message == messages.get(wanted), (self.message, wanted))
        if self.loc:
            check(self.loc[0] == "src/graphwar_game_client.rs", self.loc)
            if self.original:
                coords = {
                    "shared": (152, 22),
                    "unwrap": (152, 49),
                    "exclusive": (93 if key == "connect" else 118, 57),
                }
                check(self.loc[1:] == coords[kind], self.loc)
                check(self.display == {"shared": 0x92FD00, "exclusive": 0x92FD20}.get(kind))
        return (self.ops, self.end, self.message)


def suite(path, old=False):
    s = Session(path)
    return [s.run(key, case, old) for key in ORIGINAL for case in CASES]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--previous", type=Path)
    p.add_argument("--player", type=Path)
    a = p.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O for upstream checks")
    ref = suite(None)
    if a.previous:
        check(hashlib.sha256(a.previous.read_bytes()).hexdigest() == PREVIOUS)
        prior = suite(a.previous, True)
        check(sum(a != b for a, b in zip(ref, prior, strict=True)) == 6)
    if a.player:
        check(suite(a.player) == ref)
