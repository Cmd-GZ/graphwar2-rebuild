#!/usr/bin/env python3
"""Account for the Linux x86_64 next_turn FDE and two deferred-erasure routes.

This is a comparison of specific 1.96 release shapes. All instructions, branch
destinations and call-site tables are checked. A private guest transfers control
at call sites to the recorded cleanup pads without running the system unwinder.
"""

import re
import subprocess
from argparse import ArgumentParser
from collections import Counter, defaultdict
from copy import copy
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from capstone import CS_GRP_JUMP, CS_OP_IMM
from linux_history_contracts import CS, normalized, relative
from linux_history_names import LINUX, pinned
from linux_oracle import LinuxOracle
from manager_callbacks import seed_map
from player_machine import AX, DI, DX, IP, SI, SP, player_elf_machines, rustc_196
from string_info_unwind import resume_target
from turn_lifetime_oracle import EmptyClient, turn_room
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_R12 as R12
from v3_gap_b6_backend_drop import Elf, parse_elf_eh_frame, parse_lsda, resolve_x64_call


class ElfView:
    def __init__(self, path):
        self.path = path
        self.ref = path == LINUX
        self.e = Elf(str(path))
        e = self.e
        self.rels = e.relative_relocs()
        names = defaultdict(set)
        if self.ref:
            pinned(path)
            assert self.rels[0x9BAC98] == 0x3C2530
            self.base = 0x463DA0
        else:
            for line in subprocess.check_output(
                ["nm", "-aC", "--defined-only", path], text=True
            ).splitlines():
                parts = line.split(None, 2)
                if len(parts) == 3 and parts[1] in ("t", "T", "b", "B"):
                    names[int(parts[0], 16)].add(parts[2])
            [self.base] = [
                a
                for a, n in names.items()
                if any(
                    s.replace(">::", "::").endswith(
                        "::graphwar_turn_manager::GraphwarTurnManager::next_turn"
                    )
                    for s in n
                )
            ]
        self.names = names
        sec = e.sec(".eh_frame")
        self.fdes = parse_elf_eh_frame(e.data, sec["offset"], sec["size"], sec["addr"])
        a, b, self.lsda = self.fdes[self.base]
        self.pad = parse_lsda(e.read(self.lsda, 4096), a, self.lsda)
        self.ins = list(CS.disasm(e.read(a, b - a), a))
        self.norm = normalized(self.ins)
        assert len(self.norm) == b - a
        self.ops = {i.address - a: i for i in self.ins}

    def landing(self, i):
        sites = [
            (p - self.base if p else None, q)
            for a, b, p, q in self.pad
            if a <= i.address < i.address + i.size <= b
        ]
        return sites[0] if sites else None


# Names apply to the symbol-bearing reconstruction. The pinned addresses are
# direct targets in the original image or the results of its RELATIVE slots.
CALLEES = {
    0x46D6A0: "::GraphwarLifeManager>",
    0x454950: "::GraphwarLifeManager>::get_alive",
    0x82FE80: "::RawVec<u32>>::grow_one",
    0x3D3530: "::GraphwarEventQueue>::add_event",
    0x47DEC0: "::hash_one::<&u32>",
    0x486F20: "::TurnHolder>::{closure#0}>",
    0x528070: "__rustc::__rust_dealloc",
    0x526390: "::GraphwarLifeManager>>>::drop_slow",
    0x46D040: "::GraphwarTickHandler>",
    0x46E140: "::GraphwarModeManager>",
    0x5262D0: "::GraphwarModeManager>>>::drop_slow",
    0x525CB0: "::GraphwarTickHandler>>>::drop_slow",
    0x9252F0: "core::cell::panic_already_borrowed",
    0x925320: "core::cell::panic_already_mutably_borrowed",
    0x925410: "core::option::unwrap_failed",
    0x8F5CC0: "::Mutex>::lock_contended",
    0x907300: "std::panicking::panic_count::is_zero_slow_path",
    0x925430: "core::result::unwrap_failed",
    0x8F5DB0: "::Mutex>::wake",
    0x9254BF: "core::panicking::panic_bounds_check",
    0x47CDA0: "::GraphwarTurnData>>",
    0x47D4D0: "::GraphwarTurnData>>>",
    0x9254AB: "core::panicking::panic_in_cleanup",
    0x94B340: None,  # _Unwind_Resume, checked from the PLT in run_sim()
}
LOCATIONS = [
    (362, 26),
    (285, 62),
    (294, 46),
    (287, 50),
    (268, 109),
    (261, 109),
    (262, 45),
    (344, 105),
    (345, 41),
    (347, 105),
    (350, 38),
    (351, 41),
    (269, 46),
    (283, 78),
    (320, 70),
]


