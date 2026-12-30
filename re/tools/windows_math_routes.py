#!/usr/bin/env python3
"""Exercise two Windows GNU evaluators in Unicorn, including errno paths.

Requires unstripped x64 DLLs. --portable uses five local MinGW C functions
and two MSVCRT imports. --adapter uses Rust and lazy MSVCRT resolution.
--adapter-ucrt additionally expects UCRT trunc in pow. --dual expects Rust
and direct MSVCRT imports. --ucrt imports all seven via the UCRT math API.
The guest uses IAT sentinels and simulated successful loader, trunc and
_errno calls. No Windows library loads. A route check cannot certify native
results, recursive call counts, archive provenance or other inputs.
Use token_dispatch for call counts. Calibrate the direct operand slots
separately on each image with variable, addition and subtraction tokens.
--negative perturbs the reference guest and tries incompatible profiles
on one supplied library of each kind. Each input digest must be unique.
"""

import argparse
from contextlib import redirect_stdout
from functools import partial
from hashlib import sha256
import io
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, x86_const as x

import parser_boundaries as pb
from parser_boundaries import check, q, raw
from windows_math_probe import ENTRYPOINTS
from windows_pe_check import DEFAULT_DLL, PE

PROFILES = ("portable", "adapter", "dual", "ucrt", "adapter_ucrt")
OPS = {"pow": 8, "log10": 10, "log": 11, "exp": 12, "sin": 14, "cos": 15, "tan": 16}
MARKERS = {0xfe: "fsin", 0xff: "fcos", 0xed: "fldln2", 0xf1: "fyl2x", 0xf9: "fyl2xp1",
           0xea: "fldl2e", 0xf0: "f2xm1", 0xfd: "fscale", 0xfa: "fsqrt"}
CRT, UCRT = "msvcrt.dll", "api-ms-win-crt-math-l1-1-0.dll"
LOADER = [("kernel32.dll", name) for name in ("LoadLibraryExA", "GetProcAddress")]
RAISE = "__mingw_raise_matherr"
MASK = (1 << 64) - 1
NEAR = 0x3ff1cb0395302059  # C-12, observe FYL2XP1 only
# operation, two binary64 operands, local instructions, optional (errno, type, result)
CASES = [
    ("pow", raw(1.5), raw(1.25), "fyl2x f2xm1 fscale", None),
    ("log10", raw(1.5), 0, "", None),
    ("log", raw(1.5), 0, "fldln2 fyl2x", None),
    ("exp", raw(1.5), 0, "fldl2e f2xm1 fscale", None),
    ("sin", raw(1.5), 0, "fsin", None),
    ("cos", raw(1.5), 0, "fcos", None),
    ("tan", raw(1.5), 0, "", None),
    ("log10", 0x3fec50d34f9bc062, 0, "", None),
    ("log", NEAR, 0, "fldln2 fyl2xp1", None),
    ("pow", NEAR, raw(1.25), "fyl2xp1 f2xm1 fscale", None),
    ("pow", raw(1.5), raw(0.5), "fsqrt", None),
    ("pow", raw(1.5), raw(-3.0), "", None),
    ("log", 0, 0, "", (34, 3, 0xfff0000000000000)),
    ("pow", raw(-1.5), raw(1.25), "", (33, 1, 0xfff8000000000000)),
    ("exp", raw(720.0), 0, "", (34, 3, 0x7ff0000000000000)),
]
TRUNC = {raw(v): raw(int(v)) for v in (1.25, 0.5, -3.0, -1.5)}


def expected_route(profile, op, b, markers, fault, cold):
    if profile == "ucrt":
        return [op, (UCRT, op)]
    if op in ("tan", "log10"):
        if profile in ("adapter", "adapter_ucrt"):
            return LOADER if cold else []
        return [op, (CRT, op)]
    path = []
    if profile in ("original", "portable"):
        path.append(op)
        if b == raw(-3):
            path.append("__powi")
        if fault:
            path.extend([(CRT, "_errno"), RAISE])
    if profile == "adapter_ucrt" and op == "pow":
        path.append((UCRT, "trunc", b))
        if b == raw(-3):
            path.append((UCRT, "trunc", raw(-1.5)))
    return path + markers.split()


