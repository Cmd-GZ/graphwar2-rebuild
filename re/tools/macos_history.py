#!/usr/bin/env python3
"""Compare the three pinned Steam archives to the separate 2.0.60 itch.io sample.

All addresses refer to their own slice and version. Historical names are
discovery aids. They never supply target addresses or behavior to the ledgers.
"""
import argparse
import csv
from hashlib import sha256
import plistlib
import re
import struct
import zipfile

from itch_reference import DYLIB, MAC, ROOT, expected, fingerprint, require, resources
from macos_symbols import CPU, Mach, fat_slices, images, render

FIX = ROOT / "fixtures"
HISTORY = MAC / "history"
DELTA = FIX / "macos_history_delta.tsv"
TARGET = "2.0.60"
PACK = "Graphwar.app/Contents/Resources/Graphwar.pck"
PLIST = "Graphwar.app/Contents/Info.plist"


def tsv(filename):
    with (FIX / filename).open(encoding="utf-8") as f:
        yield from csv.DictReader((s for s in f if not s.startswith("#")), delimiter="\t")


def verified(row):
    version = row["version"]
    path = HISTORY / version / row["archive"]
    require(fingerprint(path.read_bytes()) == (int(row["bytes"]), row["sha256"]),
            f"unexpected archive {path}")
    with zipfile.ZipFile(path) as z:
        info = plistlib.loads(z.read(PLIST))
        require(info["CFBundleVersion"] == info["CFBundleShortVersionString"] == version, version)
        blob = z.read(DYLIB)
        require(fingerprint(blob) == (int(row["dylib_bytes"]), row["dylib_sha256"]), DYLIB)
        require(sha256(z.read(PACK)).hexdigest() == row["pck_sha256"], PACK)
    result = {}
    for arch, data in fat_slices(blob).items():
        revisions = set(re.findall(rb"/rustc/([0-9a-f]{40})/", data))
        require(revisions == {row["rustc_path"].encode()}, f"{version} {arch} rustc paths")
        result[arch] = Mach(arch, data)
    return result, path


def load():
    versions, archives = {}, {}
    for row in tsv("macos_history.tsv"):
        version = row["version"]
        versions[version], archives[version] = verified(row)
    require(list(versions) == ["2.0.53", "2.0.54", "2.0.57"], "history manifest differs")
    versions[TARGET] = images()
    for image in versions[TARGET].values():
        require(set(re.findall(rb"/rustc/([0-9a-f]{40})/", image.data)) ==
                {b"88d9e12ae178fab0fb5cc050a94da85685d449ea"}, "target rustc paths")
    archive = MAC / "Graphwar_II_macos.zip"
    require(fingerprint(archive.read_bytes()) == expected("macos")["<zip>"], "target ZIP differs")
    archives[TARGET] = archive
    return versions, archives


def project_paths(machs):
    return {line.split("\t")[2] for line in render(machs).splitlines()[1:]}


def method_key(path):
    # Only complete methods (including trait impls and monomorphizations),
    # never a parent name inferred from its closure or a nested type argument.
    fn = re.fullmatch(r"graphwarrust::(\w+)::(\w+)", path)
    if fn:
        return f"{fn[1]}::_::{fn[2]}"
    method = re.fullmatch(r"<graphwarrust::(\w+)::(\w+)(?:<.*>)?(?: as .*?)?>::(\w+)(?:::<.*>)?", path)
    return "::".join(method.groups()) if method else None


def match_report(groups, paths):
    keys = {method_key(s) for s in paths}
    return {verdict: sorted(names - keys) for verdict, names in groups.items()}


def symbol_table(versions, pattern=None):
    paths = {v: project_paths(m) for v, m in versions.items()}
    if pattern is None:
        names = set.union(*paths.values()) - set.intersection(*paths.values())
    else:
        names = {s for machs in versions.values() for image in machs.values()
                 for s in image.names if pattern.search(s)}
    header = [f"{v}/{a}" for v in versions for a in CPU]
    rows = ["\t".join([*header, "symbol"])]
    for name in sorted(names):
        cols = [",".join(hex(x) for x in sorted(m[a].names.get(name, ()))) or "—"
                for m in versions.values() for a in CPU]
        rows.append("\t".join([*cols, name]))
    return "\n".join(rows) + "\n"


