#!/usr/bin/env python3
"""Audit C-45 simultaneous turn-rotation event-queue ([self+8]) caching across
all 41 pinned release slices, execute dynamic 5-target 2.0.60 probes (including
artificial queue-pointer replacement), check call and store sites,
and optionally run the 8-way LLVM opt captures(none) causal ablation.

Read-only on reference images. Synthetic queue replacement in --queue-probe is
an artificial emulator marker. In-game reachability remains unproven.
"""

import argparse
from collections import defaultdict
from hashlib import sha256
import os
from pathlib import Path
import re
from struct import iter_unpack, pack, unpack_from
import subprocess
import tempfile

import capstone as cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn.arm64_const import (
    UC_ARM64_REG_PC,
    UC_ARM64_REG_X0,
    UC_ARM64_REG_X30,
)
from unicorn.x86_const import (
    UC_X86_REG_RDI,
    UC_X86_REG_RIP,
)

from linux_oracle import LinuxOracle, REF_DIR

os.environ.setdefault("COVERAGE_MATRIX_UPSTREAM", str(REF_DIR / "upstream"))

from addr_probe import Ctx
from crossarch_emu import A64
from desktop_history import RUST, release_path, releases
from desktop_methods import mac_inputs
from macos_machine import MachMachine, mac_imports
from macos_symbols import images as mac60_images
from manager_callbacks import seed_map
from module_container_oracle import ANDROID as ANDROID_SHA256, targets as arm_targets
from naming_android import Elf64
import turn_announce_windows as taw
from turn_audit_checks import check_events, check_got_control, check_load_sites, expect_rejection, record_queue_access
from turn_lifetime_oracle import EmptyClient
from v3_gap_b6_backend_drop import Elf
from windows_pe_check import PE

HIST_BASE = REF_DIR / "steam/history"
LINUX = REF_DIR / "game/libgraphwarrust.so"
ANDROID = REF_DIR / "steam/android-2.0.60/libgraphwarrust.so"
WIN_DLL = REF_DIR / "windows/graphwarrust-2.0.60.dll"
MAC60_DYLIB = REF_DIR / "macos/Graphwar.app/Contents/Frameworks/libgraphwarrust.dylib"
BORROW = (1 << 64) - 1


def _require(cond, msg=""):
    if not cond:
        raise AssertionError(msg)

EXPECTED_CACHED_SLICES = {
    "l45", "l46", "l47", "l48", "l50", "l53a", "l53b", "l54", "l56", "l57", "l60",
    "w45", "w47", "w48", "w50", "w53a", "w53b", "w54", "w56", "w57", "w60",
    "m45/x86_64", "m47/x86_64", "m47/arm64", "m48/x86_64", "m48/arm64",
    "m50/x86_64", "m50/arm64",
    "a60/arm64",
}
EXPECTED_RELOADED_SLICES = {
    "m53a/x86_64", "m53a/arm64", "m53b/x86_64", "m53b/arm64",
    "m54/x86_64", "m54/arm64", "m56/x86_64", "m56/arm64",
    "m57/x86_64", "m57/arm64", "m60/x86_64", "m60/arm64",
}


def demangle_rust(raw_names):
    if not raw_names:
        return []
    out = subprocess.check_output(["c++filt"], input="\n".join(raw_names) + "\n", text=True)
    return [
        line.replace("$LT$", "<")
        .replace("$GT$", ">")
        .replace("$C$", ",")
        .replace("$u20$", " ")
        .replace("..", "::")
        for line in out.splitlines()
    ]


def strip_hash(s):
    s = re.sub(r"\s*\(\.llvm\.\d+\)$", "", s)
    s = re.sub(r"\.llvm\.\d+$", "", s)
    return re.sub(r"::h[0-9a-f]{16}$", "", s)


def read_elf_syms(path):
    out = subprocess.check_output(["nm", "-a", "--defined-only", str(path)], text=True)
    syms = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            syms.append((int(parts[0], 16), parts[1], parts[2]))
    return syms


def parse_macho(blob):
    ncmds = unpack_from("<I", blob, 16)[0]
    pos = 32
    text = None
    symtab = None
    for _ in range(ncmds):
        cmd, size = unpack_from("<II", blob, pos)
        if cmd == 0x19:
            nsects = unpack_from("<I", blob, pos + 64)[0]
            for s in range(nsects):
                off = pos + 72 + 80 * s
                if blob[off : off + 16].split(b"\0", 1)[0] == b"__text":
                    va, sz, foff = unpack_from("<QQI", blob, off + 32)
                    text = (va, blob[foff : foff + sz])
        elif cmd == 2:
            symtab = unpack_from("<4I", blob, pos + 8)
        pos += size
    starts_out = subprocess.check_output(
        ["llvm-objdump", "--macho", "--function-starts", "-"], input=blob
    ).decode()
    starts = sorted(int(x, 16) for x in re.findall(r"^[0-9a-fA-F]{16}$", starts_out, re.M))
    bounds = {
        a: (starts[i + 1] if i + 1 < len(starts) else text[0] + len(text[1]))
        for i, a in enumerate(starts)
    }
    symoff, nsyms, stroff, strsize = symtab
    raw_syms = []
    for i in range(nsyms):
        n_strx, n_type, _, _, n_value = unpack_from("<IBBHQ", blob, symoff + i * 16)
        if 0 < n_strx < strsize:
            end = blob.index(b"\0", stroff + n_strx, stroff + strsize)
            raw_syms.append((n_value, n_type, blob[stroff + n_strx : end].decode("latin1")))
    return text, bounds, raw_syms


