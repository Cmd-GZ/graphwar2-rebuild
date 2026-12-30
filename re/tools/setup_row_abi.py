#!/usr/bin/env python3
"""Trace the three row calls and the actual module-container accesses in setup.

The client and setup loop are guest code. The transport, row nodes and engine
are simulated by setup_receive_order and setup_row_handles.
"""

import argparse
import gc
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

# Import this before other probes when using a local copy for inline experiments.
from setup_row_handles import emu
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from linux_oracle import REF_DIR, SHA256, _require as check
from player_machine import CX, DI, IP, R8, SI, SP, player_elf_machines
from server_connection_oracle import frame
from setup_receive_order import Burst, N, P, PID, T, U
from setup_rows_oracle import ROW_CALLS

TRIO = ("soldiers", "name", "rank")
SUFFIX = "::GraphwarSetupControl>::update_"
TARGET = dict(zip(TRIO, (0x4C2EF0, 0x4C1E40, 0x4C2140), strict=True))
READS = ("soldiers", "team", "graphics", "name", "rank")
SITES = (0x4C2F46, 0x4C2F90, 0x4C2FDD, 0x4C1E84, 0x4C218E)
LOCS = (
    (0x4C418D, 0x4C419A),
    (0x4C41BE, 0x4C41D5),
    (0x4C41F9, 0x4C4210),
    (0x4C206E, 0x4C207B),
    (0x4C26D1, 0x4C26DE),
)


def origin(m):
    """Use the loaded, relocated ELF to check both locations for all five lookups."""
    for sites in LOCS:
        for pc, addr, col in zip(sites, (0x9620C8, 0x9620E0), (22, 49), strict=True):
            check(m.rd(pc, 3) == bytes.fromhex("48 8d 3d"), hex(pc))
            check(pc + 7 + int.from_bytes(m.rd(pc + 3, 4), "little", signed=True) == addr)
            check(m.rd(m.rq(addr), m.rq(addr + 8)) == b"src/graphwar_game_client.rs")
            check((m.u32(addr + 16), m.u32(addr + 20)) == (152, col))
    print("five pairs of locations: src/graphwar_game_client.rs 152:22 and 152:49")


def caller(m, target):
    ret = m.rq(m.uc.reg_read(SP))
    at = ret + int.from_bytes(m.rd(ret - 4, 4), "little", signed=True)
    if m.rd(ret - 5, 1) == b"\xe8":
        check(at == target)
        return ret - 5
    check(m.rd(ret - 6, 2) == b"\xff\x15" and m.rq(at) == target)
    return ret - 6


def wanted(mode, reuse_sweep=False):
    # Four preliminary lookups while removing old rows and beginning the player pass.
    own = ["R0", "W1", "R1", "W0"]
    trace = []
    for i, k in enumerate(("", "team", "", "team")):
        if i != 1 or not reuse_sweep:
            trace.append("slot")
        trace += own[:2] + ([f"get.{k}"] if k else []) + own[2:]
    for k in READS:
        if k in TRIO:
            if mode == "registry":
                trace += ["slot", k]
            elif mode == "client":
                trace += [k, "slot"]
            else:
                trace += ["slot"]
        elif mode == "inlined":
            trace += ["slot"]
        trace += own[:2] + [f"get.{k}"] + own[2:]
    return trace


