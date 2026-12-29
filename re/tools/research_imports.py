#!/usr/bin/env python3
"""Check research imports with the rustc that built the supplied rlibs.

Compile imports, handler signatures and method calls in separate batches.
An unrelated error, missing diagnostic or unexpected success fails the check.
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

FORMULA = (
    (
        "graphwar_function_evolutionator",
        "evolution_trials",
        "assemble_w cross_from cross_from_w crossover difficulty_params draw_tag draw_tag_w "
        "draw_token draw_token_w evolve evolve_with_budget factory_child factory_child_w "
        "gen_tokens_w initial_population is_well_formed mutate mutate_w next_generation "
        "next_generation_w params random_function random_individual random_individual_w "
        "random_length random_length_w repair table Params Words CONST_SCALE TOTAL_WEIGHT",
    ),
    ("math_function", "evolution_trials", "FunctionRng"),
    (
        "math_function",
        "token",
        "const_text eval is_printable parse to_text try_to_text InvalidToken CONST_DECIMALS",
    ),
    ("graphwar_path_calculator", "sampler", "calculate"),
    ("graphwar_shot_calculator", "plane", "simulate Obstacle ShotOutcome"),
    (
        "graphwar_shot_calculator",
        "sampler",
        "correction correction_text corrected_text shifted_tokens shot_default shot_points",
    ),
    ("graphwar_shot_calculator", "shot_settle", "settle"),
)
MODELS = (
    (
        "graphwar_button",
        "graphwar_button_model",
        "NANOS_PER_SEC Stamp Effect ButtonState",
    ),
    (
        "graphwar_long_press_animation",
        "graphwar_long_press_animation_model",
        "CLASS NANOS_PER_SEC SENTINEL_NANOS SPIN_RATE SPIN_LIMIT SPIN_DURATION_SECS Color DrawCall "
        "SpinState elapsed_secs spin_angle is_finished Geometry geometry draw_plan Frame draw_frame",
    ),
    ("graphwar_ad_switch", "graphwar_ad_switch_model", "AdSwitch"),
    ("graphwar_backend", "lan_runtime", "BackendNetworkTickSummary"),
    ("graphwar_server_broker_handler", "broker_runtime", "BrokerTickSummary"),
    ("graphwar_lan_broadcaster_v6", "lan_runtime", "LanTickSummary"),
    (
        "graphwar_replay_player",
        "replay",
        "gunzip is_gzip InflateError ReplayError ReplayEvent Replay Circle FiredShot Effect ReplayState "
        "parse_line TICKS_PER_SECOND ReplayPlayer E_BUFFER_SMALL E_BAD_ARGS gw2_replay_event_count "
        "gw2_replay_state_at",
    ),
)
# This batch starts at 685475ce. Unlike the earlier helpers, the six model
# modules did not exist as importable paths in that revision.
DRAWERS = (
    ("axis_drawer", "axis_primitives line_count AxisDrawerHost AxisDrawerCore"),
    ("obstacle_drawer", "ObstacleDrawerHost ObstacleDrawerCore"),
    (
        "graphwar_plane",
        "PixelRect NodeRef PlaneIntent PlaneDrawContext PlaneHost GraphwarPlaneCore",
    ),
    (
        "function_drawer",
        "CurveStore LINE_JOINT_MODE_ROUND DEFAULT_Z_INDEX REVEAL_POINTS_PER_TICK "
        "unpack_rgb_color revealed_point_count CometCircle comet_head_circles "
        "FunctionDrawerHost FunctionDrawerCore",
    ),
    (
        "effect_drawer",
        "EffectGroup Particle STATE_TERMINAL_MASK Y_FLIP alpha_at polygon_alpha ticks_for_delta "
        "step_effects EffectDrawerHost EffectDrawerCore draw_transform effect_primitive frame_primitives",
    ),
    (
        "entity_drawer",
        "PI HALF_ANGLE_SWEEP_RAD ENTITY_CHILD_NODES SPRITE_TEXTURE_FILTER NameLabelContent "
        "Primitive ring_primitives arrow_primitives entity_primitives offset_triangle EntityDrawerHost "
        "EntityProcessContext EntityDrawContext EntityDrawerCore",
    ),
)
DRAWER_TYPES = (
    "axis_drawer::AxisDrawer",
    "obstacle_drawer::ObstacleDrawer",
    "graphwar_plane::GraphwarPlane",
    "function_drawer::FunctionDrawer",
    "effect_drawer::EffectDrawer",
    "entity_drawer::EntityDrawer",
)


PRIVATE = {"Params", "Words", "FunctionRng", "BrokerTickSummary", "LanTickSummary"}
# Godot imports its own Color in both research and player builds.
MODEL_PRIVATE = {"Color"}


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


def network_signatures(role):
    """Compile the outside caller for each role, including old summary returns."""
    signatures = []
    for module, owner, probe, name in (
        (
            "graphwar_lan_broadcaster_v6",
            "GraphwarLanBroadcasterV6",
            "lan_runtime",
            "LanTickSummary",
        ),
        (
            "graphwar_server_broker_handler",
            "GraphwarServerBrokerHandler",
            "broker_runtime",
            "BrokerTickSummary",
        ),
    ):
        ty = f"gw2_rebuild::{module}::{owner}"
        if role == "before":
            signature = f"fn(&mut {ty}) -> gw2_rebuild::{module}::{name}"
        elif role == "research":
            signature = f"fn(&mut {ty}, &mut gw2_rebuild::_scaffold::{probe}::{name})"
        else:
            signature = f"fn(&mut {ty})"
        signatures.append(f"const _: {signature} = {ty}::process;")
    return signatures


def verify(path, role, rows, target=None, *, root=False, drawers=False, headless=False):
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
    # These types are still imported privately inside the research build.
    private = [
        r
        for r in rows
        if (role == "research" and r[2] in PRIVATE)
        or (role != "before" and r[2] in MODEL_PRIVATE)
        # Only the development client includes the entity diagnostics.
        or (role == "research" and not headless and r[2] == "ENTITY_CHILD_NODES")
    ]
    former = [r for r in rows if r not in private]
    # The settle alias names a module, one path segment shorter than the item imports.
    aliases = [f"_scaffold::{b}" for _, b, n in rows if n == "settle"]
    # BrokerTickSummary was exported through the game module only.
    hidden = [
        f"_scaffold::{b}::{n}"
        for _, b, n in rows
        if role == "before" and b == "broker_runtime"
    ]
    direct = [
        f"_scaffold::{b}::{n}"
        for _, b, n in rows
        if n != "settle" and f"_scaffold::{b}::{n}" not in hidden
    ]
    batches = [
        ("module", modules, "", []),
        (
            "former",
            [f"{a}::{n}" for a, _, n in former],
            "" if role == "before" else "E0432",
            [n for _, _, n in former],
        ),
    ]
    if drawers and role == "before":
        batches.append(("absent", direct, "E0432", [b for _, b, _ in rows]))
    else:
        batches.append(
            ("direct", direct, "E0433" if target else "", ["_scaffold"] * len(direct))
        )
    if drawers:
        if headless:
            # In a Godot library this path still names the actual class.
            batches.extend(
                [
                    (
                        "headless-former",
                        ["effect_drawer::EffectDrawer"],
                        "" if role == "before" else "E0603",
                        ["EffectDrawer"],
                    ),
                    (
                        "headless-direct",
                        ["_scaffold::effect_drawer_model::EffectDrawer"],
                        "E0432" if role == "before" else "",
                        ["effect_drawer_model"],
                    ),
                ]
            )
        else:
            batches.append(("godot-classes", DRAWER_TYPES, "", []))
    if any(n == "Color" for _, _, n in rows):
        # Require the Godot configuration before interpreting a private Color.
        batches.append(
            (
                "godot",
                ["graphwar_long_press_animation::GraphwarLongPressAnimation"],
                "",
                [],
            )
        )
    if hidden:
        batches.append(("hidden", hidden, "E0603", ["broker_runtime"] * len(hidden)))
    if aliases:
        batches.append(
            (
                "direct-module",
                aliases,
                "E0432" if target else "",
                ["_scaffold"] * len(aliases),
            )
        )
    if private:
        batches.append(
            (
                "private",
                [f"{a}::{n}" for a, _, n in private],
                "E0603",
                [n for _, _, n in private],
            )
        )
    if root:
        old = ["events", "game", "plane", "server", "turnstate", "Function"]
        modules = ["events", "offline_match", "plane", "server", "turnstate"]
        batches.extend(
            [
                ("former-root", old, "" if role == "before" else "E0432", old),
                (
                    "root-modules",
                    [f"_scaffold::{m}" for m in modules],
                    "E0432" if target else "",
                    ["_scaffold"] * len(modules),
                ),
                (
                    "root-type",
                    ["_scaffold::token::Function"],
                    "E0433" if target else "",
                    ["_scaffold"],
                ),
            ]
        )

    def compile_batch(label, lines, expected="", names=()):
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
        print(role, label, len(lines), expected or "accepted")

    for label, paths, expected, names in batches:
        lines = [f"use gw2_rebuild::{p} as Item{i};" for i, p in enumerate(paths)]
        compile_batch(label, lines, expected, names)
    if headless:
        # The old Godot library also has a public EffectDrawer. Only the
        # no-Godot build aliases it to the offline core.
        module = (
            "effect_drawer" if role == "before" else "_scaffold::effect_drawer_model"
        )
        compile_batch(
            "headless-alias",
            [
                f"use gw2_rebuild::{module}::{{EffectDrawer, EffectDrawerCore}};",
                "const _: fn(EffectDrawer) -> EffectDrawerCore = |d| d;",
            ],
        )
    if any(n == "LanTickSummary" for _, _, n in rows):
        compile_batch("network-signatures", network_signatures(role))
        backend = "gw2_rebuild::graphwar_backend::GraphwarBackend"
        frame = (
            f"{backend}::process" if target else "|b| b.process(|_, _| {}, |_, _| {})"
        )
        compile_batch("backend-frame", [f"const _: fn(&mut {backend}) = {frame};"])
        broker = "gw2_rebuild::graphwar_server_broker_handler"
        handler = f"{broker}::GraphwarServerBrokerHandler"
        compile_batch(
            "json-observer",
            [
                f"const _: fn(&mut {handler}, &str) -> Option<{broker}::Applied> = {handler}::apply_event;"
            ],
            "E0599" if target else "",
            ["apply_event"],
        )
    check(
        start == sha256(path.read_bytes()).hexdigest(), f"changed during check: {path}"
    )
    print(role, start)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--before",
        type=Path,
        help="research rlib from 6ecf12f4 (685475ce for --drawers)",
    )
    parser.add_argument("--research", type=Path, required=True)
    parser.add_argument(
        "--player", nargs=2, action="append", required=True, metavar=("TARGET", "RLIB")
    )
    parser.add_argument(
        "--formula",
        action="store_true",
        help="also check math, search and trajectory helpers",
    )
    parser.add_argument(
        "--models",
        action="store_true",
        help="also check UI, network and replay helpers (requires gdext-bindings in every rlib)",
    )
    parser.add_argument(
        "--root",
        action="store_true",
        help="also check the five module aliases and Function at the crate root",
    )
    parser.add_argument(
        "--drawers",
        action="store_true",
        help="check the plane and drawer models separately, with Godot bindings",
    )
    parser.add_argument(
        "--headless", type=Path, help="additional no-Godot library for --drawers"
    )
    parser.add_argument(
        "--before-headless", type=Path, help="no-Godot library from 685475ce"
    )
    args = parser.parse_args()
    tags = [t for t, _ in args.player]
    if len(tags) != len(set(tags)) or not all(tags):
        parser.error("supply distinct, nonempty player targets")
    if args.drawers:
        if args.formula or args.root or args.models:
            parser.error("--drawers uses a separate baseline")
        if args.before_headless and not args.headless:
            parser.error("--before-headless also needs --headless")
        rows = [(a, f"{a}_model", n) for a, names in DRAWERS for n in names.split()]
        check(len(rows) == len(set(rows)) == 49, "changed drawer set")
        for role, path, headless in (
            ("before", args.before, False),
            ("before", args.before_headless, True),
            ("research", args.research, False),
            ("research", args.headless, True),
        ):
            if path:
                verify(path, role, rows, drawers=True, headless=headless)
        for target, path in args.player:
            verify(Path(path), target, rows, target, drawers=True)
        return
    if args.headless or args.before_headless:
        parser.error("no-Godot checks require --drawers")
    groups = GROUPS + FORMULA if args.formula else GROUPS
    rows = [(a, b, name) for a, b, group in groups for name in group.split()]
    check(
        len(rows) == len(set(rows)) == (78 if args.formula else 26),
        "changed export set",
    )
    # Keep the model batch separate from the 78 possible formula and game imports.
    batches = [rows]
    if args.models:
        models = [(a, b, name) for a, b, group in MODELS for name in group.split()]
        check(len(models) == len(set(models)) == 42, "changed model set")
        check(
            not {a for a, _, _ in rows} & {a for a, _, _ in models},
            "overlapping modules",
        )
        batches.append(models)
    for i, batch in enumerate(batches):
        root = args.root and i == 0
        if args.before:
            verify(args.before, "before", batch, root=root)
        verify(args.research, "research", batch, root=root)
        for target, path in args.player:
            verify(Path(path), target, batch, target, root=root)


if __name__ == "__main__":
    main()
