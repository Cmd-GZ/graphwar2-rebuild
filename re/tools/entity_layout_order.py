"""Compare EntityDrawer layout reads in source order and compiled address order.

Inspect all desktop releases and the Android reference. Optional iOS checks
only read unencrypted symbol metadata. A Location pool can distinguish specific
builds, not prove an original identifier, receiver or lexical function.
"""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re
from struct import unpack_from
from subprocess import check_output

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_REG_RIP

from desktop_history import RUST, release_path, releases
from desktop_history_vm import images, location_rows
from desktop_methods import mobile
import entity_drawer_groups as eg
import entity_source_gap as es
import godot_method_groups as gm
from room_row_groups import unchanged_methods
from itch_reference import require
from naming_android import Elf64, rela_entries
from pending_state_history import check_producer

SOURCES = {
    "baseline": "41d0b069a320725ef43bd4804a6da0ce5233c4e28168f0decd56d3ff0a30d280",
    "candidate": "4460c5bdce910415d4194e42450ba0a173df016490ec25e891a4ded4c68c3e3a",
    "nested": "3dc9b8cf79f21fe69a01a9b1c86df145d3e99ce7c10eb690838449fd2387b3a9",
    "short": "dd8885a161931cb60b63b4c393952f8a5ea96f839c8d6cd727a3248b79cbeecb",
    "late": "49539c61a87d26d98e59252f196527885e705f3a81ed66e7919effd4c9b3ae11",
}
TARGET = dict(zip(eg.KEYS, eg.LOCATIONS, strict=True))
LAYOUT = tuple(eg.KEYS[2:6])
GET_HAT = es.LAYERS[2]
TIME = "layout-2-tick"
NEIGHBORS = {
    "early": ("class", TIME, LAYOUT[1], LAYOUT[0], LAYOUT[3], "sprite"),
    "modern": ("sprite", *LAYOUT, GET_HAT),
    "literal-first": ("sprite", *LAYOUT, GET_HAT),
    "baseline": ("process-play", *LAYOUT),
    "nested": ("class", *LAYOUT, "draw-root"),
}
DIRECT = (*es.MEMBERS[:2], es.TRI, GET_HAT, es.LABEL, es.LAYERS[1], es.LAYERS[0])


def check_window(slots, order, *, win=False):
    """Check four reads, their enclosing neighbors and record stride."""
    require(len(slots) == len(set(slots.values())) == len(TARGET), "distinct slots")
    require(set(slots) == set(TARGET), "slot roles")
    window = NEIGHBORS[order]
    keys = sorted(slots, key=slots.get)
    pos = keys.index(window[0])
    require(
        keys[pos : pos + len(window)] == list(window), ("physical order", order, keys)
    )
    gaps = [slots[b] - slots[a] for a, b in zip(window, window[1:])]
    require(gaps[1:4] == [24] * 3, ("four adjacent records", gaps))
    if order in ("early", "modern"):
        end = 40 if win and order == "modern" else 24
        require(gaps == [24] * 4 + [end], ("neighbor spacing", gaps))
    if order == "literal-first":
        require(win and gaps == [40, 24, 24, 24, 24], ("preceding literal", gaps))
    return slots[window[1]]


def check_methods(names, early):
    found = {k[2]: v for k, v in names.items() if k[:2] == eg.OWNER}
    require(set(found) == set(DIRECT), "direct key set")
    seq = sorted((pc, name) for name, addresses in found.items() for pc in addresses)
    require(len({p for p, _ in seq}) == len(DIRECT), "method aliases")
    require(
        tuple(name for _, name in seq) == (es.MEMBERS if early else DIRECT),
        "direct method order",
    )
    return {name: pc for pc, name in seq}


def literal_target(pe, tri):
    """Find draw_polygon from the named triangle method, not by first string hit."""
    (size,) = [q - p for p, q in pe.pdata_funcs() if p + pe.image_base == tri]
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    decoder.detail = True
    hits = []
    for op in decoder.disasm(pe.read(tri, size), tri):
        if op.mnemonic != "lea" or op.operands[-1].mem.base != X86_REG_RIP:
            continue
        target = op.address + op.size + op.operands[-1].mem.disp
        if pe.read(target, 12) == b"draw_polygon":
            hits.append((op.address, target))
    (hit,) = hits
    return hit


