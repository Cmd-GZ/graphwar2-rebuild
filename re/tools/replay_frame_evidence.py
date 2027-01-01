"""Check a pair of Linux replay captures against original frames and the unmasked pixel gate.

The ordinary replay flow stays paused. The obstacle flow checks the loaded frame,
the formula area throughout playback, and two terrain patches after playback.
It does not infer the exact time or the iteration order inside the recorded process.
"""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np

from frame_capture import (
    OBSTACLE_REPLAY,
    SNAPSHOT_REPLAYS,
    file_digest,
    frozen_digests,
    legacy_replays_dir,
    obstacle_samples,
    user_replays_dir,
)
from frame_diff import check_capture, checked_frames, main as frame_diff, read_run
from frame_flow import capture_mode, validate_flow

SCREENS = ["menu", "replay_lobby", "replay_play", "replay_end"]
SIDES = ("original", "ours")
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "replay_frame_reference.json"
CONDITIONS = ("renderer", "msaa_2d_unsupported", "game_args", "settle_boot_s")
CARETS = {"linear": 1202, "cosine": 1382}


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def verify_tree(folder, side, obstacle=False):
    """Check what was left in the user directory, independently of the capture manifest."""
    wanted = frozen_digests([OBSTACLE_REPLAY] if obstacle else SNAPSHOT_REPLAYS)
    for selector in user_replays_dir, legacy_replays_dir:
        name = selector(side, folder / "home")
        if name is None:
            continue
        directory = Path(name)
        require(directory.is_dir() and not directory.is_symlink(), "missing replay directory")
        rows = list(directory.iterdir())
        require({f.name for f in rows} == set(wanted), f"{side} replay file set")
        for f in rows:
            require(f.is_file() and not f.is_symlink(), "expected replay file")
            require(file_digest(f) == wanted[f.name], f"{side} retained replay digest")


def digest(rgb):
    return sha256(rgb.tobytes()).hexdigest()


def formula(rgb, reference, loaded):
    """Recognize a complete text area and check every pixel in the adjacent caret."""
    for label, x in CARETS.items():
        region = rgb[1066:1156, x : x + 3]
        if np.all(region == 255):
            caret = "white"
        elif np.all(region == (17, 33, 27)):
            caret = "background"
        else:
            continue
        # Canonicalize only a known uniform 3x90 rectangle for this identity check.
        # frame_diff always reads the untouched PNG files.
        canonical = rgb.copy()
        canonical[1066:1156, x : x + 3] = (17, 33, 27)
        if digest(canonical[1066:1156, 310:1734]) != reference[label]["text"]:
            continue
        if not loaded or digest(canonical) == reference[label]["loaded"]:
            return label, caret
    return "unmatched", None


def identify(screen, rgb, reference, obstacle):
    if screen == "menu":
        return ("menu" if digest(rgb) == reference["menu"] else "unmatched"), None
    section = reference["obstacle" if obstacle else "paused"]
    if screen == "replay_lobby":
        return ("list" if digest(rgb) == section["lobby"] else "unmatched"), None
    if obstacle:
        return formula(rgb, section, screen == "replay_play")
    return ("loaded" if digest(rgb) in section["loaded"] else "unmatched"), None


def inspect(folder, side, reference, obstacle):
    manifest, screens = read_run(folder, side)
    require(manifest["flow"] == "replay" and screens == SCREENS, "expected replay flow")
    require(("obstacle_replay_sha256" in manifest) == obstacle, "wrong replay mode")
    check_capture(manifest, side)
    require(validate_flow(manifest, screens)["time_status"] == "monotonic", "timing")
    require(capture_mode(manifest, screens) == {"mode": "free"}, "expected unhooked capture")
    require(all(manifest[k] == reference[k] for k in CONDITIONS), "wrong renderer or run options")
    verify_tree(folder, side, obstacle)
    pages = {
        screen: [
            identify(screen, frame.astype(np.uint8), reference, obstacle)
            for frame in checked_frames(folder, manifest, screen)
        ]
        for screen in SCREENS
    }
    ok = all(label != "unmatched" for group in pages.values() for label, _ in group)
    result = {"pages": pages}
    if obstacle:
        samples = obstacle_samples(folder / "frames")
        require(samples == manifest["obstacle_samples"], "incorrect saved obstacle measurements")
        labels = {label for screen in screens[2:] for label, _ in pages[screen]}
        ok &= samples == reference["obstacle"]["samples"] and len(labels) == 1
        result["changed"] = {name: row["changed"] for name, row in samples.items()}
    result["observations_match"] = ok
    return result


def check_pair(pair, reference, obstacle):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "pixels.json"
        code = frame_diff(
            [
                "--orig",
                str(pair / "original"),
                "--mine",
                str(pair / "ours"),
                "--out",
                str(Path(tmp) / "pixels.tsv"),
                "--json",
                str(path),
            ]
        )
        raw = json.loads(path.read_bytes())
    require(
        code in (0, 1)
        and code == raw["exit_code"]
        and raw["thresholds_ok"] is True
        and not raw["not_compared"]
        and raw["compared"] == SCREENS,
        "incomplete pixel comparison",
    )
    observations = {s: inspect(pair / s, s, reference, obstacle) for s in SIDES}
    return {
        "pixel_exit": code,
        "paired_diff_px": {s: raw["screens"][s]["paired_diff_px"] for s in SCREENS},
        "observations": observations,
        "exit_code": int(
            bool(code) or not all(r["observations_match"] for r in observations.values())
        ),
    }


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--pair", type=Path, required=True)
    cli.add_argument("--profile", choices=("vulkan", "opengl"), required=True)
    cli.add_argument("--flow", choices=("paused", "obstacle"), required=True)
    args = cli.parse_args()
    try:
        reference = json.loads(FIXTURE.read_bytes())[args.profile]
        report = check_pair(args.pair, reference, args.flow == "obstacle")
    except (ValueError, OSError, KeyError, TypeError, SyntaxError, EOFError) as exc:
        print("not compared:", exc, file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
