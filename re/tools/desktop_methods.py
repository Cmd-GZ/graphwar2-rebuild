#!/usr/bin/env python3
"""Ordinary Rust method names in local historical releases. No code execution."""

import argparse
from collections import defaultdict
from hashlib import sha256
import re
from struct import unpack_from
import subprocess

import ios_history_names as ios
import linux_history_names as lh
import macos_symbols as ms
from desktop_history import releases, release_path, RUST
from itch_reference import require

TEXT = re.compile(r"^([0-9a-fA-F]+) [tT] (\S*graphwarrust\S*)$", re.M)


def mac_inputs(data, tag):
    if tag == "m45":
        require(
            unpack_from("<II", data) == (0xFEEDFACF, ms.CPU["x86_64"]),
            "thin Intel slice",
        )
        return {"x86_64": data}
    return ms.fat_slices(data)


def apple(data, legacy):
    def lines(*args):
        return subprocess.run(
            [*args, "-"], input=data, capture_output=True, check=True
        ).stdout.decode()

    text = lines("llvm-nm", "--defined-only")
    starts = lines("llvm-objdump", "--macho", "--function-starts")
    addrs = {int(x, 16) for x in re.findall(r"^[0-9a-fA-F]{16}$", starts, re.M)}
    raw = TEXT.findall(text)
    require(
        raw and all(name.startswith("__ZN" if legacy else "__R") for _, name in raw),
        "Mach-O names",
    )
    require({int(a, 16) for a, _ in raw} <= addrs, "address outside LC_FUNCTION_STARTS")
    return [(int(a, 16), 0, "FUNC", name[1:]) for a, name in raw]


def ordinary(items, legacy):
    require(items, "no project text symbols")
    decoded = lh.demangle(items)
    if legacy:
        return {
            k: v["direct"] for k, v in lh.groups(decoded).items() if v.get("direct")
        }
    out = defaultdict(set)
    for s in decoded:
        k = lh.mac_keys(s.name)
        if k:
            out[k].add(s.addr)
    return dict(out)


def collect():
    for tag, row in releases().items():
        path = release_path(row, RUST)
        data = path.read_bytes()
        require(sha256(data).hexdigest() == row["rust_sha256"], "library digest " + tag)
        v = int(row["project_version"].split(".")[-1])
        if row["os"] == "macos":
            for arch, slice_data in mac_inputs(data, tag).items():
                yield tag, arch, ordinary(apple(slice_data, v < 53), v < 53)
            continue

        if row["os"] == "linux":
            has_table = ".symtab" in lh.command("readelf", "-SW", path).split()
            require(has_table == (v < 53), ".symtab coverage " + tag)
            if not has_table:
                yield tag, "x86_64", None
                continue
        raw = TEXT.findall(lh.command("nm", "-n", "--defined-only", path))
        require(all(name.startswith("_ZN") for _, name in raw), "legacy text names")
        symbols = [(int(a, 16), 0, "FUNC", name) for a, name in raw]
        yield tag, "x86_64", ordinary(symbols, True)


def mobile():
    for v in sorted(ios.HEAD):
        _, ranges = ios.metadata(v)
        _, _, keys = ios.names(v, ranges)
        yield "i" + str(v), "arm64", keys


PLANE = ("graphwar_plane_pos_manager", "GraphwarPlanePosManager", "clear_all_positions")
REPLAY = ("graphwar_replay_control", "GraphwarReplayScreenControl")
LOAD = (*REPLAY, "load_entry_info")
UPDATE = (*REPLAY, "update_replay_list")
BAN = {"clear_bans", "get_connection_ip", "deregister_connection"}
ADDED = {PLANE, LOAD, UPDATE, ios.BUTTON} | {(*ios.OWNER, n) for n in BAN}
ANDROID_ONLY = {
    ("graphwar_crash_reporter", "GraphwarCrashReporter", n)
    for n in ("clear_report", "resolve_default_address")
}


