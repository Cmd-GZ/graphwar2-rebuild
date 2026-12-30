#!/usr/bin/env python3
"""Account for a Linux 1.96 cdylib-only next_turn and set_turn.

Both bodies are pinned after address normalization. Compare their call targets,
branch destinations, failure locations and unwind tables, including the two
error arguments passed by the table reserve helper. Run only in private guests.
The existing dual-output probe retains its own strict --player contract.
"""

from argparse import ArgumentParser
from collections import Counter
from copy import copy
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from capstone import CS_GRP_JUMP, CS_OP_IMM
from linux_history_contracts import CS, normalized, relative
from linux_history_names import LINUX
from linux_oracle import LinuxOracle
from player_machine import player_elf_machines, rustc_196
from turn_next_linux import CALLEES, LOCATIONS, ElfView, run_paths
from turn_rotation_lengths import Bench
from turn_set_origins import ENTRY, exercise
from v3_gap_b6_backend_drop import parse_lsda, resolve_x64_call

DIGESTS = (
    (
        "e7c711a8ee8a42827fb9b26f14f93a82d6ad7ce13e72f9fe26b3710615fc9330",
        "882dcc4be452d57549685f7e4e010dc176f56dd5e28e212da5a6e0251ca99e99",
    ),
    (
        "184c2fb1634b0021ad3bd2cce2a116daeead09995ef0d05b760c1e04e3e52dec",
        "d65493cd12639f6d8934e400e9040fb77f8bdeb43c00b440bbcc5c3d3eda1bab",
    ),
)
RESERVE = 0x490970
RELEASE = 0x47CDA0
POISON = 0x47D4D0
DIRECT = {0x3D3530, 0x525CB0, 0x5262D0, 0x526390, RESERVE}
DATA = "::graphwar_turn_manager::GraphwarTurnData"
PLANE = "::graphwar_plane_pos_manager::GraphwarPlanePosData"


def setter(image):
    v = copy(image)
    if v.ref:
        v.base = ENTRY
    else:
        [v.base] = [
            a
            for a, names in v.names.items()
            if any(
                name.endswith("::graphwar_turn_manager::GraphwarTurnManager>::set_turn")
                for name in names
            )
        ]
    a, b, v.lsda = v.fdes[v.base]
    v.pad = parse_lsda(v.e.read(v.lsda, 4096), a, v.lsda)
    v.ins = list(CS.disasm(v.e.read(a, b - a), a))
    v.norm = normalized(v.ins)
    assert len(v.norm) == b - a
    v.ops = {i.address - a: i for i in v.ins}
    return v


def aliases(original):
    types = [DATA, PLANE]
    if original == POISON:
        types.append("::bot_workers::Workers")
    out = set()
    for kind in types:
        g = f"std::sync::poison::mutex::MutexGuard<gw2_rebuild{kind}>"
        if original == POISON:
            g = f"std::sync::poison::PoisonError<{g}>"
        out.add(f"core::ptr::drop_in_place::<{g}>")
    return out


def callee(a, b, i, j, mapping):
    addr, slot = resolve_x64_call(i, a.rels)
    pc, got = resolve_x64_call(j, b.rels)
    if addr in DIRECT:
        assert slot and got is None and (i.size, j.size) == (6, 5)
    else:
        assert bool(slot) == bool(got) and i.size == j.size
    if addr in (RELEASE, POISON):
        assert b.names[pc] == aliases(addr)
    elif addr == RESERVE:
        [name] = b.names[pc]
        assert name.startswith(
            "<hashbrown::raw::RawTable<(u32, gw2_rebuild::graphwar_turn_manager::TurnHolder)>>::reserve_rehash::"
        )
        assert name.endswith(
            "::TurnHolder, std::hash::random::RandomState>::{closure#0}>"
        )
    elif (suffix := CALLEES[addr]) is not None:
        [name] = b.names[pc]
        assert name.endswith(suffix)
        if addr == 0x486F20:
            assert "::remove_entry::" in name
        if suffix.endswith(("Manager>", "Handler>")):
            assert "::get_module_wk::" in name
    assert mapping.setdefault(addr, pc) == pc
    return addr


def reserve(v, target):
    # Only the two sites passing the fallibility constant are compared inside
    # reserve_rehash. The regular setter tests below perform real insertions.
    a, b, _ = v.fdes[target]
    rows = {i.address - a: i for i in CS.disasm(v.e.read(a, b - a), a)}
    assert sum(i.size for i in rows.values()) == b - a == (1590 if v.ref else 1575)

    def op(k):
        return rows[k].mnemonic, rows[k].op_str

    if v.ref:
        assert op(0xE) == ("mov", "r14d, ecx")
        assert op(0x20) == ("jb", hex(a + 0x136))
        assert op(0x169) == ("je", hex(a + 0x5AC))
        assert op(0x136) == op(0x5AC) == ("movzx", "edi, r14b")
        sites = (0x13A, 0x5B8)
        assert [resolve_x64_call(rows[k], v.rels)[0] for k in sites] == [
            0x91AD40,
            0x91AD70,
        ]
    else:
        assert op(0xE) == ("mov", "qword ptr [rsp + 0x18], rdx")
        assert op(0x1D) == ("jb", hex(a + 0x133))
        assert op(0x162) == ("je", hex(a + 0x59C))
        assert op(0x133) == op(0x5A1) == ("mov", "edi, 1")
        for k, method in ((0x138, "capacity_overflow"), (0x5A9, "alloc_err")):
            pc, slot = resolve_x64_call(rows[k], v.rels)
            assert slot and v.names[pc] == {"<hashbrown::raw::Fallibility>::" + method}


