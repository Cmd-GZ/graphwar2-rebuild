#!/usr/bin/env python3
"""Pin Linux 2.0.60 split starts and distinguish a closure call from its destructor."""

import argparse
import csv
import hashlib
import struct
from pathlib import Path
from types import SimpleNamespace

from capstone import CS_ARCH_X86, CS_MODE_64, Cs

# lo, exclusive end, Ghidra VA, containing PC, width, decoded instruction
PINS = (
    (0x5317d0, 0x531948, 0x5317f4, 0x5317f3, 3, "mov rdi, rbx"),
    (0x5492a0, 0x5493ff, 0x5492bf, 0x5492bb, 7, "movzx eax, byte ptr [rbx + 0x132]"),
    (0x5492a0, 0x5493ff, 0x5492d2, 0x5492d0, 4, "lea rdi, [rbx + 0x70]"),
    (0x5674c0, 0x567515, 0x5674ce, 0x5674cc, 3, "mov rax, rcx"),
    (0x5674c0, 0x567515, 0x567503, 0x567502, 6, "call qword ptr [rip + 0x453098]"),
    (0x572220, 0x57230a, 0x572246, 0x572244, 7, "xchg byte ptr [r15 + 0x88], al"),
    (0x572220, 0x57230a, 0x5722c4, 0x5722be, 7, "xchg byte ptr [r15 + 0xa0], al"),
    (0x57d630, 0x57d6cd, 0x57d699, 0x57d699, 6, "jmp qword ptr [rip + 0x43f7f9]"),
    (0x57d630, 0x57d6cd, 0x57d6c9, 0x57d6c7, 6, "call qword ptr [rip + 0x43ceeb]"),
    (0x5978b0, 0x597934, 0x5978c4, 0x5978c3, 3, "test rax, rax"),
    (0x597940, 0x597a6d, 0x59797c, 0x597976, 10, "nop word ptr cs:[rax + rax]"),
    (0x598120, 0x5981de, 0x598134, 0x598131, 4, "lea rdi, [rbx + 0x30]"),
    (0x598250, 0x5982fe, 0x598283, 0x598281, 4, "lea rdi, [rbx + 0x38]"),
    (0x5986d0, 0x598786, 0x5986d3, 0x5986d2, 2, "push r14"),
    (0x5ac730, 0x5ac774, 0x5ac73d, 0x5ac73b, 3, "neg rax"),
    (0x67ffc0, 0x6801ad, 0x67ffdb, 0x67ffda, 3, "test rsi, rsi"),
    (0x681000, 0x6810e1, 0x681041, 0x68103b, 7, "xchg byte ptr [r15 + 0x88], cl"),
    (0x681000, 0x6810e1, 0x68108b, 0x68108b, 3, "test rax, rax"),
    (0x6833a0, 0x68348f, 0x6833eb, 0x6833e9, 4, "mov rcx, qword ptr [r14 + 0x10]"),
    (0x6833a0, 0x68348f, 0x683426, 0x683424, 8, "mov qword ptr [r14 + 0x38], 0"),
    (0x6962a0, 0x696327, 0x6962c8, 0x6962c6, 4, "mov rdi, qword ptr [rbx + 0x18]"),
    (0x7a2950, 0x7a2b43, 0x7a2a00, 0x7a2a00, 3, "inc r13"),
    (0x7a2950, 0x7a2b43, 0x7a2a25, 0x7a2a24, 2, "jmp 0x7a2a39"),
    (0x7a2b50, 0x7a2bd4, 0x7a2baf, 0x7a2bae, 2, "pop r14"),
)
# Independently pinned L6 entries and aligned internal labels are controls only.
V3 = {0x5317f4, 0x59797c, 0x598283}
MID = {0x5978c4, 0x598134, 0x5986d3, 0x67ffdb}
ALIGNED = {0x57d699, 0x68108b, 0x7a2a00}
ROWS = {
    va: ("na:other", "dup:ghidra-split", f"mid-insn({lo:#x}..{hi:#x}, +{va - pc}@{pc:#x})")
    for lo, hi, va, pc, _, _ in PINS if va not in V3 | MID | ALIGNED
}
CLOSURE, SHIM, DROP, TABLE = 0x6d6440, 0x6d5090, 0x6d5200, 0x975998
DENOM = "c56fa6a4636f4d704aadfb27c3582801ee6624adfb2096405bb60ead20530a08"
DECODER = Cs(CS_ARCH_X86, CS_MODE_64)


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def instructions(ctx, start, end):
    data = ctx.read(start, end - start)
    require(data and len(data) == end - start, f"truncated {start:#x}")
    cursor = start
    for pc, size, op, arg in DECODER.disasm_lite(data, start):
        require(pc == cursor and size > 0, f"instruction gap {cursor:#x}")
        cursor += size
        yield pc, size, op, arg
    require(cursor == end, f"partial disassembly {start:#x}..{end:#x}")


