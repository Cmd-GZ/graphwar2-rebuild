"""Identify explicit impl groups using raw v0 symbols from the supplied Mac releases.

Keep only unique, non-generic, unaliased inherent methods in their own file.
An ordinal is not a source line or a complete account of the original impls.
"""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
import subprocess

from desktop_history import RUST, releases, release_path
from desktop_methods import apple, mac_inputs
from itch_reference import require
from linux_history_names import ROOT, demangle
from macos_symbols import normalize_path
from pending_state_history import check_producer

TAGS = ("m53a", "m53b", "m54", "m56", "m57", "m60")
ARCHS = ("x86_64", "arm64")
LEDGER = Path(__file__).resolve().parents[1] / "fixtures/impl_groups.tsv"
# An inherent impl nested in the module. The type path reuses that same
# module. Check the length prefixes independently of the demangled names.
PREFIX = re.compile(r"_RNv(M(?:s[0-9a-zA-Z]*_)?)NtCs[0-9a-zA-Z]+_")
BACKREF = re.compile(r"NtB[0-9a-zA-Z]*_")
MODULES = {p.stem for p in (ROOT / "src").glob("*.rs")} - {"lib"}


def field(name):
    return str(len(name)) + name


def mark(raw, crate, key):
    prefix = PREFIX.match(raw)
    if not prefix:
        return None
    module, owner, method = key
    head = field(crate) + field(module)
    if not raw.startswith(head, prefix.end()):
        return None
    ref = BACKREF.match(raw, prefix.end() + len(head))
    if not ref or raw[ref.end() :] != field(owner) + field(method):
        return None
    return prefix[1]


def methods(items, listing, crate):
    direct = re.compile(
        rf"<{crate}::([a-z][a-z0-9_]*)::([A-Z][A-Za-z0-9_]*)>::([a-z][a-z0-9_]*)"
    )
    count = Counter(
        int(a, 16) for a in re.findall(r"^([0-9a-fA-F]+) [tT] ", listing, re.M)
    )
    require(items and all(count[a] for a, *_ in items), "missing code addresses")
    llvm = subprocess.check_output(
        ["llvm-cxxfilt"],
        input="".join(f"{s[-1]}\n" for s in items),
        text=True,
    ).splitlines()
    groups = defaultdict(list)
    for item, symbol, alt in zip(items, demangle(items), llvm, strict=True):
        # A second clone or generic overload also makes the key ambiguous.
        name = re.split(r"\.llvm\.|\.cold(?:\.|$)|::<", symbol.name, maxsplit=1)[0]
        match = direct.fullmatch(name)
        if not match or match[1] not in MODULES:
            continue
        key = match.groups()
        group = mark(item[-1], crate, key)
        found = None
        if group and count[symbol.addr] == 1:
            require(
                normalize_path(alt) == symbol.name, ("demanglers disagree", key, alt)
            )
            found = group, symbol.addr
        groups[key].append(found)
    kept = {k: v[0] for k, v in groups.items() if len(v) == 1 and v[0] is not None}
    require(kept, ("no direct v0 methods", crate))
    return kept


def reference():
    refs = {}
    table = releases()
    for tag in TAGS:
        row = table[tag]
        data = release_path(row, RUST).read_bytes()
        require(sha256(data).hexdigest() == row["rust_sha256"], ("Mac digest", tag))
        slices = mac_inputs(data, tag)
        require(set(slices) == set(ARCHS), ("slices", tag))
        for arch in ARCHS:
            blob = slices[arch]
            # apple checks the complete project subset against LC_FUNCTION_STARTS.
            raw = apple(blob, False)
            listing = subprocess.check_output(
                ["llvm-nm", "--defined-only", "-"], input=blob
            )
            refs[tag, arch] = methods(raw, listing.decode(), "graphwarrust")
    return refs


def summarize(refs):
    names = list((tag, arch) for tag in TAGS for arch in ARCHS)
    require(set(refs) == set(names), "reference coverage")
    keys = set.union(*(set(d) for d in refs.values()))
    shared = set.intersection(*(set(d) for d in refs.values()))
    comparisons = sum(
        len(refs[tag, arch].keys() & refs["m60", arch].keys())
        for tag, arch in names
        if tag != "m60"
    )
    require(
        (len(keys), len(shared), comparisons) == (410, 342, 3576), "historical coverage"
    )
    lines = [
        [
            "module",
            "owner",
            "method",
            "group",
            *(f"{tag}_{arch}" for tag, arch in names),
        ]
    ]
    for key in sorted(keys):
        groups = {d[key][0] for d in refs.values() if key in d}
        require(len(groups) == 1, ("different groups", key, groups))
        lines.append(
            [
                *key,
                *groups,
                *(hex(refs[n][key][1]) if key in refs[n] else "-" for n in names),
            ]
        )
    print(
        "Reference keys",
        len(keys),
        "in all slices",
        len(shared),
        "matches to 60",
        comparisons,
    )
    return "".join("\t".join(row) + "\n" for row in lines)


def player(path):
    data = path.read_bytes()
    check_producer("linux96v0", data)
    require(
        data.startswith(b"\x7fELF\x02\x01") and data[18:20] == b"\x3e\0", "ELF64 x86-64"
    )
    listing = subprocess.check_output(["llvm-nm", "--defined-only", path], text=True)
    raw = re.findall(r"^([0-9a-fA-F]+) [tT] (\S*gw2_rebuild\S*)$", listing, re.M)
    entries = [(int(a, 16), 0, "FUNC", name) for a, name in raw]
    return methods(entries, listing, "gw2_rebuild")


