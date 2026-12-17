#!/usr/bin/env python3
"""Native Windows step_effect truth for explicitly synthetic particle unit records.

    python -I -X utf8 tools/windows_effect_step_probe.py --record
    python -I -X utf8 tools/windows_effect_step_probe.py

No game/replay or renderer claim. The fixed original constructor supplies a Rust
allocation and guarded 56B root; cases explicitly replace its particle records,
source tick and Vec length. Stage one calls only the proven S>=now branch with
no predicate hook. Stages two/three temporarily replace is_obstacle with a leaf
that logs each queried P and returns false/true. No original manager is accessed.
Bytes/protection are restored in finally, the allocation uses original dealloc,
and only the NEW windows_effect_step_truth.json may be recorded.
"""

import argparse
from contextlib import contextmanager
import ctypes as C
import hashlib
import json
from pathlib import Path
import runpy
import struct
import sys

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parent
TRUTH = ROOT / "fixtures/windows_effect_step_truth.json"
STEP_RVA = 0xC7F80
OBSTACLE_RVA = 0x1038D0
HOOK_BYTES = 39  # Full original instructions through RVA0x1038f7.
TRACE_CAPACITY = 512
TRACE_DATA_BYTES = 8 + TRACE_CAPACITY * 16
GUARD = 32
MASK = 0xFFFFFFFF
H = struct.unpack("<d", bytes.fromhex("4f 1b e8 b4 81 4e 5b 3f"))[0]
TICK = struct.unpack("<d", bytes.fromhex("11 11 11 11 11 11 91 3f"))[0]
SUPPORT = runpy.run_path(str(ROOT / "tools/windows_effect_probe.py"))
EXPECTED_SHA256 = SUPPORT["ORIGINAL_SHA256"]
FIELD_NAMES = ("x_bits", "y_bits", "vx_bits", "vy_bits")


def particle(values):
    x, y, vx, vy, tick, duration, phase = values
    return dict(zip(FIELD_NAMES, map(SUPPORT["bits"], (x, y, vx, vy))),
                start_tick=tick, duration_ticks=duration, phase=phase)


def values(record):
    floats = [struct.unpack("<d", struct.pack("<Q", int(record[k], 16)))[0]
              for k in FIELD_NAMES]
    return floats + [record["start_tick"], record["duration_ticks"], record["phase"]]


def encode(record):
    return struct.pack("<ddddIIB", *values(record)) + b"\x5a" * 7


def decode(raw):
    return particle(struct.unpack_from("<ddddIIB", raw))


def transition(p):
    p[6] = 3 if p[6] == 2 else 6
    p[4] = (p[4] + 600) & MASK


def reference_step(records, source, now, delta, obstacle):
    """Independent transcription of the original recorded Windows instructions."""
    lower = max(now - int(min(max(60.0 * delta, 0.0), MASK)), 0)
    results, queries = [], []
    for record in records:
        p = values(record)
        phase = p[6]
        if delta <= 0.0:
            if phase in (2, 5) and p[4] <= lower:
                transition(p)
        elif phase not in (3, 6):
            if phase in (1, 2, 5) and p[4] <= lower:
                if phase in (2, 5):
                    transition(p)
            else:
                acc = 0.0
                free_step = (p[2] * H, p[3] * H)
                while True:
                    if source < now:
                        p[0] = p[2] * H + p[0]
                        p[1] = p[3] * H + p[1]
                        queries.append(struct.pack("<dd", p[0], p[1]))
                        if obstacle:
                            p[2], p[3] = 0.0, 0.0
                    else:
                        p[0] = p[0] + free_step[0]
                        p[1] = p[1] + free_step[1]
                    acc = acc + H
                    remaining = int(min(max((delta - acc) * 60.0, 0.0), MASK))
                    tick = max(now - remaining, 0)
                    if phase in (1, 2, 5) and p[4] <= tick:
                        if phase in (2, 5):
                            transition(p)
                        break
                    if not delta > acc:
                        break
        results.append(particle(p))
    return results, queries


def leaf_hook(trace_address, result):
    # Volatile R10/RAX/XMM0 only; no stack or RCX(manager) access.
    # movabs r10,trace; mov rax,[r10]; shl rax,4; movupd xmm0,[rdx]
    # movupd [r10+rax+8],xmm0; inc qword[r10]; mov al,result; ret
    code = bytes.fromhex("49 ba") + struct.pack("<Q", trace_address)
    code += bytes.fromhex("49 8b 02 48 c1 e0 04 66 0f 10 02 66 41 0f 11 44 02 08 49 ff 02 b0")
    code += bytes((int(result), 0xC3))
    return code + b"\x90" * (HOOK_BYTES - len(code))


