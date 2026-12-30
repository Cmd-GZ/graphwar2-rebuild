"""Ask the next real reader and event pump, separately, in suspended states.
The VM is discarded after each cut; the outer call never runs with changed inputs.
"""

import argparse
import gc
import struct
from pathlib import Path
from unittest import TestCase

from crossarch_emu import MAGIC, TRAP, TRAP_SZ
from pending_boundaries import ORIGINAL, REF, SAMPLES, entries, sha
from pending_manifest import check_products
from pending_visibility import FIRE, HIGH, MUT, STACK, STACK_SZ, Conflict, Probe, packet
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn import arm64_const as a

SP = a.UC_ARM64_REG_SP
PC = a.UC_ARM64_REG_PC
X0 = a.UC_ARM64_REG_X0
X30 = a.UC_ARM64_REG_X30


def prepared(p, tag, value):
    m = p.m
    w = m.alloc(256)
    e = m.alloc(72)
    raw = packet(tag, value)
    m.wr(w, raw)
    m.decode_event(e, w, len(raw))
    assert m.rq(e) == HIGH + tag
    return e


def scenario(key, root):
    path = None if key == "orig" else root / SAMPLES[key][0]
    role = "A" if key == "orig" else "legacy-plain" if key.startswith("96") else "B"
    p = Probe(path, role, role == "B")
    p.setup()
    p.refresh(2, False)
    p.pump()
    p.issue(FIRE, 230)
    p.pump()
    p.refresh(4, False)
    p.pump()
    p.send(47, 0)
    p.pump()
    assert p.words()[::2] == (8, 6)
    return p, prepared(p, 30, 2), prepared(p, 33, 250)


def check_shape(seq, released, role, fresh, op, result):
    # Only this comparison routine sees the negative inputs. The guest is unmodified.
    if op == "pump":
        assert seq == [] and result == "ok", "pump inspected the vector"
    elif not released:
        assert isinstance(result, tuple) and len(result) == 2, result
        assert seq == [("flag", "r", 0, 8, MUT)], "early access"
    else:
        assert result == "ok"
        ok = [
            ("flag", "r", 0, 8, 0),
            ("flag", "w", 0, 8, MUT),
            ("header", "r", 16, 8, 1),
            ("header", "r", 8, 8, fresh[1]),
            ("new", "r", 0, 4, 250),
            ("header", "w", 16, 8, 0),
            ("flag", "r", 0, 8, MUT),
            ("flag", "w", 0, 8, 0),
        ]
        if role == "B":
            ok[1], ok[2] = ok[2], ok[1]
        assert seq == ok, ("reader shape", seq, ok)


