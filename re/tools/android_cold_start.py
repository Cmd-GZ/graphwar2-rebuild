#!/usr/bin/env python3
"""Recheck saved cold-start receipts for android_smoke APKs, without a device.

Each run is a directory and a positive suffix N. Require the install output,
installed APK digest, am start -W output, per-app Godot threadtime log and
uninstall output. A control is an observed placeholder failure, never a launch
success. No new APK signature check, hardware claim or reference comparison.
"""

import argparse
import hashlib
from pathlib import Path
import re
from zipfile import BadZipFile

from android_player import android
from android_smoke import FLAG, compare, sha256
import check_android_apk as manifest
from check_android_apk import require


READY = "GW2_SMOKE_READY Android arm64 frame=4"
FAILED = "GW2_SMOKE_FAILED Android arm64 frame=4"
PLACEHOLDER = "Node GraphwarRootNode of type GraphwarRootNode cannot be created."
ACTIVITY = f"Activity: {manifest.PACKAGE}/{manifest.GODOT_ACTIVITY}"
THREADTIME = re.compile(
    r"^\d\d-\d\d \d\d:\d\d:\d\d\.\d+\s+(\d+)\s+\d+ [VDIWEF] ([^:]+): (.*)$"
)


def check_log(text, ready):
    lines = [
        THREADTIME.fullmatch(s)
        for s in text.splitlines()
        if s and s != "--------- beginning of main"
    ]
    require(lines and all(lines), "expected per-app Godot threadtime lines")
    require(len({m[1] for m in lines}) == 1, "mixed processes")
    # Some per-package captures include other Android tags from the same PID.
    markers = [(m[2].strip(), m[3]) for m in lines if "GW2_SMOKE_" in m[3]]
    expected = [("godot", FLAG), ("godot", READY if ready else FAILED)]
    require(markers == expected, "wrong markers or order")
    roots = [m[2].strip() for m in lines if PLACEHOLDER in m[3]]
    require(roots == ([] if ready else ["godot"]), "wrong root outcome")
    if ready:
        require(
            not any(s in text for s in ("ERROR:", "[panic ", "panicked at")),
            "errors during a ready launch",
        )


def receipt(folder, index, digest, ready):
    require(re.fullmatch("[1-9][0-9]*", index), "expected a positive run number")

    def read(key):
        return (folder / f"{key}-{index}").read_text(encoding="utf-8")

    require(read("install").splitlines()[-1:] == ["Success"], "installation failed")
    require(read("installed").strip() == digest, "installed APK mismatch")
    launch = read("launch").splitlines()
    for label in ("Status: ok", "LaunchState: COLD", ACTIVITY):
        require([s for s in launch if s.startswith(label.split()[0])] == [label], label)
    log = read("log")
    check_log(log, ready)
    require(read("uninstall").splitlines() == ["Success"], "missing uninstall")
    return hashlib.sha256(log.encode()).digest()


def check(args):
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
        if not ready:
            compare(args.apk_dir / "smoke.apk", path)
        digest = sha256(path)
        for folder, index in records:
            log = receipt(Path(folder), index, digest, ready)
            require(log not in seen, "duplicate log")
            seen.add(log)
    print(
        f"extension {extension} ready {len(args.ready)} failed controls {len(args.control)}"
    )


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--apk-dir", type=Path, required=True)
    p.add_argument("--extension", type=Path, required=True)
    p.add_argument("--video-codecs", action="store_true")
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
