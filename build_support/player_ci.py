#!/usr/bin/env python3
"""Build and load a standalone library or run the synthetic Godot scene."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile

from player_checks import (
    DESKTOP_TARGETS as TARGETS, INPUTS, ROOT, check_binary, check_tree, check_video_variant,
    direct_player_inputs, player_input_errors, require, source_modules,
)

IOS = "aarch64-apple-ios"
IOS_HOST = "x86_64-apple-darwin"
IOS_MINIMUM = "15.0"


def summary(message):
    print(message, flush=True)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as out:
            print(message + "\n", file=out)


def annotate(level, message):
    if os.environ.get("GITHUB_ACTIONS") == "true":
        data = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::{level} title=Native player::{data}", flush=True)


def test_report(output):
    """Omit captured libtest stdout, keeping the actual failure counts."""
    return re.sub(
        # A test may itself run libtest. Its footer belongs to the captured
        # output unless it names the outer failing test.
        r"^failures:\n\n---- (\S+) stdout ----\n.*?^failures:\n"
        r"(?=(?:    \S+\n)*    \1\n(?:    \S+\n)*\ntest result: FAILED\. )",
        "",
        output.replace("\r\n", "\n"),
        flags=re.M | re.S,
    )


def failed_checks(output):
    """Keep annotations limited to public test names, source locations and error codes."""
    names = re.findall(
        r"^test ([a-zA-Z0-9_:]{1,150})(?: - should panic)? \.\.\. FAILED$",
        test_report(output),
        re.M,
    )
    sites = re.findall(
        r"(?:panicked at |--> )((?:re/)?(?:tests|src)/[A-Za-z0-9_/]+\.rs:\d+:\d+)",
        output.replace("\\", "/"),
    )
    codes = re.findall(r"^error\[(E\d{4})\]", output, re.M)
    kinds = [
        label
        for text, label in (
            ("error: linking with", "linker error"),
            ("could not compile", "compilation failed"),
            ("failed to get", "dependency unavailable"),
            ("failed to download", "download failed"),
            ("failed to run custom build command", "build script failed"),
            ("process didn't exit successfully", "subprocess failed"),
        )
        if text in output
    ]
    return list(dict.fromkeys(names + sites + codes + kinds))[:10]


def cargo_run(cmd, **kwargs):
    process = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        **kwargs,
    )
    print(process.stdout, flush=True)
    if process.returncode:
        items = failed_checks(process.stdout)
        annotate(
            "error", f"Cargo {cmd[1]} exited {process.returncode}. " + ", ".join(items)
        )
    return process


def native_host(target):
    machine = platform.machine().lower().replace("amd64", "x86_64")
    if target == IOS:
        # Both Mac architectures can build for iPhoneOS. Check the host rustc
        # against the machine running Cargo, not the architecture of the dylib.
        target = "aarch64-apple-darwin" if machine == "arm64" else IOS_HOST
    system, arch, _ = TARGETS[target]
    require((platform.system(), machine) == (system, arch), f"wrong host for {target}")
    version = subprocess.check_output(["rustc", "-vV"], text=True)
    print(version, flush=True)
    require(f"host: {target}" in version.splitlines(), f"wrong Rust host for {target}")


def check_ios_library(library):
    """Check a device dylib without loading it into a macOS process."""
    with library.open("rb") as f:
        require(
            f.read(16) == struct.pack("<4I", 0xFEEDFACF, 0x0100000C, 0, 6),
            "expected a thin arm64 MH_DYLIB",
        )

    def xcode(*args):
        return subprocess.check_output(
            ["xcrun", "--sdk", "iphoneos", *args, str(library)], text=True
        )

    # macOS, Catalyst and the iOS simulator also produce arm64 dylibs.
    commands = xcode("otool", "-l")
    platforms = re.findall(r"^\s*platform\s+(\S+)\s*$", commands.lower(), re.M)
    versions = re.findall(r"^\s*minos\s+(\S+)\s*$", commands.lower(), re.M)
    require(
        len(re.findall(r"^\s*cmd\s+LC_BUILD_VERSION\s*$", commands, re.M)) == 1
        and "LC_VERSION_MIN_" not in commands
        and platforms in (["ios"], ["2"]),
        "expected one iPhoneOS device build record",
    )
    require(
        versions in ([IOS_MINIMUM], [IOS_MINIMUM + ".0"]),
        f"expected iOS {IOS_MINIMUM} minimum, got {versions}",
    )
    # A public symbol alone cannot establish that dyld exports it.
    symbols = xcode("nm", "-gU")
    try:
        exports = xcode("objdump", "--macho", "--exports-trie")
    except subprocess.CalledProcessError:
        exports = xcode("llvm-objdump", "--macho", "--exports-trie")
    text = re.findall(r"^\s*([\da-fA-F]+)\s+T\s+_gdext_rust_init\s*$", symbols, re.M)
    trie = re.findall(r"^\s*0x([\da-fA-F]+)\s+_gdext_rust_init\s*$", exports, re.M)
    require(
        len(text) == len(trie) == 1 and int(text[0], 16) == int(trie[0], 16) > 0,
        "expected a defined and exported gdext_rust_init function at one address",
    )


def load_entry(root, library):
    # A loader exiting early with status zero must not count as resolving the symbol.
    receipt = os.urandom(16).hex()
    probe = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import ctypes,sys; ctypes.CDLL(sys.argv[1]).gdext_rust_init; print(sys.argv[2])",
            str(library),
            receipt,
        ],
        cwd=root,
        check=True,
        stdout=subprocess.PIPE,
    )
    require(
        (probe.stdout or b"").splitlines() == [receipt.encode("ascii")],
        "missing or invalid player library load receipt",
    )


def build_player(target):
    with tempfile.TemporaryDirectory(prefix="gw2-native-") as work:
        root = ROOT
        dest = Path(work).resolve() / "build"
        check_tree(root, checkout=True)
        modules = source_modules(root)
        cmd_inputs = {name: (root / name).read_bytes() for name in ("Cargo.toml", "Cargo.lock")}
        cmd = [
            "cargo",
            "build",
            "--release",
            "--locked",
            "--lib",
            "--target",
            target,
        ]
        ios = target == IOS
        env = dict(os.environ, CARGO_TARGET_DIR=str(dest))
        if ios:
            # Let host build scripts and the target select their respective SDKs.
            env.pop("SDKROOT", None)
            env["IPHONEOS_DEPLOYMENT_TARGET"] = IOS_MINIMUM
        cargo_run(cmd, cwd=root, env=env).check_returncode()
        # The filename and required source set match the Apple desktop profile.
        system, _, name = TARGETS[IOS_HOST if ios else target]
        library = dest / target / "release" / name
        check_tree(root, checkout=True)
        for name, data in cmd_inputs.items():
            require((root / name).read_bytes() == data, f"Cargo modified {name}")
        require(library.resolve(strict=True) == library, "unexpected library path")
        if ios:
            check_ios_library(library)
        else:
            check_binary(library, target)
            check_video_variant(library.read_bytes(), video=False)
        files = direct_player_inputs(root, library)
        errors = player_input_errors(
            files, modules, windows=system == "Windows", macos=system == "Darwin"
        )
        require(not errors, "\n".join(errors))
        if ios:
            return (
                f"**iPhoneOS library built** · `{target}` · {len(files)} inputs, "
                f"no research tree. Checked iOS {IOS_MINIMUM} minimum, device platform and exported entry. "
                "No app packaging, signing, device run or original comparison."
            )
        load_entry(root, library)
        return (
            f"**Player library passed** · `{target}` · {len(files)} inputs, "
            "no research tree. Checked the binary header, loader and entry symbol. "
            "No engine initialization or game assets."
        )


def smoke(target):
    from client_toolchain import godot_path
    from player_smoke import run_smoke

    check_tree(ROOT, checkout=True)
    with tempfile.TemporaryDirectory(prefix="gw2-scene-") as work:
        scratch = Path(work).resolve()
        root = scratch / "source"
        root.mkdir()
        for name in INPUTS:
            src = ROOT / name
            dest = root / name
            if src.is_dir():
                shutil.copytree(src, dest, symlinks=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
        check_tree(root)
        engine, _ = godot_path(None, False, work=scratch / "engine")
        counts = run_smoke(root, scratch, None, engine, False, expected_target=target)
        require(counts, "missing verified smoke outputs")
    check_tree(ROOT, checkout=True)
    return (
        f"**Headless scene passed** · `{target}` · offline build from a clean copy. "
        "Synthetic images, fonts and sounds only. No comparison to the original."
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("player", "smoke"))
    cli.add_argument("target", choices=(*TARGETS, IOS))
    cli.add_argument("--receipt", type=Path, help=argparse.SUPPRESS)
    args = cli.parse_args()
    if args.target == IOS and args.stage != "player":
        cli.error("iPhoneOS is a compile-only target")
    try:
        native_host(args.target)
        run = build_player if args.stage == "player" else smoke
        result = run(args.target)
        require(isinstance(result, str) and result, "player check did not finish")
        if args.receipt:
            with args.receipt.open("xb") as out:
                out.write(f"{args.stage} {args.target}\n".encode("ascii"))
        summary(result)
    except Exception as exc:
        annotate(
            "error", f"{args.stage} on {args.target} failed ({type(exc).__name__})."
        )
        summary(f"**Failed** · {args.stage} on `{args.target}`. See the failing step.")
        raise


if __name__ == "__main__":
    main()
