#!/usr/bin/env python3
"""Direct Windows 2.0.60 sampler/evaluator/simplifier oracle and bitwise comparator.

Run with Python -I. No Godot, production exports, Cargo build, or old-fixture edits.
The fixed addresses below apply ONLY to ORIGINAL_SHA256. All are Windows RVAs;
COFF section-1 values need .text RVA 0x1000 added, not a Linux image adjustment.

Observed ABI in objdump -d -C -Mintel, image base 0x180000000:
* evaluate_recursive 0x2cbd0: RCX=&Vec<Token>, XMM1=x, XMM2=y, XMM3=dy,
  fifth argument=&index at entry RSP+0x28; returns f64 in XMM0.
* evaluate 0x2f4f0: same first four arguments, supplies its own zero index.
* simplify_recursive 0x2ce80: RCX=sret Vec*, RDX=borrowed Vec*, R8=&index.
  0x2ce9c..0x2cf4f establishes cap@0/ptr@8/len@16. Tokens are tag:u64,
  value bits:u64 at 0/8, stride16 (0x2cec7..0x2ced6).
* GraphwarShotCalculator::calculate_function 0x11d000 is the sampler:
  RCX=sret Vec*, XMM1=x0, XMM2=y0, R9=borrowed Vec<Token>*, followed by
  flip:u8, step:f64, ode:u8 at entry RSP+0x28/+0x30/+0x38.
  Original caller 0x11db29..0x11db59 independently confirms these positions.
  0x11d58b..0x11d599 returns cap/ptr/len; points are two f64, stride16.
* MathFunction::new 0x2ead0 consumes an owned String. Use __rust_alloc
  0x1e3150 for the input buffer (alignment 1); ownership transfers to the DLL.
* __rust_dealloc 0x1e3160: RCX=ptr,RDX=size,R8=align. Both original routines
  free their temporary Vec with (ptr,cap*16,8), e.g.0x11d617..0x11d626.
* GraphwarPathCalculator::calculate_paths 0x4d490 requires a module container;
  it is NOT this sampler. No MathFunction::calculate COFF symbol was found.

--report records full original/candidate bits and differences, including failed
comparisons. --out-dir creates NEW Windows fixtures only if every selected row
matches a supplied candidate. Existing Linux fixtures are only input/control.
--check-fields compares the candidate in the current process, including
every cursor and CONST bit. Unit variants must export zero. Print all raw
mismatch counts and separately report historical Windows outputs that differ
on this machine. --out-dir still requires a full unmodified byte match.
"""
import argparse
import ctypes as C
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parent
ORIGINAL_SHA256 = "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8"
RVA = {"evaluate_recursive": 0x2CBD0, "evaluate": 0x2F4F0,
       "simplify_recursive": 0x2CE80, "sample": 0x11D000,
       "dealloc": 0x1E3160, "calculate_paths": 0x4D490}


class Token(C.Structure):
    _fields_ = [("tag", C.c_uint64), ("bits", C.c_uint64)]


class Vec(C.Structure):
    _fields_ = [("cap", C.c_size_t), ("ptr", C.c_void_p), ("len", C.c_size_t)]


def bits(number):
    return struct.unpack("<Q", struct.pack("<d", number))[0]


def number(raw):
    return struct.unpack("<d", struct.pack("<Q", raw))[0]


def parse_tokens(text):
    if not text or text == "-":
        return []
    pairs = [part.split(":") for part in re.split("[;,]", text)]
    result = [(int(tag), int(raw, 16)) for tag, raw in pairs]
    if any(tag < 0 or tag > 19 for tag, _ in result):
        raise ValueError("fixture contains an invalid Function discriminant")
    return result


def exported_tokens(result):
    """The Rust adapter exports zero for every unit variant; retain every CONST bit."""
    end, tokens = result
    if any(not 0 <= tag < 20 for tag, _ in tokens):
        raise ValueError("invalid simplify token discriminant")
    return end, [(tag, bits if tag == 17 else 0) for tag, bits in tokens]


# Hash only the input columns, without comments, using UTF-8 and LF.
# Archived output bits can differ by machine. Preserve that distinction.
INPUTS = {
    "eval": (5, 70, "51438ddcc3cb2832aa892535d4c62147f8d6040fdb764b544e8dbbf8758487cc"),
    "simplify_truth": (5, 104, "55f94be020b686478cb7dd10aee117123324439ed9053bfe57fef17339923f61"),
    "path": (7, 224, "e9bb284bad0a4f4b49ddbdf85aa54dc60513d3ba60553d08baa77380ac38d983"),
}