def build_cfg_loops(insns, arm=False):
    end_addr = insns[-1].address + insns[-1].size
    addr_to_idx = {ins.address: i for i, ins in enumerate(insns)}
    leaders = {insns[0].address}
    for i, ins in enumerate(insns):
        is_branch = False
        target = None
        if not arm:
            if ins.group(cs.CS_GRP_JUMP):
                is_branch = True
                if ins.operands and ins.operands[0].type == cs.CS_OP_IMM:
                    target = ins.operands[0].imm
            elif ins.mnemonic in ("ret", "ud2"):
                is_branch = True
        else:
            mn = ins.mnemonic
            if mn in ("b", "br", "ret", "brk", "udf") or mn.startswith(
                ("b.", "cbz", "cbnz", "tbz", "tbnz")
            ):
                is_branch = True
                for op in ins.operands:
                    if op.type == cs.CS_OP_IMM:
                        target = op.imm
        if is_branch:
            if target is not None and target in addr_to_idx:
                leaders.add(target)
            if i + 1 < len(insns):
                leaders.add(insns[i + 1].address)

    sorted_leaders = sorted(leaders)
    bb_of = {}
    bb_insns = {}
    for bi, start in enumerate(sorted_leaders):
        nxt = sorted_leaders[bi + 1] if bi + 1 < len(sorted_leaders) else end_addr
        lst = []
        idx = addr_to_idx[start]
        while idx < len(insns) and insns[idx].address < nxt:
            lst.append(insns[idx])
            bb_of[insns[idx].address] = start
            idx += 1
        bb_insns[start] = lst

    succs = {b: set() for b in sorted_leaders}
    preds = {b: set() for b in sorted_leaders}
    for bi, b in enumerate(sorted_leaders):
        last = bb_insns[b][-1]
        fall = sorted_leaders[bi + 1] if bi + 1 < len(sorted_leaders) else None
        if not arm:
            mn = last.mnemonic
            if mn in ("ret", "ud2"):
                pass
            elif mn == "jmp":
                if last.operands and last.operands[0].type == cs.CS_OP_IMM:
                    t = last.operands[0].imm
                    if t in bb_insns:
                        succs[b].add(t)
            elif last.group(cs.CS_GRP_JUMP):
                if last.operands and last.operands[0].type == cs.CS_OP_IMM:
                    t = last.operands[0].imm
                    if t in bb_insns:
                        succs[b].add(t)
                if fall is not None:
                    succs[b].add(fall)
            elif fall is not None:
                succs[b].add(fall)
        else:
            mn = last.mnemonic
            if mn in ("ret", "brk", "udf", "br"):
                pass
            elif mn == "b":
                t = last.operands[0].imm
                if t in bb_insns:
                    succs[b].add(t)
            elif mn.startswith(("b.", "cbz", "cbnz", "tbz", "tbnz")):
                for op in last.operands:
                    if op.type == cs.CS_OP_IMM and op.imm in bb_insns:
                        succs[b].add(op.imm)
                if fall is not None:
                    succs[b].add(fall)
            elif fall is not None:
                succs[b].add(fall)

    for b, ss in succs.items():
        for s in ss:
            preds[s].add(b)

    reach = set()
    stack = [sorted_leaders[0]]
    while stack:
        u = stack.pop()
        if u not in reach:
            reach.add(u)
            stack.extend(succs[u])

    dom = {b: set(reach) for b in reach}
    dom[sorted_leaders[0]] = {sorted_leaders[0]}
    changed = True
    while changed:
        changed = False
        for b in reach:
            if b == sorted_leaders[0]:
                continue
            ps = [p for p in preds[b] if p in reach]
            if not ps:
                continue
            nd = set.intersection(*(dom[p] for p in ps)) | {b}
            if nd != dom[b]:
                dom[b] = nd
                changed = True

    loops = defaultdict(set)
    for u in reach:
        for h in succs[u]:
            if h in dom[u]:
                body = {h, u}
                work = [u] if u != h else []
                while work:
                    x = work.pop()
                    for p in preds[x]:
                        if p in reach and p not in body:
                            body.add(p)
                            work.append(p)
                loops[h] |= body

    bb_loops = defaultdict(set)
    for h, body in loops.items():
        for b in body:
            bb_loops[b].add(h)
    return bb_of, bb_loops


def classify_next_turn_loads(entry, code, arm=False, allow_tail_jtbl=False):
    """Find candidate 64-bit mov/ldr loads at +8 inside or outside natural loops.

    These patterns do not prove the base is self. Check actual reads separately.
    """
    md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM) if arm else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md.detail = True
    insns = list(md.disasm(code, entry))
    decoded = sum(i.size for i in insns)
    if allow_tail_jtbl:
        # Darwin x86_64 places small PIC jump tables inline in __text after the tail call.
        _require(0 <= len(code) - decoded <= 48, (hex(entry), len(code), decoded))
    else:
        _require(decoded == len(code), (hex(entry), len(code), decoded))
    bb_of, bb_loops = build_cfg_loops(insns, arm=arm)
    in_loop = []
    out_loop = []
    for ins in insns:
        off = ins.address - entry
        loops = sorted(h - entry for h in bb_loops.get(bb_of[ins.address], set()))
        if not arm:
            if (
                ins.mnemonic == "mov"
                and len(ins.operands) == 2
                and ins.operands[1].type == cs.x86.X86_OP_MEM
                and ins.operands[1].size == 8
                and ins.operands[1].mem.disp == 8
                and ins.operands[1].mem.index == 0
                and ins.reg_name(ins.operands[1].mem.base) not in ("rsp", "rbp", "rip")
            ):
                (in_loop if loops else out_loop).append((off, f"{ins.mnemonic} {ins.op_str}", loops))
        else:
            if (
                ins.mnemonic == "ldr"
                and ins.op_str.startswith("x")
                and ", #8]" in ins.op_str
                and "[sp" not in ins.op_str
                and "[x29" not in ins.op_str
            ):
                (in_loop if loops else out_loop).append((off, f"{ins.mnemonic} {ins.op_str}", loops))
    return out_loop, in_loop