@contextmanager
def fixed_obstacle(native, disk_bytes, trace, result, restore_checks):
    kernel = SUPPORT["kernel_api"]()
    address = native.library._handle + OBSTACLE_RVA
    saved = C.string_at(address, HOOK_BYTES)
    if saved != disk_bytes:
        raise RuntimeError("loaded obstacle entry differs before temporary hook")
    replacement = leaf_hook(C.addressof(trace), result)
    protection = C.c_uint32()
    if not kernel.VirtualProtect(address, HOOK_BYTES, 0x40, C.byref(protection)):
        raise C.WinError(C.get_last_error())
    try:
        C.memmove(address, replacement, HOOK_BYTES)
        if not kernel.FlushInstructionCache(kernel.GetCurrentProcess(), address, HOOK_BYTES):
            raise C.WinError(C.get_last_error())
        if C.string_at(address, HOOK_BYTES) != replacement:
            raise RuntimeError("obstacle hook bytes did not install exactly")
        yield
    finally:
        C.memmove(address, saved, HOOK_BYTES)
        flushed = kernel.FlushInstructionCache(kernel.GetCurrentProcess(), address, HOOK_BYTES)
        previous = C.c_uint32()
        restored = kernel.VirtualProtect(address, HOOK_BYTES, protection.value, C.byref(previous))
        if not flushed or not restored:
            raise C.WinError(C.get_last_error())
        if C.string_at(address, HOOK_BYTES) != saved:
            raise RuntimeError("obstacle hook bytes were not restored")
        restore_checks.append({"fixed_result": result, "bytes_restored": True,
                               "page_protection_restored": True})


class GuardedGroup:
    def __init__(self, native):
        self.native = native
        self.storage = (C.c_ubyte * (GUARD + 56 + GUARD))()
        C.memset(C.addressof(self.storage), 0xA5, C.sizeof(self.storage))
        self.root = C.addressof(self.storage) + GUARD
        native.construct_fn(self.root, 1.25, -2.5, 0, 1000)
        self.capacity, self.pointer, self.original_len = struct.unpack("<QQQ", C.string_at(self.root, 24))
        if not self.pointer or not 2 < self.original_len <= self.capacity <= 4096:
            raise RuntimeError("unexpected original constructor allocation")
        self.check_guards()

    def check_guards(self):
        if bytes(self.storage[:GUARD]) != b"\xa5" * GUARD:
            raise RuntimeError("root prefix canary changed")
        if bytes(self.storage[GUARD + 56:]) != b"\xa5" * GUARD:
            raise RuntimeError("root suffix canary changed")

    def run(self, step, source, now, delta, records):
        C.memset(self.pointer, 0xD3, self.capacity * 48)
        for index, record in enumerate(records):
            C.memmove(self.pointer + index * 48, encode(record), 48)
        C.c_uint64.from_address(self.root + 0x10).value = len(records)
        C.c_uint32.from_address(self.root + 0x28).value = source
        root_before = C.string_at(self.root, 56)
        tail_address = self.pointer + len(records) * 48
        tail_before = C.string_at(tail_address, (self.capacity - len(records)) * 48)
        step(self.root, None, now, delta)
        self.check_guards()
        if C.string_at(self.root, 56) != root_before:
            raise RuntimeError("step changed root fields, including explicitly set length/source")
        if C.string_at(tail_address, len(tail_before)) != tail_before:
            raise RuntimeError("step changed the next particle or allocation tail")
        outputs = []
        for index in range(len(records)):
            raw = C.string_at(self.pointer + index * 48, 48)
            if raw[41:] != b"\x5a" * 7:
                raise RuntimeError("step changed particle trailing bytes")
            outputs.append(decode(raw))
        return outputs

    def close(self):
        # Use cached original allocation metadata even if a native check failed.
        self.native.dealloc(self.pointer, self.capacity * 48, 8)


def cases(mode):
    deltas = (("zero", 0.0), ("tick", TICK), ("half_substep", H * 0.5),
              ("late_7ticks", 7.0 / 60.0))
    ticks = (1000, MASK, 0) if mode == "no_obstacle_unhooked" else (1000, MASK)
    for now in ticks:
        source = now if mode == "no_obstacle_unhooked" else now - 7
        for phase in range(7):
            for offset in (-1, 0, 1):
                for delta_name, delta in deltas:
                    name = f"{mode}/now{now}/phase{phase}/T{offset:+d}/{delta_name}"
                    record = particle((1.25, -2.5, 3.125, -1.75,
                                       (now + offset) & MASK, 17, phase))
                    yield name, source, now, delta_name, delta, [record]
    # Two-particle controls directly expose accidental shared accumulator state.
    for phase in (0, 1, 2, 4, 5):
        now = 1000
        source = now + 1 if mode == "no_obstacle_unhooked" else now - 7
        records = [particle((1.25, -2.5, 3.125, -1.75, now + 1, 17, phase)),
                   particle((-3.0, 0.75, -2.25, 4.5, now + 1, 17, phase))]
        yield f"{mode}/two_particle_reset/phase{phase}", source, now, "late_7ticks", 7.0 / 60.0, records


