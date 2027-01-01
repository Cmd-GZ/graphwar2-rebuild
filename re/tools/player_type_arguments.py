"""Compare explicit type arguments, separately from strict impl ordinal scoring.

A non-generic spelling does not rule out a default argument or an erased type.
Count LLVM suffixes separately. Aliases and missing names are inconclusive.
"""

import argparse
import re
from collections import Counter, defaultdict
from pathlib import Path
from subprocess import check_output
from typing import NamedTuple

import impl_groups as ig
import macos_symbols as ms
from itch_reference import require
from linux_history_names import demangle
from player_grid_methods import CONTROL, HOST, VBOX

SHAPE = re.compile(
    r"<(\w+)::(\w+)::(\w+)(<[^<>]+>)?>::(\w+)(::<.*>)?(::\{closure#\d+\})?"
)
CLIENT = "GraphwarClientConnectionHandler"
GRID = "GraphwarPlayerScreenControl"
STREAM = "std::net::tcp::TcpStream"


def plain_keys(images):
    require(ms.render(images) == ms.TABLE.read_text(), "Mac symbol ledger drift")
    x, a = (images[arch] for arch in ig.ARCHS)
    positive = (
        "<graphwarrust::weak_caller::WeakCaller>::call::<"
        "graphwarrust::graphwar_player_screen_control::GraphwarPlayerScreenControl, &str>"
    )
    for img in (x, a):
        img.one(positive)
    keys = set()
    for name in x.names.keys() & a.names.keys():
        match = SHAPE.fullmatch(name)
        if (
            not match
            or match[1] != "graphwarrust"
            or match[4]
            or match[6]
            or match[5].startswith("__godot_")
        ):
            continue
        x.one(name)
        a.one(name)
        keys.add((match[2], match[3], match[5], match[7] or ""))
    require(
        Counter(bool(key[-1]) for key in keys) == {False: 366, True: 107},
        "Mac method set",
    )
    return keys


class SymbolTable(NamedTuple):
    found: dict
    raw: dict
    items: list
    listing: str


def player_table(path, profile):
    """Keep v0 raw names beside the argument view for strict, independent checks."""
    require(profile in ("linux96v0", "linux99"), "Linux v0 profile")
    data = path.read_bytes()
    ig.check_producer(profile, data)
    require(
        data[:6] == b"\x7fELF\x02\x01" and data[18:20] == b"\x3e\0", "not x86-64 ELF"
    )
    listing = check_output(["llvm-nm", "--defined-only", path], text=True)
    return symbol_table(listing, "gw2_rebuild")


def symbol_table(listing, crate, *, macho=False):
    """Index inherent paths by §999 key and free functions by full name."""
    entries = re.findall(r"^([0-9a-fA-F]+) [tT] (\S+)$", listing, re.M)
    if macho:
        entries = [(addr, raw.removeprefix("_")) for addr, raw in entries]
    counts = Counter(int(addr, 16) for addr, _ in entries)
    items = [
        (int(addr, 16), 0, "FUNC", raw)
        for addr, raw in entries
        if crate in raw and raw.startswith("_R")
    ]
    names = []
    offsets = []
    for addr, _, _, raw in items:
        base, suffix = re.fullmatch(r"(.+?)(\.llvm\.\d+)?", raw).groups()
        names.append((addr, 0, "FUNC", base))
        offsets.append(bool(suffix))
    decoded = check_output(
        ["llvm-cxxfilt"], text=True, input="".join(row[-1] + "\n" for row in names)
    ).splitlines()
    found = defaultdict(list)
    by_key = defaultdict(list)
    for item, entry, alternative, suffix in zip(
        items, demangle(names), decoded, offsets, strict=True
    ):
        m = SHAPE.fullmatch(entry.name)
        if m and m[1] == crate:
            key = (m[2], m[3], m[5], m[7] or "")
            found[key].append((m[4], m[6], suffix, counts[entry.addr]))
        elif entry.name.startswith(crate + "::"):
            key = entry.name
        else:
            continue
        require(ms.normalize_path(alternative) == entry.name, ("demanglers", key))
        by_key[key].append((entry.addr, item[-1], counts[entry.addr]))
    return SymbolTable(found, by_key, items, listing)


def symbols(path):
    return player_table(path, "linux96v0").found


def compare(keys, found):
    summary = Counter()
    explicit = {}
    for key in sorted(keys):
        hits = found.get(key, ())
        if not hits:
            shape = "missing"
        elif len(hits) != 1 or hits[0][3] != 1:
            shape = "ambiguous"
        else:
            owner_args, method_args, suffix, _ = hits[0]
            shape = "plain"
            if owner_args or method_args:
                explicit[key] = (owner_args, method_args, suffix)
                shape = "typed"
            if suffix:
                shape += "+llvm"
        summary["closure" if key[-1] else "direct", shape] += 1
    return summary, explicit


