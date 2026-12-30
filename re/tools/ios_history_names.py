#!/usr/bin/env python3
"""Check ordinary Rust names in user-supplied iOS frameworks.

Only open the named framework. Read its Mach header, function starts, nlist
and string and export tables. No account data, code, resources or full IPA fingerprints.
"""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from struct import iter_unpack
import subprocess
from zipfile import ZipFile

import linux_history_names as lh
from itch_reference import require
from macos_symbols import function_starts
from ios_reference import RUST, MEMBERS, headers, metadata_ranges, read_image

MEMBER = RUST + "libgraphwarrust"
# SHA-256 of the 32-byte header plus load commands, including LC_UUID.
HEAD = {
    41: "3a4823b95a97552be9cf263a0f3c386316e04cbf5766551e514633d718b70e8d",
    50: "10bc2e61d718bc21ac3d7deb5b9cabe92bed484eee17c396ded3954b12cbaf22",
    51: "1a2f29fd8d909e6ea38edf4f860430cb9d4dc2a225711c5b0c1c8c97b9771d42",
    54: "e6f81aa4d8f4b8d0e7bb9a3f90bb703ff5eb22b1241b502f7813e501b6655ff7",
    56: "ce42a80cf469edbaf1d953ea391bf4c1d7a52ad4fb7319f0a95152616ec1c193",
    57: "538969b96bfb968b8270335ec8e7972a9782682bb4d3772062e4515469867280",
    60: "5209a734201e870331791323b06996fb912dccfa52b4addc4b51fcafd35242b9",
}
INITIAL = tuple(HEAD)
HEAD.update(
    {
        42: "6644648584d0a283ec82ccece09cb9677f4ad08e0f3ad305fd3853f92e7b0064",
        44: "0434116826788e26d537be518a19986e1741e6b5908bd880d82328f03e75aaeb",
        45: "eff4da0338f7b42992afee9ca40001b7b255b5d7504eebda2377482f8630c883",
    }
)
BUTTON = ("function_button_manager", "FunctionButtonManager", "button_pressed")
BACKEND = ("graphwar_backend", "GraphwarBackend", "button_pressed")
BUTTON_PC = 0x445E8
BUTTON_NAME = "__ZN12graphwarrust23function_button_manager21FunctionButtonManager14button_pressed17hcb23fcf31e1025f6E"
OWNER = ("graphwar_ban_list", "GraphwarBanList")
HISTORICAL = {0x115A04: "register_connection", 0x115EF8: "ban_ip"}
STEM = "__RNvMNtCsgXBVgKLvJGO_12graphwarrust17graphwar_ban_listNtB2_15GraphwarBanList"


def metadata(version, source=None):
    with ZipFile(lh.REF / f"ios/2.0.{source or version}/gw2.ipa") as archive:
        [info] = [i for i in archive.infolist() if i.filename == MEMBER]
        require(
            0 < info.file_size <= MEMBERS[MEMBER] and not info.flag_bits & 1, "member"
        )
        sdk = 0x110500 if version < 54 else 0x1A0500
        with archive.open(info) as f:
            view = read_image(
                f,
                info.file_size,
                6,
                0x0C0000,
                sdk=sdk,
                tables=True,
                fingerprint=HEAD[version],
            )
        commands = headers(view, 6, 0x0C0000, sdk=sdk)
        return view, [view[o : o + n] for o, n in metadata_ranges(commands)[:3]]


def anchors(pairs, starts):
    require(HISTORICAL.keys() <= set(starts), "missing start")
    # N_SECT | N_PEXT with N_EXT clear. No alias at either address.
    require(
        sorted(pairs)
        == [
            (addr, 0x1E, 1, STEM + str(len(method)) + method)
            for addr, method in HISTORICAL.items()
        ],
        "local name or address",
    )


def button_anchor(pairs, starts):
    require(BUTTON_PC in starts, "missing button start")
    require(pairs == [(BUTTON_PC, 0x0E, 1, BUTTON_NAME)], "button name or address")


def names(version, ranges):
    raw, table, strings = ranges
    starts = list(function_starts(raw))
    pairs, rows = [], []
    for idx, kind, section, _, addr in iter_unpack("<IBBHQ", table):
        if kind & 0xEE != 0x0E or section != 1:
            continue
        name = strings[idx : strings.index(b"\0", idx)]
        if (version == 56 and addr in HISTORICAL) or (
            version in (42, 44) and addr == BUTTON_PC
        ):
            pairs.append((addr, kind, section, name.decode("ascii")))
        if b"graphwarrust" in name:
            require(name.startswith(b"__ZN" if version < 54 else b"__R"), "encoding")
            rows.append((addr, 0, "FUNC", name[1:].decode("ascii")))
    if version == 56:
        anchors(pairs, starts)
    if version in (42, 44):
        button_anchor(pairs, starts)
    require(rows and set(r[0] for r in rows) <= set(starts), "non-entry symbol")
    symbols = lh.demangle(rows)
    if version < 54:
        keys = {
            k: v["direct"] for k, v in lh.groups(symbols).items() if v.get("direct")
        }
    else:
        keys = defaultdict(set)
        for sym in symbols:
            if key := lh.mac_keys(sym.name):
                keys[key].add(sym.addr)
    return starts, pairs, keys


