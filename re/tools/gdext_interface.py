#!/usr/bin/env python3
"""Compare the pinned generator with the Linux and Android 2.0.60 interface loaders.

Use --build NEW_DIRECTORY once with a local crate and two verified Git stores.
--check DIRECTORY reads the generated files without compiling or starting Godot.
"""

from collections import Counter
import argparse
import hashlib
import io
import json
import re
import struct
import subprocess
import tarfile
import tomllib
from pathlib import Path

import unicorn as uc
from unicorn.x86_const import (
    UC_X86_REG_RSP as RSP,
    UC_X86_REG_RSI as RSI,
    UC_X86_REG_RDI as RDI,
    UC_X86_REG_RDX as RDX,
    UC_X86_REG_RAX as RAX,
    UC_X86_REG_RIP as RIP,
)
from unicorn.arm64_const import (
    UC_ARM64_REG_X0 as X0,
    UC_ARM64_REG_X2 as X2,
    UC_ARM64_REG_X8 as X8,
    UC_ARM64_REG_LR as LR,
    UC_ARM64_REG_SP as SP,
    UC_ARM64_REG_PC as PC,
)

from gdext_probe_build import (
    GDEXT,
    API as PREBUILT,
    UPSTREAM,
    checkout,
    change,
    cargo_env,
    git,
    REPO_ROOT,
)

REFS = [
    (
        REPO_ROOT / Path(".reference/game/libgraphwarrust.so"),
        "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
        False,
    ),
    (
        REPO_ROOT / Path(".reference/steam/android-2.0.60/libgraphwarrust.so"),
        "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
        True,
    ),
]
API = "d36ea4a90c05b395670c7ab41e64aa5f146c0163556877b63d2d97a77a0e3234"
HEADER = "7d8c0a039d9743eb8ebf88681ae0c641d8d3aa5ffca11081745a84da803e09a1"
GENERATED = "32fdc9222cb291eccb1a95f603f69081d1f2b163884e0cea7394107ee8ac7b44"
CRATE050 = "58ad9a3d877c77834a2d1d92842ebd56928f61bd52e0fac4f04fc8b3731b0437"


TRIAL_PROJECT = "7d5eee141cd7143dbabb5b518b5e868153677426"
MANIFEST = """[workspace]
[package]
name = "interface-check"
version = "0.0.0"
edition = "2021"
publish = false
[dependencies]
godot-ffi = { path = "../gdext/godot-ffi", features = ["codegen-lazy-fptrs"] }
"""


def generate(work, crate, gdext, api):
    """Run the same generator twice, using a separate target for each header."""
    work.mkdir()
    work = work.resolve(strict=True)
    raw = read(crate, CRATE050)
    checkout(api, PREBUILT, work / "api-051")
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        archive.extractall(work, filter="data")
    (work / "gdextension-api-0.5.0").rename(work / "api-050")
    locks = []
    for label in ("050", "051"):
        version = "0.5." + label[-1]
        root = work / label
        root.mkdir()
        checkout(gdext, GDEXT, root / "gdext")
        change(
            root / "gdext/Cargo.toml",
            'gdextension-api = { version = "0.5.0", git = "https://github.com/godot-rust/godot4-prebuilt", branch = "release-v0.5" }',
            f'gdextension-api = {{ path = "../../api-{label}", version = "={version}" }}',
        )
        probe = root / "ffi"
        probe.mkdir()
        (probe / "src").mkdir()
        (probe / "src/lib.rs").write_text("")
        (probe / "Cargo.toml").write_text(MANIFEST)
        lock = probe / "Cargo.lock"
        lock.write_bytes(git(REPO_ROOT, "show", TRIAL_PROJECT + ":Cargo.lock"))
        target = root / "target"
        env = cargo_env(target)
        env.pop("CARGO_BUILD_TARGET", None)
        env["CARGO_NET_OFFLINE"] = "true"
        subprocess.run(
            ["cargo", "check", "--offline", "--release", "--quiet"],
            cwd=probe,
            env=env,
            check=True,
        )
        packages = tomllib.loads(lock.read_text())["package"]
        eq(
            [p for p in packages if p["name"] == "gdextension-api"],
            [{"name": "gdextension-api", "version": version}],
        )
        locks.append([p for p in packages if p["name"] != "gdextension-api"])
        (rs,) = (target / "release/build").glob(
            "godot-ffi-*/out/gdextension_interface.rs"
        )
        print(label, digest(rs.read_bytes()), rs, flush=True)
    eq(locks[0], locks[1])