def body(ctx, lo, hi):
    require(ctx.fde_extent(lo) == ctx.fde_extent(hi - 1) == (lo, hi), f"FDE {lo:#x}")
    return {pc: (n, f"{op} {arg}".rstrip()) for pc, n, op, arg in instructions(ctx, lo, hi)}


def rip(ctx, pc, op, slot, target):
    prefix = dict(call=b"\xff\x15", jmp=b"\xff\x25", rdx=b"\x48\x8d\x15", r8=b"\x4c\x8d\x05")[op]
    length = len(prefix) + 4
    require(ctx.read(pc, length) == prefix + struct.pack("<i", slot - pc - length)
            and ctx.rel.get(slot) == target, f"{op} {pc:#x} -> [{slot:#x}]")


def interior(ctx, starts, pins=PINS):
    grouped = {}
    ids = set()
    for lo, hi, va, pc, n, dis in pins:
        require(va not in ids and lo < va < hi and pc <= va < pc + n, f"range {va:#x}")
        require((va == pc) == (va in ALIGNED), f"alignment {va:#x}")
        require(ctx.fde_extent(va) == (lo, hi), f"owner {va:#x}")
        ids.add(va)
        grouped.setdefault((lo, hi), {})[va] = (pc, n, dis)
    require(len(grouped) == 17 and len(ids) == 24 and len(ROWS) == 14 and ids == ROWS.keys() | V3 | MID | ALIGNED,
            "interior cohort")
    require(not ids.intersection(ctx.rel.values()), "direct relocation to interior")
    # Ten downstream parents are in the denominator. The seven upstream parents are not.
    roots = {0x5978b0, 0x597940, 0x598120, 0x598250, 0x5986d0, 0x5ac730, 0x67ffc0, 0x6962a0, 0x7a2950, 0x7a2b50}
    require(starts.intersection(lo for lo, _ in grouped) == roots, "parent denominator")
    for (lo, hi), records in grouped.items():
        require(starts.intersection(range(lo + 1, hi)) == records.keys(), f"starts in {lo:#x}")
        code = body(ctx, lo, hi)
        for va, (pc, n, dis) in records.items():
            require(code.get(pc) == (n, dis), f"decoded instruction {va:#x}")
        if lo == 0x57d630:
            require([code[p][1] for p in (0x57d694, 0x57d695, 0x57d697)] ==
                    ["pop rbx", "pop r14", "pop r15"], "epilogue")
            rip(ctx, 0x57d699, "jmp", 0x9bce98, 0x6962a0)
        if lo == 0x681000:
            require(code[0x681080] == (11, "mov qword ptr [r15 + 0x90], 0")
                    and code[0x681090][1] == "call qword ptr [rax + 0x18]", "after field clear")
        if lo == 0x7a2950:
            require(code[0x7a2a5a][1] == "je 0x7a2a00" and code[0x7a2a6f][1] == "jmp 0x7a2a00", "back edges")
    rip(ctx, 0x567502, "call", 0x9ba5a0, 0x528070)
    rip(ctx, 0x57d6c7, "call", 0x9ba5b8, 0x9254ab)


