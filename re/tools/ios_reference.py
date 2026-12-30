#!/usr/bin/env python3
"""Check a local Graphwar II iPhoneOS build without executing any code.

Read just five named app members. Compare project symbols using the existing
macOS normalization. Never read store metadata or interpret protected code.
"""

import argparse
from collections import Counter
from hashlib import md5, sha256
import json
from pathlib import Path
import plistlib
from struct import pack, unpack_from
from zipfile import ZipFile

from itch_reference import MAC, REF, expected, fingerprint, require
from macos_symbols import CPU, Mach, slices
from pck_extract import HEADER, RECORD, iter_pck, read_entry
from packed_input import check_input_scene, check_input_negatives

IPA = REF / "ios/2.0.60/gw2.ipa"
APP = "Payload/Graphwar.app/"
RUST = APP + "Frameworks/libgraphwarrust.framework/"
MAC_PACK = "Graphwar.app/Contents/Resources/Graphwar.pck"
ENTRY = b"_gdext_rust_init"
PACK_HASH = "b64753093ed1cce9d32bde3b3e4f6bc1f5909ed90d337ffb0d404aaf40e742d5"
SYMBOLS = "2a45294f267fce96391ea64c0d179b290dff67a1df9ccf876953033079f8e9b5"
STARTS = "2fff9ef8fe27a71e2e5574dca5ae66896449ae92757d2e1055a8c98170a2276e"
MEMBERS = {
    APP + "Info.plist": 128 * 1024,
    RUST + "Info.plist": 128 * 1024,
    APP + "Graphwar": 64 * 1024**2,
    RUST + "libgraphwarrust": 12 * 1024**2,
    APP + "Graphwar.pck": 21 * 1024**2,
}


def validate_members(z):
    names = Counter(z.namelist())
    for name, bound in MEMBERS.items():
        require(names[name] == 1, "missing or duplicate app member")
        info = z.getinfo(name)
        require(
            0 < info.file_size <= bound and not info.flag_bits & 1,
            "unexpected zip member",
        )


def payload(z):
    validate_members(z)
    result = {}
    for name in MEMBERS:
        with z.open(name) as stream:
            if name == APP + "Graphwar":
                result[name] = read_image(stream, z.getinfo(name).file_size, 2, 0x0E0000)
            elif name == RUST + "libgraphwarrust":
                result[name] = read_image(
                    stream, z.getinfo(name).file_size, 6, 0x0C0000, tables=True
                )
            else:
                result[name] = stream.read()
    return result


def bundle(files, version="2.0.60"):
    legacy = version in ("2.0.41", "2.0.42", "2.0.44", "2.0.45", "2.0.50", "2.0.51")
    prefix = "com.gdextension" if legacy else "com.graphwar.graphwar2"
    for root, kind, binary, ident in (
        (APP, "APPL", "Graphwar", "com.graphwar.graphwar2"),
        (
            RUST,
            "FMWK",
            "libgraphwarrust",
            prefix + ".framework.libgraphwarrust",
        ),
    ):
        info = plistlib.loads(files[root + "Info.plist"])
        require(
            info["CFBundleIdentifier"] == ident
            and info["CFBundlePackageType"] == kind
            and info["CFBundleExecutable"] == binary
            and info["MinimumOSVersion"] == ("12.0" if legacy else "14.0"),
            "bundle metadata",
        )
        if root == APP:
            require(
                info["CFBundleSupportedPlatforms"] == ["iPhoneOS"]
                and info["CFBundleShortVersionString"] == version,
                "app version or platform",
            )


def headers(data, kind, min_os, *, sdk=0x1A0500, image_size=None):
    """Validate load commands and restrict metadata reads to __LINKEDIT."""
    if image_size is None:
        image_size = len(data)
    magic, cpu, _, type_id, n, size = unpack_from("<6I", data)
    require(
        (magic, cpu, type_id) == (0xFEEDFACF, CPU["arm64"], kind),
        "expected thin arm64 image",
    )
    pos = 32
    require(n and n * 8 <= size <= len(data) - pos, "load command table")
    commands = {}
    segments = {}
    for _ in range(n):
        require(pos + 8 <= 32 + size, "missing command")
        tag, length = unpack_from("<2I", data, pos)
        require(
            length >= 8 and not length % 8 and pos + length <= 32 + size,
            "invalid command",
        )
        body = data[pos + 8 : pos + length]
        pos += length
        if tag == 0x19:
            name = body[:16].rstrip(b"\0")
            require(name not in segments and len(body) >= 64, "duplicate or short segment")
            segments[name] = body
        elif tag in (2, 0x26, 0x2C, 0x32, 0x80000022, 0x80000033):
            require(tag not in commands, "duplicate load command")
            commands[tag] = body
        elif tag in (0x24, 0x25, 0x2F, 0x30):
            raise ValueError("mixed minimum-version commands")
    require(
        pos == 32 + size and unpack_from("<3I", commands[0x32]) == (2, min_os, sdk),
        "expected iPhoneOS platform, minimum and SDK",
    )
    segment = segments[b"__TEXT"]
    text_vm, _, off, text_end = unpack_from("<4Q", segment, 16)
    require(
        off == 0 and segment[64:96] == pack("<16s16s", b"__text", b"__TEXT"),
        "text mapping",
    )
    start, size, at = unpack_from("<QQI", segment, 96)
    crypt, count, ident = unpack_from("<3I", commands[0x2C])
    require(
        start == text_vm + at
        and pos <= crypt <= at
        and size > 0
        and at + size <= crypt + count <= text_end <= image_size
        and ident == 1,
        "expected protected text in this sample",
    )
    link, span = unpack_from("<2Q", segments[b"__LINKEDIT"], 32)
    require(text_end <= link < link + span <= image_size, "linkedit range")
    if kind == 6:
        require(0x80000033 not in commands, "unexpected second export format")
        for address, length in metadata_ranges(commands):
            require(
                link <= address < address + length <= link + span,
                "metadata outside linkedit",
            )
    return commands


