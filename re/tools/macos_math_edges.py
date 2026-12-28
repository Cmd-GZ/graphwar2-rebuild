"""Check both original Mac slices at the recursive and folding math call sites.

No Apple math library is run. Test doubles return distinct bit patterns at the
actual libSystem stubs. The checks cover names, arguments and propagation.
"""

import argparse
from collections import Counter
import re
import struct
import subprocess

import capstone as cs
from unicorn import UC_HOOK_CODE

from macos_machine import MachMachine, arm, x86, END, mac_imports
from macos_symbols import images
from macos_token_dispatch import IMPORTS, cases, check

PREFIX = "<graphwarrust::math_function::MathFunction>::"
MASK = (1 << 64) - 1
UNARY = set(IMPORTS.values()) - {"_pow"}
Q = struct.Struct("<Q")
F = struct.Struct("<d")


def as_double(bits):
    return F.unpack(Q.pack(bits))[0]


def objdump(image, option):
    return subprocess.check_output(
        ["llvm-objdump", "--macho", option, "-"], input=image.data
    ).decode()


def symbols(text, section):
    part = text.split(f"Indirect symbols for ({section})")[1].split("Indirect symbols")[
        0
    ]
    entries = [
        (sym, int(pc, 16), int(index))
        for pc, index, sym in re.findall(r"^(0x\w+)\s+(\d+)\s+(\S+)$", part, re.M)
        if sym in IMPORTS.values()
    ]
    check(len(entries) == len({s for s, _, _ in entries}) == 7, section)
    return {s: (pc, idx) for s, pc, idx in entries}


def stub_map(vm, decoder, swap=False):
    indirect = objdump(vm.image, "--indirect-symbols")
    stubs = symbols(indirect, "__TEXT,__stubs")
    pointers = symbols(indirect, "__DATA,__la_symbol_ptr")
    bound = objdump(vm.image, "--lazy-bind")
    bindings = [
        (sym, int(ptr, 16))
        for ptr, sym in re.findall(
            r"^__DATA\s+__la_symbol_ptr\s+(0x\w+)\s+libSystem\s+(\S+)$", bound, re.M
        )
        if sym in IMPORTS.values()
    ]
    check(len(bindings) == 7, "libSystem bindings")
    bound_names = dict(bindings)
    if swap:
        bound_names["_log"], bound_names["_log10"] = (
            bound_names["_log10"],
            bound_names["_log"],
        )
    for name, (pc, index) in stubs.items():
        code = list(decoder.disasm(vm.rd(pc, 12 if vm.arm else 6), pc))
        if vm.arm:
            check(
                [i.mnemonic for i in code] == ["adrp", "ldr", "br"], (name, "arm stub")
            )
            a, b, c = [ins.operands for ins in code]
            check(
                a[0].reg
                == b[0].reg
                == b[1].mem.base
                == c[0].reg
                == cs.arm64.ARM64_REG_X16,
                name,
            )
            ptr = a[1].imm + b[1].mem.disp
        else:
            (inst,) = code
            mem = inst.operands[0].mem
            check(
                inst.mnemonic == "jmp" and mem.base == cs.x86.X86_REG_RIP,
                (name, "x86 stub"),
            )
            ptr = pc + inst.size + mem.disp
        check(
            pointers[name] == (ptr, index) and bound_names[name] == ptr,
            f"stub pointer {name}",
        )
    return {pc: name for name, (pc, _) in stubs.items()}


def static_sites(vm, decoder, stubs, methods):
    sites = {}
    for kind, start in methods.items():
        found = set()
        for ins in decoder.disasm(vm.image.span(start), start):
            if (
                ins.mnemonic not in ("b", "bl", "call", "jmp")
                or ins.operands[0].type != cs.CS_OP_IMM
            ):
                continue
            target = ins.operands[0].imm
            if target in stubs:
                name = stubs[target]
            elif target == methods["token"]:
                name = "token"
            else:
                continue
            check(
                (ins.mnemonic in ("call", "bl")) == (kind == "fold"),
                f"transfer type {kind} {name}",
            )
            check(name not in found, f"duplicate site {kind} {name}")
            found.add(name)
            sites[kind, name] = ins.address, ins.address + ins.size
        check(
            found == (UNARY | {"token" if kind == "fold" else "_pow"}),
            f"missing sites {kind}",
        )
    return sites


