"""Revisit the sixteen propagated Android names using both 2.0.60 images."""

import argparse
import filecmp
import struct
from collections import Counter
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
from capstone.x86 import X86_OP_IMM
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_X1
from unicorn.x86_const import UC_X86_REG_RSI

import name_bridge as nb
from crossarch_emu import SO_ANDROID, SO_LINUX
from linux_oracle import LinuxOracle
from manager_callbacks import handler_inputs
from manager_constructor_oracle import ArmClient
from v2_task_d12_calls import LinuxElf


def check():
    assert filecmp.cmp(nb.DEFAULT_ARM64, SO_ANDROID, shallow=False)
    assert filecmp.cmp(nb.DEFAULT_X86, SO_LINUX, shallow=False)
    elf = LinuxElf(Path(nb.DEFAULT_X86))
    vm = ArmClient()
    st = nb.build(nb.DEFAULT_ARM64, nb.DEFAULT_X86, nb.resolve_funcstarts(None))
    rows = nb.rows_for_tsv(st)
    nb.validate_rows(rows, st["manual_fix_hits"])
    records = [r for r in rows if r["_a"] in st["propagated"]]
    assert Counter(r["join_kind"] for r in records) == {"消去法": 13, "内联": 1, "交叉裁决": 2}
    cs = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    xcalls = {}
    acalls = {}

    def x86(fn):
        for ins in elf.disasm_fde(fn):
            if ins.mnemonic == "call":
                op = ins.operands[0]
                xcalls[ins.address] = (
                    op.imm if op.type == X86_OP_IMM else elf.rel.get(elf.rip_target(ins))
                )

    # Keep the underlying Android symbol, the tentative match and the selected Linux FDE distinct.
    for r in records:
        fa = r["_a"]
        sym, size, _, _ = st["sym_info"][fa]
        assert nb.parse_name(sym)[:3] == (r["module"], r["type"], r["method"])
        candidate = st["propagated"][fa]
        if r["join_kind"] == "内联":
            assert (fa, fa + size, candidate) == (0x49CD74, 0x49CE1C, 0x3E2830)
            assert elf.fde_of(candidate) == (candidate, 0x3E5909)
            target = candidate
        else:
            target = int(r["x86_addr"], 16)
            if fa == 0x4475FC:
                assert (candidate, target) == (0x748000, 0x4EE3A0)
                old = elf.fn_locations(candidate)
                assert len([1 for f, _, _ in old if "miniz_oxide-0.7.4/src/inflate/core.rs" in f]) == 23
                common = set(old) & st["anch_a"][fa]
                assert [(Path(f).name, line, c) for f, line, c in common] == [("index.rs", 1031, 55)]
                assert elf.fde_of(target) == (target, 0x4EE712)
            elif fa == 0x3D8184:
                assert (candidate, target) == (0x508ABA, 0x3D5740)
            else:
                assert candidate == target
        assert elf.fde_of(target)[0] == target
        assert set(elf.fn_locations(target)) & st["anch_a"][fa]
        x86(target)
        for ins in cs.disasm(vm.rd(fa, size), fa):
            if ins.mnemonic == "bl":
                acalls[ins.address] = int(ins.op_str[1:], 16)
    for fn in [0x51B440, 0x51D080, 0x3AABDA, 0x518484, 0x4B2E10, 0x4B631A, 0x3B2F9C, 0x3A70A1, 0x3B3F96]:
        x86(fn)
    assert elf.fde_of(0x508ABA) == (0x508910, 0x508CD6)
    assert elf.rel.get(0x9BAC98) == 0x3C2530
    assert elf.rel.get(0x9BC288) == 0x4EE3A0
    for pc, dst in {
        0x51BE93: 0x4EE3A0,
        0x51E029: 0x4EE3A0,
        0x51E083: 0x4EE3A0,
        0x4EE5C9: 0x3BE7D0,
        0x3E3CB2: 0x3D3530,
        0x3E3CC9: 0x43E770,
        0x3AABDA: 0x3BD640,
        0x3BD66B: 0x437270,
        0x3BD6B4: 0x4377B0,
        0x3BD6FB: 0x4377B0,
        0x3BD746: 0x4377B0,
        0x3BD789: 0x437270,
        0x3A70A1: 0x3D5740,
        0x3B3F96: 0x3D5740,
        0x518297: 0x519840,
        0x5198AF: 0x3D3530,
        0x5198EB: 0x3D3530,
        0x518484: 0x519450,
        0x4B2E10: 0x519530,
        0x4B631A: 0x519530,
        0x472447: 0x3D3530,
        0x477FDF: 0x3D3530,
        0x478093: 0x3D3530,
        0x518569: 0x3D3530,
        0x473A9E: 0x3D3530,
        0x3B2F8B: 0x4C1AE0,
        0x4C1B65: 0x47EA80,
        0x4C1CB7: 0x47EA80,
    }.items():
        assert xcalls.get(pc) == dst, (hex(pc), xcalls.get(pc), hex(dst))
    for pc, dst in {
        0x447788: 0x3B3D04,
        0x49CDCC: 0x3D7A40,
        0x49CDE8: 0x4645C8,
        0x3B2290: 0x45B528,
        0x3B22C4: 0x45B8C4,
        0x3B2304: 0x45B8C4,
        0x3B2344: 0x45B8C4,
        0x3B237C: 0x45B528,
        0x40AA1C: 0x40B6E0,
        0x40B768: 0x3D7A40,
        0x40B7C4: 0x3D7A40,
        0x4A851C: 0x3D7A40,
        0x4AE298: 0x3D7A40,
        0x4AE35C: 0x3D7A40,
        0x4C68F0: 0x3EC6D4,
        0x4C6A1C: 0x3EC6D4,
    }.items():
        assert acalls.get(pc) == dst, (hex(pc), acalls.get(pc), hex(dst))
    color = {i.address: i for i in elf.disasm_fde(0x3E2830)}
    assert color[0x3E3C76].op_str == "0x3e4ba2"
    assert elf.location_at(elf.rip_target(color[0x3E4BA2])) == ("src/graphwar_color_manager.rs", 114, 26)
    # The other alias at the same outer entry has its own ARM symbol and source anchor.
    (fired,) = [r for r in rows if r["_a"] == 0x4AB5DC]
    assert (fired["method"], fired["join_kind"]) == ("report_fired_function", "内联")
    assert any(
        f.endswith("/graphwar_game_state_manager.rs") and line == 677 and pair == (0x4AB5DC, 0x3E2830)
        for (f, line, _), pair in st["unique"].items()
    )