def metadata_ranges(commands):
    symbols, entries, strings, strlen = unpack_from("<4I", commands[2])
    return (
        unpack_from("<2I", commands[0x26]),
        (symbols, 16 * entries),
        (strings, strlen),
        unpack_from("<2I", commands[0x80000022], 32),
    )


def read_image(
    stream, size, kind, minimum, *, sdk=0x1A0500, tables=False, fingerprint=None
):
    """Keep original offsets but omit all code and unrelated data."""
    header = stream.read(32)
    require(len(header) == 32, "short Mach header")
    length = unpack_from("<I", header, 20)[0]
    require(0 < length <= min(16384, size) - 32, "load table size")
    header += stream.read(length)
    if fingerprint is not None:
        require(sha256(header).hexdigest() == fingerprint, "framework version")
    commands = headers(header, kind, minimum, sdk=sdk, image_size=size)
    if not tables:
        return header
    view = bytearray(size)
    view[: len(header)] = header
    end = len(header)
    for off, length in sorted(metadata_ranges(commands)):
        require(off >= end, "overlapping metadata")
        stream.seek(off)
        buf = stream.read(length)
        require(len(buf) == length, "short table")
        view[off : off + length] = buf
        end = off + length
    return bytes(view)


def exports(data, commands, starts):
    base, n, strings, length = unpack_from("<4I", commands[2])
    found = []
    for i in range(n):
        index, kind, section, _, address = unpack_from("<IBBHQ", data, base + 16 * i)
        require(index < length, "string table index")
        if data.startswith(ENTRY + b"\0", strings + index):
            require(index + len(ENTRY) < length, "truncated symbol")
            found.append((kind, section, address))
    require(found == [(15, 1, 0x112DD0)] and 0x112DD0 in starts, "global code entry")
    off, size = unpack_from("<2I", commands[0x80000022], 32)
    trie = data[off : off + size]
    # A single edge to one regular, non-reexported leaf, then alignment padding.
    require(trie[:24] == b"\0\1" + ENTRY + b"\0\x18" + bytes(4), "export edge")
    require(
        len(trie) == 32 and trie[24:26] == b"\4\0" and trie[29:] == bytes(3),
        "export leaf",
    )
    a, b, c = trie[26:29]
    require(a >= 128 and b >= 128 and 0 < c < 128, "bad export address")
    require(
        (a & 127) | (b & 127) << 7 | c << 14 == found[0][-1], "different export address"
    )


def paths(image):
    return {
        name: sorted(addresses)
        for name, addresses in image.names.items()
        if name.startswith(("graphwarrust::", "<graphwarrust::"))
    }


def compare_names(ios, mac):
    project, base = paths(ios), paths(mac)
    records = sorted(project.items())
    require(
        sha256(json.dumps(records, separators=(",", ":")).encode()).hexdigest() == SYMBOLS,
        "project name or address changed",
    )
    require(
        len(ios.starts) == 12550
        and len(mac.starts) == 12583
        and sha256(pack("<12550Q", *ios.starts)).hexdigest() == STARTS,
        "different starts",
    )
    require(len(project) == 795 and project.keys() == base.keys(), "project paths")
    require(all(len(project[k]) == len(base[k]) for k in base), "per-path multiplicity")
    require(
        Counter(map(len, project.values())) == {1: 760, 2: 6, 3: 9, 4: 18, 5: 2},
        "multiplicities",
    )
    for mapping in (project, base):
        require(
            len({v for values in mapping.values() for v in values}) == 881,
            "aliased paths",
        )
    left, right = ios.names.keys(), mac.names.keys()
    require(
        len(left) == len(right) == 3197 and len(left - right) == len(right - left) == 17,
        "non-project paths",
    )
    require(
        all(len(ios.names[k]) == len(mac.names[k]) for k in left & right),
        "shared multiplicities",
    )


