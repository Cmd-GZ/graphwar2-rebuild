#!/usr/bin/env python3
"""Recheck saved cold-start receipts for android_smoke APKs, without a device.

Each run is a directory and a positive suffix N. Require the install output,
installed APK digest, am start -W output, per-app Godot threadtime log and
uninstall output. A control is an observed placeholder failure, never a launch
success. No new APK signature check, hardware claim or reference comparison.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

from android_player import android
from android_smoke import FLAG, check_clip_scripts, compare, sha256
import check_android_apk as manifest
from check_android_apk import require


READY = "GW2_SMOKE_READY Android arm64 frame=4"
FAILED = "GW2_SMOKE_FAILED Android arm64 frame=4"
SEEDED = "GW2_CLIP_SEEDED events=5 scoped=1 gallery=0"
RESULT = "GW2_CLIP_RESULT "
PLACEHOLDER = "Node GraphwarRootNode of type GraphwarRootNode cannot be created."
ACTIVITY = f"Activity: {manifest.PACKAGE}/{manifest.GODOT_ACTIVITY}"
THREADTIME = re.compile(
    r"^\d\d-\d\d \d\d:\d\d:\d\d\.\d+\s+(\d+)\s+\d+ [VDIWEF] ([^:]+): (.*)$"
)


def _unique(pairs):
    fields = dict(pairs)
    require(len(fields) == len(pairs), "duplicate clip field")
    return fields


def check_clip(markers):
    require(len(markers) == 3 and markers[0] == SEEDED, "missing clip steps")
    dimensions = re.fullmatch(r"GW2_CLIP_START ([1-9]\d{0,4})x([1-9]\d{0,4})", markers[1])
    require(dimensions and markers[2].startswith(RESULT), "wrong clip markers")
    info = json.loads(markers[2][len(RESULT):], object_pairs_hook=_unique)
    numbers = {"width", "height", "samples", "idr", "size", "hidden_frames", "elapsed_frames"}
    require(
        isinstance(info, dict)
        and info.keys() == numbers | {"ok", "digest"}
        and info["ok"] is True
        and all(type(info[k]) is int and info[k] > 0 for k in numbers)
        and isinstance(info["digest"], str)
        and re.fullmatch("[0-9a-f]{64}", info["digest"])
        and info["digest"] != "0" * 64,
        "invalid clip result",
    )
    expected = [v + v % 2 for v in map(int, dimensions.groups())]
    require(
        [info["width"], info["height"]] == expected and max(expected) <= 65535,
        "MP4 size does not match the even-padded viewport",
    )
    require(
        info["hidden_frames"] < info["elapsed_frames"] <= 180
        and info["idr"] <= info["samples"]
        and 40 + 7 * info["samples"] < info["size"] <= 16 << 20,
        "inconsistent clip counters",
    )


def check_log(text, ready, *, clip=False):
    lines = [
        THREADTIME.fullmatch(s)
        for s in text.splitlines()
        if s and s != "--------- beginning of main"
    ]
    require(lines and all(lines), "expected per-app Godot threadtime lines")
    require(len({m[1] for m in lines}) == 1, "mixed processes")
    # Some per-package captures include other Android tags from the same PID.
    markers = [m for m in lines if "GW2_SMOKE_" in m[3] or "GW2_CLIP_" in m[3]]
    require(all(m[2].strip() == "godot" for m in markers), "wrong tag")
    messages = [m[3] for m in markers]
    require(messages[:2] == [FLAG, READY if ready else FAILED], "wrong markers or order")
    if clip and ready:
        check_clip(messages[2:])
    elif clip:
        # The missing-root control can stop before the extra autoload wakes.
        require(messages[2:] in ([], ["GW2_CLIP_FAILED root"]), "control exported a clip")
    else:
        require(len(messages) == 2, "unexpected clip or extra launch markers")
    roots = [m[2].strip() for m in lines if PLACEHOLDER in m[3]]
    require(roots == ([] if ready else ["godot"]), "wrong root outcome")
    if ready:
        require(
            not any(s in text for s in ("ERROR:", "[panic ", "panicked at")),
            "errors during a ready launch",
        )


def receipt(folder, index, digest, ready, *, clip=False):
    require(re.fullmatch("[1-9][0-9]*", index), "expected a positive run number")

    def read(key):
        return (folder / f"{key}-{index}").read_text(encoding="utf-8")

    require(read("install").splitlines()[-1:] == ["Success"], "installation failed")
    require(read("installed").strip() == digest, "installed APK mismatch")
    launch = read("launch").splitlines()
    for label in ("Status: ok", "LaunchState: COLD", ACTIVITY):
        require([s for s in launch if s.startswith(label.split()[0])] == [label], label)
    log = read("log")
    check_log(log, ready, clip=clip)
    require(read("uninstall").splitlines() == ["Success"], "missing uninstall")
    return hashlib.sha256(log.encode()).digest()


def check(args):
    require(not args.clip or args.video_codecs, "--clip requires --video-codecs")
    android(args.extension, video_codecs=args.video_codecs)
    extension = sha256(args.extension)
    seen = set()
    for ready, apk, records in (
        (True, "smoke.apk", args.ready),
        (False, "without-internet.apk", args.control),
    ):
        if not records:
            continue
        path = args.apk_dir / apk
        manifest.inspect(
            path,
            extension,
            1,
            "1.0",
            tree=path.with_suffix(".xmltree").read_text(encoding="utf-8"),
            internet=ready,
        )
        if args.clip:
            with ZipFile(path) as z:
                check_clip_scripts(z)
        if not ready:
            compare(args.apk_dir / "smoke.apk", path)
        digest = sha256(path)
        for folder, index in records:
            log = receipt(Path(folder), index, digest, ready, clip=args.clip)
            require(log not in seen, "duplicate log")
            seen.add(log)
    print(
        f"extension {extension} ready {len(args.ready)} failed controls {len(args.control)}"
        + (f" inspected clips {len(args.ready)}" if args.clip else "")
    )


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--apk-dir", type=Path, required=True)
    p.add_argument("--extension", type=Path, required=True)
    p.add_argument("--video-codecs", action="store_true")
    p.add_argument("--clip", action="store_true", help="also require in-app synthetic MP4 checks")
    for flag in ("--ready", "--control"):
        p.add_argument(
            flag,
            nargs=2,
            metavar=("DIR", "N"),
            action="append",
            default=[],
            required=flag == "--ready",
        )
    try:
        check(p.parse_args())
    except (OSError, ValueError, BadZipFile, KeyError) as exc:
        p.exit(1, f"Cold-start evidence failed: {exc}\n")


if __name__ == "__main__":
    main()
