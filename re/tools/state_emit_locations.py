#!/usr/bin/env python3
"""Audit Linux GraphwarGameStateManager event-queue borrow sites against the original.

From the repo root, use the Capstone venv and an unstripped x86-64 player:
  python re/tools/state_emit_locations.py --check --player path/to/libgw2_rebuild.so
Add --previous OLD_SO --previous-source OLD_RS to check the shared-emit negative
control. --tsv prints the individual static witnesses (all addresses are ELF VAs).

This follows one CFG path to each enqueue and checks the panic edge, queue ABI,
head, key stores and String::clone order. Inlined sites must match all four
normal paths of the same image's add_event. In the TSV, inline add_event denotes
the buffering test, rdi/rsi show its effective queue and event witnesses, and
release lists all normal exits. It does not prove path feasibility, payload
equality, dispatch frequency or the names of private helpers in the original.
A different compiler may require new instruction patterns. Fail closed.
"""

import argparse
import collections
import csv
import hashlib
import json
import re
import struct
import subprocess
import sys
from pathlib import Path

import addr_probe as ap


ROOT = Path(ap.ROOT)
SOURCE = Path("src/graphwar_game_state_manager.rs")
ORIGINAL = ROOT / ".reference/game/libgraphwarrust.so"
ORIGINAL_SHA = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
FIXTURES = ROOT / "re/fixtures"
# Original line -> column, tag, corresponding player source method.
# 660 is the independent retain control. The two rejection arms share a tag.
EXPECTED = {
    182: (26, 57, "set_turn_limit"),
    191: (26, 58, "set_turn_count"),
    203: (26, 29, "send_game_name_info"),
    256: (26, 30, "send_game_state_info"),
    340: (42, 72, "request_remove_player"),
    454: (26, 69, "set_lock"),
    554: (26, 14, "remove_player"),
    559: (26, 14, "remove_soldier"),
    572: (26, 5, "start_game"),
    573: (26, 6, "start_game"),
    660: (38, 33, "request_fire_function"),
    677: (26, 33, "report_fired_function"),
    684: (30, 33, "fire_functions"),
    1040: (46, 6, "handle_new_connection_event"),
    1044: (42, 6, "handle_new_connection_event"),
    1111: (38, 73, "handle_connection_removed_event"),
    1129: (46, 38, "handle_function_points"),
}
# Payload offset -> bytes required. Check both halves of Option<u32>, the
# Option<String> niche and connection ID, and all three words of String.
FIELDS = {
    5: {8: 4},
    6: {8: 8, 32: 4},
    14: {8: 4},
    29: {8: 8, 16: 8, 24: 8},
    30: {8: 1},
    33: {8: 4},
    38: {},
    57: {8: 4, 12: 4},
    58: {8: 4},
    69: {8: 1},
    72: {8: 4, 12: 4},
    73: {},
}


def event_names():
    names = {}
    for row in (FIXTURES / "event_layout_truth.jsonl").read_text().splitlines():
        record = json.loads(row)
        tag = record["tag"]
        if tag in FIELDS:
            assert record["head"] == (1 << 63) + tag
            assert set(record["offsets"].values()) <= FIELDS[tag].keys(), tag
            (names[tag],) = json.loads(record["event"])
    assert names.keys() == FIELDS.keys() == {t for _, t, _ in EXPECTED.values()}
    return names


EVENTS = event_names()


def original_names():
    names = {}
    for row in (FIXTURES / "function_coverage.tsv").read_text().splitlines():
        if row.startswith("0x"):
            va, label, *_ = row.split("\t")
            names[int(va, 16)] = label.split("::")[-1]
    # addr_pins.tsv and the direct caller override the coverage guess.
    names[0x3CAA20] = "request_fire_function::retain"
    names[0x4759F0] = "queue_end_turn_trigger::closure"
    return names


