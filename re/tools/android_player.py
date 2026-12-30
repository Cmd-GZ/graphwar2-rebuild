#!/usr/bin/env python3
"""Check a clean Android ARM64 player library, or build it offline from HEAD on Linux."""

from __future__ import annotations

import argparse
from hashlib import sha256
from collections import namedtuple
from pathlib import Path
import re
import shlex
import struct
import subprocess

from check_player_build_isolation import (
    VIDEO_WRITER,
    audited_modules,
    cargo_env,
    check_binary,
    check_player_dep_info,
    check_player_exports,
    parse_dep_info_files,
    read_nm_defined_symbols,
    require,
)
from clean_player import check_tree, export_player
from extract_annotations import lex_rust_comments
from windows_math_trial import GUARDED, PORTABLE_GUARDED

ANDROID = "aarch64-linux-android"
LINUX = "x86_64-unknown-linux-gnu"
LIB = "libgw2_rebuild.so"
ENTRY = "gdext_rust_init"

# Match the link profile of the Android 2.0.60 library. This value describes
# the extension's NDK note, not the minimum SDK in the application's manifest.
ANDROID_API = 29
PAGE = 16 * 1024
Segment = namedtuple("Segment", "kind flags offset addr phys size memsz align")
Section = namedtuple(
    "Section", "name kind flags addr offset size link info align stride"
)
AndroidImage = namedtuple("AndroidImage", "api ndk alignments entry")


def _one(items, what):
    matches = list(items)
    require(len(matches) == 1, f"expected one {what}")
    return matches[0]


def _string(table, offset):
    end = table.find(b"\0", offset)
    require(0 <= offset <= end, "bad ELF string offset")
    return table[offset:end]


def _maps(p, s):
    """Check both the virtual range and its corresponding file bytes."""
    return (
        p.addr <= s.addr
        and s.addr + s.size <= p.addr + p.memsz
        and (
            s.kind == 8
            or (
                p.offset <= s.offset
                and s.offset + s.size <= p.offset + p.size
                and s.addr - s.offset == p.addr - p.offset
            )
        )
    )


def _elf_tables(data):
    """Read the ordinary ELF64 tables used by NDK-built shared libraries."""
    require(
        len(data) >= 64 and data[:7] == b"\x7fELF\2\1\1", "expected little-endian ELF64"
    )
    kind, arch, version, entry, ph, sh, _, eh, ps, pn, ss, sn, names = (
        struct.unpack_from("<HHIQQQI6H", data, 16)
    )
    require(
        (kind, arch, version, entry, eh) == (3, 183, 1, 0, 64),
        "expected ARM64 shared library",
    )
    require(
        (ps, ss) == (56, 64)
        and 0 < pn < 0xFFFF
        and 0 < names < sn < 0xFF00
        and eh <= ph
        and ph + pn * ps <= sh
        and sh + sn * ss <= len(data),
        "bad ELF header tables",
    )
    programs = [
        Segment(*struct.unpack_from("<II6Q", data, ph + i * ps)) for i in range(pn)
    ]
    sections = [
        Section(*struct.unpack_from("<II4QII2Q", data, sh + i * ss)) for i in range(sn)
    ]
    require(
        all(p.offset + p.size <= len(data) for p in programs), "truncated ELF segment"
    )
    require(
        all(s.kind == 8 or s.offset + s.size <= len(data) for s in sections),
        "truncated ELF section",
    )
    require(sections[names].kind == 3, "missing ELF section names")
    require(all(p.kind != 3 for p in programs), "unexpected interpreter")

    loads = [p for p in programs if p.kind == 1]
    require(
        loads and loads[0].offset == 0 and loads[0].size >= ph + pn * ps,
        "missing mapped ELF headers",
    )
    limit = 0
    for i, p in enumerate(loads):
        # A nonzero residue is valid when the file and virtual addresses agree.
        require(
            p.align >= PAGE
            and not p.align & (p.align - 1)
            and (p.addr - p.offset) % p.align == 0,
            f"PT_LOAD {i} fails 16 KiB alignment: offset={p.offset:#x} "
            f"vaddr={p.addr:#x} align={p.align:#x}",
        )
        require(
            p.size <= p.memsz
            and 0 < p.memsz
            and limit <= p.addr
            and p.addr + p.memsz <= 1 << 64,
            f"bad or overlapping PT_LOAD {i}",
        )
        limit = (p.addr + p.memsz + PAGE - 1) & -PAGE
    for s in sections:
        if s.flags & 2:
            require(any(_maps(p, s) for p in loads), "unmapped allocated section")
    return programs, sections, sections[names], loads


