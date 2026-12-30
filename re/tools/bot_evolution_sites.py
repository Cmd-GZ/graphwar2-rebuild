"""Verify evolution checks and their enclosing functions in five originals and ELF players."""

import argparse
from hashlib import sha256
from pathlib import Path
import re
import struct
import subprocess

from arm64_sym import Elf as Arm, pretty
from bot_profile_sites import decode, references, WINDOWS, PE
from bot_score_sites import ANDROID_SHA
from linux_oracle import REF_DIR, SHA256, _require as check
from loc_xrefs import Elf
from macos_symbols import Mach, slices
from macos_worker_check import AI
from player_machine import player_elf_machines

FILE = b"src/graphwar_function_evolutionator.rs"
SCORE = "score_function"
NORMAL = "calculate_functions"
DIFF = "calculate_functions_old"
CHECKS = {
    "new": ("new-fn", "new-pos", "new-life", "new-turn", "new-team"),
    NORMAL: ("normal-pos", "normal-team", "replace"),
    DIFF: ("diff-fn", "initial", "diff-pos", "diff-team"),
    SCORE: ("clear", "install", "shooter", "hit", "miss"),
}
SORT = ("normal-sort", "diff-sort")
ORIGINAL = dict(
    zip(
        (*CHECKS["new"], *CHECKS[NORMAL], *CHECKS[DIFF], *CHECKS[SCORE], *SORT),
        [
            (67, 70),
            (69, 61),
            (70, 62),
            (71, 62),
            (72, 62),
            (106, 48),
            (107, 49),
            (188, 50),
            (203, 54),
            (211, 32),
            (236, 52),
            (237, 53),
            (306, 35),
            (307, 35),
            (310, 50),
            (323, 61),
            (331, 61),
            (169, 94),
            (273, 90),
        ],
        strict=True,
    )
)


def player_sites(text):
    """Match semantic anchors, not absolute line numbers or total counts."""
    hits = {}
    for line, s in enumerate(text.splitlines(), 1):
        if s.strip().startswith("//") or ".unwrap()" not in s:
            continue
        pos = (line, s.index(".unwrap()") + 2)
        anchor = s.split(".unwrap()")[0]
        hits.setdefault(anchor.strip(), []).append(pos)

    def at(fragment, n=1):
        result = [p for s, ps in hits.items() if fragment in s for p in ps]
        check(len(result) == n, (fragment, result))
        return result

    sites = {}
    for key, name in zip(
        CHECKS["new"], ("functions", "positions", "life", "turn", "teams"), strict=True
    ):
        [sites[key]] = at(f"Mutex::new({name}.lock()")
    sites["normal-pos"], sites["diff-pos"] = at("self.positions.lock()", 2)
    (
        sites["normal-team"],
        sites["shooter"],
        sites["hit"],
        sites["miss"],
        sites["diff-team"],
    ) = sorted(at("self.teams.lock()", 5))
    sites["clear"], sites["install"], sites["diff-fn"] = sorted(
        at("self.functions.lock()", 3)
    )
    [sites["replace"]] = at("out.get_mut(rank)")
    [sites["initial"]] = at("function = initial")
    for key, name in zip(SORT, ("out", "candidates"), strict=True):
        [sites[key]] = at(f"{name}.sort_by(|a, b| b.score.partial_cmp(&a.score)")
    check(sites.keys() == ORIGINAL.keys() and len(set(sites.values())) == 19, sites)
    return sites


def compare(label, sites, actual, by_method, *, elided=False, player=False):
    missing = {"replace"} if elided else set()
    check(not elided or player, "unexpected elision in reference")
    expected = {p for k, p in sites.items() if k not in missing}
    check(
        set(actual) == expected,
        (label, "missing", expected - set(actual), "extra", set(actual) - expected),
    )
    check(by_method.keys() == CHECKS.keys(), (label, by_method.keys()))
    for name, owned in CHECKS.items():
        found = sorted(by_method[name])
        if player and name in (NORMAL, DIFF):
            # A sort can also inline a comparison in the surrounding method.
            own_sort = sites["diff-sort" if name == DIFF else "normal-sort"]
            found = [x for x in found if x != own_sort]
        want = sorted(sites[key] for key in owned if key not in missing)
        check(found == want, (label, name, found, want))


