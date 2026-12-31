"""Stop both dispatchers at typed lookup and borrow failures in isolated memory.

No connection or guest I/O. Feed event values, substitute module lookup results
and (for leader-only handlers) the leader predicate. Never run a panic handler.
"""

from collections import Counter
import csv
from pathlib import Path
from struct import pack, pack_into

import capstone as cs
from desktop_history_vm import (
    BASE,
    EVENT,
    HANDLER,
    HIGH,
    LOOKUP,
    MANAGER,
    MASK,
    WEAK,
    call_resolver,
    registers,
    source_locations,
    source_references,
)
from effect_replacement_history import DIRECT
from itch_reference import require
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn import arm64_const as arm
from unicorn import x86_const as x

ROOT = Path(__file__).resolve().parents[1]
FILE = b"src/graphwar_remote_event_handler.rs"
REQUEST = (*HANDLER[:2], "handle_client_remote_event")
LEADER = (*HANDLER[:2], "is_leader")
Q = BASE + 0x400
REF = Q + 0x100
SP = BASE + 0x1F000
CID = 13

# First manager on each explicit branch (after is_leader for the guarded ones).
UP = {
    "tick": (1,),
    "ban": (4,),
    "queue": (6, 70),
    "state": (8, 9, 11, 12, 16, 17, 18, 19, 20, 21, 22, 31, 38, 68),
    "player": (32, 34, 50, 52, 54, 59, 66),
}
DOWN = {
    "tick": (2,),
    "queue": (5, 14, 71),
    "state": (6, 29, 30, 33, 57, 58, 69),
    "bot": (10,),
    "player": (13,),
    "soldier": (15,),
    "target": (23,),
    "team": (24, 25),
    "position": (26,),
    "life": (27, 28),
    "function": (35, 36, 37),
    "obstacle": (39, 40, 41, 42),
    "turn": (43, 47, 49),
    "effect": (44,),
    "mode": (45, 46, 48),
    "graphics": (51, 53, 55),
    "entity_effect": (56,),
    "name": (60,),
    "color": (61,),
    "rank": (67,),
}
GUARDED = {9, 11, 12, 16, 17, 18, 19, 20, 21, 22, 31, 68}
SHARED = {("up", 4), ("down", 2), ("down", 27), ("leader", 0)}


def routes():
    result = {("leader", 0): ("is_leader", "player")}
    with (ROOT / "fixtures" / "remote_dispatch_entries.tsv").open(
        encoding="utf-8"
    ) as f:
        data = list(
            csv.DictReader((s for s in f if not s.startswith("#")), delimiter="\t")
        )
    for side, name, groups in (
        ("up", "client_to_server", UP),
        ("down", "server_to_client", DOWN),
    ):
        events = {
            int(r["tag"]): r["event"]
            for r in data
            if r["direction"] == name and r["route"] == "explicit"
        }
        counts = Counter(i for values in groups.values() for i in values)
        require(counts == Counter(events.keys()), ("explicit tags", side))
        for role, ids in groups.items():
            for tag in ids:
                result[side, tag] = (events[tag], role)
    require(len(result) == 67 and len(data) == 148, "incomplete dispatch table")
    return result


def payload(tag):
    # No decoding or observable release of strings. Give the synthetic values
    # separate storage where a branch reads a nonempty string.
    v = bytearray(72)
    pack_into("<Q", v, 0, HIGH + tag)
    if tag == 4:
        pack_into("<6Q", v, 8, 3, BASE + 0x600, 3, 2, BASE + 0x640, 2)
    elif tag == 6:
        pack_into("<QI", v, 8, HIGH, 0)
        pack_into("<I", v, 32, CID)
    elif tag == 22:
        pack_into("<3Q", v, 8, 0, 1, 0)
    elif tag in (29, 34, 35, 50, 51, 52, 53, 54, 55, 59, 60, 70, 71):
        pack_into("<3Q", v, 8, 3, BASE + 0x680, 3)
        if tag == 35:
            pack_into("<QI", v, 32, HIGH, 0)
        if tag != 29:
            pack_into("<I", v, 56 if tag == 35 else 32, CID)
    elif tag in (8, 9, 10):
        pack_into("<III", v, 8, CID, CID + 1, 3)
    return bytes(v)


def endpoints(img):
    if img.names is not None:
        (up,) = img.names[REQUEST]
        (lead,) = img.names[LEADER]
        return up, lead
    # Only the later Linux libraries lack names. Identify the request handler
    # with both ends of the location range, independently of the downstream case.
    hits, lengths = source_references(img.tag, FILE)
    (up,) = [pc for pc, sites in hits.items() if {(143, 99), (435, 25)} <= set(sites)]
    (lead,) = [
        pc for pc, sites in hits.items() if set(sites) == {(135, 103), (136, 40)}
    ]
    require({up, lead, img.entry} <= lengths.keys(), "missing FDE")
    return up, lead


