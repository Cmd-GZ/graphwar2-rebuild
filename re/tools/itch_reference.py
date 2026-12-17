#!/usr/bin/env python3
"""Check user-supplied itch.io 2.0.60 archives without running any game code."""
import argparse
import csv
from collections import Counter
from hashlib import sha256
from pathlib import Path
import plistlib
import struct
import sys
import zipfile

from pck_extract import iter_pck, read_entry

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
REF = REPO_ROOT / ".reference"
MAC = REF / "macos"
DYLIB = "Graphwar.app/Contents/Frameworks/libgraphwarrust.dylib"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fingerprint(data):
    return len(data), sha256(data).hexdigest()


def expected(platform):
    with (ROOT / "fixtures/itch_reference.tsv").open(encoding="utf-8") as f:
        rows = csv.DictReader((s for s in f if not s.startswith("#")), delimiter="\t")
        return {r["member"]: (int(r["bytes"]), r["sha256"]) for r in rows if r["platform"] == platform}


def check_archive(platform, path, previous=False):
    manifest = expected(platform)
    archive = manifest.pop("<zip>")
    if not previous:
        require(fingerprint(path.read_bytes()) == archive, f"unexpected archive: {path}")
    with zipfile.ZipFile(path) as z:
        files = [i for i in z.infolist() if not i.is_dir()]
        require(sorted(i.filename for i in files) == sorted(manifest), f"member list differs: {path}")
        for member in files:
            name = member.filename
            require(member.file_size == manifest[name][0], f"size differs: {name}")
            data = z.read(member)
            require(fingerprint(data) == manifest[name], f"content differs: {name}")
            if platform == "linux":
                require(data == (REF / "game" / name).read_bytes(), f"Linux reference differs: {name}")
            if platform == "windows" and name == "graphwarrust.dll":
                dll = REF / "windows/graphwarrust-2.0.60.dll"
                require(data == dll.read_bytes(), f"Windows DLL differs: {dll}")
            if name == "Graphwar.app/Contents/Info.plist":
                info = plistlib.loads(data)
                for key in ("CFBundleVersion", "CFBundleShortVersionString"):
                    require(info[key] == "2.0.60", f"unexpected {key}")
    print(f"{path.name}: {len(files)} files match")


def resources(path):
    return {entry[0]: read_entry(entry) for entry in iter_pck(path)}


def button_font(data):
    # In these two FontFile resources the sole 80,704-byte PackedByteArray
    # (tag 31) starts with the sfnt header. Do not compare serialized caches.
    size = 80704
    key = struct.pack("<II", 31, size) + b"\x00\x01\x00\x00"
    require(data.count(key) == 1, "missing or ambiguous button font")
    start = data.index(key) + 8
    payload = data[start:start + size]
    require(len(payload) == size and b"cmap" in payload and b"glyf" in payload, "invalid button font")
    return payload


def check_resources(paths):
    from extract_assets import plan
    sys.path.insert(0, str(REPO_ROOT / "client/src/audio"))
    import extract_audio

    linux = resources(paths["linux"])
    require(resources(paths["windows"]) == linux, "Windows and Linux PCK payloads differ")
    mac = resources(paths["macos"])
    require(len(linux) == 692 and linux.keys() == mac.keys(), "PCK paths differ")
    diff = [k for k in linux if linux[k] != mac[k]]
    for key in diff:
        for pack, header in ((linux, (4, 2, 5)), (mac, (4, 7, 6))):
            data = pack[key]
            require(data[:4] == b"RSRC" and struct.unpack_from("<3I", data, 12) == header,
                    f"unexpected resource version: {key}")
    print(f"PCK: {len(linux)} paths. macOS differs at {len(diff)} RSRC entries: "
          f"{dict(sorted(Counter(Path(k).suffix for k in diff).items()))}")

    def playable(path):
        entries = list(iter_pck(path))
        graphics = {dst: (src, read_entry(e)) for src, dst, e in plan(entries)}
        return graphics, extract_audio.decode(entries)

    graphics, audio = playable(paths["linux"])
    other, sounds = playable(paths["macos"])
    require(audio == sounds and graphics.keys() == other.keys(), "client inputs differ")
    require([k for k in graphics if graphics[k] != other[k]] == ["button_font.res"],
            "unexpected difference in client graphics")
    font = button_font(graphics["button_font.res"][1])
    require(font == button_font(other["button_font.res"][1]), "embedded font differs")
    print(f"Identical: {len(graphics) - 1}/{len(graphics)} graphics, {len(audio)} decoded audio files, "
          f"button font payload ({len(font)} bytes, {sha256(font).hexdigest()})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=Path.home() / "Downloads")
    parser.add_argument("--previous-windows", type=Path, help="also check an older ZIP by contents")
    args = parser.parse_args()
    paths = {k: args.dir / f"Graphwar_II_{k}.zip" for k in ("windows", "linux", "macos")}
    for platform, path in paths.items():
        check_archive(platform, path)
    if args.previous_windows:
        check_archive("windows", args.previous_windows, previous=True)
    check_resources(paths)


if __name__ == "__main__":
    main()