class Calls(Burst):
    def __init__(self, path, mode):
        self.abi_watch = False
        self.inline_observers = [SUFFIX + k for k in TRIO] if mode == "inlined" else []
        self.missing_observers = []
        super().__init__(path)
        check(self.missing_observers == self.inline_observers, self.missing_observers)
        m = self.m
        self.abi_mode = mode
        self.abi_target = {}
        for k, pc in TARGET.items():
            if self.original:
                self.abi_target[k] = pc
            elif mode != "inlined":
                self.abi_target[k] = m.pick(SUFFIX + k)
            else:
                check(not any(n.endswith(SUFFIX + k) for _, n in m.symbols))
        self.abi_reg = self.refs[2]
        self.abi_client = self.backend + 0x1F8
        self.abi_slotaddr = self.abi_client + 64
        check(m.rq(self.abi_slotaddr) == self.abi_reg)
        self.install(0x46B8B0, "::get_module::<|::GraphwarTeamManager>", lambda u: self.log("get.team"), True)
        self.install(
            0x46A8E0, "::get_module::<|::GraphwarGraphicsManager>", lambda u: self.log("get.graphics"), True
        )
        if self.original:
            origin(m)
        for addr, n in ((self.abi_reg, 24), (self.abi_slotaddr, 8)):
            m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.access, begin=addr, end=addr + n - 1)
        m.uc.ctl_flush_tb()

    def access(self, u, op, addr, size, value, _):
        if not self.abi_watch:
            return
        check(size == 8)
        if addr == self.abi_slotaddr:
            check(op == UC_MEM_READ and self.m.rq(addr) == self.abi_reg)
            self.abi_slots.append(u.reg_read(IP))
            self.abi_trace.append("slot")
            return
        # Accesses to either refcount are unexpected, even a balanced pair.
        check(addr == self.abi_reg + 16, (addr - self.abi_reg, op, u.reg_read(IP)))
        self.abi_trace.append("R" + str(self.m.rq(addr)) if op == UC_MEM_READ else "W" + str(value))

    def log(self, *args):
        k = args[0]
        if self.abi_watch and (k in TRIO or k.startswith("get.")):
            m = self.m
            get = k.startswith("get.")
            self.abi_trace.append(k)
            check(tuple(m.rq(self.abi_reg + i) for i in (0, 8, 16)) == (1, 20, int(get)))
            u = m.uc
            if get:
                check(u.reg_read(DI) == self.abi_reg + 24)
                if self.original:
                    self.abi_lookups.append(m.rq(u.reg_read(SP)) - 5)
            else:
                check(u.reg_read(DI) & 0xFFFFFFFF == PID)
                check(self.nodes[u.reg_read(SI)].startswith("row"))
                if k != "name":
                    check(u.reg_read(R8) == self.loader + 24)
                check(
                    u.reg_read(CX) == (self.abi_client if self.abi_mode == "client" else self.abi_reg),
                    ("argument", k),
                )
                self.abi_calls.append(caller(m, self.abi_target[k]))
        super().log(*args)

    def step(self, events):
        self.abi_slots, self.abi_trace, self.abi_calls, self.abi_lookups = [], [], [], []
        self.abi_watch = True
        try:
            return super().step(events)
        finally:
            self.abi_watch = False


def inspect(path, mode, width, reuse_sweep=False):
    expected = wanted(mode, reuse_sweep)
    preliminary = 3 if reuse_sweep else 4
    c = Calls(path, mode)
    output = []
    sites = []
    for team, is_new, data in (
        (2, True, P + T + N + frame("RankInfo", entity_id=PID, rank=7)),
        (2, False, b""),
        (1, True, U),
        (1, False, b""),
    ):
        record = c.display("refresh", data)
        [(actual, row)] = record["rows"]
        check(actual == team and (("new", row, team) in record["events"]) == is_new)
        check(c.abi_trace == expected, (c.abi_trace, expected))
        check(len(c.abi_calls) == (0 if mode == "inlined" else 3))
        if c.original:
            check(tuple(c.abi_calls) == ROW_CALLS[team - 1, is_new])
            check(tuple(c.abi_lookups[-5:]) == SITES)
        sites.extend(c.abi_calls)
        print(
            f"team={team} new={int(is_new)}",
            "slots",
            *(hex(k) for k in c.abi_slots[preliminary:]),
            "calls",
            *(hex(k) for k in c.abi_calls),
        )
        # Entries do not exist in every profile. Compare every other setup/engine event.
        output.append([e for e in c.events if not (e[0] == "trace" and e[2][0] in TRIO)])
    check(len(set(sites)) == 3 * width, ("callers", sites, width))
    print(
        "reuse sweep" if reuse_sweep else "access",
        mode,
        "calls",
        len(sites),
        "unique",
        len(set(sites)),
        "events",
        sum(map(len, output)),
        sha256(json.dumps(output, separators=(",", ":"), sort_keys=True).encode()).hexdigest(),
        flush=True,
    )
    return output


def main():
    a = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    a.add_argument("--check", required=True, action="store_true")
    roles = {
        "client_one": ("client", 1),
        "client_four": ("client", 4),
        "inlined": ("inlined", 0),
        "player": ("registry", 4),
        "reuse_sweep": ("registry", 4, True),
    }
    for k in roles:
        a.add_argument("--" + k.replace("_", "-"), default=[], type=Path, action="append")
    args = a.parse_args()
    if not __debug__:
        a.error("run without -O")
    paths = [getattr(args, k) for k in roles]
    check(all(m == 62 for m in player_elf_machines(*paths).values()))
    with patch.object(emu, "SO", str(REF_DIR / "game/libgraphwarrust.so")):
        check(sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256)
        ref = inspect(None, "registry", 4)
    for k in roles:
        for p in getattr(args, k):
            gc.collect()
            got = inspect(p, *roles[k])
            for x, y in zip(ref, got, strict=True):
                if x != y:
                    pair = next(((a, b) for a, b in zip(x, y) if a != b), None)
                    raise AssertionError((len(x), len(y), pair))
    print("PASS 1 original", *(f"{k}={len(getattr(args, k))}" for k in roles))


if __name__ == "__main__":
    main()