def source_sites(source, previous):
    text = source.read_text()
    sites = {}
    # The pinned pre-split control emitted in the caller.
    groups = EXPECTED
    if not previous and hashlib.sha256(text.encode("utf-8")).hexdigest() == (
        "a3912d37d0967bc261784fb7094282a1c543c70f82029f840b1aecacd9663b93"
    ):
        groups = {**EXPECTED, 559: (26, 14, "remove_soldier_from_player")}
    pattern = (
        r"self\.event_queue\s*\.(borrow_mut)\(\)\s*\.add_event\("
        r"\s*(?:GraphwarEvent::(\w+)|event\b)"
    )
    matches = list(re.finditer(pattern, text))
    if previous:
        assert text.count("self.emit(") == 20 and len(matches) == 2, (
            "expected shared emit"
        )
    else:
        assert not re.search(r"self\.emit\(|fn emit\(", text), "shared emit remains"
        assert len(matches) == len(EXPECTED), (source, len(matches))
    for m in matches:
        pos = m.start(1)
        loc = (text.count("\n", 0, pos) + 1, pos - text.rfind("\n", 0, pos))
        method = re.findall(r"\bfn\s+(\w+)\(", text[:pos])[-1]
        if previous and not m[2]:
            assert method == "emit"
            origin = 0
        else:
            candidates = [
                line
                for line, (_, tag, name) in groups.items()
                if method == name and EVENTS[tag] == m[2]
            ]
            if candidates == [1040, 1044]:
                start = text.rindex("fn handle_new_connection_event(", 0, pos)
                before = text[start:m.start()].rstrip()
                if "match self.state {" in before:
                    assert re.search(
                        r"match self\.state\s*\{\s*GameState::Setup => \{\s*if !self\.lock \{",
                        before,
                    ), "unexpected admission gate"
                    if before.endswith("} else {"):
                        origin = 1040
                    else:
                        assert before.endswith("_ => {") and "} else {" in before
                        origin = 1044
                else:
                    condition = re.findall(r"\bif\s+([^{]+)\{", before)[-1].strip()
                    origin = {"self.lock": 1040, "self.state != GameState::Setup": 1044}[
                        condition
                    ]
            else:
                assert len(candidates) == 1, (loc, method, m[2])
                origin = candidates[0]
        assert loc not in sites
        sites[loc] = origin
    assert set(sites.values()) == ({0, 660} if previous else set(EXPECTED))
    return sites


def rip(ins):
    for op in ins.operands:
        if op.type == ap.X86_OP_MEM and op.mem.base == ap.X86_REG_RIP:
            return ins.address + ins.size + op.mem.disp


def imm(ins):
    if ins.operands and ins.operands[0].type == ap.X86_OP_IMM:
        return ins.operands[0].imm


def fmt(ins):
    return f"{ins.address:x} {ins.mnemonic} {ins.op_str}"


def refs(ctx, keys):
    # File, length, R_X86_64_RELATIVE, line and column must all agree.
    filename = SOURCE.as_posix().encode()
    length = struct.pack("<Q", len(filename))
    slots = {}
    for slot, dest in ctx.rel.items():
        if (
            ctx.read(slot + 8, 8) == length
            and ctx.read(dest, len(filename)) == filename
        ):
            loc = struct.unpack("<II", ctx.read(slot + 16, 8))
            if loc in keys:
                slots[slot] = loc
    missing = set(keys) - set(slots.values())
    assert not missing, ("missing borrow Location", sorted(missing))
    # Seed from raw LEAs, then disassemble the full FDE to reject false hits.
    owners = set()
    for lo, hi in ctx.exec_ranges:
        data = ctx.read(lo, hi - lo)
        for m in re.finditer(
            rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]", data
        ):
            pc = lo + m.start()
            if (
                m.end() + 4 <= len(data)
                and pc + 7 + struct.unpack_from("<i", data, m.end())[0] in slots
            ):
                owner = ctx.owner(pc)
                assert owner is not None, hex(pc)
                owners.add(owner)
    return slots, sorted(owners)


def symbols(path):
    names = {}
    for row in subprocess.check_output(
        ["nm", "-nCS", str(path)], text=True
    ).splitlines():
        parts = row.strip().split(None, 3)
        if len(parts) == 4 and parts[2] in ("t", "T"):
            names.setdefault(int(parts[0], 16), parts[3])

    def one(suffix):
        matches = [addr for addr, name in names.items() if name.endswith(suffix)]
        assert len(matches) == 1, ("need unstripped player symbol", suffix, matches)
        return matches[0]

    return (
        names,
        one((
            "::GraphwarEventQueue>::add_event",
            "::graphwar_event_queue::GraphwarEventQueue::add_event",
        )),
        one("core::cell::panic_already_borrowed"),
        one("<alloc::string::String as core::clone::Clone>::clone"),
    )


def target(ctx, code, idx):
    ins = code[idx]
    if (dst := imm(ins)) is not None:
        return dst
    if (slot := rip(ins)) is not None:
        return ctx.rel.get(slot)
    if ins.operands and ins.operands[0].type == ap.X86_OP_REG:
        reg = ins.operands[0].reg
        for z in reversed(code[max(0, idx - 60) : idx]):
            if reg in z.regs_access()[1]:
                if z.mnemonic == "mov":
                    return ctx.rel.get(rip(z))
                break


