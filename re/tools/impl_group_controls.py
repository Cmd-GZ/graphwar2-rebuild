"""Compile small Rust controls for interpreting the raw symbols in impl_groups.py."""

import argparse
from pathlib import Path
import re
from subprocess import check_output
from tempfile import TemporaryDirectory

from itch_reference import require

FIRST = "impl First { #[inline(never)] pub fn first(&self) -> u8 { 1 } }"
LAST = "impl Last { #[inline(never)] pub fn last(&self) -> u8 { 2 } }"
IMPL = "impl Mid { #[inline(never)] pub fn middle(&self) -> u8 { 3 } }"
TRAIT = "impl Default for Mid { fn default() -> Self { Mid } }"
# How many explicit impls before the next item in this module?
CASES = {
    "structure": ("pub struct Mid;", 0),
    "derive": ("#[derive(Debug, Clone, PartialEq, Eq, Default)] pub struct Mid;", 0),
    "serde": ("#[derive(serde::Serialize, serde::Deserialize)] pub struct Mid;", 0),
    "disabled": ("pub struct Mid; #[cfg(any())] " + IMPL, 0),
    "generated": (
        "pub struct Mid; macro_rules! add { () => {" + IMPL + "} } add!();",
        0,
    ),
    "child": ("pub mod child { pub struct Mid; " + IMPL + " }", 0),
    "direct": ("pub struct Mid; " + IMPL, 1),
    "trait": ("pub struct Mid; " + TRAIT, 1),
    "empty": ("pub struct Mid; impl Mid {}", 1),
    "disabled_method": ("pub struct Mid; impl Mid { #[cfg(any())] fn unused() {} }", 1),
    "generic": ("pub struct Mid<T>(T); impl<T> Mid<T> {}", 1),
    "two": ("pub struct Mid; " + TRAIT + IMPL, 2),
}
MARKS = ("M", "Ms_", "Ms0_", "Ms1_")
METHOD = re.compile(
    r"^_RNv(M(?:s[0-9A-Za-z]*_)?)NtCs[0-9A-Za-z]+_6sample7case(\d{3})"
    r"NtB[0-9A-Za-z]*_(5First5first|4Last4last|3Mid6middle)$"
)


def examples():
    text = []
    expected = {}
    for label, (snippet, shift) in CASES.items():
        for position in range(3):
            items = [FIRST, LAST]
            items.insert(position, snippet)
            i = len(text)
            text.append(
                f"pub mod case{i:03} {{ pub struct First; pub struct Last; "
                + "\n".join(items)
                + " }"
            )
            expected[i, "5First5first"] = MARKS[shift if position == 0 else 0]
            expected[i, "4Last4last"] = MARKS[1 + (shift if position < 2 else 0)]
            if label == "generated":
                expected[i, "3Mid6middle"] = MARKS[2]
            if label in ("direct", "two"):
                expected[i, "3Mid6middle"] = MARKS[position + shift - 1]
    return "\n".join(text), expected


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--rustc", type=Path, required=True)
    parser.add_argument(
        "--deps", type=Path, required=True, help="matching player target/release/deps"
    )
    args = parser.parse_args()
    libs = sorted(args.deps.glob("libserde-*.rlib"))
    require(libs, "missing matching serde rlib")
    source, expected = examples()
    print(check_output([args.rustc, "--version"], text=True).strip(), libs[0].name)
    with TemporaryDirectory() as tmp:
        obj = Path(tmp) / "symbols.o"
        for level in (0, 3):
            check_output(
                [
                    args.rustc,
                    "--crate-name",
                    "sample",
                    "--edition=2021",
                    "--crate-type=lib",
                    "-Csymbol-mangling-version=v0",
                    "-Ccodegen-units=1",
                    f"-Copt-level={level}",
                    "-Dwarnings",
                    "-L",
                    f"dependency={args.deps}",
                    "--extern",
                    f"serde={libs[0]}",
                    "--emit=obj",
                    "-o",
                    obj,
                    "-",
                ],
                input=source,
                text=True,
            )
            found = {}
            for line in check_output(
                ["nm", "--defined-only", "-P", obj], text=True
            ).splitlines():
                match = METHOD.fullmatch(line.split()[0])
                if match:
                    key = int(match[2]), match[3]
                    require(key not in found, ("duplicate", key))
                    found[key] = match[1]
            require(
                found == expected,
                ("unexpected impl order", level, found.items() ^ expected.items()),
            )
            print(level, len(CASES) * 3, "placements", len(found), "method marks")


if __name__ == "__main__":
    main()