def execute_mode(native, group, step, mode, trace):
    rows = []
    for name, source, now, delta_name, delta, records in cases(mode):
        expected, queries = reference_step(records, source, now, delta,
                                           mode == "normal_fixed_true")
        if len(queries) > TRACE_CAPACITY:
            raise RuntimeError("controlled case exceeds the fixed native trace allocation")
        if trace is not None:
            C.memset(C.addressof(trace), 0, TRACE_DATA_BYTES)
            C.memset(C.addressof(trace) + TRACE_DATA_BYTES, 0xA6, GUARD)
        actual = group.run(step, source, now, delta, records)
        if actual != expected:
            raise RuntimeError(f"native output differs from static transcription: {name}\nexpected={expected}\nactual={actual}")
        observed = None
        if trace is not None:
            count = C.c_uint64.from_buffer(trace).value
            if count != len(queries):
                raise RuntimeError(f"obstacle call count differs: {name}: {count} != {len(queries)}")
            if bytes(trace[TRACE_DATA_BYTES:]) != b"\xa6" * GUARD:
                raise RuntimeError("native predicate trace canary changed")
            raw = bytes(trace[8:8 + count * 16])
            if raw != b"".join(queries):
                raise RuntimeError(f"per-substep obstacle positions differ: {name}")
            observed = {"count": count, "positions_sha256": hashlib.sha256(raw).hexdigest(),
                        "encoding": "ordered x/y f64 LE bits per query,16 bytes each"}
            if count:
                observed["first_position_bits"] = [SUPPORT["bits"](v) for v in struct.unpack("<dd", raw[:16])]
                observed["last_position_bits"] = [SUPPORT["bits"](v) for v in struct.unpack("<dd", raw[-16:])]
        rows.append({"case": name, "source_tick": source, "now": now,
                     "delta_name": delta_name, "delta_f64_bits": SUPPORT["bits"](delta),
                     "explicit_vec_len": len(records), "input_particles": records,
                     "native_output_particles": actual, "native_obstacle_trace": observed,
                     "all_defined_output_fields_match_static_transcription": True,
                     "all_memory_guards_passed": True})
    print(f"PASS mode={mode} cases={len(rows)} every_defined_field_bitwise=true per_step_trace_checked={trace is not None}", flush=True)
    return rows