def witness(ctx, code, at, n):
    # Shortest static path from FDE entry. Avoid walking through other
    # match arms in linear instruction order. Resolve the remote-event switch.
    prev = {0: None}
    todo = collections.deque([0])
    while todo:
        i = todo.popleft()
        if i == n:
            break
        z = code[i]
        if z.mnemonic in ("ret", "ud2", "int3"):
            continue
        targets = [] if z.mnemonic == "jmp" else [i + 1]
        if z.mnemonic.startswith("j"):
            dest = imm(z)
            if dest in at:
                targets.append(at[dest])
            elif (
                dest is None
                and z.mnemonic == "jmp"
                and i > 3
                and code[i - 2].mnemonic == "movsxd"
            ):
                jt = rip(code[i - 3])
                if jt and any(
                    r.mnemonic == "cmp" and r.op_str.endswith(", 0x45")
                    for r in code[max(i - 8, 0) : i]
                ):
                    offsets = struct.unpack("<70i", ctx.read(jt, 280))
                    targets.extend(at[jt + offset] for offset in offsets)
        for t in targets:
            if t not in prev and t < len(code):
                prev[t] = i
                todo.append(t)
    assert n in prev, ("no CFG path", fmt(code[n]))
    out = []
    while n is not None:
        out.append(code[n])
        n = prev[n]
    return out[::-1]


def stack(ins, op):
    if (
        op.type == ap.X86_OP_MEM
        and ins.reg_name(op.mem.base) == "rsp"
        and not op.mem.index
    ):
        return op.mem.disp


SAVED = {"rbx", "rbp", "r12", "r13", "r14", "r15"}
QUEUE_OFFSET = 24  # bytes from the Rc allocation to the queue in the RefCell


def full_reg(name):
    """Map partial GPR writes to the pointer they invalidate."""
    name = re.sub(r"^(r\d+)[dwb]$", r"\1", name)
    name = re.sub(r"^e?([abcd])(?:x|l|h)$", r"r\1x", name)
    return re.sub(r"^e?(si|di|bp|sp)l?$", r"r\1", name)


def argument(route, register):
    # Track LEAs propagated in callee-saved registers across earlier calls.
    for z in reversed(route[:-1]):
        if z.mnemonic == "call" and register not in SAVED:
            break
        if not z.operands or z.operands[0].type != ap.X86_OP_REG:
            continue
        dst = z.operands[0]
        if z.reg_name(dst.reg) != register or dst.reg not in z.regs_access()[1]:
            continue
        src = z.operands[1] if len(z.operands) > 1 else None
        if z.mnemonic == "mov" and src.type == ap.X86_OP_REG:
            register = z.reg_name(src.reg)
        elif z.mnemonic == "lea" and not src.mem.index:
            return z.reg_name(src.mem.base), src.mem.disp, z
        else:
            break
    raise AssertionError(("unresolved argument", register, fmt(route[-1])))


def head(route, addr, lock):
    # Backward slice from *RSI. The Location and source variant do not
    # participate in decoding the tag.
    key, delta, trace = addr, 0, []
    for z in reversed(route[:-1]):
        if not z.operands:
            continue
        a = z.operands[0]
        if isinstance(key, int):
            if not z.mnemonic.startswith("mov") or stack(z, a) != key:
                continue
            if not trace:
                assert z.address > lock.address and a.size == 8, fmt(z)
        elif (
            a.type != ap.X86_OP_REG
            or z.reg_name(a.reg) != key
            or a.reg not in z.regs_access()[1]
        ):
            continue
        trace.append(fmt(z))
        if z.mnemonic in ("mov", "movabs"):
            src = z.operands[1]
            if src.type == ap.X86_OP_REG:
                key = z.reg_name(src.reg)
            elif src.type == ap.X86_OP_IMM:
                tag = ((src.imm + delta) & ((1 << 64) - 1)) - (1 << 63)
                assert tag in EVENTS, (tag, trace)
                return tag, " | ".join(reversed(trace))
            else:
                key = stack(z, src)
                if key is None:
                    break
        elif z.mnemonic == "lea" and not z.operands[1].mem.index:
            key = z.reg_name(z.operands[1].mem.base)
            delta += z.operands[1].mem.disp
        elif z.mnemonic == "inc":
            delta += 1
        elif z.mnemonic == "add" and z.operands[1].type == ap.X86_OP_IMM:
            delta += z.operands[1].imm
        else:
            break
    raise AssertionError(("unresolved head", fmt(route[-1]), trace))


