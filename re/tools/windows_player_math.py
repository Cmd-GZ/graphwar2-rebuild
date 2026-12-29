#!/usr/bin/env python3
"""Call complete unstripped x64 GNU Windows players, without starting Godot.

Use only locally built trusted DLLs. Each invocation tests one DLL against
the same pinned original at two x87 precisions. --inspect only reads COFF
and the prologue. --check additionally requires Windows x64 and a control
adapter built from re/tests/support/windows_x87.rs. --negative is for the
plain UCRT control, which must differ at both precisions. --errno checks
the MSVCRT thread-local cell on the Vec ABI only, after the value tests.
--errno-pair additionally observes UCRT and verifies live _errno imports.
Only use one errno mode at a time. Pair output is ordered MSVCRT/UCRT.
"""
import argparse
from collections import Counter
import ctypes as C
import hashlib
from pathlib import Path
import sys

if sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from compare_windows_math import archive, WORDS
from win_names import PE
from windows_path_probe import Oracle, Token, Vec, bits, number, token_array

TAGS = {"sin": 14, "cos": 15, "tan": 16, "exp": 12, "ln": 11, "log10": 10, "pow": 8}
# (pdata length, SHA-256 of first 112 bytes). The slice ABI passes the
# cursor in R8 and y/dy in slots 5/6. The Vec ABI takes x/y/dy in XMM1..3
# and the cursor in slot 5, reading length and data at RCX+16 and RCX+8.
# Re-inspect the private ABI on a new compiler or a changed signature.
FRAMES = {
    (370, "d5cb77e4be4376211adf682bff9667019eb1be23e4565bbfd63664eb0b6b7579"): "slice",
    (562, "56011348316a80208a396027d0332bd2c1a12dc35acda4a640d753cedeeac408"): "slice",
    (255, "4c9f8a2efe216b119585449ea2feba67918e3cbde5a5d855e5198437c11809b2"): "vec",
    (263, "e5666b788fe6f4e79c27ee91f761b546b23a68ba565c5e3f4c5ae11ef53fc04e"): "vec",
    (508, "6804012e1e0430a80a597c67efb924853a8be9fa7ec387d391422fa5d10a27e7"): "vec",
    (683, "dde1b0702225f8a2357fdc0c4e91d31fafa1298c32e886c761839c399d748576"): "vec",
}


def entry(path):
    image = PE(path)
    text = image.sec(".text")
    if image.machine != 0x8664 or not image.chars & 0x2000 or not text:
        raise ValueError("expected an AMD64 player DLL")
    [addr] = {text["vaddr"] + off for name, off, section, *_ in image.symbols()
              if section == text["idx"] and "11gw2_rebuild13math_function" in name
              and "12MathFunction18evaluate_recursive" in name}
    prefix = image.read(image.image_base + addr, 112)
    frame = dict(image.pdata_funcs())[addr] - addr, hashlib.sha256(prefix).hexdigest()
    print(f"PLAYER {path.name} SHA256={hashlib.sha256(image.data).hexdigest()} "
          f"evaluate_recursive={addr:#x} length={frame[0]} prefix={frame[1]} "
          f"abi={FRAMES.get(frame, 'unknown')}", flush=True)
    if frame not in FRAMES:
        raise ValueError("unknown player evaluator frame")
    return addr, FRAMES[frame]


class Player:
    def __init__(self, path, addr, abi):
        self.library = C.CDLL(str(path.resolve()), winmode=0x1100)
        self.abi = abi
        d, cursor = C.c_double, C.POINTER(C.c_size_t)
        args = {"slice": (C.POINTER(Token), C.c_size_t, cursor, d, d, d),
                "vec": (C.POINTER(Vec), d, d, d, cursor)}[abi]
        self.function = C.CFUNCTYPE(d, *args)(self.library._handle + addr)

    def eval(self, tokens, x, y, dy):
        cursor = C.c_size_t()
        buf = token_array(tokens)
        if self.abi == "vec":
            vec = Vec(len(tokens), C.addressof(buf), len(tokens))
            v = self.function(C.byref(vec), x, y, dy, C.byref(cursor))
        else:
            v = self.function(buf, len(tokens), C.byref(cursor), x, y, dy)
        return bits(v), cursor.value