def destinations(a, b, rp):
    target = {}
    for p, q in rp.items():
        i, j = a.ops[p], b.ops[q]
        if i.mnemonic != "call":
            continue
        dst, slot = resolve_x64_call(i, a.rels)
        pc, got = resolve_x64_call(j, b.rels)
        if dst == 0x454950:
            assert slot is None and got and (p, q) in ((0x216, 0x219), (0x423, 0x423))
        else:
            assert bool(slot) == bool(got)
        suffix = CALLEES[dst]
        if suffix:
            [name] = b.names[pc]
            assert name.endswith(suffix), (hex(dst), name)
            if dst == 0x486F20:
                assert "::remove_entry::" in name
            if dst in (0x47CDA0, 0x47D4D0):
                assert "::MutexGuard<" in name
            if suffix.endswith("Manager>") or suffix.endswith("Handler>"):
                assert "::get_module_wk::" in name
        assert target.setdefault(dst, pc) == pc
    assert target.keys() == CALLEES.keys() and len(set(target.values())) == len(target)
    return target


def data(v, poison):
    # Check all 25 non-call RIP-relative references including the six-way switch.
    loc = []
    panic = []
    vtables = []
    for off, ins in v.ops.items():
        if ins.mnemonic == "call" or (p := relative(ins)) is None:
            continue
        if ins.mnemonic == "mov":
            panic.append(v.rels[p])
        elif off == 0x73E:
            order = tuple(p + x - v.base for x in unpack("<6i", v.e.read(p, 24)))
            assert order == (0x74E, 0x772, 0x760, 0x769, 0x757, 0x851)
        elif p not in v.rels:
            assert v.e.read(p, 43) == b"called `Result::unwrap()` on an `Err` value"
        elif ins.op_str.startswith("rcx,"):
            vtables.append(p)
            assert v.rels[p] == poison and unpack("<QQ", v.e.read(p + 8, 16)) == (16, 8)
        else:
            length, line, col = unpack("<QII", v.e.read(p + 8, 16))
            assert v.e.read(v.rels[p], length) == b"src/graphwar_turn_manager.rs"
            loc.append((line, col))
    assert len(vtables) == 2 and len(set(vtables)) == 1
    assert len(panic) == 5 and len(set(panic)) == 1
    if v.ref:
        assert panic[0] == 0x9C3988 and loc == LOCATIONS
    else:
        assert "std::panicking::panic_count::GLOBAL_PANIC_COUNT" in v.names[panic[0]]
        assert len(set(loc)) == len(LOCATIONS)
        assert [sorted(loc).index(k) for k in loc] == [
            sorted(LOCATIONS).index(k) for k in LOCATIONS
        ]


