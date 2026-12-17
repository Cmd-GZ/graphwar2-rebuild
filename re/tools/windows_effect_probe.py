#!/usr/bin/env python3
"""Probe the fixed original Windows EffectData constructor, without Godot.

    python -I -X utf8 tools/windows_effect_probe.py \
        --sample gw2/graphwarrust.dll \
        --fixture fixtures/windows_effect_construction.json

The constructor ABI is derived from its original caller RVA0x126724:
    RCX=sret group56B, XMM1=x f64, XMM2=y f64, R9B=EffectType,
    fifth argument=source_start_tick u32 at entry RSP+0x28.
The group contains Vec(cap,ptr,len), center x/y, source tick, two raw u32s.
Particles have stride48: x/y/vx/vy:f64 at0/8/16/24, start/duration:u32
at32/36, phase:u8 at40. Bytes41..47 are padding and are not hashed.
Original cleanup RVA0x12679b..0x1267b1 frees (ptr,cap*48,8), using the
original __rust_dealloc RVA0x1e3160. The sret storage is ctypes-owned.

First run each original constructor branch unmodified and check sret canaries,
counts, phases and source fields. Then, in THIS process only, temporarily replace
Standard<f64>::sample RVA0x67810 with a 16-byte fixed-return sequence for
U=0.25 and0.75. Preserve/restore the original memory bytes and page protection
in finally; the disk DLL is never written. Check every particle field bitwise
against independently transcribed arithmetic and the original sincos entry.

Default verifies existing fixture data and does not write files. --record adds
measured controlled-input constructor outputs to this NEW effect fixture only,
after every check passes. It cannot target the frozen score TSVs. No Cargo or
Godot engine initialization occurs. This is construction parity for two fixed
random inputs, not a renderer/pixel or original RNG-seed parity claim.
"""

import argparse
from collections import Counter
from contextlib import contextmanager
import ctypes as C
import hashlib
import json
import math
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parent
ORIGINAL_SHA256 = "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8"
RVA = {"constructor": 0xC7400, "sample_f64": 0x67810,
       "dealloc": 0x1E3160, "sincos": 0x13753D0}
GROUP_BYTES = 56
PARTICLE_BYTES = 48
GUARD_BYTES = 32
PI = struct.unpack("<d", bytes.fromhex("18 2d 44 54 fb 21 09 40"))[0]
# Each tuple is (count,phase,start_delay,duration,speed_rule).
GROUPS = {
    0: [(64, 1, 10, 15, "explosion7.5"), (16, 0, 10, 15, "explosion3")],
    1: [(64, 2, 8, 60, "triangular")],
    2: [(96, 4, 20, 30, "spark")],
    3: [(64, 5, 8, 60, "triangular")],
}
RAW_GROUP_FIELDS = {0: (10, 15), 1: (610, 60), 2: (15, 30), 3: (610, 60)}


def bits(value):
    return "%016x" % struct.unpack("<Q", struct.pack("<d", value))[0]


def file_memory(data, rva, length):
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    count = struct.unpack_from("<H", data, pe + 6)[0]
    optional_size = struct.unpack_from("<H", data, pe + 20)[0]
    for index in range(count):
        entry = pe + 24 + optional_size + index * 40
        size, start, raw_size, offset = struct.unpack_from("<IIII", data, entry + 8)
        if start <= rva and rva + length <= start + min(size, raw_size):
            begin = offset + rva - start
            return data[begin:begin + length]
    raise ValueError("recorded RVA is not within initialized PE memory: 0x%x" % rva)


def verify_anchors(data, fixture):
    checked = 0
    def visit(value):
        nonlocal checked
        if isinstance(value, dict):
            if "rva" in value and "bytes" in value:
                expected = bytes.fromhex(value["bytes"])
                rva = int(value["rva"], 16)
                if file_memory(data, rva, len(expected)) != expected:
                    raise ValueError("fixture byte anchor differs at RVA0x%x" % rva)
                checked += 1
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
    visit(fixture)
    table = fixture["constructor_dispatch"]
    raw = bytes.fromhex(table["bytes"])
    start = int(table["table_rva"], 16)
    if file_memory(data, start, len(raw)) != raw:
        raise ValueError("constructor branch-table bytes differ")
    targets = ["0x%x" % (start + offset) for offset in struct.unpack("<4i", raw)]
    if targets != table["targets"]:
        raise ValueError("constructor branch-table targets differ")
    print("Static byte anchors passed:", checked, "plus four-way dispatch table")