def saved_stack_alias(prefix, base):
    # LLVM may hoist a payload LEA across String::clone and earlier calls.
    # Only a callee-saved pointer survives. Reject even partial clobbers.
    if base not in SAVED:
        return
    for z in reversed(prefix):
        if z.mnemonic == "call":
            continue  # RSP is restored on return.
        writes = {full_reg(z.reg_name(r)) for r in z.regs_access()[1]}
        if "rsp" in writes:
            break
        if base in writes:
            if (
                z.mnemonic == "lea"
                and z.reg_name(z.operands[0].reg) == base
                and stack(z, z.operands[1]) is not None
            ):
                return z
            break


def payload(route, addr, tag, lock, clone):
    # Only accept writes after this borrow (and after cloning, when present).
    # Both builds also use lea rcx,[rsp+off] followed by [rcx] and [rcx+16].
    # Searching older direct stack stores would silently accept stale values.
    start = route.index(clone if clone is not None else lock)
    if clone is not None:
        base, result, result_lea = argument(route[: start + 1], "rdi")
        assert base == "rsp" and lock.address < result_lea.address, fmt(result_lea)
    aliases, loads, stores = {}, {}, {}
    for i, z in enumerate(route[start + 1 : -1], start + 1):
        assert z.mnemonic != "call", fmt(z)
        for reg in z.regs_access()[1]:
            aliases.pop(reg, None)
            loads.pop(reg, None)
        if len(z.operands) != 2:
            continue
        dst, src = z.operands
        if dst.type == ap.X86_OP_REG and stack(z, src) is not None:
            if z.mnemonic == "lea":
                aliases[dst.reg] = z
            elif z.mnemonic.startswith("mov"):
                loads[dst.reg] = z
            continue
        if (
            not z.mnemonic.startswith("mov")
            or dst.type != ap.X86_OP_MEM
            or dst.mem.index
        ):
            continue
        off, trace = stack(z, dst), []
        if off is None:
            alias = aliases.get(dst.mem.base)
            if alias is None and clone is not None and not dst.mem.segment:
                alias = saved_stack_alias(route[:i], z.reg_name(dst.mem.base))
            if alias is None:
                continue
            off = alias.operands[1].mem.disp + dst.mem.disp
            trace.append(alias)
        for field, width in FIELDS[tag].items():
            start_byte = addr + field
            if off >= start_byte + width or off + dst.size <= start_byte:
                continue
            assert off <= start_byte and start_byte + width <= off + dst.size, (
                field,
                fmt(z),
            )
            evidence = trace.copy()
            if clone is not None:
                # Check each word comes from the corresponding clone return
                # slot, including vector copies spanning two words.
                assert src.type == ap.X86_OP_REG and src.reg in loads, fmt(z)
                load = loads[src.reg]
                assert load.operands[1].size == dst.size, fmt(load)
                assert stack(load, load.operands[1]) - result == off - addr - 8, fmt(
                    load
                )
                evidence.append(load)
            evidence.sort(key=lambda ins: ins.address)
            stores[field] = " -> ".join(fmt(ins) for ins in evidence + [z])
    assert stores.keys() == FIELDS[tag].keys(), (
        "unresolved field",
        tag,
        FIELDS[tag].keys() - stores.keys(),
        fmt(route[-1]),
    )
    return " | ".join(f"+{k} {stores[k]}" for k in sorted(stores)) or "-"


def borrow_guard(code, branch, lock, route):
    cell = lock.op_str.split(",")[0]
    g = branch - 1
    while g > 0 and code[g].mnemonic in ("lea", "mov", "movabs"):
        g -= 1
    guard = code[g]
    if guard.mnemonic == "test":
        # Follow the entry edge, not a linear scan over a loop's back edge.
        # RAX is either a fresh load or the preceding send's release count.
        assert guard.op_str == "rax, rax", fmt(guard)
        base = lock.reg_name(lock.operands[0].mem.base)
        p = next(
            i
            for i in range(route.index(guard) - 1, -1, -1)
            if route[i].mnemonic == "call"
            or any(
                full_reg(route[i].reg_name(r)) in ("rax", base)
                for r in route[i].regs_access()[1]
            )
        )
        if route[p].mnemonic == "inc":
            check_release(route, p - 1, cell)
        else:
            assert (route[p].mnemonic, route[p].op_str) == (
                "mov", f"rax, {cell}"
            ), fmt(route[p])
    else:
        assert (guard.mnemonic, guard.op_str) in (
            ("cmp", f"{cell}, 0"),
            ("inc", cell),
        ), fmt(guard)
    return guard


def check_release(code, ret, cell):
    if code[ret].mnemonic == "inc":
        assert code[ret].op_str == cell, fmt(code[ret])
    else:
        assert [(z.mnemonic, z.op_str) for z in code[ret : ret + 3]] == [
            ("mov", f"rax, {cell}"),
            ("inc", "rax"),
            ("mov", f"{cell}, rax"),
        ], fmt(code[ret])
    return code[ret]


