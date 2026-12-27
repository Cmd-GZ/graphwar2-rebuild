"""Offline PE/COFF checks. Do not execute either DLL or print private build paths."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import struct
import tomllib

from win_names import PE
from windows_pe_check import PE as Imports

REF = Path(__file__).resolve().parents[2] / ".reference"
WINDOWS = REF / "windows"
CARGO = b"target/x86_64-pc-windows-gnu/release/build/"
RUSTC = rb"/rustc/([0-9a-f]{40})[/\\]library[/\\]([0-9a-z_-]+)[/\\]"
REV = "ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96"
OLD = "129f3b9964af4d4a709d1383930ade12dfe7c081"
TARGET = "2.0.60"
EARLY = "early2026"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def blocks(pe, rows):
    # Each primary COFF record occupies 18 bytes and can be followed by auxiliaries.
    i = 0
    out = []
    for name, value, section, typ, cls in rows:
        off = pe.ptrsym + i * 18
        aux = pe.data[off + 17]
        if section == 1 and name == ".text" and len(out) < 19:
            check((typ, cls, aux) == (0, 3, 1), "section definition")
            (length,) = struct.unpack_from("<I", pe.data, off + 18)
            out.append((value, value + length))
        i += 1 + aux
    check(i == pe.nsym, "COFF table count")
    check(
        len(out) == 19 and all(lo < hi <= pe.sec(".text")["vsize"] for lo, hi in out),
        "initial .text inputs",
    )
    return out


def verify(directory, version, sha, rev, crates, ffi, core, methods, suffix_count, function_count):
    f = directory / ("graphwarrust-" + version + ".dll")
    check(hashlib.sha256(f.read_bytes()).hexdigest() == sha, f"{version}: specimen SHA")
    pe = PE(f)
    b = pe.data
    (off,) = struct.unpack_from("<I", b, 0x3C)
    (ts,) = struct.unpack_from("<I", b, off + 8)
    check(pe.machine == 0x8664 and b[off + 24 : off + 28] == b"\x0b\x02\x02\x29", "PE32+ 2.41")
    print(version, "PE timestamp UTC", datetime.fromtimestamp(ts, timezone.utc), "linker 2.41")
    rd = pe.sec(".rdata")
    data = b[rd["rawptr"] : rd["rawptr"] + rd["vsize"]]
    revisions = Counter((r.decode(), s.decode()) for r, s in re.findall(RUSTC, data))
    check(revisions == Counter({(rev, n): k for n, k in crates.items()}), revisions)
    paths = re.findall(rb"/mnt/[^\x00\s]{1,100}/" + CARGO + rb"(godot-(?:core|ffi))-[\da-f]{16}/out/", data)
    check(
        Counter(paths) == {b"godot-ffi": ffi, b"godot-core": core} and data.count(CARGO) == len(paths),
        "generated files",
    )
    print(
        "compiler",
        rev,
        sum(revisions.values()),
        crates,
        "target/release",
        ffi + core,
        "ffi/core",
        ffi,
        core,
    )
    print(
        "RVA rustc/target/MinGW",
        [
            hex(rd["vaddr"] + data.index(q))
            for q in (b"/rustc/" + rev.encode(), CARGO, b"Mingw-w64 runtime failure:")
        ],
    )
    imports = {(dll.lower(), name): iat for dll, name, iat in Imports(f).imports()}
    seven = "sin cos exp log pow tan log10".split()
    print("msvcrt IAT", {n: hex(imports["msvcrt.dll", n]) for n in seven})
    print("libstdc++-6 __gxx_personality_seh0", hex(imports["libstdc++-6.dll", "__gxx_personality_seh0"]))
    rows = pe.symbols()
    functions = [(n, v, c) for n, v, s, t, c in rows if s == 1 and t == 32]
    check(not any(c == 103 for *_, c in rows), "unexpected .file")
    base = pe.sec(".text")["vaddr"]
    check(base == 4096, "text RVA")
    funcs = {n: v + base for n, v, _ in functions}
    print("body RVAs", {n: hex(funcs[n]) for n in seven[:5] + ["__logl_internal", "__mingw_raise_matherr"]})
    # The name counts include monomorphizations. Adjacent input sections need
    # not correspond one-to-one with source files or compiler codegen units.
    parts = blocks(pe, rows)
    check(all((e + 15) & -16 == n for (_, e), (n, _) in zip(parts[:18], parts[1:19])), "alignment")
    selected = [(n, v, c) for n, v, c in functions if "graphwarrust" in n]
    first, last = parts[2][0], parts[17][1]
    check(
        len(selected) == function_count and all(first <= v < last for _, v, _ in selected),
        "game outside run",
    )
    check(not any(n.startswith("_R") for n, v, c in selected), "v0 in game paths")
    groups = [[(n, v, c) for n, v, c in functions if lo <= v < hi] for lo, hi in parts[:19]]
    check(groups[0][0][0] == "pre_c_init" and groups[1][0][0] == "__gcc_register_frame", "CRT")
    check(len(groups[18]) == 5 and all("rust" in n for n, _, _ in groups[18]), "allocator")
    tags = set()
    counts = []
    for idx, block in enumerate(groups[2:18], 2):
        suff = {m[1] for n, _, _ in block if (m := re.search(r"\.llvm\.(\d+)$", n))}
        check(len(suff) <= 1 and not (tags & suff), ("suffixes", idx))
        tags |= suff
        counts.append(sum("graphwarrust" in n for n, _, _ in block))
    check(len(tags) == suffix_count, tags)
    check(sum(counts) == len(selected), "unassigned game symbols")
    print(
        f"16 text blocks [{first + base:x}, {last + base:x}) game COFF func rows {counts} suffix count {len(tags)}"
    )
    observed = {}
    for key in ("evaluate_token", "evaluate_recursive", "simplify_recursive", "mutate_fine_tune"):
        ((n, v, c),) = [(n, v, c) for n, v, c in selected if n.startswith("_ZN12graphwarrust") and key in n]
        (idx,) = [j for j, (lo, hi) in enumerate(parts[:19]) if lo <= v < hi]
        observed[key] = (base + v, c, idx)
        lo, hi = parts[idx]
        print(
            key,
            hex(v + base),
            "storage",
            c,
            f"block [{lo + base:x}, {hi + base:x})",
            n.partition(".llvm.")[2],
        )
    check(list(observed.values()) == methods, observed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--windows", type=Path, default=WINDOWS, help="directory of both originals")
    parser.add_argument("--rust-manifest", type=Path, help="also compare local 1.96.0 release metadata")
    args = parser.parse_args()
    if args.rust_manifest is not None:
        version = tomllib.loads(args.rust_manifest.read_text(encoding="utf-8"))["pkg"]["rustc"]["version"]
        check(version == f"1.96.0 ({REV[:9]} 2026-05-25)", version)
        print("local toolchain metadata", version)
    verify(
        args.windows,
        TARGET,
        "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8",
        REV,
        dict(core=108, std=131, alloc=93, std_detect=1),
        24,
        4,
        [(0x2CAB0, 3, 3), (0x2CBD0, 2, 3), (0x2CE80, 2, 3), (0x2FBA0, 2, 3)],
        16,
        1760,
    )
    verify(
        args.windows,
        EARLY,
        "05c1830b2449e92b48c036bcbab5213e393c7ec90c817ea44dc3f9cd743a0540",
        OLD,
        dict(core=71, std=88, alloc=90),
        35,
        6,
        [(0x944E0, 2, 7), (0x943E0, 2, 7), (0x94670, 2, 7), (0x971C0, 2, 7)],
        15,
        1932,
    )
    print("PASS two static DLL controls")


if __name__ == "__main__":
    main()
