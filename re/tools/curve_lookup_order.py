#!/usr/bin/env python3
"""Observe GraphwarPlane::draw's two lookups in Linux x86-64 guest code.

Start after the clock read with a synthetic function table and empty line cache.
Change only guest state before collection or immediately after its lock drops.
For the lock comparison, also stop at the first or second failed acquisition.
Stop before loading the tick, entering unwrap, or disposing the active vector.
No engine, network, message decoding, panic execution or real races are involved.
Run from the repository root with PYTHONPATH=re/tools and Python -B.
"""

import argparse
from pathlib import Path
from struct import pack, unpack

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP, X86_REG_RSP
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_R12, UC_X86_REG_R13, UC_X86_REG_R15, UC_X86_REG_RBX

from linux_oracle import REF_DIR, _require as check
from lan_tick_return import method
from player_machine import Machine, DI, SI, DX, SP, IP, R8, CX, rustc_196

CASES = ("valid", "no_points", "neither", "no_tick", "empty", "other_key")
DRAW = "::GraphwarPlane as godot_core::gen::classes::control::re_export::IControl>::draw"
MESSAGE = b"called `Option::unwrap()` on a `None` value"


def q(*values):
    return pack("<" + "Q" * len(values), *values)


def target(m, ins):
    op = ins.operands[0]
    if op.type == X86_OP_IMM:
        return op.imm
    if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
        return m.relative_slots.get(ins.address + ins.size + ins.disp)


def verify_error(m, cs, block, ref):
    # Identify the particular call by following the absent-tick branch. There
    # are several unrelated unwrap_failed calls in the same player method.
    loc, call = block[0], block[-1]
    check(loc.mnemonic == "lea" and loc.op_str.startswith("rdi, [rip "), "missing Location")
    slot = loc.address + loc.size + loc.disp
    p, n, line, col = unpack("<QQII", m.rd(slot, 24))
    check(m.relative_slots[slot] == p and n == len(b"src/graphwar_plane.rs"))
    check(m.rd(p, n) == b"src/graphwar_plane.rs", "wrong unwrap source file")
    check(line and col and call.mnemonic == "call", "invalid unwrap site")
    callee = target(m, call)
    check(
        callee == (0x925410 if ref else m.one("core::option::unwrap_failed")), "not Option::unwrap"
    )
    body = list(cs.disasm(m.rd(callee, 24), callee))
    msg, length = body[3:5]
    check(msg.mnemonic == "lea" and msg.op_str.startswith("rdi, [rip "))
    addr = msg.address + msg.size + msg.disp
    check(length.mnemonic == "mov" and length.op_str == f"esi, {len(MESSAGE):#x}")
    check(m.rd(addr, len(MESSAGE)) == MESSAGE, "unexpected Option error text")
    if ref:
        check((slot, p, line, col, addr) == (0x95E918, 0x1A56BC, 110, 95, 0x2A8EAD))
        check(call.address == 0x4B6BAF and call.address + call.size + call.disp == 0x9BA870)
    print(f"unwrap {loc.address:#x} -> {callee:#x} src/graphwar_plane.rs:{line}:{col}")


def stack_slot(ins, op):
    check(op.type == X86_OP_MEM and op.mem.base == X86_REG_RSP and not op.mem.index, ins.op_str)
    check(0 <= op.mem.disp < 0x200, ins.op_str)
    return op.mem.disp


