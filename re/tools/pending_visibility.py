#!/usr/bin/env python3
"""C-41: follow a decoded state transition to a subsequent FunctionFire on Android.

Synthetic wire events. Each library constructs its own 22-module client.
Observe queue publication, the state borrow and the first roster reader.
--player requires the original store and load orders. --pair-first-preload
keeps the pair first but requires a FunctionFire length load after the conflict
check and before the exclusive marker. --length-first-preload additionally
requires the length write before the pair in set_state.
No live device or socket. Synthetic prior borrows affect guest memory only.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE, arm64_const as a

from history_recording_pair import ArmRoom
from linux_oracle import LinuxOracle, _require as require
from player_machine import player_elf_machines
from crossarch_emu import STACK, STACK_SZ

HIGH = 1 << 63
MUT = (1 << 64) - 1
STATE = {1: "Setup", 2: "WaitingForFunctions", 4: "SynchronizingResults"}
TURN = {0: "SequentialTurns", 1: "SimultaneousTurns"}
FIRE = 33
PLAYERS = range(229, 253, 4)
SOLDIERS = {p + 1 for p in PLAYERS}


def word(x):
    return struct.pack("<Q", x)


def packet(tag, value):
    if tag == 30:
        name, fields = "GameStateInfo", {"game_state": STATE[value]}
    elif tag == 43:
        name, fields = "TurnInfo", {"player_id": value, "soldier_id": value + 1}
    elif tag == 47:
        name, fields = "TurnModeInfo", {"turn_mode": TURN[value]}
    elif tag == FIRE:
        name, fields = "FunctionFire", {"soldier_id": value}
    else:
        raise ValueError(tag)
    return json.dumps({name: fields}, separators=(",", ":")).encode()


class Conflict(Exception):
    """Stopped before the borrow panic."""


def field_sequence(recs, role):
    require(role in ("A", "B"), ("unknown order", role))
    expected = (
        ["cap", "ptr", "release", "len", "drop"]
        if role == "A"
        else ["len", "cap", "ptr", "release", "drop"]
    )
    require([k for k, pc in recs] == expected, ("stores", expected, recs))
    sites = dict(recs)
    require(sites["cap"] == sites["ptr"] and len(set(sites.values())) == 4, ("store sites", sites))


class Probe:
    def __init__(self, path, role, preload):
        self.role = role
        self.preload = preload
        m = self.m = ArmRoom(path)
        self.state = m.pick("::GraphwarGameStateManager>::set_state") if path else 0x4AE398
        self.query = m.pick("::GraphwarTurnManager>::get_current_turn_soldiers") if path else 0x49AA78
        self.push = m.pick("::GraphwarEventQueue>::add_event") if path else 0x3D7A40
        self.panic = m.pick("core::cell::panic_already_borrowed") if path else 0x836C70
        self.g = self.t = None
        self.disasm = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        self.active = False
        self.track = False
        self.hold = 0
        m.open_client()
        self.arg, self.event = m.alloc(256), m.alloc(72)
        for pc, label in (
            (self.state, "state"),
            (self.query, "query"),
            (self.push, "push"),
            (self.panic, "panic"),
            (m.pump, "pump"),
        ):
            m.uc.hook_add(UC_HOOK_CODE, self.entry, label, begin=pc, end=pc)
        m.uc.ctl_flush_tb()
        # Resolve the two Rc addresses by observing real calls, before the measured inputs.
        self.send(30, 2)
        m.invoke(m.pump, m.handler)
        regs = {
            m.rq(p + 16): m.rq(m.rq(p + 24) + 8) for p in LinuxOracle.buckets(m, m.rq(m.modules) + 24, 32)
        }
        require(len(regs) == 22 and regs[self.g - 24] == 304 and regs[self.t - 24] == 40, regs)
        self.mutex = m.rq(self.t + 24) + 16
        self.pending = self.g + 72
        self.rc_names = {
            self.g - 8: "gsm",
            self.t - 8: "turn",
            self.t - 24: "turnref",
            self.g - 24: "gsmref",
            m.queue + 16: "queue",
            m.queue + 48: "queued",
        }
        m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.memory)
        m.uc.ctl_flush_tb()
        self.initial = self.words()
        require(self.initial[0] == self.initial[2] == 0)
        self.rc_sites = {}
        self.sites = []
        self.releases = []
        self.consumers = []
        self.phase_return = {}
        self.observed = []

    def words(self):
        return struct.unpack("<3Q", self.m.rd(self.pending, 24))

    def ids(self):
        cap, ptr, n = self.words()
        require(n <= cap <= 16, (n, cap))
        return struct.unpack(f"<{n}I", self.m.rd(ptr, n * 4)) if n else ()

    def entry(self, uc, pc, size, key):
        m = self.m
        x, y = (uc.reg_read(r) for r in (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1))
        if key == "panic":
            p, n, line, col = struct.unpack("<QQII", m.rd(x, 24))
            require(0 < n < 200 and m.rd(p, n).endswith(b"src/graphwar_remote_event_handler.rs"))
            raise Conflict(line, col)
        if key in ("state", "query"):
            if key == "state":
                require(self.g in (None, x) and m.rq(x - 8) == MUT and m.rq(x - 24) == 2)
                self.g = x
            else:
                require(self.t in (None, x) and m.rq(x - 8) == 1 + self.hold and m.rq(x - 24) == 2)
                self.t = x
        if not self.active:
            return
        require(key != "pump", "pump reentry")
        require(m.rq(self.g - 8) == MUT, (key, "no GSM loan"))
        self.trace.append(key)
        if key == "state":
            require(y & 255 == self.phase)
            lr = uc.reg_read(a.UC_ARM64_REG_X30)
            require(self.rc_sites.setdefault("dispatch", lr - 4) == lr - 4)
            require(m.u32(lr - 4) == 0x94000000 | (((pc - lr + 4) // 4) & 0x3FFFFFF))
        if key == "push":
            require(x == m.queue + 24 and m.rq(m.queue + 16) == MUT)
            require(m.rq(y) == HIGH + self.tag)
            if self.tag == 30:
                require(m.rd(y + 8, 1)[0] == self.phase)
        if key == "query":
            lr = uc.reg_read(a.UC_ARM64_REG_X30)
            require(self.phase_return.setdefault(self.phase, lr) == lr)
            require(m.u32(lr - 4) == 0x94000000 | (((pc - lr + 4) // 4) & 0x3FFFFFF))
            self.check_queue([(30, self.phase)])
            require(m.rq(m.queue + 16) == 0 and self.words() == self.old)

    def memory(self, u, access, addr, width, value, unused):
        if not self.active:
            return
        m = self.m
        pc = u.reg_read(a.UC_ARM64_REG_PC)
        write = access == UC_MEM_WRITE
        value &= MUT
        if self.track:
            if not write:
                self.span_reads.append((addr, width, pc))
            else:
                require(
                    addr in {self.t - 8, self.t - 24, self.pending, self.pending + 8, self.pending + 16}
                )
        if not write and addr == self.g - 8:
            self.loan_checks.append((pc, m.rq(addr)))
        if self.pending <= addr < self.pending + 24:
            require(m.rq(self.g - 24) == 2 and self.loan_checks and self.loan_checks[0][1] == 0)
            if not write and self.tag == FIRE and not self.reads:
                require(addr == self.pending + 16 and width == 8)
                require(
                    m.rq(self.g - 8) == (0 if self.preload else MUT),
                    ("first length read", self.preload, hex(pc)),
                )
                require(
                    self.rc_sites.setdefault("length_check", self.loan_checks[0][0])
                    == self.loan_checks[0][0]
                )
                require(self.rc_sites.setdefault("length_read", pc) == pc)
            else:
                require(m.rq(self.g - 8) == MUT, ("pending outside state loan", self.tag, hex(pc)))
            if not write:
                if self.tag == FIRE and not self.reads:
                    require(self.words() == self.old and self.ids() == self.before_ids)
                    self.consumers.append((pc, self.ids()))
                self.reads.append(pc)
                return
            if self.tag != 30:
                return
            require(m.rq(self.t - 24) == 2 and m.u32(self.mutex) == 0)
            require(m.rq(m.queue + 16) == 0 and m.rq(m.queue + 48) == 1)
            require(width in (8, 16) and (addr - self.pending) % 8 == 0)
            self.track = True
            for j in range(0, width, 8):
                field = ("cap", "ptr", "len")[(addr - self.pending + j) // 8]
                self.stores.append((field, pc))
                self.trace.append(field)
        if not write:
            return
        if addr in self.rc_names:
            require(width == 8, (hex(pc), width, addr))
            name = self.rc_names[addr]
            if name == "gsm":
                field = f"loan_{self.tag}" if value == MUT else f"release_{self.tag}"
                require(self.rc_sites.setdefault(field, pc) == pc)
            self.trace.append((name, value))
            if addr == self.t - 8 and value == self.hold:
                require(self.track and m.rq(self.g - 8) == MUT and m.rq(self.t - 8) == self.hold + 1)
                self.middle = self.words()
                self.stores.append(("release", pc))
                # Do not interpret a transient vector header as a usable slice.
            elif addr == self.t - 24 and value == 1:
                require(self.track and m.rq(self.g - 8) == MUT and m.rq(self.t - 8) == self.hold)
                self.final = self.words()
                self.track = False
                self.stores.append(("drop", pc))

    def send(self, tag, value):
        m = self.m
        raw = packet(tag, value)
        m.wr(self.arg, raw)
        m.decode_event(self.event, self.arg, len(raw))
        require(m.rq(self.event) == HIGH + tag, (tag, raw))
        m.invoke(m.remote, self.event, m.client, m.modules)

    def check_queue(self, expected):
        m = self.m
        cap, ptr, head, n = struct.unpack("<4Q", m.rd(m.queue + 24, 32))
        require(n == len(expected) <= cap and m.rq(m.queue + 72) == 0, (cap, ptr, head, n))
        for i, (tag, v) in enumerate(expected):
            addr = ptr + (head + i) % cap * 72
            require(m.rq(addr) == HIGH + tag)
            require(int.from_bytes(m.rd(addr + 8, 1 if tag == 30 else 4), "little") == v)

    def pump(self):
        m = self.m
        m.invoke(m.pump, m.handler)
        require(m.rq(m.queue + 48) == m.rq(m.queue + 16) == m.rq(self.g - 8) == m.rq(self.t - 8) == 0)

    def issue(self, tag, value):
        self.tag, self.phase = tag, value
        self.trace, self.reads, self.stores, self.span_reads = [], [], [], []
        self.loan_checks = []
        self.old, self.before_ids = self.words(), self.ids()
        start = self.m.rq(self.m.queue + 48)
        self.active = True
        try:
            self.send(tag, value)
        finally:
            self.active = False
        m = self.m
        require(not self.track and m.rq(self.g - 8) == 0 and m.rq(self.g - 24) == 1)
        require(m.rq(self.t - 8) == self.hold and m.rq(self.t - 24) == 1)
        trace = [("gsmref", 2), ("gsm", MUT)] + (["state"] if tag == 30 else [])
        trace += [("queue", MUT), "push", ("queued", start + 1), ("queue", 0)]
        if tag == 30:
            field_sequence(self.stores, self.role)
            trace += [("turnref", 2), ("turn", 1 + self.hold), "query"]
            trace += [
                ("turn", self.hold) if k == "release" else ("turnref", 1) if k == "drop" else k
                for k, pc in self.stores
            ]
            require(self.final == self.words())
            require(self.middle == (self.final if self.role == "B" else self.final[:2] + self.old[2:]))
            self.sites.append(self.stores)
            self.releases.append((self.old[2], self.final[2], self.middle[0], self.middle[2]))
            self.audit_span()
        else:
            require(self.reads and self.ids() == tuple(x for x in self.before_ids if x != value))
        trace += [("gsm", 0), ("gsmref", 1)]
        require(trace == self.trace, (trace, self.trace))
        self.observed.append((tag, value, self.words()[0], self.ids()))

    def audit_span(self):
        # Between first replacement and the Rc decrement, require a straight-line
        # span with no other memory traffic, branch, callback or list reader.
        start, end = self.stores[0][1], self.stores[-1][1]
        rows = list(self.disasm.disasm_lite(self.m.rd(start, end + 4 - start), start))
        ops = [op for _, _, op, _ in rows]
        if self.role == "A":
            require(ops == "str str ldr ldr str subs str".split(), ops)
            require(len(self.span_reads) == 2)
            (p, n, pc), other = self.span_reads
            require(STACK <= p < STACK + STACK_SZ and n == 8 and pc == start + 8)
            require(other == (self.t - 24, 8, start + 12))
        else:
            require(
                ops == "str sub subs str str str".split() and not self.span_reads, (ops, self.span_reads)
            )
        require(len(rows) * 4 == end + 4 - start)
        require({pc for pc, _, op, _ in rows if op == "str"} == {pc for _, pc in self.stores})

    def setup(self):
        self.send(30, 1)
        self.pump()
        self.send(47, 1)
        self.pump()
        for p in PLAYERS:
            self.send(43, p)
            self.pump()
        require(self.words() == self.initial)

    def refresh(self, phase, hold):
        self.hold = int(hold)
        if self.hold:
            self.m.wr(self.t - 8, word(1))
        self.issue(30, phase)
        self.check_queue([(30, phase)])
        if self.hold:
            self.m.wr(self.t - 8, word(0))
            self.hold = 0

    def run(self, batched, hold):
        self.setup()
        self.refresh(2, hold)
        ids = self.ids()
        require(set(ids) == SOLDIERS and len(ids) == len(SOLDIERS))
        if not batched:
            self.pump()
        self.issue(FIRE, 230)
        self.check_queue(([(30, 2)] if batched else []) + [(FIRE, 230)])
        self.pump()
        self.refresh(4, hold)
        require(self.ids() == ids)
        self.pump()
        self.send(47, 0)
        self.pump()
        self.refresh(2, hold)
        require(self.ids() == (250,))
        if not batched:
            self.pump()
        self.issue(FIRE, 250)
        self.check_queue(([(30, 2)] if batched else []) + [(FIRE, 250)])
        self.pump()
        require(self.ids() == () and self.words()[0] == 4)
        require(len(set(self.phase_return.values())) == 2 and len(set(map(tuple, self.sites))) == 1)
        require([v for pc, v in self.consumers] == [ids, (250,)])
        require(
            self.releases
            == (
                [(0, 6, 8, 0), (5, 6, 8, 5), (6, 1, 4, 6)]
                if self.role == "A"
                else [(0, 6, 8, 6), (5, 6, 8, 6), (6, 1, 4, 1)]
            ),
            self.releases,
        )
        return dict(
            fields={k: hex(v) for k, v in self.sites[0]},
            sites={k: hex(v) for k, v in self.rc_sites.items()},
            pre_release=self.releases,
            packets=self.observed,
        )

    def busy(self, tag, loan):
        self.setup()
        self.refresh(2, False)
        self.pump()
        m = self.m
        saved = self.words(), self.ids()
        m.wr(self.g - 8, word(loan))
        try:
            self.issue(tag, 4 if tag == 30 else 230)
        except Conflict as e:
            require(self.trace == [("gsmref", 2)] and self.loan_checks[0][1] == loan, self.trace)
            require(not self.reads and not self.stores and (self.words(), self.ids()) == saved)
            require(m.rq(self.g - 8) == loan)
            self.check_queue([])
            return tag, loan, e.args
        raise AssertionError("borrow conflict not seen")


def negatives(path, role, preload):
    """Reject a wrong write order and a wrong first reader independently."""
    from unittest import TestCase

    p = Probe(path, role, preload)
    p.setup()
    p.role = "B" if role == "A" else "A"
    with TestCase().assertRaisesRegex(AssertionError, "stores"):
        p.refresh(2, False)
    p = Probe(path, role, preload)
    p.setup()
    p.refresh(2, False)
    p.pump()
    p.preload = not preload
    with TestCase().assertRaisesRegex(AssertionError, "first length read"):
        p.issue(FIRE, min(SOLDIERS))
    print("rejected both wrong orders", role, preload)


def run(path, role, preload):
    out = []
    for batched in [False, True]:
        for hold in [False, True]:
            p = Probe(path, role, preload)
            out.append(p.run(batched, hold))
    require(out.count(out[0]) == len(out), out)
    result = out[0]
    result.update(role=role, preload=preload, sha=sha256(p.m.data).hexdigest())
    result["busy"] = [Probe(path, role, preload).busy(tag, prior) for tag in (30, FIRE) for prior in (1, MUT)]
    if path is None:
        require([pair[-1] for pair in result["busy"]] == [(613, 23)] * 2 + [(620, 23)] * 2)
    print(json.dumps(result))
    return result["packets"]


def main():
    if not __debug__:
        raise SystemExit("run without -O")
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--length-first-preload", type=Path, action="append", default=[])
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--pair-first-preload", type=Path, action="append", default=[])
    args = parser.parse_args()
    players = player_elf_machines(args.player, args.pair_first_preload, args.length_first_preload)
    if not players:
        parser.error("supply a named Android player to compare")
    require(all(arch == 183 for arch in players.values()), "expected AArch64")
    expected = run(None, "A", False)
    if args.negative:
        negatives(None, "A", False)
    for path in players:
        role = "B" if path in args.length_first_preload else "A"
        preload = path not in args.player
        require(run(path, role, preload) == expected, "different observations")
        if args.negative:
            negatives(path, role, preload)
    print("PASS: each image, 4 state/consume chains, 12 replacements, 8 reads, 4 busy controls")


if __name__ == "__main__":
    main()
