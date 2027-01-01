"""Keep EntityDrawer's impl marks separate from its 36 operation locations.

Use Linux 1.96 v0 for the direct-method metric. Also accept a second
pair from 1.99 for the local comparison. A Rust Location
orders the operation that produced it, not the enclosing declaration.
A removal closure can identify its outer impl but is not a direct method.
"""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from itertools import combinations
from pathlib import Path
import re
from subprocess import check_output

import entity_source_gap as es
import impl_batch4_sites as bs
import impl_groups as ig
from impl_godot_ordinals import class_marks, ordinal
from itch_reference import require
from pending_state_history import check_producer

MODULE = "entity_drawer"
OWNER = MODULE, "EntityDrawer"
FILES = {es.MODULE: MODULE}
BASE = "a63708dd7f748a518aba748cab0779cc6934474b"
SOURCES = {
    "baseline": "c8f31d4c320b11bf3fb95fed63bfd27109ffca09606c9b1a0219aef8d64108c8",
    "candidate": "8706b095fbfab65cff99bcf599396a3a144e7124853a1ef7484b2b89d1927ac2",
}
REMOVALS = "remove_sprites_from_hashmap", "remove_labels_from_hashmap"
MOVED = "update_sprite", "update_name_label", es.TRI
CLASS = "class", "storage", "virtual", "ready"
TAGS = {
    "original": ("Xs_", "Msc_", "Xsl_", "Xsn_", "Msa_", "Msa_"),
    "baseline": ("Xsw_", "MsJ_", "XsS_", "XsU_", "MsH_", "Ms1_"),
    "candidate": ("Xsw_", "MsJ_", "XsS_", "XsU_", "MsH_", "MsH_"),
}

# Coordinate order in the original. Preserve both columns of line 597.
LOCATIONS = [tuple(map(int, key.split(":"))) for key in es.EXPECTED]
RING = "positions life turns local bots soldiers state colors clock".split()
LAYOUT = "positions life tick positions".split()
TARGETS = dict(
    zip(
        RING,
        (
            0x46AD30,
            0x46C2C0,
            0x46B740,
            0x46C430,
            0x46B460,
            0x46A770,
            0x46BE70,
            0x46B5D0,
            0x46AA50,
        ),
        strict=True,
    )
)
TARGETS["tick"] = TARGETS["clock"]
KEYS = [
    "class",
    "api",
    *(f"layout-{i}-{label}" for i, label in enumerate(LAYOUT)),
    "sprite",
    *("ring-" + label for label in RING),
    *es.LAYERS,
    "label-soldiers",
    "label-names",
    "label-colors",
    "virtual",
    "ready-root",
    *(f"ready-{i}" for i in range(6)),
    "process-root",
    "process-backend",
    "process-loader",
    "process-play",
    "draw-root",
    "draw-backend",
]


def check_lookups(host, ops, calls, refs):
    """Follow the borrow check from a module lookup to its Location."""
    if host == "draw":
        labels, sites = RING, LOCATIONS[7:16]
    else:
        labels, sites = LAYOUT, LOCATIONS[2:6]
    indices = [
        j for j, op in enumerate(ops) if calls.get(op.address) in TARGETS.values()
    ]
    by_addr = {op.address: op for op in ops}
    for j, name, site in zip(indices, labels, sites, strict=True):
        src = ops[j].address
        require(calls[src] == TARGETS[name], (host, name, hex(src)))
        [(idx, ref)] = [
            (idx, int(op.op_str, 16))
            for idx, op in enumerate(ops[j + 1 : j + 11], j + 1)
            if op.mnemonic == "jae" and int(op.op_str, 16) in refs
        ]
        require(
            ops[idx - 1].mnemonic == "cmp"
            and any("+ 0x10]" in op.op_str for op in ops[idx - 3 : idx]),
            ("RefCell check", hex(src)),
        )
        following = ref + by_addr[ref].size
        if by_addr[following].mnemonic == "jmp":
            following = int(by_addr[following].op_str, 16)
        require(refs[ref] == site and calls[following] == 0x925320, (hex(src), site))