def linux_source_references(path, file):
    """Linux panic Location owners grouped by function, keeping repeated references."""
    ctx = Ctx(path)
    text = ctx.elf.sec(".text")
    base = text["addr"]
    raw = ctx.read(base, text["size"])
    loc = {
        k: unpack_from("<II", ctx.read(k + 16, 8), 0)
        for k, v in ctx.rel.items()
        if ctx.read(v, len(file)) == file
        and ctx.read(k + 8, 8) == pack("<Q", len(file))
    }
    hits = {}
    for match in re.finditer(rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]", raw):
        pc = base + match.start()
        dst = pc + 7 + unpack_from("<i", raw, match.end())[0]
        if dst in loc:
            hits.setdefault(ctx.owner(pc), []).append(loc[dst])
    return ctx, hits, dict(ctx.fde_ranges)


def audit_all_41_slices():
    rows = releases()
    cached = set()
    reloaded = set()
    details = {}

    for tag in sorted(k for k in rows if k.startswith("l")):
        path = release_path(rows[tag], RUST, base=HIST_BASE)
        _require(sha256(path.read_bytes()).hexdigest() == rows[tag]["rust_sha256"], tag)
        ctx, by_fn, fdes = linux_source_references(path, b"src/graphwar_turn_manager.rs")
        [entry] = [fn for fn, lcs in by_fn.items() if (261, 109) in lcs and len(lcs) == 15]
        sz = fdes[entry]
        out_l, in_l = classify_next_turn_loads(entry, ctx.read(entry, sz), arm=False)
        (reloaded if in_l else cached).add(tag)
        details[tag] = (entry, sz, [hex(o) for o, _, _ in out_l], [hex(o) for o, _, _ in in_l])

    for tag in sorted(k for k in rows if k.startswith("w")):
        path = release_path(rows[tag], RUST, base=HIST_BASE)
        _require(sha256(path.read_bytes()).hexdigest() == rows[tag]["rust_sha256"], tag)
        pe = PE(path)
        pdata = {pe.image_base + a: b - a for a, b, _ in iter_unpack("<III", pe.read(*pe.data_dirs[3]))}
        syms = read_elf_syms(path)
        cand = [s for s in syms if "next_turn" in s[2]]
        dem = demangle_rust([r for _, _, r in cand])
        [entry] = [a for (a, _, _), d in zip(cand, dem) if "GraphwarTurnManager::next_turn" in d and "closure" not in d]
        sz = pdata[entry]
        out_l, in_l = classify_next_turn_loads(entry, pe.read(entry - pe.image_base, sz), arm=False)
        (reloaded if in_l else cached).add(tag)
        details[tag] = (entry, sz, [hex(o) for o, _, _ in out_l], [hex(o) for o, _, _ in in_l])

    for tag in sorted(k for k in rows if k.startswith("m")):
        path = release_path(rows[tag], RUST, base=HIST_BASE)
        data = path.read_bytes()
        _require(sha256(data).hexdigest() == rows[tag]["rust_sha256"], tag)
        for arch, blob in mac_inputs(data, tag).items():
            text, bounds, raw_syms = parse_macho(blob)
            cand = [(a, r) for a, _, r in raw_syms if "next_turn" in r and "graphwar_turn_manager" in r]
            dem = demangle_rust([r[1:] if r.startswith("__") else r for _, r in cand])
            [entry] = [
                a for (a, _), d in zip(cand, dem)
                if strip_hash(d).replace(">::", "::").endswith("GraphwarTurnManager::next_turn")
            ]
            sz = bounds[entry] - entry
            out_l, in_l = classify_next_turn_loads(
                entry,
                text[1][entry - text[0] : entry - text[0] + sz],
                arm=(arch == "arm64"),
                allow_tail_jtbl=(arch == "x86_64"),
            )
            key = f"{tag}/{arch}"
            (reloaded if in_l else cached).add(key)
            details[key] = (entry, sz, [hex(o) for o, _, _ in out_l], [hex(o) for o, _, _ in in_l])

    arm_elf = Elf64(ANDROID)
    syms = read_elf_syms(ANDROID)
    cand = [s for s in syms if "next_turn" in s[2] and "graphwar_turn_manager" in s[2]]
    dem = demangle_rust([r for _, _, r in cand])
    [entry] = [a for (a, _, _), d in zip(cand, dem) if "GraphwarTurnManager::next_turn" in d]
    nm_s = subprocess.check_output(["nm", "-S", "-C", "--defined-only", str(ANDROID)], text=True)
    sz = next(int(line.split()[1], 16) for line in nm_s.splitlines() if len(line.split()) >= 4 and int(line.split()[0], 16) == entry)
    out_l, in_l = classify_next_turn_loads(entry, arm_elf.read(entry, sz), arm=True)
    (reloaded if in_l else cached).add("a60/arm64")
    details["a60/arm64"] = (entry, sz, [hex(o) for o, _, _ in out_l], [hex(o) for o, _, _ in in_l])

    _require(cached == EXPECTED_CACHED_SLICES, ("cached mismatch", cached ^ EXPECTED_CACHED_SLICES))
    _require(reloaded == EXPECTED_RELOADED_SLICES, ("reloaded mismatch", reloaded ^ EXPECTED_RELOADED_SLICES))
    _require(len(cached) + len(reloaded) == 41, len(cached) + len(reloaded))
    for key, (_, size, outer, inner) in details.items():
        check_load_sites(key, size, outer, inner, key in cached)
    print(f"PASS 41-slice CFG census: {len(cached)} CACHED, {len(reloaded)} RELOADED (all 12 Mac .53a..60 x86_64/arm64 reload)")
    return cached, reloaded, details