def compare(reference, player, adapter, word, data):
    if adapter.x87_select(word) != word:
        raise ValueError("cannot set x87 precision")
    raw = (0x8000000000000000, 0x7ff0123456789abc, 0xfff8123456789abc)
    for index, expected in enumerate(raw):
        for image in reference, player:
            if image.eval([(index, 0)], *map(number, raw)) != (expected, 1):
                raise ValueError("register, stack or cursor control failed")
    diff = Counter()
    drift = Counter()
    digest = hashlib.sha256()
    for i, (op, x, saved, y) in data.items():
        tokens = [(TAGS[op], 0), (0, 0)] + ([(1, 0)] if op == "pow" else [])
        args = (number(int(x, 16)), number(int(y, 16)) if y != "-" else 0.0, 0.0)
        a, cursor = reference.eval(tokens, *args)
        if cursor != len(tokens) or adapter.x87_control_word() != word:
            raise ValueError(f"original ABI at {i}")
        b, cursor = player.eval(tokens, *args)
        if cursor != len(tokens) or adapter.x87_control_word() != word:
            raise ValueError(f"player ABI at {i}")
        digest.update(a.to_bytes(8, "big"))
        if a != int(saved, 16):
            drift[op] += 1
        if a != b:
            if not diff[op]:
                print(f"DIFF cw={word:04x} op={op} line={i} original={a:016x} player={b:016x}")
            diff[op] += 1
    print(f"RESULT cw={word:04x} rows={len(data)} original={digest.hexdigest()} "
          f"diff={diff.total()} {dict(diff)} archive={dict(drift)}", flush=True)
    return diff.total()


def errno_export(name):
    # ctypes.get_errno() reads a private copy, not the target CRT's thread cell.
    get = C.CDLL(name, winmode=0x800)._errno
    get.argtypes = ()
    get.restype = C.POINTER(C.c_int)
    cell = get()
    if not cell:
        raise RuntimeError(f"{name} returned no errno cell")
    return cell, C.cast(get, C.c_void_p).value


def errno_import(path, library, exports, required):
    """Match the loaded IAT against system exports independently of the writes."""
    from windows_pe_check import PE as Imports

    image = Imports(path)
    slots = [(dll.lower(), rva) for dll, name, rva in image.imports() if name == "_errno"]
    if not slots and not required:
        print(f"IAT errno image={path.name} none", flush=True)
        return
    if len(slots) != 1:
        raise ValueError(f"{path.name}: expected one _errno import, found {slots}")
    dll, rva = slots[0]
    if not 0 < rva <= image.size_of_image - 8 or image.read(rva, 8) is None:
        raise ValueError(f"{path.name}: invalid _errno slot {rva:#x}")
    target = C.c_void_p.from_address(library._handle + rva).value
    provider = {"api-ms-win-crt-runtime-l1-1-0.dll": "ucrtbase.dll"}.get(dll, dll)
    print(f"IAT errno image={path.name} import={dll} slot={rva:#x} "
          f"target={target!r} provider={provider}", flush=True)
    if not target or exports.get(provider) != target:
        raise ValueError(f"{path.name}: unresolved or unexpected _errno target")