def cut_at(key, root, base=None, index=None, op=None):
    """Build a fresh client. First capture the route, then stop before one instruction."""
    p, out, inside = scenario(key, root)
    m = p.m
    uc = m.uc
    old = p.words()
    sites = dict(p.stores)
    start = p.stores[0][1]
    fin = sites["drop"]
    last = p.rc_sites["release_30"]
    assert start == min(sites.values()) and sites["ptr"] == sites["cap"]
    cut = None if base is None else base[index]
    seq = []
    deallocated = []
    nested = False
    accesses = []
    stacks = []
    outer_unlock = []
    imported = []
    fresh = None
    reads = []

    def instruction(u, pc, size, _):
        nonlocal fresh
        if nested:
            if pc == fn:
                assert not stacks
                u.reg_write(SP, STACK + (STACK_SZ // 2))
                stacks.append(u.reg_read(SP))
            return
        if (seq and seq[-1] != last + 4) or pc == start - 20:
            seq.append(pc)
            if pc == start - 20:
                fresh = struct.unpack("<3Q", m.rd(u.reg_read(SP) + 8, 24))
                assert (
                    fresh[::2] == (4, 1)
                    and fresh[1] != old[1]
                    and m.u32(fresh[1]) == 250
                )
            if pc in m.imports:
                assert m.imports[pc] == "free" and u.reg_read(X0) == old[1]
                deallocated.append(u.reg_read(X30))
                assert m.rq(p.g - 8) == MUT
                assert p.words() == old and m.rq(p.t - 8) == 1

    def observe(pc, write, addr, width, value):
        for k, low, h in (
            ("flag", p.g - 8, p.g),
            ("header", p.pending, p.pending + 24),
            ("old", old[1], old[1] + 4 * old[0]),
            ("new", fresh[1], fresh[1] + 4 * fresh[0]),
        ):
            if addr < h and low < addr + width:
                val = (
                    value & MUT
                    if write
                    else int.from_bytes(uc.mem_read(addr, width), "little")
                )
                accesses.append((pc, k, "w" if write else "r", addr - low, width, val))
        if addr < queue_slot + 72 and queue_slot < addr + width and not write:
            reads.append(pc)

    def memory(u, op, addr, width, value, _):
        pc = u.reg_read(PC)
        if nested:
            observe(pc, op == UC_MEM_WRITE, addr, width, value)
        elif op == UC_MEM_WRITE and addr == p.g - 8:
            outer_unlock.append((pc, value & MUT))

    uc.hook_add(UC_HOOK_CODE, instruction)
    uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, memory)
    uc.ctl_flush_tb()
    m.call(m.remote, (out, m.client, m.modules), max_steps=1_000_000, stop_at=cut)
    assert uc.reg_read(PC) == (cut if cut is not None else MAGIC)
    if base is None:
        assert len(seq) == len(set(seq)) and seq[-1] == last + 4 and seq[-2] == last
        assert [m.imports[x] for x in seq if x in m.imports] == ["free"]
        assert deallocated == [start - 16] and p.words() == fresh
        assert seq[seq.index(start - 16) : seq.index(fin) + 1] == list(
            range(start - 16, fin + 1, 4)
        )
        ops = [
            list(p.disasm.disasm_lite(m.rd(pc, 4), pc))[0][2]
            for pc in seq
            if pc not in m.imports
        ]
        if key == "orig":
            assert (seq[0], start, fin, last, seq[-1]) == (
                0x4AE4B8,
                0x4AE4CC,
                0x4AE4E4,
                0x3E7FB4,
                0x3E7FB8,
            )
        assert ops[:7] == ["bl", "b", "b", "adrp", "ldr", "add", "br"], ops
        assert not set(ops[7:]) & {"bl", "blr", "br", "svc", "brk", "hvc"}
        assert not m.rq(p.g - 8) and m.rq(p.g - 24) == 1
        print(
            key,
            "route",
            " ".join("free" if pc in m.imports else f"{pc:x}" for pc in seq),
        )
        return seq
    assert seq == base[: index + 1] and seq[-1] == cut
    assert fresh is not None
    cur = p.words()
    turn = m.rq(p.t - 8)
    gsm = m.rq(p.g - 8)
    assert m.rq(p.g - 24) == 2
    assert outer_unlock == [(p.rc_sites["loan_30"], MUT)] + (
        [(last, 0)] if cut == last + 4 else []
    )
    released = cut == last + 4
    assert gsm == (0 if released else MUT)
    assert deallocated == ([start - 16] if index >= base.index(start - 16) else [])
    assert cur == tuple(
        (fresh if index > base.index(sites[n]) else old)[i]
        for i, n in enumerate(("cap", "ptr", "len"))
    )
    assert turn == int(index <= base.index(sites["release"]))
    p.check_queue([(30, 2)])
    queue_slot = m.rq(m.queue + 32) + m.rq(m.queue + 40) * 72
    assert m.rq(queue_slot) == HIGH + 30
    fn = m.remote if op == "fire" else m.pump
    args = (inside, m.client, m.modules) if op == "fire" else (m.handler,)
    orig_sp = uc.reg_read(SP)
    assert orig_sp > STACK + STACK_SZ // 2
    saved = m.rd(orig_sp, STACK + STACK_SZ - orig_sp)
    # Trap models may read or write guest bytes through Python methods, not CPU hooks.
    old_import = m._do_import

    def watched(name):
        pc = uc.reg_read(PC)
        imported.append(name)
        oldread, oldwrite = m.rd, m.wr

        def rd(pos, n):
            observe(pc, False, pos, n, 0)
            return oldread(pos, n)

        def wr(pos, data):
            observe(pc, True, pos, len(data), 0)
            return oldwrite(pos, data)

        m.rd = rd
        m.wr = wr
        try:
            return old_import(name)
        finally:
            m.rd, m.wr = oldread, oldwrite

    m._do_import = watched
    nested = True
    try:
        m.invoke(fn, *args)
        result = "ok"
    except Conflict as exc:
        result = exc.args
    nested = False
    assert saved == m.rd(orig_sp, STACK + STACK_SZ - orig_sp) and len(stacks) == 1
    shape = [a[1:] for a in accesses]
    check_shape(shape, released, p.role, fresh, op, result)
    assert not imported, imported
    if op == "fire":
        if not released:
            if key == "orig":
                assert result == (620, 23)
            assert not reads and p.words() == cur
            p.check_queue([(30, 2)])
        else:
            assert p.words() == cur[:2] + (0,)
            p.check_queue([(30, 2), (33, 250)])
    else:
        assert len(reads) == 9 and p.words() == cur
        p.check_queue([])
    altered = (
        shape + [("header", "r", 16, 8, cur[2])]
        if not released or op == "pump"
        else shape[:2] + shape[3:]
    )
    with TestCase().assertRaises(AssertionError):
        check_shape(altered, released, p.role, fresh, op, result)
    print(
        key,
        index,
        f"{cut:x}",
        op,
        cur[0],
        "new" if cur[1] == fresh[1] else "old",
        cur[2],
        turn,
        "ready" if released else "busy",
        str(result).replace(" ", ""),
        len(reads),
        ",".join(imported) or "-",
        ",".join(f"{pc:x}:{name}{rw}{off}" for pc, name, rw, off, n, v in accesses)
        or "-",
        flush=True,
    )
    return (op, released, cur[0] < cur[2], len(deallocated) > 0 and cur[1] == old[1])


def main(root):
    keys = ("orig", *SAMPLES)
    check_products(root, SAMPLES)
    assert sha(REF.read_bytes()) == ORIGINAL
    for key in keys:
        if key != "orig":
            entries(root / SAMPLES[key][0], *SAMPLES[key][1:])
        print(
            "sample",
            key,
            sha((REF if key == "orig" else root / SAMPLES[key][0]).read_bytes()),
            flush=True,
        )
        trace = cut_at(key, root)
        rows = []
        for i, pc in enumerate(trace):
            # A trap is an emulated import, not an instruction of the target image.
            if TRAP <= pc < TRAP + TRAP_SZ:
                continue
            for op in ["fire", "pump"]:
                rows.append(cut_at(key, root, trace, i, op))
                gc.collect()
        assert len(rows) == 2 * (len(trace) - 1)
        assert len(rows) == (60 if key.startswith("96") else 58)
        n = len(rows) // 2
        assert sum(r[1] for r in rows) == 2
        assert sum(r[2] for r in rows) == (0 if key.startswith("99") else 8)
        assert sum(r[3] for r in rows) == (16 if key.startswith("99") else 10)
        print(
            "PASS",
            key,
            n,
            "cuts",
            n - 1,
            "conflicts",
            1,
            "consumer",
            n,
            "pumps",
            2 * n,
            "negative controls",
            flush=True,
        )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("run without -O")
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--dir", required=True, type=Path)
    parser.add_argument("--check", action="store_true", required=True)
    args = parser.parse_args()
    main(args.dir)
