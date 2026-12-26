#!/usr/bin/env python3
"""Build and statically verify three standalone Windows x64 scalar math probes.

Use rustc with x86_64-pc-windows-gnu std and llvm-mingw UCRT (tested with
20240917) on PATH. Build with --out NEW_DIR, or add --check to re-read existing
unstripped EXEs with Python alone. No Windows code runs during static checks.

On Windows, run each probe_*.exe [--all-diffs] in a directory containing
.reference/windows/graphwarrust-2.0.60.dll and the three trusted vendor DLLs
beside it. Both x87 settings run. Exit 0 requires differences under each
setting for the UCRT negative control, zero differences for os_ex and slice.
Exit 1 means a failed numerical expectation, 2 a usage or validation error.
The archived 027f results are for drift reporting only.

On Linux, --players RUST_MINGW_TAR_XZ also makes five complete no-video
DLLs from a clean HEAD export (x86_64-pc-windows-gnu). Needs offline
Cargo sources, rust-lld and the portable rust-mingw archive. Does not
install the runtime. Use windows_player_math.py for each DLL on Windows.
"""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import struct
import sys
import tarfile
import subprocess
import tempfile

import win_names
import windows_pe_check as pe
from windows_math_probe import ENTRYPOINTS

SOURCE = Path(__file__).resolve().with_suffix(".rs")
FIXTURE_HASH = "62a533bf802691fdecdadbd5eaab72b4a040c3571248dc97d7500a66879e514b"
LINKER = "x86_64-w64-mingw32-gcc"
VARIANTS = ("ucrt", "os_ex", "slice")
LOCAL = ("cos", "sin", "exp", "log", "pow")
HELPERS = {"__sinl_internal": 62, "__cosl_internal": 48, "__logl_internal": 65,
           "log2l": 92, "exp2l": 104, "c0": 10, "c1": 10}


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def inspect(image, tag, fixture):
    coff = win_names.PE(image.path)
    require(coff.machine == 0x8664, f"{image.path}: expected AMD64")
    names = {n: coff.sec_by_idx(section)["vaddr"] + offset
             for n, offset, section, *_ in coff.symbols() if section > 0}
    slots = {rva: (dll.lower(), n) for dll, n, rva in image.imports()}
    imports = {n for dll, n in slots.values() if dll == "msvcrt.dll"}
    if tag != "original":
        require(image.data.count(fixture) == 1, f"{tag}: missing or duplicate fixture")
        require(("crypt32.dll", "CryptHashCertificate2") in slots.values() and
                ("kernel32.dll", "LoadLibraryExW") in slots.values(), f"{tag}: missing loader")
    routes = {}
    for op, rva in ENTRYPOINTS.items():
        name = "log" if op == "ln" else op
        target = names[name]
        if tag == "original":
            require(target == rva, f"original: wrong {name} RVA")
        else:
            wrapper = names["probe_" + op]
            code = image.read(wrapper, 5)
            require(code[0] == 0xe9 and wrapper + 5 + struct.unpack_from("<i", code, 1)[0] == target,
                    f"{tag}: probe_{op} does not jump to {name}")
        kind, slot = pe._disasm_first_rva(image, target)
        if tag == "ucrt" or name not in LOCAL:
            dll = "api-ms-win-crt-math-l1-1-0.dll" if tag == "ucrt" else "msvcrt.dll"
            require(slots.get(slot) == (dll, name), f"{tag}: {name} does not use {dll}")
            routes[name] = dll
        else:
            require(kind == "body", f"{tag}: expected local {name}")
            routes[name] = "local"
    if tag == "ucrt":
        require(not imports, "ucrt: unexpected MSVCRT imports")
    elif tag == "os_ex":
        require({"calloc", "free", "_errno", "fflush", "__setusermatherr"} <= imports,
                "os_ex: missing non-math MSVCRT imports")
    elif tag == "slice":
        require(imports == {"tan", "log10"} and
                ("api-ms-win-crt-runtime-l1-1-0.dll", "_errno") in slots.values(),
                "slice: unexpected CRT boundary")
    print(tag, *(f"{k}={v}" for k, v in routes.items()), f"msvcrt_imports={len(imports)}")
    if tag == "ucrt":
        return {}
    require(pe._disasm_first_rva(image, names["ldexp"])[0] == "body", f"{tag}: non-local ldexp")
    return {n: image.read(names[n], size) for n, size in HELPERS.items()}


