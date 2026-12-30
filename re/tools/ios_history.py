#!/usr/bin/env python3
"""Verify local iPhoneOS pack history. No extraction, execution or store data."""

import argparse
from hashlib import md5, sha256
from pathlib import Path
from struct import pack, unpack_from
from zipfile import ZipFile
import plistlib

from extract_assets import parse_project_binary
from ios_reference import APP, RUST, IPA, PACK_HASH, bundle, read_image, validate_members
from itch_reference import require
from macos_history import version_neutral
from packed_input import check_input_scene, check_main_scene
from pck_extract import HEADER, RECORD, safe_name

VERSIONS = (41, 50, 51, 54, 56, 57, 60)
# Counts refer to the same path with identical bytes, a changed payload, additions and removals.
DELTAS = {
    50: (576, 6, 0, 0),
    51: (578, 4, 1, 0),
    54: (244, 234, 214, 105),
    56: (690, 2, 0, 0),
    57: (691, 1, 0, 0),
    60: (691, 1, 0, 0),
}
PROJECT = "project.binary"
EXT = "Graphwar.gdextension"


def directory(data, v):
    """v2 stores its directory before the payloads. v4 puts it last."""
    old = v < 54
    *head, base, table = HEADER.unpack_from(data)
    if old:
        require(head == [b"GDPC", 2, 4, 2, 2, 0] and not any(data[32:96]), "v2 header")
        table = 96
    else:
        require(
            head == [b"GDPC", 4, 4, 7, 0, 2] and base == 112 and not any(data[40:112]),
            "v4 header",
        )
    require(96 <= table <= len(data) - 4, "table position")
    (count,) = unpack_from("<I", data, table)
    require(count == (582 + (v == 51) if old else 692), "file count")
    pos = table + 4
    files, spans, seen = {}, [], set()
    for _ in range(count):
        (n,) = unpack_from("<I", data, pos)
        pos += 4
        require(0 < n <= 1024 and n % 4 == 0, "path length")
        raw = data[pos : pos + n].rstrip(b"\0").decode()
        require(raw.startswith("res://") == old, "path prefix")
        key = safe_name(raw.removeprefix("res://"))
        pos += n
        off, size, digest, flags = RECORD.unpack_from(data, pos)
        pos += RECORD.size
        start, end = base + off, base + off + size
        require(
            not flags and start < end <= len(data) and key.casefold() not in seen,
            "pack entry",
        )
        seen.add(key.casefold())
        payload = data[start:end]
        require(md5(payload, usedforsecurity=False).digest() == digest, "entry checksum")
        files[key] = payload
        spans.append((start, end))
    require((pos <= base if old else pos == len(data)), "directory end")
    cursor, limit = (pos, len(data)) if old else (base, table)
    for a, b in sorted(spans) + [(limit, limit)]:
        require(0 <= a - cursor < 16 and not any(data[cursor:a]), "overlap or padding")
        cursor = b
    return files


def metadata(z, v):
    validate_members(z)
    plists = {p + "Info.plist": z.read(p + "Info.plist") for p in (APP, RUST)}
    bundle(plists, f"2.0.{v}")
    old = v < 54
    info = plistlib.loads(plists[APP + "Info.plist"])
    sides = ["UIInterfaceOrientationLandscapeLeft"]
    if not old:
        sides.append("UIInterfaceOrientationLandscapeRight")
    for suffix in ("", "~ipad"):
        require(info["UISupportedInterfaceOrientations" + suffix] == sides, "orientation")
    for name, kind in ((APP + "Graphwar", 2), (RUST + "libgraphwarrust", 6)):
        with z.open(name) as stream:
            read_image(
                stream,
                z.getinfo(name).file_size,
                kind,
                0x0C0000 if old or kind == 6 else 0x0E0000,
                sdk=0x110500 if old else 0x1A0500,
            )


def scene(files, name):
    [path] = [k for k in files if k.endswith("-" + name + ".scn")]
    require(
        files[name + ".tscn.remap"] == f'[remap]\n\npath="res://{path}"\n'.encode(),
        "scene remap",
    )
    return files[path]


def check_scenes(files, v):
    old = v < 54
    config = parse_project_binary(files[PROJECT])
    require(config["application/config/version"] == f"2.0.{v}", "project version")
    require(config["application/run/main_scene"] == "res://main.tscn", "main path")
    require(
        config.get("display/window/handheld/orientation") == (None if old else 4),
        "project orientation",
    )
    albums = check_main_scene(scene(files, "main"), legacy=old, android=v >= 51)
    for name in albums:
        script = name + ".gd"
        if old:
            require(bool(files[script]), "missing holder")
        else:
            require(
                files[script + ".remap"] == f'[remap]\n\npath="res://{script}c"\n'.encode()
                and files[script + "c"].startswith(b"GDSC"),
                "script remap",
            )
    require(("Android_mediastore_holder.gd" in files) == (v == 51), "legacy Android script")
    check_input_scene(scene(files, "play_screen"), legacy=old)