def trace(tag, u, pcs, *, path, profile, redirect=False, inject=None, swap=False,
          extra=(), **kw):
    trunc = TRUNC.copy()
    for op, _, b, _, _ in extra:
        check(op == "pow", "expected power case")
        trunc[b] = raw(int(struct.unpack("<d", q(b))[0]))
    pe = pb.PE(path)
    base, text = pe.image_base, pe.sec(".text")
    check(pe.machine == 0x8664 and pe.chars & 0x2000, "expected x64 DLL")
    named = {base + text["vaddr"] + off: name for name, off, sec, *_ in pe.symbols()
             if sec == text["idx"] and (name in OPS or name in ("__powi", RAISE))}
    print(profile, path.name, sha256(pe.data).hexdigest())
    if profile == "original":
        check({pc: n for pc, n in named.items() if n in OPS} ==
              {base + addr: "log" if op == "ln" else op for op, addr in ENTRYPOINTS.items()},
              "unexpected original entrypoints")
    read, write, get, put = u.mem_read, u.mem_write, u.reg_read, u.reg_write
    vec, cur, data, sp, end = (0x10000000 + n for n in (0, 32, 128, 0x1f008, 0xf000))
    u.mem_map(vec, 0x40000)
    iat, slots = {}, set()
    for index, (dll, func, slot) in enumerate(PE(path).imports()):
        pc = vec + 0x20000 + index * 16
        check(slot not in slots and pc < vec + 0x30000, (tag, slot))
        slots.add(slot)
        iat[pc] = dll.lower(), func, slot
        write(base + slot, q(pc))
    if redirect:
        # The import table and COFF name stay intact.
        [tan] = [a for a, name in named.items() if name == "tan"]
        [slot] = [s for dll, name, s in iat.values() if (dll, name) == (CRT, "log10")]
        check(read(tan, 2) == b"\xff\x25", "expected IAT jump")
        write(tan + 2, struct.pack("<i", base + slot - tan - 6))

    adapter = profile in ("adapter", "adapter_ucrt")
    mingw = profile in ("portable", "original")
    module, cell = vec + 0x31000, vec + 0x33000
    dynamic = {name: vec + 0x32000 + OPS[name] * 16 for name in ("tan", "log10")}

    def xmm(n):
        return get(x.UC_X86_REG_XMM0 + n) & MASK

    def operands():
        check(xmm(0) == a and (op != "pow" or xmm(1) == b), ("arguments", case, xmm(0), xmm(1)))

    def finish(value):
        stack = get(x.UC_X86_REG_RSP)
        put(x.UC_X86_REG_RAX, value)
        put(x.UC_X86_REG_RIP, int.from_bytes(read(stack, 8), "little"))
        put(x.UC_X86_REG_RSP, stack + 8)

    def observe(uc, pc, size, _):
        nonlocal prev
        if pc in iat:
            dll, func, slot = iat[pc]
            target = dll, func
            calls.append(f"{prev:#x}->{slot:#x}")
            if target == (UCRT, "trunc"):
                value = xmm(0)
                check(value in trunc, (case, target, value))
                route.append((*target, value))
                put(x.UC_X86_REG_XMM0, trunc[value])
                finish(0)
                return
            route.append(target)
            if target == (CRT, "_errno"):
                finish(cell)
            elif target == LOADER[0]:
                check(read(get(x.UC_X86_REG_RCX), 11) == b"msvcrt.dll\0"
                      and get(x.UC_X86_REG_RDX) == 0 and get(x.UC_X86_REG_R8) == 0x800, "DLL request")
                finish(module)
            elif target == LOADER[1]:
                check(get(x.UC_X86_REG_RCX) == module and op in dynamic
                      and read(get(x.UC_X86_REG_RDX), len(op) + 1) == op.encode() + b"\0", "symbol lookup")
                finish(dynamic[op])
            else:
                uc.emu_stop()
            return
        if pc in dynamic.values():
            uc.emu_stop()
            return
        prev = pc - base
        if pc in named:
            name = named[pc]
            route.append(name)
            calls.append(f"{name}@{prev:#x}")
            if name == RAISE:
                check(fault and read(cell, 8) == q(fault[0]), ("errno", case, read(cell, 8)))
                check(get(x.UC_X86_REG_RCX) == fault[1]
                      and read(get(x.UC_X86_REG_RDX), len(op) + 1) == op.encode() + b"\0"
                      and (xmm(2), xmm(3)) == (a, b)
                      and read(get(x.UC_X86_REG_RSP) + 40, 8) == q(fault[2]), ("matherr", case))
            elif name == "__powi":
                check((xmm(0), get(x.UC_X86_REG_RDX) & 0xffffffff) == (a, 0xfffffffd), ("powi", case))
            else:
                operands()
        if size == 2:
            first, second = read(pc, 2)
            if first == 0xd9 and second in MARKERS:
                route.append(MARKERS[second])
                calls.append(f"{MARKERS[second]}@{prev:#x}")

    # Direct token entry sometimes keeps x, y and y' ahead of the operands.
    # Calibrate with distinct register and stack inputs before tracing math.
    observed = []
    for token in (0, 1, 2, 3, 4):
        write(data, q(token, 0))
        write(sp, q(end, 0, 0, 0, 0, raw(1), raw(2)))
        put(x.UC_X86_REG_RSP, sp)
        put(x.UC_X86_REG_RCX, data)
        for j, v in enumerate((9, 3, 4), 1):
            put(x.UC_X86_REG_XMM0 + j, raw(v))
        u.emu_start(pcs[pb.TOKEN], end, count=5000)
        check(get(x.UC_X86_REG_RIP) == end, ("calibration", token))
        observed.append(xmm(0))
    small = observed == list(map(raw, (0, 0, 0, 12, 6)))
    check(small or observed == list(map(raw, (9, 3, 4, 3, -1))), ("operand locations", observed))
    check(small or profile != "original", ("original token ABI", observed))
    print("direct operands", "XMM1/2" if small else "stack 5/6")

    if inject:
        inject(u, base, cell)
    u.hook_add(UC_HOOK_CODE, observe)
    clean = u.context_save()
    loaded = set()
    for op, a, b, markers, fault in (*CASES, *extra):
        local = op not in dynamic and profile != "ucrt"
        lazy = not local and adapter
        recursive_bits = None
        for method in (pb.EVAL, pb.TOKEN):
            case = (profile, op, method, f"{a:016x}", f"{b:016x}")
            expected = expected_route(profile, op, b, markers, fault, op not in loaded)
            if lazy:
                loaded.add(op)
            # Keep cached DLL pointers in guest memory, reset CPU registers.
            u.context_restore(clean)
            route, calls, prev = [], [], None
            recursive, count = method == pb.EVAL, 3 if op == "pow" else 2
            write(vec, q(16, data, count))
            write(cur, q(0))
            write(cell, q(0xffffffff))
            write(data, q(OPS[op], 0, 17, a, 17, b))
            # Inactive locations must never supply the active arguments.
            operands_at_registers = small and not recursive
            sa, sb = (cur, raw(-8.5)) if recursive else (a, b)
            if operands_at_registers:
                sa, sb = raw(-3.25), raw(1.125)
            ra, rb = (a, b) if operands_at_registers else (raw(-3.25), raw(1.125))
            if swap and not recursive and op == "pow":
                rb, sb = sb, rb
            write(sp, q(end, 0, 0, 0, 0, sa, sb))
            put(x.UC_X86_REG_RSP, sp)
            put(x.UC_X86_REG_RCX, vec if recursive else data)
            put(x.UC_X86_REG_XMM0, raw(-3.5))
            put(x.UC_X86_REG_XMM1, ra)
            put(x.UC_X86_REG_XMM2, raw(-5.25) if recursive else rb)
            put(x.UC_X86_REG_XMM3, raw(-7.125))
            put(x.UC_X86_REG_FPCW, 0x027f)
            put(x.UC_X86_REG_FPTAG, 0xffff)
            put(x.UC_X86_REG_MXCSR, 0x1f80)
            u.emu_start(pcs[method], end, count=5000)
            pc = get(x.UC_X86_REG_RIP)
            what = (case, route, expected, calls, hex(pc))
            check(route == expected and (not recursive or read(cur, 8) == q(count)), what)
            check(read(cell, 8) == q(fault[0] if mingw and fault else 0xffffffff), what)
            if local:
                check(pc == end and get(x.UC_X86_REG_FPCW) == 0x027f
                      and get(x.UC_X86_REG_FPTAG) == 0xffff, what)
                # Compare locally returned bits inside this guest, not against native Windows.
                if recursive:
                    recursive_bits = xmm(0)
                else:
                    check(xmm(0) == recursive_bits, ("inconsistent result", case, recursive_bits, xmm(0)))
                if fault:
                    check(xmm(0) == fault[2], ("error result", case, xmm(0)))
            else:
                check(pc == dynamic[op] if lazy else pc in iat, what)
                operands()
            if lazy:
                calls.append(f"dynamic:{CRT}!{op}")
            if fault and local:
                calls.append(f"errno/type/result={fault if mingw else ('unchanged', 'none', xmm(0))}")
            print(" ", *case[1:], *calls, route)


