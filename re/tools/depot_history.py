#!/usr/bin/env python3
"""Read three pinned Steam samples without starting Steam or extracting any files.

Depot/manifest associations were transcribed at download. The offline checks
verify local bytes and application versions, not the dates of any recordings.
"""

import argparse
import plistlib
import re
import struct
import sys
from collections import Counter
from hashlib import md5, sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from asset_pack import decode_ctex_to_image, decode_fontdata_to_ttf, decompress_rscc
from extract_assets import parse_project_binary
from itch_reference import REF, REPO_ROOT, fingerprint, require, resources
from macos_history import HISTORY, PACK, PLIST, tsv
from pck_extract import RECORD, _read_pack, safe_name

sys.path.insert(0, str(REPO_ROOT / "client/src/audio"))
from extract_audio import Blob, mp3_from_container, wav_from_container

# App 3066840. Restrict reading to the indicated subdirectories and fixed names.
LINUX50, WIN50, LINUX54 = "2024-07-30", "2024-07-30-windows", "2026-08-19"
DEPOTS = {
    LINUX50: (
        3066841,
        4723880696326450501,
        {
            "Graphwar.pck": "bc67aed17fdac7fda823df08a4eca43f3f48db00bff8bbba71ac7a75ed62d560",
            "Graphwar.x86_64": "49db0d5082faa83283d140c90da109b3407a5d72c17ab97742b132ba7e615316",
            "libgraphwarrust.so": "6eee7bb855d7fc46f6c9e9bb90bb233100b157e10b27c06c8fb9ba07e510db29",
        },
    ),
    WIN50: (
        3066842,
        6777726757469505804,
        {
            "Graphwar.exe": "a75cd388b0beee03b86cd3bc9e30f79d5ece4099feee3f4984220e02bdd7eabd",
            "graphwarrust.dll": "05c1830b2449e92b48c036bcbab5213e393c7ec90c817ea44dc3f9cd743a0540",
            "libgcc_s_seh-1.dll": "306983c483d96a6d08a2df044e360f0962e21dac021baf8311d3c0cb3b2c9def",
            "libstdc++-6.dll": "dc04a17d6e9fe93bcb0639e93aca2811ad53c81c523e1909a2c24daf827fd2cd",
            "libwinpthread-1.dll": "fc9f14551f6609dd51801daec2c194579d35345551ef84fe465cbdb3339c2a6f",
        },
    ),
    LINUX54: (
        3066841,
        5474053714991950359,
        {
            "Graphwar.pck": "5d8b3f976a33a4ff41ddf96c38229b5036de7b87c7ca082b1652ba11e7f1de67",
            "Graphwar.x86_64": "3154bb4465f616e24b811dd576e9230022872cd80f8d5ab854efed2716b926d4",
            "libgraphwarrust.so": "1fe7a7a3f24d8dc7daf19f122fb2c4d57b08127460823cd589726b1f1d6db5c4",
            "start_graphwar.sh": "a2c27ff974d90f2474dbce15094cbd8510cf6563634ee20474daf5004889d1bb",
        },
    ),
}
EMBEDDED = "4c8415e1b13c47bbe51fed62af2c388fb61c38439a5e038a8e70f56fa8f575f8"


def verified(folder):
    depot, manifest, files = DEPOTS[folder]
    directory = REF / "steam" / folder
    for name, digest in files.items():
        require(
            sha256((directory / name).read_bytes()).hexdigest() == digest,
            f"{manifest} {name} differs",
        )
    print(depot, manifest, len(files), "file digests match")
    return directory


def mac54():
    (row,) = (r for r in tsv("macos_history.tsv") if r["version"] == "2.0.54")
    path = HISTORY / row["version"] / row["archive"]
    require(fingerprint(path.read_bytes()) == (int(row["bytes"]), row["sha256"]), "Mac archive")
    with ZipFile(path) as z:
        info = plistlib.loads(z.read(PLIST))
        require(
            info["CFBundleVersion"] == info["CFBundleShortVersionString"] == row["version"], "plist"
        )
        require(sha256(z.read(PACK)).hexdigest() == row["pck_sha256"], "Mac pack")
    return resources(path)


