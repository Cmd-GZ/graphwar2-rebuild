#!/usr/bin/env python3
"""Read GraphwarButton initialization and the first process guard, without running a library.

Windows addresses are RVAs. Android and macOS addresses are slice virtual addresses.
Order groups denote instructions, not observable order within paired stores.
"""

from argparse import ArgumentParser
from pathlib import Path
import re
import subprocess

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64

from android_entity_sites import REF, Static, eq
from macos_symbols import Mach, slices
from windows_codegen import REV
from windows_pe_check import DEFAULT_DLL, load_dll

BUTTON = "::graphwar_button::GraphwarButton as godot_core::"
TRAIT = "gen::classes::button::re_export::IButton>::"
DEFAULT = "obj::traits::cap::GodotDefault>::__godot_user_init"
FROM = "::GString as core::convert::From<&str>>::from"
ABSENT = {
    "win": 0x3B9ACA00,
    "android": 0x3B9ACA00,
    "arm64": 0xFFFFFFFF,
    "x86_64": 0xFFFFFFFF,
}
# + joins adjacent eight-byte lanes covered by one instruction.
STORES = {
    "win": "80 70+78 38+40 48 88 90 68 50 58 0 18",
    "android": "90 80+88 70+78 48+50 38+40 68 58 0 18",
    "x86_64": "80 78 70 38 40 48 88 90 68 50 58 0 18",
    "arm64": "70+78 38+40 80+88 90 68 48+50 58 0 18",
}
OLD = {
    "win": "80 70+78 0 18 38+40 48 50 58 68 88 90",
    "android": "0 58 70+78 68 18 38+40 48+50 80+88 90",
}


def image(arch, path=None, data=None):
    if arch == "win":
        obj = load_dll(path or DEFAULT_DLL, path is None)
        names = []
        for row in subprocess.check_output(
            ["nm", "-C", "--defined-only", obj.path], text=True
        ).splitlines():
            fields = row.split(None, 2)
            if len(fields) == 3 and fields[1] in ("t", "T"):
                names.append((int(fields[0], 16) - obj.image_base, fields[2]))
        eq(obj.path.read_bytes() == obj.data, True, "DLL changed during inspection")
        read = obj.read
    elif arch == "android":
        obj = Static(path or REF, path is None)
        names = [(p, s) for p, _, s in obj.text]
        read = obj.rd
    else:
        obj = Mach(arch, data, extra_crates=(b"godot_core",))
        names = [(p, s) for s, addresses in obj.names.items() for p in addresses]

        def read(p, n):
            return obj.span(p)[:n]

    if path:
        eq(REV.encode() in obj.data, True, "rustc 1.96 path")
    return names, read


def methods(arch, names, read, player):
    arm = arch in ("arm64", "android")
    decoder = Cs(CS_ARCH_ARM64, 0) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    prefix = ("<gw2_rebuild" if player else "<graphwarrust") + BUTTON
    names = [
        (p, s)
        for p, s in names
        if s.startswith(prefix) or s.endswith((FROM, "::GString>::is_empty"))
    ]

    def one(s, optional=False):
        pcs = {p for p, name in names if name.endswith(s)}
        if optional and not pcs:
            return None
        eq(len(pcs), 1, f"ambiguous or missing {s}")
        return pcs.pop()

    def decode(start):
        code = {}
        for pc, _, op, args in decoder.disasm_lite(read(start, 640), start):
            code[pc] = op + " " + args if args else op
            if op == "ret":
                return code
        raise ValueError(f"missing return at {start:#x}")

    init = one(prefix + TRAIT + "init", True)
    shim = one(prefix + DEFAULT, True)
    if init is None:
        eq(player and shim is not None, True, "missing initializer")
        init = shim
        owner = "GodotDefault"
    else:
        owner = "IButton"
        if shim is not None and shim != init:
            _, _, op, args = next(decoder.disasm_lite(read(shim, 8), shim))
            eq(
                (op, args),
                ("b", f"#{init:#x}") if arm else ("jmp", hex(init)),
                "forwarder",
            )
    process = one(prefix + TRAIT + "process")
    print(arch, owner, hex(init), hex(process), end=" ")
    return decode(init), decode(process), one(FROM), one("::GString>::is_empty")


def call(arm, p):
    return ("bl #" if arm else "call ") + hex(p)