def android_alignments(data: bytes) -> tuple[int, ...]:
    """Check the APK's other ARM64 libraries without imposing the extension's API note."""
    return tuple(p.align for p in _elf_tables(data)[3])


def android_image(data: bytes, *, video_codecs: bool | None = None) -> AndroidImage:
    """Check the extension without loading it or relying on host readelf output."""
    programs, sections, names, loads = _elf_tables(data)
    table = data[names.offset : names.offset + names.size]

    def section(name, kind):
        s = _one((s for s in sections if _string(table, s.name) == name), name.decode())
        require(
            s.kind == kind and s.flags & 2,
            f"bad or unmapped {name.decode()}",
        )
        return s

    api, ndk = _identity(data, programs, section(b".note.android.ident", 7))
    address, needed = _entry(
        data, programs, loads, sections, section(b".dynsym", 11), section(b".dynstr", 3)
    )
    if video_codecs is not None:
        require(
            needed.count(b"libc++_shared.so") == int(video_codecs),
            "extension DT_NEEDED does not match the selected video profile",
        )
        if video_codecs:
            require(
                sorted(needed)
                == [b"libc++_shared.so", b"libc.so", b"libdl.so", b"libm.so"],
                "unexpected video extension dependencies",
            )
    return AndroidImage(api, ndk, tuple(p.align for p in loads), address)


def _identity(data, programs, note):
    # A PT_NOTE can contain other records, e.g. a GNU build ID, before ident.
    records = []
    for p in programs:
        if p.kind != 4:
            continue
        pos, end = p.offset, p.offset + p.size
        while pos < end:
            require(pos + 12 <= end, "truncated note header")
            n, size, kind = struct.unpack_from("<III", data, pos)
            next_pos = pos + 12 + ((n + 3) & ~3) + ((size + 3) & ~3)
            require(next_pos <= end, "truncated note data")
            if kind == 1 and n == 8 and data[pos + 12 : pos + 20] == b"Android\0":
                records.append(pos)
                require(_maps(p, note), "unmapped NDK identity")
            pos = next_pos
    require(records == [note.offset], "missing or ambiguous Android note")
    require(note.size == 152, "expected NDK identity")
    n, size, kind, owner, api, ndk, build = struct.unpack_from(
        "<III8sI64s64s", data, note.offset
    )
    require((n, size, kind, owner) == (8, 132, 1, b"Android\0"), "invalid NDK identity")
    require(
        api == ANDROID_API, f"expected extension API note {ANDROID_API}, found {api}"
    )
    version = _string(ndk, 0).decode("ascii")
    require(_string(build, 0) and version, "empty NDK metadata")
    return api, version


def _entry(data, programs, loads, sections, symbols, strings):
    """Match the loader's dynamic tags to the allocated sections."""

    def blob(item):
        return data[item.offset : item.offset + item.size]

    dynamic = _one((p for p in programs if p.kind == 2), "PT_DYNAMIC")
    require(
        symbols.link < len(sections)
        and sections[symbols.link] == strings
        and symbols.stride == 24
        and symbols.size % 24 == 0,
        "bad dynamic symbol table",
    )
    require(
        0 < dynamic.size <= dynamic.memsz
        and dynamic.size % 16 == 0
        and any(_maps(p, dynamic) for p in loads),
        "bad dynamic segment",
    )
    table = blob(strings)
    require(
        table.startswith(b"\0") and table.endswith(b"\0"), "invalid dynamic strings"
    )
    tags, needed = {}, []
    for tag, value in struct.iter_unpack("<QQ", blob(dynamic)):
        if not tag:
            break
        if tag == 1:
            needed.append(_string(table, value))
        elif tag in (5, 6, 10, 11, 0x6FFFFFFB):
            require(tag not in tags, "conflicting dynamic tags")
            tags[tag] = value
    else:
        raise ValueError("unterminated dynamic segment")
    require(not tags.get(0x6FFFFFFB, 0) & 0x08000000, "unexpected PIE")
    require(
        [tags.get(t) for t in (5, 6, 10, 11)]
        == [strings.addr, symbols.addr, strings.size, 24],
        "dynamic tables disagree with sections",
    )
    require(b"libc.so" in needed, "missing bionic")

    require(blob(symbols)[:24] == bytes(24), "missing null symbol")
    entries = []
    for key, info, other, index, addr, size in struct.iter_unpack(
        "<IBBHQQ", blob(symbols)
    ):
        name = _string(table, key)
        require(not (index and name.startswith(b"gw2_")), "research export")
        if name == ENTRY.encode():
            # STB_GLOBAL / STT_FUNC with STV_DEFAULT.
            require(
                info == 0x12 and other == 0 and 0 < index < len(sections),
                "bad entry binding",
            )
            code = sections[index]
            require(
                code.kind == 1
                and code.flags & 6 == 6
                and 0 < code.addr <= addr
                and 0 < size
                and addr % 4 == 0
                and addr + size <= code.addr + code.size
                and any(p.flags & 1 and _maps(p, code) for p in loads),
                "entry outside executable code",
            )
            entries.append(addr)
    return _one(entries, ENTRY), needed


