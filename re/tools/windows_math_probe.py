#!/usr/bin/env python3
"""Compare exact Windows math entrypoints and generate a bitwise verified fixture."""
import argparse
import ctypes
import hashlib
import math
from pathlib import Path
import random
import struct
import sys

ORIGINAL_SHA256 = "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8"
# COFF symbols, evaluator calls and kernel disassembly, verified on this hash.
ENTRYPOINTS = {
    "sin": 0x1375FB0, "cos": 0x13752A0, "tan": 0x1374BD0,
    "exp": 0x1375480, "ln": 0x1375890, "log10": 0x1374B78,
    "pow": 0x1375A50,
}
REPO = Path(__file__).resolve().parent.parent
REPO_ROOT = REPO.parent


def bits(number):
    return struct.unpack("<Q", struct.pack("<d", number))[0]


def value(raw):
    return struct.unpack("<d", struct.pack("<Q", raw))[0]


def original_trig_inputs():
    """Keep every one of the original 535 inputs per trigonometric function."""
    inputs = [bits(v) for v in (0.0, -0.0, 2.1337890625, -2.1337890625, 5.0,
                                1e-300, -1e-300, 1e20, -1e20, 1e100, -1e100,
                                1e308, -1e308)]
    inputs += [0x1, 0x8000000000000001, 0x43DFFFFFFFFFFFFF, 0x43E0000000000000,
               0x7FF0000000000000, 0xFFF0000000000000,
               0x7FF8123456789ABC, 0xFFF8123456789ABC,
               0x7FF0123456789ABC, 0xFFF0123456789ABC]
    rng = random.Random(0x475732)
    return inputs + [rng.getrandbits(64) for _ in range(512)]


def unary_inputs(name):
    inputs = original_trig_inputs()
    # Adjacent bit patterns cover domain boundaries, split-kernel transitions,
    # subnormal rounding, the exp overflow/underflow boundaries and known ULP cases.
    centers = [0, 0x0010000000000000, 0x3FF0000000000000, 0x7FEFFFFFFFFFFFFF,
               bits(0.71), bits(1.29), bits(709.782712893384), bits(-745.1332191019411),
               0x3FEFFFFFFFFFFFFF, 0x3FF18E16DD1C4B14, 0x3FEC50D34F9BC062]
    for center in centers:
        for delta in range(-8, 9):
            raw = center + delta
            if 0 <= raw <= 0x7FEFFFFFFFFFFFFF:
                inputs.extend((raw, raw ^ (1 << 63)))
    inputs.extend((0x7FF0000000000001, 0xFFF0000000000001,
                   0x7FFFFFFFFFFFFFFF, 0xFFFFFFFFFFFFFFFF))
    # Every concrete finite discrepancy found in the earlier read-only research.
    inputs.extend((0x3FEFFFFFFFFFFFFF, 0x3FE0000000000001,
                   0x3FF18E16DD1C4B14, 0x1C1DCA28358DF80A,
                   0x3FEC50D34F9BC062, 0x3FF2A59549EC23E0))
    rng = random.Random(0x47573245 if name == "exp" else 0x4757324C)
    inputs += [rng.getrandbits(64) for _ in range(2048)]
    if name == "exp":
        inputs += [bits(rng.uniform(-746.0, 710.0)) for _ in range(2048)]
        inputs += [bits(rng.uniform(-1.0, 1.0)) for _ in range(512)]
    elif name in ("ln", "log10"):
        inputs += [bits(rng.uniform(0.7, 1.3)) for _ in range(2048)]
    return inputs