def fixture_lines(name):
    lines = (ROOT / "fixtures" / (name + ".tsv")).read_text(encoding="utf-8").splitlines()
    columns, count, expected = INPUTS[name]
    data = [line for line in lines if line and not line.startswith("#")]
    digest = hashlib.sha256()
    for line in data:
        digest.update(("\t".join(line.split("\t", columns)[:columns]) + "\n").encode("utf-8"))
    if len(data) != count or digest.hexdigest() != expected:
        raise ValueError(f"{name} input corpus changed or incomplete")
    return lines


def check_cursor(oracle, candidate):
    # All 70 archived expressions consume the entire buffer. Leave Y unread.
    tokens = [(5, 0), (2, 0), (1, 0)]
    for label, image in (("original", oracle), ("candidate", candidate)):
        if image.eval(tokens, -0.0, 7.5, -3.0) != (bits(3.0), 2):
            raise RuntimeError(f"{label} trailing-token cursor control failed")


def archived_differences(name, rows, columns):
    """Keep native Windows output drift separate from a same-process replay (C-12)."""
    archived = (ROOT / "fixtures" / name).read_text(encoding="utf-8").splitlines()
    different = []
    for i, (old, new) in enumerate(zip(archived, rows, strict=True)):
        a, b = old.split("\t"), new.split("\t")
        # 99356b2 corrected the caption only. The token for negation is 5.
        if name == "windows_eval.tsv" and a[0] == "abs" and a[1].startswith("5:") and b[0] == "neg":
            a[0] = "neg"
        if a[:columns] != b[:columns]:
            raise ValueError(f"{name} input changed at row {i}")
        if a[columns:] != b[columns:]:
            different.append(i)
    return different


def token_array(tokens):
    return (Token * max(1, len(tokens)))(*[Token(*token) for token in tokens])


class Oracle:
    def __init__(self, path):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != ORIGINAL_SHA256:
            raise ValueError("wrong original SHA256; refusing recorded RVAs: " + digest)
        if sys.platform != "win32" or C.sizeof(C.c_void_p) != 8:
            raise ValueError("original oracle requires Windows x64")
        self.library = C.CDLL(str(path.resolve()), winmode=0x1100)
        base = self.library._handle
        self.recursive = C.CFUNCTYPE(C.c_double, C.POINTER(Vec), C.c_double,
            C.c_double, C.c_double, C.POINTER(C.c_size_t))(base + RVA["evaluate_recursive"])
        self.evaluate = C.CFUNCTYPE(C.c_double, C.POINTER(Vec), C.c_double,
            C.c_double, C.c_double)(base + RVA["evaluate"])
        self.simplify_fn = C.CFUNCTYPE(None, C.POINTER(Vec), C.POINTER(Vec),
            C.POINTER(C.c_size_t))(base + RVA["simplify_recursive"])
        self.sample_fn = C.CFUNCTYPE(None, C.POINTER(Vec), C.c_double, C.c_double,
            C.POINTER(Vec), C.c_uint8, C.c_double, C.c_uint8)(base + RVA["sample"])
        self.dealloc = C.CFUNCTYPE(None, C.c_void_p, C.c_size_t, C.c_size_t)(base + RVA["dealloc"])

        self.allocate = C.CFUNCTYPE(C.c_void_p, C.c_size_t, C.c_size_t)(base + 0x1e3150)
        self.new = C.CFUNCTYPE(C.c_void_p, C.POINTER(Vec), C.POINTER(Vec))(base + 0x2ead0)

    def parse_owned(self, text):
        """Return a DLL-owned token Vec. The caller must take or free it."""
        raw = text.encode("utf-8")
        n = len(raw)
        p = self.allocate(n, 1) if n else 1  # empty String uses NonNull::dangling()
        if not p:
            raise MemoryError("original string allocation failed")
        if n:
            C.memmove(p, raw, n)
        out = Vec()
        if self.new(C.byref(out), C.byref(Vec(n, p, n))) != C.addressof(out):
            raise RuntimeError("unexpected MathFunction return pointer")
        return out

    def parse(self, text):
        return self._take(self.parse_owned(text))

    def _input(self, tokens):
        storage = token_array(tokens)
        return storage, Vec(len(tokens), C.addressof(storage), len(tokens))

    def _take(self, output):
        if output.len > output.cap or output.cap > 1_000_000 or (output.cap and not output.ptr):
            raise RuntimeError("original returned an invalid Vec; aborting before dereference/free")
        try:
            data = C.cast(output.ptr, C.POINTER(Token))
            return [(data[i].tag, data[i].bits) for i in range(output.len)]
        finally:
            if output.cap:
                self.dealloc(output.ptr, output.cap * 16, 8)

    def eval(self, tokens, x, y, dy):
        storage, source = self._input(tokens)
        index = C.c_size_t(0)
        recursive = bits(self.recursive(C.byref(source), x, y, dy, C.byref(index)))
        wrapper = bits(self.evaluate(C.byref(source), x, y, dy))
        if recursive != wrapper:
            raise RuntimeError("evaluate wrapper and recursive ABI positive control disagree")
        return recursive, index.value

    def simplify(self, tokens, index):
        storage, source = self._input(tokens)
        cursor, output = C.c_size_t(index), Vec()
        self.simplify_fn(C.byref(output), C.byref(source), C.byref(cursor))
        return cursor.value, self._take(output)

    def path(self, tokens, x, y, step, flip, ode):
        storage, source = self._input(tokens)
        output = Vec()
        self.sample_fn(C.byref(output), x, y, C.byref(source), flip, step, ode)
        return self._take(output)  # Pair fields are x/y bits, not token discriminants.

    def smoke(self):
        if self.eval([(0, 0)], 1.25, 2.0, 3.0) != (bits(1.25), 1):
            raise RuntimeError("evaluate VAR_X positive control failed")
        if self.simplify([(3, 0), (17, bits(2.0)), (17, bits(3.0))], 0) != (3, [(17, bits(5.0))]):
            raise RuntimeError("simplify ADD(2,3) positive control failed")
        points = self.path([(17, 0)], 0.0, 0.0, 0.25, 0, 0)
        if len(points) != 101 or points[:2] != [(0, 0), (0x3FCFE00000000000, 0)]:
            raise RuntimeError("constant-path ABI/count/point positive control failed")


