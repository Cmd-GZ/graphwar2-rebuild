"""Separate sampler type arguments, v0 groups, and source order in EffectDrawer.

Use the three Linux 1.96 v0 players from effect_drawer_build.sh. Compare
absolute labels as well as gaps from CLASS_ID. Never add nested closure
observations to the ordinary method denominator.
"""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re
from subprocess import check_output
from struct import unpack
from tempfile import TemporaryDirectory

import impl_batch4_sites as bs
import impl_groups as ig
from impl_godot_ordinals import class_marks, ordinal
from itch_reference import require
from linux_oracle import REF_DIR
import player_type_arguments as at
from setup_guard_paths import direct
from v2_task_d12_calls import LinuxElf

MODULE = "effect_drawer"
OWNER = (MODULE, "EffectDrawer")
NEW = MODULE, "EffectData", "new"
STEP = OWNER + ("step_effect",)
PATH = b"src/effect_drawer.rs"
FILES = {PATH: MODULE}
PHASES = ("baseline", "uniform", "candidate")
SOURCES = {
    "baseline": "9d6d67aa85313bed2619ed2005a0a5ae9dc0be19422078b25b3075b2b6a1cbaa",
    "uniform": "1229437c609c2106db62f806f098dfdf98136195a5b659f09c27681e5a46d22a",
    "candidate": "d1ed10f5500348a33b640d738fdbfa9a1ca9fbca332419975217a1a64d505dd5",
}

PC = [
    (28, 10),
    (245, 1),
    (250, 45),
    (253, 49),
    (256, 41),
    (275, 41),
    (291, 72),
    (292, 64),
    (356, 41),
    (456, 18),
    (466, 1),
    (479, 129),
    (481, 62),
    (509, 133),
    (511, 58),
    (530, 125),
    (532, 58),
]
KEYS = "class api effects table time expired obstacles clock frame event virtual ready.root ready.backend process.root process.backend draw.root draw.backend".split()


def labels(listing, crate):
    """The new symbol may be generic. add and remove may survive only inside retain."""
    cls, storage = class_marks(listing, crate)[OWNER]
    prefix = re.compile(
        r"([MX](?:s[0-9a-zA-Z]*_)?)Nt(Nt)?Cs[0-9a-zA-Z]+_"
        + ig.field(crate)
        + ig.field(MODULE)
        + r"(7runtime)?NtB[0-9a-zA-Z]*_12EffectDrawer(.+)"
    )
    slots = {key: set() for key in ("new", "step", "add", "remove", "virtual", "ready")}
    for raw in re.findall(
        r"^[0-9a-fA-F]+ [tT] _?(_R\S*13effect_drawer\S*)$", listing, re.M
    ):
        if "10EffectData3new" in raw:
            hit = re.match(
                r"_RI?Nv(M(?:s[0-9a-zA-Z]*_)?)NtCs[0-9a-zA-Z]+_"
                + ig.field(crate)
                + r"13effect_drawerNtB[0-9a-zA-Z]*_10EffectData3new",
                raw,
            )
            require(hit, ("constructor", raw))
            slots["new"].add(hit[1])
            continue
        if "22remove_expired_effects" in raw and "9hashbrown3map" in raw:
            decoded = check_output(["c++filt", raw], text=True)
            require(
                "::effect_drawer::EffectDrawer>::remove_expired_effects::{closure#0}>"
                in decoded,
                decoded,
            )
            hit = re.search(
                r"6retainNCNv(M(?:s[0-9a-zA-Z]*_)?)(Nt)?(B[0-9a-zA-Z]*_)(7runtime)?Nt\3?12EffectDrawer22remove_expired_effects0",
                raw,
            )
            require(hit, raw)
            slots["remove"].add(("runtime." if hit[4] else "") + hit[1])
            continue
        m = prefix.search(raw)
        if not m:
            continue
        mark, sub, r, tail = m.groups()
        require(bool(sub) == bool(r), ("scope", raw))
        if tail.startswith("11step_effect"):
            key = "step"
        elif tail.startswith("15add_new_effects"):
            key = "add"
        elif "22ImplementsGodotVirtual14___virtual_call" in tail:
            key = "virtual"
        elif "8IControl5ready" in tail:
            key = "ready"
        else:
            continue
        require(
            mark[0] == ("X" if key in ("virtual", "ready") else "M"),
            ("identity", key, raw),
        )
        require(not sub or key == "add", ("nested declaration", key, raw))
        slots[key].add(("runtime." if sub else "") + mark)
    require(all(len(s) <= 1 for s in slots.values()), ("multiple labels", slots))

    def val(k):
        return next(iter(slots[k]), "-")

    return [
        cls,
        val("new"),
        val("step"),
        val("add"),
        val("remove"),
        storage,
        val("virtual"),
        val("ready"),
    ]


