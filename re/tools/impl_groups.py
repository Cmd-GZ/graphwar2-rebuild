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


# This generic symbol exposes the constructor even when the method itself
# has no stand-alone body. Keep it outside the direct-method denominator.
CTOR = re.compile(
    r"13new_cyclic_inNCNv(M(?:s[0-9A-Za-z]*_)?)B[0-9A-Za-z]+_B[0-9A-Za-z]+_3new0EB[0-9A-Za-z]+_$"
)


def check_constructor(listing, crate, expected):
    owner = f"{crate}::graphwar_function_manager::GraphwarFunctionManager"
    name = (
        f"<alloc::rc::Rc<core::cell::RefCell<{owner}>>>::new_cyclic_in::"
        f"<<{owner}>::new::{{closure#0}}>"
    )
    items = re.findall(
        r"^[0-9a-fA-F]+ [tT] _?(_R\S*25graphwar_function_manager\S*13new_cyclic_in\S*)$",
        listing,
        re.M,
    )
    require(len(items) == 1, ("constructor count", len(items)))
    raw = items[0]
    decoded = subprocess.check_output(["llvm-cxxfilt", raw], text=True).strip()
    require(decoded == name, ("constructor name", decoded))
    m = CTOR.search(raw)
    require(m is not None and m[1] == expected, ("constructor mark", expected, raw))


def ios_constructors():
    import ios_history_names as ios

    for version in (54, 56, 57, 60):
        image, ranges = ios.metadata(version)
        ios.names(version, ranges)
        listing = subprocess.check_output(
            ["llvm-nm", "--defined-only", "-"], input=image
        ).decode()
        check_constructor(listing, "graphwarrust", "Ms0_")
    print("4 iOS symbol tables contain the manager constructor mark Ms0_")


def reference(*, constructors=False):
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
            if constructors:
                check_constructor(listing.decode(), "graphwarrust", "Ms0_")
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


def player(path, *, constructor=None, profile="linux96v0"):
    data = path.read_bytes()
    check_producer(profile, data)
    require(
        data.startswith(b"\x7fELF\x02\x01") and data[18:20] == b"\x3e\0", "ELF64 x86-64"
    )
    listing = subprocess.check_output(["llvm-nm", "--defined-only", path], text=True)
    if constructor:
        check_constructor(listing, "gw2_rebuild", constructor)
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
    direct: int = 366
    shared: int = 321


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
BATCH3 = Comparison(
    {
        ("GraphwarCampaignControl", "Ms_", "M"): 3,
        ("GraphwarCrashReporter", "Ms1_", "M"): 1,
        ("GraphwarFunctionInput", "Ms0_", "M"): 8,
        ("GraphwarFunctionInput", "Msd_", "M"): 1,
        ("GraphwarFunctionInput", "Msd_", "Msb_"): 2,
        ("GraphwarLevelManager", "Ms0_", "M"): 2,
        ("GraphwarModeManager", "Ms_", "M"): 2,
        ("GraphwarPlane", "Ms_", "M"): 2,
        ("GraphwarPlane", "Msb_", "Msa_"): 1,
        ("GraphwarPlayScreenControl", "Ms_", "M"): 2,
        ("GraphwarPlayerScreenControl", "Ms0_", "M"): 4,
        ("GraphwarReplayScreenControl", "Ms_", "M"): 3,
        ("GraphwarServerBrokerHandler", "Ms1_", "M"): 5,
        ("GraphwarShotCalculator", "Ms0_", "M"): 1,
        ("GraphwarTextureLoader", "Ms_", "M"): 1,
    },
    {
        ("BrokerFailure", "Ms_", "Ms0_"): {"report"},
        ("GraphwarFunctionInput", "Ms_", "M"): {"root_node"},
        ("GraphwarModeManager", "Ms_", "M"): {
            "set_axis_mode",
            "set_function_mode",
            "set_time_mode",
        },
    },
    243,
    39,
    direct=373,
    shared=320,
)

BATCH4 = Comparison(
    {
        ("EffectAudioData", "Ms_", "Ms1_"): 1,
        ("GraphwarEffectManager", "M", "Ms_"): 2,
        ("GraphwarFunctionData", "M", "Ms_"): 3,
        ("GraphwarFunctionManager", "Ms_", "Ms0_"): 6,
        ("GraphwarPathCalculator", "M", "Ms_"): 1,
        ("MathFunction", "Ms0_", "M"): 1,
        ("PlayerShowcase", "Ms9_", "Msa_"): 1,
    },
    {
        ("GraphwarEffectManager", "M", "Ms_"): {"add_effect"},
        ("GraphwarFunctionManager", "Ms_", "Ms0_"): {"get_active_functions_on_tick"},
        ("PlayerShowcase", "Ms9_", "M"): {"live_root"},
    },
    281,
    24,
    direct=373,
    shared=320,
)


def compare(refs, before, after, plan=FIRST):
    x, a = (refs["m60", arch] for arch in ARCHS)
    require(
        before.keys() == after.keys() and len(before) == plan.direct,
        "changed direct method set",
    )
    common = x.keys() & a.keys() & before.keys()
    require(len(common) == plan.shared, "shared method set")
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


