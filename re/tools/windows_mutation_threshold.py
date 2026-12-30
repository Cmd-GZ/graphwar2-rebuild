#!/usr/bin/env python3
"""Run a single synthetic u64 draw through Windows mutation code under Unicorn.

No Windows runtime runs here. A UCRT exp thunk requires explicit host substitution
or a complete 42-row table of external measurements. Local exp always runs in PE.
--replay-local projects original TSV returns onto local exp call sites in a
separate run. It does not measure the player DLL or the full game natively.
"""

import argparse
from contextlib import redirect_stdout
import io
import gc
from hashlib import sha256
import json
import math
import re
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, x86_const as x

import function_mutation as fm
from windows_machine import WindowsMachine
from windows_mutation_exp import CWS, DRAWS as EXP_INPUTS, TRIALS, measurements
from windows_pe_check import DEFAULT_DLL, load_dll

# Zero-based mutation index -> cumulative u32s at exp entry and input bits.
CALLS = {row: (word, src) for row, word, src in EXP_INPUTS}
ORIGINAL = TRIALS[0][0]
DRAWS = {None: TRIALS[0][1], **dict(TRIALS[1:])}


def sites(vm, exp):
    """Find the call, comparison register and both branch destinations, including split StandardNormal."""
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    matches = []
    for pc, names in vm.text.items():
        if not any(
            "rand_distr" in n and "Normal" in n and "6sample" in n for n in names
        ):
            continue
        ins = list(decoder.disasm_lite(vm.rd(pc, 0x800), pc))
        for k, (ip, size, op, arg) in enumerate(ins):
            if op == "ret":
                break
            if op == "call" and arg == hex(exp):
                j = k + 1
                if ins[j][2] == "subsd":
                    assert [q[2] for q in ins[j : j + 3]] == ["subsd", "mulsd", "addsd"]
                    j += 3
                cmp, _, op, arg = ins[j]
                jump, n, branch, dest = ins[j + 1]
                assert op == "ucomisd" and (arg, branch) in (
                    ("xmm0, xmm7", "jbe"),
                    ("xmm0, xmm8", "jbe"),
                    ("xmm0, xmm11", "jbe"),
                    ("xmm0, xmm13", "ja"),
                )
                accept, reject = (
                    (jump + n, int(dest, 16))
                    if branch == "jbe"
                    else (int(dest, 16), jump + n)
                )
                matches.append(
                    (pc, ip + size, cmp, int(arg.split("xmm")[-1]), accept, reject)
                )
    [result] = matches
    return result


class Specimen(WindowsMachine):
    def __init__(self, path):
        self.path = path
        super().__init__()

    def specimen(self):
        return load_dll(self.path, expect_sha=self.path == DEFAULT_DLL)


def mutation_entry(text, original):
    """Reject a renamed original even when the PE header changed."""
    method = "18FunctionRandomizer15mutate_function"
    crate = "12graphwarrust" if original else "11gw2_rebuild"
    owner = crate + "13math_function"
    [(pc, name)] = [
        (pc, name) for pc, names in text.items() for name in names if method in name
    ]
    legacy = rf"_ZN{owner}{method}17h[0-9a-f]{{16}}E"
    v0 = rf"_RNvMs[a-zA-Z0-9]*_NtCs[a-zA-Z0-9]*_{owner}NtB[a-zA-Z0-9]*_{method}"
    expected = legacy if original else f"{legacy}|{v0}"
    if not re.fullmatch(expected, name):
        raise ValueError(f"unexpected mutation owner: {name}")
    return pc


def register_code(pe, seen):
    """Do not count a header or debug-only change as another compiled specimen."""
    [section] = [s for s in pe.sections if s["name"] == ".text"]
    code = pe.read(section["vaddr"], min(section["rawsize"], section["vsize"]))
    if not code:
        raise ValueError("empty .text")
    digest = sha256(code).digest()
    if digest in seen:
        raise ValueError(f"duplicate DLL code: {pe.path}")
    seen.add(digest)