def linux_sites():
    # es.linux also verifies a known call through GOT 0x9bac98.
    slots, hosts, edges = es.linux()
    require(sorted(slots.values()) == LOCATIONS, slots)
    image = es.LinuxElf(es.REF_DIR / "game/libgraphwarrust.so")
    found = {}
    anchors = {
        "class": 0x4BBCC0,
        "api": 0x4B1F60,
        "virtual": 0x4BC240,
        "ready": 0x4B4130,
    }
    for host, entry in (hosts | anchors).items():
        ops = list(image.disasm_fde(entry))
        refs = {
            op.address: slots[p] for op in ops if (p := image.rip_target(op)) in slots
        }
        for pc, site in refs.items():
            require(site not in found, ("multiple references", site, hex(pc)))
            found[site] = host
        if host in ("draw", "process"):
            check_lookups(host, ops, edges(entry), refs)
    expect = (
        ["class", "api"]
        + ["process"] * 4
        + ["update_sprite"]
        + ["draw"] * 9
        + list(es.LAYERS)
        + [es.LABEL] * 3
        + ["virtual"]
        + ["ready"] * 7
        + ["process"] * 4
        + ["draw"] * 2
    )
    require(found == dict(zip(LOCATIONS, expect, strict=True)), ("Linux owners", found))
    print("Linux 36 locations, 13 borrow checks in process and draw")


def labels(listing, crate):
    """Match direct definitions and the two observed retain closures separately."""
    cls, storage = class_marks(listing, crate)[OWNER]
    path = (
        r"([MX](?:s[0-9a-zA-Z]*_)?)NtCs[0-9a-zA-Z]+_"
        + ig.field(crate)
        + ig.field(MODULE)
        + r"NtB[0-9a-zA-Z]*_12EntityDrawer"
    )
    direct = re.compile(r"_RNv(Nv)?" + path + r"(.+)")
    retain = re.compile(
        r"_RINv\S*9hashbrown3map\S*6retainNCNv" + path + r"(\w+)0EB[0-9A-Za-z]*_"
    )
    found = {"class": cls, "storage": storage}
    virtual = set()
    fields = {ig.field(name): name for name in es.MEMBERS}
    outer = {ig.field(name): name for name in REMOVALS}
    for raw in re.findall(
        r"^[0-9a-fA-F]+ [tT] _?(_R\S*13entity_drawer\S*)$", listing, re.M
    ):
        if m := retain.fullmatch(raw):
            mark, tail = m.groups()
            if tail not in outer:
                continue
            key = outer[tail]
        elif m := direct.fullmatch(raw):
            nested, mark, tail = m.groups()
            if nested and "22ImplementsGodotVirtual14___virtual_call" in tail:
                virtual.add(mark)
                continue
            if nested:
                continue
            if tail.endswith("8IControl5ready"):
                key = "ready"
            elif tail in fields:
                key = fields[tail]
            else:
                continue
        else:
            continue
        require(key not in found, ("duplicate label", key, raw))
        found[key] = mark
    require(len(virtual) == 1, ("virtual dispatch", virtual))
    found["virtual"] = virtual.pop()
    return found


def check_labels(role, actual):
    cls, storage, virtual, ready, stable, moved = TAGS[role]
    expected = dict(zip(CLASS, (cls, storage, virtual, ready), strict=True))
    expected.update(dict.fromkeys((*es.LAYERS, es.LABEL), stable))
    expected.update(dict.fromkeys((*MOVED, *REMOVALS), moved))
    require(actual == expected, ("group marks", role, actual))
    return {key: ordinal(value) - ordinal(cls) for key, value in actual.items()}


def originals():
    linux_sites()
    table = ig.releases()
    refs = []
    for tag in ig.TAGS:
        row = table[tag]
        data = ig.release_path(row, ig.RUST).read_bytes()
        require(sha256(data).hexdigest() == row["rust_sha256"], ("digest", tag))
        pieces = ig.mac_inputs(data, tag)
        require(set(pieces) == set(ig.ARCHS), ("architectures", tag))
        for arch, blob in pieces.items():
            listing = check_output(
                ["llvm-nm", "--defined-only", "-"], input=blob
            ).decode()
            check_labels("original", labels(listing, "graphwarrust"))
            img = bs.Image(tag, arch, bs.machine(arch == "arm64"), {}, 0, None, 0, "")
            bs.load_segments(img.vm, blob)
            rows = sorted((r, c) for _, r, c, _ in bs.location_rows(img, FILES))
            require(rows == LOCATIONS, ("Mac locations", tag, arch, rows))
            if tag == "m60":
                refs.append(ig.methods(ig.apple(blob, False), listing, "graphwarrust"))
        print(
            tag,
            "two slices, 36 locations each, anchors / getters / updates",
            *TAGS["original"],
        )
    return refs


