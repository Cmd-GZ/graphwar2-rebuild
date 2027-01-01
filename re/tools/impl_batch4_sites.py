"""Compare source locations separately from Rust impl ordinals for batch four."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from struct import unpack_from
from subprocess import check_output, run
from tempfile import TemporaryDirectory

from desktop_history import RUST, release_path, releases
from desktop_history_vm import Image, load_segments, location_rows, machine
from desktop_methods import mac_inputs
from impl_groups import ARCHS, ROOT, TAGS
from itch_reference import require
from naming_android import Elf64, rela_entries
from parser_boundaries import SITES

BASE = "ba41fda7444fb1c954f7fbba9d81bf3e5cb7b952"
MATH = "math_function"
AUDIO = "graphwar_audio_control"
EFFECT = "graphwar_effect_manager"
FUNCTION = "graphwar_function_manager"
PATH = "graphwar_path_calculator"
SHOWCASE = "player_showcase"
FILES = {
    f"src/{mod}.rs".encode(): mod
    for mod in (MATH, AUDIO, EFFECT, FUNCTION, PATH, SHOWCASE)
}


def located(rows, files=FILES):
    result = {m: [] for m in files.values()}
    for name, line, col in rows:
        result[files[name]].append((line, col))
    return {mod: sorted(loc) for mod, loc in result.items()}


def elf_locations(path, files=FILES):
    elf = Elf64(path)
    ro = elf.sec(".rodata")
    slots = elf.sec(".data.rel.ro")
    result = []
    for va, kind, _, ptr in rela_entries(elf, ".rela.dyn"):
        if kind != 8 or not slots["addr"] <= va <= slots["addr"] + slots["size"] - 24:
            continue
        size, line, col = unpack_from("<QII", elf.data, elf.va2off(va) + 8)
        if not ro["addr"] <= ptr <= ro["addr"] + ro["size"] - size:
            continue
        off = elf.va2off(ptr)
        name = elf.data[off : off + size]
        if name in files:
            result.append((name, line, col))
    return located(result, files)


def sources(text):
    lines = list(enumerate(text.splitlines(), 1))

    def at(token):
        hits = [i for i, s in lines if token in s]
        require(len(hits) == 1, ("operation", token, hits))
        return hits[0]

    order = [
        at(x)
        for x in (
            "self.tokens.remove(n)",
            "self.tokens.remove(0)",
            "Regex::new(TOKEN_PATTERN).unwrap()",
            "invalid => panic!",
            "RIGHT_BRACKET => panic!",
        )
    ]
    fine = [i for i, s in lines if "tokens[i] = " in s or "tokens.insert(i, " in s]
    require(
        len(fine) == 10
        and [i - fine[0] for i in fine] == [i - SITES[5][0] for i, _ in SITES[5:]],
        ("fine tune spacing", fine),
    )
    return order + fine


def inversions(lines):
    return sum(a >= b for i, a in enumerate(lines) for b in lines[i + 1 :])


def mac_rows():
    table = releases()
    for tag in TAGS:
        row = table[tag]
        data = release_path(row, RUST).read_bytes()
        require(sha256(data).hexdigest() == row["rust_sha256"], ("Mac digest", tag))
        parts = mac_inputs(data, tag)
        require(set(parts) == set(ARCHS), tag)
        for arch, blob in parts.items():
            img = Image(tag, arch, machine(arch == "arm64"), {}, 0, None, 0, "")
            load_segments(img.vm, blob)
            yield (
                tag,
                arch,
                located(
                    (name, line, col)
                    for name, line, col, _ in location_rows(img, FILES)
                ),
            )


def verify_sites(linux, before, after):
    require(linux[MATH] == SITES, "Linux math source anchors")
    require(
        [len(linux[k]) for k in FILES.values()] == [15, 16, 3, 12, 9, 18],
        "Linux location counts",
    )
    later = {**linux, EFFECT: [(64, 24), *linux[EFFECT]]}
    for tag, arch, mac in mac_rows():
        expected = later if tag in ("m57", "m60") else linux
        require(mac == expected, ("Mac source locations", tag, arch))
    require(before[EFFECT] == later[EFFECT], "player effects")
    for key in (AUDIO, EFFECT, FUNCTION):
        require(
            len(before[key]) == len(after[key]) == len(later[key])
            and before[key] == after[key],
            ("unexpected change", key),
        )
    require([c for _, c in before[PATH]] == [c for _, c in linux[PATH]], "path columns")
    require(after[PATH] == [(r + 7, c) for r, c in before[PATH]], "path order")
    require(
        len(before[SHOWCASE]) == 18
        and after[SHOWCASE]
        == [
            (r if r < 53 else 68 if r == 53 else r + 3, c) for r, c in before[SHOWCASE]
        ],
        "showcase movement",
    )
    for mod in FILES.values():
        print(
            mod,
            "Linux / player rows",
            len(linux[mod]),
            len(after[mod]),
            "same absolute locations",
            len(set(linux[mod]) & set(before[mod])),
            "->",
            len(set(linux[mod]) & set(after[mod])),
        )


def verify_math(src, locations, expected_inversions):
    operations = sources(src)
    require(inversions(operations) == expected_inversions, ("math order", operations))
    # The first compiled slot belongs to the token read before removal.
    # Compare the source operation and the compiler's slot independently.
    guard = [
        i
        for i, s in enumerate(src.splitlines(), 1)
        if "matches!(self.tokens[n], CONST(_))" in s
    ]
    require(guard == [operations[0] - 3], ("guard before removal", guard))
    sites = guard + operations[1:]
    require(sorted(sites) == [line for line, _ in locations], ("math slots", locations))
    print(
        "math source lines in original operation order",
        operations,
        expected_inversions,
        "inversions",
    )
    return [dict(locations)[line] for line in sites]


def verify_items(pair, source, rustc):
    target = pair / "target/release"
    deps = target / "deps"
    libs = []
    for crate in ("syn", "quote"):
        choices = []
        for lib in deps.glob(f"lib{crate}-*.rlib"):
            stem = lib.stem[3:]
            if crate == "syn":
                info = json.loads(
                    (target / ".fingerprint" / stem / "lib-syn.json").read_bytes()
                )
                if (
                    "full" not in json.loads(info["features"])
                    or "/syn-2." not in (deps / (stem + ".d")).read_text()
                ):
                    continue
            choices.append(lib)
        require(len(choices) == 1, ("expected one host dependency", crate, choices))
        libs.extend(["--extern", f"{crate}={choices[0]}"])

    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name, text in source.items():
            (work / name).write_text(text)
        binary = work / "impl_items"
        cmd = [
            rustc,
            "--edition=2021",
            Path(__file__).with_name("impl_items.rs"),
            "-L",
            f"dependency={deps}",
            *libs,
            "-o",
            binary,
        ]
        run([*cmd, "--test"], check=True)
        run([binary], check=True)
        run(cmd, check=True)
        run([binary, work, pair / "source/src", *source], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--batch4",
        type=Path,
        required=True,
        help="linux96v0 output of impl_batch4_build.sh",
    )
    parser.add_argument(
        "--rustc",
        type=Path,
        default=ROOT
        / ".reference/rust-1.96-comparison/rustup/toolchains/1.96.0-x86_64-unknown-linux-gnu/bin/rustc",
    )
    args = parser.parse_args()
    pair = args.batch4.resolve()
    original = ROOT / ".reference/game/libgraphwarrust.so"
    require(
        sha256(original.read_bytes()).hexdigest()
        == "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
        "Linux digest",
    )
    linux = elf_locations(original)
    before, after = (
        elf_locations(pair / f"{role}.so") for role in ("baseline", "candidate")
    )
    verify_sites(linux, before, after)
    source = {
        f"{mod}.rs": check_output(
            ["git", "show", f"{BASE}:src/{mod}.rs"], cwd=ROOT, text=True
        )
        for mod in FILES.values()
    }
    previous = verify_math(source["math_function.rs"], before[MATH], 12)
    current = verify_math(
        (pair / "source/src/math_function.rs").read_text(), after[MATH], 0
    )
    require(previous == current, "operation column drift")
    verify_items(pair, source, args.rustc)


if __name__ == "__main__":
    main()