def invoke_all(image, negative):
    vm = MachMachine(image)
    md = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        if vm.arm
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    md.detail = True
    stubs = stub_map(vm, md)
    print(image.arch)
    methods = {
        k: image.one(PREFIX + n)
        for k, n in (
            ("token", "evaluate_token"),
            ("eval", "evaluate_recursive"),
            ("fold", "simplify_recursive"),
        )
    }
    print(" ".join(f"{k}={v:#x}" for k, v in methods.items()))
    sites = static_sites(vm, md, stubs, methods)
    for addr, name in sorted(stubs.items()):
        print(
            name,
            f"stub={addr:#x}",
            *(
                f"{k}={sites[k, 'token' if k == 'fold' and name == '_pow' else name][0]:#x}"
                for k in methods
            ),
        )
    first = arm.UC_ARM64_REG_D0 if vm.arm else x86.UC_X86_REG_XMM0
    rr, wr = vm.uc.reg_read, vm.uc.reg_write
    events, jumps, tokens = [], [], []
    counts = Counter()

    def reg(idx):
        return rr(first + idx) & MASK

    def ret():
        return rr(arm.UC_ARM64_REG_LR) if vm.arm else vm.rq(rr(vm.sp))

    def record(uc, pc, size, name):
        if pc in stubs:
            events.append(
                (name, (reg(0), reg(1)) if name == "_pow" else (reg(0),), ret())
            )
        elif pc == methods["token"]:
            tokens.append((vm.rq(rr(vm.args[0])), reg(0), reg(1), ret()))
        else:
            jumps.append(name)

    def mark(pc, name):
        vm.uc.hook_add(UC_HOOK_CODE, record, name, begin=pc, end=pc)

    for addr, name in stubs.items():
        mark(addr, name)
    for site, (addr, _) in sites.items():
        mark(addr, site)
    mark(methods["token"], None)
    # The first hook reads the raw registers. mac_imports then supplies a return
    # value and simulates the return sequence. The dummy never computes pow.
    returns = (
        0x8000000000000000,
        1,
        0x7FF8112334567089,
        0x4004ABCD12345678,
        0xBFF23456AA00F121,
        0x8000000000000001,
        0x7FF9123456701101,
    )
    allocated = mac_imports(
        vm,
        unary_math={
            s: lambda _: as_double(returns[len(events) - 1]) for s in IMPORTS.values()
        },
    )
    vec, ptr, cur, out = vm.alloc(24), vm.alloc(16 * 12), vm.alloc(8), vm.alloc(24)

    def test(kind, seq, coords, expected, mode):
        events.clear()
        tokens.clear()
        jumps.clear()
        vm.wr(vec, struct.pack("<3Q", 12, ptr, len(seq)))
        raw = b"".join(struct.pack("<QQ", tag, val) for tag, val in seq)
        vm.wr(ptr, raw)
        vm.wq(cur, 0)
        vm.wr(out, bytes(24))
        for idx, bits in enumerate(coords):
            wr(first + idx, bits)
        if kind == "eval":
            vm.invoke(methods[kind], vec, cur, max_steps=25000)
            result = reg(0)
        else:
            vm.invoke(methods[kind], out, vec, cur, max_steps=25000)
            cap, arr, length = struct.unpack("<3Q", vm.rd(out, 24))
            check(
                length <= cap and allocated == {arr: cap * 16},
                ("returned vector", cap, length, allocated),
            )
            allocated.pop(arr)
            data = list(struct.iter_unpack("<QQ", vm.rd(arr, 16 * length)))
            if expected:
                check(length == 1 and data[0][0] == 17, ("constant result", data))
                result = data[0][1]
            else:
                check(
                    [t for t, _ in data] == [t for t, _ in seq],
                    "changed variable expression",
                )
        check(
            vm.rq(cur) == len(seq) and vm.rd(ptr, len(raw)) == raw, "prefix consumption"
        )
        wanted_jumps, wanted_tokens = [], []
        for name, args in expected:
            if kind == "fold" and name == "_pow":
                wanted_jumps.extend([("fold", "token"), ("token", name)])
                wanted_tokens.append((8, *args, sites["fold", "token"][1]))
            else:
                wanted_jumps.append((kind, name))
        check(jumps == wanted_jumps, ("transfer", mode, jumps, wanted_jumps))
        check(tokens == wanted_tokens, ("token arguments", mode, tokens, wanted_tokens))
        check(
            [(s, args) for s, args, _ in events] == expected,
            ("math arguments", mode, events, expected),
        )
        for idx, (s, _, ra) in enumerate(events):
            if kind == "fold":
                want = sites[kind, "token" if s == "_pow" else s][1]
                check(ra == want, ("fold return", s, hex(ra)))
            elif idx + 1 == len(events):
                check(ra == END, ("tail return", s, hex(ra)))
            else:
                check(
                    methods[kind] <= ra < methods["fold"], ("nested return", s, hex(ra))
                )
        if expected:
            check(
                result == returns[len(expected) - 1], ("return bits", mode, hex(result))
            )
        counts[kind, mode] += 1
        counts[kind, "stubs"] += len(events)
        counts[kind, "tokens"] += len(tokens)

    rows = [
        (row["tag"], int(row["a"], 16), int(row["b"], 16))
        for row in cases()
        if row["tag"] in IMPORTS
    ]
    for a, b in (
        (1, 0x8000000000000000),
        (0x7FF9141221000FF2, 0x3FFFAABBCCDDFF11),
        (0x8000000000000000, 0x80000000000000AA),
    ):
        rows.extend((tag, a, b) for tag in IMPORTS)
    for idx, (tag, a, b) in enumerate(rows):
        left = idx % 3
        right = (left + 1) % 3
        coords = [0x4012AABB33114455] * 3
        coords[left], coords[right] = a, b
        inputs = (a, b) if tag == 8 else (a,)
        expect = [(IMPORTS[tag], inputs)]
        constants = [(tag, 0)] + [(17, x) for x in inputs]
        variables = [(tag, 0), (left, 0)] + ([(right, 0)] if tag == 8 else [])
        test("eval", constants, [0, 0, 0], expect, "constants")
        test("eval", variables, coords, expect, "variables")
        test("fold", constants, [0, 0, 0], expect, "constants")
        test("fold", variables, coords, [], "variables")
    # pow(sin(log10(tan(x))), cos(exp(log(y)))).
    x, y = 0xBFF0000000000000, 0x400921FB54442D18
    expect = [
        ("_tan", (x,)),
        ("_log10", (returns[0],)),
        ("_sin", (returns[1],)),
        ("_log", (y,)),
        ("_exp", (returns[3],)),
        ("_cos", (returns[4],)),
        ("_pow", (returns[2], returns[5])),
    ]
    for variable in (False, True):
        seq = [
            (8, 0),
            (14, 0),
            (10, 0),
            (16, 0),
            (0, 0) if variable else (17, x),
            (15, 0),
            (12, 0),
            (11, 0),
            (1, 0) if variable else (17, y),
        ]
        test("eval", seq, [x, y, 0], expect, "nested")
        test("fold", seq, [x, y, 0], [] if variable else expect, "nested")
    for op, total, nt in (("eval", 112, 0), ("fold", 56, 8)):
        check(
            [
                counts[op, k]
                for k in ("constants", "variables", "nested", "stubs", "tokens")
            ]
            == [49, 49, 2, total, nt],
            (op, counts),
        )
        print(
            f"{op} 49 constants + 49 variables + 2 nested, {total} math stubs, {nt} token entries"
        )
    if negative:

        def reject(fn, part):
            try:
                fn()
            except ValueError as exc:
                if part not in str(exc):
                    raise
                print("rejected", part)
                return
            raise ValueError(f"accepted {part}")

        reject(lambda: stub_map(vm, md, swap=True), "stub pointer")
        reject(
            lambda: test(
                "eval", [(8, 0), (0, 0), (1, 0)], [x, y, 0], [("_pow", (y, x))], "swap"
            ),
            "math arguments",
        )
        reject(
            lambda: test(
                "fold", [(11, 0), (17, x)], [x, y, 0], [("_log10", (x,))], "wrong log"
            ),
            "transfer",
        )
        reject(
            lambda: test(
                "fold",
                [(8, 0), (17, x), (17, y)],
                [x, y, 0],
                [("_pow", (y, x))],
                "wrong power",
            ),
            "token arguments",
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    ns = p.parse_args()
    if not __debug__:
        p.error("macos_machine requires enabled assertions")
    for image in images().values():
        invoke_all(image, ns.negative)