# The two Mac targets are independent controls. Do not count methods seen
# in only one target, in older releases, or only on the player side.
CHANGES = {
    ("GraphwarBackend", "Ms0_", "M"): 13,
    ("GraphwarGameStateManager", "Ms0_", "M"): 4,
    ("GraphwarGameStateManager", "Ms1_", "M"): 27,
    ("GraphwarObstacleManager", "Ms0_", "Ms_"): 8,
    ("GraphwarPlayerConfig", "Ms_", "M"): 8,
    ("GraphwarTurnData", "Ms_", "M"): 2,
    ("GraphwarTurnManager", "Ms0_", "Ms_"): 10,
}


@dataclass(frozen=True)
class Comparison:
    changes: dict
    extra: dict
    retained: int
    unmatched: int


FIRST = Comparison(
    CHANGES,
    {
        ("GraphwarBackend", "Ms0_", "M"): {"is_paused"},
        ("GraphwarObstacleManager", "Ms0_", "Ms_"): {"generate_obstacles"},
        ("GraphwarTurnManager", "Ms0_", "Ms_"): {
            "initialize_players_turns",
            "initialize_soldiers_turns",
            "set_end_of_turn_tick",
            "set_turn",
        },
        ("GraphwarGameStateManager", "Ms0_", "M"): {"initial"},
        ("GraphwarGameStateManager", "Ms1_", "M"): {
            "queue_end_turn_trigger",
            "set_lock",
        },
    },
    146,
    103,
)
MANAGERS = Comparison(
    {
        ("GraphwarPlanePosManager", "Ms1_", "Ms0_"): 6,
        ("GraphwarComputerPlayerManager", "Ms3_", "M"): 5,
        ("GraphwarColorManager", "Ms_", "M"): 5,
        ("GraphwarFunctionEvolutionator", "Ms2_", "M"): 4,
        ("GraphwarEvent", "Ms_", "M"): 3,
        ("GraphwarGameRecorder", "Ms_", "M"): 3,
    },
    {
        ("GraphwarComputerPlayerManager", "Ms3_", "M"): {"add_computer_player"},
        ("GraphwarGameRecorder", "Ms_", "M"): {"save_game_text"},
        ("EventInfo", "M", "Ms_"): {"to_json_line"},
    },
    218,
    77,
)


def compare(refs, before, after, plan=FIRST):
    x, a = (refs["m60", arch] for arch in ARCHS)
    require(
        before.keys() == after.keys() and len(before) == 366,
        "changed direct method set",
    )
    common = x.keys() & a.keys() & before.keys()
    require(len(common) == 321, "shared method set")
    status = Counter()
    aligned = Counter()
    extras = defaultdict(set)
    for key in sorted(before):
        old, new = before[key][0], after[key][0]
        group = key[1], old, new
        if key in common:
            target = x[key][0]
            require(a[key][0] == target, ("Apple disagreement", key))
            status[old == target, new == target] += 1
            if old != new:
                require(new == target, ("changed but not aligned", key))
                aligned[group] += 1
        elif old != new:
            extras[group].add(key[2])
    require(
        aligned == plan.changes and extras == plan.extra,
        ("changed groups", aligned, extras),
    )
    require(
        status
        == {
            (True, True): plan.retained,
            (False, False): plan.unmatched,
            (False, True): sum(plan.changes.values()),
        },
        status,
    )
    return aligned, status


def controls(refs, before, after, plan=FIRST):
    keys = list(before)
    same = next(k for k in keys if before[k][0] == after[k][0])
    moved = next(k for k in keys if before[k][0] != after[k][0])
    for label, changes in (
        ("missing", {same: None}),
        (
            "missing and replaced",
            {same: None, ("test", "Unknown", "fake"): after[same]},
        ),
        ("retained wrong mark", {moved: before[moved]}),
        ("unexpected movement", {same: ("MsZZ_", after[same][1])}),
    ):
        candidate = dict(after)
        for key, value in changes.items():
            if value is None:
                del candidate[key]
            else:
                candidate[key] = value
        try:
            compare(refs, before, candidate, plan)
        except ValueError:
            continue
        raise ValueError(("accepted negative", label))
    print("Rejected 4 altered player tables")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    trial = parser.add_mutually_exclusive_group()
    trial.add_argument(
        "--managers", type=Path, help="Linux 1.96 v0 output from manager_order_build.sh"
    )
    trial.add_argument(
        "--pair", type=Path, help="Linux 1.96 v0 output of the five-module comparison"
    )
    args = parser.parse_args()
    refs = reference()
    actual = summarize(refs).encode()
    if path := args.pair or args.managers:
        plan = FIRST if args.pair else MANAGERS
        before = player(path / "baseline.so")
        after = player(path / "candidate.so")
        aligned, status = compare(refs, before, after, plan)
        for group, n in sorted(aligned.items()):
            print(*group, n)
        print("Matched before/after versus both 2.0.60 slices", status)
        controls(refs, before, after, plan)
    else:
        print("NOT RUN: player comparison")
    if args.write:
        LEDGER.write_bytes(actual)
    else:
        require(LEDGER.read_bytes() == actual, "Mac impl ordinal ledger drift")


if __name__ == "__main__":
    main()
