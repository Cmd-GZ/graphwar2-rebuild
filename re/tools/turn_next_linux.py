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
from unicorn.x86_const import UC_X86_REG_R15 as R15
from unicorn.x86_const import UC_X86_REG_RBX as BX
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


def destinations(a, b, rp, *, reload_queue=False):
    target = {}
    for p, q in rp.items():
        i, j = a.ops[p], b.ops[q]
        if i.mnemonic != "call":
            continue
        dst, slot = resolve_x64_call(i, a.rels)
        pc, got = resolve_x64_call(j, b.rels)
        if dst == 0x454950:
            sites = (
                ((0x216, 0x206), (0x423, 0x403))
                if reload_queue
                else ((0x216, 0x219), (0x423, 0x423))
            )
            assert slot is None and got and (p, q) in sites
        else:
            assert bool(slot) == bool(got)
        suffix = CALLEES[dst]
        if suffix:
            if reload_queue and dst in (0x47CDA0, 0x47D4D0):
                # Both specialized drops share code with exactly the plane type.
                guard = "std::sync::poison::mutex::MutexGuard<gw2_rebuild::{}>"
                if dst == 0x47D4D0:
                    guard = "std::sync::poison::PoisonError<" + guard + ">"
                drop = "core::ptr::drop_in_place::<" + guard + ">"
                name = drop.format("graphwar_turn_manager::GraphwarTurnData")
                plane = drop.format("graphwar_plane_pos_manager::GraphwarPlanePosData")
                assert b.names[pc] == {name, plane}
            else:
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


def data(v, poison, *, reload_queue=False):
    # Check all 25 non-call RIP-relative references including the six-way switch.
    loc = []
    panic = []
    vtables = []
    for off, ins in v.ops.items():
        if ins.mnemonic == "call" or (p := relative(ins)) is None:
            continue
        if ins.mnemonic == "mov":
            panic.append(v.rels[p])
        elif off == (0x72E if reload_queue else 0x73E):
            order = tuple(p + x - v.base for x in unpack("<6i", v.e.read(p, 24)))
            assert order == (
                (0x73E, 0x762, 0x750, 0x759, 0x747, 0x83C)
                if reload_queue
                else (0x74E, 0x772, 0x760, 0x769, 0x757, 0x851)
            )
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
        if reload_queue:
            # Anchor relative lines at the lookup of the life module.
            line = loc[5][0]
            assert [(row - line, col) for row, col in loc] == [
                (94, 14),
                (26, 62),
                (40, 34),
                (29, 38),
                (6, 73),
                (0, 109),
                (1, 45),
                (86, 90),
                (87, 24),
                (89, 90),
                (90, 26),
                (91, 41),
                (9, 34),
                (25, 49),
                (68, 33),
            ]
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


# Candidate 3094 B. It reloads the queue in each arm, shifts the deferred
# vector to rsp+0x30, and forms the lock pointer later on exceptional exits.
# In original LSDA row order, pin candidate start, end and landing pad.
RELOAD_PAD = """
000:204:000 204:20c:ac8 230:23b:a81 285:290:aaa 2d8:2e3:a7b 3fd:409:ab3
55f:575:a86 614:624:a61 624:6ad:000 6ad:6b5:b45 7c1:7cc:a71 80a:815:b45
815:859:000 859:866:aed 86b:894:b83 899:8ab:b7a 8b0:8bd:b6c 8bd:8cf:000
8cf:8e3:a59 8fc:921:b2d 926:92f:a59 92f:941:000 941:960:b45 965:98b:b13
9a8:9cd:afe 9d2:9db:b13 9e0:9e6:a59 9f9:9ff:b13 a11:a23:add a25:a3d:b83
a3f:a57:add af0:afc:b66 b01:b0b:b0d b20:b2b:b66 b30:b3a:b3f b56:b61:b66
bdd:be8:c10 be8:bf0:000 bf0:c01:c10
"""