def positions(a, b):
    # Each pair is original offset to candidate offset. One original alignment
    # NOP is the only unmapped instruction, and is checked on its own.
    assert (len(a.ops), len(b.ops)) == (698, 697), (len(a.ops), len(b.ops))
    assert (len(a.norm), len(b.norm)) == (3126, 3120), (
        "expected dual-output FDE extents",
        len(a.norm),
        len(b.norm),
    )
    moved = {0x110: 0x2B1, 0x2F6: 0x110, 0x2FA: 0x114, 0x8A1: 0x26E, 0x8A6: 0x273}
    assert a.ops[0x326].mnemonic == "nop" and a.ops[0x326].size == 10
    role = dict(
        zip(
            sorted(a.ops.keys() - moved.keys() - {0x326}),
            sorted(b.ops.keys() - set(moved.values())),
            strict=True,
        )
    )
    role.update(moved)
    assert len(b.ops) == len(set(role.values()))
    assert all(x in a.ops and y in b.ops for x, y in role.items())
    return role


def compare(a, b):
    rp = positions(a, b)

    def pos(offset):
        return rp[offset - a.base] + b.base

    ends = {i.address + i.size: k for k, i in a.ops.items()}

    def end(y):
        j = b.ops[rp[ends[y]]]
        return j.address + j.size

    assert [(pos(x), end(y), pos(d) if d else 0, f) for x, y, d, f in a.pad] == b.pad
    assert len(a.pad) == 39
    for image in (a, b):
        assert image.e.read(image.lsda, 7) == bytes.fromhex("ff9bec0101e501")
        assert image.e.read(image.lsda + 236, 2) == b"\x7f\0"
        assert len(image.pad) == 39 and sum(x[3] == 1 for x in image.pad) == 7
    target = destinations(a, b, rp)
    data(a, 0x47D4D0)
    data(b, target[0x47D4D0])
    counts = Counter()
    for p, q in rp.items():
        i, j = a.ops[p], b.ops[q]
        assert i.mnemonic == j.mnemonic, (hex(p), hex(q), i.mnemonic, j.mnemonic)
        if i.mnemonic == "nop":
            assert (p + i.size) % 16 == (q + j.size) % 16
            cat = "nop"
        elif i.mnemonic == "call":
            cat = "call"
        elif i.group(CS_GRP_JUMP):
            if p == 0x74C:
                assert i.op_str == j.op_str == "rax"
            else:
                assert i.operands[0].type == j.operands[0].type == CS_OP_IMM
                x = i.operands[0].imm - a.base
                y = j.operands[0].imm - b.base
                assert (x, y) == {
                    0x2A2: (0x110, 0x118),
                    0x2FE: (0x114, 0x110),
                    0xADF: (0xAFD, 0xB9F),
                }.get(p, (x, rp[x])), (hex(p), hex(q), hex(x), hex(y), hex(rp[x]))
            assert j.size - i.size == (3 if p == 0xADF else 0)
            cat = "jump"
        elif relative(i) is not None:
            assert normalized([i]) == normalized([j])
            cat = "rip"
        elif i.bytes == j.bytes:
            cat = "same"
        else:
            assert 0xCC <= p <= 0x2CB
            table = {"r12d": "ebp", "r12w": "bp", "r12": "rbp", "rbp": "r12"}
            op = re.sub(r"\b(r12d|r12w|r12|rbp)\b", lambda m: table[m[1]], i.op_str)
            assert op == j.op_str and op != i.op_str, (
                hex(p),
                hex(q),
                i.op_str,
                j.op_str,
            )
            cat = "reg"
        counts[cat] += 1
        counts[cat + ".delta"] += j.size - i.size
        counts[cat + ".n"] += i.size

    # The unpaired original NOP ends exactly at the next aligned block.
    counts["nop"] += 1
    counts["nop.n"] += 10
    counts["nop.delta"] -= 10
    result = {
        k: (counts[k], counts[k + ".n"], counts[k + ".n"] + counts[k + ".delta"])
        for k in ["same", "reg", "rip", "call", "jump", "nop"]
    }
    assert result == {
        "same": (456, 1934, 1934),
        "reg": (18, 74, 74),
        "rip": (25, 175, 175),
        "call": (56, 324, 326),
        "jump": (129, 509, 512),
        "nop": (14, 110, 99),
    }, result
    assert sum(row[1] for row in result.values()) == len(a.norm) == 3126
    assert sum(row[2] for row in result.values()) == len(b.norm) == 3120
    assert (
        sha256(a.norm).hexdigest()
        == "e7c711a8ee8a42827fb9b26f14f93a82d6ad7ce13e72f9fe26b3710615fc9330"
    )
    assert (
        sha256(b.norm).hexdigest()
        == "c756067140a80076df28809ecd7ff323b2d5458feac83a010446db1d63b107c7"
    )
    print("Instruction count in original and bytes in both FDEs", result)
    print(
        "Call destinations",
        len(target),
        "LSDA rows",
        len(a.pad),
        "actions",
        sum(row[3] for row in a.pad),
    )


