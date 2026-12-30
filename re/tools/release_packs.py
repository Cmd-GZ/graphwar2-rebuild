#!/usr/bin/env python3
"""Compare local script, scene and input data across historical releases."""

import argparse
from collections import defaultdict
from hashlib import sha256
from struct import unpack_from
from zipfile import ZipFile

from desktop_history import PACK, release_path, releases
from historical_pack import unpack_files
from extract_assets import parse_project_binary
from ios_history import ALL_VERSIONS, check_scenes, directory, scene
from ios_reference import APP, IPA, validate_members
from itch_reference import require
from packed_input import check_input_scene
from pck_extract import _read_pack


# Equality classes for full script maps, scene maps and the play screen.
# 2.0.51 changes the scene set without changing the 2.0.50 iOS play screen.
# Windows already has the newer play screen at 2.0.50.
SCRIPTS = (
    "l45 l46 l47 l48 l50 m45 m47 m48 m50 w45 w47 w48 w50 i45 i50",
    "l53a l53b l54 l56 l57 l60 m53a m53b m54 m56 m57 m60 w53a w53b w54 w56 w57 w60 i54 i56 i57 i60",
    "i41 i42 i44",
    "i51",
)
MODERN_PC = "l53a l53b l54 l56 l57 l60 w53a w53b w54 w56 w57 w60"
APPLE_50 = "m50 i50"
COMMON = (
    "l45 w45 w47 w48",
    "l46 l47 l48",
    "l50",
    "m45 m47 m48 i41 i42 i44 i45",
    "m53a m53b m54",
    "m56 m57 m60 i54 i56 i57 i60",
)
SCENES = (*COMMON, MODERN_PC, APPLE_50, "w50", "i51")
PLAY_SCREEN = (*COMMON, MODERN_PC + " w50", APPLE_50 + " i51")


def expected(classes, include_ios):
    rows = {
        frozenset(t for t in row.split() if include_ios or not t.startswith("i"))
        for row in classes
    }
    return rows - {frozenset()}


def reject(fn, error):
    try:
        fn()
    except ValueError as exc:
        require(str(exc) == error, f"wrong control: {exc}")
        return
    raise ValueError(f"accepted invalid pack: {error}")


def desktop(tag, row):
    data, offset = _read_pack(release_path(row, PACK))
    require(offset == int(row["embedded_offset"]), "embedded offset")
    require(sha256(data).hexdigest() == row["pck_sha256"], "pack digest")
    count = int(row["entries"])
    v = int(row["project_version"].split(".")[-1])
    engine = (4, 2, 2) if v < 53 else (4, 7, int(tag in ("m53a", "m53b", "m54")))
    return data, offset, engine, count, v


def parts(files, v, expected_scripts):
    config = parse_project_binary(files["project.binary"])
    require(config["application/config/version"] == f"2.0.{v}", "project version")
    require(config["application/run/main_scene"] == "res://main.tscn", "main path")
    frame = scene(files, "play_screen")
    old = unpack_from("<I", frame, 16) == (2,)
    settings = check_input_scene(frame, legacy=old)
    require(
        settings
        == {
            "context_menu_enabled": False,
            "virtual_keyboard_enabled": False,
            "caret_blink": True,
            "caret_force_displayed": True,
        },
        "input settings",
    )
    scripts = {k: x for k, x in files.items() if k.endswith((".gd", ".gdc"))}
    scenes = {k: x for k, x in files.items() if k.endswith(".scn")}
    require(
        len(scripts) == expected_scripts and len(scenes) == 31, "script or scene count"
    )
    require(
        all(k.endswith(".gd" if v < 53 else ".gdc") for k in scripts),
        "script extension",
    )
    return scripts, scenes, frame


def summarize(rows, ios):
    previous = {}
    for tag, row in rows.items():
        data, offset, engine, count, v = desktop(tag, row)
        if tag.endswith("a"):
            previous[tag[0]] = data
        if tag.endswith("b"):
            require(previous.pop(tag[0]) == data, "second 2.0.53 pack")
        files = unpack_files(data, engine, count, offset)
        yield tag, parts(files, v, int(row["scripts"]))
    require(not previous, "unpaired pack")
    if ios:
        for v in ALL_VERSIONS:
            with ZipFile(IPA.parents[1] / f"2.0.{v}" / "gw2.ipa") as z:
                validate_members(z)
                data = z.read(APP + "Graphwar.pck")
            files = directory(data, v)
            check_scenes(files, v)
            yield f"i{v}", parts(files, v, 104 if v < 51 else 105)


def groups(entries):
    # Compare full byte strings at each path. Tags only name equality classes.
    samples, by_tag = {}, defaultdict(list)
    for tag, value in entries:
        match = next((k for k, old in samples.items() if value == old), tag)
        samples.setdefault(match, value)
        by_tag[match].append(tag)
    return tuple(frozenset(tags) for tags in by_tag.values())


def negative(rows):
    data, offset, engine, count, _ = desktop("w45", rows["w45"])
    reject(lambda: unpack_files(data, engine, count), "v2 payload base")
    reject(lambda: unpack_files(data, engine, count - 1, offset), "file count")
    bad = bytearray(data)
    bad[unpack_from("<Q", data, 24)[0] - offset] ^= 1
    reject(lambda: unpack_files(bad, engine, count, offset), "entry checksum")
    data, offset, engine, count, _ = desktop("m54", rows["m54"])
    reject(lambda: unpack_files(data, (4, 7, 0), count, offset), "v4 header")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--include-ios", action="store_true")
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    rows = releases()
    if args.negative:
        negative(rows)
    entries = dict(summarize(rows, args.include_ios))
    require(len(entries) == (41 if args.include_ios else 31), "archive count")
    comparisons = (
        ("scripts", SCRIPTS),
        ("scenes", SCENES),
        ("play_screen", PLAY_SCREEN),
    )
    for i, (name, classes) in enumerate(comparisons):
        gs = groups((tag, triple[i]) for tag, triple in entries.items())
        require(
            set(gs) == expected(classes, args.include_ios),
            name + " comparison",
        )
        print(name, len(gs), *(" ".join(sorted(g)) for g in gs), sep=" | ")
    print(
        f"PASS desktop=31 ios={len(entries) - 31} paired_packs=3 input={len(entries)} controls={int(args.negative) * 4}"
    )


if __name__ == "__main__":
    main()