def run(path, truth, table, host, replay=False, *, resolve=sites, seen=None):
    vm = Specimen(path)
    base, uc = vm.pe.image_base, vm.uc
    mutate = mutation_entry(vm.text, path == DEFAULT_DLL)
    if seen is not None:
        register_code(vm.pe, seen)
    [thread] = [
        pc
        for pc, names in vm.text.items()
        if any("4rand4rngs6thread10thread_rng" in n for n in names)
    ]
    [exp] = [pc for pc, names in vm.text.items() if "exp" in names]
    sample, ret, cmp, reg, accept, reject = resolve(vm, exp)
    if path == DEFAULT_DLL:
        assert [p - base for p in (mutate, thread, sample, exp, ret, cmp)] == [
            0x2F820,
            0x4AFC20,
            0x49BA0,
            0x1375480,
            0x49D84,
            0x49D93,
        ]
    heap = vm.memory_imports()
    rng, core = fm.attach(vm, thread, False, fm.SEEDS[0])
    seed = vm.rd(rng, 0x168)
    where = rng + 0x10 + 4 * (1359 % 64)
    print(
        "DLL",
        path,
        vm.pe.sha256,
        f"XMM{reg} mutate/sample/exp/cmp/accept/reject RVAs",
        *(hex(q - base) for q in (mutate, sample, exp, cmp, accept, reject)),
        flush=True,
    )

    def xmm(n):
        return uc.reg_read(x.UC_X86_REG_XMM0 + n) & ((1 << 64) - 1)

    def read(uc, access, address, size, *_):
        if address == where and i == 108 and (vm.rq(core + 32) - 4) * 16 == 1344:
            assert size == 8 and vm.rq(where) == ORIGINAL and vm.rq(rng + 0x110) == 17
            assert not loads
            loads.append(uc.reg_read(x.UC_X86_REG_RIP) - base)
            if draw is not None:
                vm.wq(where, draw)

    def entered(uc, *_):
        assert vm.rq(uc.reg_read(x.UC_X86_REG_RSP)) == ret
        assert vm.rq(rng) == 3 and uc.reg_read(x.UC_X86_REG_FPCW) == cw
        word = (vm.rq(core + 32) - 4) * 16 + vm.rq(rng + 0x110)
        assert (word, xmm(0)) == CALLS[i], (i, word, hex(xmm(0)))
        entered_at.append(i)

    def replace(*_):
        if table is not None:
            value = table["ucrtbase" if imported else "original", cw, i]
        else:
            (a,) = struct.unpack("<d", struct.pack("<Q", xmm(0)))
            (value,) = struct.unpack("<Q", struct.pack("<d", math.exp(a)))
        assert i == entered_at[-1]
        substitutes.append(i)
        uc.reg_write(x.UC_X86_REG_XMM0, value)

    def compare(uc, *_):
        assert i == entered_at[-1] and i not in outputs and len(outputs) == len(edges)
        outputs[i] = xmm(0)
        if i == 108:
            assert len(loads) == 1 and xmm(reg) == threshold, (
                "wrong sample threshold",
                loads,
                hex(xmm(reg)),
                hex(threshold),
            )

    def edge(uc, pc, *_):
        if len(outputs) != len(edges):
            assert i in outputs and i not in edges
            edges[i] = pc == accept

    imported = vm.rd(exp, 2) == b"\xff\x25"
    if imported:
        assert not replay
        slot = exp + 6 + struct.unpack("<i", vm.rd(exp + 2, 4))[0]
        assert ("api-ms-win-crt-math-l1-1-0.dll", "exp", slot - base) in vm.pe.imports()
        assert table is not None or host, (
            "UCRT thunk requires --iat-tsv FILE or --host-exp"
        )
        stub = vm.alloc(16)
        vm.wq(slot, stub)
        vm.hook(stub, replace)
        print(
            "  UCRT IAT",
            hex(slot - base),
            "substitute",
            "ucrtbase TSV" if table else "Python math.exp",
        )
    elif replay:
        print("  projection only: replacing local exp returns with original TSV")
        uc.hook_add(UC_HOOK_CODE, replace, begin=ret, end=ret)
    else:
        print("  exp executed in PE")
    uc.hook_add(UC_HOOK_MEM_READ, read, begin=where, end=where)
    for pc, hook in ((exp, entered), (cmp, compare), (accept, edge), (reject, edge)):
        uc.hook_add(UC_HOOK_CODE, hook, begin=pc, end=pc)

    results = {}
    for cw in CWS:
        for draw, threshold in DRAWS.items():
            loads, entered_at, substitutes, outputs, edges = [], [], [], {}, {}
            vm.wr(rng, seed)
            uc.reg_write(x.UC_X86_REG_FPCW, cw)
            uc.reg_write(x.UC_X86_REG_FPTAG, 0xFFFF)
            uc.reg_write(x.UC_X86_REG_FPSW, 0)
            uc.reg_write(x.UC_X86_REG_MXCSR, 0x1F80)
            stream = fm.exercise(vm, mutate, rng, core, heap)
            for i in range(len(truth)):
                row = next(stream)
                assert (
                    uc.reg_read(x.UC_X86_REG_FPCW) == cw
                    and uc.reg_read(x.UC_X86_REG_FPTAG) == 0xFFFF
                )
                if i == 108:
                    assert edges[i] == (outputs[i] > threshold), "wrong sample branch"
                    assert row["words"] == (1376 if edges[i] else 1384)
                    results[cw, draw] = row, outputs[i]
                    print(
                        f"  {cw:04x} {draw or ORIGINAL:016x} load={loads[0]:#x} exp={outputs[i]:016x} "
                        f"threshold={threshold:016x} accept={int(edges[i])} words={row['words']}",
                        "tokens",
                        row["tokens"],
                    )
                    if draw is not None:
                        break
                assert row == {k: truth[i][k] for k in row}, (i, row)
            assert i == (127 if draw is None else 108)
            assert (
                entered_at
                == list(outputs)
                == list(edges)
                == [k for k in CALLS if k <= i]
            )
            assert substitutes == (entered_at if imported or replay else [])
            if draw is None:
                baseline = outputs
                print(
                    "  unmodified 128/128, 1565 u32, exp",
                    *(f"{v:016x}" for v in outputs.values()),
                )
                if table and path == DEFAULT_DLL and not replay:
                    print(
                        "  original TSV differing rows",
                        [
                            k
                            for k, v in outputs.items()
                            if table["original", cw, k] != v
                        ],
                    )
            else:
                assert all(v == baseline[k] for k, v in outputs.items())
            if table and (imported or replay):
                provider = "ucrtbase" if imported else "original"
                assert all(v == table[provider, cw, k] for k, v in outputs.items())
    return imported, results