class Resume(Exception):
    pass


def run_sim(linux, v):
    m = EmptyClient(12281) if v.ref else turn_room(v.path, 12281)
    turn, life, q = m.managers[13], m.managers[11], m.queue
    sites = (
        (0x29C, 0x2F0, 0x8AA, 0x8C5, 0xBE6, 0xBC1, 0xC07)
        if v.ref
        else (0x2AB, 0x302, 0x8A1, 0x8BC, 0xBE0, 0xBBB, 0xC01)
    )
    state = turn, life, q, m.managers[15] + 24, m.tick + 64
    run_paths(linux, v, m, state, sites, early_lock=not v.ref)


def run_paths(linux, v, m, state, sites, *, early_lock):
    turn, life, q, mode, tick = state
    arc = m.rq(turn + 24)
    buf = m.alloc(64 * 72)
    zero, hit, pzero, phit, unlock, release, resume = sites
    resume_at, _ = resolve_x64_call(v.ops[resume], v.rels)
    assert resume_at == resume_target(m, None if v.ref else v.path, v.e)
    token = 0x14762000

    def visit(u, pc, n, _):
        i = pc - v.base
        p = u.reg_read(SP)
        if i in (zero, hit, pzero, phit):
            # The zero announcement in the player computes the lock pointer
            # even on success. Its cleanup can then skip the reload.
            assert m.rq(p + 8) == arc and m.u32(arc + 16) == 1
            assert i == (
                (phit if exists else pzero)
                if stage == "busy"
                else (hit if exists else zero)
            )
            lock = u.reg_read(R12) == arc + 16
            assert lock == (stage == "busy" or (not exists and early_lock)), (
                stage,
                exists,
                lock,
            )
            assert m.rq(life - 24) == before + 1
            assert m.rq(life - 8) == int(exists)
            assert m.rq(q + 16) == (1 if stage == "busy" else 2**64 - 1)
            pushed = unpack("<QQQ", m.rd(p + 0x28, 24))
            if not exists:
                assert pushed[0] == 4 and pushed[2] == 1 and m.u32(pushed[1]) == 101
            else:
                assert pushed == (0, 4, 0)
            if stage != "busy":
                assert unpack("<II", m.rd(u.reg_read(SI) + 8, 8)) == (
                    101,
                    1010 if exists else 0,
                )
            seen.append(("origin", hex(i), lock))
            if stage != "run":
                dest, action = v.landing(v.ops[i])
                assert dest and action == 0
                # Simulate the first exceptional edge in this frame only.
                # SP and the callee-saved registers still hold the caller's state.
                u.reg_write(AX, token)
                u.reg_write(IP, v.base + dest)
        elif i == release:
            assert not exists and stage != "run"
            assert u.reg_read(DI) == m.rq(p + 0x30)
            assert (u.reg_read(SI), u.reg_read(DX)) == (16, 4)
            seen.append(("free", 16))
        elif i == unlock:
            assert u.reg_read(R12) == arc + 16 and u.reg_read(AX) == 0
            assert m.u32(arc + 16) == 1
            assert m.rq(life - 24) == before + 1
            assert m.rq(q + 16) == int(stage == "busy") and m.rq(life - 8) == 0
            seen.append(("release lock",))
        elif i == resume:
            assert u.reg_read(DI) == token and m.u32(arc + 16) == 0
            assert m.rq(life - 24) == before
            seen.append(("resume",))
            raise Resume

    for off in [zero, hit, pzero, phit, release, unlock, resume]:
        m.uc.hook_add(UC_HOOK_CODE, visit, begin=v.base + off, end=v.base + off)
    m.uc.ctl_flush_tb()
    for exists in (False, True):
        for stage in ["run", "busy", "emit"]:
            seen = []
            before = m.rq(life - 24)
            m.wr(q + 16, pack("<5Q", stage == "busy", 64, buf, 62, 0))
            m.wr(mode, b"\1")
            m.wr(tick, pack("<I", 27))
            a, b = m.alloc(4), m.alloc(4)
            if hasattr(m, "blocks"):
                m.blocks[a] = m.blocks[b] = (4, 4)
            m.wr(a, pack("<I", 101))
            m.wr(b, pack("<I", 1010))
            m.wr(arc + 16, pack("<5QII", 0, 1, a, 1, 0, 0, 0))
            m.wr(arc + 112, b"\1")
            seed_map(linux, m, arc + 64, 40, {101: pack("<II4Q", 101, 0, 1, b, 1, 0)})
            seed_map(
                linux, m, m.rq(life + 16) + 24, 8, {1010: pack("<IB3x", 1010, exists)}
            )
            try:
                m.invoke(v.base, turn)
            except Resume:
                assert stage != "run"
            else:
                assert stage == "run" and not m.u32(arc + 16)
            print("alive", exists, stage, seen)
            assert m.rq(life - 24) == before and m.rq(life - 8) == 0
            assert m.rq(q + 16) == int(stage == "busy")
            assert seen and seen[0][0] == "origin"
            assert seen[1:] == (
                []
                if stage == "run"
                else ([] if exists else [("free", 16)])
                + [("release lock",), ("resume",)]
            )


