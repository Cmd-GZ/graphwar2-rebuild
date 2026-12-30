#!/usr/bin/env python3
"""Inspect Android EffectInfo and EntityEffectInfo calls under a fixed compiler role.

Uses the existing ingress cases, queue observations and per-event states.
An independent BL edge requires a matching symbol, PC and return address.
No whole-program absence claim is made about other callers or anonymous code.
--dispatch (w25) and --dispatch-w24 check 1.96.0 without separate setters.
--effect and --both
check 1.99.1 with only add_effect or with both setters. --late replaces synthetic
payloads in a fresh emulated client, after the registry read begins.
"""

import argparse
from collections import Counter
import gc
from hashlib import sha256
from pathlib import Path
import subprocess
from unittest import TestCase

from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_X30

from crossarch_emu import SO_ANDROID
from effect_ingress import MASK, Trace, inputs
from linux_oracle import _require as check
from name_rank_dispatch import Room
from player_machine import player_elf_machines, rustc_196

METHODS = {
    "R": "graphwar_remote_event_handler::GraphwarRemoteEventHandler::handle_server_remote_event",
    "Q": "graphwar_event_queue::GraphwarEventQueue::add_event",
    "E": "graphwar_effect_manager::GraphwarEffectManager::add_effect",
    "F": "graphwar_entity_effect_manager::GraphwarEntityEffectManager::set_entity_effect",
}
# Roles differ in called methods, not the expected field values or queue semantics.
CHAINS = {
    "original": {44: "RE EI EQ", 56: "RI"},
    "dispatch": {44: "RI RQ", 56: "RQ RI"},
    "effect": {44: "RE EH EQ", 56: "RQ RI"},
    "both": {44: "RE EH EQ", 56: "RF FQ FH"},
}
SPLIT = {"original": "E", "dispatch": "", "effect": "E", "both": "EF"}

# Original: LDP w22,w20, LDUR q0, LDRB w23. Players: LDP d8,d9, LDRB, LDP.
LOADS = {
    "original": (0x29435276, 0x3CC08260, 0x39408277),
    "dispatch": (0x6D40A668, 0x39408279, 0x29435A74),
    "dispatch-w24": (0x6D40A668, 0x39408278, 0x29435A74),
    "effect": (0x6D40A668, 0x39408277, 0x29435276),
    "both": (0x6D40A668, 0x39408277, 0x29435276),
}


def verify_loads(words, layout):
    check(words == LOADS[layout], ("load words", layout, [hex(w) for w in words]))


def symbols(path, layout):
    labels, bounds = {}, {}
    crate = "graphwarrust" if layout == "original" else "gw2_rebuild"
    methods = {f"{crate}::{k}": v for v, k in METHODS.items()}
    for line in subprocess.check_output(["nm", "-SnC", "--defined-only", path], text=True).splitlines():
        row = line.split(None, 3)
        if len(row) != 4 or row[2] not in ("t", "T"):
            continue
        start, size, _, name = row
        start, size = int(start, 16), int(size, 16)
        key = name.removeprefix("<").replace(">::", "::", 1)
        if key in methods:
            label = methods[key]
            check(label not in bounds and size and size % 4 == 0, ("method", name))
            bounds[label] = start, start + size
        elif name.lstrip("<").startswith("hashbrown::map::HashMap<") and name.endswith("::insert"):
            label = "I"
        elif " as core::hash::BuildHasher>::hash_one::<&u32>" in name:
            label = "H"
        else:
            continue
        check(labels.setdefault(start, label) == label, ("alias", name))
    check(set(bounds) == set("RQ" + SPLIT[layout]), ("entry set", layout, bounds))
    return labels, bounds


def verify_branch(word, site, target):
    delta = target - site
    check(-(1 << 27) <= delta < 1 << 27 and delta % 4 == 0, "BL displacement")
    check(word == 0x94000000 | ((delta >> 2) & 0x3FFFFFF), ("BL target", hex(site), hex(target)))


def verify_chain(seq, layout, tag):
    check([name for name, _, _ in seq] == CHAINS[layout][tag].split(), ("call chain", tag, layout, seq))