def inspect(path, profile, redirect=False, *, inject=None, swap=False, extra=()):
    pb.windows(path, "2.0.60" if profile == "original" else str(path),
               token_probe=partial(trace, path=path, profile=profile, redirect=redirect,
                                   inject=inject, swap=swap, extra=extra))


def reject_operand(rva, reg, before, after, reason, op):
    """Perturb one argument or the simulated errno cell on the first visit."""
    seen = []

    def install(u, base, cell):
        def mutate(uc, address, size, _):
            seen.append(address - base)
            if reg is None:
                check(uc.mem_read(cell, 8) == q(before), "bad errno precondition")
                uc.mem_write(cell, q(after))
            else:
                mask = 0xffffffff if reg == x.UC_X86_REG_RDX else MASK
                check(uc.reg_read(reg) & mask == before, "bad register precondition")
                uc.reg_write(reg, after)

        u.hook_add(UC_HOOK_CODE, mutate, begin=base + rva, end=base + rva)

    try:
        with redirect_stdout(io.StringIO()):
            inspect(DEFAULT_DLL, "original", inject=install)
    except AssertionError as exc:
        label, case, *_ = exc.args[0]
        check(seen == [rva] and label == reason and case[:3] == ("original", op, pb.EVAL), exc)
        print("REJECT", reason, op, hex(rva))
    else:
        raise RuntimeError(("accepted changed argument", rva, reason))