class Sites:
    """Resolve operands and branches from the draw body, rejecting unknown ABIs."""

    def __init__(self, m, ref):
        older = ref or rustc_196(m.binary_file)
        self.none = 1 << 63 if older else (1 << 64) - 1
        self.none_slot = None
        cs = Cs(CS_ARCH_X86, CS_MODE_64)
        cs.detail = True
        if ref:
            check(m.relative_slots[0x9BAC98] == 0x3C2530, "reference relocation control")
            start, end, collect, self.hash = 0x4B6328, 0x4B6BB5, 0x456DF0, 0x47DEC0
        else:
            start = m.pick(DRAW)
            end = min(pc for pc, _ in m.symbols if pc > start)
            collect = method(m, "graphwar_function_manager::GraphwarFunctionManager",
                             "get_active_functions_on_tick")
        code = list(cs.disasm(m.rd(start, end - start), start))
        calls = {i: target(m, ins) for i, ins in enumerate(code) if ins.mnemonic == "call"}
        if not ref:
            # Legacy names lack type arguments. Demand one actual specialization
            # in this draw and check both owner lookups against its guest result.
            named = {pc for pc, n in m.symbols if n.endswith("::hash_one::<&u32>")}
            if not named:
                check(older, "unrecognized hash_one producer")
                named = set(m.sites("core::hash::BuildHasher::hash_one"))
            [self.hash] = named.intersection(calls.values())
        [c] = [i for i, pc in calls.items() if pc == collect]
        a, b, v, tick = code[c - 4 : c]
        check(a.mnemonic == "mov" and a.op_str.startswith("rsi, "), "manager load")
        check(b.mnemonic == "add" and b.op_str == "rsi, 0x18", "manager borrow")
        check(v.mnemonic == "lea" and v.op_str.startswith("rdi, "), "active Vec")
        check(tick.mnemonic == "mov" and tick.op_str == "edx, ebx", "tick register")
        self.entry, self.call, self.returned = a.address, code[c].address, code[c + 1].address
        self.vector = stack_slot(v, v.operands[1])
        inline = not ref and a.op_str == "rsi, r13"
        if ref or inline:
            check(a.op_str == "rsi, r13")
            self.manager_slot = None
        else:
            self.manager_slot = stack_slot(a, a.operands[1])

        # The inlined drawer keeps the manager in r13 and the scene in r15.
        self.scene_reg = UC_X86_REG_R15 if inline else UC_X86_REG_R12
        cache = code[c + 1 : min(i for i in calls if i > c)]
        [k] = [i for i, ins in enumerate(cache) if ins.mnemonic == "mov" and ins.disp == 0x80]
        base = cache[k].operands[1].mem.base
        check(cache[k + 1].disp == 0x88 and cache[k + 1].operands[1].mem.base == base)
        load = cache[k - 1]
        if inline:
            check(cache[k].reg_name(base) == "r15", "unexpected inlined line cache receiver")
            self.scene_slot = None
        elif load.mnemonic == "mov" and load.operands[0].reg == base:
            self.scene_slot = stack_slot(load, load.operands[1])
        else:
            check(cache[k].reg_name(base) == "r12", "unrecognized line cache receiver")
            self.scene_slot = None

        # Inlining adds two line-retention hashes before the two record lookups.
        # Later color and line lookups are outside the probed interval.
        hashes = [i for i in calls if i > c and calls[i] == self.hash]
        check(len(hashes) == (8 if inline else 4 if ref else 2), "unexpected number of hash calls")
        h1, h2 = hashes[2:4] if inline else hashes[:2]
        self.hash_sites = (code[h1].address, code[h2].address)
        [empty] = [
            i
            for i in range(c, h1)
            if code[i].mnemonic == "cmp" and code[i].disp == 48 and code[i].op_str.endswith("], 0")
        ]
        check(code[empty + 1].mnemonic == "je")
        self.skip = target(m, code[empty + 1])
        [points] = [ins for ins in code[h1:h2] if ins.mnemonic == "cmp" and ins.disp == -40]
        if older and not ref:
            # rustc 1.96 materializes the high bit by incrementing isize::MAX.
            # Follow the reload to its stack slot and verify the observed value.
            load = code[code.index(points) - 1]
            check(load.mnemonic == "mov" and points.op_str.endswith("], rax")
                  and load.op_str.startswith("rax, qword ptr [rsp"), "points reload")
            self.none_slot = stack_slot(load, load.operands[1])
            [i] = [i for i in range(c, h1) if code[i].mnemonic == "mov"
                   and code[i].op_str.startswith("qword ptr [rsp")
                   and code[i].disp == self.none_slot]
            load_max, inc, save = code[i-2:i+1]
            check((load_max.mnemonic, load_max.op_str) == ("movabs", "rax, 0x7fffffffffffffff")
                  and (inc.mnemonic, inc.op_str) == ("inc", "rax")
                  and save.op_str.endswith("], rax"), "points tag spill")
        else:
            check(ref or points.op_str.endswith("], -1"), "unknown player Vec niche")
        self.points = points.address
        [j] = [
            i
            for i in range(h2, min(i for i in calls if i > h2))
            if code[i].mnemonic == "cmp" and code[i].disp == -8
        ]
        tag, branch, read = code[j : j + 3]
        check(tag.op_str.startswith("byte ptr ") and tag.op_str.endswith("], 0"))
        check(branch.mnemonic == "je" and read.mnemonic == "mov" and read.disp == -4)
        self.tag, self.read = tag.address, read.address
        missing = target(m, branch)
        self.error = None if missing == self.skip else missing
        if self.error is not None:
            [i] = [i for i, ins in enumerate(code) if ins.address == missing]
            block = code[i : min(k for k in calls if k > i) + 1]
            verify_error(m, cs, block, ref)

        # An empty active Vec branches directly to the same cleanup as a
        # completed final iteration. Ignore the earlier line-retention loop.
        exits = {target(m, ins) for ins in code[c:h1] if ins.mnemonic == "je"}
        [self.end] = [
            ins.address
            for ins, nxt in zip(code, code[1:])
            if ins.address in exits
            and ins.address > self.read
            and ins.mnemonic == "mov"
            and ins.op_str.startswith("rsi, qword ptr [rsp")
            and nxt.mnemonic == "test"
            and nxt.op_str == "rsi, rsi"
        ]
        if ref:
            check(
                (
                    self.call,
                    self.returned,
                    *self.hash_sites,
                    self.points,
                    self.skip,
                    self.tag,
                    self.read,
                    self.error,
                    self.end,
                )
                == (
                    0x4B6339,
                    0x4B633E,
                    0x4B65E5,
                    0x4B670D,
                    0x4B6680,
                    0x4B6686,
                    0x4B6794,
                    0x4B67A0,
                    0x4B6BA3,
                    0x4B6B30,
                ),
                "reference sites",
            )
        print(
            f"entry={self.entry:#x} collect={self.call:#x}->{collect:#x} return={self.returned:#x}",
            f"hash={self.hash_sites[0]:#x},{self.hash_sites[1]:#x} points={self.points:#x}",
            f"tick_tag={self.tag:#x} skip={self.skip:#x}",
        )