ROSTERS = [
    ("sim_0p", []),
    ("sim_1p_alive", [(101, 1010, True)]),
    ("sim_2p_alive", [(101, 1010, True), (102, 1020, True)]),
    ("sim_2p_mix", [(101, 1010, True), (102, 1020, False)]),
    ("sim_3p_mix", [(101, 1010, True), (102, 1020, False), (103, 1030, True)]),
]


def dynamic_5_targets(linux, queue_probe=False):
    """Execute next_turn on all 5 2.0.60 release binaries and verify exact [turn+8] reads."""
    results = {}

    # 1. Linux 2.0.60
    m = EmptyClient(12281)
    lin_entry, lin_size = 0x463DA0, 3126
    turn, life, q = m.managers[13], m.managers[11], m.queue
    arc = m.rq(turn + 24)
    buf = m.alloc(64 * 72)
    reads = []

    def lin_mem(u, typ, addr, size, val, _):
        pc = u.reg_read(UC_X86_REG_RIP)
        record_queue_access(reads, lin_entry, lin_size, pc, turn + 8, typ == UC_MEM_READ, addr, size)

    m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, lin_mem, begin=turn + 8, end=turn + 15)
    m.uc.ctl_flush_tb()
    res = {}
    for name, roster in ROSTERS:
        reads.clear()
        m.wr(buf, b"\xa5" * (72 * 64))
        m.wr(q + 16, pack("<5Q", 0, 64, buf, 62, 0))
        m.wr(m.managers[15] + 24, b"\x01")
        m.wr(m.tick + 64, pack("<I", 27))
        rot = m.alloc(max(4, 4 * len(roster)))
        for idx, (pid, _, _) in enumerate(roster):
            m.wr(rot + 4 * idx, pack("<I", pid))
        m.wr(arc + 16, pack("<5QII", 0, max(1, len(roster)), rot, len(roster), 0, 0, 0))
        m.wr(arc + 112, b"\x01")
        pmap, lmap = {}, {}
        for pid, sid, alive in roster:
            sbuf = m.alloc(4)
            m.wr(sbuf, pack("<I", sid))
            pmap[pid] = pack("<II4Q", pid, 0, 1, sbuf, 1, 0)
            lmap[sid] = pack("<IB3x", sid, int(alive))
        seed_map(linux, m, arc + 64, 40, pmap)
        seed_map(linux, m, m.rq(life + 16) + 24, 8, lmap)
        m.invoke(lin_entry, turn)
        check_events(m, q, buf, 64, roster)
        res[name] = [hex(x) for x in reads]
    _require(res == {
        "sim_0p": ["0x78a"],
        "sim_1p_alive": ["0xdd", "0x78a"],
        "sim_2p_alive": ["0xdd", "0x78a"],
        "sim_2p_mix": ["0xdd", "0x78a"],
        "sim_3p_mix": ["0xdd", "0x78a"],
    }, res)
    results["Linux 2.0.60"] = res

    # 2. Windows 2.0.60
    if not taw.DEFAULT_DLL.exists():
        taw.DEFAULT_DLL = WIN_DLL
    wm = taw.Image(taw.DEFAULT_DLL)
    allocs = wm.memory_imports()
    entry, size = wm.next_turn, wm.pdata[wm.next_turn]
    turn, arc, q, life, life_arc, tick, cfg, slot = [
        wm.alloc(n) for n in (56, 120, 88, 136, 120, 104, 96, 16 * 72)
    ]
    wm.wr(turn, pack("<7Q", 8, 1, BORROW, turn, q, 0, arc))
    wm.wq(life + 40, life_arc)
    wk_calls = [
        op.operands[0].imm
        for op in wm.ops(entry)
        if op.mnemonic == "call"
        and op.operands[0].type == cs.CS_OP_IMM
        and wm.symbols.get(op.operands[0].imm, "").endswith("::GraphwarModuleContainer::get_module_wk")
    ]
    _require(len(wk_calls) == 3, wk_calls)
    for obj, pc in zip((life, tick, cfg), wk_calls, strict=True):
        wm.hook(pc, lambda *_, o=obj: (wm.wq(o, wm.rq(o) + 1), o)[1])
    wreads = []

    def win_mem(u, typ, addr, sz, val, _):
        pc = u.reg_read(UC_X86_REG_RIP)
        record_queue_access(wreads, entry, size, pc, turn + 32, typ == UC_MEM_READ, addr, sz)

    wm.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, win_mem, begin=turn + 32, end=turn + 39)
    wm.uc.ctl_flush_tb()
    res = {}
    for name, roster in ROSTERS:
        wreads.clear()
        for rc in (life, life_arc, tick, cfg):
            wm.wr(rc, pack("<3Q", 8, 1, 0))
        wm.wr(tick + 88, pack("<I", 27))
        wm.wr(cfg + 48, b"\x01")
        wm.wr(slot, b"\xa5" * (72 * 16))
        wm.wr(q, pack("<11Q", 8, 1, 0, 16, slot, 14, 0, 0, 8, 0, 0))
        rot = wm.alloc(max(4, 4 * len(roster)))
        for idx, (pid, _, _) in enumerate(roster):
            wm.wr(rot + 4 * idx, pack("<I", pid))
        wm.wr(arc, pack("<7QII", 8, 1, 0, max(1, len(roster)), rot, len(roster), 0, 0, 0))
        wm.wr(arc + 112, b"\x01")
        pmap, lmap = {}, {}
        for pid, sid, alive in roster:
            sbuf = wm.alloc(4)
            allocs[sbuf] = (4, 4)
            wm.wr(sbuf, pack("<I", sid))
            pmap[pid] = pack("<II4Q", pid, 0, 1, sbuf, 1, 0)
            lmap[sid] = pack("<IB3x", sid, int(alive))
        seed_map(linux, wm, arc + 64, 40, pmap)
        seed_map(linux, wm, life_arc + 24, 8, lmap)
        wm.invoke(entry, turn + 24)
        check_events(wm, q, slot, 16, roster)
        res[name] = [hex(x) for x in wreads]
    _require(res == {
        "sim_0p": ["0x72c"],
        "sim_1p_alive": ["0xe1", "0x72c"],
        "sim_2p_alive": ["0xe1", "0x72c"],
        "sim_2p_mix": ["0xe1", "0x72c"],
        "sim_3p_mix": ["0xe1", "0x72c"],
    }, res)
    results["Windows 2.0.60"] = res

    # 3. Android 2.0.60
    am = A64(str(ANDROID))
    _require(sha256(am.data).hexdigest() == ANDROID_SHA256, "unexpected Android sha256")
    entry, size = 0x49B3E8, 2604
    getters = {key: wk for key, _, _, _, wk in arm_targets("arm64")}
    lookup = [getters[k] for k in ("GraphwarLifeManager", "GraphwarTickHandler", "GraphwarModeManager")]
    turn, arc, q, life, inner, tick, cfg, buf = [
        am.alloc(k) for k in (56, 120, 88, 136, 120, 104, 96, 72 * 16)
    ]
    am.wr(turn, pack("<7Q", 8, 1, BORROW, turn, q, 0, arc))
    am.wq(life + 40, inner)
    for obj, pc in zip((life, tick, cfg), lookup, strict=True):
        def mk(o):
            def h(u, *_):
                am.wq(o, am.rq(o) + 1)
                u.reg_write(UC_ARM64_REG_X0, o)
                u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_X30))
            return h
        am.uc.hook_add(UC_HOOK_CODE, mk(obj), begin=pc, end=pc)
    areads = []

    def arm_mem(u, typ, addr, sz, val, _):
        pc = u.reg_read(UC_ARM64_REG_PC)
        record_queue_access(areads, entry, size, pc, turn + 32, typ == UC_MEM_READ, addr, sz)

    am.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, arm_mem, begin=turn + 32, end=turn + 39)
    am.uc.ctl_flush_tb()
    res = {}
    for name, roster in ROSTERS:
        areads.clear()
        for rc in (life, inner, tick, cfg):
            am.wr(rc, pack("<3Q", 8, 1, 0))
        am.wr(tick + 88, pack("<I", 27))
        am.wr(cfg + 48, b"\x01")
        am.wr(buf, b"\xa5" * (72 * 16))
        am.wr(q, pack("<11Q", 8, 1, 0, 16, buf, 14, 0, 0, 8, 0, 0))
        rot = am.alloc(max(4, 4 * len(roster)))
        for idx, (pid, _, _) in enumerate(roster):
            am.wr(rot + 4 * idx, pack("<I", pid))
        am.wr(arc, pack("<7QII", 8, 1, 0, max(1, len(roster)), rot, len(roster), 0, 0, 0))
        am.wr(arc + 112, b"\x01")
        pmap, lmap = {}, {}
        for pid, sid, alive in roster:
            sbuf = am.alloc(4)
            am.wr(sbuf, pack("<I", sid))
            pmap[pid] = pack("<II4Q", pid, 0, 1, sbuf, 1, 0)
            lmap[sid] = pack("<IB3x", sid, int(alive))
        seed_map(linux, am, arc + 64, 40, pmap)
        seed_map(linux, am, inner + 24, 8, lmap)
        am.call(entry, [turn + 24], max_steps=200000)
        check_events(am, q, buf, 16, roster)
        res[name] = [hex(x) for x in areads]
    _require(res == {
        "sim_0p": ["0x58c"],
        "sim_1p_alive": ["0x98", "0x58c"],
        "sim_2p_alive": ["0x98", "0x58c"],
        "sim_2p_mix": ["0x98", "0x58c"],
        "sim_3p_mix": ["0x98", "0x58c"],
    }, res)
    results["Android 2.0.60"] = res

    # 4 & 5. Mac 2.0.60 x86_64 and arm64 (BOTH reload in-loop + synthetic queue-swap test!)
    mac60 = mac60_images(MAC60_DYLIB)
    expected_mac = {
        "x86_64": {
            "sim_0p": ["0x714"],
            "sim_1p_alive": ["0x274", "0x714"],
            "sim_2p_alive": ["0x274", "0x274", "0x714"],
            "sim_2p_mix": ["0x274", "0x222", "0x714"],
            "sim_3p_mix": ["0x274", "0x222", "0x274", "0x714"],
        },
        "arm64": {
            "sim_0p": ["0x54c"],
            "sim_1p_alive": ["0x1d0", "0x54c"],
            "sim_2p_alive": ["0x1d0", "0x1d0", "0x54c"],
            "sim_2p_mix": ["0x1d0", "0x198", "0x54c"],
            "sim_3p_mix": ["0x1d0", "0x198", "0x1d0", "0x54c"],
        },
    }
    for arch in ("x86_64", "arm64"):
        img = mac60[arch]
        arm = arch == "arm64"
        mm = MachMachine(img, lse=True)
        mutexes = {}
        mac_allocs = mac_imports(mm, mutexes=mutexes)
        entry = img.one("<graphwarrust::graphwar_turn_manager::GraphwarTurnManager>::next_turn")
        size = img.starts[img.starts.index(entry) + 1] - entry
        wk = [
            img.one(f"<graphwarrust::graphwar_module_container::GraphwarModuleContainer>::get_module_wk::<graphwarrust::{mod}::{cls}>")
            for mod, cls in [
                ("graphwar_life_manager", "GraphwarLifeManager"),
                ("graphwar_tick_handler", "GraphwarTickHandler"),
                ("graphwar_mode_manager", "GraphwarModeManager"),
            ]
        ]
        get_alive_pc = img.one("<graphwarrust::graphwar_life_manager::GraphwarLifeManager>::get_alive")
        add_event_pc = img.one("<graphwarrust::graphwar_event_queue::GraphwarEventQueue>::add_event")
        turn, arc, q, q_alt, life, inner, tick, cfg, buf = [
            mm.alloc(k) for k in (56, 128, 88, 88, 136, 128, 104, 96, 72 * 16)
        ]
        alt_buf = mm.alloc(72 * 16)
        pm_turn, pm_life = mm.alloc(64), mm.alloc(64)
        mm.wr(turn, pack("<7Q", 8, 1, BORROW, turn, q, 0, arc))
        mm.wq(life + 40, inner)
        for obj, pc in zip((life, tick, cfg), wk, strict=True):
            def mk(o):
                def h(u, *_):
                    mm.wq(o, mm.rq(o) + 1)
                    u.reg_write(mm.result, o)
                    if arm:
                        u.reg_write(mm.pc, u.reg_read(UC_ARM64_REG_X30))
                    else:
                        sp = u.reg_read(mm.sp)
                        ret = mm.rq(sp)
                        u.reg_write(mm.sp, sp + 8)
                        u.reg_write(mm.pc, ret)
                return h
            mm.uc.hook_add(UC_HOOK_CODE, mk(obj), begin=pc, end=pc)
        mreads = []

        def mac_mem(u, typ, addr, sz, val, _):
            pc = u.reg_read(mm.pc)
            record_queue_access(mreads, entry, size, pc, turn + 32, typ == UC_MEM_READ, addr, sz)

        mm.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, mac_mem, begin=turn + 32, end=turn + 39)
        swap_mode = [False]
        emit_targets = []

        def on_get_alive(u, *_):
            if swap_mode[0]:
                mm.wq(turn + 32, q_alt)

        def on_add_event(u, *_):
            if swap_mode[0]:
                arg0 = u.reg_read(UC_ARM64_REG_X0 if arm else UC_X86_REG_RDI)
                emit_targets.append(arg0 - 24)

        mm.uc.hook_add(UC_HOOK_CODE, on_get_alive, begin=get_alive_pc, end=get_alive_pc)
        mm.uc.hook_add(UC_HOOK_CODE, on_add_event, begin=add_event_pc, end=add_event_pc)
        mm.uc.ctl_flush_tb()

        def setup_and_run(roster):
            mreads.clear()
            emit_targets.clear()
            mutexes[pm_turn] = False
            mutexes[pm_life] = False
            mm.wq(turn + 32, q)
            for rc in (life, tick, cfg):
                mm.wr(rc, pack("<3Q", 8, 1, 0))
            mm.wr(inner, pack("<4Q", 8, 1, pm_life, 0))
            mm.wr(tick + 88, pack("<I", 27))
            mm.wr(cfg + 48, b"\x01")
            mm.wr(q, pack("<11Q", 8, 1, 0, 16, buf, 14, 0, 0, 8, 0, 0))
            mm.wr(q_alt, pack("<11Q", 8, 1, 0, 16, alt_buf, 14, 0, 0, 8, 0, 0))
            for p in (buf, alt_buf):
                mm.wr(p, b"\xa5" * (72 * 16))
            rot = mm.alloc(max(4, 4 * len(roster)))
            for idx, (pid, _, _) in enumerate(roster):
                mm.wr(rot + 4 * idx, pack("<I", pid))
            mm.wr(arc, pack("<8QII", 8, 1, pm_turn, 0, max(1, len(roster)), rot, len(roster), 0, 0, 0))
            mm.wr(arc + 32 + 88, b"\x01")
            pmap, lmap = {}, {}
            for pid, sid, alive in roster:
                sbuf = mm.alloc(4)
                mac_allocs[sbuf] = 4
                mm.wr(sbuf, pack("<I", sid))
                pmap[pid] = pack("<II4Q", pid, 0, 1, sbuf, 1, 0)
                lmap[sid] = pack("<IB3x", sid, int(alive))
            seed_map(linux, mm, arc + 32 + 40, 40, pmap)
            seed_map(linux, mm, inner + 32, 8, lmap)
            mm.invoke(entry, turn + 24)
            check_events(mm, q, buf, 16, None if swap_mode[0] else roster)
            check_events(mm, q_alt, alt_buf, 16, roster if swap_mode[0] else None)
            _require(not mutexes[pm_turn] and not mutexes[pm_life], (arch, "mutex left locked"))

        res = {}
        for name, roster in ROSTERS:
            swap_mode[0] = False
            setup_and_run(roster)
            res[name] = [hex(x) for x in mreads]
        _require(res == expected_mac[arch], (arch, res))
        results[f"Mac 2.0.60 {arch}"] = res

        if queue_probe:
            # Synthetic swap during get_alive: official Mac 2.0.60 uses the RELOADED q_alt!
            swap_mode[0] = True
            for alive in (False, True):
                setup_and_run([(101, 1010, alive)])
                _require(emit_targets == [q_alt, q_alt], (arch, alive, emit_targets))
            print(f"PASS Mac 2.0.60 {arch} synthetic queue-swap: tag-43 & tag-49 BOTH used reloaded queue")

    print("PASS 5-target 2.0.60 dynamic [turn+8] execution: Linux/Windows/Android=CACHED (1,2,2,2,2), Mac x86_64/arm64=RELOADED (1,2,3,3,4)")
    return results