def normalized(sites):
    return ",".join(f"{r}:{c}" for r, c in sorted(sites))


class Dispatch:
    def __init__(self, img):
        self.img = img
        self.pc, self.sp, self.result, self.args = registers(img)
        self.up, self.lead = endpoints(img)
        require(len({self.lead, self.up, img.entry}) == 3, "aliased entries")
        self.sites = source_locations(img, {FILE: 0})[0]
        self.loc = {p: k for k, p in self.sites.items()}
        md = (
            cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
            if img.arm
            else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        )
        md.detail = True
        self.called = call_resolver(img, md)
        self.u = u = img.vm
        u.mem_map(BASE, 0x20000)
        for i, s in enumerate((b"2.0", b"60", b"abc")):
            u.mem_write(BASE + 0x600 + 64 * i, s)
        self.hook = u.hook_add(UC_HOOK_CODE, self.step)
        self.watch = u.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
            self.borrow,
            begin=MANAGER,
            end=MANAGER + 0x1017,
        )

    def borrow(self, u, kind, p, n, v, _):
        if p in (Q + 16, REF + 16, MANAGER + 16, MANAGER + 0x810):
            require(kind == UC_MEM_READ and n == 8, ("borrow flag access", p, n))
            self.flags.append(p - 16)

    def place(self):
        img = self.img
        u = self.u
        sp = SP if img.arm else SP - 8
        u.reg_write(self.sp, sp)
        if self.side == "leader":
            u.reg_write(self.args[0], WEAK)
            u.reg_write(self.args[1], CID)
            return self.lead
        if self.side == "down":
            queue = Q if img.tag in DIRECT else REF
            for reg, val in zip(self.args, (EVENT, queue, WEAK), strict=True):
                u.reg_write(reg, val)
            return img.entry
        regs = self.args
        if img.arm:
            regs += arm.UC_ARM64_REG_X3, arm.UC_ARM64_REG_X4
        elif img.win:
            regs += (x.UC_X86_REG_R9,)
            u.mem_write(sp + 40, pack("<Q", WEAK))
        else:
            regs += x.UC_X86_REG_RCX, x.UC_X86_REG_R8
        for reg, val in zip(regs, (CID, EVENT, BASE + 0x1000, REF, WEAK)):
            u.reg_write(reg, val)
        return self.up

    def step(self, u, p, n, _):
        dest = self.called(p, n)
        if dest is None:
            return
        a, b, c = map(u.reg_read, self.args)

        def answer(v):
            u.reg_write(self.result, v)
            u.reg_write(self.pc, p + n)

        if dest == self.lead:
            require(
                not self.guard and (a, b & 0xFFFFFFFF) == (WEAK, CID),
                "unexpected leader check",
            )
            self.guard = True
            answer(1)
            return
        if a == WEAK:
            if self.img.names is not None:
                require(
                    dest in self.img.names[LOOKUP],
                    ("unexpected lookup", self.img.tag, hex(dest)),
                )
            self.lookups.append(dest)
            answer(
                0
                if len(self.lookups) == self.missing
                else MANAGER + 0x800 * (len(self.lookups) - 1)
            )
            return
        if self.side == "up" and self.tag == 22 and not self.missing:
            if not self.copied and a not in self.loc:
                # Keep the real empty-string constructor. Early ones still make a zero-byte copy.
                self.copied = True
                return
            if (
                self.img.early
                and (a, b, c) == (1, 1, 0)
                and self.copied
                and not self.zero
            ):
                self.zero = True
                answer(a)
                return
        require(
            a in self.loc and dest,
            (
                self.img.tag,
                self.side,
                self.tag,
                self.missing,
                hex(p),
                hex(dest),
                hex(a),
            ),
        )
        self.stop = (self.loc[a], dest)
        u.emu_stop()

    def run(self, side, tag, missing):
        self.guard = self.copied = self.zero = False
        self.side, self.tag, self.missing = side, tag, missing
        self.lookups = []
        self.flags = []
        self.stop = None
        u = self.u
        u.mem_write(EVENT, payload(tag))
        for p in (MANAGER, MANAGER + 0x800, Q):
            u.mem_write(p, pack("<3Q", 2, 1, MASK))
        # Some ABIs pass an Rc by value, others by reference. Either queue is busy.
        u.mem_write(REF, pack("<3Q", Q, 1, MASK))
        u.emu_start(self.place(), 0, count=600)
        require(self.stop is not None, ("unfinished branch", side, tag))
        return self.lookups, self.stop

    def close(self):
        self.u.hook_del(self.hook)
        self.u.hook_del(self.watch)
        self.u.mem_unmap(BASE, 0x20000)