def negative(a, b):
    # Change only the decoded observations in memory. The normalized bytes
    # are untouched, so a digest comparison alone would not reject these.
    def rejects(obj):
        try:
            compare(a, obj)
        except AssertionError:
            return
        raise AssertionError("altered observation accepted")

    obj = copy(b)
    obj.pad = list(b.pad)
    lo, hi, _, act = obj.pad[3]
    obj.pad[3] = (lo, hi, b.pad[4][2], act)
    rejects(obj)
    obj = copy(b)
    obj.rels = dict(b.rels)
    _, slot = resolve_x64_call(b.ops[0x219], b.rels)
    obj.rels[slot] = resolve_x64_call(b.ops[0x2AB], b.rels)[0]
    rejects(obj)
    for p, q in ((0xAD6, 0xAA6), (0x2B1, 0x114), (0x273, 0x26E)):
        obj = copy(b)
        obj.ops = dict(b.ops)
        obj.ops[p] = obj.ops[q]
        rejects(obj)
    print(
        "Rejected 5 changes to the LSDA, getter, cleanup branch, queue and lock records"
    )


def main():
    parser = ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument(
        "--player",
        action="append",
        required=True,
        type=Path,
        help="1.96 Linux x86_64 v0 release library",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires Python assertions")
    assert set(player_elf_machines(args.player).values()) == {62}
    linux = LinuxOracle()
    a = ElfView(LINUX)
    print(hex(a.base), sha256(a.e.data).hexdigest())
    run_sim(linux, a)
    for path in args.player:
        assert rustc_196(path)
        b = ElfView(path)
        print(hex(b.base), sha256(b.e.data).hexdigest())
        compare(a, b)
        if args.negative:
            negative(a, b)
        run_sim(linux, b)
    print("PASS original and", len(args.player), "players, 6 paths per image")


if __name__ == "__main__":
    main()
