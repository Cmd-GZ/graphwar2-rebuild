#!/usr/bin/env python3
"""Check C-12's two MSVCRT imports and the original x87 ln intermediate.

Use --check on any host to inspect the archived input and its rounding interval.
Add --original and --x87 on Windows x64 for the actual DLL intermediates.
The x87 adapter is compiled from tests/support/windows_x87.rs.
"""
import argparse
import ctypes as C
from decimal import Decimal, localcontext
from fractions import Fraction
import hashlib
import platform
from pathlib import Path
import struct
import sys

if sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from windows_math_probe import ENTRYPOINTS, ORIGINAL_SHA256, REPO, bits, value

INPUT = 0x3ff1cb0395302059
INTERNAL = 0x1378a80  # __logl_internal, Win64 (out: *mut long double, x: *const long double)


def unpack80(raw):
    """Positive normal binary80 only. Ignore the six ABI padding bytes."""
    significand, exponent = struct.unpack_from('<QH', raw)
    assert 0 < exponent < 0x7fff and significand >> 63
    return significand * Fraction(2) ** (exponent - 16383 - 63)


def interval(rows):
    sample, = [line for line in rows if line.startswith(f'ln\t{INPUT:016x}\t')]
    lower = int(sample.split('\t')[2], 16)
    lo, hi = map(value, [lower, lower + 1])
    assert bits(hi) == lower + 1 and lower & 1
    mid = (Fraction(lo) + Fraction(hi)) / 2
    assert bits(float(mid)) == lower + 1
    # Independent numerical diagnostic. The archived bits remain the historical evidence.
    with localcontext() as ctx:
        ctx.prec = 110
        position = (Decimal(value(INPUT)).ln() - Decimal(lo)) / (Decimal(hi) - Decimal(lo))
        assert Decimal('0.49979') < position < Decimal('0.49980')
        print(f'ln {INPUT:016x}, archived {lower:016x}, adjacent {lower+1:016x}, '
              f'decimal position {position:.18f} ULP')
    return mid


def check_imports(dll, rows):
    # A disassembled import name alone does not identify the code in a live process.
    crt = C.CDLL('msvcrt.dll', winmode=0x0800)
    for name, slot in [('tan', 0x19c21b0), ('log10', 0x19c2128)]:
        entry = dll._handle + ENTRYPOINTS[name]
        opcode, disp = struct.unpack('<2si', C.string_at(entry, 6))
        assert opcode == b'\xff\x25' and entry + 6 + disp == dll._handle + slot
        target = C.c_void_p.from_address(dll._handle + slot).value
        system = getattr(crt, name)
        assert target == C.cast(system, C.c_void_p).value
        system.argtypes, system.restype = (C.c_double,), C.c_double
        thunk = C.CFUNCTYPE(C.c_double, C.c_double)(entry)
        n = changed = 0
        for row in rows:
            if not row.startswith(name + '\t'):
                continue
            _, raw, archived, _ = row.split('\t')
            x = value(int(raw, 16))
            actual = bits(thunk(x))
            assert actual == bits(system(x))
            n += 1
            changed += actual != int(archived, 16)
        assert n > 0
        print(f'{name}: IAT {slot:#x} = MSVCRT, {n} exact results, {changed} vs archive')


def run(original, adapter, mid, rows):
    if (sys.platform != 'win32' or C.sizeof(C.c_void_p) != 8
            or platform.machine().lower() not in ('amd64', 'x86_64')):
        raise SystemExit('DLL execution needs a Windows x64 process')
    if hashlib.sha256(original.read_bytes()).hexdigest() != ORIGINAL_SHA256:
        raise SystemExit('unexpected original image, refusing to call its RVAs')
    dll = C.CDLL(str(original.resolve()), winmode=0x1100)
    fp = C.CDLL(str(adapter.resolve()), winmode=0x1100)
    fp.x87_control_word.argtypes, fp.x87_control_word.restype = (), C.c_uint16
    fp.x87_select.argtypes, fp.x87_select.restype = (C.c_uint16,), C.c_uint16
    outer = C.CFUNCTYPE(C.c_double, C.c_double)(dll._handle + ENTRYPOINTS['ln'])
    kernel = C.CFUNCTYPE(C.c_void_p, C.c_void_p, C.c_void_p)(dll._handle + INTERNAL)
    # INPUT lies in [1, 2). Recover the explicit integer bit and the exact
    # extended argument emitted by fld qword / fstp tbyte at RVA 0x13758e0.
    raw = struct.pack('<QH6x', ((1 << 52) | (INPUT & ((1 << 52)-1))) << 11, 16383)
    assert unpack80(raw) == Fraction(value(INPUT))
    arg, out = C.create_string_buffer(raw, 16), C.create_string_buffer(16)
    before = fp.x87_control_word()
    if before not in (0x027f, 0x037f):
        raise SystemExit(f'unsupported initial control word {before:#06x}')
    try:
        for word in (0x027f, 0x037f):
            assert fp.x87_select(word) == word
            check_imports(dll, rows)
            assert fp.x87_control_word() == word
            assert kernel(out, arg) == C.addressof(out)
            assert fp.x87_control_word() == word
            result = outer(value(INPUT))
            assert fp.x87_control_word() == word
            exact = unpack80(out.raw)
            assert bits(result) == bits(float(exact))
            delta = (exact - mid) * (1 << 67)  # binary80 ULP for this particular ln in [2^-4, 2^-3)
            print(f'x87 {word:#06x} extended={out.raw[:10][::-1].hex()} '
                  f'distance_from_midpoint={delta} extended_ULP f64={bits(result):016x}')
    finally:
        if fp.x87_select(before) != before:
            raise RuntimeError('failed to restore x87 control word')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--original', type=Path)
    parser.add_argument('--x87', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('enable assertions')
    if bool(args.original) != bool(args.x87):
        parser.error('--original and --x87 must be supplied together')
    rows = (REPO / 'fixtures/windows_math_truth.tsv').read_text(encoding='utf-8').splitlines()
    mid = interval(rows)
    if args.original:
        run(args.original, args.x87, mid, rows)


if __name__ == '__main__':
    main()
