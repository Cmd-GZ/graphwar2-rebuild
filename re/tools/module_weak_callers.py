#!/usr/bin/env python3
"""Exercise direct Linux CALLs to independent get_module_wk entries with a missing module.

A CALL-site slice, not a real game state. Targets checked against RIP-relative
slots and FDE instruction boundaries. Register-based and inlined calls are not counted.
"""

from collections import Counter
import re
import struct

from capstone.x86_const import X86_OP_IMM
from linux_oracle import REF_DIR, LinuxOracle, _require as check
from module_container_oracle import targets
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_R15 as R15
from v2_task_d12_calls import LinuxElf


class Halt(Exception):
    pass


def sites(elf, wk):
    section = elf.secs[".text"]
    start = section["addr"]
    buf = elf.rd(start, section["size"])
    decoded = {}
    positive = []
    results = []
    for op in (b"\xe8", b"\xe9", b"\xff\x15", b"\xff\x25"):
        for match in re.finditer(op, buf):
            k = match.end()
            if k + 4 > len(buf):
                continue
            dest = start + k + 4 + struct.unpack_from("<i", buf, k)[0]
            indirect = len(op) == 2
            target = elf.rel.get(dest) if indirect else dest
            if target not in wk and not (indirect and dest == 0x9BAC98):
                continue
            site = start + match.start()
            owner = elf.fde_of(site)[0]
            if owner not in decoded:
                decoded[owner] = {i.address: i for i in elf.disasm_fde(owner)}
            i = decoded[owner][site]
            check(i.mnemonic in ("call", "jmp"), ("boundary", hex(site)))
            actual = (
                i.operands[0].imm
                if i.operands[0].type == X86_OP_IMM
                else elf.rel.get(elf.rip_target(i))
            )
            check(actual == target, hex(site))
            if indirect and dest == 0x9BAC98:
                positive.append((site, target))
            else:
                check(op == b"\xe8", ("unexpected branch class", hex(site), op))
                results.append((owner, site, target))
    check(positive == [(0x3C30C1, 0x3C2530), (0x3E2D35, 0x3C2530)], positive)
    check(len(results) == 194 and {r[2] for r in results} == set(wk), len(results))
    return results


def run():
    if not __debug__:
        raise RuntimeError("run without -O")
    elf = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    wk = {w: n for n, _, _, _, w in targets("x86") if w}
    calls = sites(elf, wk)
    e = LinuxOracle()
    check(e.rq(0x9BA870) == 0x925410, "panic trap")
    ptr = e.alloc(8)
    c = e.module_container()
    e.wq(c + 8, 2)
    dead = e.alloc(72)
    e.wr(dead, struct.pack("<QQ", 0, 1) + bytes(56))
    initial = e.rd(c, 72)
    caught = []

    def on_panic(u, pc, *_):
        loc = u.reg_read(DI)
        value = elf.location_at(loc)
        check(value is not None and value[0].startswith("src/"), hex(loc))
        caught.append(value)
        raise Halt()

    e.uc.hook_add(UC_HOOK_CODE, on_panic, begin=0x925410, end=0x925410)
    result = []
    for owner, site, pc in calls:
        rows = []
        for handle in (c, dead, 2**64 - 1):
            e.uc.reg_write(R15, 0)
            if site == 0x466E20:
                # This branch passes a loop-invariant Location in R15 via
                # 0x4672c8. Execute its real LEA, also reloaded at 0x466e09.
                for lea in (0x466D74, 0x466E09):
                    e.uc.emu_start(lea, lea + 7, count=1)
                    check(e.uc.reg_read(R15) == 0x958000, hex(lea))
            e.wq(ptr, handle)
            caught.clear()
            try:
                e.invoke(site, ptr, max_steps=120)
            except Halt:
                rows.append(caught[0])
            else:
                raise AssertionError(("no unwrap", hex(site)))
            check(
                initial == e.rd(c, 72) and not e.rq(dead) and e.rq(dead + 8) == 1,
                "unreleased guard or Rc",
            )
        check(len(set(rows)) == 1, (site, rows))
        print(hex(owner), hex(site), "->", hex(pc), wk[pc], "%s:%d:%d" % rows[0])
        result.append(rows[0])
    check(
        len(result) == 194 and len(set(result)) == 193, "unexpected number of locations"
    )
    print(
        "PASS",
        len(result),
        "CALL sites x 3 inputs",
        len(set(result)),
        "distinct locations",
        Counter(v[0] for v in result),
    )


if __name__ == "__main__":
    run()