def kernel_api():
    kernel = C.WinDLL("kernel32", use_last_error=True)
    kernel.VirtualProtect.argtypes = [C.c_void_p, C.c_size_t, C.c_uint32, C.POINTER(C.c_uint32)]
    kernel.VirtualProtect.restype = C.c_int
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = C.c_void_p
    kernel.FlushInstructionCache.argtypes = [C.c_void_p, C.c_void_p, C.c_size_t]
    kernel.FlushInstructionCache.restype = C.c_int
    return kernel


@contextmanager
def fixed_uniform(library, original_bytes, uniform):
    kernel = kernel_api()
    address = library._handle + RVA["sample_f64"]
    saved = C.string_at(address, 16)
    if saved != original_bytes:
        raise ValueError("loaded sample_f64 bytes do not match the hash-checked disk original")
    replacement = bytes.fromhex("48 b8") + struct.pack("<d", uniform)
    replacement += bytes.fromhex("66 48 0f 6e c0 c3")  # movq xmm0,rax; ret
    assert len(replacement) == 16
    protection = C.c_uint32()
    if not kernel.VirtualProtect(address, 16, 0x40, C.byref(protection)):
        raise C.WinError(C.get_last_error())
    try:
        C.memmove(address, replacement, 16)
        if not kernel.FlushInstructionCache(kernel.GetCurrentProcess(), address, 16):
            raise C.WinError(C.get_last_error())
        yield
    finally:
        C.memmove(address, saved, 16)
        kernel.FlushInstructionCache(kernel.GetCurrentProcess(), address, 16)
        previous = C.c_uint32()
        if not kernel.VirtualProtect(address, 16, protection.value, C.byref(previous)):
            raise C.WinError(C.get_last_error())
        if C.string_at(address, 16) != saved:
            raise RuntimeError("sample_f64 memory was not restored")


class NativeEffects:
    def __init__(self, sample, data):
        self.library = C.CDLL(str(sample.resolve()), winmode=0x1100)
        base = self.library._handle
        for name in ("constructor", "sample_f64", "dealloc", "sincos"):
            expected = file_memory(data, RVA[name], 16)
            if C.string_at(base + RVA[name], 16) != expected:
                raise ValueError("loaded original differs at " + name)
        self.construct_fn = C.CFUNCTYPE(None, C.c_void_p, C.c_double, C.c_double,
                                        C.c_uint8, C.c_uint32)(base + RVA["constructor"])
        self.dealloc = C.CFUNCTYPE(None, C.c_void_p, C.c_size_t, C.c_size_t)(base + RVA["dealloc"])
        self.sincos_fn = C.CFUNCTYPE(None, C.c_double, C.POINTER(C.c_double),
                                     C.POINTER(C.c_double))(base + RVA["sincos"])

    def sincos(self, angle):
        sine, cosine = C.c_double(), C.c_double()
        self.sincos_fn(angle, C.byref(sine), C.byref(cosine))
        return sine.value, cosine.value

    def construct(self, kind, x, y, start):
        storage = (C.c_ubyte * (GUARD_BYTES + GROUP_BYTES + GUARD_BYTES))()
        C.memset(C.addressof(storage), 0xA5, C.sizeof(storage))
        result = C.addressof(storage) + GUARD_BYTES
        self.construct_fn(result, x, y, kind, start)
        prefix = bytes(storage[:GUARD_BYTES])
        suffix = bytes(storage[GUARD_BYTES + GROUP_BYTES:])
        group = C.string_at(result, GROUP_BYTES)
        capacity, pointer, count = struct.unpack_from("<QQQ", group)
        expected_count = sum(entry[0] for entry in GROUPS[kind])
        if not pointer or count != expected_count or not count <= capacity <= 4096:
            raise RuntimeError("unexpected constructor Vec layout/count: %r" % ((capacity, pointer, count),))
        try:
            if prefix != b"\xa5" * GUARD_BYTES or suffix != b"\xa5" * GUARD_BYTES:
                raise RuntimeError("constructor overran the statically derived 56-byte sret")
            particles = []
            for index in range(count):
                raw = C.string_at(pointer + index * PARTICLE_BYTES, PARTICLE_BYTES)
                px, py, vx, vy, tick, duration, phase = struct.unpack_from("<ddddIIB", raw)
                particles.append({"x_bits": bits(px), "y_bits": bits(py),
                                  "vx_bits": bits(vx), "vy_bits": bits(vy),
                                  "start_tick": tick, "duration_ticks": duration, "phase": phase})
            center_x, center_y, source_tick, raw_2c, raw_30 = struct.unpack_from("<ddIII", group, 24)
            return {"particle_count": count, "center_x_bits": bits(center_x),
                    "center_y_bits": bits(center_y), "source_tick": source_tick,
                    "raw_group_2c": raw_2c, "raw_group_30": raw_30,
                    "canaries_intact": True}, particles
        finally:
            # Original consumer cleanup 0x12679b..0x1267b1: cap*16*3, alignment8.
            self.dealloc(pointer, capacity * PARTICLE_BYTES, 8)


