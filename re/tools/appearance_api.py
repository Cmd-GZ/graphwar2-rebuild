#!/usr/bin/env python3
"""Compile external consumers against explicit research and player rlibs.

Use the rustc that produced the artifacts. No test binaries are linked or run.
One expression per invocation prevents an unrelated failure from hiding a leak.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

# module stem, manager name, ordinary methods, research-only module items,
# types, methods / associated constants, traits
GROUPS = [
    (
        "color", "GraphwarColorManager", "new set_color get_color",
        "EVENT_COLOR_INFO EVENT_NEW_CONNECTION EVENT_ENTITY_REMOVED SUBSCRIPTIONS "
        "SELF_WEAK_OFFSET EVENT_QUEUE_OFFSET CONTAINER_WEAK_OFFSET HEADER_SIZE "
        "USED_MAP_OFFSET USED_MAP_HASHER_OFFSET POOL_MAP_OFFSET POOL_MAP_HASHER_OFFSET "
        "COLOR_INFO_ENTITY_OFFSET COLOR_INFO_R_OFFSET COLOR_INFO_G_OFFSET COLOR_INFO_B_OFFSET",
        "Subscription ColorInfo", "", "Clone Default",
    ),
    (
        "effect", "GraphwarEffectManager", "new add_effect get_effect",
        "EFFECT_TYPE_VARIANTS", "EffectInfo", "SUBSCRIPTION last_effect_info", "Default",
    ),
    (
        "entity_effect", "GraphwarEntityEffectManager", "new set_entity_effect get_entity_effect",
        "SUBSCRIPTIONS ENTITY_REMOVED_TAG ENTITY_EFFECT_INFO_TAG TARGET_SKIN",
        "EntityEffectInfo", "get register_soldier register_target apply_skin_graphics death_effect_of",
        "Default",
    ),
]


QUEUES = [
    ("soldier", "GraphwarSoldierManager", "add_soldier", "take_outbox outbox_len"),
    ("target", "GraphwarTargetManager", "add_target", "take_outbox outbox_len"),
    ("game_state", "GraphwarGameStateManager", "queue_end_turn_trigger", "take_outbox"),
]


def cases(research):
    missing_method = "" if research else "E0599"
    missing_trait = "" if research else "E0277"
    for stem, name, shared, items, types, members, traits in GROUPS:
        header = f"use gw2_rebuild::graphwar_{stem}_manager::{{self as m, {name} as T}};\n"
        public = "".join(f"let _ = T::{member};" for member in shared.split())
        yield header, public, "", ""
        # The public modules in both configurations must reject old metadata paths.
        # Only research consumers can name the new paths.
        for item in items.split() + types.split():
            expr = f"let _: Option<m::{item}> = None;" if item in types.split() else f"let _ = m::{item};"
            yield header, expr, item, "E0425"
            if research:
                meta = f"use gw2_rebuild::_scaffold::re_meta::graphwar_{stem}_manager as m;\n"
                yield meta, expr, item, ""
        for member in members.split() + ["take_outbox", "outbox_len"]:
            yield header, f"let _ = T::{member};", member, missing_method
        for trait in traits.split():
            yield header, f"fn check<X: {trait}>() {{}} check::<T>();", trait, missing_trait
        if stem == "color":
            yield header, "let _ = |mgr: &mut T| mgr.add_team_color_with_rng(0, m::TEAM1_KEY, || 0, || 0);", "", ""
            for method in ("pool", "len", "is_empty", "random_color"):
                yield header, f"let _ = T::{method};", method, "E0599"
            yield header, "fn check<X: m::ColorRng>() {}", "ColorRng", "E0405"
            for removed in ("ThreadColors", "SeqRng"):
                yield header, f"let _: Option<m::{removed}> = None;", removed, "E0425"
            if research:
                for path in ("rng", "re_meta::graphwar_color_manager"):
                    old = f"use gw2_rebuild::_scaffold::{path} as m;\n"
                    yield old, "let _: Option<m::SeqRng> = None;", "SeqRng", "E0425"
            for key in ("SIZE", "FIELD_NAMES", "from_u32", "triple"):
                yield header, f"let _ = m::GraphwarColor::{key};", key, missing_method
        if stem == "effect":
            yield header, "let _ = m::EffectType::name;", "name", missing_method
    for stem, name, shared, members in QUEUES:
        header = f"use gw2_rebuild::graphwar_{stem}_manager::{name} as T;\n"
        yield header, f"let _ = T::{shared};", "", ""
        for member in members.split():
            yield header, f"let _ = T::{member};", member, missing_method


def verify(path, output, target=None):
    path = Path(path).resolve(strict=True)
    profile = path.parent
    args = [
        os.environ.get("RUSTC", "rustc"), "--edition=2021", "--emit=metadata",
        "--error-format=json", "--crate-name=appearance_consumer", "-Aunused_imports", "--out-dir", output,
        "--extern", f"gw2_rebuild={path}", "-L", f"dependency={profile / 'deps'}",
    ]
    if target:
        args += ["--target", target]
        if profile.parent.name == target:
            host = profile.parent.parent / profile.name / "deps"
            args += ["-L", f"dependency={host}"]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    accepted = rejected = 0
    checks = list(cases(target is None))
    expected = 66 if target else 93
    if len(checks) != expected or len(set(checks)) != len(checks):
        raise RuntimeError(f"expected {expected} distinct probes")
    for header, expr, name, code in checks:
        result = subprocess.run(
            [*args, "-"], input=header + "fn main() { " + expr + " }\n",
            text=True, capture_output=True, timeout=45,
        )
        if result.returncode == 0 and not code:
            accepted += 1
            continue
        if result.returncode == 1 and code:
            errors = [
                d for d in map(json.loads, result.stderr.splitlines())
                if d.get("level") == "error" and (d.get("code") or d.get("spans"))
            ]
            if len(errors) == 1:
                error = errors[0]
                if ((error.get("code") or {}).get("code") == code
                        and (name in error["message"] and (code == "E0277" or f"`{name}`" in error["message"]))
                        and any(s["is_primary"] and s["line_start"] == 2
                                and s["file_name"] == "<anon>" for s in error["spans"])):
                    rejected += 1
                    continue
        raise RuntimeError((target, header, expr, code or "success", result.returncode, result.stderr[:650]))
    if digest != hashlib.sha256(path.read_bytes()).hexdigest():
        raise RuntimeError(f"{path} changed during the check")
    print(target or "research", digest, "accepted", accepted, "rejected", rejected)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--research", type=Path, required=True)
    parser.add_argument("--player", nargs=2, metavar=("TARGET", "RLIB"), action="append", required=True)
    args = parser.parse_args()
    if len(set(t for t, _ in args.player)) != len(args.player):
        parser.error("supply each player target once")
    with tempfile.TemporaryDirectory() as tmp:
        verify(args.research, tmp)
        for target, path in args.player:
            if not target:
                parser.error("empty player target")
            verify(path, tmp, target)


if __name__ == "__main__":
    main()