def windows(tag, addresses, slots, early):
    row = releases()[tag]
    pe = es.PE(release_path(row, RUST))
    require(sha256(pe.data).hexdigest() == row["rust_sha256"], tag)
    pc, target = literal_target(pe, addresses[es.TRI])
    left, right = ("label-soldiers", "api") if early else (LAYOUT[-1], GET_HAT)
    require(
        target == slots[left] + 24 and target < slots[right], ("draw_polygon slot", tag)
    )
    if early:
        require(pe.read(target + 12, 10) == b"on_resized", "on_resized literal")
    else:
        require(target + 16 == slots[right], "triangle literal gap")
    return f"triangle={pc:#x}->{target:#x}"


def reference_slots(records, early=False, win=False):
    require(
        len(records) == 36 and sorted(records.values()) == eg.LOCATIONS,
        "reference row/column set",
    )
    invert = {row: p for p, row in records.items()}
    slots = {key: invert[site] for key, site in TARGET.items()}
    return slots, check_window(slots, "early" if early else "modern", win=win)


def originals(ios, trace):
    eg.linux_sites()
    counts = Counter()
    for img in images():
        records = {p: (row, col) for _, row, col, p in location_rows(img, eg.FILES)}
        order = "early" if img.early else "modern"
        slots, first = reference_slots(records, img.early, img.win)
        counts[order] += 1
        extra = ""
        if img.names is not None:
            addresses = check_methods(img.names, img.early)
            counts["direct-" + order] += 1
            if img.win:
                extra = windows(img.tag, addresses, slots, img.early)
                counts["triangles"] += 1
        if trace:
            print(img.tag, img.arch, f"{first:#x}", order, extra)
    require(
        counts
        == Counter(
            early=16,
            modern=24,
            triangles=10,
            **{"direct-early": 16, "direct-modern": 18},
        ),
        counts,
    )
    print("Desktop physical and symbol controls", dict(counts))
    records, names, _ = es.android()
    slots, first = reference_slots(records)
    require(tuple(sorted(DIRECT, key=names.get)) == DIRECT, "Android direct order")
    print("Android", hex(first), "modern")
    if ios:
        counts = Counter()
        for tag, arch, names in mobile():
            early = int(tag[1:]) < 53
            check_methods(names, early)
            counts["early" if early else "modern"] += 1
        require(counts == Counter(early=6, modern=4), counts)
        print("iOS direct method order only", dict(counts))


def player_slots(path, arm):
    """Use physical addresses, not the order of relocation records."""
    elf = Elf64(path)
    require(elf.em == (183 if arm else 62), "ELF arch")
    relative = 1027 if arm else 8
    ro, relro = elf.sec(".rodata"), elf.sec(".data.rel.ro")
    rows = {}
    for slot, kind, _, ptr in rela_entries(elf, ".rela.dyn"):
        if (
            kind != relative
            or not relro["addr"] <= slot <= relro["addr"] + relro["size"] - 24
        ):
            continue
        if not ro["addr"] <= ptr <= ro["addr"] + ro["size"] - len(es.MODULE):
            continue
        size, row, col = unpack_from("<QII", elf.data, elf.va2off(slot) + 8)
        if size != len(es.MODULE):
            continue
        off = elf.va2off(ptr)
        if elf.data[off : off + size] == es.MODULE:
            require((row, col) not in rows, "duplicate player site")
            rows[row, col] = slot
    require(len(rows) == 36, "player site count")
    return rows


def lexical(role, index):
    crossed = {
        "baseline": eg.KEYS[6:34],
        "nested": eg.KEYS[6:34],
        "late": ["sprite"],
        "candidate": [],
        "short": [],
    }[role]
    want = {(k, b) for k in LAYOUT for b in crossed}
    require(
        eg.inversions(index) == want,
        ("lexical order", role, eg.inversions(index) ^ want),
    )
    return len(want)


def direct_player(listing):
    # The two cross builds use legacy mangling.
    raw = re.findall(
        r"^([0-9a-fA-F]+) [tT] _ZN11gw2_rebuild13entity_drawer12EntityDrawer(\d+)([a-z_]+)17h[0-9a-f]{16}E$",
        listing,
        re.M,
    )
    names = {}
    for pc, n, name in raw:
        require(len(name) == int(n), "legacy name length")
        names.setdefault((*eg.OWNER, name), []).append(int(pc, 16))
    return check_methods(names, False)


