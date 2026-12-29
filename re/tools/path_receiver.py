#!/usr/bin/env python3
"""Enter the ordinary layout callback and bind nine path failures to source sites.

Use synthetic manager returns, ID lists, position, TLS, Vec capacity and seen
insertion. Run the actual Weak and RefCell operations; stop at panic entry.
The address passed to calculate_paths could be &Self or an explicit &Weak.
Co-located grow symbols identify a type set, not the type of either call site.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

import capstone as cs
from android_grid import symbols
from campaign_dispatch import calls as linux_calls
from campaign_layout_edges import ORIGINALS, Layout, Stop, open_player, originals, q
from grid_sites import GROW_TYPES, grow
from level_place_sites import players, refs
from linux_oracle import _require as check
from macos_symbols import Mach
from player_machine import AX, CX, DI, DX, IP, R8, SI, SP, rustc_196
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm

SOURCE = b"src/graphwar_path_calculator.rs"
# Ordinary callback, calculate_paths, soldier, team, pos, obstacle, get_all_positions, TLS.
# fmt: off
ORIG = {
    "linux": (0x4661A0, 0x467530, 0x46E580, 0x46E7A0, 0x46C9E0, 0x46EBE0, 0x3C66A0, 0x467572),
    "windows": (0x1800D6CB0, 0x18004D490, 0x180052470, 0x180053910, 0x180051C30, 0x180052EC0, 0x1800D9FD0, 0x18004D514),
    "android": (0x3DB8A8, 0x3DCA1C, 0x4A2D38, 0x4A43DC, 0x4A25AC, 0x4A4B68, 0x3B8348, 0x3DCA60),
    "mac_x86": (0x17B130, 0x13FB60, 0x72A40, 0x71CB0, 0x73200, 0x73010, 0x1929D0, 0x13FBA0),
    "mac_arm": (0x81D9C, 0x11E8A0, 0x26F50, 0x25E40, 0x27910, 0x276A0, 0x96D48, 0x11E8E8),
}
SITES = [(45,108),(49,38),(59,108),(60,113),(65,45),(66,48),(86,37),(86,70),(105,71)]
PREVIOUS = [(33,90),(35,29),(40,26),(43,26),(45,40),(46,48),(56,35),(56,61),(63,35)]
LIMIT = (1 << 63) - 1
# Missing return or injected borrow limit. Columns are event prefix,
# seed increments, and (position Rc, borrow, obstacle Rc, borrow) before unwind.
# P/O = position/obstacle manager, I = IDs, G = grow, L = origin,
# S = seen.insert. Empty acceptance also calls A/B = soldier/team.
CASES = {
    "outer":      ("P",         0, (3,0,3,0)),
    "outer_max":  ("P",         1, (4,LIMIT,3,0)),
    "inner":      ("PIP",       1, (4,1,3,0)),
    "grid":       ("PIPO",      1, (5,1,3,0)),
    "inner_max":  ("PIPO",      2, (5,LIMIT,4,0)),
    "target_max": ("PIPOI",     2, (5,LIMIT,4,0)),
    "start_max":  ("PIPOIG",    3, (5,LIMIT,4,0)),
    "start":      ("PIPOIGL",   3, (5,2,4,0)),
    "grid_max":   ("PIPOIGLSG", 3, (5,1,4,LIMIT)),
}
# fmt: on


def verify(actual, role):
    expected = PREVIOUS if role == "tuple" else SITES
    groups = ((0, 9),) if role != "player" else ((0, 6), (6, 8), (8, 9))
    check(len(actual) == len(set(actual)) == 9, "nine distinct locations")
    shifts = []
    for a, b in groups:
        d = 0 if role == "original" else actual[a][0] - expected[a][0]
        check(
            actual[a:b] == [(r + d, c) for r, c in expected[a:b]],
            ("site group", role, actual, a, b),
        )
        shifts.append(d)
    check(actual == sorted(actual), ("order", role, actual))
    return shifts


def scan(m, calc, tag, table, arm64):
    if table:
        n = min(p for p, _ in table if p > calc) - calc
    elif tag == "linux":
        n = 0x468A47 - calc  # FDE end
    elif tag == "windows":
        n = min(a for a in m.text if a > calc) - calc
    elif tag == "android":
        [n] = [sz for a, sz, _ in symbols(m) if a == calc]
    else:
        n = len(m.image.span(calc))
    decoder = (
        cs.Cs(cs.CS_ARCH_ARM64, 0) if arm64 else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    decoder.detail = True
    code = list(decoder.disasm(m.rd(calc, n), calc))
    regions = list(m.uc.mem_regions())

    def mapped(p, n):
        return any(lo <= p and p + n - 1 <= hi for lo, hi, _ in regions)

    locs = {}
    # Collect only local references, then bind each one to a live failure below.
    for pc, slot in refs(code, arm64):
        if mapped(slot, 24):
            p, n, row, col = unpack("<QQII", m.rd(slot, 24))
            if n == len(SOURCE) and mapped(p, n) and m.rd(p, n) == SOURCE:
                check(slot not in locs, ("repeated source reference", pc))
                locs[slot] = (row, col)
    calls = {}
    for i in code:
        if i.mnemonic in ("call", "bl", "blr"):
            op = i.operands[0]
            if op.type == cs.CS_OP_IMM:
                target = op.imm
            elif (
                not arm64
                and op.type == cs.CS_OP_MEM
                and i.reg_name(op.mem.base) == "rip"
            ):
                target = m.rq(i.address + i.size + op.mem.disp)
            else:
                target = None
            calls[i.address] = target
    return decoder, code, locs, calls


def init_tls(tag, m, code, calls, one):
    # Simulate an initialized TLS key in the player. Intercept only
    # the actual key lookup; leave seed increments in the guest.
    [first, tls, *_] = calls
    if tag == "windows":
        [_, guard, tls, *_] = calls
        check(
            calls[guard] == one("::thread_local::guard::windows::enable")
            and calls[tls] == one("TlsGetValue"),
            "TLS key",
        )
        [load] = [
            i
            for i in code
            if i.address == guard + 5
            and i.mnemonic == "mov"
            and i.op_str.startswith("rax, qword ptr [rip")
        ]
        obj = m.rq(load.address + load.size + load.operands[1].mem.disp)
        check(m.rq(obj) != 0 and m.rq(obj + 24) & 0xFFFFFFFF == 0, "uninitialized key")
        m.wr(obj, q(0))
        m.wr(obj + 24, pack("<I", 2))
    if tag == "android":
        init = [i for i in code if first < i.address < tls]
        [load] = [i for i in init if i.mnemonic == "ldar"]
        reg = load.op_str.split("[")[-1].split("]")[0]
        [page] = [
            i for i in init if i.mnemonic == "adrp" and i.op_str.startswith(reg + ",")
        ]
        [add] = [
            i
            for i in init
            if i.mnemonic == "add" and i.op_str.startswith(f"{reg}, {reg},")
        ]
        key = page.operands[1].imm + add.operands[2].imm
        check(
            page.address < add.address < load.address and m.rq(key) == 0, "Android TLS"
        )
        m.wr(key, q(3))
    return tls


class Receiver:
    hook = Layout.hook

    def __init__(self, tag, m, role, table=()):
        self.tag, self.m = tag, m
        self.arm = tag in ("android", "mac_arm")
        if self.arm:
            self.sp, self.pc = arm.UC_ARM64_REG_SP, arm.UC_ARM64_REG_PC
            self.first = self.receiver = self.result = arm.UC_ARM64_REG_X0
            self.out, self.id_reg = arm.UC_ARM64_REG_X8, arm.UC_ARM64_REG_X1
        else:
            self.sp, self.pc, self.result = SP, IP, AX
            self.first, self.receiver, self.id_reg = (
                (CX, DX, R8) if tag == "windows" else (DI, SI, DX)
            )
            self.out = self.first
        self.install(role, table)
        self.rc, self.pos, self.obs, self.sold, self.team = [
            m.alloc(192) for _ in range(5)
        ]
        self.env, self.captured, self.seeds, self.entity = [
            m.alloc(24) for _ in range(4)
        ]
        m.wr(self.captured, q(self.rc))
        m.wr(self.env, q(self.captured))
        m.wr(self.entity, q(7))
        empty = m.alloc(32)
        m.wr(empty, b"\xff" * 32)
        m.wr(self.sold + 48, q(empty, 0, 0, 0, 12345, 67890))
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.weak, begin=self.rc + 8, end=self.rc + 15)

    def install(self, role, table):
        m, tag = self.m, self.tag

        def one(suffix):
            [pc] = {a for a, s in table if s.endswith(suffix)}
            return pc

        if table:
            legacy = any(
                n.endswith("::GraphwarPathCalculator::calculate_paths")
                for _, n in table
            )

            def method(suffix):
                return one(suffix.replace(">::", "::") if legacy else suffix)

            calc = method("::GraphwarPathCalculator>::calculate_paths")
            get = method("::GraphwarPlanePosManager>::get_position")
            borrow = one("core::cell::panic_already_mutably_borrowed")
            unwrap = one("core::option::unwrap_failed")
        else:
            get, calc, *_, borrow, unwrap = ORIGINALS[tag]
        decoder, code, self.locs, calls = scan(m, calc, tag, table, self.arm)
        self.sites = sorted(self.locs.values())
        offsets = verify(self.sites, role)
        check(role in ("original", "player", "tuple"), "role")

        def targets(entry):
            if tag == "linux" and table:
                return [dst for pc, slot, dst in linux_calls(m, entry)][:3]
            return [
                i.operands[0].imm
                for i in decoder.disasm(m.rd(entry, 240), entry)
                if i.mnemonic in ("call", "bl") and i.operands[0].type == cs.CS_OP_IMM
            ][:3]

        if table:
            tls = init_tls(tag, m, code, calls, one)
            if legacy:
                entries = {
                    p
                    for p, n in table
                    if n.endswith(
                        "::GraphwarLevelGenerator::generate_level::{{closure}}"
                    )
                }
                [entry] = [p for p in entries if targets(p)[:1] == [calc]]
            else:
                entry = one("::GraphwarLevelGenerator>::generate_level::{closure#1}")
            calc2, sold, team = targets(entry)
            pos = next(iter(calls.values()))
            [ids, pos2, obs] = [v for k, v in calls.items() if k > tls][:3]
            check(
                calc2 == calc
                and pos == pos2
                and ids == method("::GraphwarPlanePosManager>::get_all_positions"),
                "entry calls",
            )
            for pc, name in (
                (sold, "Soldier"),
                (team, "Team"),
                (pos, "PlanePos"),
                (obs, "Obstacle"),
            ):
                check(
                    any(
                        a == pc
                        and "GraphwarModuleContainer" in n
                        and "get_module_wk" in n
                        and (legacy or n.endswith(f"::Graphwar{name}Manager>"))
                        for a, n in table
                    ),
                    ("manager site", name, pc),
                )
        else:
            entry, calc2, sold, team, pos, obs, ids, tls = ORIG[tag]
            check(
                targets(entry) == [calc, sold, team] and calc2 == calc, "original entry"
            )
        self.entry = entry
        # The origin lookup is bracketed by two direction grows and
        # seen.insert followed by initial stack growth.
        dests = list(calls.values())
        [_, idx] = [k for k, dst in enumerate(dests) if dst == get]
        grow_pc, b, seen, d = dests[idx - 2 : idx] + dests[idx + 1 : idx + 3]
        check(
            grow_pc == b == d
            and grow_pc
            and seen
            and grow_pc != seen
            and dests.count(grow_pc) == 6,
            ("growth", tag, grow_pc, dests.count(grow_pc)),
        )
        type_label = "legacy or stripped"
        if not table:
            # Six calls in each original. Only the Mach-O names retain generic arguments.
            check(
                grow_pc
                == {
                    "linux": 0x460D00,
                    "windows": 0x1801A3CB0,
                    "android": 0x3ED7B0,
                    "mac_x86": 0x594C70,
                    "mac_arm": 0x4C7FC8,
                }[tag],
                "original grow",
            )
        if tag.startswith("mac"):
            type_label = "V32 and Vector2D<i32>"
            mach = Mach(m.image.arch, m.image.data, extra_crates=(b"",))
            aliases = {n for n, pcs in mach.names.items() if grow_pc in pcs}
            check(not mach.names.get(grow("(i32, i32)")), "additional tuple grow")
            check(aliases == set(map(grow, GROW_TYPES)), "original Vec aliases")
        elif table and not legacy:
            aliases = {n for p, n in table if p == grow_pc and n.endswith("::grow_one")}
            direction = "(i32, i32)" if role == "tuple" else GROW_TYPES[0]
            type_label = "V32 and " + direction
            check(
                aliases
                == {
                    grow(direction),
                    grow(GROW_TYPES[1].replace("graphwarrust", "gw2_rebuild")),
                },
                ("player Vec aliases", aliases),
            )
        self.hook(calc, self.calculate)
        for key, pc in zip("POAB", [pos, obs, sold, team], strict=True):
            self.hook(pc, lambda u, key=key: self.lookup(u, key))
        self.hook(ids, self.enumerate_ids)
        self.hook(get, self.start)
        self.hook(grow_pc, self.reserve)
        self.hook(seen, self.insert)
        self.hook(borrow, lambda u: self.panic(u, "borrow"))
        self.hook(unwrap, lambda u: self.panic(u, "unwrap"))
        for pc, dst in calls.items():
            if pc == tls or (tag in ("windows", "android") and dst == calls[tls]):
                m.uc.hook_add(UC_HOOK_CODE, self.tls, begin=pc, end=pc)
        print(
            f"{role} {tag} path={calc:#x} grow={grow_pc:#x} {type_label}",
            "shifts",
            offsets,
            "sites",
            self.sites,
        )

    def weak(self, u, _, address, size, value, _data):
        check(size == 8 and address == self.rc + 8, "weak update")
        self.counts.append(value)

    def tls(self, u, pc, size, _):
        u.reg_write(self.result, self.seeds)
        u.reg_write(self.pc, pc + size)
        self.tls_count += 1

    def reserve(self, u):
        m = self.m
        p = u.reg_read(self.first)
        self.events += "G"
        check(m.rq(p) == m.rq(p + 16) == 0, "initial grow")
        m.wr(p, q(4, m.alloc(32)))
        self.grows.append(p)
        if self.case == "start_max":
            m.wr(self.pos + 16, q(LIMIT))
        return 0

    def insert(self, u):
        # No membership check is reached before the obstacle borrow.
        self.events += "S"
        return 0

    def start(self, u):
        self.events += "L"
        m = self.m
        check(
            u.reg_read(self.receiver) == self.pos + 24
            and u.reg_read(self.id_reg) & 0xFFFFFFFF == 7,
            "origin argument",
        )
        [p] = self.grows
        check(
            m.rq(p + 16) == 2 and m.rd(m.rq(p + 8), 16) == pack("<iiii", 0, 1, 0, -1),
            "vertical moves",
        )
        out = u.reg_read(self.out)
        m.wr(out, pack("<Qddd", self.case != "start", 0.75, -1.5, 0.5))
        return out

    def enumerate_ids(self, u):
        outer = "I" not in self.events
        self.events += "I"
        loan = 1 if outer else LIMIT if self.case == "target_max" else 2
        check(
            u.reg_read(self.receiver) == self.pos + 24
            and self.m.rq(self.pos + 16) == loan,
            "enumeration",
        )
        out = u.reg_read(self.out)
        # A single synthetic origin, then no occupants. Only the
        # target loan case needs the inner loop to execute.
        include = self.case != "empty" if outer else self.case == "target_max"
        self.m.wr(out, q(1, self.entity, 1) if include else q(0, 4, 0))
        return out

    def calculate(self, u):
        self.base = u.reg_read(self.sp) + (0 if self.arm else 8)
        self.receiver_ptr = u.reg_read(self.receiver)
        self.ret = u.reg_read(self.out)
        self.local(self.receiver_ptr)
        check(self.ret != self.receiver_ptr, "hidden out")

    def local(self, p):
        off = p - self.base
        check(
            0 <= off < 512
            and off % 8 == 0
            and self.m.rq(p) == self.rc
            and self.m.rq(self.rc + 8) == 4,
            "Weak slot",
        )

    def lookup(self, u, k):
        self.events += k
        m = self.m
        ptr = u.reg_read(self.first)
        self.local(ptr)
        if k in "PO":
            check(ptr == self.receiver_ptr, "path receiver")
        else:
            if k == "A":
                self.outer_ptr = ptr
                check(ptr not in (self.receiver_ptr, self.ret), "outer receiver")
                check(
                    m.rq(self.ret + 24) == 0 and m.rq(self.pos + 16) == 0,
                    "empty path result",
                )
            else:
                check(
                    ptr == self.outer_ptr and m.rq(self.sold + 16) == 1, "team argument"
                )
        p = {"P": self.pos, "O": self.obs, "A": self.sold, "B": self.team}[k]
        case = self.case
        if k == "O":
            check(m.rq(self.pos + 16) == 1, "outer loan")
            if case == "grid":
                return 0
            if case == "grid_max":
                m.wr(self.obs + 16, q(LIMIT))
            if case in ("inner_max", "target_max"):
                m.wr(self.pos + 16, q(LIMIT - (case == "target_max")))
        elif k == "P":
            first = self.events == "P"
            check(m.rq(self.pos + 16) == (0 if first else 1), "position manager")
            if case == ("outer" if first else "inner"):
                return 0
            if case == "outer_max":
                m.wr(self.pos + 16, q(LIMIT))
        m.wr(p, q(m.rq(p) + 1))
        return p

    def panic(self, u, kind):
        ptr = u.reg_read(self.first)
        check(ptr in self.locs, ("Location", kind, ptr))
        raise Stop(kind, self.locs[ptr])

    def run(self, case):
        m = self.m
        self.case = case
        self.events, self.counts, self.grows, self.tls_count = "", [], [], 0
        for p in (self.rc, self.pos, self.obs, self.sold, self.team):
            m.wr(p, q(3, 2, 0))
        m.wr(self.seeds, q(12345, 67890, 1))
        try:
            vote = m.invoke(self.entry, self.env)
        except Stop as exc:
            kind, loc = exc.args
            expected = self.sites[list(CASES).index(case)]
            check(
                loc == expected
                and kind == ("borrow" if case.endswith("_max") else "unwrap"),
                ("failure", case, kind, loc),
            )
            events, delta, depths = CASES[case]
            actual = tuple(m.rq(p + i) for p in (self.pos, self.obs) for i in (0, 16))
            check(
                actual == depths and self.events == events and self.counts == [3, 4],
                ("prefix", case, actual, self.events, self.counts),
            )
            if case == "grid_max":
                directions, stack = self.grows
                check(
                    directions != stack
                    and m.rd(m.rq(stack + 8), 8) == pack("<ii", 1, -3),
                    "initial stack cell",
                )
        else:
            check(
                case == "empty"
                and self.events == "PIAB"
                and self.counts == [3, 4, 3, 2],
                "empty return",
            )
            if self.tag == "windows":
                vote = vote[0]
            check(vote & 255 == 1, "accept")
            for p in (self.rc, self.pos, self.obs, self.sold, self.team):
                check(m.rd(p, 24) == q(3, 2, 0), "outstanding references")
            delta = 1
            print(
                "ordinary slots",
                hex(self.outer_ptr - self.base),
                hex(self.receiver_ptr - self.base),
                "weak",
                self.counts,
            )
        fetches = delta if self.tag in ("android", "windows") else int(bool(delta))
        check(
            self.tls_count == fetches and m.rq(self.seeds) == 12345 + delta,
            ("seed trace", case, self.tls_count, m.rq(self.seeds)),
        )


def controls(probe, role):
    def reject(reason, fn, *args):
        try:
            fn(*args)
        except AssertionError as exc:
            error = exc.args[0]
            check(
                (error[0] if isinstance(error, tuple) else error) == reason,
                ("wrong rejection", reason, exc),
            )
        else:
            raise AssertionError(("negative accepted", reason))

    wrong = list(probe.sites)
    row, col = wrong[0]
    wrong[0] = (row, col + 1)
    reject("site group", verify, wrong, role)
    # Keep all source coordinates but swap the IDs on the two position
    # failures. An unordered scan would still accept the labels.
    p, q = (
        next(p for p, v in probe.locs.items() if v == probe.sites[i]) for i in (0, 2)
    )
    probe.locs[p], probe.locs[q] = probe.locs[q], probe.locs[p]
    reject("failure", probe.run, "inner")
    probe.locs[p], probe.locs[q] = probe.locs[q], probe.locs[p]
    # Deliberately alias the two Weak handles at the soldier getter.
    original = probe.lookup

    def alias(u, k):
        if k == "A":
            u.reg_write(probe.first, probe.receiver_ptr)
        return original(u, k)

    probe.lookup = alias
    reject("outer receiver", probe.run, "empty")
    probe.lookup = original


def exercise(tag, m, role, negative, table=()):
    probe = Receiver(tag, m, role, table)
    probe.run("empty")
    for case in CASES:
        probe.run(case)
    if negative:
        controls(probe, role)
    print("empty=1 panic=9 missing=4 borrow=5")


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--negative", action="store_true")
    ap.add_argument("--originals-only", action="store_true")
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument(
        "--tuple-player",
        type=Path,
        action="append",
        default=[],
        help="V32 keys and tuple directions",
    )
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    paths = args.player + args.tuple_player
    if bool(paths) == args.originals_only:
        ap.error("supply --player or --tuple-player or explicitly use --originals-only")
    tags = players(paths)
    seen = []
    for tag, m, _, _ in originals():
        exercise(tag, m, "original", args.negative)
        seen.append(tag)
        del m
        gc.collect()
    check(len(seen) == 5 and set(seen) == set(ORIG), "five original images")
    for p in paths:
        tag, m, table = open_player(p)
        check(tag == tags[p] and table, ("platform or symbols", p))
        if any(
            n.endswith("::GraphwarPathCalculator::calculate_paths") for _, n in table
        ):
            check(tag == "linux" and rustc_196(p), "unexpected legacy player")
        if tag != "linux":
            print(tag, sha256(p.read_bytes()).hexdigest())
        exercise(
            tag,
            m,
            "tuple" if p in args.tuple_player else "player",
            args.negative,
            table,
        )
        del m
        gc.collect()
    if args.negative:
        print("rejected per image: column, swapped panic labels, aliased receiver")
    print(
        f"PASS originals=5 players={len(args.player)} tuple_controls={len(args.tuple_player)}"
    )


if __name__ == "__main__":
    main()