def arm_value(lines, reg):
    # The immediate sequence ends at the last write to this register.
    prefix = "mov " + reg + ", #"
    i = max(i for i, s in enumerate(lines) if s.startswith(prefix))
    value = int(lines[i][len(prefix) :], 0)
    for s in lines[i + 1 :]:
        if s.startswith("movk " + reg + ", #"):
            value = (value & 0xFFFF) | (int(s.split("#")[1].split(",")[0], 0) << 16)
            eq(s.endswith("lsl #16"), True, "movk shift")
        elif s.split(" ", 1)[-1].startswith(
            (reg + ",", "x" + reg[1:] + ",")
        ) and not s.startswith("st"):
            raise ValueError("immediate overwritten")
    return value & 0xFFFFFFFF


def stores(arch, init, target, old):
    arm = arch in ("android", "arm64")
    out, arg = {"win": ("rsi", "rcx"), "x86_64": ("rbx", "rdi")}.get(
        arch, ("x19", "x8")
    )
    lines = list(init.values())
    eq(lines.count(f"mov {out}, {arg}"), 1, "return buffer")
    eq(
        any(
            s.startswith(("jmp ", "j", "b ", "b.", "cb", "tb", "br ", "blr "))
            for s in lines
        ),
        False,
        "nonlinear init",
    )
    calls = [i for i, s in enumerate(lines) if s.startswith(("call ", "bl "))]
    eq([lines[i] for i in calls], [call(arm, target)] * 2, "text constructors")
    for i in calls:
        pre = {
            "win": ["mov ecx, 1", "xor edx, edx"],
            "x86_64": ["mov edi, 1", "xor esi, esi"],
            "arm64": ["mov w0, #1", "mov x1, #0"],
        }.get(arch, ["mov w0, #1", "mov x1, xzr"])
        eq(lines[i - 2 : i], pre, "empty text")

    first = {"win": "mov rbx, rax", "x86_64": "mov r15, rax"}.get(arch, "mov x21, x0")
    eq(lines[calls[0] + 1], first, "save first string")
    order = []
    for i, s in enumerate(lines):
        if "[" + out not in s:
            continue
        eq(i > calls[-1], True, "store before string calls")
        if arm:
            match = re.fullmatch(
                r"(?:str|stur|stp) (.+), \[x19(?:, #(0x[0-9a-f]+))?\]", s
            )
            if not match:
                raise ValueError(f"unknown ARM output access {s}")
            src, offset = match.groups()
            size = (
                16
                if src.startswith("q") or "," in src
                else 4
                if src.startswith("w")
                else 8
            )
        else:
            match = re.fullmatch(
                r"mov(?:ups)? (qword|xmmword|dword) ptr \["
                + out
                + r"(?: \+ (0x[0-9a-f]+))?\], (.+)",
                s,
            )
            if not match:
                raise ValueError(f"unknown x86 output access {s}")
            width, offset, src = match.groups()
            size = {"qword": 8, "xmmword": 16, "dword": 4}[width]
        pos = int(offset or "0", 0)
        eq(size == 4, pos in (0x58, 0x68), "nanos width")
        order.append("+".join(f"{p:x}" for p in range(pos, pos + size, 8)))
        if size == 4:
            value = arm_value(lines[:i], src) if arm else int(src, 0)
            eq(value, ABSENT[arch] if pos == 0x68 else 500_000_000, "nanos or niche")
        if pos in (0, 0x18, 0x50):
            eq(src, "xzr" if arm else "0", "absent or zero")
        if arm and pos == 0x48:
            eq(src.endswith(", xzr"), True, "duration seconds")
        if pos == 0x88:
            eq(src, "rbx" if arch == "win" else "r15", "first string")
        if pos == 0x80 and arm:
            eq(src.endswith(", x21"), True, "first string")
        if pos == 0x90:
            eq(src, "x0" if arm else "rax", "second string")
    order = " ".join(order)
    eq(order, (OLD if old else STORES)[arch], "buffer stores")
    return order, tuple("from" if s == call(arm, target) else s for s in lines)


