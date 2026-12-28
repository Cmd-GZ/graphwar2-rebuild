#!/usr/bin/env python3
"""Run Windows x64 effect creation and insertion in the supplied DLLs.

--player uses indirect positions at both entries. --previous tests the old
tuple at both. For builds with no separate creation symbol, use --split-only
(XMM2/3) or --indirect-only (R8) to test just the insertion entry.
All tests use an empty preallocated map and queue. No networking or Godot.
"""

import argparse
from pathlib import Path
from struct import pack, unpack
from subprocess import check_output

from unicorn import UC_HOOK_CODE, x86_const as x86
from linux_oracle import LinuxOracle, _require as check
from manager_callbacks import seed_map
from manager_identity import HIGH, MAX, METHODS, current_id, u32
from windows_machine import WindowsMachine
from windows_pe_check import ORIGINAL_SHA256, load_dll

MASK = (1 << 64) - 1
ROLES = ("player", "previous", "split-only", "indirect-only")


class Player(WindowsMachine):
    def __init__(self, path):
        self.path = path
        super().__init__()

    def specimen(self):
        return load_dll(self.path, expect_sha=False)


def entries(m, only):
    original = m.pe.sha256 == ORIGINAL_SHA256
    crate = "graphwarrust" if original else "gw2_rebuild"
    owner = "graphwar_effect_manager", "GraphwarEffectManager"
    table = check_output(["nm", "-C", "--defined-only", m.pe.path], text=True)
    check(m.pe.data == m.pe.path.read_bytes(), "DLL changed during inspection")

    def symbol(kind, cls, method, missing=False):
        path = "::".join((crate, *cls))
        names = (f"{path}::{method}", f"<{path}>::{method}")
        rows = [f for row in table.splitlines() if len(f := row.split(None, 2)) == 3
                and f[1].lower() == kind and f[2] in names]
        check(len(rows) == (0 if missing else 1), ("symbol", path, method, rows))
        return None if missing else int(rows[0][0], 16)

    create = symbol("t", owner, "add_new_effect", missing=only)
    insert = symbol("t", owner, "add_effect")
    counter = symbol("d", ("graphwar_id_maker", "GraphwarIdMaker"), "get_unique_id::CURRENT_ID")
    if original:
        check(counter == current_id(), "original ID source")
        for name, pc in (("add_new_effect", create), ("add_effect", insert)):
            check(pc == m.method(owner, name, METHODS["effect"][name]), name)
    check(u32(m, counter) == 1, "initial counter")
    return create, insert, counter