def queue_aliases(code, branch, n, lock):
    # A caller can save the cell before the -1 store, then use the saved
    # pointer for both the pushes and the release. Kill partial writes too.
    base = lock.reg_name(lock.operands[0].mem.base)
    aliases = {base}
    for z in code[branch + 1 : n]:
        if z == lock:
            assert base in aliases, fmt(z)
            continue
        if z.mnemonic == "call":
            aliases &= SAVED
            continue
        assert z.mnemonic in ("mov", "movabs", "movups", "lea", "inc", "add"), fmt(z)
        dst = z.operands[0]
        if dst.type == ap.X86_OP_MEM:
            assert stack(z, dst) is not None and z.mnemonic.startswith("mov"), fmt(z)
            continue
        name = full_reg(z.reg_name(dst.reg))
        assert name != "rsp", fmt(z)
        if (
            z.mnemonic == "mov"
            and dst.size == 8
            and z.operands[1].type == ap.X86_OP_REG
            and z.reg_name(z.operands[1].reg) in aliases
        ):
            aliases.add(name)
        else:
            aliases.discard(name)
    return aliases


def queue_path(ctx, code, at, i, staged, full, aliases=None, first=None):
    """Record predicates, ordered memory effects and grow calls with symbolic values."""
    inline = aliases is not None
    regs = {"rdi": ("queue", 0), "rsi": ("event", 0)}
    if inline:
        regs = {r: ("queue", -QUEUE_OFFSET) for r in aliases}
    trace, saved, seen, reads = [], [], set(), {}
    flags = addr = release = None
    choices = iter((not staged, full))  # buffering == 0, then len == capacity

    def address(op):
        nonlocal addr
        m = op.mem
        assert not m.segment and z.addr_size == 8, fmt(z)
        base = z.reg_name(m.base)
        if inline and base == "rsp" and addr is None:
            # Infer the stack origin from the first load in add_event.
            # Compare all five loads and their indexed stores below.
            assert not m.index and first is not None, fmt(z)
            addr = m.disp - first
            regs[base] = ("event", -addr)
        assert isinstance(regs.get(base), tuple), ("unknown pointer", fmt(z))
        ptr = regs[base]
        if m.index:
            return ("index", ptr, regs[z.reg_name(m.index)], m.scale, m.disp)
        if ptr[0] in ("event", "queue"):
            return ptr[0], ptr[1] + m.disp
        return ("offset", ptr, m.disp)

    def read(op):
        if op.type == ap.X86_OP_IMM:
            return op.imm
        if op.type == ap.X86_OP_REG:
            return regs[z.reg_name(op.reg)]
        ptr = address(op)
        if ptr[0] == "event":
            reads[ptr[1], op.size] = z
        trace.append(("load", ptr, op.size))
        return ("load", len(trace))

    while i not in seen:
        seen.add(i)
        z = code[i]
        op, args = z.mnemonic, z.operands
        if inline and op in ("inc", "mov") and args[-1].type == ap.X86_OP_MEM:
            reg = z.reg_name(args[-1].mem.base)
            if regs.get(reg) == ("queue", -QUEUE_OFFSET) and args[-1].mem.disp == 16:
                release = check_release(code, i, f"qword ptr [{reg} + 0x10]")
                break
        if not inline and op == "ret":
            assert not saved, fmt(z)
            break
        assert args, fmt(z)
        if not inline and op == "push":
            saved.append(z.op_str)
        elif not inline and op == "pop":
            assert saved.pop() == z.op_str, fmt(z)
            regs.pop(z.op_str, None)
        elif op == "jmp":
            i = at[imm(z)]
            continue
        elif op in ("je", "jne"):
            assert flags is not None, fmt(z)
            equal = next(choices, None)
            assert equal is not None, fmt(z)
            trace.append(("branch", equal, flags))
            flags = None
            if equal == (op == "je"):
                i = at[imm(z)]
                continue
        elif op == "call":
            assert imm(z) is not None or rip(z) is not None, fmt(z)
            dest = target(ctx, code, i)
            assert dest is not None, fmt(z)
            trace.append(("call", dest, regs["rdi"]))
            regs = {k: v for k, v in regs.items() if k in SAVED or k == "rsp"}
            flags = None
        elif op == "cmp":
            flags = (args[0].size, read(args[0]), read(args[1]))
        elif args[0].type == ap.X86_OP_MEM:
            assert op in ("mov", "movups", "movdqu"), fmt(z)
            trace.append(("store", address(args[0]), args[0].size, read(args[1])))
        else:
            dst = full_reg(z.reg_name(args[0].reg))
            assert dst != "rsp", fmt(z)
            if op == "xor" and args[1].type == ap.X86_OP_REG and args[0].reg == args[1].reg:
                assert args[0].size in (4, 8), fmt(z)
                flags = None
                regs[dst] = 0
            elif op == "mov" and args[0].size == 4:
                assert args[1].type == ap.X86_OP_IMM, fmt(z)
                regs[dst] = args[1].imm & 0xFFFFFFFF
            elif op in ("mov", "movups", "movdqu"):
                assert args[0].size in (8, 16), fmt(z)
                regs[dst] = read(args[1])
            elif op == "lea":
                assert args[0].size == 8, fmt(z)
                regs[dst] = address(args[1])
            elif op == "cmovae":
                assert flags is not None and args[0].size == 8, fmt(z)
                regs[dst] = (op, flags, regs[dst], read(args[1]))
            else:
                assert op in ("add", "sub", "inc") and args[0].size == 8, fmt(z)
                regs[dst] = (op, *(read(a) for a in args))
                flags = None
        i += 1
    else:
        raise AssertionError(("loop inside enqueue", fmt(code[i])))
    assert next(choices, None) is None, fmt(z)
    assert set(reads) == {(0, 16), (16, 16), (32, 16), (48, 16), (64, 8)}, fmt(z)
    assert sum(t[0] == "call" for t in trace) == int(full), fmt(z)
    assert sum(t[0] == "store" for t in trace) == 6, fmt(z)
    return trace, addr, reads, release