def check_lock(m, shared, after, ref, old):
    # The Option failure for a missing tick occurs later, after both lookups.
    reg = m.uc.reg_read
    msg, length, err, vtable, site = [reg(r) for r in (DI, SI, DX, CX, R8)]
    text = (b"function data mutex poisoned" if old and after else
            b"called `Result::unwrap()` on an `Err` value")
    expected = b"src/graphwar_plane.rs" if after else b"src/graphwar_function_manager.rs"
    check(length == len(text) and m.rd(msg, length) == text, "unexpected lock error text")
    check(vtable and m.rq(err) == shared + 16, "wrong lock in error")
    p, n, line, col = unpack("<QQII", m.rd(site, 24))
    check(m.relative_slots[site] == p and n == len(expected) and m.rd(p, n) == expected,
          "wrong lock error file")
    check(line and col and m.rd(shared + 16, 5) == pack("<IB", 1, 1), "expected a held lock")
    if ref:
        actual = (m.rq(reg(SP)), msg, vtable, site, line, col)
        check(actual == ((0x4B6D8B, 0x1C3B13, 0x95F8D0, 0x95E900, 108, 54) if after else
                         (0x456F1B, 0x1C15D7, 0x9573F0, 0x956AD8, 208, 37)), actual)
    print("lock after" if after else "lock before", expected.decode(), line, col, text.decode())


