"""Check one original x64 Normal call, without Wine, host calls or an exp shim."""

import argparse
import json
from pathlib import Path
from struct import pack, unpack

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
import unicorn
from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_MEM_READ,
    UC_MEM_WRITE,
)
from unicorn import x86_const as x

from windows_machine import WindowsMachine
from windows_math_probe import ORIGINAL_SHA256
from windows_mutation_exp import CWS, TRIALS, measurements
import function_mutation as fm

SAMPLE = 0x49BA0
END = 0x3064C
EXP = 0x1375480
PAIR = pack("<dd", 0.0, 10.2)
HEAD, TAIL = 0x01144C50AEF9CBD3, 0xCBE83B7409762C78
BASELINE = TRIALS[0][0]
EXP_ARG = 0xBFDC19B4288433FA
EXP_RESULT = {0x027F: 0x3FE4A0DC877742B2, 0x037F: 0x3FE4A0DC877742B1}
# Retry in this example takes one additional fast path without a second exp.
RESULT = {
    True: (4, 0xBFEDFCA429BE1D90, 0xC0231DDBDA9C660B),
    False: (6, 0x3FEE2C36EAF2D8F9, 0x40233C2FCF61371E),
}


def xmm(u, n):
    return u.reg_read(x.UC_X86_REG_XMM0 + n) & ((1 << 64) - 1)


def control(u, cw):
    u.reg_write(x.UC_X86_REG_FPCW, cw)
    u.reg_write(x.UC_X86_REG_FPTAG, 0xFFFF)
    u.reg_write(x.UC_X86_REG_FPSW, 0)
    u.reg_write(x.UC_X86_REG_MXCSR, 0x1F80)


def capture():
    """Read the original call inputs from the uninterrupted seed stream."""
    vm = WindowsMachine()
    print("Windows x64 DLL", vm.pe.sha256, "Unicorn", unicorn.__version__)
    assert vm.pe.sha256 == ORIGINAL_SHA256
    b = vm.pe.image_base
    assert any(
        "rand_distr..normal..Normal" in s and "6sample" in s
        for s in vm.text[b + SAMPLE]
    )
    assert vm.rd(b + END - 5, 5) == b"\xe8" + pack("<i", SAMPLE - END)
    control(vm.uc, CWS[0])
    heap = vm.memory_imports()
    r, c = fm.attach(vm, b + 0x4AFC20, False, bytes(range(32)))
    stream = fm.exercise(vm, b + 0x2F820, r, c, heap)
    truth = [json.loads(s) for s in fm.OUT.read_text().splitlines()]
    assert len(truth) == 128

    def check(i):
        actual = next(stream)
        assert actual == {k: truth[i][k] for k in actual}

    for i in range(108):
        check(i)
    entry, returned = [], []

    def log(u, pc, size, _):
        if pc == b + SAMPLE:
            p, h = [u.reg_read(k) for k in vm.ARGS[:2]]
            assert vm.rq(h) == r
            entry.append(
                (vm.rq(u.reg_read(x.UC_X86_REG_RSP)) - b, vm.rd(p, 16), vm.rd(r, 0x168))
            )
        else:
            returned.append((len(entry), vm.rq(r + 0x110), xmm(u, 0), vm.rq(r)))

    for site in (b + SAMPLE, b + END):
        vm.uc.hook_add(UC_HOOK_CODE, log, begin=site, end=site)
    check(108)
    assert [e[0] for e in entry] == [0x304F5, END, 0x2F70F, 0x2F70F, 0x2F70F]
    assert returned == [(2, 17, RESULT[True][2], 3)]
    _, params, snapshot = entry[1]
    assert params == PAIR and snapshot[:16] == pack("<2Q", 3, 1)
    assert snapshot[0x44:0x5C] == pack("<3Q", HEAD, BASELINE, TAIL)
    assert snapshot[0x110:0x118] == pack("<Q", 13)
    assert snapshot[0x120:0x160] == bytes(range(32)) + pack(
        "<4Q", 88, 0, 65536, 65536 - 88 * 64
    )
    assert truth[108]["tokens"].split()[16] == f"17:{returned[0][2]:016x}"
    print(
        "row 108 call #2 caller 0x30647 rcx",
        unpack("<dd", params),
        "entry word",
        (88 - 4) * 16 + 13,
        "exit 1361; full mutation",
        truth[108]["words"],
    )
    return snapshot


