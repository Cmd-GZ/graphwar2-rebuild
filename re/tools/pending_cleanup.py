"""Synthetic unwind at the real turn borrow conflict or the query call."""

import argparse
import gc
import struct
import subprocess
from pathlib import Path
from unittest import TestCase

from pending_boundaries import ORIGINAL, REF, SAMPLES, entries, sha
from pending_manifest import check_products
from pending_reentry import MUT, PC, SP, X0, X30, prepared, scenario
from pending_visibility import SOLDIERS
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn import arm64_const as a
from v3_gap_b6_backend_drop import (
    disasm_arm64,
    parse_elf_eh_frame,
    parse_lsda,
    resolve_arm64_call,
)


def frame(m):
    sec = m.secmap[".eh_frame"]
    return parse_elf_eh_frame(m.data, sec["off"], sec["size"], sec["va"])


def table(m, f, target):
    start, end, lsda = f[target]
    assert start == target and lsda > 0
    return parse_lsda(m.rd(lsda, 16384), start, lsda)


def lp(t, pc):
    rows = [(landing, a) for x, y, landing, a in t if x <= pc < y]
    assert len(rows) == 1 and rows[0][1] == 0
    return rows[0][0]


MARK = 0xAD472F
REGS = [SP, *(getattr(a, f"UC_ARM64_REG_X{i}") for i in range(19, 31))]


def snapshot(m):
    return {r: m.uc.reg_read(r) for r in REGS}


def simulate(m, lp_addr, env, resume):
    """Begin at one LSDA landing pad with the caller's pre-call stack and saved registers."""
    restored = []

    def restore(u, pc, size, _):
        assert not restored and u.reg_read(X0) == MARK and u.reg_read(X0 + 1) == 0
        for r, v in env.items():
            u.reg_write(r, v)
        restored.append(pc)

    tok = m.uc.hook_add(UC_HOOK_CODE, restore, begin=lp_addr, end=lp_addr)
    m.uc.ctl_flush_tb()
    result = m.call(lp_addr, (MARK, 0), max_steps=50_000, stop_at=resume)
    m.uc.hook_del(tok)
    assert restored == [lp_addr] and m.uc.reg_read(PC) == resume and result == MARK
    call = m.uc.reg_read(X30) - 4
    [inst] = disasm_arm64(m.rd(call, 4), call)
    assert inst.mnemonic == "bl" and resolve_arm64_call(inst) == resume
    return call


def inputs(key, root, phase):
    p, two, _ = scenario(key, root)
    m = p.m
    if phase == 4:
        p.refresh(2, False)
        p.pump()
        p.send(47, 1)
        p.pump()
        assert p.ids() == (250,)
        out = prepared(p, 30, 4)
    else:
        out = two
    assert m.rd(p.g + 288, 1) == bytes([6 - phase])
    assert set(p.ids()) == ({250} if phase == 4 else SOLDIERS)
    return p, out, prepared(p, 33, 230)


def fire(p, event, phase, old):
    m = p.m
    ids = p.ids()
    small = (phase == 4) if old else (phase == 2)
    assert set(ids) == ({250} if small else SOLDIERS)
    fired = [x for x in ids if x != 230]
    m.invoke(m.remote, event, m.client, m.modules)
    assert p.ids() == tuple(fired) and len(fired) == (1 if small else 5)
    p.check_queue([(30, phase), (33, 230)])
    return (len(ids), len(fired))


def normal(key, root, phase):
    p, out, event = inputs(key, root, phase)
    m = p.m
    m.invoke(m.remote, out, m.client, m.modules)
    assert m.rd(p.g + 288, 1) == bytes([phase])
    assert m.rq(p.g - 8) == 0 and m.rq(p.t - 8) == 0 and m.rq(p.g - 24) == 1
    p.check_queue([(30, phase)])
    return fire(p, event, phase, False)


