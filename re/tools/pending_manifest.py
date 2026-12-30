"""Check an entire C-41 build directory, including linked files and their compiler logs."""

import argparse
from hashlib import sha256
from pathlib import Path
import re

BASE = "36a237162b438b662559ed6a1d5ad6176414f92a"
UNITS = {
    f"unit/{case}{suffix}"
    for case in ("cgu1", "cgu4", "cgu8", "off4", "off8", "off16")
    for suffix in (".so", "-remark")
}
MODES = {"plain": "", "early": "-early", "late": "-late", "both": "-both"}
SERIES = (
    UNITS
    | {"remark", "remark.so"}
    | {
        item
        for mode, suffix in MODES.items()
        for item in (mode + ".so", "traced" + suffix + ".so", "dumps" + suffix)
    }
)


def check_group(group, expected=SERIES, *, only=None):
    """Verify the exact inventory before opening any paths from the manifest."""
    manifest = group / "SHA256SUMS"
    rows = {}
    data = manifest.read_bytes().decode("ascii")
    for line in data.splitlines(keepends=True):
        match = re.fullmatch(r"([0-9a-f]{64})  ([a-zA-Z0-9./-]+)\n", line)
        if not match or match[2] in rows:
            raise ValueError(f"invalid or duplicate row in {manifest}")
        rows[match[2]] = match[1]
    if set(rows) != expected:
        raise ValueError(
            f"wrong inventory in {manifest}: {sorted(set(rows) ^ expected)}"
        )
    chosen = expected if only is None else set(only)
    if not chosen or not chosen <= expected:
        raise ValueError(f"invalid inventory selection in {manifest}")
    for name in sorted(chosen):
        path = group / name
        if sha256(path.read_bytes()).hexdigest() != rows[name]:
            raise ValueError(f"checksum mismatch: {path}")
    return rows


def check_series(group):
    rows = check_group(group)
    if len({rows[f"{mode}.so"] for mode in MODES}) != len(MODES):
        raise ValueError(f"duplicate scheduler output in {group}")
    for mode, suffix in MODES.items():
        if rows[f"{mode}.so"] != rows[f"traced{suffix}.so"]:
            raise ValueError(f"wrong traced output for {mode} in {group}")
    if rows["plain.so"] != rows["remark.so"]:
        raise ValueError(f"wrong remark output in {group}")
    return rows


def check_matrix(paths, *, legacy):
    """Bind each argument to the corresponding slot of one complete build series."""
    names = tuple(f"{mode}.so" for mode in MODES)
    if tuple(path.name for path in paths) != names:
        raise ValueError(f"expected scheduler roles in order: {' '.join(names)}")
    group = paths[0].parent.resolve(strict=True)
    if legacy and group.name != "legacy":
        raise ValueError("expected the legacy/ scheduler series")
    for path in paths:
        if path.resolve(strict=True) != group / path.name:
            raise ValueError(f"scheduler role outside the same build series: {path}")
    check_base(group.parent if legacy else group)
    check_series(group)


def check_base(root):
    if (root / "base").read_bytes() != (BASE + "\n").encode():
        raise ValueError("wrong source commit")


def check_products(root, samples):
    """Bind a selected API, toolchain and binary to their control-set manifest."""
    check_base(root)
    for prefix in ("", "legacy", "ctrl"):
        names = {
            Path(r[0]).name
            for r in samples.values()
            if Path(r[0]).parent == Path(prefix)
        }
        check_group(root / prefix, names if prefix == "ctrl" else SERIES, only=names)


def check(root):
    from pending_boundaries import SAMPLES, image, methods

    if not __debug__:
        raise RuntimeError("assertions required")
    check_base(root)
    ctrl = {
        Path(row[0]).name: row for row in SAMPLES.values() if row[0].startswith("ctrl/")
    }
    symbols = set()
    for directory, profile in (("", "99c"), ("legacy", "96b"), ("ctrl", None)):
        group = root / directory
        rows = check_series(group) if profile else check_group(group, set(ctrl))
        for name, digest in rows.items():
            if not name.endswith(".so"):
                continue
            path = group / name
            _, rust, ndk, style, *level = SAMPLES[profile] if profile else ctrl[name]
            revision = {"r27c": "12479018", "r27-beta2": "11902837"}[ndk]
            info = image(path)[2]
            assert info == (level[0] if level else 24, rust, ndk, revision), (
                path,
                info,
            )
            assert methods(path)[1] == style, path
            symbols.add(digest)
    assert len(symbols) == 25
    print("PASS 57 files, 35 outputs, 25 distinct libraries")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--check", action="store_true", required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions required")
    check(args.dir)