def expected_particle(kind, phase, speed_rule, uniform, x, y, start, delay, duration, native):
    angle = (uniform + uniform) * PI
    sine, cosine = native.sincos(angle)
    if speed_rule == "explosion7.5":
        speed = uniform * 7.5
    elif speed_rule == "explosion3":
        speed = uniform * 3.0
    elif speed_rule == "triangular":
        speed = uniform + uniform
        speed *= 0.5
        speed *= 5.0
        speed += 1.0
    else:
        speed = uniform + uniform
        speed += 2.0
    if kind == 2:
        jitter = uniform + (-0.5)
        jitter = jitter + jitter
        jitter *= 0.5
        jitter *= 0.5
        x = jitter + x
        y = jitter + y
    return {"x_bits": bits(x), "y_bits": bits(y), "vx_bits": bits(sine * speed),
            "vy_bits": bits(cosine * speed), "start_tick": (start + delay) & 0xFFFFFFFF,
            "duration_ticks": duration, "phase": phase}


def canonical_hash(particles):
    digest = hashlib.sha256()
    for particle in particles:
        for field in ("x_bits", "y_bits", "vx_bits", "vy_bits"):
            digest.update(struct.pack("<Q", int(particle[field], 16)))
        digest.update(struct.pack("<IIB", particle["start_tick"],
                                  particle["duration_ticks"], particle["phase"]))
    return digest.hexdigest()


def check_group(kind, metadata, particles, x, y, start):
    if metadata["center_x_bits"] != bits(x) or metadata["center_y_bits"] != bits(y):
        raise RuntimeError("constructor group center differs")
    if metadata["source_tick"] != start:
        raise RuntimeError("constructor group source tick differs")
    if (metadata["raw_group_2c"], metadata["raw_group_30"]) != RAW_GROUP_FIELDS[kind]:
        raise RuntimeError("constructor raw group fields differ")
    index = 0
    for count, phase, delay, duration, rule in GROUPS[kind]:
        for particle in particles[index:index + count]:
            expected = {"phase": phase, "duration_ticks": duration,
                        "start_tick": (start + delay) & 0xFFFFFFFF}
            if any(particle[key] != value for key, value in expected.items()):
                raise RuntimeError("constructor particle phase/timing differs")
            coordinates = [struct.unpack("<d", struct.pack("<Q", int(particle[key], 16)))[0]
                           for key in ("x_bits", "y_bits", "vx_bits", "vy_bits")]
            if not all(math.isfinite(value) for value in coordinates):
                raise RuntimeError("constructor produced nonfinite initial particle data")
            if kind != 2 and (particle["x_bits"], particle["y_bits"]) != (bits(x), bits(y)):
                raise RuntimeError("centered particle position differs")
        index += count