def android(path: Path, *, video_codecs: bool | None = None) -> AndroidImage:
    return android_image(path.read_bytes(), video_codecs=video_codecs)


def verify(root: Path, target_dir: Path, *, video_codecs=False):
    """Check the unstripped ARM64 Android library and the clean tree it came from."""
    root = root.resolve(strict=True)
    check_tree(root)
    release = target_dir.resolve(strict=True) / ANDROID / "release"
    require(release.resolve(strict=True) == release, "aliased release")
    lib = release / LIB
    count = verify_inputs(root, lib, is_android=True, video_codecs=video_codecs)
    android(lib, video_codecs=video_codecs)
    if video_codecs:
        check_codec_symbols(lib, video_codecs=True)
    return count


def verify_host(root, target_dir, *, video_codecs=False):
    """Validate the matching Linux extension before loading it in Godot."""
    host = target_dir / LINUX / "release" / LIB
    require(host.resolve(strict=True) == host, "aliased host library")
    check_binary(host, LINUX)
    problems = check_player_exports(read_nm_defined_symbols(host))
    require(not problems, "\n".join(problems))
    count = verify_inputs(
        root.resolve(strict=True), host, is_android=False, video_codecs=video_codecs
    )
    check_codec_symbols(host, video_codecs=video_codecs)
    return count


def cargo_inputs(root, lib):
    """Require one rule for this library and the exact absolute input paths."""
    dep = lib.with_suffix(".d")
    for item in (lib, dep):
        require(
            item.is_file() and not item.is_symlink(), f"missing or linked {item.name}"
        )
    data = dep.read_text(encoding="utf-8")
    # Cargo can name the sibling rlib when emitting both rlib and cdylib.
    require(len(data.splitlines()) == 1, "expected a single Cargo dep-info rule")
    lhs, sep, rhs = data.strip().partition(": ")
    output = Path(lhs.replace(r"\ ", " "))
    require(
        sep
        and output in (lib, lib.with_suffix(".rlib"))
        and output.is_file()
        and not output.is_symlink(),
        "unexpected dep-info output",
    )
    # Require the actual source root before the shared parser normalizes paths.
    # Its general-purpose mode also accepts a different absolute source tree.
    inputs = re.findall(r"(?:\\[ \t]|[^\s])+", rhs)
    files = parse_dep_info_files(data, root)
    expected = sorted(str(root / name) for name in files)
    actual = sorted(re.sub(r"\\([ \t:])", r"\1", item) for item in inputs)
    require(
        actual == expected,
        "expected unique absolute inputs under the exported source root",
    )
    return files


# The default gdext comparison uses 7d5eee14. Keep its exact Android profile.
LEGACY_ANDROID = {
    "src/lib.rs": "d8de3ed318d2542de8db8f0c95ef5471c39c92018f520d938d88483a241937b9",
    "compat/math/mod.rs": "593a43d92108e1877d3c08e754739d8718e6a50f839142a72b39fdef56ab7af1",
    "compat/math/elf_math.rs": "26e1469481534d41700ca99b44a7ef02d2956608bce08f4eb2d3b4601b10bd3c",
}


# The four historical trees share the adapter and differ in math_function.rs.
LEGACY_CALLERS = {
    "bd6316dd1086b90c4ef9270d3b9882f823ab13fd1ce7bf0ce433ab9a553ccd7a",  # 7d5eee14
    "0887364202a34e8072c1a3eb2aa54132957f027cc694deeb8e77e0cf64b04e1a",  # 9511bca7
    "700cb9f1554a33aa11377faa92629333b6786ab116a6bac39805c12cfb41548d",  # d8240db1
    "f65263b5ef3468f2379d3bc4151d35d15b1267a3ac1933636ce35284cfb89574",  # 8c11ce76
}