def eq(left, right):
    if left != right:
        raise ValueError((left, right))


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def read(p, sha):
    b = p.read_bytes()
    eq(digest(b), sha)
    return b


def hexq(num):
    return struct.pack("<Q", num)


def setup(b, arm):
    vm = (
        uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
        if arm
        else uc.Uc(uc.UC_ARCH_X86, uc.UC_MODE_64)
    )
    vm.mem_map(0x1000, 0xA00000)
    ph, sh = struct.unpack_from("<QQ", b, 32)
    stride, n, ss, ns, si = struct.unpack_from("<5H", b, 54)
    for j in range(n):
        typ, _, off, va, _, sz = struct.unpack_from("<II4Q", b, ph + j * stride)
        if typ == 1:
            start = max(0x1000 - va, 0)
            vm.mem_write(va + start, b[off + start : off + sz])
    sections = [struct.unpack_from("<IIQQQQIIQQ", b, sh + i * ss) for i in range(ns)]
    base = sections[si][4]
    secs = {
        b[base + r[0] : b.index(b"\0", base + r[0])].decode(): r[3:6] for r in sections
    }
    _, off, sz = secs[".rela.dyn"]
    ro, _, rsize = secs[".rodata"]
    lo, _, size = secs[".data.rel.ro"]
    locs = {}
    for at, kind, va in struct.iter_unpack("<QQq", b[off : off + sz]):
        if kind != (1027 if arm else 8):
            continue
        if not arm and at in (0x9BA698, 0x9BA700):
            eq(va, 0x925680 if at == 0x9BA698 else 0x9253D0)
            vm.mem_write(at, hexq(va))
        if lo <= at <= lo + size - 24 and ro <= va < ro + rsize:
            n, line, col = struct.unpack("<QII", vm.mem_read(at + 8, 16))
            if 0 < n < 256 and vm.mem_read(va, n).endswith(
                b"/out/gdextension_interface.rs"
            ):
                vm.mem_write(at, hexq(va))
                locs[at] = (line, col)
    return vm, locs


def exercise(b, arm, expected):
    vm, locs = setup(b, arm)
    eq(sorted(locs.values()), list(expected.values()))
    names = list(expected)[1:]
    for s in [b"/gdextension-api-", b"gdextension_api", b"godot4-prebuilt", b"3a0f8c3"]:
        eq(b.count(s), 0)
    eq(b.count(b"/477501f/"), 45)
    eq(b.count(b"0.5.0"), b.count(b"/idna-0.5.0/"))
    eq(b.count(b"0.5.1"), 0)
    eq(b.count(b"v4.6.stable.official"), 2)
    vm.mem_map(0x10000000, 0x50000)
    callback, stop, stack, out = 0x10001000, 0x10002000, 0x10030000, 0x10040000
    vm.mem_write(callback, b"\xc0\x03\x5f\xd6" if arm else b"\xc3")
    entry = 0x7EB5E0 if arm else 0x8D0950
    missing, failed = (0x836D44, 0x836F88) if arm else (0x9253D0, 0x925680)
    calls = []
    errors = []
    slots = [0x18000000 + i * 16 for i in range(len(names))]

    def request(vm, pc, size, arg):
        eq(pc, callback)
        name = (
            bytes(vm.mem_read(vm.reg_read(X0 if arm else RDI), 160))
            .split(b"\0")[0]
            .decode()
        )
        eq(name, names[len(calls)])
        calls.append(name)
        vm.reg_write(
            X0 if arm else RAX, 0 if len(calls) == bad else slots[len(calls) - 1]
        )

    def trap(vm, pc, size, arg):
        eq(pc, failed if bad else missing)
        loc = vm.reg_read(X2 if arm else RDX)
        errors.append((locs[loc], loc))
        vm.emu_stop()

    vm.hook_add(uc.UC_HOOK_CODE, request, begin=callback, end=callback)
    for pc in (failed, missing):
        vm.hook_add(uc.UC_HOOK_CODE, trap, begin=pc, end=pc)
    reached = set()
    for bad in [-1, *range(len(names) + 1)]:
        calls.clear()
        errors.clear()
        vm.mem_write(out, b"\xcc" * (len(names) * 8 + 16))
        if arm:
            vm.reg_write(SP, stack)
            vm.reg_write(X8, out)
            vm.reg_write(X0, callback if bad else 0)
            vm.reg_write(LR, stop)
        else:
            vm.reg_write(RSP, stack - 8)
            vm.mem_write(stack - 8, hexq(stop))
            vm.reg_write(RDI, out)
            vm.reg_write(RSI, callback if bad else 0)
        try:
            vm.emu_start(entry, stop, count=12000)
        except Exception as exc:
            raise RuntimeError(
                (bad, hex(vm.reg_read(PC if arm else RIP)), len(calls))
            ) from exc
        if bad == -1:
            eq(vm.reg_read(PC if arm else RIP), stop)
            eq(calls, names)
            eq(
                bytes(vm.mem_read(out, len(names) * 8 + 16)),
                b"".join(map(hexq, slots)) + b"\xcc" * 16,
            )
        else:
            eq(calls, names[:bad])
            eq(len(errors), 1)
            eq(errors[0][0], expected[calls[-1] if bad else "no_callback"])
            reached.add(errors[0][1])
    eq(reached, set(locs))
    print(
        "Android" if arm else "Linux",
        hex(entry),
        "176 ordered lookups, 176 slots, 177 injected error locations, all exact",
    )