def inline_queue(ctx, code, at, branch, n, lock, queue):
    aliases = queue_aliases(code, branch, n, lock)
    body = ap.dis_list(ctx, *ctx.fde_extent(queue))
    assert body[0].address == queue, hex(queue)
    entries = {z.address: i for i, z in enumerate(body)}
    addresses, exits, sources = set(), set(), {}
    for staged in (False, True):
        for full in (False, True):
            expected, _, loads, _ = queue_path(ctx, body, entries, 0, staged, full)
            first, _ = next(iter(loads))
            actual, addr, reads, release = queue_path(
                ctx, code, at, n, staged, full, aliases, first
            )
            assert actual == expected, (
                "inline queue mismatch", fmt(code[n]), staged, full
            )
            addresses.add(addr)
            load = reads[0, 16]
            sources[load.address] = fmt(load)
            exits.add(release.address)
    assert len(addresses) == 1, ("inconsistent event addresses", addresses)
    return addresses.pop(), " | ".join(sources.values()), sorted(exits)


def queue_call(ctx, code, at, branch, origin, queue, clone):
    clones, locks = [], []
    inline = False
    for n in range(branch + 1, min(len(code), branch + 65)):
        z = code[n]
        if z.mnemonic in ("je", "jne") and code[n - 1].mnemonic == "cmp":
            n -= 1
            inline = True
            break
        assert not z.mnemonic.startswith(("j", "ret")), fmt(z)
        if z.mnemonic == "call":
            dest = target(ctx, code, n)
            if dest == queue:
                break
            assert dest == clone, (fmt(z), dest)
            clones.append(z)
        # An event field at rsp+16 can also store -1. The RefCell is on
        # the heap. Its address must match both the guard and queue argument.
        if (
            z.mnemonic == "mov"
            and z.op_str.endswith("+ 0x10], 0xffffffffffffffff")
            and stack(z, z.operands[0]) is None
        ):
            locks.append(z)
    else:
        raise AssertionError(("no queue call", fmt(code[branch])))
    assert len(locks) == 1, ("expected one exclusive borrow", fmt(code[branch]))
    lock = locks[0]
    assert lock.operands[0].size == 8 and not lock.operands[0].mem.index, fmt(lock)
    route = witness(ctx, code, at, n)
    guard = borrow_guard(code, branch, lock, route)
    assert guard in route and code[branch] in route and lock in route, fmt(code[n])
    if inline:
        addr, source, exits = inline_queue(ctx, code, at, branch, n, lock, queue)
        di = code[n]
    else:
        ret = at[imm(code[n + 1])] if code[n + 1].mnemonic == "jmp" else n + 1
        exits = [check_release(code, ret, lock.op_str.split(",")[0]).address]
        base, offset, di = argument(route, "rdi")
        assert (base, offset) == (
            lock.reg_name(lock.operands[0].mem.base), QUEUE_OFFSET
        ), (fmt(di), fmt(lock))
        sp, addr, si = argument(route, "rsi")
        assert sp == "rsp", fmt(si)
        source = fmt(si)
    tag, trace = head(route, addr, lock)
    if origin:
        assert tag == EXPECTED[origin][1], (fmt(code[n]), origin, tag, trace)
    assert len(clones) == int(origin == 203), (origin, fmt(code[n]), clones)
    post = clones[0] if clones else None
    if post is not None:
        assert lock.address < post.address < code[n].address, fmt(post)
    pre = None
    if not origin and tag == 29:
        # The old emit helper evaluates this argument before the guard.
        before = route[: route.index(guard)]
        pre = next(z for z in reversed(before[-20:]) if z.mnemonic == "call")
        assert target(ctx, code, at[pre.address]) == clone, fmt(pre)
    stores = payload(route, addr, tag, lock, post)
    return dict(
        guard=f"{guard.address:x}",
        branch=f"{code[branch].address:x}",
        lock=f"{lock.address:x}",
        add_event=f"{code[n].address:x}",
        release=",".join(f"{pc:x}" for pc in exits),
        tag=tag,
        event=EVENTS[tag],
        clone=f"{post.address:x}" if post else "-",
        preclone=f"{pre.address:x}" if pre else "-",
        rdi=fmt(di),
        rsi=source,
        field_stores=stores,
        tag_trace=trace,
        kind="inline" if inline else "call",
    )


