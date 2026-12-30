#!/usr/bin/env python3
"""C-41: follow a decoded state transition to a subsequent FunctionFire on Android.

Synthetic wire events. Each library constructs its own 22-module client.
Observe queue publication, the state borrow and the first roster reader.
--player requires the original store and load orders. --pair-first-preload
keeps the pair first but requires a FunctionFire length load after the conflict
check and before the exclusive marker. --length-first-preload additionally
requires the length write before the pair in set_state.
--scheduler-matrix checks a separate four-build Android experiment. None of
its additional instruction schedules are accepted by the ordinary flags.
--legacy-scheduler-matrix checks the Rust 1.96.0 builds with a separate
report_fired_function and queue writes inside the two sending methods.
Only the matrix flags verify a pending_build.sh series. Other player
arguments are for behavioral comparisons without a build manifest.
No live device or socket. Synthetic prior borrows affect guest memory only.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE, arm64_const as a

from pending_schedule import (
    LEGACY_SCHEDULES,
    NO_PRE,
    SCHEDULES,
    add_matrix_args,
    check_matrix_args,
    inspect_stores,
)
from history_recording_pair import ArmRoom
from linux_oracle import LinuxOracle, _require as require
from player_machine import player_elf_machines, rustc_196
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


class Probe:
    def __init__(self, path, role, preload):
        self.role = role
        self.preload = preload
        m = self.m = ArmRoom(path)
        self.legacy = role in LEGACY_SCHEDULES
        if self.legacy:
            require(path and rustc_196(path), "expected a Rust 1.96.0 player")
            self.senders = {
                30: m.pick("::GraphwarGameStateManager>::send_game_state_info"),
                FIRE: m.pick("::GraphwarGameStateManager>::report_fired_function"),
            }
            self.end = {x: min(pc for pc, _ in m.names if pc > x) for x in self.senders.values()}
            for tag, addr in self.senders.items():
                label = "notify" if tag == 30 else "report"
                m.uc.hook_add(UC_HOOK_CODE, self.entry, label, begin=addr, end=addr)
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
        if key in ("notify", "report"):
            require(pc == self.senders[self.tag])
            require(x == (m.queue if key == "notify" else self.g))
            require(y & (255 if key == "notify" else 0xFFFFFFFF) == self.phase)
            call = uc.reg_read(a.UC_ARM64_REG_X30) - 4
            require(m.u32(call) == 0x94000000 | (((pc - call) // 4) & 0x3FFFFFF))
            caller = self.state if key == "notify" else m.remote
            require(caller <= call < min(p for p, _ in m.names if p > caller))
            require(self.rc_sites.setdefault(key, call) == call, ("sender call", key))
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

    def publication(self, pc, addr, width, value):
        """Legacy code writes directly inside each sender, bypassing add_event."""
        m = self.m
        q = m.queue
        writing = self.slot <= addr < self.slot + 72
        if not writing and addr not in (q + 16, q + 48):
            return
        sender = self.senders[self.tag]
        require(sender <= pc < self.end[sender] and width == 8, ("queue owner", self.tag, hex(pc)))
        require(m.rq(self.g - 8) == MUT)
        if addr == q + 16 and value == MUT:
            require(not self.copied and m.rq(addr) == 0)
            return
        require(m.rq(q + 16) == MUT)
        if addr == q + 48:
            require(not self.copied and m.rq(addr) + 1 == value)
            require(self.rc_sites.setdefault(f"enqueue_{self.tag}", pc) == pc)
        elif writing:
            require(m.rq(q + 48) == self.count + 1)
            off = addr - self.slot
            if off == 0:
                require(self.rc_sites.setdefault(f"tag_{self.tag}", pc) == pc)
            self.copied.append(off)
        else:
            require(value == 0 and self.copied == [64, 32, 40, 48, 56, 16, 24, 0, 8], "queue copy")
            require(m.rq(self.slot) == HIGH + self.tag)
            payload = m.rd(self.slot + 8, 1)[0] if self.tag == 30 else m.u32(self.slot + 8)
            require(payload == self.phase, ("queue payload", payload))
            self.trace.append("copied")

    def memory(self, u, access, addr, width, value, unused):
        if not self.active:
            return
        m = self.m
        pc = u.reg_read(a.UC_ARM64_REG_PC)
        write = access == UC_MEM_WRITE
        value &= MUT
        if self.legacy and write:
            self.publication(pc, addr, width, value)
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
                    if self.legacy:
                        require(pc == self.senders[FIRE] + 16, ("first reader", hex(pc)))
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
                if self.role == "legacy-no-post":
                    require(not self.track and not self.stores, "release must precede replacement")
                    self.track = True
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
        if self.legacy:
            cap, ptr, head, self.count = struct.unpack("<4Q", self.m.rd(self.m.queue + 24, 32))
            require(0 <= self.count < cap and head < cap)
            self.slot = ptr + ((head + self.count) % cap) * 72
            self.copied = []
        self.active = True
        try:
            self.send(tag, value)
        finally:
            self.active = False
        m = self.m
        require(not self.track and m.rq(self.g - 8) == 0 and m.rq(self.g - 24) == 1)
        require(m.rq(self.t - 8) == self.hold and m.rq(self.t - 24) == 1)
        trace = [("gsmref", 2), ("gsm", MUT)] + (["state"] if tag == 30 else [])
        if self.legacy:
            trace += ["notify" if tag == 30 else "report", ("queue", MUT),
                      ("queued", start + 1), "copied", ("queue", 0)]
        else:
            trace += [("queue", MUT), "push", ("queued", start + 1), ("queue", 0)]
        if tag == 30:
            self.audit_span()
            trace += [("turnref", 2), ("turn", 1 + self.hold), "query"]
            trace += [
                ("turn", self.hold) if k == "release" else ("turnref", 1) if k == "drop" else k
                for k, pc in self.stores
            ]
            require(self.final == self.words())
            middle = self.final
            if self.role in ("A", "legacy-plain"):
                middle = self.final[:2] + self.old[2:]
            elif self.role == "legacy-no-post":
                middle = self.old
            require(self.middle == middle)
            self.sites.append(self.stores)
            self.releases.append((self.old[2], self.final[2], self.middle[0], self.middle[2]))
        else:
            require(self.reads and self.ids() == tuple(x for x in self.before_ids if x != value))
        trace += [("gsm", 0), ("gsmref", 1)]
        require(trace == self.trace, (trace, self.trace))
        self.observed.append((tag, value, self.words()[0], self.ids()))

    def audit_span(self):
        # From first store (possibly borrow release) to the Rc decrement, require
        # a straight-line span with only the specified reads and writes.
        start, end = self.stores[0][1], self.stores[-1][1]
        bound = 36 if self.role == "legacy-neither" else 32
        require(0 <= end - start <= bound, "unexpected publication span")
        rows = list(self.disasm.disasm_lite(self.m.rd(start, end + 4 - start), start))
        inspect_stores(self.role, self.stores, rows)
        if self.legacy:
            # Reacquire the Rc pointer from the frame in the two no-pre builds.
            reads = {
                "legacy-plain": [(8, None), (12, self.t - 24)],
                "legacy-no-pre": [(4, self.t - 8), (20, None), (24, self.t - 24)],
                "legacy-no-post": [(4, None), (8, self.t - 24)],
                "legacy-neither": [(4, None), (12, self.t - 8), (24, None), (28, self.t - 24)],
            }
            expected = reads[self.role]
            require(len(expected) == len(self.span_reads), self.span_reads)
            for (offset, addr), (p, n, pc) in zip(expected, self.span_reads, strict=True):
                require(n == 8 and pc == start + offset)
                require(STACK <= p <= STACK + STACK_SZ - 8 if addr is None else addr == p)
        elif self.role == "A":
            require(len(self.span_reads) == 2)
            (p, n, pc), other = self.span_reads
            require(STACK <= p < STACK + STACK_SZ and n == 8 and pc == start + 8)
            require(other == (self.t - 24, 8, start + 12))
        elif self.role in NO_PRE:
            reads = self.span_reads
            if self.role == "C-neither":
                require(len(reads) == 3, reads)
                p, n, pc = reads[0]
                require(STACK <= p <= STACK + STACK_SZ - 8 and n == 8 and pc == start + 4)
                reads = reads[1:]
                offset = 12
            else:
                offset = 4
            require(reads == [(self.t - 8, 8, start + offset), (self.t - 24, 8, end - 8)], reads)
        else:
            require(not self.span_reads, self.span_reads)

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
                if self.role in ("A", "legacy-plain")
                else [(0, 6, 0, 0), (5, 6, 8, 5), (6, 1, 8, 6)]
                if self.role == "legacy-no-post"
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
    if role in LEGACY_SCHEDULES:
        p.refresh(2, False)
        # Swap the first two observed fields, leaving span size and PCs intact.
        first, second = p.stores[:2]
        p.stores[:2] = [(second[0], first[1]), (first[0], second[1])]
        with TestCase().assertRaisesRegex(AssertionError, "store order"):
            p.audit_span()
        p.pump()
        p.end[p.senders[FIRE]] = p.senders[FIRE]
        with TestCase().assertRaisesRegex(AssertionError, "queue owner"):
            p.issue(FIRE, min(SOLDIERS))
    else:
        p.role = "B" if role == "A" else "A"
        with TestCase().assertRaisesRegex(AssertionError, "store order"):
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
    add_matrix_args(parser)
    args = parser.parse_args()
    groups = args.player, args.pair_first_preload, args.length_first_preload
    matrix = args.legacy_scheduler_matrix or args.scheduler_matrix
    check_matrix_args(parser, args, groups)
    players = player_elf_machines(*groups, matrix or [])
    if not players:
        parser.error("supply a named Android player to compare")
    require(all(arch == 183 for arch in players.values()), "expected AArch64")
    expected = run(None, "A", False)
    if args.negative:
        negatives(None, "A", False)
    if args.legacy_scheduler_matrix:
        runs = zip(matrix, LEGACY_SCHEDULES, (False,) * 4, strict=True)
    elif args.scheduler_matrix:
        # A build with the right field order but the wrong read span must fail.
        runs = zip(args.scheduler_matrix, SCHEDULES,
                   (True, True, True, False), strict=True)
    else:
        runs = ((p, "B" if p in args.length_first_preload else "A", p not in args.player)
                for p in players)
    for path, role, preload in runs:
        require(run(path, role, preload) == expected, "different observations")
        if args.negative:
            negatives(path, role, preload)
    print("PASS: each image, 4 state/consume chains, 12 replacements, 8 reads, 4 busy controls")


if __name__ == "__main__":
    main()