def data(v, assignment, poison):
    loc = []
    globals_seen = set()
    switches = 0
    tables = 0
    for k, i in v.ops.items():
        if i.mnemonic == "call" or (p := relative(i)) is None:
            continue
        if i.mnemonic == "mov":
            globals_seen.add(v.rels[p])
        elif not assignment and k == (0x73E if v.ref else 0x72C):
            order = tuple(p + n - v.base for n in unpack("<6i", v.e.read(p, 24)))
            assert order == (
                (0x74E, 0x772, 0x760, 0x769, 0x757, 0x851)
                if v.ref
                else (0x73C, 0x760, 0x74E, 0x757, 0x745, 0x83C)
            )
            switches += 1
        elif p not in v.rels:
            assert v.e.read(p, 43) == b"called `Result::unwrap()` on an `Err` value"
        elif i.op_str.startswith("rcx,"):
            assert v.rels[p] == poison and unpack("<QQ", v.e.read(p + 8, 16)) == (16, 8)
            tables += 1
        else:
            length, line, column = unpack("<QII", v.e.read(p + 8, 16))
            assert v.e.read(v.rels[p], length) == b"src/graphwar_turn_manager.rs"
            loc.append((line, column))
    [pc] = globals_seen
    assert tables == (1 if assignment else 2) and switches == int(not assignment)
    if v.ref:
        assert pc == 0x9C3988 and loc == (
            [(402, 26), (379, 41)] if assignment else LOCATIONS
        )
    else:
        assert "std::panicking::panic_count::GLOBAL_PANIC_COUNT" in v.names[pc]
        assert loc == (
            [(376, 14), (356, 41)]
            if assignment
            else [
                (331, 14),
                (263, 54),
                (277, 34),
                (266, 38),
                (243, 65),
                (237, 93),
                (238, 45),
                (323, 92),
                (324, 24),
                (326, 92),
                (327, 26),
                (328, 41),
                (246, 34),
                (262, 49),
                (305, 33),
            ]
        )


def compare(a, b, mapping, assignment):
    digests = tuple(sha256(v.norm).hexdigest() for v in (a, b))
    assert digests == DIGESTS[assignment], (
        "expected single-output normalized shape",
        "set_turn" if assignment else "next_turn",
        len(b.norm),
        digests[1],
    )
    # The two queue release tails swap fallthrough and jump order. One
    # alignment NOP disappears. set_turn instead loses a constant argument.
    if assignment:
        hole, roles = 0x443, {}
        assert a.ops[hole].bytes == bytes.fromhex("b901000000")
    else:
        hole, roles = 0x14C, {0x110: 0x2A1, 0x2F6: 0x110, 0x2FA: 0x114}
        assert a.ops[hole].mnemonic == "nop" and a.ops[hole].size == 4
    assert (len(a.ops), len(b.ops)) == ((282, 281) if assignment else (698, 697))
    roles.update(
        zip(
            sorted(a.ops.keys() - roles.keys() - {hole}),
            sorted(b.ops.keys() - set(roles.values())),
            strict=True,
        )
    )
    assert roles.keys() == a.ops.keys() - {hole} and set(roles.values()) == b.ops.keys()
    ends = {i.address + i.size: k for k, i in a.ops.items()}

    def pos(x):
        return b.base + roles[x - a.base]

    def end(y):
        j = b.ops[roles[ends[y]]]
        return j.address + j.size

    assert [(pos(lo), end(h), pos(p) if p else 0, q) for lo, h, p, q in a.pad] == b.pad
    for v in (a, b):
        assert len(v.pad) == (10 if assignment else 39)
        header = (5, "ff9b41013a", 63) if assignment else (7, "ff9bec0101e501", 236)
        assert v.e.read(v.lsda, header[0]).hex() == header[1]
        assert v.e.read(v.lsda + header[2], 2) == b"\x7f\0"
    counts = Counter()
    changed = Counter()
    for p, q in roles.items():
        i, j = a.ops[p], b.ops[q]
        assert i.mnemonic == j.mnemonic
        if i.mnemonic == "call":
            address = callee(a, b, i, j, mapping)
            if i.size != j.size:
                changed[address] += 1
            counts["call"] += 1
        elif i.mnemonic == "nop":
            assert (p + i.size) % 16 == (q + j.size) % 16 == 0
            counts["nop delta"] += i.size - j.size
        elif i.group(CS_GRP_JUMP):
            if not assignment and p == 0x74C:
                assert i.op_str == j.op_str == "rax"
            else:
                assert i.operands[0].type == j.operands[0].type == CS_OP_IMM
                x = i.operands[0].imm - a.base
                y = j.operands[0].imm - b.base
                special = (
                    {0x2A2: (0x110, 0x118), 0x2FE: (0x114, 0x110)}
                    if not assignment
                    else {}
                )
                assert (x, y) == special.get(p, (x, roles[x]))
            assert i.size == j.size
            counts["jump"] += 1
        elif relative(i) is not None:
            assert normalized([i]) == normalized([j])
            counts["rip"] += 1
        else:
            assert i.bytes == j.bytes
            counts["same"] += i.size
            counts["plain"] += 1
    assert changed == (
        {0x3D3530: 1, RESERVE: 1}
        if assignment
        else {0x3D3530: 4, 0x526390: 2, 0x5262D0: 2, 0x525CB0: 2}
    )
    assert counts == (
        {"plain": 209, "same": 819, "call": 19, "jump": 44, "rip": 6, "nop delta": 0}
        if assignment
        else {
            "plain": 474,
            "same": 2008,
            "call": 56,
            "jump": 129,
            "rip": 25,
            "nop delta": 10,
        }
    )
    data(a, assignment, POISON)
    data(b, assignment, mapping[POISON])
    if assignment:
        reserve(a, RESERVE)
        reserve(b, mapping[RESERVE])