def player(profile, folder, role):
    raw = (folder / (role + ".rs")).read_bytes()
    require(sha256(raw).hexdigest() == SOURCES[role], ("player source", role))
    win = profile == "win96"
    path = folder / (role + (".dll" if win else ".so"))
    data = path.read_bytes()
    check_producer(profile, data)
    listing = check_output(["llvm-nm", "--defined-only", path], text=True)
    if profile.startswith("linux"):
        eg.check_labels("candidate", eg.labels(listing, "gw2_rebuild"))
    else:
        direct = direct_player(listing)
    names = [
        s
        for s in listing.splitlines()
        if "13entity_drawer" in s
        and ("layout_live_entities" in s or "update_entities" in s)
    ]
    require(not names, ("new helper symbol", names))
    extra = ""
    if win:
        pe = es.PE(path)
        records = es.locations(
            pe.read, ((p, pe.u64(p)) for t, p in pe.relocs() if t == 10)
        )
        require(
            len(set(records.values())) == len(records) == 36, "PE player site count"
        )
        records = {row: p for p, row in records.items()}
    else:
        records = player_slots(path, profile == "arm96")
    index = eg.align(raw.decode().splitlines(), sorted(records))
    bad = lexical(role, index)
    slots = {k: records[p] for k, p in index.items()}
    if role in ("baseline", "nested"):
        order = role if profile.startswith("linux") else "baseline"
    else:
        order = "literal-first" if win and role != "short" else "modern"
    first = check_window(slots, order, win=win)
    if win:
        pc, literal = literal_target(pe, direct[es.TRI])
        left = LAYOUT[-1] if role == "short" else "sprite"
        right = LAYOUT[0] if role in ("candidate", "late") else GET_HAT
        require(
            literal == slots[left] + 24 and literal + 16 == slots[right],
            ("literal position", role),
        )
        extra = f"triangle={pc:#x}->{literal:#x}"
    digest = sha256(data).hexdigest()
    print(profile, role, hex(first), order, "inversions", bad, extra, "sha256", digest)
    return digest, index, slots


def reject(name, fn):
    try:
        fn()
    except ValueError:
        print("rejected", name)
        return
    raise ValueError(("false acceptance", name))


def controls(profile, cases):
    count = 0
    win = profile == "win96"
    for role in ("baseline", "nested"):
        reject(
            role + " as extracted",
            lambda: check_window(cases[role][2], "modern", win=win),
        )
        count += 1
    reject("late as candidate", lambda: lexical("candidate", cases["late"][1]))
    count += 1
    swapped = cases["short"][2].copy()
    a, b = LAYOUT[0], LAYOUT[3]
    swapped[a], swapped[b] = swapped[b], swapped[a]
    reject("swapped position sites", lambda: check_window(swapped, "modern", win=win))
    changed = cases["short"][2].copy()
    changed[TIME] += 8
    reject("misaligned tick slot", lambda: check_window(changed, "modern", win=win))
    count += 2
    if win:
        reject(
            "long as short",
            lambda: check_window(cases["candidate"][2], "modern", win=True),
        )
        reject(
            "short as long",
            lambda: check_window(cases["short"][2], "literal-first", win=True),
        )
        count += 2
    return count


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--ios", action="store_true")
    route = parser.add_mutually_exclusive_group(required=True)
    route.add_argument("--originals-only", action="store_true")
    route.add_argument(
        "--builds",
        type=Path,
        help="parent directory of linux96v0, linux99, win96 and arm96",
    )
    args = parser.parse_args()
    originals(args.ios, args.trace)
    if not args.ios:
        print("iOS symbols not checked")
    if args.originals_only:
        print("Player variants not run")
        return
    seen = set()
    tests = 0
    for profile in ("linux96v0", "linux99", "win96", "arm96"):
        folder = args.builds / profile
        cases = {role: player(profile, folder, role) for role in SOURCES}
        seen.update(x[0] for x in cases.values())
        tests += controls(profile, cases)
    require(len(seen) == 20, "reused player")
    unchanged_methods(
        gm.reference(),
        {
            profile: [args.builds / profile / f"{role}.so" for role in ("baseline", "short")]
            for profile in ("linux96v0", "linux99")
        },
    )
    print(len(seen), "distinct optimized libraries;", tests, "negative controls")


if __name__ == "__main__":
    main()