def validate(ctx, starts):
    """Cheap path. Return only the 14 new L5 fragment candidates for global_triage."""
    from v3_task_f2_hrest_rest import EXPECTED_SO_SHA256

    require(hashlib.sha256(ctx.elf.data).hexdigest() == EXPECTED_SO_SHA256, "Linux fingerprint")
    ordered = sorted(starts)
    require(len(ordered) == 13263 and hashlib.sha256(struct.pack("<13263Q", *ordered)).hexdigest() == DENOM,
            "Ghidra start set")
    rip(ctx, 0x3c30c1, "call", 0x9bac98, 0x3c2530)
    interior(ctx, set(ordered))
    return ROWS.copy()


def scan_transfers(ctx, starts):
    """Re-decode .text units; do not use the cached, prefiltered call counts."""
    from global_triage import _build_code_units

    targets = {p[2] for p in PINS} | {SHIM, DROP, CLOSURE}
    refs = targets | {TABLE, TABLE + 24, TABLE + 32, 0x9bac98}
    direct, relative = [], []
    count = 0
    for lo, hi, sec, _ in _build_code_units(ctx, sorted(starts)):
        if sec != ".text":
            continue
        count += 1
        for pc, n, op, arg in instructions(ctx, lo, hi):
            if op.startswith(("call", "j", "loop")) and arg.startswith("0x") and int(arg, 16) in targets:
                direct.append((lo, pc, op, int(arg, 16)))
            if "rip" in arg:
                disp = arg[arg.index("rip") + 3:arg.index("]")].replace(" ", "")
                addr = pc + n + int(disp or "0", 0)
                if addr in refs:
                    relative.append((lo, pc, op, addr))
    require(count == 13435, "code unit count")
    require(direct == [
        (0x6d4b80, 0x6d5039, "call", DROP),
        (SHIM, 0x6d5097, "call", CLOSURE),
        (SHIM, 0x6d5103, "call", DROP),
        (0x7a2950, 0x7a2a5a, "je", 0x7a2a00),
        (0x7a2950, 0x7a2a6f, "jmp", 0x7a2a00),
    ], f"direct references {direct}")
    require((0x3c2bc0, 0x3c30c1, "call", 0x9bac98) in relative and
            [r for r in relative if r[3] != 0x9bac98] == [(0x6d4b80, 0x6d4e22, "lea", TABLE)],
            f"RIP references {relative}")
    print(f"{count} .text units, 24 interior starts, 2 back edges at one aligned label")