def operation(lines, row, col):
    """Read the token where rustc pointed. Valid only for the pinned source copies."""
    require(
        1 <= row <= len(lines) and 1 <= col <= len(lines[row - 1]),
        ("coordinate", row, col),
    )
    line, token = lines[row - 1].strip(), lines[row - 1][col - 1 :]
    if token == "GodotClass)]":
        return "class"
    if token == "#[godot_api]":
        return "virtual" if "IControl for" in lines[row] else "api"
    host = next(
        m[1] for s in reversed(lines[: row - 1]) if (m := re.match(r" +fn (\w+)", s))
    )
    if host in ("layout_live_entities", "update_entities"):
        if (
            token == "borrow().current_tick();"
            and line == "let tick = clock.borrow().current_tick();"
            and lines[row - 2].strip() == "let clock = client.get_module::<GraphwarTickHandler>();"
        ):
            return "layout-tick"
        if token == "borrow();" and (
            var := re.fullmatch(r"let (life|positions) = \1\.borrow\(\);", line)
        ):
            return "layout-" + var[1]
        raise ValueError(("unexpected layout helper operation", row, col, line))
    if host == "update_sprite" and token.startswith("unwrap().get_width"):
        return "sprite"
    if (
        host in es.LAYERS
        and token == "borrow();"
        and line == "graphics = graphics_handle.borrow();"
    ):
        return host
    if host in ("ready", "process", "draw"):
        if token == "unwrap();" and "get_node_by_name::<GraphwarRootNode>" in line:
            return host + "-root"
        if token == "borrow();" and line == "let backend = graphwar_backend.borrow();":
            return host + "-backend"
        if host == "ready" and token == "borrow_mut().subscribe_to_event(":
            event = re.fullmatch(
                r"entity_drawer::READY_EVENTS\[([0-5])\],", lines[row].strip()
            )
            require(event, ("expected event index", row))
            return f"ready-{event[1]}"
        if host == "process" and lines[row - 2].strip() == (
            "let clock = client.get_module::<GraphwarTickHandler>();"
        ):
            if (line, token) in (
                ("let tick = clock.borrow().current_tick();", "borrow().current_tick();"),
                ("let clock = clock.borrow();", "borrow();"),
            ):
                return "layout-tick"
        if (
            host == "process"
            and token == "borrow()"
            and "get_module::<GraphwarTickHandler>" in lines[row - 2]
        ):
            return "layout-tick"
    if token == "borrow();" and (
        var := re.fullmatch(r"let (\w+) = \1\.borrow\(\);", line)
    ):
        group = {"draw_rings": "ring", es.LABEL: "label", "process": "layout"}.get(host)
        if host == "process" and var[1] in ("play", "loader"):
            group = "process"
        if group:
            return f"{group}-{var[1]}"
    raise ValueError(("unmatched location", row, col, host, line))


def align(lines, sites):
    require(len(sites) == 36 and sites == sorted(set(sites)), "position inventory")
    keys = []
    layouts = 0
    for site in sites:
        key = operation(lines, *site)
        if key.startswith("layout-"):
            key = f"layout-{layouts}-{key[7:]}"
            layouts += 1
        keys.append(key)
    require(Counter(keys) == Counter(KEYS), ("operation inventory", keys))
    return dict(zip(keys, sites, strict=True))


def inversions(index):
    require(
        set(index) == set(KEYS) and len(set(index.values())) == 36,
        "distinct operations",
    )
    return {(a, b) for a, b in combinations(KEYS, 2) if index[a] > index[b]}