def verify(label, locs, methods, arm=False, *, player=None, elided=False):
    refs = {}
    for name, pc, data in methods:
        check(name not in refs, (label, name, hex(pc)))
        refs[name] = [
            locs[x] for x in references(decode(data, pc, arm), arm) if x in locs
        ]
    compare(
        label,
        ORIGINAL if player is None else player,
        locs.values(),
        refs,
        elided=elided,
        player=player is not None,
    )
    print(
        label,
        "slots",
        len(locs),
        "distinct",
        len(set(locs.values())),
        "replace",
        not elided,
        refs,
    )


def locations(read, pairs):
    return {
        p: struct.unpack("<II", read(p + 16, 8))
        for p, q in pairs
        if read(q, len(FILE)) == FILE and read(p + 8, 8) == struct.pack("<Q", len(FILE))
    }


def elf(path, arm, sites=None, elided=False):
    e = Arm(path) if arm else Elf(path)
    digest = sha256(e.data).hexdigest()
    if sites is None:
        check(digest == (ANDROID_SHA if arm else SHA256), "reference image")
    label = ("ARM64" if arm else "Linux") + " " + digest
    if arm:
        s = e.secs[".rela.dyn"]
        pairs = (
            (p, q)
            for p, t, q in struct.iter_unpack(
                "<QQq", e.data[s["off"] : s["off"] + s["size"]]
            )
            if t == 1027
        )
    else:
        pairs = e.relative_relocs().items()
    locs = locations(e.read, pairs)
    if sites is None and not arm:
        bounds = (0x51A750, 0x51B440, 0x51D080, 0x51EB90, 0x51FC30)
        methods = [
            (name, p, e.read(p, q - p))
            for name, p, q in zip(
                (SCORE, NORMAL, DIFF, "new"), bounds[:-1], bounds[1:], strict=True
            )
        ]
    else:
        methods = []
        crate = "gw2_rebuild" if sites is not None else "graphwarrust"
        pat = rf"^(\w+)\s+(\w+)\s+[tT]\s+<?{crate}::graphwar_function_evolutionator::GraphwarFunctionEvolutionator>?::([^:]+)$"
        for row in subprocess.check_output(
            ["nm", "-S", "-C", "--defined-only", path], text=True
        ).splitlines():
            m = re.match(pat, row)
            if m and m[3] in CHECKS:
                p, n = int(m[1], 16), int(m[2], 16)
                methods.append((m[3], p, e.read(p, n)))
    verify(label, locs, methods, arm, player=sites, elided=elided)


def originals():
    elf(REF_DIR / "game/libgraphwarrust.so", False)
    elf(REF_DIR / "steam/android-2.0.60/libgraphwarrust.so", True)
    for arch, data in slices().items():
        mach = Mach(arch, data)
        locs = {
            p.start(): struct.unpack_from("<II", data, p.start() + 16)
            for s in re.finditer(re.escape(FILE), data)
            for p in re.finditer(
                re.escape(struct.pack("<QQ", s.start(), len(FILE))), data
            )
        }
        methods = []
        for op in CHECKS:
            p = mach.one(AI + op)
            methods.append((op, p, mach.span(p)))
        verify("macOS-" + arch, locs, methods, arch == "arm64")
    e = PE(REF_DIR / "windows/graphwarrust-2.0.60.dll")
    check(sha256(e.data).hexdigest() == WINDOWS["2.0.60"], "Windows image")
    locs = locations(e.read, ((s, e.u64(s)) for t, s in e.relocs() if t == 10))
    s = e.sec(".text")
    sizes = {e.image_base + p: q - p for p, q in e.pdata_funcs()}
    methods = []
    for n, pc, idx, *_ in e.symbols():
        if idx != s["idx"] or "graphwar_function_evolutionator" not in n:
            continue
        m = re.match(
            r"^graphwarrust::graphwar_function_evolutionator::GraphwarFunctionEvolutionator::([^:]+)::",
            pretty(n),
        )
        if m and m[1] in CHECKS:
            p = e.image_base + s["vaddr"] + pc
            methods.append((m[1], p, e.read(p, sizes[p])))
    verify("Windows", locs, methods)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument(
        "--elided-replacement",
        type=Path,
        action="append",
        default=[],
        help="Require exactly the replacement check to be absent.",
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=Path(__file__).resolve().parents[2] / FILE.decode(),
    )
    args = parser.parse_args()
    check(__debug__, "assertions disabled")
    machines = player_elf_machines(args.player, args.elided_replacement)
    originals()
    if machines:
        sites = player_sites(args.source.read_text())
        for path, machine in machines.items():
            elf(path, machine == 183, sites, path in args.elided_replacement)
    print("PASS five reference images and", len(machines), "players")


if __name__ == "__main__":
    main()
