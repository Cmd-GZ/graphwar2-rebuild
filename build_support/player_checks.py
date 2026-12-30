"""Validate the player binary and every Cargo input without a research checkout."""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import struct
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
DESKTOP_TARGETS = {
    "x86_64-unknown-linux-gnu": ("Linux", "x86_64", "libgw2_rebuild.so"),
    "x86_64-pc-windows-msvc": ("Windows", "x86_64", "gw2_rebuild.dll"),
    "x86_64-apple-darwin": ("Darwin", "x86_64", "libgw2_rebuild.dylib"),
    "aarch64-apple-darwin": ("Darwin", "arm64", "libgw2_rebuild.dylib"),
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def check_binary(path: Path, target: str) -> None:
    """Check the shared library architecture and image type before loading."""
    system, arch, _ = DESKTOP_TARGETS[target]
    with path.open("rb") as lib:
        head = lib.read(64)
        require(len(head) == 64, "truncated library header")
        if system == "Linux":
            require(
                head[:6] == b"\x7fELF\x02\x01"
                and struct.unpack_from("<HH", head, 16) == (3, 62),
                "expected ELF64 x86-64 shared object",
            )
        elif system == "Windows":
            require(head[:2] == b"MZ", "missing DOS header")
            lib.seek(struct.unpack_from("<I", head, 60)[0])
            pe = lib.read(26)
            require(
                len(pe) == 26
                and pe[:6] == b"PE\0\0\x64\x86"
                and (pe[23] & 0x20)
                and pe[24:26] == b"\x0b\x02",
                "expected AMD64 PE32+ DLL",
            )
        else:
            cpu = 0x0100000C if arch == "arm64" else 0x01000007
            magic, kind, _, filetype = struct.unpack_from("<4I", head)
            require(
                (magic, kind, filetype) == (0xFEEDFACF, cpu, 6),
                f"expected thin {arch} dylib",
            )


def _intel_literal(text: bytes) -> bytes:
    """Match LLVM's inline copy of a short string in an Intel dylib."""
    # movabs $word, %rcx followed by mov %rcx, offset(%rax). The last
    # word ends at the string boundary and can overlap its predecessor.
    offsets = [*range(0, len(text) - 8, 8), len(text) - 8]
    return b"".join(
        b"\x48\xb9" + text[i:i + 8]
        + (b"\x48\x89\x48" + bytes([i]) if i else b"\x48\x89\x08")
        for i in reversed(offsets)
    )


def check_video_variant(binary: bytes, *, video: bool) -> None:
    """Catch swapped builds even when the Cargo input list is correct.

    The plain client reports unavailable export. The enabled writer
    supplies the MP4 track name. Neither proves a working export.
    """
    intel = len(binary) >= 32 and struct.unpack_from("<II4xI", binary) == (
        0xFEEDFACF, 0x01000007, 6,
    )

    def contains(text: bytes) -> bool:
        return text in binary or (intel and _intel_literal(text) in binary)

    plain = contains(b"Video export requires a build with video-codecs")
    track = contains(b"Graphwar Clip")
    require(
        (plain, track) == (not video, video),
        f"wrong or ambiguous video-codecs variant (requested={video}, plain={plain}, track={track})",
    )


VIDEO_WRITER = "src/graphwar_video_writer.rs"
REQUIRED_COMPAT_LINUX = frozenset({
    "compat/math/mod.rs",
    "compat/math/elf_math.rs",
    "compat/runtime/bot_workers.rs",
    "compat/runtime/linux_signals.rs",
})
REQUIRED_COMPAT_MACOS = frozenset({"compat/runtime/bot_workers.rs"})
REQUIRED_COMPAT_ANDROID = frozenset({"compat/runtime/bot_workers.rs"})
REQUIRED_COMPAT_WINDOWS = frozenset({
    "compat/math/mod.rs",
    "compat/math/windows_math.rs",
    "compat/runtime/bot_workers.rs",
})
REQUIRED_COMPAT_PORTABLE_MINGW = frozenset({"compat/runtime/bot_workers.rs"})

INPUTS = (
    ".gitattributes",
    ".gitignore",
    "Cargo.toml",
    "Cargo.lock",
    "README.md",
    "build.cmd",
    "build.sh",
    "play.cmd",
    "rsc/MANIFEST.tsv",
    "src",
    "client",
    "compat",
    "build_support",
)


def check_tree(root: Path, *, checkout: bool = False):
    if not checkout and os.path.lexists(root / ".git"):
        raise ValueError("unexpected input in clean player tree: .git")
    for name in INPUTS:
        if not (root / name).exists():
            raise ValueError(f"missing player input {name}")
    for name in (
        "re",
        ".reference",
        ".gw2-build",
        "target",
        "client/assets",
        "client/sounds",
        "client/.godot",
        "client/libgw2_rebuild.so",
        "client/libgw2_rebuild.dylib",
        "client/gw2_rebuild.dll",
    ):
        if os.path.lexists(root / name):
            raise ValueError(f"unexpected input in clean player tree: {name}")
    for alias in root.rglob("*"):
        if alias.is_symlink() and not alias.resolve(strict=True).is_relative_to(
            root.resolve()
        ):
            raise ValueError(f"external source link: {alias}")


def _dep_path(value: str) -> PurePosixPath:
    """Normalize paths lexically. The standalone build removes its staging tree."""
    path = value.replace("\\", "/")
    if re.match(r"^[A-Za-z]:/", path):
        # Preserve the volume root when normalizing X:/ and X:/../src.
        return PurePosixPath((path[:2] + posixpath.normpath(path[2:])).lower())
    path = posixpath.normpath(path)
    if path.startswith("//"):
        # Match pathlib's Windows spelling. casefold() merges distinct
        # names, for example "Straße" and "Strasse".
        path = path.lower()
    return PurePosixPath(path)


def _check_live_file(value: str, expected: PurePosixPath, error: str) -> None:
    # The original spelling may traverse a symlink or a missing directory before "..".
    path = Path(value)
    require(path.is_file() and path.resolve() == Path(expected), f"{error}: {value}")


def direct_player_inputs(root: Path, library: Path) -> list[str]:
    """Bind one Cargo rule to this cdylib or its co-produced rlib."""
    dep = library.with_suffix(".d")
    for path in (library, dep):
        require(not path.is_symlink() and path.resolve() == path, f"unexpected build link: {path}")
        require(path.is_file(), f"missing {path.name}")
    text = dep.read_text(encoding="utf-8")
    # read_text already converts CRLF. Unicode line separators can be
    # part of a filename and are emitted literally by Cargo.
    rules = text.removesuffix("\n").split("\n")
    require(len(rules) == 1, "expected a single Cargo dep-info rule")
    lhs, sep, _ = rules[0].partition(": ")
    raw_output = re.sub(r"\\([ \t:])", r"\1", lhs)
    output = _dep_path(raw_output)
    require(
        sep and any(
            output == _dep_path(str(candidate))
            and candidate.is_file()
            and not candidate.is_symlink()
            for candidate in (library, library.with_name("libgw2_rebuild.rlib"))
        ),
        "unexpected dep-info output",
    )
    _check_live_file(raw_output, output, "unexpected dep-info output")
    return parse_dep_info_files(text, root, require_direct=True, live_inputs=True)


def parse_dep_info_files(
    dep_info_text: str, repo_root: Path = ROOT, *,
    require_staging: bool = False, require_direct: bool = False,
    live_inputs: bool = False,
) -> list[str]:
    """Read every Cargo prerequisite, including non-Rust files and escaped spaces.

    Direct builds can check file identity. Archived rules and deleted staging
    workspaces can only be checked lexically.
    """
    inputs: dict[str, PurePosixPath] = {}
    continued = re.sub(r"\\\r?\n", " ", dep_info_text)
    for line in re.split(r"\r?\n", continued):
        if not line.strip(" \t") or line.lstrip(" \t").startswith("#"):
            continue
        # A drive letter is followed by a slash. Only ASCII space and tab
        # delimit paths, including in directories with non-ASCII whitespace.
        rule = re.search(r":(?=[ \t]|$)", line)
        if not rule:
            raise ValueError(f"invalid dep-info rule: {line!r}")
        rhs = line[rule.end():]
        for token in re.findall(r"(?:\\[ \t]|[^ \t])+", rhs):
            raw = re.sub(r"\\([ \t:])", r"\1", token)
            inputs[raw] = _dep_path(raw)
    paths = inputs.values()

    # Cargo emits absolute paths. A separate clean copy can be outside this
    # checkout, even below a parent named "re". Never strip arbitrary suffixes
    # from each input separately, which could hide a second tree or re/ leak.
    root = _dep_path(str(repo_root))
    bases = {path.parent.parent for path in paths if path.parts[-2:] == ("src", "lib.rs")}
    if require_direct:
        if require_staging or bases != {root}:
            raise ValueError("expected Cargo prerequisites directly from the exported player source")
        if any(not path.is_relative_to(root) for path in paths):
            raise ValueError("unexpected player-build input outside the exported source")
    if require_staging and (
        len(bases) != 1
        or any(base.parent != root / ".gw2-build" or not base.name.startswith("player-") for base in bases)
    ):
        raise ValueError("expected Cargo prerequisites from the fresh player workspace")
    if live_inputs:
        for raw, path in inputs.items():
            _check_live_file(raw, path, "missing or linked input")
    if len(bases) == 1:
        base = next(iter(bases))
        absolute = base.is_absolute() or re.match(r"^[a-z]:(?:/|$)", str(base))
        if absolute and not base.is_relative_to(root / "re"):
            root = base
    return sorted({str(p.relative_to(root) if p.is_relative_to(root) else p) for p in paths})


def source_modules(root: Path) -> set[str]:
    """Select modules from the exported source. The full checkout cross-checks its ledger."""
    source = root / "src"
    names = set()
    for path in source.iterdir():
        require(path.is_file() and not path.is_symlink() and path.suffix == ".rs",
                f"unexpected source entry: {path.name}")
        names.add("src/" + path.name)
    require("src/lib.rs" in names, "missing src/lib.rs")
    names.remove("src/lib.rs")
    require(len(names) == 82 and VIDEO_WRITER in names, "expected 82 player modules")
    return names


def player_input_errors(
    files: Iterable[str], modules: set[str], *,
    video_codecs: bool = False, windows: bool = False, macos: bool = False,
    android: bool = False, portable_mingw: bool = False,
) -> list[str]:
    """Verify an exact platform profile against the selected module set."""
    if sum((windows, macos, android)) > 1:
        raise ValueError("conflicting platform selections")
    if portable_mingw and (not windows or video_codecs):
        raise ValueError("portable MinGW requires Windows without video codecs")
    if not video_codecs:
        modules = modules - {VIDEO_WRITER}
    compat = REQUIRED_COMPAT_WINDOWS if windows else REQUIRED_COMPAT_LINUX
    if portable_mingw:
        compat = REQUIRED_COMPAT_PORTABLE_MINGW
    elif macos:
        compat = REQUIRED_COMPAT_MACOS
    elif android:
        compat = REQUIRED_COMPAT_ANDROID
    required = {"src/lib.rs"} | modules | compat
    actual = set(files)
    errors = []
    if not actual:
        return ["empty player-build dep-info: no prerequisites"]
    if extra := sorted(actual - required):
        errors.append(f"unexpected player-build dep-info inputs (re/ is forbidden): {extra}")
    if missing := sorted(required - actual):
        errors.append(f"missing player-build dep-info inputs: {missing}")
    return errors