def check_table(table, mobile=False):
    # Distinguish absent static symbol tables from an empty method set.
    if not mobile:
        missing = {("l" + v, "x86_64") for v in ("53a", "53b", "54", "56", "57", "60")}
        require(
            {b for b, k in table.items() if k is None} == missing, "stripped images"
        )
    rows = []
    owners = defaultdict(set)
    for (tag, arch), symbols in table.items():
        if symbols is None:
            continue
        for key, addresses in symbols.items():
            require(addresses and min(addresses) > 0, "method start")
            for pc in addresses:
                owners[tag, arch, pc].add(key)
            rows.append((tag, arch, *key, ",".join(map(hex, sorted(addresses)))))
    counts = (
        len(table),
        len(rows),
        len({r[2:5] for r in rows}),
        sum(map(len, owners.values())),
        len(owners),
        sum(len(s) > 1 for s in owners.values()),
    )
    expected = (
        (10, 3890, 432, 5113, 5113, 0) if mobile else (40, 15226, 630, 19673, 19618, 44)
    )
    require(counts == expected, f"coverage {counts}")
    # Every key includes module, owner and method. Preserve aliases and
    # monomorphizations on distinct axes even if the totals are unchanged.
    serial = "".join("\t".join(r) + "\n" for r in sorted(rows)).encode()
    digest = (
        "fb7eb0c304edb92328f9154397296b2ac0084c8d29115f5dcda8059dc748ddf3"
        if mobile
        else "955af6e7a95a936dce0ca33a2d6517f3324efedc779cbb6c5e0f8d58a25c9980"
    )
    require(sha256(serial).hexdigest() == digest, "address census")
    print(
        "ios" if mobile else "desktop",
        "slices, rows, keys, pairs, starts, shared",
        *counts,
    )
    return {r[2:5] for r in rows}


def witnesses(table, with_ios=False, report=False):
    for image, methods in table.items():
        if methods is None:
            continue
        require(
            ios.BACKEND in methods
            and methods[ios.BACKEND].isdisjoint(methods.get(ios.BUTTON, set())),
            "distinct backend button " + str(image),
        )
    win = {"w53b", "w54", "w56", "w57"}
    expected = {
        PLANE: win | {"w53a"},
        LOAD: {"l45", "w45", "w47", "w48"},
        UPDATE: {"w56", "w57"},
        ios.BUTTON: {"i42", "i44"} if with_ios else set(),
    }
    for n in BAN:
        expected[(*ios.OWNER, n)] = win
    for n in ios.HISTORICAL.values():
        expected[(*ios.OWNER, n)] = win | {"m56"} | ({"i56"} if with_ios else set())
    for key, tags in sorted(expected.items()):
        found = {b for b, names in table.items() if names and key in names}
        want = {(tag, "arm64" if tag[0] in ("m", "i") else "x86_64") for tag in tags}
        require(found == want, "witnesses " + str(key))
        if report:
            print("::".join(key), *sorted(tags))


def compare_prior(desk, phones, all_keys):
    prior = ios.references()
    base = set().union(*prior.values())
    original = set().union(
        *(keys for (tag, _), keys in phones.items() if int(tag[1:]) in ios.INITIAL)
    )
    require(
        (len(base), len(original), len(base | original)) == (624, 431, 626),
        "prior scope",
    )
    require(
        base - all_keys == ANDROID_ONLY and ANDROID_ONLY <= prior["android60"],
        "Android witnesses",
    )
    require(desk - (base | original) == ADDED - {ios.BUTTON}, "desktop additions")
    require(
        all_keys - (base | original) == ADDED and len(all_keys | base) == 633,
        "combined additions",
    )
    print("prior=626 more_desktop=6 more_ios=1 combined=633")


def controls(table):
    for tag, key, other in [
        ("w53b", PLANE, (*ios.OWNER, "clear_bans")),
        ("w45", LOAD, UPDATE),
        ("w47", ios.BACKEND, ios.BUTTON),
    ]:
        row = (tag, "x86_64")
        corrupted = {**table, row: table[row].copy()}
        names = corrupted[row]
        if other in names:
            names[other], names[key] = names[key], names[other]
            fn = check_table
            error = "address census"
        else:
            names[other] = names.pop(key)
            fn = witnesses
            error = "distinct backend" if key == ios.BACKEND else "witnesses "
        try:
            fn(corrupted)
        except ValueError as exc:
            require(str(exc).startswith(error), f"wrong control {exc}")
        else:
            raise ValueError("accepted bad owner or address")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--include-ios", action="store_true")
    p.add_argument(
        "--compare-prior",
        action="store_true",
        help="also require earlier Linux, Windows, macOS and Android references",
    )
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    if args.compare_prior and not args.include_ios:
        p.error("--compare-prior requires --include-ios")
    desk = {(tag, a): k for tag, a, k in collect()}
    keys = check_table(desk)
    if args.negative:
        controls(desk)
    phones = {}
    if args.include_ios:
        phones = {(tag, a): k for tag, a, k in mobile()}
        all_keys = keys | check_table(phones, True)
        require(len(all_keys) == 631, "41-release union")
        print("41-release union", len(all_keys))
        if args.compare_prior:
            compare_prior(keys, phones, all_keys)
    witnesses(desk | phones, args.include_ios, report=True)
    print(f"PASS desktop=31 ios={len(phones)} controls={3 * args.negative}")


if __name__ == "__main__":
    main()