def setters(arm):
    vm = ArmClient() if arm else LinuxOracle()
    h, q, c = handler_inputs(vm)
    p = vm.invoke((0x477BC0, 0x4ADE6C)[arm], h, q, c, 1) + 24
    assert vm.rq(q + 48) == 1 and vm.rq(p + 216) == q
    vm.wq(q + 48, 0)
    results = []

    def string(s):
        cap, data, n = struct.unpack("<QQQ", vm.rd(s, 24))
        assert n <= cap
        return bytes(vm.rd(data, n)) if n else b""

    def pub(uc, *args):
        event = uc.reg_read(UC_ARM64_REG_X1 if arm else UC_X86_REG_RSI)
        tag = vm.rq(event) - (1 << 63)
        assert vm.rq(q + 16) == (1 << 64) - 1
        if tag == 57:
            sel = struct.unpack("<II", vm.rd(event + 8, 8))
            assert vm.rd(p + 200, 8) == vm.rd(event + 8, 8)
        elif tag == 69:
            sel = vm.rd(event + 8, 1)[0]
            assert vm.rd(p + 286, 1)[0] == sel
        elif tag == 29:
            sel = string(event + 8)
            assert sel == string(p)
            if sel:
                assert vm.rq(event + 16) != vm.rq(p + 8)
        else:
            raise AssertionError((tag, hex(event)))
        results.append((tag, sel))

    call = (0x3D3530, 0x3D7A40)[arm]
    vm.uc.hook_add(UC_HOOK_CODE, pub, begin=call, end=call)
    vm.uc.ctl_flush_tb()

    def test(fn, tag, val, *args):
        n = len(results)
        vm.invoke(fn[arm], p, *args)
        assert len(results) == n + 1 and results[-1] == (tag, val)
        assert vm.rq(q + 48) == n + 1 and not vm.rq(q + 16)

    for v in [(1, 250), (1, 0), (1, 2**32 - 1)]:
        test((0x472400, 0x4A84DC), 57, v, *v)
    for v in (0, 1, 1, 0):
        test((0x477FA0, 0x4AE258), 69, v, v)
    for v in [b"", b"abc\x00test", "折线".encode(), b""]:
        data = vm.alloc(32)
        vm.wr(data, v + b"#" * (32 - len(v)))
        s = vm.alloc(24)
        vm.wr(s, struct.pack("<QQQ", 32, data, len(v)))
        test((0x478010, 0x4AE2D4), 29, v, s)
        assert vm.rq(p + 8) == data and vm.rq(p) == 32
    return results


def run_clock(arm):
    vm = ArmClient() if arm else LinuxOracle()
    h, q, c = handler_inputs(vm)
    p = vm.alloc(80)
    vm.wr(p, bytes(80))
    vm.wq(p + 56, q)
    values = []

    def observe(uc, *args):
        event = uc.reg_read(UC_ARM64_REG_X1 if arm else UC_X86_REG_RSI)
        tag = vm.rq(event) - (1 << 63)
        assert vm.rq(q + 16) == (1 << 64) - 1
        values.append((tag, vm.u32(event + 8) if not tag else None))

    call = (0x3D3530, 0x3D7A40)[arm]
    vm.uc.hook_add(UC_HOOK_CODE, observe, begin=call, end=call)
    vm.uc.ctl_flush_tb()
    for s, n, k in [(0, 0, 0), (4, 983333333, 2), (4, 983333334, 59), (4, 999999999, 0xFFFFFFFF)]:
        nprev = len(values)
        vm.wr(p + 16, struct.pack("<QI", s, n))
        vm.wr(p + 64, struct.pack("<I", k))
        vm.invoke((0x519840, 0x40B6E0)[arm], p)
        inc, ns = divmod(n + 16666666, 1000000000)
        tick = (k + 1) & 0xFFFFFFFF
        assert vm.rq(p + 16) == s + inc and vm.u32(p + 24) == ns and vm.u32(p + 64) == tick
        assert values[nprev:] == [(0, tick)] + ([(1, None)] if tick % 60 == 0 else []), values
        assert vm.rq(q + 48) == len(values) and vm.rq(q + 16) == 0
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O, the upstream oracles require assertions.")
    check()
    assert setters(False) == setters(True)
    assert run_clock(False) == run_clock(True)
    print("16 propagated symbols, two inline aliases, 11 setter inputs and four tick inputs matched")


if __name__ == "__main__":
    main()
