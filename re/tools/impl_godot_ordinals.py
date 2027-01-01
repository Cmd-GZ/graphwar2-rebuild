"""Check GodotClass method offsets in the Linux 1.96 v0 pair from the third or fourth impl layout trial."""

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re
from subprocess import check_output

import impl_groups as ig
from itch_reference import require

# (Mac method - CLASS_ID, candidate method - CLASS_ID) -> direct method count.
# A module without a common key contributes no evidence for a method offset.
EXPECTED = {
    "axis_drawer": {},
    "effect_drawer": {(11, -26): 1},
    "entity_drawer": {(11, 11): 4, (11, -31): 3},
    "graphwar_ad_switch": {},
    "graphwar_button": {(13, 13): 3},
    "graphwar_function_input": {(12, 12): 2, (-1, -1): 9},
    "graphwar_lan_vbox": {},
    "graphwar_long_press_animation": {},
    "graphwar_plane": {(11, 11): 1, (-1, -1): 2},
    "graphwar_root_node": {(9, 9): 3, (9, -45): 2, (9, -49): 1},
    "graphwar_setup_control": {(11, 11): 4, (11, -9): 5, (11, -8): 1},
    "player_showcase": {(11, 11): 1},
}
STEP = ("effect_drawer", "EffectDrawer", "step_effect")
CARET = ("graphwar_function_input", "GraphwarFunctionInput", "move_caret_end")
BASE62 = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


def ordinal(mark):
    if len(mark) == 1:
        return 0
    if mark[2:-1] == "":
        return 1
    value = 0
    for digit in mark[2:-1]:
        value = 62 * value + BASE62.index(digit)
    return value + 2


def class_marks(listing, crate):
    # Data symbols alone define the class set. Never count STORAGE as a method.
    pattern = re.compile(
        rf"^[0-9a-fA-F]+ [dD] _?_RNvNv([MX](?:s[0-9a-zA-Z]*_)?)NtCs[0-9a-zA-Z]+_{ig.field(crate)}"
        r"(\d+)([a-z_]+)NtB[0-9a-zA-Z]*_(\d+)([A-Z][A-Za-z]*)"
        r"(NtNtNtCs[0-9a-zA-Z]+_10godot_core3obj6traits10GodotClass8class_id8CLASS_ID"
        r"|22___registration_storage7STORAGE)(?:\.llvm\.[0-9]+)?$",
        re.M,
    )
    ids, storage = {}, {}
    for mark, ml, module, ol, owner, tail in pattern.findall(listing):
        key = module, owner
        require((int(ml), int(ol)) == (len(module), len(owner)), ("class length", key))
        kind = "X" if tail.endswith("CLASS_ID") else "M"
        table = ids if kind == "X" else storage
        require(
            key not in table and mark[0] == kind, ("ambiguous class anchor", key, mark)
        )
        table[key] = mark
    require(ids.keys() == storage.keys() and len(ids) == len(EXPECTED), "class anchors")
    require({m for m, _ in ids} == EXPECTED.keys(), "class modules")
    return {k: (ids[k], storage[k]) for k in ids}


def reject_duplicates(listing):
    line = next(
        s for s in listing.splitlines() if "13effect_drawer" in s and "8CLASS_ID" in s
    )
    wrong = line.replace("Xsr_NtCs", "Xsq_NtCs")
    require(wrong != line, "missing EffectDrawer class mark")
    for altered in (wrong + "\n" + listing, listing + "\n" + wrong):
        try:
            class_marks(altered, "gw2_rebuild")
        except ValueError as exc:
            require("ambiguous class anchor" in str(exc), str(exc))
        else:
            raise ValueError("accepted contradictory EffectDrawer class marks")


def check(pair, mac, plan=ig.BATCH3):
    row = ig.releases()["m60"]
    data = (mac or ig.release_path(row, ig.RUST)).read_bytes()
    require(sha256(data).hexdigest() == row["rust_sha256"], "Mac 2.0.60 digest")
    slices = ig.mac_inputs(data, "m60")
    refs, anchors, players = {}, [], []
    for arch in ig.ARCHS:
        blob = slices[arch]
        listing = check_output(["llvm-nm", "--defined-only", "-"], input=blob).decode()
        refs["m60", arch] = ig.methods(ig.apple(blob, False), listing, "graphwarrust")
        anchors.append(class_marks(listing, "graphwarrust"))
    for role in ("baseline", "candidate"):
        path = pair / (role + ".so")
        players.append(ig.player(path))
        listing = check_output(["llvm-nm", "--defined-only", path], text=True)
        anchors.append(class_marks(listing, "gw2_rebuild"))
    reject_duplicates(listing)
    ig.compare(refs, *players, plan)
    require(anchors[0] == anchors[1], "different Mac class anchors")
    require(
        all(a.keys() == anchors[0].keys() for a in anchors), "different class names"
    )
    if plan is ig.BATCH4:
        key = "player_showcase", "PlayerShowcase"
        require(
            [a[key] for a in anchors]
            == [("Xs_", "Msc_")] * 2 + [("X", "Msb_"), ("Xs_", "Msc_")],
            "PlayerShowcase class anchors",
        )
        require(
            anchors[2] | {key: anchors[3][key]} == anchors[3],
            "unexpected class movement",
        )
    methods = [*refs.values(), *players]
    keys = set.intersection(*(set(table) for table in methods))
    counts = {module: Counter() for module, _ in anchors[0]}
    require({STEP, CARET} <= keys, "missing step_effect or move_caret_end")
    print(
        "module/method, CLASS_ID/STORAGE/method=offset in Mac x64, arm64, baseline, candidate"
    )
    for key in sorted(keys):
        if key[:2] not in anchors[0]:
            continue
        rows = [(*a[key[:2]], t[key][0]) for a, t in zip(anchors, methods, strict=True)]
        delta = [ordinal(method) - ordinal(cid) for cid, _, method in rows]
        if key == STEP:
            require(
                rows == [("Xs1_", "Msd_", "Msc_")] * 2 + [("Xsr_", "MsJ_", "Ms1_")] * 2,
                ("step_effect anchors", rows),
            )
        require(
            delta[2] == (12 if plan is ig.BATCH3 and key == CARET else delta[3]),
            ("unexpected baseline offset", key, delta),
        )
        counts[key[0]][delta[0], delta[3]] += 1
        print("::".join(key), *("/".join(r) + f"={d:+}" for r, d in zip(rows, delta)))
    require(counts == EXPECTED, ("Godot method groups", counts))
    positive = {m for m, c in counts.items() if any(a == b > 0 for a, b in c)}
    totals = Counter()
    for c in counts.values():
        for (a, b), n in c.items():
            totals[
                "different" if a != b else "positive" if a > 0 else "nonpositive"
            ] += n
    print(
        len(counts),
        "classes,",
        sum(map(bool, counts.values())),
        "with common methods,",
        len(positive),
        "with positive matches,",
        totals.total(),
        "methods",
        totals,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    pair = parser.add_mutually_exclusive_group(required=True)
    pair.add_argument("--batch3", type=Path)
    pair.add_argument("--batch4", type=Path)
    parser.add_argument("--mac", type=Path, help="2.0.60 universal Rust dylib")
    args = parser.parse_args()
    check(args.batch3 or args.batch4, args.mac, ig.BATCH3 if args.batch3 else ig.BATCH4)