def parse(ctx, keys, names, queue, panic, clone):
    slots, owners = refs(ctx, keys)
    rows = []
    for owner in owners:
        extent = ctx.fde_extent(owner)
        code = ap.dis_list(ctx, *extent)
        at = {z.address: i for i, z in enumerate(code)}
        branches = collections.defaultdict(list)
        for k, z in enumerate(code):
            if z.mnemonic == "jne":
                branches[imm(z)].append(k)
        for k, lead in enumerate(code):
            if lead.mnemonic != "lea" or rip(lead) not in slots:
                continue
            loc = slots[rip(lead)]
            origin = keys[loc]
            assert lead.op_str.startswith("rdi, "), fmt(lead)
            j = k + 1
            if code[j].mnemonic == "jmp":
                j = at[imm(code[j])]
            assert code[j].mnemonic == "call" and target(ctx, code, j) == panic, fmt(
                code[j]
            )
            assert branches[lead.address], fmt(lead)
            for branch in branches[lead.address]:
                row = queue_call(ctx, code, at, branch, origin, queue, clone)
                rows.append(
                    dict(
                        fde=f"{owner:x}-{extent[1]:x}",
                        method=names[owner],
                        origin=origin,
                        line_col="%d:%d" % loc,
                        on_error=f"{lead.address:x}",
                        slot=f"{rip(lead):x}",
                        panic=f"{code[j].address:x}",
                        **row,
                    )
                )
    assert set(keys) == {tuple(map(int, r["line_col"].split(":"))) for r in rows}
    assert {r["tag"] for r in rows} == EVENTS.keys()
    assert len({r["branch"] for r in rows}) == len(rows)
    assert len({r["add_event"] for r in rows}) == len(rows)
    return sorted(rows, key=lambda r: int(r["add_event"], 16))


def check_origin_edges(ctx):
    def at(pc):
        z = ap.dis_list(ctx, pc, pc + 15)[0]
        assert z.address == pc
        return z

    # Independent positive controls for indirect calls and panic Locations.
    assert ctx.rel[0x9BAC98] == 0x3C2530
    control = ap.dis_list(ctx, *ctx.fde_extent(0x3C2BC0))
    i = next(i for i, z in enumerate(control) if z.address == 0x3C30C1)
    assert control[i].mnemonic == "call" and rip(control[i]) == 0x9BAC98
    assert target(ctx, control, i) == 0x3C2530
    assert any(
        "src/math_function.rs:" in (ap.maybe_location(ctx, rip(z)) or "")
        for z in ap.dis_list(ctx, *ctx.fde_extent(0x4ED670))
        if rip(z) is not None
    )
    assert ctx.rel[0x9BB0B8] == 0x4780C0
    for pc in (0x3E3A0C, 0x3E3E0E, 0x451FBB, 0x47027C, 0x471C7E, 0x475DC6, 0x477C23):
        assert at(pc).mnemonic == "call" and rip(at(pc)) == 0x9BB0B8
    assert at(0x475514).mnemonic == "call" and imm(at(0x475514)) == 0x3CAA20
    assert at(0x470F8A).op_str == "rbx" and rip(at(0x470F51)) == 0x9BAC80
    assert at(0x477169).op_str == "byte ptr [rdi + 0x120], 1"
    assert at(0x477170).mnemonic == "jne" and imm(at(0x477170)) == 0x4771BC
    assert at(0x477172).op_str == "byte ptr [rbx + 0x11e], 0"
    assert at(0x477179).mnemonic == "je" and imm(at(0x477179)) == 0x477208
    assert at(0x477253).op_str == "rcx, 0xa" and imm(at(0x477257)) == 0x477314
    assert at(0x477383).mnemonic == "jmp" and imm(at(0x477383)) == 0x47738C
    base = rip(at(0x3E287A))
    assert at(0x3E2867).op_str == "r12, [rax - 2]"
    for t, entry in {
        29: 0x3E2F9D,
        30: 0x3E3DD3,
        33: 0x3E3E36,
        57: 0x3E3EED,
        58: 0x3E41D5,
        69: 0x3E2995,
    }.items():
        assert base + struct.unpack("<i", ctx.read(base + 4 * (t - 2), 4))[0] == entry