def check_order(role, index):
    # The entire residue is the four layout reads after the other process reads.
    remaining = {(layout, later) for layout in KEYS[2:6] for later in KEYS[6:34]}
    expected = set(remaining)
    if role == "baseline":
        expected.add(("api", "sprite"))
        expected.update((tag, ring) for tag in ("api", "sprite") for ring in KEYS[7:16])
    actual = inversions(index)
    require(actual == expected, ("order drift", role, actual ^ expected))
    require(not set(index.values()) & set(LOCATIONS), ("absolute overlap", role))
    return len(actual), len(actual - remaining)


def strict(refs, players):
    """Report the direct-method metric separately from the relative gaps."""
    keys = {(*OWNER, name) for name in es.MEMBERS}
    old, new = players
    require(old.keys() == new.keys(), "player key drift")
    changed = {key for key in old if old[key][0] != new[key][0]}
    require(
        changed == {(*OWNER, name) for name in MOVED},
        ("changed absolute labels", changed),
    )
    x, a = refs
    common = old.keys() & x.keys() & a.keys()
    require({k for k in common if k[:2] == OWNER} == keys, "direct EntityDrawer keys")
    for role, player in zip(SOURCES, players, strict=True):
        exact = {k for k in common if x[k][0] == a[k][0] == player[k][0]}
        require(not exact & keys, "unexpected absolute EntityDrawer hit")
        print(role, "strict", len(exact), "/", len(common), "EntityDrawer 0/7")
        require((len(exact), len(common)) == (299, 323), ("strict groups", role))


def check_method_moves(old, new):
    """The pinned versions use four spaces for these declarations and closing braces."""
    blocks = re.compile(rb"^    fn \w+\([\s\S]*?\n    \}$", re.M)
    before, after = blocks.findall(old), blocks.findall(new)
    require(len(before) == 33 and Counter(before) == Counter(after), "method edit")
    require(Counter(old.splitlines(True)) == Counter(new.splitlines(True)), "line edit")
    require(before != after, "unchanged order")


def check_players(folder, refs, details=False):
    src = es.MODULE.decode()
    old = check_output(["git", "show", BASE + ":" + src], cwd=ig.ROOT)
    new = (folder / "source" / src).read_bytes()
    check_method_moves(old, new)
    players = []
    profile = "linux96v0" if refs else "linux99"
    for role, data in zip(SOURCES, (old, new), strict=True):
        require(sha256(data).hexdigest() == SOURCES[role], ("source changed", role))
        lib = folder / (role + ".so")
        if refs:
            players.append(ig.player(lib))
        else:
            check_producer(profile, lib.read_bytes())
        marks = labels(
            check_output(["llvm-nm", "--defined-only", lib], text=True), "gw2_rebuild"
        )
        diff = check_labels(role, marks)
        sites = bs.elf_locations(lib, FILES)[MODULE]
        index = align(data.decode().splitlines(), sites)
        bad, other = check_order(role, index)
        print(
            profile,
            role,
            "marks",
            *TAGS[role],
            "direct offsets",
            dict(Counter(diff[k] for k in es.MEMBERS)),
            "removals",
            *(diff[k] for k in REMOVALS),
            "inversions",
            bad,
            "/ 630, excluding layout",
            other,
        )
        if details:
            for key, site in zip(KEYS, LOCATIONS, strict=True):
                print(profile, role, key, site, index[key])
    if refs:
        strict(refs, players)


def main():
    ap = ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--linux96v0", type=Path, required=True)
    ap.add_argument(
        "--linux99",
        type=Path,
        help="also check local ordinals and locations in the 1.99 pair",
    )
    ap.add_argument(
        "--details",
        action="store_true",
        help="list each operation and both coordinates",
    )
    args = ap.parse_args()
    for folder in (args.linux96v0, args.linux99):
        if folder:
            for rel in ("baseline.so", "candidate.so", "source/src/entity_drawer.rs"):
                if not (folder / rel).is_file():
                    ap.error(f"not run: missing {folder / rel}")
    refs = originals()
    check_players(args.linux96v0, refs, args.details)
    if args.linux99:
        check_players(args.linux99, None, args.details)
    else:
        print("Not run: Linux 1.99 comparison")


if __name__ == "__main__":
    main()