def run(linux, v):
    # The single-output library inlines serializer entry points used by the
    # full-room harness. Both sides use only the three module getters here.
    b = Bench(linux, v.path)
    m = b.m
    assert b.entry == v.base
    for rc in (b.life, b.inner, b.tick, b.cfg, b.arc, b.q):
        m.wr(rc, pack("<3Q", 8, 1, 0))
    b.ids, b.events, b.trace, b.looked = [], [], [], []
    b.replace = None
    state = b.turn + 24, b.life + 24, b.q, b.cfg + 48, b.tick + 88
    sites = (
        (0x29C, 0x2F0, 0x8AA, 0x8C5, 0xBE6, 0xBC1, 0xC07)
        if v.ref
        else (0x29C, 0x2F0, 0x895, 0x8B0, 0xBCF, 0xBAA, 0xBEF)
    )
    run_paths(linux, v, m, state, sites, early_lock=False)
    assert b.ids == [1010] * 6
    assert b.events == [(43, 101, 0), (49, 3627, 1), (43, 101, 1010), (49, 3627, 1)]
    assert b.looked == ["life", "tick", "cfg", "life", "life"] * 2


def negative(a, b, mp, assignment):
    # Only mutate the decoded observations. The cached body hashes stay equal.
    def reject(v):
        try:
            compare(a, v, dict(mp), assignment)
        except AssertionError:
            return
        raise AssertionError("mutated evidence accepted")

    v = copy(b)
    v.pad = list(b.pad)
    lo, h, p, q = v.pad[1]
    v.pad[1] = (lo, h, 0, q)
    assert p
    reject(v)
    v = copy(b)
    v.names = dict(b.names)
    v.names[mp[POISON]] = b.names[mp[RELEASE]]
    reject(v)
    v = copy(b)
    v.ops = dict(b.ops)
    if assignment:
        v.ops[0x442] = v.ops[0x327]
    else:
        v.ops[0x2A5] = v.ops[0x2F5]
    reject(v)
    v = copy(b)
    v.rels = dict(b.rels)
    if assignment:
        calls = [
            op
            for op in CS.disasm(b.e.read(mp[RESERVE], 1575), mp[RESERVE])
            if op.address == mp[RESERVE] + 0x5A9
        ]
        [op] = calls
    else:
        op = b.ops[0x895]
    _, slot = resolve_x64_call(op, b.rels)
    assert slot
    v.rels[slot] = mp[0x3D3530]
    reject(v)


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--single", required=True, action="append", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires Python assertions")
    assert set(player_elf_machines(args.single).values()) == {62}
    linux = LinuxOracle()
    a = ElfView(LINUX)
    u = setter(a)
    run(linux, a)
    witness, body = exercise(LINUX, False, "early-split", args.negative)
    assert u.norm == body
    for path in args.single:
        assert rustc_196(path)
        b = ElfView(path)
        v = setter(b)
        mp = {}
        compare(a, b, mp, False)
        compare(u, v, mp, True)
        assert set(mp) == set(CALLEES) | {RESERVE}
        assert len(mp) == len(set(mp.values()))
        if args.negative:
            negative(a, b, mp, False)
            negative(u, v, mp, True)
        run(linux, b)
        events, body = exercise(path, False, "early-split", args.negative)
        assert events == witness and body == v.norm
        digest = sha256(path.read_bytes()).hexdigest()
        assert digest == sha256(b.e.data).hexdigest()
        print(
            digest,
            "next_turn",
            hex(b.base),
            len(b.norm),
            "set_turn",
            hex(v.base),
            len(v.norm),
            "targets",
            len(mp),
        )
    print(
        "PASS single",
        len(args.single),
        "next_turn 6 paths, set_turn 40 cases, LSDA 39+10, single controls",
        8 if args.negative else 0,
    )


if __name__ == "__main__":
    main()