def version_neutral(data, version):
    key = b"application/config/version" + struct.pack("<III", 16, 4, 6)
    require(data.count(key) == 1, "ambiguous version key")
    pos = data.index(key) + len(key)
    require(data[pos:pos + 6] == version.encode(), "project version differs")
    return data[:pos] + data[pos + 6:]


def node_ids(data):
    # PackedScene._bundled dictionary. Validate tag, key length, value type
    # and correspondence to node_count before excluding the integer payload.
    require(data.startswith(b"RSRC") and data[28:40] == b"PackedScene\0", "expected PackedScene")
    key = struct.pack("<II", 5, 9) + b"node_ids\0" + struct.pack("<I", 32)
    count_key = struct.pack("<II", 5, 11) + b"node_count\0" + struct.pack("<I", 3)
    require(data.count(key) == data.count(count_key) == 1, "missing or ambiguous node keys")
    pos = data.index(key) + len(key)
    n, = struct.unpack_from("<I", data, pos)
    count, = struct.unpack_from("<I", data, data.index(count_key) + len(count_key))
    start, end = pos + 4, pos + 4 + 4 * n
    require(0 < n == count and end <= len(data), "inconsistent node ID count")
    return start, end


def compare_packs(archives):
    previous = previous_version = None
    for version, archive in archives.items():
        pack = resources(archive)
        require(len(pack) == 692 and sum(k.endswith(".gdc") for k in pack) == 105, version)
        pack["project.binary"] = version_neutral(pack["project.binary"], version)
        if previous is not None:
            require(pack.keys() == previous.keys(), "PCK paths differ")
            changed = [k for k in pack if pack[k] != previous[k]]
            middle = previous_version == "2.0.54" and version == "2.0.57"
            require(len(changed) == (31 if middle else 0), "unexpected scene count")
            total = different = 0
            for key in changed:
                left, right = previous[key], pack[key]
                require(key.endswith(".scn"), key)
                a, b = node_ids(left)
                require(node_ids(right) == (a, b) and left[:a] == right[:a] and left[b:] == right[b:], key)
                total += (b - a) // 4
                different += sum(left[i:i + 4] != right[i:i + 4] for i in range(a, b, 4))
            require((total, different) == ((868, 868) if middle else (0, 0)), "node IDs differ")
            print(f"{previous_version} → {version}: version + {len(changed)} scenes, "
                  f"{different}/{total} node IDs differ")
        previous, previous_version = pack, version


def report(versions):
    paths = {v: project_paths(m) for v, m in versions.items()}
    all_paths = set.union(*paths.values())
    for version, machs in versions.items():
        names = paths[version]
        starts = "/".join(str(len(m.starts)) for m in machs.values())
        print(f"{version}: {starts} starts, {len(names)} project paths, "
              f"{len(names - paths[TARGET])} outside target, {len(paths[TARGET] - names)} target-only vs this build")
    print(f"{len(all_paths)} total, {len(set.intersection(*paths.values()))} common to all four")
    groups = {"denom:in": set(), "implemented/denom:no-loc": set()}
    for row in tsv("denom_outside.tsv"):
        if row["verdict"] in groups:
            groups[row["verdict"]].add(row["src_fn_group"])
    for source, names in ((TARGET, paths[TARGET]), ("union", all_paths)):
        for label, missing in match_report(groups, names).items():
            size = len(groups[label])
            print(f"{source} {label}: {size - len(missing)}/{size} name keys")
            if source == "union" and missing:
                print("  unmatched:", ", ".join(missing))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--find", type=re.compile, help="also search generic wrappers outside the project")
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    versions, archives = load()
    data = symbol_table(versions, args.find)
    if args.find:
        print(data, end="")
        return
    report(versions)
    compare_packs(archives)
    if args.write:
        DELTA.write_bytes(data.encode())
    else:
        require(data.encode() == DELTA.read_bytes(), f"{DELTA} differs")


if __name__ == "__main__":
    main()