def exercise(m, role):
    create, insert, counter = entries(m, role.endswith("-only"))
    end = min((p for p in m.text if p > create), default=0) if create else 0
    m.memory_imports()
    q, buf, rc, pos, other = (m.alloc(n) for n in (88, 16 * 72, 96, 16, 16))
    m.wr(q, pack("<11Q", 5, 1, 0, 16, buf, 14, 0, 0, 8, 0, 0))
    m.wr(rc, pack("<6Q", 1, 5, 0, rc, q, 0))
    obj, table = rc + 24, rc + 48
    seed_map(m, m, table, 32, {})
    m.wr(other, pack("<dd", 10, 11))
    expected, pending, calls = {}, [], []
    seed = MAX - 1
    m.wr(counter, pack("<I", seed))
    split = role in ("original", "previous", "split-only")

    def observe(uc, _pc, _size, _):
        sp = uc.reg_read(x86.UC_X86_REG_RSP)
        ret = m.rq(sp)
        if ret == m.END:
            return
        receiver, key, pointer, fourth = (uc.reg_read(r) for r in m.ARGS)
        check(create and create < ret < end, "unexpected insertion caller")
        check(receiver == obj and key & MAX == seed, "creation receiver or ID")
        if split:
            pair = pack("<QQ", *(uc.reg_read(x86.UC_X86_REG_XMM2 + i) & MASK for i in range(2)))
            kind, tick = m.rd(sp + 40, 1)[0], u32(m, sp + 48)
        else:
            pair, kind, tick = m.rd(pointer, 16), fourth & 255, u32(m, sp + 40)
        check((pair, kind, tick) == (coords, effect, start), "creation forwarded fields")
        check(u32(m, counter) == (seed + 1) & MAX, "ID allocated before insertion")
        check(m.rq(q + 48) == len(pending), "publication before insertion")
        opcode, disp = unpack("<Bi", m.rd(ret - 5, 5))
        check(opcode == 0xE8 and ret + disp == insert, "direct call")
        calls.append(ret)

    m.uc.hook_add(UC_HOOK_CODE, observe, begin=insert, end=insert)

    def validate():
        actual = {u32(m, b): m.rd(b + 8, 21) for b in LinuxOracle.buckets(m, table, 32)}
        check(actual == expected and m.rq(table + 24) == len(expected), "effect map")
        check(m.rq(q + 16) == 0 and m.rq(q + 48) == len(pending), "queue borrow or length")
        check([m.rd(buf + 72 * ((14 + j) % 16), 33) for j in range(len(pending))] == pending,
              "published effect fields")
        check(u32(m, counter) == seed, "ID counter")

    validate()
    for effect, (x, y, start) in enumerate((
        (-0.0, 0.0, 0), (1.375, -99.5, MAX), (1.0000000000000002, -0.125, 73), (5.25, -6.75, 340),
    )):
        for generated in ([True, False] if create else [False]):
            key = seed if generated else 63
            coords = pack("<dd", x, y)
            m.wr(pos, coords)
            # Leave distinct decoys in the alternative argument locations.
            for reg in (x86.UC_X86_REG_XMM1, x86.UC_X86_REG_XMM2, x86.UC_X86_REG_XMM3):
                m.uc.reg_write(reg, 0x4040000000000000)
            m.wq(m.SP + 40, MAX - 1)
            m.wq(m.SP + 48, MAX - 2)
            n = len(calls)
            if generated:
                if role == "previous":
                    for i, bits in enumerate(unpack("<QQ", coords)):
                        m.uc.reg_write(x86.UC_X86_REG_XMM1 + i, bits)
                    m.wq(m.SP + 40, start)
                    value, _ = m.invoke(create, obj, other, other, effect)
                else:
                    value, _ = m.invoke(create, obj, pos, effect, start)
                check(value & MAX == seed, "allocated ID")
                seed = (seed + 1) & MAX
                check(len(calls) - n in (0, 1), "multiple insertions")
            elif split:
                for i, bits in enumerate(unpack("<QQ", coords)):
                    m.uc.reg_write(x86.UC_X86_REG_XMM2 + i, bits)
                m.wq(m.SP + 40, effect)
                m.wq(m.SP + 48, start)
                m.invoke(insert, obj, key, other, 3 - effect)
            else:
                m.wq(m.SP + 40, start)
                m.invoke(insert, obj, key, pos, effect)
            expected[key] = coords + pack("<IB", start, effect)
            pending.append(pack("<Q", HIGH + 44) + coords + pack("<IIB", key, start, effect))
            validate()
    check(not calls or len(calls) == 4 and len(set(calls)) == 1, "unstable transfer")
    if role == "original":
        check(calls == [0x18019054C] * 4, "original creation call")
    print(m.pe.sha256, role, hex(create) if create else "creation unmeasured", hex(insert),
          "insertion via creator", len(calls), "events", len(pending))
    return pending


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    for role in ROLES:
        p.add_argument("--" + role, action="append", type=Path, default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    ref = exercise(WindowsMachine(), "original")
    seen = {ORIGINAL_SHA256}
    for role in ROLES:
        for path in getattr(args, role.replace("-", "_")):
            m = Player(path)
            check(m.pe.sha256 not in seen, "duplicate or original DLL as player")
            seen.add(m.pe.sha256)
            result = exercise(m, role)
            check(result == (ref[1::2] if role.endswith("-only") else ref), "reference events")
    if len(seen) == 1:
        print("Reference only. No player comparison.")


if __name__ == "__main__":
    main()