def legacy_pack(path, count):
    """Only these unencrypted 4.2.2 packs. V2 stores a file-absolute base."""
    data, start = _read_pack(path)
    require(bool(start) == (path.suffix == ".exe"), "embedded pack origin")
    if start:
        require(sha256(data).hexdigest() == EMBEDDED, "embedded PCK")
    stream = Blob(data)
    require(struct.unpack("<4s5I", stream.take(24)) == (b"GDPC", 2, 4, 2, 2, 0), "PCK v2")
    base = stream.u64() - start
    require(not any(stream.take(64)) and stream.u32() == count, "v2 reserved/count")
    require(stream.p < base < len(data), "v2 base")
    pack, names, spans = {}, set(), []
    for _ in range(count):
        n = stream.u32()
        raw = stream.take(n)
        require(n % 4 == 0 and raw.startswith(b"res://"), "v2 entry name")
        name = safe_name(raw[6:].rstrip(b"\0").decode())
        require(name.casefold() not in names, "duplicate entry")
        names.add(name.casefold())
        offset, size, digest, flags = RECORD.unpack(stream.take(RECORD.size))
        end = base + offset + size
        require(not flags and size and end <= len(data), "v2 file range")
        spans.append((base + offset, end))
        payload = data[base + offset : end]
        require(md5(payload, usedforsecurity=False).digest() == digest, "v2 file digest")
        pack[name] = payload
    cursor = stream.p
    for begin, end in sorted(spans):
        require(0 <= begin - cursor < 16 and not any(data[cursor:begin]), "v2 padding or overlap")
        cursor = end
    require(len(data) - cursor < 16 and not any(data[cursor:]), "v2 trailing data")
    return pack


def project(left, right, version, script, count):
    data = left["project.binary"]
    require(data == right["project.binary"], "project.binary differs")
    require(
        parse_project_binary(data)["application/config/version"] == version, "application version"
    )

    def scripts(pack):
        return {k: v for k, v in pack.items() if k.endswith((".gd", ".gdc"))}

    source = scripts(left)
    require(len(source) == count and source == scripts(right), "script differences")
    for k, blob in source.items():
        require(k.endswith(script), "script type")
        if script == ".gd":
            require(blob and "\0" not in blob.decode("utf8"), "script text")
        else:
            require(blob.startswith(b"GDSC"), "script bytecode header")
    print(
        version,
        len(left),
        len(right),
        "entries,",
        count,
        script,
        "equal, project",
        sha256(data).hexdigest(),
    )


def local_tags(blob):
    """Only mask the last five characters in the resource's internal path table."""
    data, header = decompress_rscc(blob)
    b = Blob(data)
    b.p = header
    require(b.take(20) == struct.pack("<5I", 0, 0, 4, 2, 5), "old resource format")
    b.ustring()
    b.u64()
    flags = b.u32()
    if flags & 2:
        b.u64()
    if flags & 8:
        b.ustring()
    b.take(44)
    for _ in range(b.u32()):
        b.ustring()
    for _ in range(b.u32()):
        b.ustring()
        b.ustring()
        b.u64()
    tags, offsets = {}, []
    body = bytearray(data)
    for _ in range(b.u32()):
        name = b.ustring()
        require(re.fullmatch(r"local://[A-Za-z0-9_]+_[a-z0-9]{5}", name), "local resource name")
        tags[b.p - 6] = name[-5:]
        body[b.p - 6 : b.p - 1] = b"00000"
        offsets.append(b.u64())
    require(offsets and offsets[0] == b.p and max(offsets) < len(data), "internal resource offsets")
    return tags, body


def uids(pack):
    stream = Blob(pack[".godot/uid_cache.bin"])
    table = {}
    for _ in range(stream.u32()):
        uid = stream.u64()
        name = stream.take(stream.u32())
        require(name not in table, "duplicate UID path")
        table[name] = uid
    require(not stream.left() and len(set(table.values())) == len(table), "UID table")
    return table


def compare50(linux, windows):
    project(linux, windows, "2.0.50", ".gd", 104)
    common = linux.keys() & windows.keys()
    diff = {k for k in common if linux[k] != windows[k]}
    require((len(common), len(diff)) == (582, 69), "v2 paths / differences")
    require(
        Counter(Path(k).suffix for k in linux.keys() - common)
        == {".res": 3, ".remap": 3, ".tres": 1},
        "Linux-only entries",
    )
    require(
        Counter(Path(k).suffix for k in windows.keys() - common) == {".sample": 2, ".import": 2},
        "Windows-only entries",
    )
    diff.remove(".godot/uid_cache.bin")
    a, b = uids(linux), uids(windows)
    shared = a.keys() & b.keys()
    require(
        (len(a), len(b), len(shared)) == (234, 236, 233) and all(a[k] == b[k] for k in shared),
        "UID differences",
    )
    tags = changed = 0
    require(Counter(linux[k][:4] for k in diff) == {b"RSRC": 61, b"RSCC": 7}, "legacy containers")
    for key in diff:
        require(linux[key][:4] == windows[key][:4], "legacy container types")
        x, y = local_tags(linux[key])
        u, v = local_tags(windows[key])
        require(y == v and x.keys() == u.keys(), "difference outside internal IDs")
        tags += len(x)
        changed += sum(x[pos] != u[pos] for pos in x)
    require((changed, tags) == (139, 304), "internal ID counts")
    print(
        "2.0.50 shared 582, equal 513, UID table differs, 68 resource bodies differ only in 139/304 internal IDs"
    )