def run(path, ref=False, *, old_lock=False, locks=True):
    m = Machine(path, reference=ref)  # verifies the pinned reference SHA-256
    s = Sites(m, ref)
    manager, shared, scene, key = [m.alloc(n) for n in (128, 128, 512, 16)]
    m.wr(manager + 0x30, q(shared))
    ctrl = m.alloc(16 * 120 + 32) + 16 * 120
    empty = m.alloc(16)
    m.wr(empty, b"\xff" * 16)
    m.wr(scene + 0x80, q(empty, 0, 0, 0))
    points = m.alloc(214 * 16)
    hashes = {}
    for sid in (210, 211):
        m.wr(key, pack("<I", sid))
        hashes[sid] = m.invoke(s.hash, shared + 0x38, key)

    def set_state(case):
        # One 16-slot table with mirrored hashbrown control bytes. The other
        # key has no tick so it cannot itself enter the initial collection.
        size = int(case != "empty")
        sid = 211 if case == "other_key" else 210
        h = hashes[sid]
        i = h & 15
        tags = bytearray([255] * 16)
        if size:
            tags[i] = h >> 57
        m.wr(ctrl, bytes(tags) * 2)
        m.wr(shared + 0x18, q(ctrl, 15, 14 - size, size))
        row = ctrl - i * 120
        m.wr(row - 120, pack("<I", sid))
        cap = s.none if case in ("no_points", "neither") else 214
        has_tick = case not in ("no_tick", "neither", "other_key")
        m.wr(row - 40, q(cap, points, 214))
        m.wr(row - 8, pack("<II", int(has_tick), 100))

    sp = m.STACK_BASE + m.STACK_SIZE - 0x4000
    u = m.uc
    stops = {s.end: "no_update", s.read: "load_tick"}
    if locks:
        failed = 0x925430 if ref else m.one("core::result::unwrap_failed")
        stops[failed] = "lock_error"
    arm_after = False
    if s.error is not None:
        stops[s.error] = "unwrap_entry"

    def trace(u, pc, size, data):
        seen.append(pc)
        if pc == s.call:
            check([u.reg_read(r) for r in (DI, SI, DX)] == [sp + s.vector, manager + 24, 107])
        elif pc == s.returned:
            check(m.u32(shared + 16) == 0, "collection retained mutex")
            buf, n = unpack("<QQ", m.rd(sp + s.vector + 8, 16))
            check(n <= 1, "collection length")
            ids.extend(m.u32(buf + 4 * i) for i in range(n))
            if arm_after:
                m.wr(shared + 20, bytes([1]))
            elif late:
                set_state(case)
        elif pc in stops:
            u.emu_stop()
        else:
            check(m.u32(shared + 16) == 1, "lookup without mutex")
            if pc == s.points and s.none_slot is not None:
                check(m.rq(sp + s.none_slot) == s.none, "wrong points niche at reload")
            if pc in s.hash_sites:
                check(u.reg_read(DI) == shared + 0x38 and m.u32(u.reg_read(SI)) == 210)

    for pc in (s.call, s.returned, s.skip, s.points, s.tag, *s.hash_sites, *stops):
        u.hook_add(UC_HOOK_CODE, trace, begin=pc, end=pc)
    def enter(state, poisoned=False):
        # Each run starts independently. Never resume a stopped guest.
        m.wr(shared, q(2, 1, int(poisoned) << 32))
        set_state(state)
        m.wr(sp, bytes(0x200))
        u.reg_write(SP, sp)
        u.reg_write(UC_X86_REG_RBX, 107)
        for slot, reg, ptr in [
            (s.manager_slot, UC_X86_REG_R13, manager),
            (s.scene_slot, s.scene_reg, scene),
        ]:
            if slot is None:
                u.reg_write(reg, ptr)
            else:
                m.wr(sp + slot, q(ptr))
        u.emu_start(s.entry, 0, count=10000)

    print("when case active_ids hash_calls points_tag tick_tag stop pc")
    rows = {}
    for late in (False, True):
        for case in CASES:
            seen, ids = [], []
            enter("valid" if late else case)
            pc = u.reg_read(IP)
            check(pc in stops and seen[-1] == pc, ("bad stop", hex(pc)))
            check(ids == ([210] if late or case == "valid" else []), (late, case, ids))
            check(m.u32(shared + 16) == int(pc != s.end), "mutex at stop")
            events = [s.call, s.returned]
            if ids and case != "empty":
                events.append(s.hash_sites[0])
                if case != "other_key":
                    events.append(s.points)
                if s.hash_sites[1] in seen:
                    events.append(s.hash_sites[1])
                if case in ("valid", "no_tick"):
                    events.append(s.tag)
            if ids and pc == s.end:
                events.append(s.skip)
            check(seen == events + [pc], ("lookup order", late, case, list(map(hex, seen))))
            count = sum(p in s.hash_sites for p in seen)
            phase = "after" if late else "before"
            rows[phase, case] = count, stops[pc]
            print(
                phase,
                case,
                ids,
                count,
                int(s.points in seen),
                int(s.tag in seen),
                stops[pc],
                hex(pc),
            )
    if locks:
        for arm_after in (False, True):
            seen, ids = [], []
            late = False
            enter("valid", poisoned=not arm_after)
            sequence = [s.call, s.returned, failed] if arm_after else [s.call, failed]
            check(u.reg_read(IP) == failed and seen == sequence, ("acquisitions", seen))
            check(ids == ([210] if arm_after else []), ("active IDs before lock", ids))
            check_lock(m, shared, arm_after, ref, old_lock)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    image = parser.add_mutually_exclusive_group(required=True)
    image.add_argument("--player", type=Path, help="candidate must agree with the reference")
    image.add_argument(
        "--previous", type=Path, help="negative control must show the four old differences"
    )
    parser.add_argument(
        "--check", action="store_true", help="require agreement with the selected profile"
    )
    image.add_argument("--previous-lock", type=Path,
                       help="expect only the second lock to use the pre-fix custom message")
    args = parser.parse_args()
    expected = run(REF_DIR / "game/libgraphwarrust.so", ref=True)
    for case in CASES:
        valid = (2, "load_tick")
        check(expected["before", case] == (valid if case == "valid" else (0, "no_update")), case)
        check(
            expected["after", case]
            == {"valid": valid, "no_tick": (2, "unwrap_entry"), "empty": (0, "no_update")}.get(
                case, (1, "no_update")
            ),
            case,
        )
    actual = run(args.previous or args.previous_lock or args.player,
                 old_lock=bool(args.previous_lock), locks=not args.previous)
    if args.previous:
        for case in ("no_points", "neither", "other_key", "no_tick"):
            expected["after", case] = (2, "no_update")
    delta = [(key, expected[key], value) for key, value in actual.items() if value != expected[key]]
    if args.check or args.previous or args.previous_lock:
        check(not delta, ("lookup mismatch (phase/case, expected, actual)", delta))
        print(
            "PASS 12 reference + 12",
            "previous (4 expected differences)" if args.previous else
            "previous player (second lock differed)" if args.previous_lock else "player",
        )
    else:
        print("differences (phase/case, expected, actual)", delta)


if __name__ == "__main__":
    main()