# Keep the unused adapter pair consistent with the selected source revision.
CURRENT_ADAPTERS = {
    "compat/math/mod.rs": "3788643dd0563368de5b549c186d0aaff24dcaf795de041401adf140e2bb92a2",
    "compat/math/elf_math.rs": "f59fa28932c61bb6ec26f51cdf6858456cde20dab89d3b038b01820cc015dde4",
}
CURRENT_ANDROID = ("src/lib.rs", "src/math_function.rs", *CURRENT_ADAPTERS)


def check_math_bindings(data, name, blocks, marker):
    """Require the current top-level bindings, ignoring comments and literal decoys."""
    code, display, *_ = lex_rust_comments(data.decode("utf-8"))
    reason = f"changed current {name} math binding"
    expected = []
    for block in blocks:
        masked, shown, *_ = lex_rust_comments(block)
        expected.extend(re.findall(marker, "\n".join(masked)))
        hits = [
            i for i, line in enumerate(code)
            if line == masked[0]
            and code[i:i + len(masked)] == masked
            and display[i:i + len(shown)] == shown
        ]
        require(len(hits) == 1, reason)
        prefix = "\n".join(code[:hits[0]]).rstrip()
        require(not prefix or prefix.endswith((";", "}")), reason)
        require(all(prefix.count(a) == prefix.count(b) for a, b in ("()", "[]", "{}")), reason)
    require(re.findall(marker, "\n".join(code)) == expected, reason)


def check_project_inputs(root, files, *, is_android, video_codecs=False):
    def read(name):
        file = root / name
        require(file.is_file() and file.resolve() == file, f"missing or aliased input {name}")
        return file.read_bytes()

    def digest(name):
        return sha256(read(name)).hexdigest()

    if is_android and digest("src/lib.rs") == LEGACY_ANDROID["src/lib.rs"]:
        require(not video_codecs, "historical Android input profile excludes video codecs")
        for name, expected in LEGACY_ANDROID.items():
            require(digest(name) == expected, f"changed historical {name}")
        require(digest("src/math_function.rs") in LEGACY_CALLERS, "changed historical caller")
        legacy = (audited_modules() - {VIDEO_WRITER}) | LEGACY_ANDROID.keys() | {"compat/runtime/bot_workers.rs"}
        diff = sorted(legacy ^ set(files))
        require(not diff, f"unexpected historical Android inputs {diff}")
        return
    if is_android:
        lib = read("src/lib.rs")
        block = PORTABLE_GUARDED if PORTABLE_GUARDED in lib else GUARDED
        check_math_bindings(lib, "src/lib.rs", (block.decode(),), r"\bfunction_math\b")
        check_math_bindings(
            read("src/math_function.rs"), "src/math_function.rs",
            ("use crate::function_math;", "fn m_pow(a: f64, b: f64) -> f64 {\n    function_math::powf(a, b)\n}"),
            r"\b(?:fn\s+m_pow|function_math\s*::\s*powf?|use\s+crate\s*::\s*function_math)\b",
        )
        for name, expected in CURRENT_ADAPTERS.items():
            require(digest(name) == expected, f"changed current {name}")
    # Current Android and macOS only require the worker guard.
    errors = check_player_dep_info(files, android=is_android, video_codecs=video_codecs)
    require(not errors, "\n".join(errors))


def check_codec_symbols(lib, *, video_codecs):
    """Both codecs are linked into the unstripped library, outside its dynamic API."""
    table = subprocess.check_output(["nm", "--defined-only", lib], text=True)
    functions = {
        row[2]
        for line in table.splitlines()
        if len(row := line.split()) == 3 and row[1] in ("t", "T")
    }
    codecs = {"WelsCreateSVCEncoder", "mp4_h26x_write_nal"}
    if video_codecs:
        missing = codecs - functions
        require(not missing, f"missing codec functions in {lib}: {sorted(missing)}")
    else:
        require(codecs.isdisjoint(functions), f"unexpected codec functions in {lib}")


def verify_inputs(root, lib, *, is_android, video_codecs=False):
    files = cargo_inputs(root, lib)
    check_project_inputs(root, files, is_android=is_android, video_codecs=video_codecs)
    for name in files:
        file = root / name
        require(
            file.is_file() and file.resolve() == file,
            f"missing or aliased input {name}",
        )
    return len(files)