class Boundary(Trace):
    def __init__(self, path, layout):
        self.load_role = layout
        self.layout = "dispatch" if layout == "dispatch-w24" else layout
        self.path = Path(SO_ANDROID) if path is None else path
        self.labels, self.bounds = symbols(self.path, self.layout)
        self.observed, self.orders, self.fields = Counter(), {}, {}
        role = "original" if path is None else "player"
        super().__init__(Room(True, path, role), role)
        check(self.m.data == self.path.read_bytes(), "image changed during observation")
        check(self.bounds["R"][0] == self.remote and self.bounds["Q"][0] == self.guest.add,
              "remote or queue symbol")

    def start(self):
        super().start()
        for pc, label in self.labels.items():
            if label != "R":
                self.m.uc.hook_add(UC_HOOK_CODE, self.branch, label, begin=pc, end=pc)
        self.m.uc.ctl_flush_tb()

    def branch(self, u, pc, size, label):
        if not self.active:
            return
        site = u.reg_read(UC_ARM64_REG_X30) - 4
        caller = [k for k, (a, b) in self.bounds.items() if a <= site < b and k in "REF"]
        if not caller and label in "IH":
            # An inner helper reached from HashMap::insert does not belong to its caller.
            return
        [src] = caller
        check(self.labels[pc] == label and size == 4, ("destination", pc, label))
        verify_branch(self.u32(site), site, pc)
        owner = "E" if self.tag == 44 else "F"
        check(self.header(owner) == (2, 3 if owner == "E" else 4, MASK), "manager borrow")
        x0, x1, x2 = (u.reg_read(r) for r in self.args[:3])
        key = int.from_bytes(self.raw[24:28] if owner == "E" else self.raw[8:12], "little")
        rc = self.rc[owner]
        if label in "EF":
            # Trace.enter_effect additionally checks x2, w3 and w4 for E.
            check(self.log[-1] == owner + ".lock" and owner == label, "setter location")
            check(x0 == rc + 24 and x1 & 0xFFFFFFFF == key, "setter receiver and id")
            if label == "F":
                check(x2 & 255 == self.raw[12], "entity effect type")
            self.check_state(self.tables, self.pending)
        elif label in "IH":
            edge = "Q.give" if owner == "F" else "E.lock"
            check(self.log[-1] == edge and self.header("Q")[-1] == 0, ("map timing", self.log))
            self.check_state(self.tables, self.pending + ([self.raw] if owner == "F" else []))
            if label == "I":
                check(x0 == rc + 48 and x1 & 0xFFFFFFFF == key, "insert table and id")
                if owner == "E":
                    check(self.m.rd(x2, 21) == self.raw[8:24] + self.raw[28:33], "effect table value")
                else:
                    check(x2 & 255 == self.raw[12], "entity table value")
            else:
                check(x0 == rc + 80 and self.u32(x1) == key, "hash seed and id")
        else:
            check(label == "Q" and x0 == self.q + 24 and self.header("Q")[-1] == MASK, "queue")
        self.frame.append((src + label, site, pc))

    def step(self, data, raw):
        self.frame = []
        super().step(data, raw)
        if self.tag == 13:
            return
        tag = self.tag
        verify_chain(self.frame, self.layout, tag)
        seq = tuple(self.frame)
        check(seq == self.orders.setdefault(tag, seq), ("call sites", tag, seq))
        obs = tuple((key, int(pc, 16)) for key, pc in zip(self.log, self.pcs, strict=True) if type(key) is int)
        check(obs == self.fields.setdefault(tag, obs), ("field sites", obs))
        if tag == 44:
            q, a, b, c, d, e = (pc for _, pc in obs)
            lo, hi = self.bounds["R"]
            check(lo <= a and a + 12 <= hi, ("field loads outside dispatcher", obs))
            self.load_words = tuple(self.u32(a + i) for i in (0, 4, 8))
            verify_loads(self.load_words, self.load_role)
            if self.layout == "original":
                check((a, b, c, d, e) == (0x3E7DF0, 0x3E7DF0, 0x3E7DF4, 0x3E7DF4, 0x3E7DF8), "reference loads")
            else:
                check((b, c, d, e) == (a, a + 4, a + 8, a + 8), ("paired reads", q, obs))
        self.observed[tag] += 1

    def report(self, negative):
        self.run(negative, require_entry="E" in SPLIT[self.layout])
        check(self.observed == {44: 11, 56: 6}, self.observed)
        test, rejected = TestCase(), 0
        for tag in (44, 56):
            seq = self.orders[tag]
            print("path", self.layout, self.path.name, tag, self.observed[tag],
                  *[f"{k}@{site:#x}->{pc:#x}" for k, site, pc in seq])
            if negative:
                for i, (_, site, pc) in enumerate(seq):
                    with test.assertRaisesRegex(AssertionError, "call chain"):
                        verify_chain(seq[:i] + seq[i + 1:], self.layout, tag)
                    with test.assertRaisesRegex(AssertionError, "BL target"):
                        verify_branch(self.u32(site) ^ 1, site, pc)
                    rejected += 2
        print("loads", *map(hex, self.load_words))
        if negative:
            for i in range(3):
                bad = list(self.load_words)
                bad[i] ^= 1
                with test.assertRaisesRegex(AssertionError, "load words"):
                    verify_loads(tuple(bad), self.load_role)
                rejected += 1
        print("edge and load negatives", rejected)