def llvm(view, starts, pairs):
    def lines(*args):
        return (
            subprocess.run([*args, "-"], input=view, capture_output=True, check=True)
            .stdout.decode()
            .splitlines()
        )

    text = lines("llvm-objdump", "--macho", "--function-starts")
    require(
        [int(s, 16) for s in text if len(s) == 16 and s.isalnum()] == starts,
        "LLVM starts",
    )
    symbols = set(lines("llvm-nm", "--defined-only"))
    for addr, _, _, name in pairs:
        require(f"{addr:016x} t {name}" in symbols, "LLVM text name")
        line = lh.command("llvm-cxxfilt", name[1:]).strip()
        require(
            line
            == (
                "graphwarrust::" + "::".join(BUTTON) + "::hcb23fcf31e1025f6"
                if addr == BUTTON_PC
                else "<graphwarrust::graphwar_ban_list::GraphwarBanList>::"
                + HISTORICAL[addr]
            ),
            "LLVM demangle",
        )


def references():
    return {
        "linux50": lh.direct_keys(lh.groups(lh.elf(lh.OLD))),
        "android60": lh.direct_keys(lh.groups(lh.elf(lh.ANDROID))),
        "win50": lh.direct_keys(lh.groups(lh.pe(lh.WIN24))),
        "win60": lh.direct_keys(lh.groups(lh.pe(lh.WIN60))),
        "mac": set(lh.macos()[0]),
    }


def negatives(starts, pairs):
    a, b = sorted(pairs)
    fake = [(a[0], a[1], a[2], a[3][:-1] + "x"), b]
    swapped = [(a[0], *b[1:]), (b[0], *a[1:])]
    cases = (
        ("version", "framework version", lambda: metadata(56, 57)),
        ("name", "local name or address", lambda: anchors(fake, starts)),
        ("swapped", "local name or address", lambda: anchors(swapped, starts)),
        ("alias", "local name or address", lambda: anchors([a, b, a], starts)),
        ("start", "missing start", lambda: anchors(pairs, set(starts) - {a[0]})),
    )
    for label, reason, run in cases:
        try:
            run()
        except ValueError as e:
            require(str(e) == reason, "wrong negative path")
        else:
            raise ValueError(f"accepted {label}")
    print("Rejected:", *(c[0] for c in cases))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument(
        "--all-versions",
        action="store_true",
        help="add 2.0.42, .44 and .45 to the original seven",
    )
    parser.add_argument(
        "--llvm",
        action="store_true",
        help="independently verify the starts and selected method names",
    )
    args = parser.parse_args()
    ios, entries = {}, {}
    for v in sorted(HEAD) if args.all_versions else INITIAL:
        view, ranges = metadata(v)
        starts, pairs, ios[v] = names(v, ranges)
        entries[v] = starts
        count = sum(map(len, ios[v].values()))
        require(count == len(set.union(*ios[v].values())), "direct alias")
        print(f"iOS 2.0.{v} starts={len(starts)} direct={count} keys={len(ios[v])}")
        if args.llvm and (v == 56 or args.all_versions):
            llvm(view, starts, pairs)
            print(f"LLVM verified all 2.0.{v} starts and {len(pairs)} selected names")
        if v == 56 and args.negative:
            negatives(starts, pairs)
        if v in (42, 44) and args.negative:
            # The two builds have identical button symbols but different headers.
            try:
                metadata(v, 44 if v == 42 else 42)
            except ValueError as e:
                require(str(e) == "framework version", "unexpected version rejection")
            else:
                raise ValueError("accepted the other button build")
    other = references()
    base = set.union(*other.values())
    mobile = set().union(*ios.values())
    print("References:", *(f"{k}={len(v)}" for k, v in other.items()))
    print(
        f"other={len(base)} iOS={len(mobile)} missing_on_mac={len(mobile - other['mac'])} "
        f"union={len(mobile | base)}"
    )
    counts = (624, 432, 21) if args.all_versions else (624, 431, 20)
    require(
        (len(base), len(mobile), len(mobile - other["mac"])) == counts, "key counts"
    )
    expected = {(*OWNER, n) for n in HISTORICAL.values()}
    if args.all_versions:
        expected.add(BUTTON)
        require(
            {v: t[BUTTON] for v, t in ios.items() if BUTTON in t}
            == {42: {BUTTON_PC}, 44: {BUTTON_PC}},
            "unexpected button owners or addresses",
        )
        require(
            all(
                BACKEND in t and t[BACKEND].isdisjoint(t.get(BUTTON, set()))
                for t in ios.values()
            ),
            "distinct backend button",
        )
        print("iOS 2.0.42 and 2.0.44", "::".join(BUTTON), hex(BUTTON_PC))
    require(mobile - base == expected, "name difference")
    for addr, name in HISTORICAL.items():
        key = (*OWNER, name)
        require(
            {v: t[key] for v, t in ios.items() if key in t} == {56: {addr}},
            "address or version",
        )
        print("iOS 2.0.56", "::".join(key), hex(addr))
    # Include every start, all direct addresses and even desktop-only keys.
    addresses = [(v, k, sorted(t[k])) for v, t in ios.items() for k in sorted(t)]
    baseline = {k: sorted(t) for k, t in other.items()}
    rows = json.dumps(
        [entries, addresses, baseline], sort_keys=True, separators=(",", ":")
    )
    expected_digest = (
        "2efd82205cb58a31cd2a6a41c908a0ecfa9f7901de1ed8c0045f8cab6e6e0ddd"
        if args.all_versions
        else "a028d76108609da39356a1da2b2a5051e54a448eb55b3d8f99a950b208490b40"
    )
    require(
        sha256(rows.encode()).hexdigest() == expected_digest,
        "different start or name sets",
    )


if __name__ == "__main__":
    main()
