"""Verify the Android 2.0.60 project Location keys against relocated file paths.

Recompute the earlier substring rule as a negative control. Check both columns
and all grouped functions, including keys found only inside child closures.
"""

import argparse
import collections
from hashlib import sha256
from pathlib import Path
import struct

import global_triage as gt
from linux_oracle import _require as need


def android_locations():
    """Reproduce the prior classifier and test for generated FFI paths."""
    import naming_android as na

    rows = gt.read_tsv(gt.DENOM_TSV)
    data = {int(r["android_addr"], 16): r for r in rows}
    side, _, size, nxt, starts = gt._denom_android()
    need(len(rows) == len(data) and set(data) == set(starts), "entry population")
    ranges = {a: min(size[a], nxt[a] - a) for a in starts}
    need(all(n == int(data[a]["real_span"]) for a, n in ranges.items()), "function spans")
    image = Path(gt.ANDROID_SO)
    need(
        sha256(image.read_bytes()).hexdigest()
        == "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
        "Android SHA-256",
    )
    features = na.extract(side, ranges, arm64=True)
    old, new, grouped = set(), set(), collections.defaultdict(set)
    observed = {
        r["src_fn_group"]
        for r in data.values()
        if r["verdict"] in ("denom:in", "implemented/denom:no-loc")
    }
    for addr, f in features.items():
        record = data[addr]
        keys = {"game_loc": set(), "other_loc": set()}
        for path, line in f["locs"]:
            is_project = Path(path).parent == Path("src") and path.endswith(".rs")
            need(gt._denom_game_key(path) == is_project, (hex(addr), path))
            if is_project:
                new.add((addr, path, line))
            if path.endswith(".rs") and not any(
                z in path for z in ("/rustc/", "/.cargo/", "cargo/registry")
            ):
                old.add((addr, path, line))
            keys["game_loc" if is_project else "other_loc"].add(f"{Path(path).name}:{line}")
        for name, values in keys.items():
            need((",".join(sorted(values)) or "0") == record[name], (hex(addr), name, values))
        # Parent groups also use locations found only in child closures.
        if record["src_fn_group"] in observed:
            grouped[record["src_fn_group"]].add(addr)
    extras = old - new
    need(
        len(features) == 1244 and len(old) == 2045 and len(new) == 2043 and not new - old,
        "location census",
    )
    expected = {
        0x422590: (0x853BF0, 0x17C584, 133, 28, 36, "table_scene_classes.rs"),
        0x44A540: (0x8553D0, 0x17C584, 133, 28, 36, "table_scene_classes.rs"),
    }
    need({pc for pc, _, _ in extras} == set(expected), "generated-file users")
    for pc, path, line in sorted(extras):
        loc, string, length, n, col, basename = expected[pc]
        refs, *_ = na._collect_arm64(na.capstone_or_die(), side.elf, pc, pc + ranges[pc])
        need(loc in refs and side.rel[loc] == (side.relk, string), ("Location pointer", hex(pc)))
        need(
            struct.unpack("<QII", side.elf.read(loc + 8, 16)) == (length, line, col),
            ("Location metadata", hex(pc)),
        )
        need(
            n == line
            and path.endswith("godot-ffi-9e8f6ac1c064f11b/out/" + basename)
            and side.elf.read(string, length) == path.encode(),
            ("source path", hex(pc)),
        )
        print(f"{pc:#x} -> {loc:#x} -> {string:#x} {path}:{line}:{col}")

    # The old ADR decoder added PC twice. Both spurious addresses happen
    # to hold real panic metadata, so validating the relocation alone is insufficient.
    for pc, site, target, false_loc, basename, line in (
        (0x42641C, 0x426440, 0x425C20, 0x84C060, "graphwar_plane_pos_manager.rs", 124),
        (0x4BB508, 0x4BBE08, 0x3EEF28, 0x8AAD30, "gdextension_interface.rs", 1324),
    ):
        raw, = struct.unpack("<I", side.elf.read(site, 4))
        need(raw & 0x9F000000 == 0x10000000, ("ADR", hex(site)))
        imm = (raw >> 5 & 0x7FFFF) << 2 | (raw >> 29 & 3)
        addr = site + (imm ^ 0x100000) - 0x100000
        need(addr == target and site + addr == false_loc, ("resolved ADR", hex(site)))
        refs, *_ = na._collect_arm64(na.capstone_or_die(), side.elf, pc, pc + ranges[pc])
        need(addr in refs and false_loc not in refs, ("double-PC reference", hex(pc)))
        kind, (source, number) = side.describe_ref(false_loc)
        need(kind == "loc" and Path(source).name == basename and number == line, ("decoy", hex(false_loc)))
        print(f"{site:#x} ADR -> {addr:#x}, excluded {false_loc:#x} {basename}:{number}")

    def no_loc(entries):
        seen = {a for a, _, _ in entries}
        return {g for g, addresses in grouped.items() if addresses.isdisjoint(seen)}

    before, after = no_loc(old), no_loc(new)
    need(
        after
        == {r["src_fn_group"] for r in data.values() if r["verdict"] == "implemented/denom:no-loc"},
        "current grouping",
    )
    need(
        len(grouped) == 434
        and len(before) == 132
        and len(after) == 133
        and after - before == {"graphwar_function_input::GraphwarFunctionInput::update_sizes"},
        "same groups except update_sizes",
    )
    need(
        collections.Counter(r["verdict"] for r in rows if r["form"] == "business")
        == {"denom:in": 364, "implemented/denom:no-loc": 195, "na:other": 13}
        and all(
            r["subclass"] == "serde-derive"
            for r in rows
            if r["form"] == "business" and r["verdict"] == "na:other"
        ),
        "business addresses",
    )
    print(f"Android 1244 rows, old {len(old)} keys, src/*.rs {len(new)}, 434 groups, no-loc 132 -> 133")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    android_locations()