def pow_inputs():
    bases = [0.0, -0.0, 1.0, -1.0, 2.0, -2.0, 0.5, -0.5,
             1e-300, -1e-300, 1e300, -1e300, math.inf, -math.inf]
    base_bits = [bits(v) for v in bases] + [
        0x1, 0x8000000000000001, 0x000FFFFFFFFFFFFF, 0x0010000000000000,
        0x3FEFFFFFFFFFFFFF, 0x3FF0000000000001, 0x7FEFFFFFFFFFFFFF,
        0x7FF8123456789ABC, 0xFFF8123456789ABC,
        0x7FF0123456789ABC, 0xFFF0123456789ABC,
    ]
    exponents = [0.0, -0.0, 0.5, -0.5, 1.0, -1.0, 2.0, -2.0, 3.0, -3.0,
                 0.25, -0.25, 1.5, -1.5, 100.0, -100.0, 1024.0, -1024.0,
                 2147483647.0, -2147483648.0, 2147483648.0, -2147483649.0,
                 float(1 << 52), float((1 << 52) + 1), float(1 << 53),
                 float(1 << 63), math.inf, -math.inf]
    exponent_bits = [bits(v) for v in exponents] + [
        0x1, 0x8000000000000001,
        0x7FF8123456789ABC, 0xFFF8123456789ABC,
        0x7FF0123456789ABC, 0xFFF0123456789ABC,
    ]
    cases = [(x, y) for x in base_bits for y in exponent_bits]
    cases.extend(((0x401A9D60F605E3D9, 0x40340E7239B0E5B4),
                  (0xBFF00068DB8BAC71, 0x40C3880000000000)))
    for center in (2147483647.0, -2147483648.0, float(1 << 52), float(1 << 53)):
        for exponent in (math.nextafter(center, -math.inf), center,
                         math.nextafter(center, math.inf)):
            for base in (-2.0, -1.0001, -1.0, 0.5, 1.0001, 2.0):
                cases.append((bits(base), bits(exponent)))
    rng = random.Random(0x47573250)
    cases += [(rng.getrandbits(64), rng.getrandbits(64)) for _ in range(2048)]
    cases += [(bits(rng.uniform(0.01, 10.0)), bits(rng.uniform(-100.0, 100.0)))
              for _ in range(2048)]
    cases += [(bits(rng.uniform(-10.0, 10.0)), bits(float(rng.randrange(-200, 201))))
              for _ in range(1024)]
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", type=Path, default=REPO_ROOT / ".reference/windows/graphwarrust-2.0.60.dll")
    parser.add_argument("--candidate", type=Path, help="Compiled tools/windows_math_probe.rs adapter")
    parser.add_argument("--out", type=Path, help="Write truth only after all candidates match bitwise")
    parser.add_argument("--functions", nargs="+", choices=tuple(ENTRYPOINTS),
                        default=list(ENTRYPOINTS), help="Select comparisons; --out requires all functions")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("The original oracle requires Windows x64")
    if args.out and (not args.candidate or set(args.functions) != set(ENTRYPOINTS)):
        parser.error("--out requires a candidate and every implemented function")
    original_path = args.original.resolve()
    digest = hashlib.sha256(original_path.read_bytes()).hexdigest()
    if digest != ORIGINAL_SHA256:
        parser.error("Wrong original DLL hash; recorded RVAs must not be used: " + digest)
    original = ctypes.CDLL(str(original_path), winmode=0x1100)
    candidate = ctypes.CDLL(str(args.candidate.resolve())) if args.candidate else None
    runtime = ctypes.CDLL("ucrtbase.dll")
    read_control = candidate.probe_control_word if candidate else None
    if read_control:
        read_control.argtypes, read_control.restype = [], ctypes.c_uint16
    initial_control = read_control() if read_control else None
    if initial_control is not None:
        print("Caller x87 control word: 0x%04x" % initial_control)
    rows, failures, control_differences = [], [], 0
    for name in args.functions:
        arity = 2 if name == "pow" else 1
        signature = [ctypes.c_double] * arity
        oracle = ctypes.CFUNCTYPE(ctypes.c_double, *signature)(original._handle + ENTRYPOINTS[name])
        control = getattr(runtime, "log" if name == "ln" else name)
        control.argtypes, control.restype = signature, ctypes.c_double
        rebuilt = getattr(candidate, "probe_" + name) if candidate else None
        if rebuilt:
            rebuilt.argtypes, rebuilt.restype = signature, ctypes.c_double
        cases = pow_inputs() if arity == 2 else [(raw,) for raw in unary_inputs(name)]
        start_failures, start_controls = len(failures), control_differences
        for case in cases:
            arguments = tuple(value(raw) for raw in case)
            expected = bits(oracle(*arguments))
            if read_control and read_control() != initial_control:
                raise RuntimeError("Original %s changed the caller's x87 control word" % name)
            rows.append((name, case, expected))
            control_differences += bits(control(*arguments)) != expected
            if rebuilt:
                actual = bits(rebuilt(*arguments))
                if read_control() != initial_control:
                    raise RuntimeError("Candidate %s changed the caller's x87 control word" % name)
                if actual != expected:
                    failures.append((name, case, expected, actual))
        print(name, "comparisons:", len(cases), "candidate differences:", len(failures) - start_failures,
              "UCRT differences:", control_differences - start_controls, flush=True)
    print("Original SHA256", digest)
    print("Original comparisons:", len(rows), "candidate differences:", len(failures),
          "UCRT negative-control differences:", control_differences)
    for name, case, expected, actual in failures[:20]:
        print("DIFF %s inputs=%s expected=%016x actual=%016x" %
              (name, ",".join("%016x" % raw for raw in case), expected, actual))
    if failures:
        return 1
    if args.out:
        with args.out.open("w", encoding="utf-8", newline="\n") as target:
            target.write("# Original Windows graphwarrust.dll SHA256=" + digest + "\n")
            target.write("# Direct COFF entrypoints: " + "; ".join(
                "%s RVA=0x%x" % item for item in ENTRYPOINTS.items()) + "\n")
            target.write("# Caller x87 control word=0x%04x; unchanged after every original/candidate call.\n" % initial_control)
            target.write("# Original 1605 trigonometric comparisons remain included.\n")
            target.write("function\tinput_bits\toutput_bits\texponent_bits\n")
            for name, case, expected in rows:
                exponent = "%016x" % case[1] if len(case) == 2 else "-"
                target.write("%s\t%016x\t%016x\t%s\n" % (name, case[0], expected, exponent))
    return 0


if __name__ == "__main__":
    sys.exit(main())