def audit(mode, path, source=None):
    ctx = ap.Ctx(str(path))
    sha = hashlib.sha256(ctx.elf.data).hexdigest()
    if mode == "original":
        assert sha == ORIGINAL_SHA, ("unexpected original", sha)
        check_origin_edges(ctx)
        names = original_names()
        queue, panic, clone = 0x3D3530, 0x9252F0, 0x91E260
        assert (ctx.rel[0x9BAC80], ctx.rel[0x9BA6D0], ctx.rel[0x9BA8F0]) == (
            queue,
            panic,
            clone,
        )
        assert (
            ctx.rel[0x9BFB18] == 0x92FD20
            and ctx.read(0x2AD699, 24) == b"RefCell already borrowed"
        )
        assert rip(ap.dis_list(ctx, 0x92FD23, 0x92FD2A)[0]) == 0x2AD699
        keys = {(line, col): line for line, (col, _, _) in EXPECTED.items()}
    else:
        names, queue, panic, clone = symbols(path)
        keys = source_sites(source, mode == "previous")
    rows = parse(ctx, keys, names, queue, panic, clone)
    counts = collections.Counter(r["origin"] for r in rows)
    if mode == "original":
        assert len(rows) == 65 and counts[660] == 2
    if mode == "previous":
        assert set(counts) == {0, 660} and counts[0] > 1
        if sha == "55aa922cf96490af5397145777855e6ecc2947fe46e18ca6da8642c6d06f0d70":
            assert len(rows) == 41 and counts[660] == 2
    else:
        assert set(counts) == set(EXPECTED)
        rejection = [r for r in rows if r["origin"] in (1040, 1044)]
        for field in ("line_col", "on_error", "guard", "add_event"):
            assert len({r[field] for r in rejection}) >= 2, (
                "merged rejection arms",
                field,
            )
    inline = sum(r["kind"] == "inline" for r in rows)
    print(
        f"{mode} sha256={sha} queue={queue:#x} panic={panic:#x} clone={clone:#x} "
        f"calls={len(rows) - inline} inline={inline} locations={len(keys)} "
        f"tags={len(EVENTS)} retain={counts[660]} "
        f"name_clones_before={sum(r['preclone'] != '-' for r in rows)} "
        f"name_clones_after={sum(r['clone'] != '-' for r in rows)}",
        file=sys.stderr,
    )
    return [dict(image=mode, **r) for r in rows]


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument(
        "--check", action="store_true", help="summary only unless --tsv is given"
    )
    p.add_argument("--player", type=Path, required=True)
    p.add_argument("--source", type=Path, default=ROOT / SOURCE)
    p.add_argument(
        "--previous", type=Path, help="old shared-emit player for the negative control"
    )
    p.add_argument("--previous-source", type=Path, help="source matching --previous")
    p.add_argument(
        "--tsv", action="store_true", help="print per-call evidence to stdout"
    )
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O so verification assertions are enabled")
    if bool(args.previous) != bool(args.previous_source):
        p.error("supply --previous and --previous-source together")
    original = audit("original", ORIGINAL)
    player = audit("player", args.player, args.source)
    rows = original + player
    if args.previous:
        previous = audit("previous", args.previous, args.previous_source)
        assert {r["tag"] for r in previous if r["origin"] == 0} == EVENTS.keys()
        assert any(r["preclone"] != "-" for r in previous)
        rows.extend(previous)
        print(
            "negative control OK: shared emit Location and pre-borrow clone",
            file=sys.stderr,
        )
    if args.tsv or not args.check:
        writer = csv.DictWriter(
            sys.stdout, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(rows)
    print(
        f"state emit Locations OK: {len(EXPECTED)} source groups, {len(EVENTS)} event tags",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