def observed_arguments():
    """Only names with explicit type arguments in the first linked trial."""
    expected = {}

    def method(owner, name, args, *, closure=False, llvm=False):
        mod, ty = owner
        key = mod, ty, name, "::{closure#0}" if closure else ""
        expected[key] = None, f"::<{args}>", llvm

    method(("effect_drawer", "EffectData"), "new", "&mut rand::random<f64>")
    for name in ("read_event", "write_event"):
        method(("graphwar_stream_buffer", "GraphwarStreamBuffer"), name, STREAM)
    client = "graphwar_client_connection_handler", CLIENT
    for name in (
        "connect",
        "disconnect",
        "forward_event",
        "get_connection_state",
        "handle_connected_to_server",
        "new",
        "tick",
    ):
        expected[(*client, name, "")] = f"<{STREAM}>", None, False
    for index in range(3):
        expected[
            (*client, "subscribe_to_events_event_handler", f"::{{closure#{index}}}")
        ] = f"<{STREAM}>", None, False
    method(
        ("graphwar_game_server", "GameServerData"),
        "subscribe_to_room_info_updates",
        "std::net::tcp::TcpListener",
        closure=True,
    )
    grid = "graphwar_player_screen_control", GRID
    for name in (
        "lock",
        "unlock",
        "pending",
        "load_items",
        "update_buttons_background",
    ):
        method(grid, name, HOST)
    method(grid, "insert_button_in_vbox", f"{CONTROL}, {VBOX}")
    method(grid, "update_buttons_background_in_vbox", HOST, llvm=True)
    for name in ("load_skins", "load_faces", "load_hats"):
        method(grid, name, HOST, closure=True, llvm=True)
    return expected


def check_baseline(keys, before):
    stats, actual = compare(keys, before)
    expected = observed_arguments()
    require(actual == expected, ("type arguments", actual.keys() ^ expected.keys()))
    require(
        stats
        == {
            ("direct", "plain"): 328,
            ("direct", "plain+llvm"): 4,
            ("direct", "typed"): 16,
            ("direct", "typed+llvm"): 1,
            ("direct", "missing"): 17,
            ("closure", "plain"): 71,
            ("closure", "plain+llvm"): 29,
            ("closure", "typed"): 4,
            ("closure", "typed+llvm"): 3,
        },
        stats,
    )
    print("Mac plain names vs baseline", stats)
    for key, args in sorted(actual.items()):
        print("::".join(key[:3]) + key[3], *args)
    return actual


def changes(keys, before, after):
    """List changed spellings; never count disappearing names as resolved."""
    for key in sorted(keys):
        old = before.get(key, ())
        new = after.get(key, ())
        if old != new:
            print("Changed", key, old, "->", new)
    return compare(keys, after)


def check_grid_delta(keys, before, after):
    """Require all ten grid bodies. Record suffix movement independently."""
    arguments = observed_arguments()
    grid = {k for k in arguments if k[1] == GRID}
    require(Counter(bool(k[-1]) for k in grid) == {False: 7, True: 3}, grid)
    suffix_only = {
        (
            "polish_notation_converter",
            "PolishNotationConverter",
            "reorder_recursive",
            "",
        ),
        *(
            (
                "graphwar_target_manager",
                "GraphwarTargetManager",
                "subscribe_to_events_event_handler",
                f"::{{closure#{i}}}",
            )
            for i in range(2)
        ),
    }
    require(grid | suffix_only <= keys, "incomplete grid reference")
    for key in keys:
        old, new = before.get(key, ()), after.get(key, ())
        if key in grid:
            # Each of the three closures kept its LLVM suffix. The vbox helper lost it.
            require(old == [(*arguments[key], 1)], ("grid baseline", key, old))
            expected = [(None, None, bool(key[-1]), 1)]
        elif key in suffix_only:
            require(old == [(None, None, True, 1)], ("suffix baseline", key, old))
            expected = [(None, None, False, 1)]
        else:
            expected = old
        require(new == expected, ("grid delta", key, expected, new))
    return grid


def check_grid_ordinals(refs, before, after, grid):
    """Keep the old ordinal denominator and account for newly eligible bodies."""
    x, a = (refs["m60", arch] for arch in ig.ARCHS)
    shared = x.keys() & a.keys()
    old, new = before.keys() & shared, after.keys() & shared
    added = {k[:3] for k in grid if not k[-1]}
    added.add(
        ("polish_notation_converter", "PolishNotationConverter", "reorder_recursive")
    )
    require(new == old | added and not old & added, "grid ordinal set")
    require(all(x[k][0] == a[k][0] for k in new), "Apple ordinals disagree")
    require(
        all(before[k][0] == after[k][0] for k in before.keys() & after.keys()),
        "pre-existing ordinal changed",
    )
    same = sum(before[k][0] == x[k][0] for k in old)
    require((same, len(old)) == (296, 320), ("old ordinals", same, len(old)))
    for k in sorted(added):
        require(x[k][0] == after[k][0] == "M", ("new ordinal", k))
        print("Now eligible", k, "M")
    print(f"Unchanged {same}/{len(old)}, expanded {same + len(added)}/{len(new)}")
    for label, delta in (
        ("player only removed", before.keys() - after.keys()),
        ("player only added", after.keys() - before.keys() - added),
    ):
        require(not delta & (x.keys() | a.keys()), ("single-arch change", delta))
        print(label, len(delta), sorted(delta))


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument(
        "--baseline",
        type=Path,
        required=True,
        help="baseline.so of impl_batch4_build.sh or grid_host_build.sh (linux96v0)",
    )
    trial = p.add_mutually_exclusive_group()
    trial.add_argument(
        "--grid", type=Path, help="verify candidate.so of grid_host_build.sh linux96v0"
    )
    trial.add_argument(
        "--inspect",
        type=Path,
        help="also list differences in another Linux v0 player; no ruling",
    )
    args = p.parse_args()
    keys = plain_keys(ms.images())
    before = symbols(args.baseline)
    check_baseline(keys, before)
    if args.grid:
        after = symbols(args.grid)
        grid = check_grid_delta(keys, before, after)
        stats, _ = changes(keys, before, after)
        print("Grid candidate", stats)
        check_grid_ordinals(
            ig.reference(), ig.player(args.baseline), ig.player(args.grid), grid
        )
    if args.inspect:
        stats, _ = changes(keys, before, symbols(args.inspect))
        print("Inspection only", stats)


if __name__ == "__main__":
    main()
