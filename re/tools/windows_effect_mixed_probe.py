#!/usr/bin/env python3
"""Verify mixed-uniform original Windows effect construction in isolated workers.

    python -I -X utf8 tools/windows_effect_mixed_probe.py
    python -I -X utf8 tools/windows_effect_mixed_probe.py --record

Only this NEW mixed fixture may be created by --record; default verification
writes nothing, including bytecode. Each effect kind runs in a fresh subprocess.
A SHA-bound 16-byte RIP-indirect jump temporarily routes Standard<f64>::sample
to a Win64 ctypes callback returning U=.25, then [.125,.375,.625,.875] cyclically.
The actual ABI is RCX=distribution (the constructor passes1), RDX=&thread_rng,
XMM0=f64 result; the callback has two integer arguments and preserves Win64
nonvolatile registers through libffi. The jump changes no argument register.
Original bytes, instruction cache and page protection are restored in finally.
No disk DLL patch, game initialization, background game thread, Cargo or Godot.
"""
import sys

sys.dont_write_bytecode = True

import argparse
from contextlib import contextmanager
import ctypes as C
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import subprocess

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parent
FIXTURE = ROOT / "fixtures/windows_effect_mixed_uniform_truth.json"
ORIGINAL_SHA256 = "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8"
CONSTRUCTOR_RANGE = (0xC7400, 0xC7F80)
CONSTRUCTOR_SHA256 = "22570e594d9db823cc344868745105c13d9f6cf18d074511703fcd2674d95ef8"
SAMPLE_BYTES = bytes.fromhex("56 57 48 83 ec 28 48 8b 32 4c 8d 46 10 48 8b 86")
CYCLE = (0.125, 0.375, 0.625, 0.875)
DRAW_COUNTS = (160, 192, 384, 192)
FIXED_HASHES = (
    "ec87c10f4cbbca49cb7cc58f9f23620a34962e43de1398ce2c51c37fa2513707",
    "205b57623365bae1f721fffcac07cedf956489979c6ac7925fe158000f9e797e",
    "2fc4873e89d3c0f509dfe8964d7b7e719969557729870903de09c76de2955ed7",
    "c59ba0e1b168d903e10d31477d9b53eb333dc0e971f4b8286147e7ef4630f7c0",
)