# In original branch order. The indirect switch is checked by data().
RELOAD_JUMPS = """
8c2 8cf 8dd 8f3 2e8 5bb 12b 4ec 162 140 221 1c0 1d6 a25 a25 86b
2a0 190 23b 882 108 899 100 5bb 420 360 390 328 4d0 310 4d0 3e0
3f6 a3f a3f 3a0 5d5 8b0 4d0 470 474 4d0 310 420 5bb 59a 549 59a
540 540 540 5bb 65d 640 a11 65d 9e0 926 67f 934 941 953 965 977
985 99e 000 769 769 769 769 859 7a5 7f3 9f9 9d2 815 82a 78a a57
a57 a57 a57 a57 050 076 a57 66a a57 a57 a57 6fc 728 a57 800 65d
65d 7f3 7f3 a57 a57 bd3 b6f af0 ac8 acf aba aba acf b74 b8a b74
b16 b16 b48 b48 bd3 be8 be8 bac b86 bac bca bfb bf0 be8 bd3 bca
bca
"""


def compare_reload(a, b):
    def calls(v):
        return [p for p, i in v.ops.items() if i.mnemonic == "call"]

    def jumps(v):
        return [i for i in v.ops.values() if i.group(CS_GRP_JUMP)]

    def regions(v, start, end):
        return [k for k, p in enumerate(calls(v)) if start <= v.base + p < end]

    # These loads and releases move across blocks. Verify the actual fields,
    # not just the number of operations or the cached normalized digest.
    for offset, text in {
        0x251: "mov r15, qword ptr [rax + 8]",
        0x2A5: "mov r15, qword ptr [rax + 8]",
        0x290: "inc qword ptr [r15 + 0x10]",
        0x100: "inc qword ptr [r15 + 0x10]",
        0x104: "dec qword ptr [r13 + 0x10]",
        0x889: "mov rbx, qword ptr [rsp + 8]",
        0x8A0: "mov rbx, qword ptr [rsp + 8]",
        0xB86: "add rbx, 0x10",
        0xB8E: "mov rsi, qword ptr [rsp + 0x30]",
        0xB98: "mov rdi, qword ptr [rsp + 0x38]",
        0xBCC: "xchg dword ptr [rbx], eax",
    }.items():
        ins = b.ops[offset]
        assert f"{ins.mnemonic} {ins.op_str}" == text
    for image, count, size, digest in (
        (
            a,
            698,
            3126,
            "e7c711a8ee8a42827fb9b26f14f93a82d6ad7ce13e72f9fe26b3710615fc9330",
        ),
        (
            b,
            688,
            3094,
            "5f3580a5bc5f1bd9e735890c43b240fd61fb73e027ea29d1c31dcbf8f70284bc",
        ),
    ):
        assert (len(image.ops), len(image.norm)) == (count, size)
        assert sha256(image.norm).hexdigest() == digest
        assert all(i.address == image.base + k for k, i in image.ops.items())
        assert len(calls(image)) == 56 and len(jumps(image)) == 129
        refs = [
            k
            for k, i in image.ops.items()
            if i.mnemonic != "call" and relative(i) is not None
        ]
        assert len(refs) == 25
        if image is b:
            assert refs[3] == 0x72E
            assert [k for k in refs if image.ops[k].mnemonic == "mov"] == [
                0x50,
                0x640,
                0x6FC,
                0x7D6,
                0xBB1,
            ]
            assert [k for k in refs if relative(image.ops[k]) not in image.rels] == [
                0x72E,
                0x8FC,
                0x9A8,
            ]
        assert image.e.read(image.lsda, 7) == bytes.fromhex("ff9bec0101e501")
        assert image.e.read(image.lsda + 236, 2) == b"\x7f\0"
        assert len(image.pad) == 39 and sum(x[3] == 1 for x in image.pad) == 7
    for (x, y, pad, f), (u, v, dst, g), row in zip(
        a.pad, b.pad, RELOAD_PAD.split(), strict=True
    ):
        assert (u - b.base, v - b.base, dst and dst - b.base) == tuple(
            int(k, 16) for k in row.split(":")
        )
        assert f == g and bool(pad) == bool(dst)
        assert regions(a, x, y) == regions(b, u, v)
        assert u - b.base in b.ops and v - b.base in b.ops
        assert not dst or dst - b.base in b.ops

    for i, j, row in zip(jumps(a), jumps(b), RELOAD_JUMPS.split(), strict=True):
        # The no-emit path inverts the guard test and swaps both exits.
        if i.address - a.base == 0x5EC:
            assert i.mnemonic == "je" and j.mnemonic == "jne"
            assert j.address - b.base == 0x5CD
        else:
            assert i.mnemonic == j.mnemonic
        if row == "000":
            assert i.op_str == j.op_str == "rax"
        else:
            assert i.operands[0].type == j.operands[0].type == CS_OP_IMM
            assert j.operands[0].imm - b.base == int(row, 16)
            assert int(row, 16) in b.ops

    rp = dict(zip(calls(a), calls(b), strict=True))
    target = destinations(a, b, rp, reload_queue=True)
    data(a, 0x47D4D0)
    data(b, target[0x47D4D0], reload_queue=True)
    for image in (a, b):
        assert normalized(image.ops.values()) == image.norm
    print(
        "Reloaded queue, 3126/3094 bytes, 56 calls to",
        len(target),
        "targets, 129 jumps, 25 data, 39 LSDA",
    )