def diff(previous, v, left, right):
    shared = left.keys() & right.keys()
    add, remove = right.keys() - shared, left.keys() - shared
    changed = {k for k in shared if left[k] != right[k]}
    counts = len(shared) - len(changed), len(changed), len(add), len(remove)
    require(counts == DELTAS[v], "adjacent counts")
    same = version_neutral(left[PROJECT], f"2.0.{previous}") == version_neutral(
        right[PROJECT], f"2.0.{v}"
    )
    require(same == (v not in (50, 54)), "project settings after version")
    if v in (50, 51):
        changes = {
            "game_menu_icon_theme.res",
            "campaign_button_theme_2.res",
            "play_screen.scn" if v == 50 else "main.scn",
        }
        if v == 50:
            changes.update((EXT, "android_iap.gd"))
        require(
            {k.rsplit("-", 1)[-1] for k in changed} == changes | {PROJECT},
            "legacy differences",
        )
        if v == 51:
            require(
                add == {"Android_mediastore_holder.gd"}
                and all(k not in changed for k in left if k.endswith(".gd")),
                "new script",
            )
    elif v == 54:
        require(
            remove == {k for k in left if k.endswith(".gd")}
            and all(
                k + "c" in add
                and k + ".remap" in add
                and right[k + "c"].startswith(b"GDSC")
                and right[k + ".remap"] == f'[remap]\n\npath="res://{k}c"\n'.encode()
                for k in remove
            ),
            "script conversion paths",
        )
        # All three sorted path lists, including every changed non-script asset.
        lists = (add, remove, changed)
        names = b"\0\0".join("\0".join(sorted(group)).encode() for group in lists)
        require(
            sha256(names).hexdigest()
            == "5c5ef05485d5e1014bb1dd88a3d101e5d05695282f6331010b4e09eb3a989b62",
            "4.2 to 4.7 paths",
        )
    elif v == 56:
        old = left[EXT].splitlines(True)
        keys = (b"macos.debug.arm64 =", b"macos.release.arm64 =")
        require(
            changed == {EXT, PROJECT}
            and all(sum(x.startswith(k) for x in old) == 1 for k in keys)
            and b"".join(x for x in old if not x.startswith(keys)) == right[EXT],
            "macOS entries",
        )
    else:
        require(changed == {PROJECT}, "only version")
    print(
        f"2.0.{previous}->2.0.{v} same={counts[0]} changed={counts[1]} added={counts[2]} removed={counts[3]}"
    )


def negatives(files):
    """Redirect references to valid but wrong nodes, resources or values in memory."""

    def reject(reason, altered):
        try:
            check_scenes(altered, 51)
        except ValueError as e:
            require(str(e) == reason, "wrong rejection")
        else:
            raise ValueError("accepted invalid control")

    bad_version = files[PROJECT].replace(b"2.0.51", b"2.0.50")
    reject("project version", {**files, PROJECT: bad_version})
    key = "play_screen.tscn.remap"
    reject("scene remap", {**files, key: files["main.tscn.remap"]})
    trials = [
        ("play_screen", 12914, 94, 2, "path"),
        ("play_screen", 12974, 41, 11, "input references"),
        ("play_screen", 12982, 41, 11, "input references"),
        ("play_screen", 4799, 0, 1, "boolean variants"),
        ("main", 2681, 6, 4, "play instance"),
        ("main", 3681, 0, 18, "album owner"),
        ("main", 3749, 32, 31, "album script"),
        ("main", 2420, 20, 19, "album script"),
    ]
    for label, offset, before, after, reason in trials:
        [key] = [k for k in files if k.endswith("-" + label + ".scn")]
        data = files[key]
        require(data[offset : offset + 4] == pack("<I", before), "wrong control position")
        changed = data[:offset] + pack("<I", after) + data[offset + 4 :]
        reject(f"unexpected {label}.scn {reason}", {**files, key: changed})
    print("Rejected", 2 + len(trials), "project, scene, input and script changes")


def check(root, negative):
    prev = left = None
    for v in VERSIONS:
        with ZipFile(root / f"2.0.{v}" / "gw2.ipa") as z:
            metadata(z, v)
            data = z.read(APP + "Graphwar.pck")
        if v == 60:
            require(sha256(data).hexdigest() == PACK_HASH, "target pack")
        files = directory(data, v)
        check_scenes(files, v)
        scripts = sum(k.endswith(".gd" if v < 54 else ".gdc") for k in files)
        require(
            scripts == (104 if v < 51 else 105)
            and sum(k.endswith(".scn") for k in files) == 31,
            "scripts and scenes",
        )
        if left is not None:
            diff(prev, v, left, files)
        print(
            f"2.0.{v} files={len(files)} scripts={scripts} menu=false keyboard=false blink=true force_displayed=true"
        )
        if negative and v == 51:
            negatives(files)
        prev, left = v, files
    print(
        "Static samples only. 41/50/51: iOS 12, left. 54/56/57/60: iOS 14, left/right. Rust deployment: 12."
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--root", type=Path, default=IPA.parents[1])
    args = p.parse_args()
    check(args.root, args.negative)