def relative(tags):
    return [
        ordinal(v) - ordinal(tags[0]) if v != "-" and "." not in v else v
        for v in tags[2:]
    ]


def references():
    table = ig.releases()
    for tag in ig.TAGS:
        row = table[tag]
        data = ig.release_path(row, ig.RUST).read_bytes()
        require(sha256(data).hexdigest() == row["rust_sha256"], ("digest", tag))
        slices = ig.mac_inputs(data, tag)
        require(set(slices) == set(ig.ARCHS), tag)
        for arch, blob in slices.items():
            listing = check_output(
                ["llvm-nm", "--defined-only", "-"], input=blob
            ).decode()
            tags = labels(listing, "graphwarrust")
            print(tag, arch, *tags)
            require(
                tags
                == [
                    "Xs1_",
                    "Ms0_",
                    "Msc_",
                    "Msc_",
                    "Msc_" if arch == "x86_64" else "-",
                    "Msd_",
                    "Xsm_",
                    "Xso_",
                ],
                (tag, arch, tags),
            )
            img = bs.Image(tag, arch, bs.machine(arch == "arm64"), {}, 0, None, 0, "")
            bs.load_segments(img.vm, blob)
            locs = sorted((r, c) for _, r, c, _ in bs.location_rows(img, FILES))
            require(locs == PC, (tag, arch, locs))


def original_sites():
    """Assign all 17 positions to enclosing routines and five borrow checks."""
    e = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    require(
        e.rel[0x9BAC98] == 0x3C2530
        and (0x3C30C1, 0x3C2530) in direct(e.disasm_fde(0x3C2BC0), e),
        "call control",
    )
    literals = {
        lo + m.start()
        for lo, hi, off, _ in e.segs
        for m in re.finditer(re.escape(PATH), e.data[off : off + hi - lo])
    }
    locs = {}
    for ptr, value in e.rel.items():
        if value in literals:
            size, line, column = unpack("<QII", e.rd(ptr + 8, 16))
            if size == len(PATH):
                locs[ptr] = line, column
    require(sorted(locs.values()) == PC, locs)
    seen = set()
    for start, expected in (
        (0x4E02B0, [245]),
        (0x4E0430, [245]),
        (0x4E1520, [356, 530, 532]),
        (0x4E25B0, [479, 481]),
        (0x4E2A30, [291, 292]),
        (0x4E2D50, [456]),
        (0x4E2F80, [250, 253, 256, 275, 509, 511]),
        (0x4E7BC0, [466]),
        (0x4E7E10, [28]),
        (0x4EA690, []),
    ):
        ops = list(e.disasm_fde(start))
        refs = {i.address: locs[p][0] for i in ops if (p := e.rip_target(i)) in locs}
        require(sorted(set(refs.values())) == expected, (hex(start), refs))
        seen.update(refs.values())
        if start not in (0x4E2F80, 0x4E1520):
            continue
        calls = dict(direct(ops, e))
        for src, target, line in (
            (0x4E320C, 0x46A600, 250),
            (0x4E326E, 0x46BD00, 253),
            (0x4E32CA, 0x46AA50, 256),
            (0x4E343E, 0x46AA50, 275),
            (0x4E17F7, 0x46AA50, 356),
        ):
            if line not in expected:
                continue
            require(calls[src] == target, (hex(src), hex(target)))
            j = next(k for k, i in enumerate(ops) if i.address == src)
            [(idx, ref)] = [
                (idx, int(x.op_str, 16))
                for idx, x in enumerate(ops[j + 1 : j + 11], j + 1)
                if x.mnemonic == "jae" and int(x.op_str, 16) in refs
            ]
            require(
                ops[idx - 1].mnemonic == "cmp"
                and any("+ 0x10]" in x.op_str for x in ops[idx - 3 : idx]),
                "borrow check",
            )
            require(refs[ref] == line and calls[ref + 7] == 0x925320, (hex(src), line))
    require(sorted(seen) == [line for line, _ in PC], "incomplete Linux sites")


def sources(folder):
    old = check_output(
        ["git", "show", "61549191dcb7f9e36a551ae7fa655dc9829639a1:src/effect_drawer.rs"]
    )
    diff = Path(__file__).resolve().parents[1] / "fixtures/effect_uniform.patch"
    with TemporaryDirectory() as root:
        base = Path(root) / "effect_drawer.rs"
        base.write_bytes(old)
        mid = check_output(
            ["patch", "--batch", "--fuzz=0", "--silent", "-o", "-", base, diff],
            cwd=root,
        )
    final = (folder / "source" / PATH.decode()).read_bytes()
    result = {}
    for name, data in zip(PHASES, (old, mid, final), strict=True):
        require(sha256(data).hexdigest() == SOURCES[name], ("source changed", name))
        result[name] = data.decode().splitlines()
    return result


