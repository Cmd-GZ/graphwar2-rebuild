#!/usr/bin/env python3
"""Verify the original Windows fitness tail and empty Normal path fixture.

Run from the repository root, with Windows x64 Python and isolation enabled:
    python -I -X utf8 tools/windows_fitness_probe.py \
        --sample gw2/graphwarrust.dll \
        --fixture fixtures/windows_normal_fitness_truth.json

This preserves the actual native probe used to collect that fixture. It reuses
windows_path_probe.Oracle for evaluator/simplifier/sampler ABI positive controls.
No Godot initialization, Cargo invocation, fixture writes, or DLL patching occurs.

The arithmetic probe enters the ORIGINAL score_function tail at RVA0x1376a7.
Its preceding function prologue (RVA0x136e10, 0x2f bytes) saves nonvolatile GPRs,
XMM6/7/8 and reserves 0xf8 stack bytes. A separate VirtualAlloc bootstrap copies
those position-independent instructions and supplies the tail's live state:
    RBX = context buffer; DWORD [RBX+0x58] = limit
    DWORD [RSP+0x34] = net signed hit count
    QWORD [RSP+0x78] = actual prepared function length V
    QWORD [RSP+0xa0] = output pointer (f64 score, f64 dist, u32 hits, u32 esi)
    ESI = esi accumulator, XMM6 = step, XMM7 = dist
It then jumps to original_base+0x1376a7. The original tail writes the output,
restores the copied prologue's saved registers and returns to ctypes. The entire
score_function entry/shot-result generation is NOT executed by this probe.

The executable bootstrap lives in its own allocation (RW while filled, then RX)
and is released after use; the original DLL code/data is never written.
"""

import argparse
from contextlib import contextmanager
import ctypes as C
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parent
ORIGINAL_SHA256 = "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8"
SCORE_ENTRY_RVA = 0x136E10
SCORE_TAIL_RVA = 0x1376A7
SAVE_PROLOGUE = bytes.fromhex(
    "41 57 41 56 41 55 41 54 56 57 55 53 "
    "48 81 ec f8 00 00 00 "
    "66 44 0f 7f 84 24 e0 00 00 00 "
    "66 0f 29 bc 24 d0 00 00 00 "
    "66 0f 29 b4 24 c0 00 00 00"
)


class ScoreResult(C.Structure):
    _fields_ = [("score", C.c_double), ("dist", C.c_double),
                ("hits", C.c_uint32), ("esi", C.c_uint32)]


def bits(value):
    return struct.unpack("<Q", struct.pack("<d", value))[0]


