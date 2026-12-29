#!/usr/bin/env python3
"""Compare the seven Normal::sample exp arguments on one x86-64 Windows host.

Only call the SHA-256 pinned original and system CRTs. Supply a locally built
x87 adapter from re/tests/support/windows_x87.rs. The TSV is a measurement,
not an expectation about the machine that recorded any particular game.
"""

import argparse
import ctypes as C
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import re
import sys

if sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from windows_math_probe import ENTRYPOINTS, ORIGINAL_SHA256, bits, value

# Zero-based mutation number, ChaCha word position and f64 input bits.
DRAWS = (
    (14, 219, 0xBFD8C886BB20D35B),
    (34, 477, 0xBFD03B8B9D5D7FFE),
    (60, 796, 0xBFA01E19A686A7AA),
    (65, 864, 0xBFA1C96397B55659),
    (108, 1361, 0xBFDC19B4288433FA),
    (120, 1474, 0xBFB36991B0C7BC1E),
    (125, 1532, 0xC00B6387F6113EBF),
)


# Each adjacent synthetic threshold is derived from a different u64.
TRIALS = (
    (0x1996B6A588DF578E, 0x3FE49FDC3915C1DC),
    (0x1396E6F7C759E800, 0x3FE4A0DC877742B0),
    (0x1396E6F7C753E800, 0x3FE4A0DC877742B1),
    (0x1396E6F7C74DE800, 0x3FE4A0DC877742B2),
)


HEADER = "provider\tcw\trow\tword\tinput\toutput"
CWS = (0x027F, 0x037F)


def measurements(path, expected_sha256=None):
    """Read exactly one matrix. A digest supplied separately binds adjacent returns."""
    data = path.read_bytes()
    digest = sha256(data).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError("measurement SHA-256 mismatch")
    header, *rows = (
        data.decode("ascii").replace("\r\n", "\n").removesuffix("\n").split("\n")
    )
    if header != HEADER:
        raise ValueError("wrong measurement header")
    expected = {
        (p, f"{cw:04x}", str(i), str(w), f"{a:016x}")
        for p in ("original", "ucrtbase", "msvcrt")
        for cw in CWS
        for i, w, a in DRAWS
    }
    results = {}
    for row in rows:
        *fields, val = row.split("\t")
        key = tuple(fields)
        if key not in expected:
            raise ValueError(f"unknown or duplicate measurement {key}")
        expected.remove(key)
        provider, cw, i, _, src = key
        if not re.fullmatch("[0-9a-f]{16}", val):
            raise ValueError(f"invalid output bits for {key}")
        # For x in (-4, 0), apply 1+t < exp(t) at t = +/-x/4.
        # The seven intervals are disjoint, with no CRT rounding assumption.
        t = Fraction(value(int(src, 16))) / 4
        y = int(val, 16)
        if not (1 + t) ** 4 < value(y) < (1 - t) ** -4:
            raise ValueError(f"output outside exp bounds for {key}")
        results[provider, int(cw, 16), int(i)] = y
    if expected:
        raise ValueError(f"missing measurements {sorted(expected)}")
    status = "pinned" if expected_sha256 is not None else "unpinned"
    print("external TSV", digest, len(results), "rows checked", status)
    return results


def measure(path, adapter):
    if sha256(path.read_bytes()).hexdigest() != ORIGINAL_SHA256:
        raise ValueError("expected the 2.0.60 Windows x64 DLL")
    if sys.platform != "win32" or C.sizeof(C.c_void_p) != 8:
        raise OSError("requires Windows x64")
    original = C.CDLL(str(path.resolve()), winmode=0x1100)
    control = C.CDLL(str(adapter.resolve()), winmode=0x1100)
    control.x87_control_word.argtypes = ()
    control.x87_select.argtypes = (C.c_uint16,)
    control.x87_select.restype = control.x87_control_word.restype = C.c_uint16
    # Keep each library loaded until the last observation.
    providers = {
        "original": C.CFUNCTYPE(C.c_double, C.c_double)(
            original._handle + ENTRYPOINTS["exp"]
        )
    }
    for crt in ("ucrtbase", "msvcrt"):
        exp = C.CDLL(crt + ".dll", winmode=0x800).exp
        exp.argtypes = (C.c_double,)
        exp.restype = C.c_double
        providers[crt] = exp

    incoming = control.x87_control_word()
    if incoming not in (0x027F, 0x037F):
        raise ValueError("adapter cannot restore the incoming precision")
    answers = {}
    try:
        for cw in (0x027F, 0x037F, 0x037F, 0x027F):
            if control.x87_select(cw) != cw:
                raise RuntimeError("failed to set x87 precision")
            for row, word, x in DRAWS:
                for name, exp in providers.items():
                    y = bits(exp(value(x)))
                    key = name, f"{cw:04x}", row, word, f"{x:016x}"
                    if control.x87_control_word() != cw:
                        raise RuntimeError(f"control word changed after {key}")
                    if answers.setdefault(key, y) != y:
                        raise ValueError(f"non-repeating result for {key}")
    finally:
        if control.x87_select(incoming) != incoming:
            raise RuntimeError("x87 restore failed")
    if len(answers) != 42:
        raise RuntimeError("incomplete provider matrix")
    return [(*key, f"{y:016x}") for key, y in answers.items()]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--original", type=Path, required=True)
    p.add_argument("--x87", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    rows = measure(args.original, args.x87)
    lines = [HEADER, *("\t".join(map(str, row)) for row in rows)]
    data = ("\n".join(lines) + "\n").encode("ascii")
    with args.out.open("xb") as f:
        f.write(data)
    print("Repeated", len(rows), "measurements, original and two CRT exports")
    print("TSV SHA-256", sha256(data).hexdigest())


if __name__ == "__main__":
    main()