def position(text, i, j):
    line = text[i - 1].strip()
    require(0 < j <= len(text[i - 1]), (i, j))
    if "GodotClass" in line:
        return "class"
    if "godot_api" in line:
        return "virtual" if "impl IControl" in text[i] else "api"
    if (
        "live_root(" in line
        or "let backend = link." in line
        or "backend.borrow_mut" in line
    ):
        host = next(
            m[1] for x in text[i - 2 :: -1] if (m := re.match(r"\s*fn (\w+)", x))
        )
        return host + (".root" if "live_root" in line else ".backend")
    if "effect_id" in line or "panic!()" in line:
        return "event"
    if "remove_expired_effects" in line:
        return "expired"
    if "borrow()" in line:
        key = line.split()[1]
        return (
            "frame"
            if key == "time" and "draw_frame(" in "\n".join(text[i - 21 : i])
            else key
        )
    raise ValueError((i, j, line))


def order(name, text, library):
    locations = bs.elf_locations(library, FILES)[MODULE]
    keys = [position(text, i, j) for i, j in locations]
    require(Counter(keys) == Counter(KEYS), (keys, locations))
    count = bs.inversions([KEYS.index(k) for k in keys])
    print(name, "order", count, "/ 136", *keys)
    require(count == (0 if name == "candidate" else 82), ("inversions", name, count))
    return keys


def identity_delta(players):
    refs = ig.reference()
    x, a = (refs["m60", arch] for arch in ig.ARCHS)
    direct = [ig.player(p) for p in players]
    for role, d, expected in zip(
        PHASES, direct, ((304, 328), (304, 329), (305, 329)), strict=True
    ):
        common = d.keys() & x.keys() & a.keys()
        exact = sum(x[k][0] == a[k][0] == d[k][0] for k in common)
        print(role, "strict", exact, "/", len(common))
        require((exact, len(common)) == expected, (role, exact, len(common)))
    old, mid, new = direct
    require(
        old.keys() | {NEW} == mid.keys() == new.keys() and NEW not in old,
        "direct key drift",
    )
    require(not any(old[k][0] != mid[k][0] for k in old), "sampler changed group")
    require(
        {k for k in mid if mid[k][0] != new[k][0]} == {NEW, STEP},
        "other changed labels",
    )
    keys = at.plain_keys(at.ms.images())
    before, uniform, after = map(at.symbols, players)
    k = (*NEW, "")
    require(
        {key for key in keys if before.get(key) != uniform.get(key)} == {k},
        "sampler delta",
    )
    require(
        not any(uniform.get(key) != after.get(key) for key in keys), "group type drift"
    )
    require(
        before[k] == [(None, "::<&mut rand::random<f64>>", False, 1)]
        and after[k] == [(None, None, False, 1)],
        ("sampler types", before[k], after[k]),
    )
    stats, extras = at.changes(keys, before, after)
    print("Plain Mac keys against candidate", stats)
    require(Counter(bool(key[3]) for key in extras) == {False: 9, True: 4}, extras)
    require(sum(stats.values()) == 473 and stats["direct", "missing"] == 17, stats)


def confirm(folder):
    src = sources(folder)
    original_sites()
    references()
    players = []
    orders = []
    for name in PHASES:
        lib = folder / (name + ".so")
        players.append(lib)
        tags = labels(
            check_output(["llvm-nm", "--defined-only", lib], text=True), "gw2_rebuild"
        )
        expected = (
            ["Xs3_", "Ms0_", "Mse_", "Mse_", "Mse_", "Msf_", "Xso_", "Xsq_"]
            if name == "candidate"
            else [
                "Xsr_",
                "Ms3_",
                "Ms1_",
                "runtime.M",
                "runtime.M",
                "MsJ_",
                "XsE_",
                "XsG_",
            ]
        )
        require(tags == expected, (name, tags))
        print(name, *tags, "relative", relative(tags))
        if name == "candidate":
            require(relative(tags) == [11, 11, 11, 12, 21, 23], tags)
        orders.append(order(name, src[name], lib))
    require(orders[0] == orders[1], "uniform reordered sites")
    identity_delta(players)


def main():
    ap = ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--linux96v0", required=True, type=Path)
    args = ap.parse_args()
    confirm(args.linux96v0)


if __name__ == "__main__":
    main()