def load_path_probe():
    sys.dont_write_bytecode = True  # Verification must not create a .pyc either.
    # Explicit sibling path works under Python -I, which omits the script
    # directory from sys.path. It cannot resolve an unrelated installed module.
    source = Path(__file__).resolve().with_name("windows_path_probe.py")
    spec = importlib.util.spec_from_file_location("fitness_path_oracle", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if module.ORIGINAL_SHA256 != ORIGINAL_SHA256:
        raise ValueError("path oracle and fitness oracle use different specimens")
    return module


def bootstrap_bytes(base, inputs):
    # Same initialization as the original inline probe: only the prologue is
    # copied from the DLL; no relative call or RIP-relative operand is relocated.
    code = bytearray(SAVE_PROLOGUE)
    code += bytes.fromhex("48 89 cb")                 # mov rbx,rcx (context)
    code += bytes.fromhex("48 89 54 24 78")           # mov [rsp+0x78],rdx (V)
    code += bytes.fromhex("4c 89 84 24 a0 00 00 00") # mov [rsp+0xa0],r8 (output)
    code += bytes.fromhex("c7 44 24 34") + struct.pack("<i", inputs["net"])
    if inputs["esi"] == 0:
        code += bytes.fromhex("31 f6")               # xor esi,esi
    else:
        code += b"\xbe" + struct.pack("<I", inputs["esi"])
    code += bytes.fromhex("48 b8") + struct.pack("<d", inputs["dist"])
    code += bytes.fromhex("66 48 0f 6e f8")           # movq xmm7,rax (dist)
    code += bytes.fromhex("48 b8") + struct.pack("<d", inputs["step"])
    code += bytes.fromhex("66 48 0f 6e f0")           # movq xmm6,rax (step)
    code += bytes.fromhex("48 b8") + struct.pack("<Q", base + SCORE_TAIL_RVA)
    code += bytes.fromhex("ff e0")                    # jmp original tail
    return bytes(code)


@contextmanager
def native_tail(library, inputs):
    base = library._handle
    if C.string_at(base + SCORE_ENTRY_RVA, len(SAVE_PROLOGUE)) != SAVE_PROLOGUE:
        raise ValueError("original score prologue does not match the recorded ABI")
    code = bootstrap_bytes(base, inputs)
    kernel = C.WinDLL("kernel32", use_last_error=True)
    kernel.VirtualAlloc.argtypes = [C.c_void_p, C.c_size_t, C.c_uint32, C.c_uint32]
    kernel.VirtualAlloc.restype = C.c_void_p
    kernel.VirtualProtect.argtypes = [C.c_void_p, C.c_size_t, C.c_uint32, C.POINTER(C.c_uint32)]
    kernel.VirtualProtect.restype = C.c_int
    kernel.VirtualFree.argtypes = [C.c_void_p, C.c_size_t, C.c_uint32]
    kernel.VirtualFree.restype = C.c_int
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = C.c_void_p
    kernel.FlushInstructionCache.argtypes = [C.c_void_p, C.c_void_p, C.c_size_t]
    kernel.FlushInstructionCache.restype = C.c_int
    memory = kernel.VirtualAlloc(None, len(code), 0x3000, 0x04)  # commit/reserve, RW
    if not memory:
        raise C.WinError(C.get_last_error())
    try:
        C.memmove(memory, code, len(code))
        previous = C.c_uint32()
        if not kernel.VirtualProtect(memory, len(code), 0x20, C.byref(previous)):  # RX
            raise C.WinError(C.get_last_error())
        if not kernel.FlushInstructionCache(kernel.GetCurrentProcess(), memory, len(code)):
            raise C.WinError(C.get_last_error())
        call = C.CFUNCTYPE(None, C.c_void_p, C.c_size_t, C.POINTER(ScoreResult))(memory)
        yield call
    finally:
        if not kernel.VirtualFree(memory, 0, 0x8000):
            raise C.WinError(C.get_last_error())


def call_tail(call, length, limit):
    context = C.create_string_buffer(0x80)
    C.c_uint32.from_buffer(context, 0x58).value = limit
    output = ScoreResult()
    call(C.addressof(context), length, C.byref(output))
    return {"score_bits": "%016x" % bits(output.score),
            "dist_bits": "%016x" % bits(output.dist),
            "hits": output.hits, "esi": output.esi}


def path_hash(points):
    result = 14695981039346656037
    for x, y in points:
        for byte in struct.pack("<QQ", x, y):
            result = ((result ^ byte) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return "%016x" % result


def verify(sample, fixture):
    if sys.platform != "win32" or C.sizeof(C.c_void_p) != 8:
        raise ValueError("the original oracle requires Windows x64 Python")
    digest = hashlib.sha256(sample.read_bytes()).hexdigest()
    if digest != ORIGINAL_SHA256:
        raise ValueError("wrong original SHA256; refusing recorded RVAs: " + digest)
    data = json.loads(fixture.read_text(encoding="utf-8"))
    if data["specimen"]["sha256"] != ORIGINAL_SHA256:
        raise ValueError("fixture does not identify the fixed original SHA256")
    if int(data["native_tail_probe"]["entry_rva"], 16) != SCORE_TAIL_RVA:
        raise ValueError("fixture does not identify the recorded tail RVA")
    print("Sample", sample.resolve())
    print("Fixture", fixture.resolve())
    print("Original SHA256", digest)

    path_probe = load_path_probe()
    oracle = path_probe.Oracle(sample)
    oracle.smoke()
    print("Original evaluator/simplifier/sampler ABI positive controls passed")
    failures = []

    def compare(label, actual, expected):
        if actual != expected:
            failures.append("%s: expected %r, got %r" % (label, expected, actual))

    control = {"net": 0, "dist": 1000000.0, "esi": 0, "step": 0.5}
    with native_tail(oracle.library, control) as call:
        observed = call_tail(call, 1, 25)
        expected = {"score_bits": "c12e8480051eb852", "dist_bits": "412e848000000000",
                    "hits": 0, "esi": 0}
        if observed != expected:
            raise RuntimeError("native-tail ABI positive control failed: %r" % observed)
    print("Original scoring-tail ABI positive control passed")

    tail = data["native_tail_probe"]
    if not tail["cases"]:
        raise ValueError("fixture has no native-tail cases")
    with native_tail(oracle.library, tail["inputs"]) as call:
        for case in tail["cases"]:
            actual = call_tail(call, case["v"], case["limit"])
            for field, value in actual.items():
                compare(case["id"] + "." + field, value, case[field])
            print("TAIL", case["id"], json.dumps(actual, sort_keys=True))

    paths = data["native_empty_normal_paths"]
    config = paths["input"]
    if not paths["cases"] or config["prepared_tags"] != [3, 17] or config["prepared_length"] != 2:
        raise ValueError("fixture must supply the recorded two-token empty Normal cases")
    for case in paths["cases"]:
        label = "empty_normal_y0=%s" % case["y0"]
        tokens = [(3, 0), (17, path_probe.bits(case["y0"]))]
        value, cursor = oracle.eval(tokens, config["x0"], 0.0, 0.0)
        compare(label + ".eval_bits", "%016x" % value, case["eval_bits"])
        compare(label + ".eval_cursor", cursor, case["eval_cursor"])
        points = oracle.path(tokens, config["x0"], case["y0"], config["step"],
                             int(config["flip"]), int(config["ode"]))
        compare(label + ".point_count", len(points), case["point_count"])
        checksum = path_hash(points)
        compare(label + ".fnv1a64_le_points", checksum, case["fnv1a64_le_points"])
        for checkpoint in case["points"]:
            index = checkpoint["index"]
            if not 0 <= index < len(points):
                failures.append(label + ": checkpoint index out of returned path range")
                continue
            x, y = points[index]
            compare(label + ".x[%d]" % index, "%016x" % x, checkpoint["x_bits"])
            compare(label + ".y[%d]" % index, "%016x" % y, checkpoint["y_bits"])
        print("PATH", label, "points=%d fnv1a64=%s" % (len(points), checksum))

    for name in ("score_truth.tsv", "score_truth_synth.tsv"):
        actual = hashlib.sha256((ROOT / "fixtures" / name).read_bytes()).hexdigest()
        compare(name + ".sha256", actual, data["frozen_fixture_scope"][name + "_sha256"])
    print("Frozen score TSV fingerprints checked; no files written")
    for failure in failures:
        print("DIFF", failure, file=sys.stderr)
    print("VERIFY tail_cases=%d path_cases=%d differences=%d" %
          (len(tail["cases"]), len(paths["cases"]), len(failures)))
    print("Scope: original arithmetic tail plus evaluator/sampler; not complete score_function execution")
    return 1 if failures else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sample", type=Path, default=REPO_ROOT / ".reference/windows/graphwarrust-2.0.60.dll",
                        help="fixed-hash original Windows DLL (default: %(default)s)")
    parser.add_argument("--fixture", type=Path, default=ROOT / "fixtures/windows_normal_fitness_truth.json",
                        help="native truth JSON to verify without changing it (default: %(default)s)")
    args = parser.parse_args()
    try:
        return verify(args.sample, args.fixture)
    except (OSError, ValueError, RuntimeError, KeyError, struct.error) as error:
        print("ERROR", error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
