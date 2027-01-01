"""Compare explicit type arguments, separately from strict impl ordinal scoring.

A non-generic spelling does not rule out a default argument or an erased type.
Count LLVM suffixes separately. Aliases and missing names are inconclusive.
"""

import argparse
import re
from collections import Counter, defaultdict
from pathlib import Path
from subprocess import check_output

import impl_groups as ig
import macos_symbols as ms
from itch_reference import require
from linux_history_names import demangle

SHAPE = re.compile(
    r"<(\w+)::(\w+)::(\w+)(<[^<>]+>)?>::(\w+)(::<.*>)?(::\{closure#\d+\})?"
)
CLIENT = "GraphwarClientConnectionHandler"
GRID = "GraphwarPlayerScreenControl"
STREAM = "std::net::tcp::TcpStream"
HOST = "gw2_rebuild::graphwar_player_screen_control::live::GodotPlayerScreenHost"
CONTROL = (
    "godot_core::obj::gd::Gd<godot_core::gen::classes::control::re_export::Control>"
)
VBOX = "godot_core::obj::gd::Gd<godot_core::gen::classes::v_box_container::re_export::VBoxContainer>"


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


def symbols(path):
    data = path.read_bytes()
    ig.check_producer("linux96v0", data)
    require(
        data[:6] == b"\x7fELF\x02\x01" and data[18:20] == b"\x3e\0", "not x86-64 ELF"
    )
    listing = check_output(["llvm-nm", "--defined-only", path], text=True)
    entries = re.findall(r"^([0-9a-fA-F]+) [tT] (\S+)$", listing, re.M)
    counts = Counter(int(addr, 16) for addr, _ in entries)
    items = [
        (int(addr, 16), 0, "FUNC", raw)
        for addr, raw in entries
        if "gw2_rebuild" in raw and raw.startswith("_R")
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
    for entry, alternative, suffix in zip(
        demangle(names), decoded, offsets, strict=True
    ):
        m = SHAPE.fullmatch(entry.name)
        if not m or m[1] != "gw2_rebuild":
            continue
        key = (m[2], m[3], m[5], m[7] or "")
        require(ms.normalize_path(alternative) == entry.name, ("demanglers", key))
        found[key].append((m[4], m[6], suffix, counts[entry.addr]))
    return found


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


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument(
        "--baseline",
        type=Path,
        required=True,
        help="baseline.so of impl_batch4_build.sh linux96v0",
    )
    p.add_argument(
        "--inspect",
        type=Path,
        help="also list differences in another Linux v0 player; no ruling",
    )
    args = p.parse_args()
    keys = plain_keys(ms.images())
    before = symbols(args.baseline)
    check_baseline(keys, before)
    if args.inspect:
        stats, _ = changes(keys, before, symbols(args.inspect))
        print("Inspection only", stats)


if __name__ == "__main__":
    main()