def load_rules(generated, header):
    lines = generated.decode().splitlines()
    expected = {}
    source = {}
    for row, s in enumerate(lines, 1):
        if "invalid get_proc_address" in s:
            expected["no_callback"] = (row, s.index("expect(") + 1)
        elif m := re.search(r'get_proc_address\(c"([a-z_0-9]+)"', s):
            source[m.group(1)] = (row, s.index("panic !") + 1)
    eq(list(source), [q["name"] for q in header["interface"]])
    for q in header["interface"]:
        n = q["name"]
        row, col = source[n]
        cfg = f'#[cfg(since_api = "{q["since"]}")]'
        since = tuple(map(int, q["since"].split(".")))
        if since > (4, 2):
            eq(lines[row - 3].strip(), cfg)
        if since <= (4, 6):
            expected[n] = (row, col)
        else:
            print("cfg excluded", n, (row, col), "before/after lines", row - 7, row + 6)
    eq(len(expected), 177)
    return expected


HEADER_050 = "34d7058f31af186d36b84567e70a9f9543da0d74f25cfe5266d4fe2d27e090f0"
GENERATED_050 = "66d997b26b32e5e6cc7238c0dd3222461ce042a7d1fb2601597901fad498c34d"


def generated_rules(work, label, header_digest, generated_digest):
    src = work / f"api-{label}/src"
    api = json.loads(read(src / "4.6/extension_api.json", API))
    eq(api["header"]["version_full_name"], "Godot Engine v4.6.stable.official")
    header = json.loads(read(src / "gdextension_interface.json", header_digest))
    (rs,) = (work / label / "target/release/build").glob(
        "godot-ffi-*/out/gdextension_interface.rs"
    )
    return load_rules(read(rs, generated_digest), header)


def compare(work):
    before = generated_rules(work, "050", HEADER_050, GENERATED_050)
    after = generated_rules(work, "051", HEADER, GENERATED)
    eq(list(before), list(after))
    offsets = Counter()
    for key, (line, column) in before.items():
        later, col = after[key]
        eq(col, column)
        offsets[later - line] += 1
    eq(dict(offsets), {18: 45, 25: 109, 32: 7, 39: 16})
    print("0.5.0 to 0.5.1 line shifts", dict(offsets))
    gaps = []
    for left, right in zip(list(before)[:-1], list(before)[1:], strict=True):
        old = before[right][0] - before[left][0]
        new = after[right][0] - after[left][0]
        if old != new:
            gaps.append((old, new))
            print(left, "to", right, "0.5.0 / 0.5.1", old, new)
    eq(gaps, [(6, 13)] * 3)
    return after


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--build", type=Path)
    group.add_argument("--check", type=Path)
    parser.add_argument("--gdext", type=Path, default=UPSTREAM / "gdext-477501f.git")
    parser.add_argument(
        "--prebuilt", type=Path, default=UPSTREAM / "godot4-prebuilt-3a0f8c3.git"
    )
    parser.add_argument(
        "--crate-050", type=Path, default=UPSTREAM / "gdextension-api-0.5.0.crate"
    )
    parser.add_argument(
        "--desktop",
        action="store_true",
        help="also require Windows and both macOS slices",
    )
    args = parser.parse_args()
    if args.build:
        generate(args.build, args.crate_050, args.gdext, args.prebuilt)
    expected = compare(args.build or args.check)
    for path, sha, arm in REFS:
        exercise(read(path, sha), arm, expected)
    if args.desktop:
        from desktop_interface import check_desktop

        check_desktop(expected)
    else:
        print("Windows and macOS not requested")


if __name__ == "__main__":
    main()