def compare(a, b):
    if len(b.norm) == 3094:
        return compare_reload(a, b)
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
    if len(v.norm) == 3094:
        sites = (0x28A, 0x2DD, 0x88E, 0x8A5, 0xBCC, 0xBA6, 0xBEB)
    state = turn, life, q, m.managers[15] + 24, m.tick + 64
    run_paths(linux, v, m, state, sites, early_lock=not v.ref)


def run_paths(linux, v, m, state, sites, *, early_lock):
    turn, life, q, mode, tick = state
    arc = m.rq(turn + 24)
    buf = m.alloc(64 * 72)
    reload_queue = len(v.norm) == 3094
    pushed_at = 0x30 if reload_queue else 0x28
    zero, hit, pzero, phit, unlock, release, resume = sites
    resume_at, _ = resolve_x64_call(v.ops[resume], v.rels)
    assert resume_at == resume_target(m, None if v.ref else v.path, v.e)
    token = 0x14762000

    def visit(u, pc, n, _):
        i = pc - v.base
        p = u.reg_read(SP)
        if i in (zero, hit, pzero, phit):
            # The first player layout computes the lock pointer on success.
            # The reloading layout passes the Arc itself on the busy paths.
            assert m.rq(p + 8) == arc and m.u32(arc + 16) == 1
            assert i == (
                (phit if exists else pzero)
                if stage == "busy"
                else (hit if exists else zero)
            )
            if reload_queue:
                assert u.reg_read(R15) == q == m.rq(turn + 8)
                if stage == "busy":
                    assert u.reg_read(BX) == arc
                else:
                    assert u.reg_read(DI) == q + 24
            lock = u.reg_read(BX if reload_queue else R12) == arc + 16
            expected_lock = not reload_queue and (
                stage == "busy" or (not exists and early_lock)
            )
            assert lock == expected_lock, (
                stage,
                exists,
                lock,
            )
            assert m.rq(life - 24) == before + 1
            assert m.rq(life - 8) == int(exists)
            assert m.rq(q + 16) == (1 if stage == "busy" else 2**64 - 1)
            pushed = unpack("<QQQ", m.rd(p + pushed_at, 24))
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
            assert u.reg_read(DI) == m.rq(p + pushed_at + 8)
            assert (u.reg_read(SI), u.reg_read(DX)) == (16, 4)
            seen.append(("free", 16))
        elif i == unlock:
            assert u.reg_read(BX if reload_queue else R12) == arc + 16
            assert u.reg_read(AX) == 0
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
    reload_queue = len(b.norm) == 3094
    getter, emit = (0x206, 0x28A) if reload_queue else (0x219, 0x2AB)
    _, slot = resolve_x64_call(b.ops[getter], b.rels)
    obj.rels[slot] = resolve_x64_call(b.ops[emit], b.rels)[0]
    rejects(obj)
    if reload_queue:
        # Same-length edits at the original sites. Leave the stored digest intact.
        for p, q in ((0xAB1, 2), (0x290, 8), (0x889, 8), (0x5CD, 1)):
            obj = copy(b)
            obj.ops = dict(b.ops)
            i = b.ops[p]
            payload = bytearray(i.bytes)
            payload[1 if p == 0x5CD else -1] ^= q
            [j] = CS.disasm(payload, i.address)
            assert i.size == j.size
            obj.ops[p] = j
            rejects(obj)
        obj = copy(b)
        obj.names = dict(b.names)
        pc, _ = resolve_x64_call(b.ops[0xAF7], b.rels)
        obj.names[pc] = {n for n in b.names[pc] if "PlanePosData" in n}
        rejects(obj)
        obj = copy(b)
        obj.rels = dict(b.rels)
        p = relative(b.ops[0x903])
        obj.rels[p] = pc
        rejects(obj)
        print(
            "Rejected 8 changes to LSDA, getter, cleanup, queue, lock, jump,"
            " aliases and vtable"
        )
        return
    for p, q in ((0xAD6, 0xAA6), (0x2B1, 0x114), (0x273, 0x26E)):
        obj = copy(b)
        obj.ops = dict(b.ops)
        obj.ops[p] = obj.ops[q]
        rejects(obj)
    print(
        "Rejected 5 changes to the LSDA, getter, cleanup branch, queue and lock records"
    )