class Candidate:
    def __init__(self, path):
        self.sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
        self.library = C.CDLL(str(path.resolve()))
        self.sample = self.library.probe_path
        self.sample.argtypes = [C.POINTER(Token), C.c_size_t, C.c_double, C.c_double,
            C.c_double, C.c_uint8, C.c_uint8, C.POINTER(C.c_uint64), C.c_size_t]
        self.sample.restype = C.c_int64
        self.fold = self.library.probe_simplify
        self.fold.argtypes = [C.POINTER(Token), C.c_size_t, C.POINTER(C.c_size_t),
            C.POINTER(Token), C.c_size_t]
        self.fold.restype = C.c_int64
        self.evaluate = self.library.probe_eval
        self.evaluate.argtypes = [C.POINTER(Token), C.c_size_t, C.c_double, C.c_double, C.c_double]
        self.evaluate.restype = C.c_uint64
        self.recursive = self.library.probe_eval_cursor
        self.recursive.argtypes = [*self.evaluate.argtypes, C.POINTER(C.c_size_t)]
        self.recursive.restype = C.c_uint64

    def path(self, tokens, x, y, step, flip, ode):
        storage, output = token_array(tokens), (C.c_uint64 * 40002)()
        count = self.sample(storage, len(tokens), x, y, step, flip, ode, output, 20001)
        if count < 0 or count > 20001:
            raise RuntimeError("candidate path failed or exceeded output capacity: %d" % count)
        return [(output[i * 2], output[i * 2 + 1]) for i in range(count)]

    def simplify(self, tokens, index):
        storage, output = token_array(tokens), (Token * (len(tokens) + 1))()
        cursor = C.c_size_t(index)
        count = self.fold(storage, len(tokens), C.byref(cursor), output, len(output))
        if count < 0 or count > len(output):
            raise RuntimeError("candidate simplify failed: %d" % count)
        return cursor.value, [(output[i].tag, output[i].bits) for i in range(count)]

    def eval(self, tokens, x, y, dy):
        storage = token_array(tokens)
        cursor = C.c_size_t()
        recursive = self.recursive(storage, len(tokens), x, y, dy, C.byref(cursor))
        wrapper = self.evaluate(storage, len(tokens), x, y, dy)
        if recursive != wrapper:
            raise RuntimeError("candidate evaluate wrapper and recursive result disagree")
        return recursive, cursor.value