def compare54(linux, mac):
    project(linux, mac, "2.0.54", ".gdc", 105)
    require(len(linux) == 692 and linux.keys() == mac.keys(), "v4 paths")
    changed = {k for k in linux if linux[k] != mac[k]}
    counts = Counter(Path(k).suffix for k in changed)
    require(
        counts
        == {
            ".scn": 31,
            ".res": 22,
            ".mp3str": 6,
            ".sample": 3,
            ".oggvorbisstr": 1,
            ".fontdata": 7,
            ".ctex": 162,
            ".gdextension": 1,
        },
        "v4 delta",
    )
    (extension,) = (k for k in changed if k.endswith(".gdextension"))
    lines = linux[extension].splitlines(keepends=True)
    extra = [line for line in lines if re.match(rb"macos\.(debug|release)\.arm64\s*=", line)]
    require(
        {line.split(b"=")[0].strip() for line in extra}
        == {b"macos.debug.arm64", b"macos.release.arm64"}
        and len(extra) == 2
        and b"".join(line for line in lines if line not in extra) == mac[extension],
        "extension lines",
    )
    require(
        Counter(linux[k][:4] for k in changed if k != extension)
        == {b"RSRC": 63, b"RSCC": 7, b"GST2": 162},
        "container formats",
    )
    codecs = {
        ".fontdata": decode_fontdata_to_ttf,
        ".mp3str": mp3_from_container,
        ".sample": wav_from_container,
    }
    for k in changed:
        require(linux[k][:4] == mac[k][:4], "resource container types")
        if k == extension or k.endswith(".ctex"):
            continue
        for pack, version in [(linux, (4, 2, 5)), (mac, (4, 7, 6))]:
            data, start = decompress_rscc(pack[k])
            require(struct.unpack_from("<3I", data, start + 8) == version, "v4 resource version")
        decode = codecs.get(Path(k).suffix)
        if decode:
            require(decode(linux[k]) == decode(mac[k]), "font or audio payload")
    textures = [k for k in linux if k.endswith(".ctex")]
    require(
        len(textures) == 167
        and all(linux[k][:52] == mac[k][:52] and linux[k].startswith(b"GST2") for k in textures),
        "texture headers",
    )
    print("2.0.54 shared 692, equal 459, changed", dict(sorted(counts.items())))
    print("2.0.54 resource versions (63 RSRC + 7 decompressed RSCC) 4/2/5 vs 4/7/6")
    print(
        "2.0.54 identical payloads: 7 fonts, 6 MP3, 3 WAV. Texture headers match through byte 51."
    )
    return textures


def compare_pixels(linux, mac, textures):
    # Optional comparison of in-memory decoded pixels only. No files are written.
    from PIL import Image, features

    def decode(data):
        _, blob, w, h = decode_ctex_to_image(data)
        with Image.open(BytesIO(blob)) as image:
            require(image.size == (w, h), "texture dimensions")
            rgba = image.convert("RGBA")
            alpha = rgba.getchannel("A")
            return rgba.tobytes(), alpha.tobytes(), alpha.point(lambda a: int(a != 0)).tobytes()

    counts = [0, 0, 0]
    for k in textures:
        x, y = decode(linux[k]), decode(mac[k])
        for i in range(3):
            counts[i] += x[i] != y[i]
    print(
        "Pillow",
        Image.__version__,
        "WebP",
        features.version("webp"),
        "changed RGBA, alpha, nonzero mask",
        counts,
    )
    require(counts == [150, 79, 3], "decoded pixel counts differ")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--pixels", action="store_true", help="add an in-memory Pillow comparison")
    args = parser.parse_args()
    lx, win, later = map(verified, (LINUX50, WIN50, LINUX54))
    dll = (win / "graphwarrust.dll").read_bytes()
    require(dll == (REF / "windows/graphwarrust-early2026.dll").read_bytes(), "Windows alias differs")
    pe = struct.unpack_from("<I", dll, 0x3C)[0]
    require(dll[pe : pe + 4] == b"PE\0\0", "PE signature")
    require(struct.unpack_from("<I", dll, pe + 8)[0] == 0x66A941A2, "COFF timestamp")
    print("2.0.50 archive DLL and legacy local DLL are byte-identical")
    linux50 = legacy_pack(lx / "Graphwar.pck", 589)
    windows50 = legacy_pack(win / "Graphwar.exe", 586)
    compare50(linux50, windows50)
    linux54, mac = resources(later / "Graphwar.pck"), mac54()
    textures = compare54(linux54, mac)
    common = windows50.keys() & linux54.keys()
    require(
        len(common) == 482 and sum(windows50[k] == linux54[k] for k in common) == 475,
        "cross-version differences",
    )
    require(
        all(linux54[k] == linux50[k] == windows50[k] for k in textures), "Linux texture lineage"
    )
    print(
        "Windows 2.0.50 / Linux 2.0.54: 475/482 shared entries match, including all 167 textures in both 2.0.50 packs."
    )
    if args.pixels:
        compare_pixels(linux54, mac, textures)
    else:
        print("Pixel comparison not requested (--pixels).")


if __name__ == "__main__":
    main()