def load_effect_probe():
    spec = importlib.util.spec_from_file_location(
        "windows_effect_probe", ROOT / "tools/windows_effect_probe.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def require_equal(name, actual, expected):
    if actual != expected:
        raise RuntimeError("%s: actual=%r expected=%r" % (name, actual, expected))


def check_specimen(sample, module):
    data = sample.read_bytes()
    require_equal("original SHA256", hashlib.sha256(data).hexdigest(), ORIGINAL_SHA256)
    begin, end = CONSTRUCTOR_RANGE
    require_equal("constructor complete range SHA256", hashlib.sha256(
        module.file_memory(data, begin, end - begin)).hexdigest(), CONSTRUCTOR_SHA256)
    require_equal("sample_f64 entry ABI bytes", module.file_memory(
        data, module.RVA["sample_f64"], len(SAMPLE_BYTES)), SAMPLE_BYTES)
    return data


class MemoryBasicInformation(C.Structure):
    _fields_ = [("base", C.c_void_p), ("allocation_base", C.c_void_p),
                ("allocation_protection", C.c_uint32), ("partition_id", C.c_uint16),
                ("region_size", C.c_size_t), ("state", C.c_uint32),
                ("protection", C.c_uint32), ("type", C.c_uint32)]


def page_protection(kernel, address):
    info = MemoryBasicInformation()
    if kernel.VirtualQuery(address, C.byref(info), C.sizeof(info)) != C.sizeof(info):
        raise C.WinError(C.get_last_error())
    return info.protection


class UniformStream:
    def __init__(self, values):
        self.values = tuple(values)
        self.calls = 0
        self.bad_distribution_arguments = 0
        self.null_rng_arguments = 0

    def sample(self, distribution, rng):
        # Never let a Python exception escape a ctypes callback into native Rust.
        if distribution != 1:
            self.bad_distribution_arguments += 1
        if not rng:
            self.null_rng_arguments += 1
        value = self.values[self.calls % len(self.values)]
        self.calls += 1
        return value


@contextmanager
def hooked_uniforms(native, module, stream):
    kernel = module.kernel_api()
    kernel.VirtualQuery.argtypes = [C.c_void_p, C.POINTER(MemoryBasicInformation), C.c_size_t]
    kernel.VirtualQuery.restype = C.c_size_t
    address = native.library._handle + module.RVA["sample_f64"]
    saved = C.string_at(address, len(SAMPLE_BYTES))
    require_equal("loaded sample entry", saved, SAMPLE_BYTES)
    before = page_protection(kernel, address)
    callback_type = C.CFUNCTYPE(C.c_double, C.c_void_p, C.c_void_p)
    callback = callback_type(stream.sample)
    # FF25 [RIP+0] jumps through the following64-bit address without using RAX or
    # changing RCX/RDX/RSP; the callback returns directly to the original caller.
    patch = bytes.fromhex("ff 25 00 00 00 00")
    patch += struct.pack("<Q", C.cast(callback, C.c_void_p).value) + b"\x90\x90"
    require_equal("hook size", len(patch), len(SAMPLE_BYTES))
    old = C.c_uint32()
    if not kernel.VirtualProtect(address, len(patch), 0x40, C.byref(old)):
        raise C.WinError(C.get_last_error())
    restoration = {"original_page_protection": before}
    try:
        C.memmove(address, patch, len(patch))
        if not kernel.FlushInstructionCache(kernel.GetCurrentProcess(), address, len(patch)):
            raise C.WinError(C.get_last_error())
        yield restoration
    finally:
        try:
            C.memmove(address, saved, len(saved))
            if not kernel.FlushInstructionCache(kernel.GetCurrentProcess(), address, len(saved)):
                raise C.WinError(C.get_last_error())
        finally:
            temporary = C.c_uint32()
            if not kernel.VirtualProtect(address, len(saved), old.value, C.byref(temporary)):
                raise C.WinError(C.get_last_error())
        require_equal("restored sample bytes", C.string_at(address, len(saved)), saved)
        after = page_protection(kernel, address)
        require_equal("restored page protection", after, before)
        restoration.update(sample_bytes_restored=True, instruction_cache_flushed=True,
                           page_protection_restored=True, final_page_protection=after)
        # callback remains strongly referenced until after original entry restoration.


def expected_particles(module, native, kind, values, x, y, start):
    index, particles, first_groups = 0, [], []

    def draw():
        nonlocal index
        result = values[index % len(values)]
        index += 1
        return result

    for count, phase, delay, duration, rule in module.GROUPS[kind]:
        first_index, examples = len(particles), []
        for particle_index in range(count):
            draw_begin = index
            angle_u = draw()
            speed_u = draw()
            angle = (angle_u + angle_u) * module.PI
            sine, cosine = native.sincos(angle)
            draws = [angle_u, speed_u]
            if rule == "explosion7.5":
                speed = speed_u * 7.5
            elif rule == "explosion3":
                speed = speed_u * 3.0
            elif rule == "triangular":
                speed_other = draw()
                draws.append(speed_other)
                speed = speed_u + speed_other
                speed *= 0.5
                speed *= 5.0
                speed += 1.0
            else:
                speed = speed_u + speed_u
                speed += 2.0
            px, py = x, y
            if kind == 2:
                jitter_x_u, jitter_y_u = draw(), draw()
                draws.extend((jitter_x_u, jitter_y_u))
                jitter_x = jitter_x_u + (-0.5)
                jitter_x = jitter_x + jitter_x
                jitter_x *= 0.5
                jitter_x *= 0.5
                jitter_y = jitter_y_u + (-0.5)
                jitter_y = jitter_y + jitter_y
                jitter_y *= 0.5
                jitter_y *= 0.5
                px = jitter_x + x
                py = jitter_y + y
            particle = {"x_bits": module.bits(px), "y_bits": module.bits(py),
                        "vx_bits": module.bits(sine * speed), "vy_bits": module.bits(cosine * speed),
                        "start_tick": (start + delay) & 0xFFFFFFFF,
                        "duration_ticks": duration, "phase": phase}
            particles.append(particle)
            if particle_index < 4:
                examples.append({"particle_index": len(particles) - 1,
                                 "draw_begin": draw_begin, "uniform_draws": draws,
                                 "particle": particle})
        first_groups.append({"first_particle_index": first_index, "count": count,
                             "phase": phase, "first_four_particles": examples})
    return particles, index, first_groups


def worker(sample, kind):
    if sys.platform != "win32" or C.sizeof(C.c_void_p) != 8:
        raise ValueError("native mixed effect workers require Windows x64 Python")
    module = load_effect_probe()
    data = check_specimen(sample, module)
    native = module.NativeEffects(sample, data)
    sine, cosine = native.sincos(0.0)
    require_equal("sincos(0) sin", module.bits(sine), module.bits(0.0))
    require_equal("sincos(0) cos", module.bits(cosine), module.bits(1.0))
    x, y, start = 1.25, -2.5, 1000
    outputs = []
    try:
        # Validate this exact callback/jump bridge against previously frozen
        # constant-U constructor truth before allowing mixed-U construction.
        for label, values in (("fixed_U_0.25_ABI_control", (0.25,)),
                              ("mixed_cycle", CYCLE)):
            stream = UniformStream(values)  # reset cycle and call count for each type/case
            with hooked_uniforms(native, module, stream) as restored:
                metadata, actual = native.construct(kind, x, y, start)
            module.check_group(kind, metadata, actual, x, y, start)
            require_equal(label + " draw calls", stream.calls, DRAW_COUNTS[kind])
            require_equal(label + " distribution ABI", stream.bad_distribution_arguments, 0)
            require_equal(label + " RNG ABI", stream.null_rng_arguments, 0)
            expected, expected_draws, groups = expected_particles(
                module, native, kind, values, x, y, start)
            require_equal(label + " arithmetic consumes expected calls", expected_draws, stream.calls)
            for index, (left, right) in enumerate(zip(actual, expected)):
                require_equal("%s kind%d particle%d all fields bitwise" % (label, kind, index), left, right)
            require_equal(label + " particle count", len(actual), len(expected))
            digest = module.canonical_hash(actual)
            if len(values) == 1:
                require_equal("frozen constant-U canonical hash", digest, FIXED_HASHES[kind])
            outputs.append({"kind": kind, "case": label, "uniform_sequence": list(values),
                            "draw_calls": stream.calls, "metadata": metadata,
                            "particles_sha256_without_padding": digest,
                            "every_particle_field_bitwise": True,
                            "first_particles_per_group": groups,
                            "restoration": restored})
    finally:
        require_equal("worker final sample bytes", C.string_at(
            native.library._handle + module.RVA["sample_f64"], len(SAMPLE_BYTES)), SAMPLE_BYTES)
        require_equal("worker original disk SHA256", hashlib.sha256(sample.read_bytes()).hexdigest(), ORIGINAL_SHA256)
    return {"kind": kind, "sincos_ABI_control": "PASS", "cases": outputs,
            "sample_memory_restored": True, "disk_sha256_after": ORIGINAL_SHA256}


def parent(sample, fixture, record):
    module = load_effect_probe()
    data = check_specimen(sample, module)  # before any worker/native DLL loading
    results = []
    for kind in range(4):
        command = [sys.executable, "-I", "-X", "utf8", str(Path(__file__).resolve()),
                   "--worker", str(kind), "--sample", str(sample.resolve())]
        completed = subprocess.run(command, check=False, capture_output=True,
                                   text=True, encoding="utf-8", timeout=60, cwd=REPO_ROOT)
        if completed.returncode:
            raise RuntimeError("isolated kind%d worker failed exit=%d stdout=%s stderr=%s" %
                               (kind, completed.returncode, completed.stdout[-4000:], completed.stderr[-4000:]))
        result = json.loads(completed.stdout)
        require_equal("worker kind", result["kind"], kind)
        results.append(result)
        print("PASS isolated kind=%d fixed_U=.25 and mixed-cycle count=%d drawcalls=%d canonical=%s" % (
            kind, result["cases"][1]["metadata"]["particle_count"],
            result["cases"][1]["draw_calls"], result["cases"][1]["particles_sha256_without_padding"]), flush=True)
    require_equal("parent disk SHA256 after all workers", hashlib.sha256(sample.read_bytes()).hexdigest(), ORIGINAL_SHA256)
    result = {
        "schema": 1,
        "grade": "observed-original-native-constructors-with-controlled-mixed-uniforms",
        "specimen": {"path": "gw2/graphwarrust.dll", "sha256": ORIGINAL_SHA256,
                     "image_base": "0x180000000", "constructor_rva": "0xc7400",
                     "constructor_range_rva": [hex(v) for v in CONSTRUCTOR_RANGE],
                     "constructor_sha256": CONSTRUCTOR_SHA256,
                     "sample_f64_rva": "0x67810", "sample_original_16_bytes": SAMPLE_BYTES.hex(" ")},
        "input": {"center_x": 1.25, "center_y": -2.5, "source_start_tick": 1000,
                  "mixed_uniform_cycle": list(CYCLE), "reset_cycle_per_kind": True},
        "hook": {"kind": "process-local16-byteRIP-indirect-absolute-jump-to-Win64-ctypes-callback",
                 "patch_encoding": "ff2500000000 + callback_address_u64LE + 9090",
                 "callback_abi": "f64 callback(distribution:void*, rng:void*); RCX=1, RDX=&thread_rng, returnXMM0",
                 "register_boundary": "Jump changes no register; libffi Win64 callback preserves nonvolatile registers. Same-U full-constructor controls precede mixed calls in each isolated process.",
                 "abi_evidence": {"sample_rng_dereference_rva": "0x67816",
                                  "sample_rng_dereference_bytes": "48 8b 32",
                                  "example_call_setup_rva": "0xc7545",
                                  "example_call_setup_bytes": "b9 01 00 00 00 48 89 fa e8 be 02 fa ff"},
                 "restoration": "original entry bytes/cache/page protection in finally; original disk SHA checked in worker finally and parent"},
        "draw_assignment": {"ExplosionEffect": ["angle", "speed"],
                            "DeathEffect": ["angle", "speed_component1", "speed_component2"],
                            "SparkEffect": ["angle", "speed", "jitter_x", "jitter_y"],
                            "AshEffect": ["angle", "speed_component1", "speed_component2"]},
        "expected_draw_calls": list(DRAW_COUNTS),
        "canonical_encoding": "SHA256 of x,y,vx,vy f64 LE bits followed by start_tick,duration u32 LE and phase u8:41 bytes/particle; stride48 padding41..47 excluded",
        "arithmetic_boundary": "Expected arithmetic is transcribed independently by draw position. Trigonometry reuses original sincos after its separate ABI control. Constant-U canonical hashes come from the accepted windows_effect_construction.json probe.",
        "workers": results,
        "disk_sha256_after": ORIGINAL_SHA256,
        "limitations": ["Construction-only controlled-uniform truth, not renderer parity, RNG-seed parity or original process random-state advancement.",
                        "Standard<f64>::sample is bypassed only in each short-lived isolated worker; original RNG algorithm/cursor is not emulated or claimed.",
                        "No Godot/game startup, original background game thread, production implementation, Cargo build or DLL disk patch is performed."],
        "reproduce": "python -I -X utf8 tools/windows_effect_mixed_probe.py"
    }
    if record:
        if fixture.resolve() != FIXTURE.resolve():
            raise ValueError("--record can only create fixtures/windows_effect_mixed_uniform_truth.json")
        with fixture.open("x", encoding="utf-8", newline="\n") as target:
            target.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        print("RECORDED", fixture)
    else:
        expected = json.loads(fixture.read_text(encoding="utf-8"))
        require_equal("recorded mixed native truth", result, expected)
    print("VERIFY isolated_workers=4 fixed_controls=4 mixed_cases=4 every_particle_bitwise=PASS drawcalls=160/192/384/192 memory/protection_restored=true disk_unchanged=true")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sample", type=Path, default=REPO_ROOT / ".reference/windows/graphwarrust-2.0.60.dll")
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--record", action="store_true", help="create only the new mixed-uniform fixture after all checks pass")
    parser.add_argument("--worker", type=int, choices=range(4), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker is not None:
        print(json.dumps(worker(args.sample, args.worker), ensure_ascii=False))
        return 0
    return parent(args.sample, args.fixture, args.record)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, KeyError, struct.error, subprocess.TimeoutExpired) as error:
        print("FAIL " + str(error), file=sys.stderr)
        sys.exit(1)