def negative(path, truth, table, host):
    # Deliberately observe a different operand or invert the two destinations.
    # Only a failure at the affected observation counts as a rejection.
    for fault in ("threshold", "branch"):

        def misread(vm, exp):
            sample, ret, cmp, reg, accept, reject = sites(vm, exp)
            if fault == "threshold":
                reg = 11 if reg == 13 else 13
            else:
                accept, reject = reject, accept
            return sample, ret, cmp, reg, accept, reject

        try:
            with redirect_stdout(io.StringIO()):
                run(path, truth, table, host, resolve=misread)
        except AssertionError as exc:
            reason = exc.args[0]
            if isinstance(reason, tuple):
                reason = reason[0]
            if reason != "wrong sample " + fault:
                raise
            print("rejected", fault, path.name)
        else:
            raise AssertionError(("accepted incorrect observation", fault, path))
        gc.collect()


def main():
    if not __debug__:
        raise SystemExit("Use Python without -O")
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument(
        "--negative",
        action="store_true",
        help="reject a swapped register and reversed branch in each DLL",
    )
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--iat-tsv", type=Path)
    mode.add_argument("--host-exp", action="store_true")
    ap.add_argument(
        "--iat-sha256",
        help="match the SHA-256 recorded by windows_mutation_exp.py at capture time",
    )
    ap.add_argument(
        "--replay-local",
        action="store_true",
        help="also project original TSV returns onto local exp",
    )
    ap.add_argument("--player", type=Path, nargs="+", default=[])
    args = ap.parse_args()
    if args.replay_local and not args.iat_tsv:
        ap.error("--replay-local requires --iat-tsv")
    if args.iat_sha256 is not None and not args.iat_tsv:
        ap.error("--iat-sha256 requires --iat-tsv")
    table = measurements(args.iat_tsv, args.iat_sha256) if args.iat_tsv else None
    truth = [json.loads(line) for line in fm.OUT.read_text().splitlines()]
    assert (
        len(truth) == 128
        and truth[-1]["words"] == 1565
        and fm.SEEDS[0] == bytes(range(32))
    )

    def differences(results, reference):
        return [
            (f"{cw:04x}", f"{DRAWS[d]:016x}")
            for (cw, d), (row, _) in results.items()
            if row != reference[cw, d][0]
        ]

    seen = set()
    for path in [DEFAULT_DLL, *args.player]:
        imported, results = run(path, truth, table, args.host_exp, seen=seen)
        if path == DEFAULT_DLL:
            assert not imported
            reference = results
            variants = {r["words"]: r for r, _ in results.values()}
            assert variants[1376]["tokens"] != variants[1384]["tokens"]
            assert [reference[cw, None][1] for cw in CWS] == [
                0x3FE4A0DC877742B2,
                0x3FE4A0DC877742B1,
            ]
        for row, _ in results.values():
            assert row == variants[row["words"]]
        if not imported:
            assert results == reference
        print(
            "  differing mutation (cw,threshold) vs emulated original",
            differences(results, reference),
            flush=True,
        )
        gc.collect()
        if args.negative:
            negative(path, truth, table, args.host_exp)
        if args.replay_local:
            if not imported:
                _, results = run(path, truth, table, False, replay=True)
                for row, _ in results.values():
                    assert row == variants[row["words"]]
                gc.collect()
            if path == DEFAULT_DLL:
                projected = results
                print(
                    "  original TSV vs emulated original",
                    differences(projected, reference),
                )
            print(
                "  differing mutation (cw,threshold) vs original TSV projection",
                differences(results, projected),
                flush=True,
            )


if __name__ == "__main__":
    main()