def cargo_search_paths(rlib):
    """Replay Cargo's target/host split and native search paths for a local build."""
    profile = next(parent for parent in rlib.resolve().parents if parent.name in ("release", "debug"))
    yield "dependency=" + str(profile / "deps")
    if profile.parent.name.startswith("x86_64-pc-windows-"):
        host_deps = profile.parent.parent / profile.name / "deps"
        if host_deps.is_dir():
            yield "dependency=" + str(host_deps)
    # For example windows_x86_64_gnu emits a path into CARGO_HOME, outside
    # profile/build. The user's cargo home and registry name need not be defaults.
    seen = set()
    for output in sorted((profile / "build").glob("*/output")):
        for line in output.read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.fullmatch(r"cargo:{1,2}rustc-link-search=native=(.+)", line)
            if match:
                directory = Path(match[1])
                if directory.is_absolute() and directory.is_dir() and directory not in seen:
                    seen.add(directory)
                    yield "native=" + str(directory)


def build_adapter(rlib, output, rustc, linker=None):
    """Link only the tiny adapter to an existing crate; no Cargo invocation."""
    command = [str(rustc), "--edition=2021", "--crate-type=cdylib", "-C", "opt-level=3",
        "-C", "target-feature=+crt-static", str(ROOT / "tools/windows_path_probe.rs"),
        "--extern", "gw2_rebuild=" + str(rlib.resolve())]
    if linker:
        command += ["-C", "linker=" + linker]
    for search_path in cargo_search_paths(rlib):
        command += ["-L", search_path]
    command += ["-o", str(output.resolve())]
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(command, check=True, cwd=REPO_ROOT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", type=Path, default=REPO_ROOT / ".reference/windows/graphwarrust-2.0.60.dll")
    parser.add_argument("--candidate", type=Path, help="compiled isolated windows_path_probe.rs DLL")
    parser.add_argument("--build-from", type=Path, nargs="?", const=REPO_ROOT / "target/release/libgw2_rebuild.rlib",
                        help="link adapter using existing production rlib; defaults to target/release/libgw2_rebuild.rlib")
    parser.add_argument("--rustc", type=Path, default=Path.home() / ".cargo/bin/rustc.exe")
    parser.add_argument("--linker", help="rustc linker for --build-from, e.g. rust-lld.exe with portable Rust")
    parser.add_argument("--report", type=Path, help="full bits/report JSON, including discrepancies")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--out-dir", type=Path, help="new Windows fixtures; requires a fully matching candidate")
    mode.add_argument("--check-fields", action="store_true",
                      help="check the current DLL against typed adapter output and report archived drift separately")
    args = parser.parse_args()
    if args.check_fields and not args.candidate:
        parser.error("--check-fields requires --candidate")
    if args.out_dir and not args.candidate:
        parser.error("--out-dir requires --candidate")
    if args.build_from and not args.candidate:
        parser.error("--build-from requires --candidate output path")
    if args.linker and not args.build_from:
        parser.error("--linker requires --build-from")
    # Verify the oracle before compilation or any DLL entrypoint can run.
    oracle = Oracle(args.original)
    oracle.smoke()
    print("Original SHA256", ORIGINAL_SHA256, "ABI positive controls passed", flush=True)
    if args.build_from:
        build_adapter(args.build_from, args.candidate, args.rustc, args.linker)
    candidate = Candidate(args.candidate) if args.candidate else None
    if candidate:
        check_cursor(oracle, candidate)
    rows, output_eval, output_path, output_simplify = [], [], [], []
    counts = {kind: {"rows": 0, "linux_differences": 0, "candidate_differences": 0}
              for kind in ("eval", "simplify", "path")}

    field_differences = []
    inactive_differences = []

    def record(kind, identity, inputs, original, linux, actual, *, cursors=None):
        stat = counts[kind]
        stat["rows"] += 1
        stat["linux_differences"] += original != linux
        mismatch = candidate is not None and (original != actual or (cursors is not None and cursors[0] != cursors[1]))
        stat["candidate_differences"] += mismatch
        rows.append(dict(kind=kind, id=identity, inputs=inputs, original=original,
                         linux=linux, candidate=actual))
        if cursors is not None:
            rows[-1].update(original_cursor=cursors[0], candidate_cursor=cursors[1])
        if mismatch and stat["candidate_differences"] <= 3:
            if kind == "path":
                first = next(((i, axis, "%016x" % left, "%016x" % right)
                    for i, (p, q) in enumerate(zip(original, actual))
                    for axis, (left, right) in enumerate(zip(p, q)) if left != right), None)
                print("DIFF", kind, identity, "point counts", len(original), len(actual),
                      "first coordinate (point,axis,original,candidate)", first, flush=True)
            else:
                print("DIFF", kind, identity, "original", str(original)[:180],
                      "candidate", str(actual)[:180], "cursors", cursors, flush=True)

    for line in fixture_lines("eval"):
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        tokens = parse_tokens(parts[1])
        arguments = [number(int(v, 16)) for v in parts[2:5]]
        original, consumed = oracle.eval(tokens, *arguments)
        actual, end = candidate.eval(tokens, *arguments) if candidate else (None, None)
        record("eval", parts[0], parts[:5] + [consumed], original, int(parts[5], 16), actual,
               cursors=(consumed, end))
        output_eval.append("\t".join(parts[:5] + ["%016x" % original]))

    for line in fixture_lines("simplify_truth"):
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        tokens, index = parse_tokens(parts[4]), int(parts[3])
        original = oracle.simplify(tokens, index)
        actual = candidate.simplify(tokens, index) if candidate else None
        linux = (int(parts[5]), parse_tokens(parts[6]))
        record("simplify", parts[0], parts[:5], original, linux, actual)
        if candidate:
            if exported_tokens(original) != actual:
                field_differences.append(parts[0])
            elif original != actual:
                inactive_differences.append(parts[0])
        # Preserve all nine baseline columns, including notes/shape/import annotations.
        # These annotation columns are retained input metadata, not fresh Windows tracing.
        parts[5] = str(original[0])
        parts[6] = ",".join("%d:0x%016x" % tuple(token) for token in original[1])
        output_simplify.append("\t".join(parts))

    for row, line in enumerate(fixture_lines("path"), 1):
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        tokens = parse_tokens(parts[6])
        arguments = [number(int(v, 16)) for v in parts[3:6]] + [int(parts[1]), int(parts[2])]
        original = oracle.path(tokens, *arguments)
        actual = candidate.path(tokens, *arguments) if candidate else None
        linux = [] if parts[8] == "-" else [tuple(int(v, 16) for v in point.split(",")) for point in parts[8].split(";")]
        record("path", "%d:%s/flip%s/ode%s" % (row, *parts[:3]), parts[:7], original, linux, actual)
        encoded = ";".join("%016x,%016x" % point for point in original)
        output_path.append("\t".join(parts[:7] + [str(len(original)), encoded or "-"]))

    files = (("windows_eval.tsv", output_eval), ("windows_simplify_truth.tsv", output_simplify),
             ("windows_path.tsv", output_path))
    report = dict(original_sha256=ORIGINAL_SHA256,
                  simplify_adapter_differences=field_differences,
                  simplify_inactive_only=inactive_differences,
                  candidate_sha256=candidate.sha256 if candidate else None,
                  candidate_compared=candidate is not None, rvas=RVA, counts=counts, cases=rows)
    if args.check_fields:
        report["archived_vs_runtime"] = {
            name: archived_differences(name, lines, cols)
            for (name, lines), cols in zip(files, (5, 5, 7), strict=True)
        }
        print("archived vs runtime DLL, differing zero-based rows", report["archived_vs_runtime"])
    print(json.dumps(counts, indent=2), flush=True)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    differences = sum(stat["candidate_differences"] for stat in counts.values())
    if args.check_fields:
        print("simplify adapter differences", field_differences,
              "raw inactive-only differences", inactive_differences)
        return int(bool(field_differences or counts["eval"]["candidate_differences"]
                        or counts["path"]["candidate_differences"]))
    if args.out_dir:
        if differences:
            print("No Windows fixture written: candidate discrepancies remain", file=sys.stderr)
            return 1
        expected_counts = {"eval": 70, "simplify": 104, "path": 224}
        if {kind: stat["rows"] for kind, stat in counts.items()} != expected_counts:
            raise ValueError("input corpus changed; refusing to generate incomplete Windows fixtures")
        args.out_dir.mkdir(parents=True, exist_ok=True)
        if any((args.out_dir / filename).exists() for filename, _ in files):
            raise FileExistsError("Windows fixtures already exist; refusing to overwrite them")
        # The eval/path consumers do not accept comments. Provenance/ABI is in this
        # tool and the optional JSON report; all original columns/order are kept.
        for filename, lines in files:
            with (args.out_dir / filename).open("x", encoding="utf-8", newline="\n") as target:
                target.write("\n".join(lines) + "\n")
        print("Wrote Windows fixtures from", ORIGINAL_SHA256, "candidate", candidate.sha256)
    if candidate is None:
        print("Original truth collected only; no candidate pass is claimed.")
    return 1 if differences else 0


if __name__ == "__main__":
    sys.exit(main())