def find_direct_callers(t_va, t_code, target):
    callers = []
    for m in re.finditer(rb"[\xe8\xe9]", t_code):
        if m.start() + 5 <= len(t_code):
            pc = t_va + m.start()
            disp = int.from_bytes(t_code[m.start() + 1 : m.start() + 5], "little", signed=True)
            if pc + 5 + disp == target:
                callers.append(pc)
    return callers


def find_plus8_stores(code, entry):
    md = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md.detail = True
    return [
        (i.address - entry, f"{i.mnemonic} {i.op_str}")
        for i in md.disasm(code, entry)
        if i.mnemonic == "mov"
        and i.operands[0].type == cs.x86.X86_OP_MEM
        and i.operands[0].mem.disp == 8
        and i.operands[0].mem.index == 0
        and i.operands[0].size == 8
        and i.reg_name(i.operands[0].mem.base) not in ("rsp", "rip")
    ]


def audit_callgraph_immutability():
    """Check two callees and specific Windows stores, without claiming full reachability."""
    from v3_gap_b6_backend_drop import parse_elf_eh_frame

    e = Elf(str(LINUX))
    rels = e.relative_relocs()
    check_got_control(rels)
    text = e.sec(".text")
    t_va, t_code = text["addr"], e.read(text["addr"], text["size"])
    direct_callers = find_direct_callers(t_va, t_code, 0x463DA0)
    _require(direct_callers == [0x470266, 0x475DB5], [hex(x) for x in direct_callers])

    # Confirm both callees get_alive (0x454950) & add_event (0x3d3530) make zero indirect register calls
    # and zero calls targeting next_turn (0x463da0)
    eh = e.sec(".eh_frame")
    fdes = parse_elf_eh_frame(e.data, eh["offset"], eh["size"], eh["addr"])
    md = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md.detail = True
    for name, va, num in (("get_alive", 0x454950, 6), ("add_event", 0x3D3530, 3)):
        indirect = 0
        lo, hi, _ = fdes[va]
        for ins in md.disasm(e.read(lo, hi - lo), lo):
            if ins.mnemonic == "call":
                op = ins.operands[0]
                if op.type == cs.CS_OP_IMM:
                    _require(op.imm != 0x463DA0, (name, hex(op.imm)))
                elif op.type == cs.x86.X86_OP_MEM and ins.reg_name(op.mem.base) == "rip":
                    slot = ins.address + ins.size + op.mem.disp
                    _require(slot in rels and rels[slot] != 0x463DA0, (name, hex(slot)))
                    indirect += 1
                else:
                    raise AssertionError((name, "unexpected indirect call", ins.op_str))
        _require(indirect == num, (name, indirect))

    # Only unindexed 64-bit mov stores at displacement +8 are considered here.
    pe = PE(WIN_DLL)
    pdata = {pe.image_base + a: b - a for a, b, _ in iter_unpack("<III", pe.read(*pe.data_dirs[3]))}
    syms = read_elf_syms(WIN_DLL)
    turn_syms = [(a, r) for a, _, r in syms if "GraphwarTurnManager" in r]
    dem = demangle_rust([r for _, r in turn_syms])
    checked_methods = []
    for (a, _), d in zip(turn_syms, dem):
        dn = strip_hash(d)
        if a in pdata and re.fullmatch(r"graphwarrust::graphwar_turn_manager::GraphwarTurnManager::\w+", dn):
            sz = pdata[a]
            stores8 = find_plus8_stores(pe.read(a - pe.image_base, sz), a)
            _require(not stores8, (dn, stores8))
            checked_methods.append(dn.split("::")[-1])
    _require(len(checked_methods) == 12, checked_methods)
    print(
        f"PASS Linux next_turn call sites={[hex(x) for x in direct_callers]} "
        f"(0 GOT, pos_ctrl=0x9bac98, get_alive/add_event: 6/3 GOT calls, 0 register calls); "
        f"Windows 0/{len(checked_methods)} GraphwarTurnManager methods with matching 64-bit mov stores at +8"
    )