def probe(args):
    if sys.platform != "win32" or C.sizeof(C.c_void_p) != 8:
        raise ValueError("native step probe requires Windows x64 Python")
    if args.record and args.fixture.resolve() != TRUTH.resolve():
        raise ValueError("--record may update only the NEW fixtures/windows_effect_step_truth.json")
    data = args.sample.read_bytes()
    if hashlib.sha256(data).hexdigest() != EXPECTED_SHA256:
        raise ValueError("original DLL SHA256 differs; no address may be called")
    construction = json.loads((ROOT / "fixtures/windows_effect_construction.json").read_text(encoding="utf-8"))
    SUPPORT["verify_anchors"](data, construction)
    original = SUPPORT["file_memory"](data, OBSTACLE_RVA, HOOK_BYTES)
    native = SUPPORT["NativeEffects"](args.sample, data)
    base = native.library._handle
    if C.string_at(base + STEP_RVA, 16) != SUPPORT["file_memory"](data, STEP_RVA, 16):
        raise ValueError("loaded step entry differs from original disk bytes")
    step = C.CFUNCTYPE(None, C.c_void_p, C.c_void_p, C.c_uint32, C.c_double)(base + STEP_RVA)
    group = GuardedGroup(native)
    restored, rows = [], []
    trace = (C.c_ubyte * (TRACE_DATA_BYTES + GUARD))()
    try:
        # Proven S>=now branch only: never enter a normal path with an unhooked manager.
        rows.extend(execute_mode(native, group, step, "no_obstacle_unhooked", None))
        for fixed in (False, True):
            with fixed_obstacle(native, original, trace, fixed, restored):
                mode = "normal_fixed_true" if fixed else "normal_fixed_false"
                rows.extend(execute_mode(native, group, step, mode, trace))
    finally:
        group.close()
    if C.string_at(base + OBSTACLE_RVA, HOOK_BYTES) != original:
        raise RuntimeError("obstacle function memory differs after all contexts")
    if hashlib.sha256(args.sample.read_bytes()).hexdigest() != EXPECTED_SHA256:
        raise RuntimeError("original disk DLL changed")
    result = {
        "schema": 1,
        "grade": "observed-native-step-execution-on-explicit-synthetic-particle-unit-records",
        "scope": "All7 phases, T=now-1/now/now+1, zero/tick/half-substep/late7ticks deltas, u32 wrap and per-particle accumulator controls; no Godot or game/replay output claim.",
        "specimen": {"repository_relative_path": "gw2/graphwarrust.dll", "sha256": EXPECTED_SHA256,
                     "format": "PE32+ x86-64", "preferred_image_base": "0x180000000"},
        "step_abi": {"entry_rva": "0xc7f80", "parameters": "RCX=root56B*, RDX=manager*, R8D=nowu32, XMM3=deltaf64", "proof": "Original caller0xbfe24..0xbfe46 and0x126729..0x12673f, callee saves0xc7fd2..0xc7fdc; frozen step_appendix."},
        "allocation": {"source": "original EffectData::new(kind0) only supplies the Rust-owned Vec allocation; every tested input is explicitly overwritten synthetic unit data", "center_x_bits": "3ff4000000000000", "center_y_bits": "c004000000000000", "original_raw_group_2c": 10, "original_raw_group_30": 15, "root_bytes": 56, "particle_stride": 48, "root_canary_bytes_each_side": GUARD},
        "memory_checks_after_every_native_step": ["root56 bytes unchanged, including explicitly set length/source", "root prefix/suffix canaries intact", "next particle and entire unused allocation tail unchanged", "trailing7 bytes of each active particle unchanged", "instrumented predicate trace count/positions and trace canary checked in normal modes"],
        "hook": {"rva": "0x1038d0", "bytes": original.hex(" "), "overwritten_bytes": HOOK_BYTES, "original_abi": "RCX=manager*, RDX=&P:f64x2, return bool in AL; original entry reads manager+0x18, body0x10391c/+0x10395d reads P, return0x1039e7", "replacement_assembly": ["movabs r10,TRACE_BUFFER", "mov rax,[r10]", "shl rax,4", "movupd xmm0,[rdx]", "movupd [r10+rax+8],xmm0", "inc qword[r10]", "mov al,FIXED_BOOL", "ret", "nop padding to39 bytes"], "replacement_hex_without_runtime_address": "49 ba <TRACE_BUFFER_u64le> 49 8b 02 48 c1 e0 04 66 0f 10 02 66 41 0f 11 44 02 08 49 ff 02 b0 <FIXED_BOOL> c3 90 90 90 90 90", "register_boundary": "Only volatile RAX/R10/XMM0 and flags are changed. Leaf uses no stack and never accesses manager RCX. Fixed normal calls use this verified hook, not the original manager function.", "trace_capacity_queries": TRACE_CAPACITY, "restoration_checks": restored},
        "stage_order": ["unhooked S>=now positive controls", "temporary predicate false normal path", "temporary predicate true normal path"],
        "case_count": len(rows), "cases": rows,
        "expected_value_boundary": "reference_step is a new independent transcription of the original Windows instruction contract, not src/effect_drawer.rs. Native defined output bits and all instrumented per-substep P positions must match before recording. This does not measure engine geometry, native manager terrain behavior or original RNG replay.",
        "original_obstacle_memory_restored": True, "disk_sha256_after": EXPECTED_SHA256,
        "reproduce_command": "python -I -X utf8 tools/windows_effect_step_probe.py"
    }
    if args.record:
        args.fixture.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("RECORDED new native step fixture:", args.fixture)
    elif args.fixture.exists():
        recorded = json.loads(args.fixture.read_text(encoding="utf-8"))
        if recorded != result:
            raise RuntimeError("native step measurements differ from recorded truth")
        print("PASS recorded native step truth matches")
    else:
        print("PASS no fixture written; use --record to create the new step truth")
    print(f"VERIFY cases={len(rows)} differences=0 memory_restored=true disk_unchanged=true", flush=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sample", type=Path, default=REPO_ROOT / ".reference/windows/graphwarrust-2.0.60.dll")
    parser.add_argument("--fixture", type=Path, default=TRUTH)
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    try:
        return probe(args)
    except (OSError, ValueError, RuntimeError, struct.error) as error:
        print("ERROR", error, file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