def android_env(target_dir, ndk, *, video_codecs=False, video_cxx_api=None):
    """Use the same linker, API level and page size for isolated comparisons."""
    if video_cxx_api is not None:
        require(video_codecs, "C++ header comparison requires video codecs")
    tools = ndk.resolve(strict=True) / "toolchains/llvm/prebuilt/linux-x86_64/bin"
    clang = tools / f"aarch64-linux-android{ANDROID_API}-clang"
    ar = tools / "llvm-ar"
    require(clang.is_file() and ar.is_file(), "expected a Linux x86_64 Android NDK")
    env = cargo_env(target_dir)
    env.update(
        CC_aarch64_linux_android=str(clang),
        AR_aarch64_linux_android=str(ar),
        CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER=str(clang),
        CARGO_TARGET_AARCH64_LINUX_ANDROID_RUSTFLAGS=f"-C link-arg=-Wl,-z,max-page-size={PAGE}",
    )
    if video_codecs:
        # Vary only the C++ headers in the OpenH264 comparison.
        api = ANDROID_API if video_cxx_api is None else video_cxx_api
        cxx = tools / f"aarch64-linux-android{api}-clang++"
        sysroot = tools.parent / "sysroot"
        require(
            cxx.is_file() and sysroot.is_dir(),
            "missing Android NDK C++ compiler or sysroot",
        )
        # cc and bindgen check the hyphenated target first.
        for prefix in ("CC", "CXX", "AR", "BINDGEN_EXTRA_CLANG_ARGS"):
            env.pop(f"{prefix}_{ANDROID}", None)
        env.update(
            CXX_aarch64_linux_android=str(cxx),
            BINDGEN_EXTRA_CLANG_ARGS_aarch64_linux_android=shlex.join(
                [f"--target={ANDROID}{ANDROID_API}", f"--sysroot={sysroot}"]
            ),
        )
    for key in ("CARGO_ENCODED_RUSTFLAGS", "RUSTFLAGS"):
        env.pop(key, None)
    return env


def build(work, ndk, *, video_codecs=False, video_cxx_api=None):
    """Export a fresh source tree. Build the extension and the host copy used by Godot."""
    work.mkdir(mode=0o700)
    root, target_dir = work / "src", work / "target"
    commit = export_player(root)
    print(f"Clean player inputs from {commit}", flush=True)
    check_tree(root)
    env = android_env(
        target_dir, ndk, video_codecs=video_codecs, video_cxx_api=video_cxx_api
    )
    if video_codecs:
        print("Android C++ compiler", env["CXX_aarch64_linux_android"], flush=True)
    for triple in (ANDROID, LINUX):
        subprocess.run(
            [
                "cargo",
                "build",
                "--offline",
                "--locked",
                "--release",
                "--lib",
                "--target",
                triple,
                "--no-default-features",
                "--features",
                "player-build,video-codecs" if video_codecs else "player-build",
            ],
            cwd=root,
            env=env,
            check=True,
        )
    return root, target_dir


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--build", type=Path, help="fresh directory for source and build outputs"
    )
    mode.add_argument(
        "--source", type=Path, help="player-only tree for checking an existing build"
    )
    cli.add_argument("--target-dir", type=Path, help="Cargo output root for --source")
    cli.add_argument("--ndk", type=Path, help="unpacked Android NDK for --build")
    cli.add_argument(
        "--video-codecs",
        action="store_true",
        help="build or verify both Android and Linux extensions with OpenH264 and minimp4",
    )
    cli.add_argument(
        "--video-cxx-api",
        type=int,
        choices=(21, 22, 23, ANDROID_API),
        help="test an OpenH264 C++ header level during --build (link API stays 29)",
    )
    args = cli.parse_args()
    if args.video_cxx_api is not None and not (args.build and args.video_codecs):
        cli.error("--video-cxx-api requires --build and --video-codecs")
    if bool(args.build) != bool(args.ndk) or bool(args.source) != bool(args.target_dir):
        cli.error("supply --build with --ndk or --source with --target-dir")
    try:
        src, dst = (
            build(
                args.build.resolve(),
                args.ndk,
                video_codecs=args.video_codecs,
                video_cxx_api=args.video_cxx_api,
            )
            if args.build
            else (args.source, args.target_dir)
        )
        n = verify(src, dst, video_codecs=args.video_codecs)
        image = android(dst / ANDROID / "release" / LIB, video_codecs=args.video_codecs)
        if args.video_codecs:
            count = verify_host(src, dst.resolve(strict=True), video_codecs=True)
            print(
                f"{LINUX} {count} inputs, both libraries include video codecs. Encoding not run."
            )
    except (
        OSError,
        RuntimeError,
        ValueError,
        struct.error,
        subprocess.CalledProcessError,
    ) as exc:
        cli.exit(1, f"Android player check failed {exc}\n")
    print(
        f"{ANDROID} API {image.api} NDK {image.ndk} LOAD {image.alignments}, {ENTRY} at {image.entry:#x}, "
        f"{n} inputs, no re/. No device or original comparison."
    )