def run_ablation_bc(bc_path, expect_base_loads=4):
    """Run 8-way LLVM opt captures(none) causal ablation on a thin-lto-after-import .bc."""
    ll_full = subprocess.check_output(["llvm-dis", "-o", "-", str(bc_path)], text=True)
    [nt_sym] = re.findall(r"define [^\n]*@([A-Za-z0-9_$.]*9next_turn)\(", ll_full)
    pats = [
        r"_RINvMNtCs[0-9a-zA-Z]+_11gw2_rebuild25graphwar_module_containerNtB3_23GraphwarModuleContainer13get_module_wkNtNtB5_21graphwar_life_manager19GraphwarLifeManagerEB5_",
        r"_RINvMNtCs[0-9a-zA-Z]+_11gw2_rebuild25graphwar_module_containerNtB3_23GraphwarModuleContainer13get_module_wkNtNtB5_21graphwar_tick_handler19GraphwarTickHandlerEB5_",
        r"_RINvMNtCs[0-9a-zA-Z]+_11gw2_rebuild25graphwar_module_containerNtB3_23GraphwarModuleContainer13get_module_wkNtNtB5_21graphwar_mode_manager19GraphwarModeManagerEB5_",
    ]
    with tempfile.TemporaryDirectory() as td:
        ext = Path(td) / "nt.ll"
        subprocess.run(["llvm-extract", f"--func={nt_sym}", "-S", "-o", str(ext), str(bc_path)], check=True)
        base_ll = ext.read_text()
        table = {}
        for life in (0, 1):
            for t in (0, 1):
                for m in (0, 1):
                    mod = base_ll
                    for pat, flag in zip(pats, (life, t, m), strict=True):
                        if flag:
                            mod, n = re.subn(
                                rf"(declare[^\n]*@{pat}\([^)]*)captures\([^)]+\)",
                                r"\1captures(none)",
                                mod,
                            )
                        else:
                            mod, n = re.subn(
                                rf"(declare[^\n]*@{pat}\([^)]*)captures\([^)]+\)",
                                r"\1captures(address, read_provenance)",
                                mod,
                            )
                        _require(n == 1, (pat, flag, n))
                    out = subprocess.check_output(
                        ["opt", "-passes=default<O3>", "-S", "-o", "-"], input=mod, text=True
                    )
                    fn = re.search(r"(define [^\n]*9next_turn[^\n]*\n.*?\n\})", out, re.S).group(1)
                    ro = "readonly" in fn.splitlines()[0].split("(")[1]
                    geps = re.findall(r"(%[A-Za-z0-9_.]+)\s*=\s*getelementptr[^\n]*%0,\s*i64\s*8\b", fn)
                    lcnt = sum(len(re.findall(rf"=\s*load ptr, ptr {re.escape(g)}\b", fn)) for g in geps)
                    table[(life, t, m)] = (ro, lcnt)
        _require(table[(1, 1, 1)] == (True, 3), table)
        for key, val in table.items():
            if key != (1, 1, 1):
                _require(val == (False, 4), (key, val))
        print(f"PASS 8-way LLVM opt ablation on {bc_path.name}: ONLY (1,1,1)->(readonly=True, 3 loads); all 7 other combos->(readonly=False, 4 loads)")