def method(ctx, starts):
    """The table stores both a destructor and the one-shot vtable shim."""
    from v3_gap_b6_backend_drop import parse_elf_eh_frame, parse_lsda

    require(starts.intersection(range(SHIM, 0x6d5116)) == set()
            and starts.intersection(range(DROP, 0x6d526e)) == set()
            and starts.intersection(range(CLOSURE, 0x6d67f5)) == {CLOSURE}, "task starts")
    slots = {s: t for s, t in ctx.rel.items() if t in (SHIM, CLOSURE, DROP) or TABLE <= s < TABLE + 40}
    require(slots == {TABLE: DROP, TABLE + 24: SHIM, TABLE + 32: CLOSURE}
            and ctx.read(TABLE + 8, 16) == struct.pack("<QQ", 0xc8, 8), "task slots")
    rip(ctx, 0x6d4e22, "rdx", TABLE, DROP)
    rip(ctx, 0x6d4e29, "call", 0x9be0f0, 0x6d6250)
    rip(ctx, 0x6d665c, "r8", 0x9759f0, 0x1a4e71)
    n, line, col = struct.unpack("<QII", ctx.read(0x9759f8, 16))
    require((n, line, col) == (92, 330, 57)
            and ctx.read(0x1a4e71, n).endswith(b"/tiny_http-0.12.0/src/lib.rs"), "closure Location")
    call = body(ctx, SHIM, 0x6d5116)
    drop = body(ctx, DROP, 0x6d526e)
    inner = body(ctx, CLOSURE, 0x6d67f5)
    require([call[p][1] for p in (0x6d5097, 0x6d509c, 0x6d50a4, 0x6d50fd, 0x6d5103)] ==
            ["call 0x6d6440", "cmp dword ptr [rbx], 3", "call 0x6d5840", "mov r14, rax", "call 0x6d5200"], "FnOnce edges")
    require([inner[p][1] for p in (0x6d645b, 0x6d6462, 0x6d6466, 0x6d66cb, 0x6d66eb, 0x6d66fa)] ==
            ["mov qword ptr [rdi], 3", "cmp rax, 3", "je 0x6d6722", "call r13", "call 0x6de580", "call 0x6d5840"],
            "client move or dispatch")
    require(drop[0x6d520f][1] == "call 0x6d5840", "closure destructor")
    for code, live, unwind in ((call, 0x6d50a9, 0x6d50d8), (drop, 0x6d5214, 0x6d5243)):
        for pc in (live, unwind):
            require(code[pc] == (7, "mov rax, qword ptr [rbx + 0xc0]") and
                    code[pc + 7][1] == "lock dec qword ptr [rax]", "closure counter")
    for pc in (0x6d50c7, 0x6d5232):
        rip(ctx, pc, "jmp", 0x9bab90, 0x6da240)
    for pc in (0x6d50ef, 0x6d525a):
        rip(ctx, pc, "call", 0x9bab90, 0x6da240)
    eh = ctx.elf.sec(".eh_frame")
    fdes = parse_elf_eh_frame(ctx.elf.data, eh["offset"], eh["size"], eh["addr"])
    for start, end, pairs in (
        (SHIM, 0x6d5116, ((0x6d5097, 0x6d50fd), (0x6d50a4, 0x6d50d5))),
        (DROP, 0x6d526e, ((0x6d520f, 0x6d5240),)),
    ):
        a, b, lsda = fdes[start]
        require((a, b) == (start, end) and lsda, "second FDE reader")
        regions = parse_lsda(ctx.read(lsda, 0x100), start, lsda)
        for site, target in pairs:
            require([(pad, action) for left, right, pad, action in regions if left <= site < right] == [(target, 0)],
                    f"landing pad {site:#x}")