def build_players(tmp, archive, flags):
    from clean_player import export_player
    from windows_player_math import entry

    root = tmp / "source"
    print("player source", export_player(root), flush=True)
    sys.path.insert(0, str(root))
    from build_support.client_toolchain import player_manifest

    path = root / "Cargo.toml"
    path.write_text(player_manifest(path.read_text(encoding="utf-8")), encoding="utf-8")
    target = "x86_64-pc-windows-gnu"
    rust = Path(subprocess.check_output(["rustc", "--print", "sysroot"], text=True).strip())
    lld = rust / "lib/rustlib/x86_64-unknown-linux-gnu/bin/rust-lld"
    require(lld.is_file(), "need rust-lld for the portable runtime comparison")
    portable = tmp / "portable"
    portable.mkdir()
    require(hashlib.sha256(archive.read_bytes()).hexdigest() ==
            "ad2b4b41362a99a86e20a8dbcec4be81b99f2d507f6408a72c7a139bc1919080",
            "expected the 1.99.0 x86_64 GNU rust-mingw archive")
    with tarfile.open(archive) as source:
        for member in source:
            name = Path(member.name)
            if member.isfile() and name.parent.name == "self-contained" and name.suffix == ".a":
                with (portable / name.name).open("xb") as dest:
                    shutil.copyfileobj(source.extractfile(member), dest)
    require((portable / "libmsvcrt.a").is_file(), "no portable libmsvcrt")
    env = dict(os.environ, CARGO_TARGET_DIR=str(tmp / "target"), CARGO_NET_OFFLINE="true",
               CC_x86_64_pc_windows_gnu=LINKER, AR_x86_64_pc_windows_gnu="x86_64-w64-mingw32-ar",
               CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER=LINKER)

    def compile_one(name, args):
        cmd = ["cargo", "rustc", "--target", target, "--release", "--locked", "--offline",
               "--no-default-features", "--features", "player-build", "--lib", "--", *args]
        subprocess.run(cmd, cwd=root, env=env, check=True)
        out = tmp / (name + ".dll")
        shutil.copy2(tmp / "target" / target / "release/gw2_rebuild.dll", out)
        entry(out)

    compile_one("current", [])
    # Replace only the math adapter, in the temporary source tree.
    unary = ("sin", "cos", "tan", "log10", "ln", "exp")
    plain = "".join(f"#[inline] pub(crate) fn {op}(x:f64)->f64 {{x.{op}()}}\n" for op in unary)
    plain += "#[inline] pub(crate) fn pow(x:f64,y:f64)->f64 {x.powf(y)}\n"
    (root / "compat/math/mod.rs").write_text(plain, encoding="ascii")
    for name, args in flags.items():
        compile_one("plain-" + name, args)
    compile_one("plain-portable", ["-C", "linker=" + str(lld), "-C", "link-self-contained=yes",
                                   "-Lnative=" + str(portable)])