def queue_probe(linux, view, hit):
    """Replace one guest pointer and stop before writing to the substitute queue."""
    assert view.ref or len(view.norm) == 3094

    class Sampled(Exception):
        pass

    m = EmptyClient(12281) if view.ref else turn_room(view.path, 12281)
    turn, life, q = m.managers[13], m.managers[11], m.queue
    assert m.rq(turn + 8) == q
    arc = m.rq(turn + 24)
    x, y, tmp = m.alloc(4), m.alloc(4), m.alloc(64)
    m.wr(tmp, m.rd(q, 64))
    m.wr(tmp + 16, pack("<Q", 0))
    m.wr(q + 16, pack("<Q", 0))
    m.wr(x, pack("<I", 101))
    m.wr(y, pack("<I", 1010))
    m.wr(arc + 16, pack("<5QII", 0, 1, x, 1, 0, 0, 0))
    m.wr(arc + 112, bytes([1]))
    m.wr(m.managers[15] + 24, bytes([1]))
    m.wr(m.tick + 64, pack("<I", 27))
    seed_map(linux, m, arc + 64, 40, {101: pack("<II4Q", 101, 0, 1, y, 1, 0)})
    seed_map(linux, m, m.rq(life + 16) + 24, 8, {1010: pack("<IB3x", 1010, hit)})
    get, zero, live = (0x216, 0x29C, 0x2F0) if view.ref else (0x206, 0x28A, 0x2DD)
    seen = []

    def observe(u, pc, size, _):
        off = pc - view.base
        if off == get:
            assert not seen and u.reg_read(DI) == life and u.reg_read(SI) == 1010
            assert m.rq(life - 8) == 1
            m.wr(turn + 8, pack("<Q", tmp))
            seen.append(off)
        else:
            assert seen == [get] and off == (live if hit else zero)
            assert m.rq(turn + 8) == tmp and m.rq(life - 8) == int(hit)
            assert m.u32(arc + 16) == 1
            fields = unpack("<II", m.rd(u.reg_read(SI) + 8, 8))
            assert fields == (101, 1010 if hit else 0)
            chosen, other = (q, tmp) if view.ref else (tmp, q)
            assert u.reg_read(DI) == chosen + 24
            assert m.rq(chosen + 16) == (1 << 64) - 1 and m.rq(other + 16) == 0
            print(
                hex(view.base),
                "hit",
                hit,
                "getter",
                hex(get),
                "emit",
                hex(off),
                "used",
                "cached" if chosen == q else "reloaded",
                "fields",
                fields,
            )
            raise Sampled

    for off in [get, zero, live]:
        m.uc.hook_add(UC_HOOK_CODE, observe, begin=view.base + off, end=view.base + off)
    m.uc.ctl_flush_tb()
    try:
        m.invoke(view.base, turn)
    except Sampled:
        return
    finally:
        m.wr(turn + 8, pack("<Q", q))
    raise AssertionError("No add_event call")


def main():
    parser = ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument(
        "--queue-probe",
        action="store_true",
        help="compare cached and reloaded handles on an artificial queue change (3094-byte variant only)",
    )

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
    if args.queue_probe:
        for view in (a, *(ElfView(p) for p in args.player)):
            for hit in (False, True):
                queue_probe(linux, view, hit)
        print("Synthetic queue change only: expected divergence before add_event")


if __name__ == "__main__":
    main()