def named():
    """Named task shims and caller edges, independently in all three reference images."""
    from android_grid import REF, ORIGINAL, symbols
    from macos_symbols import slices, Mach
    from macos_closures import direct_calls
    from v3_task_f2_hrest_rest import SimpleElf64

    root = "<tiny_http::Server>::from_listener"
    closure = "<tiny_http::connection::Listener>::{closure#0}::{closure#0}"
    ty = root + closure
    for arch, data in slices().items():
        m = Mach(arch, data, extra_crates=(b"_R",))
        if arch == "x86_64":
            shim, inner, drop, conn = 0x3480e0, 0x347d00, 0x346e00, 0x346e70
            a, b, c, d = 0x3480ea, 0x3480f7, 0x34814d, 0x346e12
        else:
            shim, inner, drop, conn = 0x2de700, 0x2de2e4, 0x2dd410, 0x2dd498
            a, b, c, d = 0x2de710, 0x2de724, 0x2de790, 0x2dd430
        for va, name in (
            (shim, "<" + ty + " as core::ops::function::FnOnce<()>>::call_once::{shim:vtable#0}"),
            (inner, root + "::" + closure),
            (drop, "core::ptr::drop_glue::<" + ty + ">"),
            (conn, "core::ptr::drop_glue::<tiny_http::client::ClientConnection>"),
        ):
            require(va in m.names.get(name, ()), f"{arch} {va:#x} {name}")
        calls = list(direct_calls(m, shim))
        require(calls[:2] == [(a, inner), (b, conn)] and (c, drop) in calls and
                next(direct_calls(m, drop)) == (d, conn), f"{arch} method edges")
    elf = SimpleElf64(REF)
    require(elf.sha256() == ORIGINAL, "Android fingerprint")
    syms = {(addr, name) for addr, _, name in symbols(SimpleNamespace(so=REF, data=elf.data))}
    for va, name in (
        (0x652904, "core::ops::function::FnOnce::call_once{{vtable.shim}}"),
        (0x653f88, "tiny_http::Server::from_listener::{{closure}}::{{closure}}"),
        (0x652ad8, "core::ptr::drop_in_place<tiny_http::Server::from_listener<tiny_http::connection::Listener>"
                   "::{{closure}}::{{closure}}>"),
        (0x6531a8, "core::ptr::drop_in_place<tiny_http::client::ClientConnection>"),
    ):
        require((va, name) in syms, f"Android {va:#x} {name}")
    for pc, dst in ((0x652914, 0x653f88), (0x652928, 0x6531a8), (0x65299c, 0x652ad8), (0x652af8, 0x6531a8)):
        require(elf.read(pc, 4) == struct.pack("<I", 0x94000000 | ((dst - pc) // 4 & 0x3ffffff)), f"Android BL {pc:#x}")


def run_task(path):
    """Execute real task and closure code with synthesized inputs, a stub iterator and a stub queue."""
    from unicorn import UC_HOOK_CODE
    from v2_task_d12_calls import LinuxElf, MiniEmu, x86c

    vm = MiniEmu(LinuxElf(Path(path)))
    obj, arc, copy = vm.alloc(200), vm.alloc(32), vm.alloc(16)
    vm.uc.mem_write(0x9ba638, struct.pack("<Q", copy))
    trace = []

    def args(u):
        return u.reg_read(x86c.UC_X86_REG_RDI), u.reg_read(x86c.UC_X86_REG_RSI)

    def memcpy(u):
        out, src = args(u)
        n = u.reg_read(x86c.UC_X86_REG_RDX)
        require(n in (0xc0, 0xb8, 0xb0), "copy length")
        u.mem_write(out, bytes(u.mem_read(src, n)))
        return out

    def take(u):
        dest, client = args(u)
        require(client != obj and u.mem_read(client, 192) == initial[:192], "client move")
        index = trace.count("next")
        trace.append("next")
        u.mem_write(dest, struct.pack("<Q", 2 if index == requests else 0) + bytes([index + 31]) * 168)

    def put(u):
        queue, item = args(u)
        index = trace.count("push")
        require(queue == arc + 16 and u.mem_read(item, 176) == bytes(8) + bytes([index + 31]) * 168, "request")
        trace.append("push")

    def release(u):
        require(args(u)[0] == obj + 192 and u.mem_read(arc, 8) == bytes(8), "last reference")
        trace.append("last")

    def client_drop(u):
        p = args(u)[0]
        require(u.mem_read(p, 192) == initial[:192], "connection drop")
        trace.append("in-place" if p == obj else "moved")

    vm.hooks.update({copy: memcpy, 0x6d7a30: take, 0x6de580: put, 0x6d5840: client_drop, 0x6da240: release})
    vm.uc.hook_add(UC_HOOK_CODE, lambda *_: trace.append("closure"), begin=CLOSURE, end=CLOSURE)
    count = 0
    # Drop the captured value, consume it via FnOnce, or call the borrowed closure.
    for slot in (0, 24, 32):
        entry = int.from_bytes(vm.uc.mem_read(TABLE + slot, 8), "little")
        for strong in (1, 2):
            # None means the capture is empty. Zero means the iterator returns None immediately.
            for requests in (None, 0, 2):
                tag = 3 if requests is None else 1
                initial = struct.pack("<QQ", tag, 0x1234) + bytes(176) + struct.pack("<Q", arc)
                vm.uc.mem_write(obj, initial)
                vm.uc.mem_write(arc, struct.pack("<QQ", strong, 7))
                trace.clear()
                vm.call(entry, (obj,))
                events = ["closure"] if slot else []
                if requests is not None:
                    events += ["next", "push"] * requests + ["next", "moved"] if slot else ["in-place"]
                if strong == 1 and slot != 32:
                    events.append("last")
                want = struct.pack("<Q", 3) + initial[8:] if slot else initial
                require(trace == events and vm.uc.mem_read(obj, 200) == want, f"{slot=} {requests=} {trace}")
                require(vm.uc.mem_read(arc, 16) == struct.pack("<QQ", strong - (slot != 32), 7), "counts")
                count += 1
    print(f"{count} Linux cases over 3 table slots, synthetic iterator and queue")


def check_table(fixtures, starts, updated):
    def rows(file, key):
        with (fixtures / file).open(encoding="utf-8") as f:
            reader = csv.DictReader((s for s in f if not s.startswith("#")), delimiter="\t")
            entries = [(int(r[key], 16), r) for r in reader]
            require(len(entries) == len(dict(entries)), file)
            return dict(entries)

    main = rows("global_triage.tsv", "addr")
    require(main.keys() == starts, "main denominator")
    old = rows("v3_task_f2_hrest_rest.tsv", "fde_start")
    outside = {(lo, hi) for lo, hi, *_ in PINS if lo not in starts}
    for lo, hi in outside | {(SHIM, 0x6d5116), (DROP, 0x6d526e)}:
        r = old[lo]
        tier = "high" if lo == 0x5674c0 else "medium"
        require(int(r["fde_end"], 0) == hi and int(r["fde_size"]) == hi - lo
                and (r["risk_tier"], r["verdict"]) == (tier, "preclass"), f"frozen v3 {lo:#x}")
    for va in sorted(V3 | MID | ALIGNED | ROWS.keys()):
        r = main[va]
        require(r["cls"] == "na:other" and r["size_fde"] == "—"
                and all(r[key] == "0" for key in ("callers", "caller_fns", "indirect_callers", "indirect_caller_fns", "slots")),
                f"main {va:#x}")
        if va in ALIGNED:
            require(r["sub"] != "dup:ghidra-split" and r["attributed"] != "fragment", f"aligned label {va:#x}")
        elif va in V3 | MID:
            layer = "L6-v3-c134" if va in V3 else "L6-unknown-c-mid"
            require((r["sub"], r["layer"], r["attributed"]) == ("dup:ghidra-split", layer, "fragment"),
                    f"established fragment {va:#x}")
        elif va in ROWS:
            current = (r["sub"] == "dup:ghidra-split" and r["layer"].startswith("L6-")
                       and r["attributed"] == "fragment" and r["name"] == ROWS[va][2])
            previous = (r["sub"], r["layer"]) == ("region:third", "L5-region")
            require(current or (previous and not updated), f"fragment layer {va:#x}")


def main():
    from addr_probe import Ctx, SO_DEFAULT, ghidra_starts
    from v2_task_d12_calls import RE_DIR

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--check-global", action="store_true", help="require all 14 new fragment assignments")
    args = p.parse_args()
    ctx = Ctx(SO_DEFAULT)
    starts = ghidra_starts() or []
    hits = validate(ctx, starts)
    scan_transfers(ctx, starts)
    method(ctx, set(starts))
    named()
    run_task(ctx.so)
    check_table(RE_DIR / "fixtures", set(starts), args.check_global)
    print("17 FDEs, 21 mid-instruction VAs (7 retained, 14 reviewed), 3 aligned labels")
    for va, fields in sorted(hits.items()):
        print(hex(va), *fields, sep="\t")


if __name__ == "__main__":
    main()