def build(tmp, players):
    env = dict(os.environ, TMPDIR=str(tmp), CARGO_MANIFEST_DIR=".", FIXTURE_SHA256=FIXTURE_HASH)

    def run(*args):
        subprocess.run(args, check=True, cwd=tmp, env=env)

    run("rustc", "-Vv")
    run(LINKER, "--version")
    flags = ["rustc", "--edition=2021", "-Dwarnings", "-Ccodegen-units=1", SOURCE]
    run(*flags, "--test", "-o", "unit")
    run(tmp / "unit", "--test-threads=1")
    objects = ["lib64_libmsvcrt_common_a-" + n + ".o" for n in LOCAL]
    ldexp = "lib64_libmingwex_a-ldexp.o"
    for lib, members in [("libmsvcrt-os.a", objects), ("libmingwex.a", [ldexp])]:
        path = subprocess.check_output([LINKER, "-print-file-name=" + lib], text=True).strip()
        print(lib, hashlib.sha256(Path(path).read_bytes()).hexdigest())
        run("llvm-ar", "x", path, *members)
    run("llvm-ar", "rcs", "libmath_part.a", *objects, ldexp)
    (tmp / "imports.def").write_text("LIBRARY msvcrt.dll\nEXPORTS\ntan\nlog10\n", encoding="ascii")
    run("llvm-dlltool", "-m", "i386:x86-64", "-d", "imports.def", "-l", "libmath_imports.a")
    extra = {"ucrt": [], "os_ex": ["-lmsvcrt-os", "-lmingwex"],
             "slice": ["-Lnative=" + str(tmp), "-lstatic=math_part", "-lstatic=math_imports"]}
    for tag in VARIANTS:
        env["PROBE_VARIANT"] = tag
        run(*flags, "--target", "x86_64-pc-windows-gnu", "-Clinker=" + LINKER, "-Copt-level=3",
            "-Clink-arg=-Wl,--no-insert-timestamp", *extra[tag], "-o", f"probe_{tag}.exe")

    if players:
        build_players(tmp, players, extra)


def verify(directory, dll, players=False):
    fixture = pe.MATH_TRUTH.read_bytes()
    require(hashlib.sha256(fixture).hexdigest() == FIXTURE_HASH, "wrong Windows fixture hash")
    original = inspect(pe.load_dll(dll), "original", fixture)
    sums = []
    for tag in VARIANTS:
        image = pe.PE(directory / f"probe_{tag}.exe")
        parts = inspect(image, tag, fixture)
        if tag != "ucrt":
            for n, size in HELPERS.items():
                require(parts[n] and len(parts[n]) == size and parts[n] == original[n],
                        f"{tag}: {n} byte mismatch")
            print(tag, "matched byte spans", *[f"{n}={s}" for n, s in HELPERS.items()])
        sums.append(f"{hashlib.sha256(image.data).hexdigest()}  {image.path.name}\n")
    if players:
        from windows_player_math import entry

        for name in ("current", "plain-ucrt", "plain-slice", "plain-os_ex", "plain-portable"):
            path = directory / (name + ".dll")
            entry(path)
            sums.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n")
    return "".join(sums)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--original", type=Path, default=pe.DEFAULT_DLL, help="host reference DLL")
    parser.add_argument("--check", action="store_true", help="static validation only")
    parser.add_argument("--players", type=Path, metavar="RUST_MINGW_TAR_XZ",
                        help="include full player DLLs (only read the archive at build time)")
    args = parser.parse_args()
    directory = args.out.resolve()
    manifest = directory / "SHA256SUMS"
    if args.check:
        sums = verify(directory, args.original, bool(args.players))
        require(manifest.read_text(encoding="ascii") == sums, "probe checksum mismatch")
    else:
        root = Path(__file__).resolve().parents[2]
        if directory.is_relative_to(root) and not directory.is_relative_to(root / ".agent-work"):
            parser.error("use a new directory outside the source tree or under .agent-work")
        directory.mkdir(parents=True)
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            build(Path(tmp), args.players)
            sums = verify(Path(tmp), args.original, bool(args.players))
            for row in sums.splitlines():
                name = row.split("  ", 1)[1]
                (Path(tmp) / name).replace(directory / name)
            manifest.write_text(sums, encoding="ascii")
    print(sums, end="")


if __name__ == "__main__":
    main()