def run_negatives():
    """Run 6 functional binary-mutation negative controls through the real analyzers."""
    # Negative 1 (x86_64 CACHED -> RELOADED): patch Linux 2.0.60 in-loop 4B nop @+0x14c with `mov rdi, [r15+8]`
    e = Elf(str(LINUX))
    lcode = bytearray(e.read(0x463DA0, 3126))
    _require(lcode[0x14C:0x150] == bytes.fromhex("0f1f4000"), lcode[0x14C:0x150].hex())
    lcode[0x14C:0x150] = bytes.fromhex("498b7f08")  # mov rdi, [r15+8]
    _, in_l = classify_next_turn_loads(0x463DA0, bytes(lcode), arm=False)
    _require([o for o, _, _ in in_l] == [0x14C], in_l)

    # Negative 2 (x86_64 RELOADED -> CACHED): NOP out both in-loop loads @0x222, 0x274 in Mac 2.0.60 x86_64
    mac_data = release_path(releases()["m60"], RUST, base=HIST_BASE).read_bytes()
    mac_slices = mac_inputs(mac_data, "m60")
    mtext, mbounds, _ = parse_macho(mac_slices["x86_64"])
    m_entry = 0x1942C0
    m_sz = mbounds[m_entry] - m_entry
    mcode = bytearray(mtext[1][m_entry - mtext[0] : m_entry - mtext[0] + m_sz])
    md = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    for ins in md.disasm(bytes(mcode), m_entry):
        if ins.address - m_entry in (0x222, 0x274):
            off = ins.address - m_entry
            mcode[off : off + ins.size] = b"\x90" * ins.size
    _, min_l = classify_next_turn_loads(m_entry, bytes(mcode), arm=False, allow_tail_jtbl=True)
    _require(min_l == [], min_l)

    # Negative 3 (arm64 CACHED -> RELOADED): patch Android 2.0.60 in-loop +0xcc with `ldr x0, [x19, #8]`
    aelf = Elf64(ANDROID)
    acode = bytearray(aelf.read(0x49B3E8, 2604))
    acode[0xCC:0xD0] = bytes.fromhex("600640f9")  # ldr x0, [x19, #8]
    _, ain_l = classify_next_turn_loads(0x49B3E8, bytes(acode), arm=True)
    _require([o for o, _, _ in ain_l] == [0xCC], ain_l)

    # Negative 4 (arm64 RELOADED -> CACHED): replace Mac 2.0.60 arm64 in-loop loads @0x198, 0x1d0 with arm64 nop
    atext, abounds, _ = parse_macho(mac_slices["arm64"])
    a_entry = 0x97E90
    a_sz = abounds[a_entry] - a_entry
    amcode = bytearray(atext[1][a_entry - atext[0] : a_entry - atext[0] + a_sz])
    for off in (0x198, 0x1D0):
        amcode[off : off + 4] = bytes.fromhex("1f2003d5")  # nop
    _, amin_l = classify_next_turn_loads(a_entry, bytes(amcode), arm=True)
    _require(amin_l == [], amin_l)

    # Negative 5 (direct-caller & Windows [+8] store scanners): synthetic call & store detected
    text = e.sec(".text")
    t_va = text["addr"]
    t_mut = bytearray(e.read(t_va, text["size"]))
    patch_va = t_va + 0x10
    disp = 0x463DA0 - (patch_va + 5)
    t_mut[0x10:0x15] = b"\xe8" + disp.to_bytes(4, "little", signed=True)
    _require(len(find_direct_callers(t_va, bytes(t_mut), 0x463DA0)) == 3, "failed to detect synthetic 3rd caller")
    _require(
        len(find_plus8_stores(bytes.fromhex("48894108c3"), 0x180000000)) == 1,
        "failed to detect synthetic mov [rcx+8], rax",
    )

    # Negative 6 (GOT positive control): tampered GOT slot 0x9bac98 rejected
    rels = dict(e.relative_relocs())
    rels[0x9BAC98] = 0x463DA0
    expect_rejection("positive GOT control failed", check_got_control, rels)
    print("PASS 6 functional binary-mutation negative controls rejected/detected")


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    ap.add_argument("--queue-probe", action="store_true")
    ap.add_argument("--ablation-bc", type=Path, action="append", default=[])
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O (dependencies use assertions)")
    audit_all_41_slices()
    linux = LinuxOracle()
    dynamic_5_targets(linux, queue_probe=args.queue_probe)
    audit_callgraph_immutability()
    for bc in args.ablation_bc:
        run_ablation_bc(bc)
    if not args.ablation_bc:
        print("NOT RUN LLVM ablation (no --ablation-bc input)")
    if args.negative:
        run_negatives()


if __name__ == "__main__":
    main()