RECURSIVE = (
    "polish_notation_converter",
    "PolishNotationConverter",
    "reorder_recursive",
)
LOST = {
    RECURSIVE: "M",
    ("graphwar_game_recorder", "GraphwarGameRecorder", "save_game_text"): "M",
    ("graphwar_game_recorder", "EventInfo", "to_json_line"): "Ms_",
}
APPEAR = {
    ("graphwar_color_manager", "GraphwarColorManager", "set_color"): "M",
    (
        "graphwar_entity_effect_manager",
        "GraphwarEntityEffectManager",
        "set_entity_effect",
    ): "M",
    ("graphwar_game_client", "GraphwarGameClient", "request_start_game"): "M",
    (
        "graphwar_game_state_manager",
        "GraphwarGameStateManager",
        "report_fired_function",
    ): "M",
    ("graphwar_game_state_manager", "GraphwarGameStateManager", "set_turn_count"): "M",
    ("graphwar_mode_manager", "GraphwarModeManager", "set_axis_mode"): "Ms_",
    ("graphwar_mode_manager", "GraphwarModeManager", "set_function_mode"): "Ms_",
    ("graphwar_player_manager", "GraphwarPlayerManager", "add_player"): "M",
    ("graphwar_soldier_manager", "GraphwarSoldierManager", "add_soldier"): "M",
    ("graphwar_target_manager", "GraphwarTargetManager", "add_target"): "M",
}


def recorder_delta(refs, before, after):
    """Keep the common set and the symbol filter fixed; account for each excluded row."""
    x, a = (refs["m60", arch] for arch in ARCHS)
    old, new = before.keys(), after.keys()
    require({k: before[k][0] for k in old - new} == LOST, "recorder missing keys")
    require({k: after[k][0] for k in new - old} == APPEAR, "recorder added keys")
    require(
        len(old) == 366 and all(before[k][0] == after[k][0] for k in old & new),
        "retained marks",
    )
    mac = x.keys() & a.keys()
    require(
        (old - new) & mac == {RECURSIVE} and not (new - old) & mac,
        "changed Mac intersection",
    )
    require(
        x[RECURSIVE][0] == a[RECURSIVE][0] == before[RECURSIVE][0],
        "previous recursive mark",
    )
    common = old & new & mac
    counts = Counter(after[k][0] == x[k][0] == a[k][0] for k in common)
    require(counts == {True: 243, False: 77}, counts)
    return counts


def recorder_pair(refs, path):
    before = player(path / "baseline.so")
    after = player(path / "candidate.so")
    result = recorder_delta(refs, before, after)
    # The strict filter excludes a suffixed name even with one definition.
    raw = subprocess.check_output(
        ["llvm-nm", "--defined-only", path / "candidate.so"], text=True
    )
    [name] = re.findall(r"^[0-9a-fA-F]+ [tT] (\S*17reorder_recursive\S*)$", raw, re.M)
    stem = re.sub(r"\.llvm\.[0-9]+$", "", name)
    require(
        stem != name
        and mark(stem, "gw2_rebuild", RECURSIVE) == "M"
        and mark(name, "gw2_rebuild", RECURSIVE) is None,
        "recursive LLVM suffix",
    )
    first = next(iter(APPEAR))
    kept = min(before.keys() & after.keys())
    bad = dict(after)
    del bad[first]
    bad[RECURSIVE] = before[RECURSIVE]
    for candidate in (
        bad,
        {**after, kept: ("MsZZ_", 1)},
        {**after, first: ("MsZZ_", 1)},
    ):
        try:
            recorder_delta(refs, before, candidate)
        except ValueError:
            continue
        raise ValueError("unexpected recorder keys or marks accepted")
    print(
        "Recorder direct methods",
        len(before),
        "->",
        len(after),
        "shared status",
        result,
        "separate LLVM suffix",
        name,
        "rejected 3 altered tables",
    )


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
    trial.add_argument(
        "--recorder", type=Path, help="Linux 1.96 v0 from recorder_write_build.sh"
    )
    trial.add_argument(
        "--batch3", type=Path, help="Linux 1.96 v0 output from impl_batch3_build.sh"
    )
    trial.add_argument(
        "--batch4", type=Path, help="Linux 1.96 v0 output from impl_batch4_build.sh"
    )
    parser.add_argument(
        "--ios-constructors",
        action="store_true",
        help="also check the readable constructor symbols in four local iOS packages",
    )
    args = parser.parse_args()
    refs = reference(constructors=bool(args.batch4))
    if args.ios_constructors:
        ios_constructors()
    actual = summarize(refs).encode()
    if args.recorder:
        recorder_pair(refs, args.recorder)
    comparisons = (
        (args.pair, FIRST),
        (args.managers, MANAGERS),
        (args.batch3, BATCH3),
        (args.batch4, BATCH4),
    )
    for path, plan in comparisons:
        if not path:
            continue
        check_new = plan is BATCH4
        before = player(path / "baseline.so", constructor="Ms_" if check_new else None)
        after = player(path / "candidate.so", constructor="Ms0_" if check_new else None)
        if check_new:
            print("Manager constructor Ms_ -> Ms0_ matches 12 Mac slices")
        aligned, status = compare(refs, before, after, plan)
        for group, n in sorted(aligned.items()):
            print(*group, n)
        print("Matched before/after versus both 2.0.60 slices", status)
        controls(refs, before, after, plan)
    if not args.recorder and not any(path for path, _ in comparisons):
        print("NOT RUN: player comparison")
    if args.write:
        LEDGER.write_bytes(actual)
    else:
        require(LEDGER.read_bytes() == actual, "Mac impl ordinal ledger drift")


if __name__ == "__main__":
    main()