def direct(snapshot):
    # New VM, no game/script/RNG/allocator/CRT substitutions. Observe original instructions only.
    vm = WindowsMachine()
    b = vm.pe.image_base
    r = vm.alloc(0x168)
    h, p = vm.alloc(8), vm.alloc(16)
    vm.wq(h, r)
    vm.wr(p, PAIR)
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    steps, traffic = [], []

    def code(u, pc, size, _):
        rva = pc - b
        assert (
            SAMPLE <= rva <= 0x49E89
            or 0x67810 <= rva <= 0x67906
            or EXP <= rva <= 0x1375660
        )
        _, _, op, args = next(decoder.disasm_lite(vm.rd(pc, size), pc))
        assert (
            op not in ("int", "syscall", "sysenter")
            and "gs:" not in args
            and "fs:" not in args
        )
        steps.append((rva, op, args, xmm(u, 0), xmm(u, 6), xmm(u, 11)))

    def mem(u, kind, addr, size, value, _):
        if vm.SP - 0x1000 <= addr and addr + size <= vm.SP + 40:
            return
        if b <= addr < b + vm.pe.size_of_image:
            assert (
                b + 0x14B7000 <= addr
                and addr + size <= b + 0x174F3F8
                and kind == UC_MEM_READ
            )
            return
        if addr == h or addr in (p, p + 8):
            assert kind == UC_MEM_READ and size == 8
            return
        assert r <= addr <= r + 0x168 - size and size == 8
        traffic.append((kind, addr - r, value if kind == UC_MEM_WRITE else vm.rq(addr)))

    vm.uc.hook_add(UC_HOOK_CODE, code)
    vm.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, mem)
    outputs = {}
    for cw in CWS:
        for draw, target in TRIALS:
            accept = EXP_RESULT[cw] > target
            n, z, result = RESULT[accept]
            for i, filled in ((13, True), (13, False), (0, False), (58, False)):
                block = bytearray(snapshot if filled else bytes(len(snapshot)))
                block[:16] = pack("<2Q", 3, 1)
                block[0x110:0x118] = pack("<Q", i)
                off = 0x10 + 4 * i
                block[off : off + 24] = pack("<3Q", HEAD, draw, TAIL)
                vm.wr(r, bytes(block))
                control(vm.uc, cw)
                steps.clear()
                traffic.clear()
                vm.invoke(b + SAMPLE, p, h)
                reads = [(UC_MEM_READ, 0x110, i + j) for j in range(0, n, 2)]
                expected = []
                for j in range(n // 2):
                    expected.extend(
                        [
                            reads[j],
                            (UC_MEM_WRITE, 0x110, i + 2 * j + 2),
                            (UC_MEM_READ, off + 8 * j, (HEAD, draw, TAIL)[j]),
                        ]
                    )
                assert traffic == expected, traffic
                assert [a for a, op, *_ in steps if op == "call"] == [0x49D69, 0x49D7F]
                assert [(a, x0) for a, _, _, x0, *_ in steps if a == EXP] == [
                    (EXP, EXP_ARG)
                ]
                assert [(x0, x11) for a, _, _, x0, _, x11 in steps if a == 0x49D93] == [
                    (EXP_RESULT[cw], target)
                ]
                assert [
                    steps[j + 1][0] for j, s in enumerate(steps) if s[0] == 0x49D98
                ] == [0x49D9E if accept else 0x49C30]
                assert [s[4] for s in steps if s[0] == 0x49E3B] == [z]
                assert steps[-1][0] == 0x49E89 and xmm(vm.uc, 0) == result
                assert (
                    vm.uc.reg_read(x.UC_X86_REG_FPCW) == cw
                    and vm.uc.reg_read(x.UC_X86_REG_FPTAG) == 0xFFFF
                )
                block[0x110:0x118] = pack("<Q", i + n)
                assert vm.rd(r, len(block)) == block
            outputs[cw, draw] = result
            print(
                f"{cw:04x} draw={draw:016x} threshold={target:016x} exp={EXP_RESULT[cw]:016x}"
                f" accept={int(accept)} z={z:016x} xmm0={result:016x} cursor=13->{13 + n} words={n}"
            )
    print("PASS 32 direct calls (8 cases x 4 layouts), no import or TLS observed")
    return outputs


def project(table, observed):
    for cw in CWS:
        y = table["original", cw, 108]
        print(f"TSV projection only {cw:04x} exp={y:016x}")
        for draw, t in TRIALS:
            n, _, result = RESULT[y > t]
            print(
                f"  {draw:016x} -> {result:016x} cursor={13 + n} differs_from_emulator={int(result != observed[cw, draw])}"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--iat-tsv", type=Path)
    parser.add_argument("--iat-sha256")
    args = parser.parse_args()
    if args.iat_sha256 is not None and not args.iat_tsv:
        parser.error("--iat-sha256 requires --iat-tsv")
    if not __debug__:
        parser.error("assertions required")
    table = measurements(args.iat_tsv, args.iat_sha256) if args.iat_tsv else None
    direct_output = direct(capture())
    if table:
        project(table, direct_output)