def probe(sample, fixture_path, record):
    if sys.platform != "win32" or C.sizeof(C.c_void_p) != 8:
        raise ValueError("original constructor probe requires Windows x64 Python")
    data = sample.read_bytes()
    if hashlib.sha256(data).hexdigest() != ORIGINAL_SHA256:
        raise ValueError("wrong original SHA256; recorded RVAs must not be called")
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    if fixture["specimen"]["sha256"] != ORIGINAL_SHA256:
        raise ValueError("effect fixture does not identify the fixed original SHA256")
    if record and fixture_path.resolve() != (ROOT / "fixtures/windows_effect_construction.json").resolve():
        raise ValueError("--record may update only fixtures/windows_effect_construction.json")
    verify_anchors(data, fixture)
    native = NativeEffects(sample, data)
    sine, cosine = native.sincos(0.0)
    if bits(sine) != bits(0.0) or bits(cosine) != bits(1.0):
        raise RuntimeError("original sincos ABI positive control failed")
    print("Original SHA256", ORIGINAL_SHA256, "sincos ABI positive control passed")
    x, y, start = 1.25, -2.5, 1000
    unmodified = []
    for kind in range(4):
        metadata, particles = native.construct(kind, x, y, start)
        check_group(kind, metadata, particles, x, y, start)
        unmodified.append({"kind": kind, "metadata": metadata,
                           "phase_counts": {str(phase): count for phase, count in
                                            sorted(Counter(p["phase"] for p in particles).items())}})
        print("UNMODIFIED kind=%d count=%d canaries=pass" % (kind, len(particles)))
    controlled = []
    original_sample = file_memory(data, RVA["sample_f64"], 16)
    for uniform in (0.25, 0.75):
        with fixed_uniform(native.library, original_sample, uniform):
            for kind in range(4):
                metadata, particles = native.construct(kind, x, y, start)
                check_group(kind, metadata, particles, x, y, start)
                index, first_by_group = 0, []
                for count, phase, delay, duration, rule in GROUPS[kind]:
                    expected = expected_particle(kind, phase, rule, uniform, x, y, start,
                                                 delay, duration, native)
                    for particle in particles[index:index + count]:
                        if particle != expected:
                            raise RuntimeError("controlled constructor mismatch kind=%d U=%s index=%d expected=%r actual=%r" %
                                               (kind, uniform, index, expected, particle))
                    first_by_group.append({"index": index, "particle": particles[index]})
                    index += count
                row = {"kind": kind, "uniform": uniform, "metadata": metadata,
                       "particles_sha256_without_padding": canonical_hash(particles),
                       "first_particle_per_group": first_by_group}
                controlled.append(row)
                print("CONTROLLED kind=%d U=%s count=%d every_field_bitwise=pass hash=%s" %
                      (kind, uniform, len(particles), row["particles_sha256_without_padding"]))
    if C.string_at(native.library._handle + RVA["sample_f64"], 16) != original_sample:
        raise RuntimeError("original f64 sample bytes were not restored")
    if hashlib.sha256(sample.read_bytes()).hexdigest() != ORIGINAL_SHA256:
        raise RuntimeError("original disk specimen hash changed")
    result = {
        "grade": "observed-native-constructor-execution-with-controlled-random-inputs",
        "input": {"center_x": x, "center_y": y, "source_start_tick": start},
        "sret_canaries": {"before_bytes": GUARD_BYTES, "group_storage_bytes": GROUP_BYTES,
                          "after_bytes": GUARD_BYTES, "fill_hex": "a5"},
        "unmodified_branch_checks": unmodified,
        "controlled_uniform_cases": controlled,
        "hash_encoding": "SHA256 of each particle x,y,vx,vy f64 LE bits, start_tick/duration u32 LE and phase u8; 41 bytes per particle, padding excluded",
        "expected_value_boundary": "Arithmetic is independently transcribed from the recorded instructions. Trigonometric expected values use the original sincos function with a separate ABI-positive-control call. No pixel or original RNG-seed parity is claimed.",
        "sample_f64_memory_restored": True,
        "disk_sha256_after": ORIGINAL_SHA256,
        "reproduce_command": "python -I -X utf8 tools/windows_effect_probe.py --sample gw2/graphwarrust.dll --fixture fixtures/windows_effect_construction.json"
    }
    if record:
        fixture["native_constructor_probe"] = result
        fixture_path.write_text(json.dumps(fixture, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("RECORDED measured constructor output:", fixture_path)
    elif "native_constructor_probe" in fixture:
        if fixture["native_constructor_probe"] != result:
            raise RuntimeError("measured constructor results differ from the recorded fixture")
        print("Recorded native constructor outputs match")
    print("VERIFY original_branches=4 controlled_cases=8 differences=0 memory_restored=true disk_unchanged=true")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sample", type=Path, default=REPO_ROOT / ".reference/windows/graphwarrust-2.0.60.dll")
    parser.add_argument("--fixture", type=Path, default=ROOT / "fixtures/windows_effect_construction.json")
    parser.add_argument("--record", action="store_true", help="record measured outputs in the new effect fixture after all checks pass")
    args = parser.parse_args()
    try:
        return probe(args.sample, args.fixture, args.record)
    except (OSError, ValueError, RuntimeError, KeyError, struct.error) as error:
        print("ERROR", error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
