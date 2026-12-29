#!/usr/bin/env python3
"""Exercise replay names across the Unix epoch in Linux guest code.

Run SystemTime::now and the real subtraction. Return a successful, normalized
timespec at the guest clock_gettime boundary. Stop on unwrap_failed entry or
return an open failure to the recorder. No host clock or file is changed.
"""

import argparse
import struct
from pathlib import Path

from player_machine import R8, player_elf_machines
from replay_storage_pair import (
    CX,
    DI,
    DX,
    SI,
    SP,
    PENDING,
    UNWRAP,
    Recorder,
    check,
    words,
)

BILLION = 1_000_000_000
CASES = (-1, -BILLION, -1_875_000_000, 0, BILLION - 1, BILLION)
SOURCE = b"src/graphwar_game_recorder.rs"


class Epoch(Recorder):
    def __init__(self, path, ns):
        super().__init__(path)
        del self.hooks[self.s.now]  # Run std's real SystemTime::now.
        self.time = divmod(ns, BILLION)
        self.location = None
        if self.ref:
            check(
                (self.s.now, self.rq(0x9BA8C8), self.s.panic)
                == (0x8FC470, 0x8FC430, 0x925430)
            )
            check(0x8FC430 not in self.hooks and 0x8F5B20 not in self.hooks)

    def host(self, u, name):
        if name != "clock_gettime":
            return super().host(u, name)
        check(u.reg_read(DI) == 0, "expected CLOCK_REALTIME")
        self.log.append("realtime")
        self.wr(u.reg_read(SI), struct.pack("<qq", *self.time))
        return 0

    def open(self, u):
        check(self.s.string_path and u.reg_read(DX) == 2, "FileAccess::open WRITE")
        arg = u.reg_read(SI)
        path = self.rd(self.rq(arg + 8), self.rq(arg + 16))
        self.log.append(("open", path))
        out = u.reg_read(DI)
        self.wr(out, words(0, self.gdfile, 0x123))
        return out

    def panic(self, u):
        err, vt, loc = (u.reg_read(reg) for reg in (DX, CX, R8))
        check(self.rd(self.rq(loc), self.rq(loc + 8)) == SOURCE, "panic source")
        self.location = self.u32(loc + 16), self.u32(loc + 20)
        check(self.rd(vt, 24) == words(0, 16, 8), "SystemTimeError layout")
        fmt = self.rq(vt + 24)
        if self.ref:
            check(
                (self.rq(u.reg_read(SP)), vt, loc, fmt)
                == (0x3D5E90, 0x954CC0, 0x9532E8, 0x3D0E30)
            )
            check(self.location == (150, 81))
        else:
            check(
                fmt
                in self.sites("<std::time::SystemTimeError as core::fmt::Debug>::fmt")
            )
        self.log.append(("SystemTimeError", self.rd(err, 12)))  # Exclude padding.
        super().panic(u)


def run(path, ns):
    vm = Epoch(path, ns)  # A panic leaves outstanding borrows. Never resume it.
    check(vm.step("甲", 44)["entries"] == PENDING[:1])
    row = vm.step(6, 45)
    log = [("len", 2), ("state", 6), "mkdir", "realtime"]
    if ns < 0:
        payload = struct.pack("<QI", *divmod(-ns, BILLION))
        log.extend([("SystemTimeError", payload), ("panic", UNWRAP)])
        check(row["outcome"] == "panic entry" and row["entries"] == PENDING)
        print(ns, "ns -> unwrap_failed", vm.location, "error fields", payload.hex())
    else:
        name = f"user://replays/{ns // BILLION}".encode()
        log.extend([("open", name), ("len", 0), ("drop", 60, 6), ("drop", 30, 6)])
        check(row["outcome"] == "return" and not row["entries"] and vm.location is None)
        print(ns, "ns -> WRITE", name.decode(), "(open failed by injection)")
    check(row["log"] == log and row["state"] == 6 and row["payload"] is None, (ns, row))
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", required=True)
    args = parser.parse_args()
    check(
        set(player_elf_machines(args.player).values()) == {62},
        "need Linux x86-64 players",
    )
    original = [run(None, ns) for ns in CASES]
    for path in args.player:
        check([run(path, ns) for ns in CASES] == original, path)
    print(
        "PASS Linux replay names: 3 pre-epoch errors and 3 WRITE paths per image,",
        len(args.player),
        "player(s)",
    )


if __name__ == "__main__":
    main()
