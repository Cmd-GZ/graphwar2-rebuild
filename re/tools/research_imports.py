#!/usr/bin/env python3
"""Check research imports with the rustc that built the supplied rlibs.

Each row is one import with its own line and alias. An unrelated compiler
failure, a missing diagnostic or an unexpected success invalidates the check.
"""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile


# Former game module, research module, names that external consumers used.
GROUPS = (
    (
        "graphwar_function_manager",
        "function_probe",
        "active_window_ticks FunctionTable",
    ),
    ("graphwar_game_state_manager", "turnstate", "time_mode_turn_ticks"),
    ("graphwar_game_state_manager", "offline_events", "GsmEvents"),
    ("graphwar_play_screen_control", "turnstate", "ClockSnapshot TurnAction TurnClock"),
    (
        "graphwar_level_generator",
        "level_catalog",
        "generate generate_center obstacles_from_seed params_for_level place_entity_x_abs "
        "place_entity_y ObstacleParams LEVEL_OBSTACLE_PARAMS TWO_M53",
    ),
    (
        "graphwar_turn_manager",
        "turn_probe",
        "life_state_of EmptyRoster PlayerEntry PlayerTurns RoundCollection SkipReason "
        "SubmitResult Team TurnDecision SOLDIER_ID_NONE",
    ),
)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def check_errors(stderr, lines, code, names):
    found = set()
    for row in map(json.loads, stderr.splitlines()):
        if row.get("level") != "error" or not (row.get("code") or row.get("spans")):
            continue
        check((row.get("code") or {}).get("code") == code, row["message"])
        [span] = [s for s in row["spans"] if s["is_primary"]]
        i = span["line_start"] - 1
        check(
            span["file_name"] == "<anon>" and 0 <= i < len(lines) and i not in found,
            span,
        )
        check(span["line_end"] == i + 1 and span["text"][0]["text"] == lines[i], span)
        check(names[i] in row["message"], row["message"])
        found.add(i)
    check(len(found) == (len(lines) if code else 0), (code, sorted(found)))


def verify(path, role, rows, target=None):
    path = path.resolve(strict=True)
    start = sha256(path.read_bytes()).hexdigest()
    base = path.parent
    cmd = [
        os.environ.get("RUSTC", "rustc"),
        "--edition=2021",
        "--emit=metadata",
        "--error-format=json",
        "--crate-name=import_consumer",
        "-Aunused_imports",
        "--extern",
        f"gw2_rebuild={path}",
        "-L",
        f"dependency={base / 'deps'}",
    ]
    if target:
        cmd += ["--target", target]
        if base.parent.name == target:
            cmd += ["-L", f"dependency={base.parent.parent / base.name / 'deps'}"]
    # Check the public module names independently of the two negative batches.
    modules = sorted({module for module, _, _ in rows})
    batches = [
        ("module", modules, "", []),
        (
            "former",
            [f"{a}::{n}" for a, _, n in rows],
            "" if role == "before" else "E0432",
            [n for _, _, n in rows],
        ),
        (
            "direct",
            [f"_scaffold::{b}::{n}" for _, b, n in rows],
            "E0433" if target else "",
            ["_scaffold"] * len(rows),
        ),
    ]
    for label, paths, expected, names in batches:
        lines = [f"use gw2_rebuild::{p} as Item{i};" for i, p in enumerate(paths)]
        with tempfile.TemporaryDirectory() as output:
            result = subprocess.run(
                [*cmd, "--out-dir", output, "-"],
                input="\n".join(lines + ["fn main() {}"]) + "\n",
                capture_output=True,
                text=True,
                timeout=45,
            )
            check(
                result.returncode == int(bool(expected)),
                (role, label, result.stderr[:700]),
            )
            check_errors(result.stderr, lines, expected, names)
            check(
                Path(output, "libimport_consumer.rmeta").is_file() == (not expected),
                label,
            )
        print(role, label, len(paths), expected or "accepted")
    check(
        start == sha256(path.read_bytes()).hexdigest(), f"changed during check: {path}"
    )
    print(role, start)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--before", type=Path, help="research rlib from 6ecf12f4")
    parser.add_argument("--research", type=Path, required=True)
    parser.add_argument(
        "--player", nargs=2, action="append", required=True, metavar=("TARGET", "RLIB")
    )
    args = parser.parse_args()
    rows = [(a, b, name) for a, b, group in GROUPS for name in group.split()]
    check(len(rows) == len(set(rows)) == 26, "changed export set")
    tags = [t for t, _ in args.player]
    if len(tags) != len(set(tags)) or not all(tags):
        parser.error("supply distinct, nonempty player targets")
    if args.before:
        verify(args.before, "before", rows)
    verify(args.research, "research", rows)
    for target, path in args.player:
        verify(Path(path), target, rows, target)


if __name__ == "__main__":
    main()