def reject_profiles(players):
    # The first mismatching operation distinguishes local, imported and dynamic calls.
    wrong = {
        "portable": ("ucrt",),
        "adapter": ("portable", "dual", "adapter_ucrt"),
        "dual": ("portable",),
        "ucrt": ("portable",),
        "adapter_ucrt": ("adapter",),
    }
    for role, alternatives in wrong.items():
        if role not in players:
            print("SKIP no", role, "for profile controls")
            continue
        for other in alternatives:
            try:
                with redirect_stdout(io.StringIO()):
                    inspect(players[role], other)
            except AssertionError as exc:
                case, route, expected, *_ = exc.args[0]
                first = "log10" if other == "dual" else "pow"
                check(case[:3] == (other, first, pb.EVAL) and route != expected, exc)
                print("REJECT", role, "as", other, first)
            else:
                raise RuntimeError(("accepted wrong profile", role, other))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--rounding", action="store_true",
                        help="also trace the finite powers in windows_pow_rounding")
    parser.add_argument("--self-test", "--negative", action="store_true")
    for key in PROFILES:
        parser.add_argument("--" + key.replace("_", "-"), action="append", type=Path, default=[])
    args = parser.parse_args()
    extra = []
    if args.rounding:
        from windows_pow_rounding import cases

        for label, _, a, b in cases():
            markers = "fsqrt" if label == "sqrt" else "fyl2x f2xm1 fscale"
            extra.append(("pow", a, b, markers, None))
        check(len(extra) == 15, "incomplete rounding cases")
    inspect(DEFAULT_DLL, "original", extra=extra)
    seen = {pb.WIN["2.0.60"]}
    players = {}
    for profile in PROFILES:
        for path in getattr(args, profile):
            resolved = path.resolve(strict=True)
            digest = sha256(resolved.read_bytes()).hexdigest()
            check(digest not in seen, "duplicate input digest")
            seen.add(digest)
            players.setdefault(profile, resolved)
            inspect(resolved, profile, extra=extra)
    if args.self_test:
        try:
            with redirect_stdout(io.StringIO()):
                inspect(DEFAULT_DLL, "original", redirect=True)
        except AssertionError as exc:
            case, route, *_ = exc.args[0]
            check(case[:3] == ("original", "tan", pb.EVAL) and route == ["tan", (CRT, "log10")], exc)
            print("REJECT redirected tan to log10")
        else:
            raise RuntimeError("redirected thunk accepted")
        reject_operand(ENTRYPOINTS["sin"], x.UC_X86_REG_XMM0, raw(1.5), raw(-1.5), "arguments", "sin")
        reject_operand(ENTRYPOINTS["pow"], x.UC_X86_REG_XMM1, raw(1.25), raw(1.125), "arguments", "pow")
        reject_operand(0x137ba30, x.UC_X86_REG_RCX, 3, 2, "matherr", "log")
        reject_operand(0x137ba30, None, 34, 33, "errno", "log")
        reject_operand(0x1376110, x.UC_X86_REG_RDX, 0xfffffffd, 3, "powi", "pow")
        for role in ("original", "adapter"):
            if role != "original" and role not in players:
                print("SKIP no adapter for direct operand control")
                continue
            source = DEFAULT_DLL if role == "original" else players[role]
            try:
                with redirect_stdout(io.StringIO()):
                    inspect(source, role, swap=True)
            except AssertionError as exc:
                reason, case, *_ = exc.args[0]
                expected = "arguments" if role == "original" else "inconsistent result"
                check(reason == expected and case[:3] == (role, "pow", pb.TOKEN), exc)
                print("REJECT inactive exponent", role, reason)
            else:
                raise RuntimeError(("accepted inactive exponent", role))
        reject_profiles(players)
    print(f"Checked {(len(CASES) + len(extra))*2} routes in the original and {len(seen)-1} player DLLs")
    if len(seen) == 1:
        print("SKIP no player DLL specified")


if __name__ == "__main__":
    main()
