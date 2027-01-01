"""Check the two Linux pairs against strict Mac method keys and class-relative ordinals."""

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
from subprocess import check_output

import impl_groups as ig
from impl_godot_ordinals import class_marks, ordinal
from itch_reference import require
from player_machine import player_elf_machines

ROOT = "graphwar_root_node"
SETUP = "graphwar_setup_control"
PROFILES = ("linux96v0", "linux99")
EXPECTED = {
    ROOT: {"print_help_and_exit_if_requested": -45, "user_args": -45, "process_button_pressed": -49},
    SETUP: {
        "is_leader_local": -8,
        **dict.fromkeys(
            ("clear_state", "connect_entry_buttons", "update_name", "update_rank", "update_soldiers"),
            -9,
        ),
    },
}
RESIDUAL = {"entity_drawer": 7, "effect_drawer": 1, ROOT: 6, SETUP: 10}


def reference():
    row = ig.releases()["m60"]
    whole = ig.release_path(row, ig.RUST).read_bytes()
    require(sha256(whole).hexdigest() == row["rust_sha256"], "Mac 2.0.60 checksum")
    slices = ig.mac_inputs(whole, "m60")
    refs, anchors = [], []
    for arch in ig.ARCHS:
        blob = slices[arch]
        listing = check_output(["llvm-nm", "--defined-only", "-"], input=blob).decode()
        refs.append(ig.methods(ig.apple(blob, False), listing, "graphwarrust"))
        anchors.append(class_marks(listing, "graphwarrust"))
    x, a = refs
    common = x.keys() & a.keys()
    require(
        anchors[0] == anchors[1] and all(x[k][0] == a[k][0] for k in common),
        "Mac marker disagreement",
    )
    return {k: x[k] for k in common}, anchors[0]


def player(path, profile):
    listing = check_output(["llvm-nm", "--defined-only", path], text=True)
    return ig.player(path, profile=profile), class_marks(listing, "gw2_rebuild")


def offset(key, image):
    methods, classes = image
    return ordinal(methods[key][0]) - ordinal(classes[key[:2]][0])


def inspect(ref, pair, details):
    common = ref[0].keys() & pair[0][0].keys() & pair[1][0].keys()
    methods = {k for k in common if k[:2] in ref[1]}
    require(all(table[1].keys() == ref[1].keys() for table in pair), "class inventory")
    require(len(methods) == 42, "common Godot inventory")
    old, new = pair
    for mod, (depth, end) in {ROOT: (9, 11), SETUP: (11, 13), "graphwar_button": (13, 15)}.items():
        scoped = {k for k in methods if k[0] == mod}
        require(len(scoped) == RESIDUAL.get(mod, 3), ("evidence lost", mod))
        for k in scoped:
            for img in [ref, *pair]:
                cls, storage = img[1][k[:2]]
                require(ordinal(storage) - ordinal(cls) == end, ("storage", k))
            require(offset(k, ref) == depth, ("reference offset", k))
    moved = {(k[0], k[2]): offset(k, old) for k in methods if offset(k, ref) != offset(k, old)}
    require(
        moved == {(m, n): v for m, entries in EXPECTED.items() for n, v in entries.items()},
        ("baseline groups", moved),
    )
    require(all(offset(k, new) == offset(k, ref) for k in methods), "class-relative method mismatch")
    for img in pair:
        delta = {k for k in common if ref[0][k][0] != img[0][k][0]}
        require(Counter(k[0] for k in delta) == RESIDUAL, ("raw mark residual", delta))
        require(delta <= methods, "non-class direct key mismatch")
    require(
        all(old[0][k][0] == new[0][k][0] for k in common if k[0] not in EXPECTED),
        "unrelated marker drift",
    )
    if details:
        for k in sorted(methods):
            print(
                ".".join(k),
                *(f"{img[0][k][0]} {img[1][k[:2]][0]} {offset(k, img):+}" for img in [ref, *pair]),
            )
    print(
        "Three-way common",
        len(common),
        "raw aligned before and after",
        len(common) - len(delta),
        "Godot relative",
        len(methods) - len(moved),
        "->",
        len(methods),
    )
    return common


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--details", action="store_true")
    for p in PROFILES:
        cli.add_argument("--" + p, required=True, type=Path)
    args = cli.parse_args()
    dirs = {
        p: [getattr(args, p) / (stage + ".so") for stage in ("baseline", "candidate")]
        for p in PROFILES
    }
    require(set(player_elf_machines(*dirs.values()).values()) == {62}, "Linux x86_64 builds")
    ref = reference()
    sets = []
    for profile, pair in dirs.items():
        print(profile)
        sets.append(inspect(ref, [player(f, profile) for f in pair], args.details))
    print("Common across all six images", len(set.intersection(*sets)))


if __name__ == "__main__":
    main()