def errno_cases(reference, player, adapter, word, mode, cell, *, ucrt=None):
    """Use one recursive call per observation. Oracle.eval calls two entries."""
    paired = ucrt is not None
    if paired:
        if not cell or not ucrt or C.cast(cell, C.c_void_p).value == C.cast(ucrt, C.c_void_p).value:
            raise ValueError("need distinct MSVCRT and UCRT errno cells")
        plans = ((0, 0, (0, 1)), (0x4531, 0x5723, (1, 0)), (0x5723, 0x4531, (0, 1)))
    else:
        plans = ((0, None, (0, 1)), (0x4531, None, (1, 0)))
    if mode not in (("msvcrt", "ucrt", "unchanged") if paired else ("match", "unchanged")):
        raise ValueError(f"invalid errno mode {mode}")
    calls = (reference.recursive, player.function)
    cases = (
        ("ln", 1.5, 0.0, None, None),
        ("ln", 0.0, 0.0, 34, 0xfff0000000000000),
        ("pow", 1.5, 1.25, None, None),
        ("pow", -1.5, 1.25, 33, 0xfff8000000000000),
        ("exp", 1.5, 0.0, None, None),
        ("exp", 720.0, 0.0, 34, 0x7ff0000000000000),
    )
    incoming = cell[0], ucrt[0] if paired else None

    def restore():
        cell[0] = incoming[0]
        if paired:
            ucrt[0] = incoming[1]

    try:
        if adapter.x87_select(word) != word:
            raise ValueError("cannot set x87 precision")
        for op, x, y, error, fault_bits in cases:
            tokens = [(TAGS[op], 0), (0, 0)] + ([(1, 0)] if op == "pow" else [])
            for seed, other, order in plans:
                rows = {}
                for index in order:
                    buf = token_array(tokens)
                    vec = Vec(len(tokens), C.addressof(buf), len(tokens))
                    cursor = C.c_size_t()
                    args = (C.byref(vec), x, y, 0.0, C.byref(cursor))
                    fn = calls[index]
                    try:
                        cell[0] = seed
                        if paired:
                            ucrt[0] = other
                            if cell[0] != seed or ucrt[0] != other:
                                raise ValueError("errno seed readback failed")
                        value = fn(*args)
                        observed = cell[0], ucrt[0] if paired else None
                    finally:
                        restore()
                    if cursor.value != len(tokens) or adapter.x87_control_word() != word:
                        raise ValueError(f"errno ABI {index} {op}")
                    rows[index] = bits(value), observed
                (a, left), (b, right) = rows[0], rows[1]
                if paired:
                    print(f"SELF errno-pair cw={word:04x} op={op} x={x} y={y} seed={seed}/{other} "
                          f"original={a:016x}/{left[0]}/{left[1]} "
                          f"player={b:016x}/{right[0]}/{right[1]} expect={mode}", flush=True)
                else:
                    print(f"SELF errno cw={word:04x} op={op} x={x} y={y} seed={seed} "
                          f"original={a:016x}/{left[0]} player={b:016x}/{right[0]} expect={mode}", flush=True)
                expected = (seed if error is None else error, other)
                if a != b or (fault_bits is not None and a != fault_bits) or left != expected:
                    raise ValueError(f"unexpected result or reference errno for {op}")
                wanted = {"msvcrt": expected, "match": expected, "unchanged": (seed, other),
                          "ucrt": (seed, other if error is None else error)}[mode]
                if right != wanted:
                    raise ValueError(f"unexpected player errno for {op}")
    finally:
        restore()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    action = cli.add_mutually_exclusive_group(required=True)
    action.add_argument("--inspect", action="store_true")
    action.add_argument("--check", action="store_true")
    cli.add_argument("--player", type=Path, required=True)
    cli.add_argument("--original", type=Path, default=Path(".reference/windows/graphwarrust-2.0.60.dll"))
    cli.add_argument("--x87", type=Path)
    cli.add_argument("--negative", action="store_true")
    errors = cli.add_mutually_exclusive_group()
    errors.add_argument("--errno", choices=("match", "unchanged"),
                        help="also require matching MSVCRT errno or the adapter's unchanged cell")
    errors.add_argument("--errno-pair", choices=("msvcrt", "ucrt", "unchanged"),
                        help="require player fault writes to this CRT only, or neither")
    cli.add_argument("--expect-abi", choices=("vec", "slice"), help="reject an unexpected player ABI")
    args = cli.parse_args()
    option = "--errno-pair" if args.errno_pair else "--errno" if args.errno else None
    if option and (not args.check or args.negative):
        cli.error(f"{option} requires --check and is incompatible with --negative")
    addr, abi = entry(args.player)
    if option and abi != "vec":
        cli.error(f"{option} requires a verified Vec player frame")
    if args.expect_abi and abi != args.expect_abi:
        cli.error(f"expected {args.expect_abi}, found {abi}")
    if args.inspect:
        return
    if not args.x87 or sys.platform != "win32" or C.sizeof(C.c_void_p) != 8:
        cli.error("--check needs Windows x64 and --x87")
    data = archive()
    adapter = C.CDLL(str(args.x87.resolve()), winmode=0x1100)
    adapter.x87_select.argtypes = (C.c_uint16,)
    adapter.x87_control_word.argtypes = ()
    adapter.x87_select.restype = adapter.x87_control_word.restype = C.c_uint16
    incoming = adapter.x87_control_word()
    if incoming not in (0x027f, 0x037f):
        raise ValueError(f"unexpected incoming x87 word {incoming:04x}")
    try:
        reference = Oracle(args.original)
        player = Player(args.player, addr, abi)
        counts = [compare(reference, player, adapter, int(w, 16), data) for w in WORDS]
        if option:
            cell, ms_addr = errno_export("msvcrt.dll")
            ucrt = None
            if args.errno_pair:
                ucrt, uc_addr = errno_export("ucrtbase.dll")
                exports = {"msvcrt.dll": ms_addr, "ucrtbase.dll": uc_addr}
                if not ms_addr or not uc_addr or ms_addr == uc_addr:
                    raise ValueError("need distinct _errno exports")
                errno_import(args.original, reference.library, exports, True)
                errno_import(args.player, player.library, exports, args.errno_pair != "unchanged")
            for word in WORDS:
                errno_cases(reference, player, adapter, int(word, 16),
                            args.errno_pair or args.errno, cell, ucrt=ucrt)
    finally:
        if adapter.x87_select(incoming) != incoming:
            raise RuntimeError("x87 restore failed")
    if any(bool(count) != args.negative for count in counts):
        raise SystemExit(f"unexpected difference counts {counts}")
    print(f"PASS {args.player.name} restored={incoming:04x} negative={args.negative}")


if __name__ == "__main__":
    main()