def compare_pack(mobile):
    """Locate the only extra project setting, then account for the two complete files."""
    mac_path = MAC / MAC_PACK
    mac = mac_path.read_bytes()
    require(fingerprint(mac) == expected("macos")[MAC_PACK], "wrong desktop pack")
    entries = list(iter_pck(mac_path))
    require(len(entries) == 692 and entries[0][-1] == mac, "macOS directory")
    [proj] = [e for e in entries if e[0] == "project.binary"]
    [scene] = [e for e in entries if e[0].endswith("-play_screen.scn")]
    counts = Counter(Path(e[0]).suffix for e in entries)
    require((counts[".gdc"], counts[".scn"]) == (105, 31), "resource counts")
    old, new = HEADER.unpack_from(mac), HEADER.unpack_from(mobile)
    require(
        old[:-1] == new[:-1] == (b"GDPC", 4, 4, 7, 0, 2, 112) and new[-1] - old[-1] == 48,
        "pack header",
    )
    a, b = old[-1], new[-1]
    start, size = proj[1:3]
    require(
        (start, size) == (20515808, 1346)
        and all(e is proj or e[1] + e[2] <= start for e in entries),
        "project settings must follow the other 691 entries",
    )
    require(mac[HEADER.size : start] == mobile[HEADER.size : start], "shared data")
    desktop = read_entry(proj)
    ios = mobile[start : start + size + 52]
    delta = pack("<I28sIII8s", 28, b"ios/launch_screen_image_mode", 16, 4, 6, b"center")
    require(
        desktop[:8] == pack("<4sI", b"ECFG", 21)
        and ios[:8] == pack("<4sI", b"ECFG", 22)
        and ios[8:] == desktop[8:998] + delta + desktop[998:],
        "project settings",
    )
    require(
        mac[start + size : a] == bytes(14) and mobile[start + len(ios) : b] == bytes(10),
        "alignment",
    )

    def record(data):
        digest = md5(data, usedforsecurity=False).digest()
        return RECORD.pack(start - old[-2], len(data), digest, 0)

    x, y = mac[a:], mobile[b:]
    require(
        x.count(record(desktop)) == 1 and x.replace(record(desktop), record(ios)) == y,
        "directory differs outside project record",
    )
    require(sha256(mobile).hexdigest() == PACK_HASH, "different mobile PCK")
    [link] = [e for e in entries if e[0] == "play_screen.tscn.remap"]
    require(
        read_entry(link) == f'[remap]\n\npath="res://{scene[0]}"\n'.encode(),
        "play screen remap",
    )
    return mobile[scene[1] : scene[1] + scene[2]]


def negative_controls(files, commands):
    """Change public metadata and plain pack records in memory only."""
    count = 0

    def refuse(call, error):
        nonlocal count
        try:
            call()
        except ValueError as exc:
            require(str(exc) == error, "unexpected rejection")
            count += 1
        else:
            raise ValueError("negative control accepted")

    raw = files[RUST + "libgraphwarrust"]

    def change(blob, offset):
        return blob[:offset] + bytes([blob[offset] ^ 1]) + blob[offset + 1 :]

    # Locate all header changes by command, independent of file layout.
    positions = {}
    pos = 32
    for _ in range(unpack_from("<I", raw, 16)[0]):
        tag, width = unpack_from("<2I", raw, pos)
        positions[tag] = pos
        pos += width
    for tag, offset, reason in (
        (0x32, 8, "expected iPhoneOS platform, minimum and SDK"),
        (0x32, 16, "expected iPhoneOS platform, minimum and SDK"),
        (0x2C, 16, "expected protected text in this sample"),
        (0x26, 12, "metadata outside linkedit"),
    ):
        at = positions[tag] + offset
        copy = (
            change(raw, at) if tag != 0x26 else raw[:at] + bytes([255]) * 4 + raw[at + 4 :]
        )
        refuse(lambda: headers(copy, 6, 0x0C0000), reason)
    trie = unpack_from("<I", commands[0x80000022], 32)[0]
    refuse(
        lambda: exports(change(raw, trie + 26), commands, {0x112DD0}),
        "different export address",
    )
    refuse(lambda: exports(raw, commands, set()), "global code entry")
    mobile = files[APP + "Graphwar.pck"]
    for address, reason in (
        (20515808 + 998 + 40, "project settings"),
        (len(mobile) - 3, "directory differs outside project record"),
    ):
        refuse(lambda: compare_pack(change(mobile, address)), reason)
    return count


def check(path, negative):
    with ZipFile(path) as z:
        files = payload(z)
    bundle(files)
    data = files[RUST + "libgraphwarrust"]
    commands = headers(data, 6, 0x0C0000)
    image = Mach("arm64", data)
    exports(data, commands, image.starts)
    compare_names(image, Mach("arm64", slices()["arm64"]))
    scene = compare_pack(files[APP + "Graphwar.pck"])
    print("GraphwarFunctionInput", check_input_scene(scene))
    if negative:
        print(
            "Rejected",
            negative_controls(files, commands),
            "metadata and pack changes,",
            check_input_negatives(scene),
            "scene changes",
        )
    print("iPhoneOS arm64 2.0.60 | bundle minima 14.0/14.0 | Mach-O 14.0/12.0 | SDK 26.5")
    print("Rust entry 0x112dd0 | 12550 starts | 795 project paths at 881 addresses")
    print("PCK 691/692 identical, including 105 scripts and 31 scenes | static checks only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--ipa", type=Path, default=IPA)
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    check(args.ipa, args.negative)