class Late(Boundary):
    replacement = None

    def lookup(self, u, op, p, n, v, _):
        super().lookup(u, op, p, n, v, _)
        if self.active and self.replacement is not None:
            assert self.log[-1] == "registry" and self.tag in (44, 56)
            self.hits += 1
            assert self.hits == 1
            assert self.payload(self.event) == self.raw
            assert self.raw[:8] == self.replacement[:8]
            self.m.wr(self.event + 8, self.replacement[8:])
            assert self.payload(self.event) == self.replacement

    def trial(self):
        self.start()
        control, batches = inputs()
        self.step(*control)
        self.drain_batch()
        for tag, idx, alt_idx, offsets in [(44, 0, 3, [8, 16, 24, 28, 32, 33]), (56, 1, 2, [8, 12, 13])]:
            old_data, old = batches[0][idx]
            new_data, new = batches[1][alt_idx]
            assert all(old[i:j] != new[i:j] for i, j in zip(offsets, offsets[1:]))
            self.hits = 0
            self.replacement = new
            self.step(old_data, old)
            assert self.hits == 1 and self.pending == [old] and len(self.tables[tag]) == 1
            self.drain_batch()
            self.replacement = None
            self.step(new_data, new)
            assert self.pending == [new] and len(self.tables[tag]) == 2
            self.drain_batch()
        assert self.observed == {44: 2, 56: 2}
        print("late input kept original fields, separate decode used new fields for 44 and 56")


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--late", action="store_true")
    labels = ("dispatch", "dispatch-w24", "effect", "both")
    for label in labels:
        p.add_argument("--" + label, type=Path, action="append", default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    groups = [getattr(args, label.replace("-", "_")) for label in labels]
    machines = player_elf_machines(*groups)
    if any(m != 183 for m in machines.values()):
        p.error("expected Android ARM64")
    if not machines:
        p.error("supply at least one player")
    plan = [(None, "original")]
    for group, label in zip(groups, labels, strict=True):
        for path in group:
            legacy = label in ("dispatch", "dispatch-w24")
            check(rustc_196(path) == legacy, "build role")
            version = "1.96.0" if legacy else "1.99.1"
            check("rustc version " + version + " " in subprocess.check_output(
                ["readelf", "-p", ".comment", path], text=True
            ), "unexpected player compiler")
            plan.append((path, label))
    for path, layout in plan:
        sample = Boundary(path, layout)
        print("image", layout, sha256(sample.m.data).hexdigest())
        sample.report(args.negative)
        del sample
        gc.collect()
        if args.late:
            control = Late(path, layout)
            control.trial()
            del control
            gc.collect()
    print("PASS", len(machines), "players plus Android original")


if __name__ == "__main__":
    main()