def guard(arch, process, empty):
    arm = arch in ("android", "arm64")
    lines = list(process.values())
    i = lines.index(call(arm, empty))
    obj = {"win": "rdi", "x86_64": "r14"}.get(arch, "x19")
    arg = {"win": "rcx", "x86_64": "rdi"}.get(arch, "x0")
    eq(f"mov {obj}, {arg}" in lines[:i], True, "receiver")
    if arm:
        eq(lines[i - 1], "add x0, x0, #0x90", "long text")
        end = lines[i + 1].rsplit("#", 1)[-1]
        eq(lines[i + 1], "tbnz w0, #0, #" + end, "empty branch")
        if arch == "android":
            body = [
                "ldr w9, [x19, #0x68]",
                "mov w8, #0xca00",
                "movk w8, #0x3b9a, lsl #16",
                "cmp w9, w8",
                "b.eq #" + end,
                "ldr x9, [x19, #0x48]",
                "str w8, [x19, #0x68]",
            ]
        else:
            body = [
                "ldr w8, [x19, #0x68]",
                "cmn w8, #1",
                "b.eq #" + end,
                "mov w8, #-1",
                "str w8, [x19, #0x68]",
            ]
        start = i + 2
    else:
        tmp = "rsi" if arch == "win" else "rbx"
        eq(
            lines[i - 2 : i],
            [f"lea {tmp}, [{arg} + 0x90]", f"mov {arg}, {tmp}"],
            "long text",
        )
        end = lines[i + 2].split()[-1]
        eq(lines[i + 1 : i + 3], ["test al, al", "jne " + end], "empty branch")
        addr = f"dword ptr [{obj} + 0x68]"
        body = [
            f"cmp {addr}, " + ("0x3b9aca00" if arch == "win" else "-1"),
            "je " + end,
            f"mov {addr}, {ABSENT[arch]:#x}",
        ]
        start = i + 3
    eq(lines[start : start + len(body)], body, "process guard")
    j = list(process).index(int(end, 0))
    eq(
        j > start + len(body)
        and all(
            s.startswith(("ldp ", "ldr ", "add sp, ", "add rsp, ", "pop ", "ret"))
            for s in lines[j:]
        ),
        True,
        "inactive return",
    )
    eq(
        any(
            "[" + r in s and "0x60" in s
            for s in lines[:start] + lines[j:]
            for r in (obj, arg)
        ),
        False,
        "inactive payload read",
    )


def verify(arch, code, old=False):
    init, process, text, empty = code
    result = stores(arch, init, text, old)
    guard(arch, process, empty)
    return result


def negative(arch, code):
    init, process, text, empty = code

    def reject(label, v, expected):
        try:
            verify(arch, v)
        except ValueError as error:
            if expected not in str(error):
                raise
        else:
            raise ValueError("missed " + label)

    if arch == "android":
        changed = {p: s.replace("#0x3b9a,", "#0x3b9b,") for p, s in init.items()}
        reject("changed movk", (changed, process, text, empty), "nanos or niche")
        payload = {p: s.replace("#0x68]", "#0x60]") for p, s in process.items()}
        reject("read seconds", (init, payload, text, empty), "process guard")
        return
    swapped = init.copy()
    a, b = [p for p, s in swapped.items() if "[rsi]" in s or "[rsi + 0x18]" in s]
    swapped[a], swapped[b] = swapped[b], swapped[a]
    reject("reordered clears", (swapped, process, text, empty), "buffer stores")
    payload = {p: s.replace("+ 0x68]", "+ 0x60]") for p, s in init.items()}
    reject("unused seconds", (payload, process, text, empty), "nanos width")
    changed = {p: s.replace("0x3b9aca00", "0xffffffff") for p, s in init.items()}
    reject("wrong niche", (changed, process, text, empty), "nanos or niche")
    bad = {p: s.replace("je ", "jne ") for p, s in process.items()}
    reject("reversed guard", (init, bad, text, empty), "process guard")
    reject("wrong constructor", (init, process, text + 1, empty), "text constructors")


def main():
    ap = ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    for role in ("previous-win", "previous-arm", "win96", "arm96"):
        ap.add_argument("--" + role, action="append", type=Path, default=[])
    args = ap.parse_args()
    originals = {}
    for arch, data in (("win", None), ("android", None), *slices().items()):
        code = methods(arch, *image(arch, data=data), False)
        order, originals[arch] = verify(arch, code)
        print(hex(ABSENT[arch]), order)
        if args.negative and arch in ("win", "android"):
            negative(arch, code)
    if args.negative:
        print("rejected seven in-memory controls")
    for arch, previous, latest in (
        ("win", args.previous_win, args.win96),
        ("android", args.previous_arm, args.arm96),
    ):
        for old, paths in ((True, previous), (False, latest)):
            for path in paths:
                print(path.name, "previous" if old else "candidate", end=" ")
                code = methods(arch, *image(arch, path), True)
                order, body = verify(arch, code, old)
                print(hex(ABSENT[arch]), order)
                if not old:
                    reference = originals[arch]
                    eq(len(body), len(reference), "normal initialization length")
                    for i, (a, b) in enumerate(zip(body, reference)):
                        eq(a, b, f"normal initialization instruction {i}")


if __name__ == "__main__":
    main()