def clean(key, root, mode, phase, ref):
    p, out, event = inputs(key, root, phase)
    m = p.m
    old = p.words()
    buf = m.rd(old[1], 4 * old[2])
    names = (
        {name: k for k, name in m.names}
        if key != "orig"
        else {
            r[2]: int(r[0], 16)
            for line in subprocess.check_output(
                ["nm", "-C", REF], text=True
            ).splitlines()
            if len(r := line.split(None, 2)) == 3 and r[1] in ("t", "T")
        }
    )
    unwind = names["_Unwind_Resume"]
    panic = names["core::cell::panic_already_mutably_borrowed"]
    f = frame(m)
    s = table(m, f, p.state)
    h = table(m, f, m.remote)
    s0 = p.stores[0][1]
    s1 = p.stores[-1][1]
    zero = [
        (x, y)
        for x, y, pad, act in s
        if x <= s0 - 20 and y >= s1 + 4 and pad == 0 and act == 0
    ]
    assert len(zero) == 1
    for pc in range(s0 - 20, s1 + 4, 4):
        assert lp(s, pc) == 0
    dispatch = p.rc_sites["dispatch"]
    outer = lp(h, dispatch)
    assert outer
    caller = []
    w = []
    reads = []
    stage = "initial"

    def save(u, pc, size, _):
        assert u.reg_read(X0) == p.g
        assert m.rq(p.g - 8) == MUT
        caller.append(snapshot(m))

    def memory(u, op, addr, width, val, _):
        pc = u.reg_read(PC)
        if (
            addr < p.pending + 24
            and p.pending < addr + width
            or addr < old[1] + 4 * old[0]
            and old[1] < addr + width
        ):
            reads.append((pc, op, addr, width))
        if op == UC_MEM_WRITE:
            name = {
                p.t - 24: "tr",
                p.g - 24: "gr",
                p.g - 8: "gs",
                p.t - 8: "ts",
                m.queue + 48: "q",
                p.g + 288: "state",
            }.get(addr)
            if name:
                w.append((stage, name, val & MUT, pc))

    m.uc.hook_add(UC_HOOK_CODE, save, begin=dispatch, end=dispatch)
    m.uc.hook_add(UC_HOOK_MEM_WRITE | UC_HOOK_MEM_READ, memory)
    m.uc.ctl_flush_tb()
    prior = MUT if mode == "busy" else 1
    if mode == "shared":
        p.hold = 1
    m.wq(p.t - 8, prior)
    at = panic if mode == "busy" else p.query
    m.call(m.remote, (out, m.client, m.modules), max_steps=1_000_000, stop_at=at)
    u = m.uc
    assert u.reg_read(PC) == at
    assert len(caller) == 1
    pre = snapshot(m)
    site = pre[X30] - 4
    [inst] = disasm_arm64(m.rd(site, 4), site)
    assert inst.mnemonic == "bl" and resolve_arm64_call(inst) == at
    inner = lp(s, site)
    assert inner
    assert lp(s, s1) == 0
    bad = [t for t in s if t[0] <= site < t[1]]
    with TestCase().assertRaises(AssertionError):
        lp(s + bad, site)
    with TestCase().assertRaises(AssertionError):
        lp([t for t in s if t not in bad], site)
    if key == "orig":
        assert zero == [(0x4AE4A0, 0x4AE57C)] and (dispatch, outer) == (
            0x3E7FA4,
            0x3E8F44,
        )
        assert (site, inner) == {
            ("busy", 2): (0x4AE594, 0x4AE5D4),
            ("busy", 4): (0x4AE584, 0x4AE5F8),
            ("shared", 2): (0x4AE49C, 0x4AE59C),
            ("shared", 4): (0x4AE460, 0x4AE5B0),
        }[mode, phase]
    if mode == "busy":
        ptr, n, row, col = struct.unpack("<QQII", m.rd(u.reg_read(X0), 24))
        assert n < 1024 and m.rd(ptr, n).endswith(b"src/graphwar_game_state_manager.rs")
        if key == "orig":
            assert (row, col) == ((224, 54) if phase == 2 else (231, 54))
        location = f"{row}:{col}"
    else:
        location = "synthetic_throw"

    def verify(before, during):
        assert m.rq(p.g - 8) == (MUT if during else 0)
        assert m.rq(p.g - 24) == (2 if during else 1)
        assert m.rq(p.t - 24) == (2 if before else 1)
        assert m.rq(p.t - 8) == (prior + 1 if before and mode != "busy" else prior)
        assert m.rd(p.g + 288, 1) == bytes([phase]) and m.rq(m.queue + 16) == 0
        p.check_queue([(30, phase)])
        assert not reads and p.words() == old and m.rd(old[1], 4 * old[2]) == buf

    verify(True, True)
    assert [(k, v) for _, k, v, pc in w] == [
        ("gr", 2),
        ("gs", MUT),
        ("state", phase),
        ("q", 1),
        ("tr", 2),
    ] + ([("ts", prior + 1)] if mode != "busy" else [])
    stage = "inner"
    c1 = simulate(m, inner, pre, unwind)
    verify(False, True)
    stage = "outer"
    c2 = simulate(m, outer, caller[0], unwind)
    verify(False, False)
    actual = [(d, k, v) for d, k, v, pc in w if d != "initial"]
    if key == "orig":
        assert (c1, c2) == (0x4AE61C, 0x3E9958)
        assert [pc for d, k, v, pc in w if d == "outer"] == [0x3E8F50, 0x3E9360]
    assert actual == ([("inner", "ts", prior)] if mode != "busy" else []) + [
        ("inner", "tr", 1),
        ("outer", "gs", 0),
        ("outer", "gr", 1),
    ], w
    # This is a separate counterfactual reader. Do not resume the platform unwinder.
    stage = "post"
    artificial = fire(p, event, phase, True)
    assert artificial != ref and m.rq(p.t - 8) == prior
    assert reads[0][1] != UC_MEM_WRITE and reads[0][2:] == (p.pending + 16, 8)
    assert any(op != UC_MEM_WRITE and addr == old[1] for _, op, addr, width in reads)
    print(
        key,
        phase,
        mode,
        "no_landing",
        hex(zero[0][0]),
        hex(zero[0][1]),
        "location",
        location,
        "inner",
        hex(site),
        hex(inner),
        hex(c1),
        "outer",
        hex(dispatch),
        hex(outer),
        hex(c2),
        "writes",
        " ".join(f"{k}={v}@{pc:x}" for d, k, v, pc in w if d in ("inner", "outer")),
        "probe",
        artificial,
        "normal",
        ref,
        "read",
        hex(reads[0][0]),
        flush=True,
    )
    return site, inner, outer


def main(root):
    assert sha(REF.read_bytes()) == ORIGINAL
    check_products(root, SAMPLES)
    for k in ("orig", *SAMPLES):
        if k != "orig":
            entries(root / SAMPLES[k][0], *SAMPLES[k][1:])
        cases = {}
        for phase in [2, 4]:
            ref = normal(k, root, phase)
            for mode in ["busy", "shared"]:
                cases[phase, mode] = clean(k, root, mode, phase, ref)
                gc.collect()
        assert (
            len(set(x[0] for x in cases.values())) == 4
            and len(set(x[2] for x in cases.values())) == 1
        )
        print(
            "PASS",
            k,
            "four exceptions, two nesting levels, verified before each resume",
            flush=True,
        )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("run without -O")
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--check", action="store_true", required=True)
    args = parser.parse_args()
    main(args.dir)
